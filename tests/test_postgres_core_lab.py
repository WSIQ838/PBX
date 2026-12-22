"""Core dialect bridge and fail-closed local directory behavior."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch
import os
import re
import hashlib
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from postgres_core_lab import FUNCTION_SHA256,AccountRow,Connection,PostgresCoreLabStore,PostgresCoreRuntimeLabStore,CoreUnavailable,MARKER
from store import Store

class CoreLabTests(unittest.TestCase):
    def test_bound_values_not_embedded_in_sql(self):
        raw=Mock()
        Connection(raw).execute("UPDATE settings SET data=? WHERE id=?",
                                ("quoted ' ? % data",1))
        raw.execute.assert_called_once_with("UPDATE settings SET data=%s WHERE id=%s",
                                            ("quoted ' ? % data",1))

    def test_named_and_positional_account_row(self):
        row=AccountRow(("username","enabled"),("test",1))
        self.assertEqual(tuple(row),("test",1))
        self.assertEqual(row[0],row["username"])
        self.assertEqual(dict(row),{"username":"test","enabled":1})

    def test_existing_sqlite_or_sidecar_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/"pbx.sqlite3-wal").touch()
            with self.assertRaises(CoreUnavailable):
                PostgresCoreLabStore(root,root/"generated",root/"secret")

    def test_sqlite_never_created_from_lab_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/MARKER).touch()
            with self.assertRaises(RuntimeError):
                Store(root,root/"generated")
            self.assertFalse((root/"pbx.sqlite3").exists())

    def test_runtime_first_selection_refuses_existing_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/"state").mkdir()
            (root/"state"/"foreign-file").touch()
            with self.assertRaises(CoreUnavailable):
                PostgresCoreRuntimeLabStore(root/"state",root/"generated",root/"secret")
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/"generated").mkdir()
            (root/"generated"/"current").touch()
            with self.assertRaises(CoreUnavailable):
                PostgresCoreRuntimeLabStore(root/"state",root/"generated",root/"secret")

    def test_runtime_factory_requires_explicit_safe_scope(self):
        from main import from_postgres_core_lab_env
        for env in ({},{"PBX_POSTGRES_CORE_LAB":"1","PBX_OIDC":"1"},
                    {"PBX_POSTGRES_CORE_LAB":"1","PBX_MESSAGING_MODE":"live"},
                    {"PBX_POSTGRES_CORE_LAB":"1","PBX_STATE_DIR":"/unexpected"}):
            with patch.dict(os.environ,env,clear=True):
                with self.assertRaises(RuntimeError):
                    from_postgres_core_lab_env()

    def test_schema_function_fingerprints_match_provisioning_source(self):
        schema=(Path(__file__).resolve().parents[1]/"tools/postgres_core_lab_schema.sql").read_text()
        bodies={name:hashlib.sha256(body.encode()).hexdigest() for name,body in
                re.findall(r"CREATE FUNCTION pbx_core\.(\w+)\(\).*?AS \$\$(.*?)\$\$;",schema,re.S)}
        self.assertEqual(bodies,FUNCTION_SHA256)
        self.assertEqual(len(bodies),5)

    def test_liveness_remains_independent_of_unavailable_storage(self):
        from main import create_app
        from config import Network
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            store=Store(root/"state",root/"generated")
            token="synthetic-admin-token-"+"a"*32
            client=TestClient(create_app(store,token,Network()))
            self.assertEqual(client.get("/livez").status_code,200)
            with patch.object(store,"read",side_effect=CoreUnavailable("private detail")):
                self.assertEqual(client.get("/livez").json(),{"status":"ok","component":"admin"})
                for path in ("/healthz","/readyz","/api/state"):
                    result=client.get(path,headers={"Authorization":"Bearer "+token})
                    self.assertEqual(result.status_code,503)
                    self.assertEqual(result.json(),{"detail":"PBX state unavailable"})

    def test_native_audit_allocates_id_under_transaction_lock(self):
        store=object.__new__(PostgresCoreLabStore)
        conn=Mock()
        conn.execute.return_value.fetchone.return_value=(1,)
        store.audit_event(conn,"synthetic",0)
        queries=[call.args[0] for call in conn.execute.call_args_list]
        self.assertIn("FOR UPDATE",queries[0])
        self.assertIn("COALESCE(MAX(id),0)+1",queries[1])
        self.assertIn("DELETE FROM audit",queries[2])
        self.assertNotIn("nextval",str(queries))

    def test_native_signer_refuses_malformed_identity_before_connect(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from postgres_core_audit import create_postgres_checkpoint
        with self.assertRaises(CoreUnavailable):
            create_postgres_checkpoint(Path("/not-a-real-secret"),Ed25519PrivateKey.generate(),"lab","bad-uuid")

    def test_uuid_rejected(self):
        for bad in ("invalid","AB123456-7890-4321-8765-ABCDEF012345",None):
            with self.assertRaises(CoreUnavailable):
                PostgresCoreLabStore.check_uuid(bad)
