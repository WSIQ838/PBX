"""Synthetic offline source-to-native preparation; no PostgreSQL required."""
from pathlib import Path
import hashlib
import sys
import tempfile
import unittest
from unittest.mock import Mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
sys.path.insert(0,str(ROOT/"backend"))
from postgres_core_rehearsal import source_plan,exercise,Refused
from store import Store
from main import create_app
from config import Configuration,Network
from messaging import Messaging


class CoreRehearsalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.store=Store(root/"state",root/"generated")
        messages=Messaging(self.store,"preview","+12025550101",["+12025550102"],history=True)
        create_app(self.store,"synthetic-test-"+"a"*32,Network(),messaging=messages)
        self.store.save(0,Configuration.model_validate({
            "extensions":[{"number":"101","name":"Fixture","password":"synthetic-secret-password"}]}))

    def seed_attempts(self):
        with self.store.connect() as c:
            for rid in ("b"*32,"a"*32):
                c.execute("INSERT INTO message_attempts VALUES(?,?,?,?,?,?,?,?)",
                          (rid,123,"synthetic","+12025550102","preview","sms","","preview"))
                c.execute("INSERT INTO message_origins VALUES(?,?)",(rid,"+12025550101"))

    def test_order_and_digest_preserve_protected_source(self):
        self.seed_attempts()
        before=hashlib.sha256(self.store.path.read_bytes()).hexdigest()
        snap,tables,order,revision,cfg,digest,_=source_plan(self.store.path)
        self.assertEqual(order,["b"*32,"a"*32])
        self.assertEqual(revision,1)
        self.assertEqual(len(digest),64)
        self.assertEqual(cfg.extensions[0].number,"101")
        self.assertEqual(source_plan(self.store.path)[5],digest)
        self.assertEqual(hashlib.sha256(self.store.path.read_bytes()).hexdigest(),before)

    def test_refuse_live_history_or_unlinked_origin(self):
        self.seed_attempts()
        with self.store.connect() as c:
            c.execute("UPDATE message_attempts SET mode='live'")
        with self.assertRaises(Refused):source_plan(self.store.path)
        with self.store.connect() as c:
            c.execute("UPDATE message_attempts SET mode='preview'")
            c.execute("INSERT INTO message_origins VALUES(?,?)",("x"*32,"+12025550101"))
        with self.assertRaises(Refused):source_plan(self.store.path)

    def test_refuse_audit_gap_and_unrevoked_sessions(self):
        with self.store.connect() as c:
            c.execute("INSERT INTO audit VALUES(3,'time','fixture',1,'lab','')")
        with self.assertRaises(Refused):source_plan(self.store.path)
        with self.store.connect() as c:
            c.execute("DELETE FROM audit WHERE id=3")
            c.execute("INSERT INTO account_sessions VALUES('session','test',1,1)")
        with self.assertRaises(Refused):source_plan(self.store.path)

    def test_refuse_native_column_mismatch_before_writes(self):
        _,tables,order,_,cfg,_,_=source_plan(self.store.path)
        conn=Mock()
        store=Mock()
        # Simulate a pristine validation but a catalog with missing source columns.
        from unittest.mock import patch
        conn.execute.return_value.fetchall.return_value=[]
        with patch("postgres_core_rehearsal.PostgresCoreRuntimeLabStore.validate_first_selection"):
            with self.assertRaisesRegex(Refused,"column contract"):
                exercise(conn,store,tables,order,cfg)
        conn.executemany.assert_not_called()


if __name__=="__main__":unittest.main()
