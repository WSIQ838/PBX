"""Protected branch snapshot staging, exact selection and rollback."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
import branch_lifecycle as lifecycle


def config(suffix="a"):
    return {"core_ip":"10.77.89.1","vpn_ip":"10.77.90.1","lan_ip":"10.77.91.1","lan_cidr":"10.77.91.0/24",
            "phones":[{"number":"101","desk_password":suffix*48,"core_password":"b"*48,"allowed_targets":["102"]}]}


@unittest.skipUnless(lifecycle.fcntl is not None,"Linux lifecycle")
class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.source=self.root/"private.json"
        self.life=lifecycle.Lifecycle(self.root/"lifecycle")
        self.write_source(config())

    def write_source(self,value):
        self.source.write_text(json.dumps(value));self.source.chmod(0o600)

    def stage(self,suffix="a"):
        self.write_source(config(suffix))
        return self.life.stage(self.source)["snapshot"]

    def test_stage_select_checked_generation_and_rollback(self):
        first=self.stage()
        self.assertEqual(self.life.status()["generation"],0)
        self.assertFalse(self.life.status()["running_engine_verified"])
        self.assertIsNone(self.life.status()["current"])
        with self.assertRaises(ValueError):self.life.current_path()
        with self.assertRaises(ValueError):self.life.select(first,0,False)
        result=self.life.select(first,0,True)
        self.assertEqual(result["status"],"selected-not-applied")
        self.assertEqual(self.life.current_path().name,first)
        old=(self.life.current_path()/"pjsip.conf").read_bytes()
        second=self.stage("c")
        self.assertEqual(self.life.current_path().name,first)
        with self.assertRaises(ValueError):self.life.select(second,0,True)
        self.assertEqual((self.life.current_path()/"pjsip.conf").read_bytes(),old)
        selected=self.life.select(second,1,True)
        self.assertEqual(selected["previous"],first)
        with self.assertRaises(ValueError):self.life.remove(first,2,True)
        with self.assertRaises(ValueError):self.life.remove(second,2,True)
        result=self.life.rollback(2,True)
        self.assertEqual(result["current"],first)
        self.assertEqual(result["previous"],second)
        self.assertEqual((self.life.current_path()/"pjsip.conf").read_bytes(),old)
        self.assertFalse(self.life.status()["running_engine_verified"])
        self.assertEqual(self.life.status()["generation"],3)

    def test_no_secret_or_digest_in_public_status_and_file_permissions(self):
        ident=self.stage()
        status=json.dumps(self.life.status())
        for secret in ("a"*48,"b"*48,"pjsip.conf","password","hashes","10.77."):
            self.assertNotIn(secret,status)
        folder=self.life.snapshots/ident
        self.assertEqual(set(p.name for p in folder.iterdir()),{"pjsip.conf","extensions.conf","manifest.json"})
        for file in folder.iterdir():self.assertEqual(file.stat().st_mode&0o777,0o600)
        self.assertEqual(folder.stat().st_mode&0o777,0o700)
        self.life.select(ident,0,True)
        self.assertEqual(self.life.selection.stat().st_mode&0o777,0o600)
        # Runtime group-read-only access is allowed without loosening write/other permissions.
        (folder/"pjsip.conf").chmod(0o640)
        self.assertEqual(self.life.current_path(),folder)
        (folder/"pjsip.conf").chmod(0o660)
        with self.assertRaises(ValueError):self.life.current_path()

    def test_drift_rejected_and_recover_valid_previous(self):
        a=self.stage();self.life.select(a,0,True)
        b=self.stage("c");self.life.select(b,1,True)
        target=self.life.snapshots/b/"pjsip.conf"
        target.write_text(target.read_text()+"; accidental drift\n")
        status=self.life.status()
        self.assertEqual(status["status"],"selected-snapshot-invalid")
        self.assertFalse(status["current_verified"])
        self.assertTrue(status["previous_verified"])
        with self.assertRaises(ValueError):self.life.current_path()
        other=self.stage("d")
        with self.assertRaises(ValueError):self.life.select(other,2,True)
        recovered=self.life.rollback(2,True)
        self.assertEqual(recovered["current"],a)
        self.assertIsNone(recovered["previous"])
        self.assertEqual(self.life.current_path().name,a)

    def test_remove_only_valid_unselected_with_confirmation(self):
        a=self.stage();self.life.select(a,0,True)
        b=self.stage("c")
        with self.assertRaises(ValueError):self.life.remove(b,0,True)
        with self.assertRaises(ValueError):self.life.remove(b,1,False)
        self.assertEqual(self.life.remove(b,1,True)["status"],"removed")
        self.assertFalse((self.life.snapshots/b).exists())
        self.assertEqual(self.life.current_path().name,a)
        with self.assertRaises(ValueError):self.life.select("../escape",1,True)

    def test_malformed_input_and_symlink_refused(self):
        self.source.chmod(0o644)
        with self.assertRaises(ValueError):self.life.stage(self.source)
        self.source.chmod(0o600)
        self.source.write_text('{"core_ip":"10.0.0.1","core_ip":"8.8.8.8"}')
        with self.assertRaises(ValueError):self.life.stage(self.source)
        self.assertEqual(len(list(self.life.snapshots.iterdir())),0)
        ident=self.stage()
        folder=self.life.snapshots/ident
        target=folder/"extensions.conf"
        data=target.read_bytes();target.unlink()
        outside=self.root/"outside";outside.write_bytes(data);outside.chmod(0o600);target.symlink_to(outside)
        with self.assertRaises(OSError):self.life.select(ident,0,True)
        self.assertFalse(self.life.status()["snapshots"][0]["valid"])
        with self.assertRaises(OSError):self.life.stage(self.root/"missing-file")

    def test_corrupt_selection_fails_closed_and_cli_output_sanitized(self):
        ident=self.stage();self.life.select(ident,0,True)
        self.life.selection.write_text('{"format":1,"generation":1,"current":"../unsafe","previous":null}')
        with self.assertRaises(ValueError):self.life.status()
        with self.assertRaises(ValueError):self.life.current_path()
        output=io.StringIO()
        with redirect_stdout(output):code=lifecycle.main(["--root",str(self.life.root),"current-path"])
        self.assertEqual(code,1)
        self.assertEqual(json.loads(output.getvalue()),{"status":"branch-lifecycle-refused","exit_code":1})


if __name__=="__main__":unittest.main()
