"""Independent archive tests use synthetic signed audit records only."""
import base64
from datetime import datetime, timezone, timedelta
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from audit_archive import initialize, append, verify_archive
from audit_checkpoint import canonical, key_fingerprint, FORMAT

NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)
INSTANCE = "lab-pbx"


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "archive.sqlite3"
        self.key = Ed25519PrivateKey.generate()
        self.pub = self.key.public_key()

    def doc(self, first, last, created=NOW, action="save", key=None):
        key = key or self.key
        payload = {"format": FORMAT, "instance": INSTANCE, "created_at": created.isoformat(),
                   "key_fingerprint": key_fingerprint(key.public_key()), "revision": 1,
                   "events": [{"id": i, "at": NOW.isoformat(), "action": action, "actor": "lab",
                               "subject": "synthetic", "revision": 1} for i in range(first, last+1)]}
        return {"payload": payload, "signature": base64.b64encode(key.sign(canonical(payload))).decode()}

    def initial(self):
        return initialize(self.path, self.doc(1, 2), self.pub, INSTANCE, NOW)

    def test_chain_replay_overlap_and_external_anchor(self):
        first = self.initial()
        next_time = NOW + timedelta(minutes=1)
        doc = self.doc(1, 3, next_time)
        second = append(self.path, doc, self.pub, INSTANCE, first["sequence"], first["receipt_sha256"], next_time)
        self.assertEqual(second["sequence"], 2)
        self.assertNotEqual(first["receipt_sha256"], second["receipt_sha256"])
        replay = append(self.path, doc, self.pub, INSTANCE, second["sequence"], second["receipt_sha256"], next_time)
        self.assertEqual(replay["status"], "already-accepted")
        for anchor in (first, second):
            final = verify_archive(self.path, self.pub, INSTANCE, anchor["sequence"], anchor["receipt_sha256"])
            self.assertEqual(final["receipt_sha256"], second["receipt_sha256"])
        with self.assertRaises(ValueError):
            verify_archive(self.path, self.pub, INSTANCE, 2, "f"*64)
        with self.assertRaises(ValueError):
            verify_archive(self.path, self.pub, INSTANCE, 3, "f"*64)

    def test_freshness_missing_overlap_changed_and_rollback_rejected(self):
        first = self.initial()
        t = NOW + timedelta(minutes=1)
        for bad in (self.doc(1, 3, t, "changed"), self.doc(1003, 1004, t),
                    self.doc(1, 1, t), self.doc(1, 3, NOW),
                    self.doc(1, 3, NOW-timedelta(hours=1)),
                    self.doc(1, 3, NOW+timedelta(hours=1))):
            with self.assertRaises(ValueError):
                append(self.path, bad, self.pub, INSTANCE, 1, first["receipt_sha256"], t)
        with self.assertRaises(ValueError):
            append(self.path, self.doc(1, 3, t, key=Ed25519PrivateKey.generate()), self.pub, INSTANCE, 1, first["receipt_sha256"], t)
        self.assertEqual(verify_archive(self.path,self.pub,INSTANCE,1,first["receipt_sha256"])["sequence"],1)
        with self.assertRaises(FileExistsError):
            initialize(self.path,self.doc(1,3,t),self.pub,INSTANCE,t)

    def test_sql_mutation_and_truncation_detection(self):
        first = self.initial()
        t = NOW + timedelta(minutes=1)
        second = append(self.path,self.doc(1,3,t),self.pub,INSTANCE,1,first["receipt_sha256"],t)
        with sqlite3.connect(self.path) as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM checkpoints WHERE sequence=2")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE checkpoints SET receipt_hash='wrong' WHERE sequence=2")
            # Simulate compromised storage owner who disables the guard.
            conn.execute("DROP TRIGGER no_checkpoint_deletes")
            conn.execute("DELETE FROM checkpoints WHERE sequence=2")
        with self.assertRaises(ValueError):
            verify_archive(self.path,self.pub,INSTANCE,2,second["receipt_sha256"])
        with self.assertRaises(ValueError):
            append(self.path,self.doc(1,4,t+timedelta(minutes=1)),self.pub,INSTANCE,2,second["receipt_sha256"],t+timedelta(minutes=1))

    def test_no_implicit_baseline_and_tamper(self):
        with self.assertRaises(ValueError):
            append(self.path,self.doc(1,2),self.pub,INSTANCE,1,"f"*64,NOW)
        with self.assertRaises(ValueError):
            initialize(self.path,self.doc(1,0),self.pub,INSTANCE,NOW)
        self.assertFalse(self.path.exists())
        first = self.initial()
        with sqlite3.connect(self.path) as conn:
            conn.execute("DROP TRIGGER no_checkpoint_updates")
            conn.execute("UPDATE checkpoints SET receipt_hash=? WHERE sequence=1", ("a"*64,))
        with self.assertRaises(ValueError):
            verify_archive(self.path,self.pub,INSTANCE,1,first["receipt_sha256"])


if __name__ == "__main__":
    unittest.main()
