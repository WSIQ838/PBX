"""Offline volume archive round trips, authentication and safe extraction."""
from pathlib import Path
import sys
import sqlite3
import tarfile
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from volume_backup import VOLUMES, INBOX_VOLUME, backup, restore, checked_filter, verify_archive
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
                c.executescript("CREATE TABLE settings(value TEXT); INSERT INTO settings VALUES ('test-data-only'); CREATE TABLE account_sessions(token TEXT); INSERT INTO account_sessions VALUES ('secret'); CREATE TABLE enrollments(token TEXT); INSERT INTO enrollments VALUES ('secret'); CREATE TABLE chat_messages(body TEXT); INSERT INTO chat_messages VALUES ('old private message'); CREATE TABLE chat_members(member TEXT); INSERT INTO chat_members VALUES ('old member'); CREATE TABLE accounts(mfa_pending TEXT,mfa_pending_until INTEGER,private_call_journal TEXT); INSERT INTO accounts VALUES ('pending',1,'private observations');")
            (src/"generated"/"revision-1").mkdir()
            (src/"generated"/"revision-1"/"data").write_text("snapshot")
            (src/"generated"/"current").symlink_to("revision-1",target_is_directory=True)
            for filename in ("live-calls.json","recording-control.json","queue-hourly.json"):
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
            for filename in ("live-calls.json","recording-control.json","queue-hourly.json"):
                self.assertFalse((dst/"telemetry"/filename).exists())
            for dirname in ("live-call-requests","recording-delete-requests"):
                self.assertFalse((dst/"generated"/dirname).exists())
            with sqlite3.connect(dst/"state"/"pbx.sqlite3") as c:
                self.assertEqual(c.execute("SELECT value FROM settings").fetchone()[0],"test-data-only")
                self.assertEqual(c.execute("SELECT COUNT(*) FROM account_sessions").fetchone()[0],0)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM enrollments").fetchone()[0],0)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM chat_messages").fetchone()[0],0)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM chat_members").fetchone()[0],0)
                self.assertEqual(c.execute("SELECT private_call_journal FROM accounts").fetchone()[0],"{}")
            with self.assertRaises(ValueError):restore(dst,archive,PASSPHRASE)

    def test_inbox_scope_roundtrip_and_wrong_scope_before_extraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/"source";dst=root/"destination";legacy=root/"legacy"
            for name in VOLUMES+(INBOX_VOLUME,):
                (src/name).mkdir(parents=True);(dst/name).mkdir(parents=True)
                if name in VOLUMES:(legacy/name).mkdir(parents=True)
            with sqlite3.connect(src/"state"/"pbx.sqlite3") as c:
                c.execute("CREATE TABLE settings(value TEXT)")
            db=src/INBOX_VOLUME/"messages.sqlite3"
            with sqlite3.connect(db) as c:
                c.execute("CREATE TABLE inbox(fingerprint TEXT PRIMARY KEY, inserted INTEGER NOT NULL, received TEXT NOT NULL, sender TEXT NOT NULL, recipient TEXT NOT NULL, body TEXT NOT NULL, media_count INTEGER NOT NULL)")
                c.execute("INSERT INTO inbox VALUES('fixture',1,'2026-12-21','+15550100001','+15550100002','synthetic message',0)")
            archive=root/"eight.pbxvolume";core=root/"seven.pbxvolume"
            backup(src,archive,PASSPHRASE,include_inbox=True)
            backup(src,core,PASSPHRASE)
            verify_archive(archive,PASSPHRASE,include_inbox=True)
            verify_archive(core,PASSPHRASE)
            with self.assertRaises(ValueError):verify_archive(archive,PASSPHRASE)
            with self.assertRaises(ValueError):verify_archive(core,PASSPHRASE,include_inbox=True)
            with self.assertRaises(ValueError):restore(legacy,archive,PASSPHRASE)
            with self.assertRaises(ValueError):restore(dst,core,PASSPHRASE,include_inbox=True)
            self.assertTrue(all(not list((legacy/n).iterdir()) for n in VOLUMES))
            self.assertTrue(all(not list((dst/n).iterdir()) for n in VOLUMES+(INBOX_VOLUME,)))
            restore(dst,archive,PASSPHRASE,include_inbox=True)
            self.assertEqual((dst/INBOX_VOLUME/"messages.sqlite3").read_bytes(),db.read_bytes())
            self.assertNotIn(b"synthetic message",archive.read_bytes())

    def test_inbox_unclean_or_wrong_schema_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/"source"
            for n in VOLUMES+(INBOX_VOLUME,):(src/n).mkdir(parents=True)
            (src/"state"/"pbx.sqlite3").touch()
            db=src/INBOX_VOLUME/"messages.sqlite3"
            archive=root/"refused.pbxvolume"
            with sqlite3.connect(db) as c:c.execute("CREATE TABLE unrelated(value TEXT)")
            with self.assertRaises(ValueError):backup(src,archive,PASSPHRASE,include_inbox=True)
            db.unlink()
            with sqlite3.connect(db) as c:
                c.execute("CREATE TABLE inbox(fingerprint TEXT PRIMARY KEY, inserted INTEGER NOT NULL, received TEXT NOT NULL, sender TEXT NOT NULL, recipient TEXT NOT NULL, body TEXT NOT NULL, media_count INTEGER NOT NULL)")
            (src/INBOX_VOLUME/"messages.sqlite3-wal").touch()
            with self.assertRaises(ValueError):backup(src,archive,PASSPHRASE,include_inbox=True)
            self.assertFalse(archive.exists())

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
