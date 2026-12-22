"""Scheduled offline full-volume archive publication, verification and safe retention."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from volume_backup import VOLUMES, verify_archive, restore
from scheduled_volume_backup import archive_once, lock_directory, read_passphrase
from cryptography.exceptions import InvalidTag
from unittest.mock import patch

SECRET="disposable-scheduled-volume-secret"


class ScheduledVolumeTests(unittest.TestCase):
    def fixture(self,root):
        source=root/"source";directory=root/"backups";directory.mkdir()
        for name in VOLUMES:(source/name).mkdir(parents=True)
        with sqlite3.connect(source/"state"/"pbx.sqlite3") as c:c.execute("CREATE TABLE settings(value TEXT)")
        (source/"generated"/"fixture").write_text("synthetic snapshot")
        secret=root/"passphrase";secret.write_text(SECRET+"\n")
        return source,directory,secret

    def test_verified_archive_and_prune_only_authentic_matching(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source,directory,secret=self.fixture(root)
            first=archive_once(source,directory,secret,"pbx-test",2,1700000000)
            first_path=directory/first["archive"]
            verify_archive(first_path,SECRET)
            second=archive_once(source,directory,secret,"pbx-test",2,1700000001)
            foreign=directory/"scheduled-pbx-test-20000101T000000Z-0000000000000000.pbxvolume";foreign.write_bytes(b"not an archive")
            manual=directory/"manual.pbxvolume";manual.write_bytes(b"keep")
            third=archive_once(source,directory,secret,"pbx-test",2,1700000002)
            self.assertTrue(third["verified"])
            self.assertEqual(third["pruned"],1)
            self.assertEqual(third["retention_skipped"],1)
            self.assertFalse(first_path.exists())
            self.assertTrue((directory/second["archive"]).is_file())
            self.assertTrue(foreign.is_file() and manual.is_file())
            target=directory/third["archive"]
            verify_archive(target,SECRET)
            with self.assertRaises(InvalidTag):verify_archive(target,"wrong-but-long-passphrase")
            fresh=root/"fresh"
            for name in VOLUMES:(fresh/name).mkdir(parents=True)
            restore(fresh,target,SECRET)
            self.assertEqual((fresh/"generated"/"fixture").read_text(),"synthetic snapshot")
            self.assertEqual(list(directory.glob(".pending-*")),[])

    def test_inbox_scope_retention_is_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source,directory,secret=self.fixture(root)
            (source/"inbound-messages").mkdir()
            with sqlite3.connect(source/"inbound-messages"/"messages.sqlite3") as c:
                c.execute("CREATE TABLE inbox(fingerprint TEXT PRIMARY KEY, inserted INTEGER NOT NULL, received TEXT NOT NULL, sender TEXT NOT NULL, recipient TEXT NOT NULL, body TEXT NOT NULL, media_count INTEGER NOT NULL)")
            core=archive_once(source,directory,secret,"pbx-test",0,1700000000)
            first=archive_once(source,directory,secret,"pbx-test",2,1700000001,include_inbox=True)
            second=archive_once(source,directory,secret,"pbx-test",2,1700000002,include_inbox=True)
            third=archive_once(source,directory,secret,"pbx-test",2,1700000003,include_inbox=True)
            self.assertEqual(third["pruned"],1)
            self.assertFalse((directory/first["archive"]).exists())
            self.assertTrue((directory/second["archive"]).exists())
            self.assertTrue((directory/core["archive"]).exists())
            self.assertTrue(third["archive"].startswith("scheduled8-"))
            verify_archive(directory/third["archive"],SECRET,include_inbox=True)

    def test_lock_and_publication_failure_preserves_old_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source,directory,secret=self.fixture(root)
            with lock_directory(directory,"pbx-test"):
                with self.assertRaises(BlockingIOError):archive_once(source,directory,secret,"pbx-test")
            first=archive_once(source,directory,secret,"pbx-test")
            with patch("scheduled_volume_backup.os.link",side_effect=OSError("filesystem does not allow hard links")):
                with self.assertRaises(OSError):archive_once(source,directory,secret,"pbx-test",2)
            self.assertTrue((directory/first["archive"]).is_file())
            self.assertEqual(len(list(directory.glob("*.pbxvolume"))),1)
            self.assertEqual(list(directory.glob(".pending-*")),[])
            for name,retain in (("../escape",0),("pbx-test",1),("pbx-test",91)):
                with self.assertRaises(ValueError):archive_once(source,directory,secret,name,retain)
            secret.write_text("bad\n")
            with self.assertRaises(ValueError):read_passphrase(secret)
            secret.unlink()
            (root/"other").write_text(SECRET)
            secret.symlink_to(root/"other")
            with self.assertRaises(OSError):read_passphrase(secret)

if __name__=="__main__":unittest.main()
