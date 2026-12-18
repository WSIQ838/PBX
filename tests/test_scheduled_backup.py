from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from backup import decrypt_archive
from scheduled_backup import ScheduledBackup
from accounts import Accounts
from store import Store
from config import Configuration
from main import create_app
from fastapi.testclient import TestClient

class ScheduleTests(unittest.TestCase):
    def test_real_archive_due_retention_and_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);archive=root/"archives";archive.mkdir()
            secret=root/"secret";secret.write_text("test-password-for-backup-123456\n")
            store=Store(root/"state",root/"generated");Accounts(store)
            store.save(0,Configuration.model_validate({"extensions":[{"number":"101","name":"Desk","password":"sample-sip-password-1234"}]}))
            worker=ScheduledBackup(archive,secret,1,2)
            now=1700000000
            first=worker.run_once(store,now)
            self.assertEqual(decrypt_archive(first.read_bytes(),worker.passphrase()).source_revision,1)
            self.assertIsNone(worker.run_once(store,now+10))
            unrelated=archive/"manual.pbxbackup";unrelated.write_bytes(b"manual")
            second=worker.run_once(store,now+3601)
            with patch("scheduled_backup.create_backup",side_effect=OSError()):
                with self.assertRaises(OSError):worker.run_once(store,now+7202)
            self.assertTrue(first.exists());self.assertTrue(second.exists())
            third=worker.run_once(store,now+7202)
            self.assertFalse(first.exists());self.assertTrue(second.exists());self.assertTrue(third.exists());self.assertTrue(unrelated.exists())
            self.assertEqual(worker.status["status"],"ok")
            self.assertNotIn("password",str(worker.status))
    def test_settings_and_default_disabled(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store=Store(root/"state",root/"generated")
            token="test-"+("x"*40)
            from config import Network
            with TestClient(create_app(store,token,Network())) as client:
                self.assertEqual(client.get("/api/backup/schedule").status_code,401)
                self.assertEqual(client.get("/api/backup/schedule",headers={"Authorization":"Bearer "+token}).json()["enabled"],False)
            for interval,retain in [(0,2),(169,2),(1,1),(1,91)]:
                with self.assertRaises(ValueError):ScheduledBackup(root,root/"secret",interval,retain)
