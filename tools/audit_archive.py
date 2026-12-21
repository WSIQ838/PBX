"""Independent off-host audit checkpoint archive (operator-run, no network listener).

Accepts only signed, recent, overlapping PBX checkpoints. Receipts form a hash
chain; independently store their hashes to detect later rollback or truncation.
This is not WORM storage and does not protect against a compromised custodian.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from audit_checkpoint import MAX_FILE, canonical, compare, key_fingerprint, load_public, read_document, verify

GENESIS = "0" * 64
MAX_AGE = timedelta(minutes=15)
MAX_FUTURE = timedelta(minutes=2)
SCHEMA = """
CREATE TABLE archive_identity(instance TEXT NOT NULL, fingerprint TEXT NOT NULL);
CREATE TABLE checkpoints(
  sequence INTEGER PRIMARY KEY CHECK(sequence > 0),
  document BLOB NOT NULL,
  receipt BLOB NOT NULL,
  receipt_hash TEXT NOT NULL UNIQUE
);
CREATE TRIGGER no_checkpoint_updates BEFORE UPDATE ON checkpoints
BEGIN SELECT RAISE(ABORT,'Append only'); END;
CREATE TRIGGER no_checkpoint_deletes BEFORE DELETE ON checkpoints
BEGIN SELECT RAISE(ABORT,'Append only'); END;
CREATE TRIGGER no_identity_updates BEFORE UPDATE ON archive_identity
BEGIN SELECT RAISE(ABORT,'Fixed archive identity'); END;
CREATE TRIGGER no_identity_deletes BEFORE DELETE ON archive_identity
BEGIN SELECT RAISE(ABORT,'Fixed archive identity'); END;
"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def timestamp(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None or dt.utcoffset() != timedelta(0):
        raise ValueError("UTC timestamp required")
    return dt


def check_fresh(data, now):
    if now.utcoffset() != timedelta(0):
        raise ValueError("Collector time must be UTC")
    created = timestamp(data["created_at"])
    if not now - MAX_AGE <= created <= now + MAX_FUTURE:
        raise ValueError("Checkpoint is outside the collector's acceptance window")


def connection(path, read_only=False):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Existing protected archive file required")
    mode = "ro" if read_only else "rw"
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=5)
    if read_only:
        conn.execute("PRAGMA query_only=ON")
    return conn


def identity(conn, instance, key):
    if conn.execute("SELECT instance,fingerprint FROM archive_identity").fetchall() != [
            (instance, key_fingerprint(key))]:
        raise ValueError("Wrong collector deployment or trusted key")


def receipt_for(sequence, previous, document_raw, instance, key, received):
    return {"sequence": sequence, "previous_receipt_hash": previous,
            "checkpoint_sha256": digest(document_raw), "instance": instance,
            "key_fingerprint": key_fingerprint(key), "received_at": received.isoformat()}


def insert(conn, sequence, previous, doc, instance, key, now):
    raw = canonical(doc)
    if len(raw) > MAX_FILE:
        raise ValueError("Checkpoint exceeds archive limit")
    receipt = receipt_for(sequence, previous, raw, instance, key, now)
    encoded = canonical(receipt)
    anchor = digest(encoded)
    conn.execute("INSERT INTO checkpoints VALUES (?,?,?,?)", (sequence, raw, encoded, anchor))
    return {"status": "accepted", "sequence": sequence, "receipt_sha256": anchor}


def check_row(row, expected_sequence, previous_hash, instance, key, older=None, prior_received=None):
    seq, raw, receipt_raw, stored_hash = row
    if (seq != expected_sequence or type(raw) is not bytes or type(receipt_raw) is not bytes
            or len(raw) > MAX_FILE or len(receipt_raw) > 4096):
        raise ValueError("Invalid archive row")
    document = json.loads(raw)
    receipt = json.loads(receipt_raw)
    data = verify(document, key, instance)
    received = timestamp(receipt["received_at"])
    check_fresh(data, received)
    expected = receipt_for(seq, previous_hash, canonical(document), instance, key, received)
    if (canonical(document) != raw or canonical(expected) != receipt_raw
            or digest(receipt_raw) != stored_hash
            or (prior_received is not None and received < prior_received)):
        raise ValueError("Archive receipt or sequence failed validation")
    if older is not None:
        if compare(older, data)["status"] != "overlap-verified":
            raise ValueError("Retained checkpoint histories do not overlap")
        if timestamp(data["created_at"]) <= timestamp(older["created_at"]):
            raise ValueError("Checkpoint creation time did not advance")
    elif not data["events"]:
        raise ValueError("Archive baseline needs at least one recorded audit event")
    return data, received, stored_hash


