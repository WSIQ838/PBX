"""Core dialect bridge and fail-closed local directory behavior."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch
import os
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from postgres_core_lab import AccountRow,Connection,PostgresCoreLabStore,PostgresCoreRuntimeLabStore,CoreUnavailable,MARKER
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

    def test_uuid_rejected(self):
        for bad in ("invalid","AB123456-7890-4321-8765-ABCDEF012345",None):
            with self.assertRaises(CoreUnavailable):
                PostgresCoreLabStore.check_uuid(bad)
