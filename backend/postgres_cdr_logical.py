"""Bounded authenticated logical CDR snapshots; no core state or audio backup."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from call_archive import ArchiveUnavailable, FIELDS
from postgres_cdr import (DB_HOST, DB_NAME, SCHEMA_VERSION, marker_bytes,
                          offline_archive_digest, postgres_selected, read_password,
                          sqlite_archive_present)
from volume_backup import key_for

MAGIC = b"PBXCDRLOGICAL\x01"
MAX_BYTES = 64 * 1024**2
MAX_ROWS = 100_000
MAX_ID = 2**63 - 2
COLUMNS = ("id", "digest", *FIELDS)
CURSOR_INITIAL = {"id":1,"device":-1,"inode":-1,"position":0,"prefix_length":0,
                  "prefix_hash":"","skipping":0,"invalid":0,"initial_truncated":0,
                  "rotations":0,"last_sync":0}
RECEIPT_FIELDS = ("id","source_sha256","rows_sha256","record_count","source_highwater","instance","imported_at")
BOOTSTRAP = "pbx_cdr_bootstrap"
BOOTSTRAP_FILE = Path("/run/pbx-cdr/bootstrap-password")
PASSPHRASE_FILE = Path("/run/pbx-cdr/logical-passphrase")
STATE = Path("/state")
ARCHIVES = Path("/archives")


def require(condition):
    if not condition:
        raise ValueError("Invalid or incompatible CDR logical snapshot")


def integer(value, low=0, high=MAX_ID):
    return type(value) is int and low <= value <= high


def digest(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def content(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",",":"), allow_nan=False).encode("utf-8")


def validate(snapshot):
    require(type(snapshot) is dict and set(snapshot)=={"version","instance","created","highwater","cursor","receipt","records"})
    require(type(snapshot["version"]) is int and snapshot["version"]==SCHEMA_VERSION)
    marker_bytes(snapshot["instance"])
    require(integer(snapshot["created"]) and integer(snapshot["highwater"]))
    cursor=snapshot["cursor"]
    require(type(cursor) is dict and set(cursor)==set(CURSOR_INITIAL))
    require(all(integer(cursor[k], -1 if k in ("device","inode") else 0)
                for k in CURSOR_INITIAL if k!="prefix_hash"))
    require(cursor["id"]==1 and cursor["prefix_length"]<=256 and cursor["skipping"] in (0,1)
            and cursor["initial_truncated"] in (0,1)
            and (cursor["prefix_hash"]=="" or digest(cursor["prefix_hash"]))
            and (cursor["prefix_length"]==0 or digest(cursor["prefix_hash"])))
    receipt=snapshot["receipt"]
    if receipt is not None:
        require(type(receipt) is dict and set(receipt)==set(RECEIPT_FIELDS))
        require(integer(receipt["id"],1,1) and receipt["instance"]==snapshot["instance"]
                and digest(receipt["source_sha256"]) and digest(receipt["rows_sha256"])
                and integer(receipt["record_count"],0,MAX_ROWS)
                and integer(receipt["source_highwater"],0,snapshot["highwater"])
                and integer(receipt["imported_at"]))
    rows=snapshot["records"]
    require(type(rows) is list and len(rows)<=MAX_ROWS)
    previous=0
    seen=set()
    for row in rows:
        require(type(row) is list and len(row)==len(COLUMNS))
        identifier,sha,stamp,src,dst,ctx,duration,talk,status,uid=row
        require(integer(identifier,previous+1,snapshot["highwater"]) and digest(sha) and sha not in seen)
        require(type(stamp) is str and len(stamp)==19
                and datetime.strptime(stamp,"%Y-%m-%d %H:%M:%S").isoformat(sep=" ",timespec="seconds")==stamp)
        require(integer(duration,0,604800) and integer(talk,0,duration))
        require(all(type(v) is str and len(v)<=n and "\x00" not in v for v,n in
                    ((src,100),(dst,100),(ctx,100),(status,50),(uid,100))))
        previous=identifier
        seen.add(sha)
    return snapshot


def encrypt(snapshot, passphrase):
    clear=content(validate(snapshot))
    salt,nonce=secrets.token_bytes(16),secrets.token_bytes(12)
    header=MAGIC+salt+nonce
    require(len(clear)+len(header)+16<=MAX_BYTES)
    return header+AESGCM(key_for(passphrase,salt)).encrypt(nonce,clear,header)


def decrypt(blob, passphrase):
    end=len(MAGIC)+28
    require(blob.startswith(MAGIC) and end+16<=len(blob)<=MAX_BYTES)
    try:
        clear=AESGCM(key_for(passphrase,blob[len(MAGIC):len(MAGIC)+16])).decrypt(blob[end-12:end],blob[end:],blob[:end])
        result=validate(json.loads(clear))
        # Reject ambiguous serialization (duplicate keys, noncanonical encodings).
        require(content(result)==clear)
        return result
    except (InvalidTag,ValueError,TypeError,UnicodeError,OverflowError,RecursionError,ArchiveUnavailable):
        raise ValueError("Invalid or incorrectly decrypted CDR logical snapshot") from None


def require_state(directory,snapshot):
    require(postgres_selected(directory)==snapshot["instance"])
    receipt=snapshot["receipt"]
    original=offline_archive_digest(directory) if sqlite_archive_present(directory) else None
    require(original==(receipt["source_sha256"] if receipt else None))


@contextmanager
def connection(password_file=BOOTSTRAP_FILE):
    if any(k.startswith("PG") for k in os.environ):
        raise ValueError("Unexpected PostgreSQL client environment")
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError:
        raise ValueError("PostgreSQL CDR driver unavailable") from None
    try:
        with psycopg.connect(host=DB_HOST,port=5432,dbname=DB_NAME,user=BOOTSTRAP,
                password=read_password(password_file),connect_timeout=5,
                sslmode="disable",gssencmode="disable",row_factory=dict_row,
                options="-c search_path=pg_catalog -c statement_timeout=30000 -c lock_timeout=5000 -c idle_in_transaction_session_timeout=30000") as c:
            require(c.execute("SELECT current_database() AS db,current_user AS login").fetchone()=={"db":DB_NAME,"login":BOOTSTRAP})
            yield c
    except psycopg.Error:
        raise ValueError("CDR snapshot database operation refused or unconfirmed") from None


def read_locked(c):
    # All runtime writers take this lock before inserting/pruning or advancing
    # the sequence. The table lock also excludes independent row mutations.
    cursor=c.execute("SELECT * FROM pbx_cdr.cursor_state WHERE id=1 FOR UPDATE").fetchone()
    c.execute("LOCK TABLE pbx_cdr.cdr_archive IN SHARE MODE")
    meta=c.execute("SELECT version,instance_id::text AS instance FROM pbx_cdr.schema_version WHERE id=1").fetchone()
    require(meta and meta["version"]==SCHEMA_VERSION)
    seq=c.execute("SELECT last_value,is_called FROM pbx_cdr.cdr_archive_id_seq").fetchone()
    highwater=seq["last_value"] if seq["is_called"] else seq["last_value"]-1
    receipt=None
    if c.execute("SELECT to_regclass('pbx_cdr.import_receipt') AS receipt").fetchone()["receipt"] is not None:
        receipts=c.execute("SELECT id,source_sha256,rows_sha256,record_count,source_highwater,instance_id::text AS instance,imported_at FROM pbx_cdr.import_receipt").fetchall()
        require(len(receipts)==1)
        receipt=receipts[0]
    rows=[]
    size=0
    # Bound both rows and serialized text while holding the ingestion lock.
    with c.cursor(name="pbx_cdr_logical_read") as reader:
        reader.execute("SELECT "+",".join(COLUMNS)+" FROM pbx_cdr.cdr_archive ORDER BY id LIMIT %s",(MAX_ROWS+1,))
        for row in reader:
            item=[row[k] for k in COLUMNS]
            size+=len(content(item))+1
            require(len(rows)<MAX_ROWS and size<MAX_BYTES-4096)
            rows.append(item)
    return validate(dict(version=meta["version"],instance=meta["instance"],created=int(time.time()),
                         highwater=highwater,cursor=cursor,receipt=receipt,records=rows))


def capture(directory=STATE,password_file=BOOTSTRAP_FILE):
    # Encryption and filesystem publication occur AFTER releasing the DB lock.
    with connection(password_file) as c:
        snapshot=read_locked(c)
        require_state(directory,snapshot)
    return snapshot


def restore(snapshot,directory=STATE,password_file=BOOTSTRAP_FILE):
    validate(snapshot)
    require_state(directory,snapshot)
    with connection(password_file) as c:
        # Refuse overwrite even if the existing table has been pruned empty.
        target=read_locked(c)
        require(target["cursor"]==CURSOR_INITIAL and target["highwater"]==0
                and not target["records"] and target["receipt"] is None
                and target["instance"]!=snapshot["instance"])
        with c.cursor() as writer:
            writer.executemany("INSERT INTO pbx_cdr.cdr_archive("+",".join(COLUMNS)+") OVERRIDING SYSTEM VALUE VALUES ("+
                               ",".join(["%s"]*len(COLUMNS))+")",snapshot["records"])
        # RESTART is transactional; setval is not.
        c.execute(f"ALTER SEQUENCE pbx_cdr.cdr_archive_id_seq RESTART WITH {snapshot['highwater']+1}")
        keys=[k for k in CURSOR_INITIAL if k!="id"]
        c.execute("UPDATE pbx_cdr.cursor_state SET "+",".join(k+"=%s" for k in keys)+" WHERE id=1",
                  tuple(snapshot["cursor"][k] for k in keys))
        c.execute("UPDATE pbx_cdr.schema_version SET instance_id=%s::uuid WHERE id=1",(snapshot["instance"],))
        receipt=snapshot["receipt"]
        if receipt:
            c.execute("""CREATE TABLE pbx_cdr.import_receipt(
                id integer PRIMARY KEY CHECK(id=1),source_sha256 text NOT NULL CHECK(source_sha256 ~ '^[a-f0-9]{64}$'),
                rows_sha256 text NOT NULL CHECK(rows_sha256 ~ '^[a-f0-9]{64}$'),
                record_count bigint NOT NULL CHECK(record_count>=0),source_highwater bigint NOT NULL CHECK(source_highwater>=0),
                instance_id uuid NOT NULL,imported_at bigint NOT NULL)""")
            c.execute("INSERT INTO pbx_cdr.import_receipt VALUES(1,%s,%s,%s,%s,%s::uuid,%s)",
                      tuple(receipt[k] for k in RECEIPT_FIELDS[1:]))
            c.execute("GRANT SELECT ON pbx_cdr.import_receipt TO pbx_cdr_app")
        actual=read_locked(c)
        actual["created"]=snapshot["created"]
        require(actual==snapshot)
        require_state(directory,snapshot)


def read_regular(path,limit,protected=False):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        info=os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and 0<info.st_size<=limit)
        if protected:
            require(info.st_uid==os.geteuid() and info.st_mode&0o077==0)
        data=stream.read(limit+1)
        require(len(data)==info.st_size and os.fstat(stream.fileno()).st_mtime_ns==info.st_mtime_ns)
        return data


def publish(path,blob):
    # The destination is a separate operator-owned directory. Never replace
    # an existing backup, including a symlink; no plaintext temporary file.
    fd,tmp=tempfile.mkstemp(prefix=".cdr-logical-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(blob)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(tmp,path,follow_symlinks=False)
        directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        os.unlink(tmp)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=("capture","verify","restore"))
    parser.add_argument("filename")
    parser.add_argument("--confirm-admin-stopped",action="store_true")
    parser.add_argument("--confirm-pristine-target",action="store_true")
    parser.add_argument("--expected-sha256")
    args=parser.parse_args(argv)
    try:
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}\.pbxcdr",args.filename) is not None)
        path=ARCHIVES/args.filename
        passphrase=read_regular(PASSPHRASE_FILE,1024).decode("utf-8").rstrip("\r\n")
        if args.command=="capture":
            require(not os.path.lexists(path))
            snapshot=capture()
            blob=encrypt(snapshot,passphrase)
            publish(path,blob)
        else:
            blob=read_regular(path,MAX_BYTES,protected=True)
            snapshot=decrypt(blob,passphrase)
            if args.command=="restore":
                require(args.confirm_admin_stopped and args.confirm_pristine_target
                        and args.expected_sha256==hashlib.sha256(blob).hexdigest())
                restore(snapshot)
        print(json.dumps({"status":"cdr-logical-"+args.command+"-complete","sha256":hashlib.sha256(blob).hexdigest(),
                          "records":len(snapshot["records"]),"highwater":snapshot["highwater"]}))
        return 0
    except (ValueError,OSError,TypeError,OverflowError,UnicodeError,ArchiveUnavailable,RecursionError):
        print(json.dumps({"status":"cdr-logical-refused-or-unconfirmed"}))
        return 1


if __name__=="__main__":
    raise SystemExit(main())