def initialize(path, doc, key, instance, now=None):
    now = now or datetime.now(timezone.utc)
    data = verify(doc, key, instance)
    check_fresh(data, now)
    if not data["events"]:
        raise ValueError("Baseline has no audit records")
    path = Path(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    try:
        conn = connection(path)
        with conn:
            conn.executescript(SCHEMA)
            conn.execute("INSERT INTO archive_identity VALUES (?,?)", (instance, key_fingerprint(key)))
            result = insert(conn, 1, GENESIS, doc, instance, key, now)
        conn.close()
        return result
    except BaseException:
        # Preserve the original failure, don't leave a misleading baseline.
        if 'conn' in locals():
            conn.close()
        path.unlink(missing_ok=True)
        raise


def append(path, doc, key, instance, expected_sequence, expected_hash, now=None):
    validate_anchor(expected_sequence, expected_hash)
    now = now or datetime.now(timezone.utc)
    new_data = verify(doc, key, instance)
    check_fresh(new_data, now)
    conn = connection(path)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            identity(conn, instance, key)
            last = conn.execute("SELECT sequence,document,receipt,receipt_hash FROM checkpoints ORDER BY sequence DESC LIMIT 1").fetchone()
            if not last:
                raise ValueError("Archive needs an explicit signed baseline")
            seq = last[0]
            if seq != expected_sequence or last[3] != expected_hash:
                raise ValueError("Archive tip does not match independently retained receipt")
            prev = conn.execute("SELECT receipt_hash FROM checkpoints WHERE sequence=?", (seq-1,)).fetchone()
            if seq > 1 and prev is None:
                raise ValueError("Previous receipt missing")
            # Check the tip before extending, not an untrusted cached head.
            # Full archive verification is separately performed with an external anchor.
            if seq == 1:
                old, received, anchor = check_row(last, 1, GENESIS, instance, key)
            else:
                prior = conn.execute("SELECT document,receipt FROM checkpoints WHERE sequence=?", (seq-1,)).fetchone()
                old_prior = verify(json.loads(prior[0]), key, instance)
                old, received, anchor = check_row(last, seq, prev[0], instance, key,
                    old_prior, timestamp(json.loads(prior[1])["received_at"]))
            if canonical(doc) == last[1]:
                return {"status": "already-accepted", "sequence": seq, "receipt_sha256": anchor}
            if now < received or timestamp(new_data["created_at"]) <= timestamp(old["created_at"]):
                raise ValueError("Collector or checkpoint clock regressed")
            if compare(old, new_data)["status"] != "overlap-verified":
                raise ValueError("Nonoverlapping checkpoint refused")
            result = insert(conn, seq + 1, anchor, doc, instance, key, now)
        return result
    finally:
        conn.close()


def validate_anchor(expected_sequence, expected_hash):
    if (type(expected_sequence) is not int or expected_sequence < 1
            or type(expected_hash) is not str or len(expected_hash) != 64
            or any(c not in "0123456789abcdef" for c in expected_hash)):
        raise ValueError("An independently retained receipt is required")


def verify_archive(path, key, instance, expected_sequence, expected_hash):
    validate_anchor(expected_sequence, expected_hash)
    conn = connection(path, read_only=True)
    try:
        conn.execute("BEGIN")
        identity(conn, instance, key)
        sequence, old, received, anchor, found = 0, None, None, GENESIS, False
        for row in conn.execute("SELECT sequence,document,receipt,receipt_hash FROM checkpoints ORDER BY sequence"):
            sequence += 1
            old, received, anchor = check_row(row, sequence, anchor, instance, key, old, received)
            if sequence == expected_sequence:
                if anchor != expected_hash:
                    raise ValueError("Independent receipt does not match archive")
                found = True
        if not found:
            raise ValueError("Archive is missing the independently retained receipt")
        return {"status": "archive-verified", "sequence": sequence, "receipt_sha256": anchor}
    finally:
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "append", "verify"):
        command = commands.add_parser(name)
        command.add_argument("--archive", required=True)
        command.add_argument("--public", required=True)
        command.add_argument("--instance", required=True)
        if name != "init":
            command.add_argument("--expected-sequence", type=int, required=True)
            command.add_argument("--expected-hash", required=True)
        if name != "verify":
            command.add_argument("--checkpoint", required=True)
    args = parser.parse_args(argv)
    try:
        key = load_public(args.public)
        if args.command == "verify":
            result = verify_archive(args.archive, key, args.instance,
                                    args.expected_sequence, args.expected_hash)
        else:
            doc = read_document(args.checkpoint)
            if args.command == "init":
                result = initialize(args.archive, doc, key, args.instance)
            else:
                result = append(args.archive, doc, key, args.instance,
                                args.expected_sequence, args.expected_hash)
    except Exception:
        # Operator diagnostics stay local; never echo audit data, paths or keys.
        print(json.dumps({"status": "archive-rejected", "exit_code": 1}))
        return 1
    print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
