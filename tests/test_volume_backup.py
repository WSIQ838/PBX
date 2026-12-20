"""Offline volume archive round trips, authentication and safe extraction."""
from pathlib import Path
import sys
import sqlite3
import tarfile
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from volume_backup import VOLUMES, backup, restore, checked_filter
from cryptography.exceptions import InvalidTag

PASSPHRASE="offline-volume-backup-test-passphrase"


class VolumeBackupTests(unittest.TestCase):
    def test_roundtrip_and_refusal_of_nonempty_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/"source";dst=root/"destination"
            for name in VOLUMES:
                (src/name).mkdir(parents=True);(dst/name).mkdir(parents=True)
                (src/name/"fixture").write_bytes(name.encode())
            with sqlite3.connect(src/"state"/"pbx.sqlite3") as c:
                c.executescript("CREATE TABLE settings(value TEXT); INSERT INTO settings VALUES ('test-data-only'); CREATE TABLE account_sessions(token TEXT); INSERT INTO account_sessions VALUES ('secret'); CREATE TABLE enrollments(token TEXT); INSERT INTO enrollments VALUES ('secret'); CREATE TABLE chat_messages(body TEXT); INSERT INTO chat_messages VALUES ('old private message'); CREATE TABLE chat_members(member TEXT); INSERT INTO chat_members VALUES ('old member');")
            (src/"generated"/"revision-1").mkdir()
            (src/"generated"/"revision-1"/"data").write_text("snapshot")
            (src/"generated"/"current").symlink_to("revision-1",target_is_directory=True)
            for filename in ("live-calls.json","recording-control.json"):
                (src/"telemetry"/filename).write_text("stale report")
            for dirname in ("live-call-requests","recording-delete-requests"):
                d=src/"generated"/dirname;d.mkdir();(d/"pending.json").write_text("stale request")
            archive=root/"test.pbxvolume"
            backup(src,archive,PASSPHRASE)
            self.assertNotIn(b"test-data-only",archive.read_bytes())
            with self.assertRaises(FileExistsError):
                backup(src,archive,PASSPHRASE)
            with self.assertRaises(InvalidTag):
                restore(dst,archive,"wrong-backup-passphrase")
            self.assertTrue(all(not list((dst/n).iterdir()) for n in VOLUMES))
            corrupted=root/"bad.pbxvolume"
            blob=archive.read_bytes();corrupted.write_bytes(blob[:-1]+bytes([blob[-1]^1]))
            with self.assertRaises(InvalidTag):restore(dst,corrupted,PASSPHRASE)
            self.assertTrue(all(not list((dst/n).iterdir()) for n in VOLUMES))
            restore(dst,archive,PASSPHRASE)
            for name in VOLUMES:
                self.assertEqual((dst/name/"fixture").read_bytes(),name.encode())
            self.assertEqual((dst/"generated"/"current"/"data").read_text(),"snapshot")
            self.assertTrue((dst/"generated"/"current").is_symlink())
            for filename in ("live-calls.json","recording-control.json"):
                self.assertFalse((dst/"telemetry"/filename).exists())
            for dirname in ("live-call-requests","recording-delete-requests"):
                self.assertFalse((dst/"generated"/dirname).exists())
            with sqlite3.connect(dst/"state"/"pbx.sqlite3") as c:
                self.assertEqual(c.execute("SELECT value FROM settings").fetchone()[0],"test-data-only")
                self.assertEqual(c.execute("SELECT COUNT(*) FROM account_sessions").fetchone()[0],0)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM enrollments").fetchone()[0],0)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM chat_messages").fetchone()[0],0)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM chat_members").fetchone()[0],0)
            with self.assertRaises(ValueError):restore(dst,archive,PASSPHRASE)

    def test_archive_member_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("../escape","/absolute","not-a-volume/file","state/../../escape"):
                with self.subTest(name=name),self.assertRaises(ValueError):
                    checked_filter(tarfile.TarInfo(name),tmp)
            link=tarfile.TarInfo("generated/current");link.type=tarfile.SYMTYPE;link.linkname="../state"
            with self.assertRaises(ValueError):checked_filter(link,tmp)
            link.linkname="/etc"
            with self.assertRaises(ValueError):checked_filter(link,tmp)

if __name__=="__main__":unittest.main()
