"""Logical snapshot format, protected publication and state-binding tests."""
from copy import deepcopy
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
import postgres_cdr_logical as logical
from postgres_cdr import MARKER, marker_bytes

INSTANCE="ab123456-7890-4321-8765-abcdef012345"
PASSWORD="a separate long test passphrase"


def snapshot():
    return dict(version=1,instance=INSTANCE,created=1797890000,highwater=7,
                cursor=dict(logical.CURSOR_INITIAL,position=10,device=1,inode=2,
                            prefix_length=2,prefix_hash="a"*64,invalid=3),
                receipt=None,records=[[2,"a"*64,"2026-12-20 05:00:00","100","101","internal",20,15,"ANSWERED","call-é"]])


class LogicalTests(unittest.TestCase):
    def test_envelope_authentication_and_exact_data(self):
        source=snapshot()
        blob=logical.encrypt(source,PASSWORD)
        self.assertNotIn(b"ANSWERED",blob)
        self.assertEqual(logical.decrypt(blob,PASSWORD),source)
        with self.assertRaises(ValueError):
            logical.decrypt(blob,PASSWORD+"wrong")
        with self.assertRaises(ValueError):
            logical.decrypt(blob[:-1]+bytes([blob[-1]^1]),PASSWORD)

    def test_strict_row_cursor_receipt_and_highwater(self):
        variants=[]
        for key,value in (("version",True),("highwater",1),("instance","wrong"),("extra",1)):
            candidate=snapshot()
            candidate[key]=value
            variants.append(candidate)
        candidate=snapshot()
        candidate["records"].append([3,*candidate["records"][0][1:]])
        variants.append(candidate)
        candidate=snapshot()
        candidate["cursor"]["prefix_hash"]=""
        variants.append(candidate)
        candidate=snapshot()
        candidate["records"][0][7]=21
        variants.append(candidate)
        candidate=snapshot()
        candidate["receipt"]={"id":1}
        variants.append(candidate)
        for bad in variants:
            with self.subTest(bad=bad):
                with self.assertRaises((ValueError,RuntimeError)):
                    logical.validate(bad)

    def test_state_binding_and_original_receipt(self):
        with tempfile.TemporaryDirectory() as folder:
            state=Path(folder)
            data=snapshot()
            with self.assertRaises(ValueError):
                logical.require_state(state,data)
            (state/MARKER).write_bytes(marker_bytes(INSTANCE))
            logical.require_state(state,data)
            original=state/"cdr-archive.sqlite3"
            original.write_bytes(b"prior")
            original.chmod(0o600)
            with self.assertRaises(ValueError):
                logical.require_state(state,data)
            data["receipt"]=dict(id=1,source_sha256=hashlib.sha256(b"prior").hexdigest(),
                                 rows_sha256="b"*64,record_count=1,source_highwater=2,instance=INSTANCE,imported_at=123)
            logical.require_state(state,logical.validate(data))
            original.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                logical.require_state(state,data)

    def test_exclusive_protected_publication(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"archive.pbxcdr"
            logical.publish(path,b"encrypted")
            self.assertEqual(logical.read_regular(path,100,True),b"encrypted")
            self.assertEqual(path.stat().st_mode&0o777,0o600)
            with self.assertRaises(FileExistsError):
                logical.publish(path,b"replacement")
            self.assertEqual(path.read_bytes(),b"encrypted")
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                logical.read_regular(path,100,True)
            link=path.with_name("link.pbxcdr")
            link.symlink_to(path)
            with self.assertRaises(OSError):
                logical.read_regular(link,100)

    def test_restore_requires_expected_archive_and_confirmation(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder)
            secret=base/"secret"
            secret.write_text(PASSWORD)
            blob=logical.encrypt(snapshot(),PASSWORD)
            logical.publish(base/"test.pbxcdr",blob)
            with patch.object(logical,"ARCHIVES",base),patch.object(logical,"PASSPHRASE_FILE",secret),patch.object(logical,"restore") as restore:
                self.assertEqual(logical.main(["restore","test.pbxcdr"]),1)
                self.assertEqual(logical.main(["restore","test.pbxcdr","--confirm-admin-stopped","--confirm-pristine-target","--expected-sha256","wrong"]),1)
                restore.assert_not_called()
                self.assertEqual(logical.main(["restore","test.pbxcdr","--confirm-admin-stopped","--confirm-pristine-target","--expected-sha256",hashlib.sha256(blob).hexdigest()]),0)
                restore.assert_called_once_with(snapshot())


if __name__=="__main__":
    unittest.main()
