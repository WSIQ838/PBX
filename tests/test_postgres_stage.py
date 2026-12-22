"""Offline control-plane migration constraints and typed integrity verification."""
from contextlib import closing,redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
sys.path.insert(0,str(ROOT/"tools"))
import postgres_stage as pg
from store import Store
from config import Configuration,Network
from main import create_app
from accounts import Accounts


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.store=Store(self.root/"state",self.root/"generated")
        self.path=self.store.path
        create_app(self.store,"a"*64,Network())
        with self.store.connect() as c:
            c.execute("INSERT INTO audit(at,action,revision,actor,subject) VALUES (?,?,?,?,?)",
                ("2026-12-21","test",0,"synthetic","line\nwith\tquotes ' \\ and Unicode é"))
            c.execute("INSERT INTO prompts VALUES (?,?,?)",("custom-test","test",0.125))
            c.execute("INSERT INTO accounts(username,display_name,department,role,extension,enabled,salt,password_hash) VALUES (?,?,?,?,?,?,?,?)",
                      ("test","Test","test","admin","",1,b"\x00\x01\xfe",b"\x00\x0a\xff"))
        self.path.chmod(0o600)
    def test_source_and_typed_script(self):
        before=self.path.read_bytes();snap=pg.snapshot(self.path)
        self.assertEqual(before,self.path.read_bytes())
        self.assertGreater(len(snap.tables),5)
        self.assertIn("account_sessions",{t.name for t in snap.tables})
        sql=pg.script(snap,"pbx_migration_test",True)
        self.assertIn('CREATE TABLE "pbx_migration_stage"."accounts"',sql)
        self.assertIn('"salt" bytea NOT NULL',sql)
        self.assertIn('"seconds" double precision NOT NULL',sql)
        self.assertIn(r"\\x0001fe",sql)
        self.assertIn("float8send(",sql)
        self.assertIn("string_agg(r,E'\\n' ORDER BY",sql)
        self.assertIn("Staging digest mismatch",sql)
        self.assertIn("REVOKE ALL ON SCHEMA",sql)
        self.assertNotIn("DROP ",sql)
        self.assertNotIn("CREATE TRIGGER",sql)
        self.assertTrue(sql.endswith("COMMIT;\n"))
        verify=pg.script(snap,"pbx_migration_test",False)
        self.assertTrue(verify.startswith("BEGIN READ ONLY;"))
        self.assertNotIn("CREATE TABLE",verify);self.assertNotIn("COPY ",verify)
    def test_data_and_schema_change_digest(self):
        first=pg.snapshot(self.path)
        with self.store.connect() as c:c.execute("UPDATE audit SET subject='changed'")
        next=pg.snapshot(self.path)
        self.assertNotEqual(first.manifest(),next.manifest())
        # Sorting by typed row representation preserves duplicate rows.
        cols=[pg.Column("x","TEXT",False,0)]
        self.assertEqual(pg.digest_rows([("a",),("b",)],cols),pg.digest_rows([("b",),("a",)],cols))
        self.assertNotEqual(pg.digest_rows([("a",),("a",)],cols),pg.digest_rows([("a",)],cols))
        self.assertNotEqual(pg.digest_rows([(None,)],cols),pg.digest_rows([("",)],cols))
    def test_refuses_unsanitized_and_unknown_schema(self):
        with self.store.connect() as c:c.execute("INSERT INTO account_sessions VALUES ('synthetic','test',1,1)")
        with self.assertRaises(pg.Refused):pg.snapshot(self.path)
        with self.store.connect() as c:
            c.execute("DELETE FROM account_sessions")
            c.execute("UPDATE accounts SET mfa_pending='pending'")
        with self.assertRaises(pg.Refused):pg.snapshot(self.path)
        with self.store.connect() as c:
            c.execute("UPDATE accounts SET mfa_pending=''")
            c.execute("CREATE TABLE unrelated(private TEXT)")
        with self.assertRaises(pg.Refused):pg.snapshot(self.path)
    def test_refuses_bad_type_and_nul(self):
        with self.store.connect() as c:c.execute("UPDATE audit SET revision='not-int'")
        with self.assertRaises(pg.Refused):pg.snapshot(self.path)
        with self.store.connect() as c:c.execute("UPDATE audit SET revision=0,subject=?",("bad\x00text",))
        with self.assertRaises(pg.Refused):pg.snapshot(self.path)
    def test_sidecars_permissions_wrong_application_and_symlink(self):
        self.path.chmod(0o644)
        with self.assertRaises(pg.Refused):pg.snapshot(self.path)
        self.path.chmod(0o600)
        sidecar=Path(str(self.path)+"-wal");sidecar.touch()
        with self.assertRaises(pg.Refused):pg.snapshot(self.path)
        sidecar.unlink()
        link=self.path.parent/"link";link.symlink_to(self.path)
        with self.assertRaises(pg.Refused):pg.snapshot(link)
        with self.store.connect() as c:c.execute("PRAGMA application_id=1")
        with self.assertRaises(ValueError):pg.snapshot(self.path)
    def test_explicit_local_target_and_sanitized_cli(self):
        base=["--source",str(self.path),"--confirm-offline-copy"]
        with patch.object(pg.subprocess,"run") as run,redirect_stdout(io.StringIO()) as output:
            self.assertEqual(pg.main(base+["preview"]),0);run.assert_not_called()
            self.assertFalse(json.loads(output.getvalue())["runtime_compatible"])
        with patch.object(pg.subprocess,"run") as run,patch.dict(os.environ,{"PGHOST":"bad","PGPASSWORD":"secret","PGOPTIONS":"bad"}),redirect_stdout(io.StringIO()) as output:
            run.return_value.returncode=0
            args=base+["stage","--database","pbx_migration_test","--user","pbx_test"]
            self.assertEqual(pg.main(args),1);run.assert_not_called()
            self.assertEqual(pg.main(args+["--confirm-isolated-target"]),0)
            call=run.call_args
            self.assertIn("127.0.0.1",call.args[0]);self.assertIn("-w",call.args[0])
            self.assertNotIn("PGPASSWORD",call.kwargs["env"])
            self.assertNotIn("PGHOST",call.kwargs["env"])
            self.assertNotIn("PGOPTIONS",call.kwargs["env"])
            self.assertNotIn("synthetic",output.getvalue())
            run.reset_mock()
            args[args.index("pbx_migration_test")]="production"
            self.assertEqual(pg.main(args+["--confirm-isolated-target"]),1)
            run.assert_not_called()
    def test_copy_and_canonical_escaping(self):
        self.assertEqual(pg.copy_field(None,"TEXT"),r"\N")
        self.assertEqual(pg.copy_field(r"\.","TEXT"),r"\\.")
        self.assertEqual(pg.copy_field("a\tb\nc\r","TEXT"),r"a\tb\nc\r")
        self.assertEqual(pg.field(b"\x00\xff","BLOB"),"B00ff")
        self.assertEqual(pg.field(-0.0,"REAL"),"R8000000000000000")
        self.assertEqual(pg.field("é","TEXT"),"Tc3a9")
        for value,kind in ((float("inf"),"REAL"),(float("nan"),"REAL"),(1.5,"INTEGER"),("1","INTEGER")):
            with self.assertRaises(pg.Refused):pg.field(value,kind)


if __name__=="__main__":unittest.main()
