"""Core SQLite version migration, legacy compatibility and future refusal."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
from config import Configuration
from schema import APPLICATION_ID,CORE_SCHEMA_VERSION
from store import Store

class SchemaTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.state=self.root/"state";self.state.mkdir()
        self.path=self.state/"pbx.sqlite3";self.generated=self.root/"generated"

    def versions(self):
        with sqlite3.connect(self.path) as c:
            return c.execute("PRAGMA application_id").fetchone()[0],c.execute("PRAGMA user_version").fetchone()[0]

    def test_new_and_idempotent_core_migration(self):
        s=Store(self.state,self.generated)
        self.assertEqual(self.versions(),(APPLICATION_ID,CORE_SCHEMA_VERSION))
        cfg=Configuration.model_validate({"extensions":[{"number":"101","name":"Lab","password":"x"*24}]})
        s.save(0,cfg)
        with s.connect() as c:
            ns=c.execute("SELECT namespace FROM calendar_identity").fetchone()[0]
        reopened=Store(self.state,self.generated)
        self.assertEqual(reopened.read()[0],1)
        self.assertEqual(reopened.read()[1].extensions[0].number,"101")
        with reopened.connect() as c:self.assertEqual(c.execute("SELECT namespace FROM calendar_identity").fetchone()[0],ns)

    def test_legacy_audit_upgrade_preserves_data(self):
        with sqlite3.connect(self.path) as c:
            c.execute("CREATE TABLE settings(id INTEGER PRIMARY KEY,revision INTEGER,data TEXT)")
            c.execute("INSERT INTO settings VALUES (1,7,?)",(Configuration().model_dump_json(),))
            c.execute("CREATE TABLE audit(id INTEGER PRIMARY KEY,at TEXT NOT NULL,action TEXT NOT NULL,revision INTEGER NOT NULL)")
            c.execute("INSERT INTO audit VALUES (1,'legacy','save',7)")
        s=Store(self.state,self.generated)
        self.assertEqual(self.versions(),(APPLICATION_ID,CORE_SCHEMA_VERSION))
        self.assertEqual(s.read()[0],7)
        with s.connect() as c:self.assertEqual(c.execute("SELECT * FROM audit").fetchall(),[(1,"legacy","save",7,"","")])

    def test_future_foreign_and_broken_state_refused_without_mutation(self):
        for app,version in ((APPLICATION_ID,CORE_SCHEMA_VERSION+1),(12345,0),(0,CORE_SCHEMA_VERSION)):
            with sqlite3.connect(self.path) as c:
                c.execute("PRAGMA application_id="+str(app));c.execute("PRAGMA user_version="+str(version))
            with self.assertRaises(ValueError):Store(self.state,self.generated)
            self.assertEqual(self.versions(),(app,version))
            with sqlite3.connect(self.path) as c:self.assertEqual(c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),[])
        self.path.unlink()
        with sqlite3.connect(self.path) as c:c.execute("CREATE TABLE unrelated(data TEXT)")
        with self.assertRaises(ValueError):Store(self.state,self.generated)
        self.assertEqual(self.versions(),(0,0))

    def test_future_full_volume_state_refused_before_revocation(self):
        from volume_backup import sanitize_restored_state
        with sqlite3.connect(self.path) as c:
            c.execute("PRAGMA application_id="+str(APPLICATION_ID))
            c.execute("PRAGMA user_version="+str(CORE_SCHEMA_VERSION+1))
            c.execute("CREATE TABLE account_sessions(token TEXT)")
            c.execute("INSERT INTO account_sessions VALUES('synthetic')")
        with self.assertRaises(ValueError):sanitize_restored_state(self.root)
        with sqlite3.connect(self.path) as c:
            self.assertEqual(c.execute("SELECT token FROM account_sessions").fetchall(),[("synthetic",)])
        self.assertEqual(self.versions(),(APPLICATION_ID,CORE_SCHEMA_VERSION+1))

    def test_invalid_config_rolls_back_upgrade(self):
        with sqlite3.connect(self.path) as c:
            c.execute("CREATE TABLE settings(id INTEGER PRIMARY KEY,revision INTEGER,data TEXT)")
            c.execute("INSERT INTO settings VALUES(1,1,'not-json')")
        with self.assertRaises(ValueError):Store(self.state,self.generated)
        self.assertEqual(self.versions(),(0,0))
        with sqlite3.connect(self.path) as c:
            self.assertEqual(c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),[("settings",)])

if __name__=="__main__":unittest.main()
