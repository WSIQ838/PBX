"""Protected durable core import planning and fail-closed state publication."""
import base64
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
sys.path.insert(0,str(ROOT/"backend"))
from postgres_core_import import preview,durable_import,stage,Refused,RECEIPT
from postgres_core_lab import CoreUnavailable,PostgresCoreLabStore,IMPORT_PENDING,MARKER
from store import Store
from main import create_app
from config import Configuration,Network

UUID="a1111111-2222-4333-8444-555555555555"

def fixture(root):
    store=Store(root/"source",root/"source-generated")
    create_app(store,"synthetic-offline-import-"+("a"*32),Network())
    wav=io.BytesIO()
    with wave.open(wav,"wb") as stream:
        stream.setparams((1,2,8000,0,"NONE","not compressed"))
        stream.writeframes(bytes(800))
    identifier=store.upload_prompt("Synthetic recording",base64.b64encode(wav.getvalue()).decode())
    store.save(0,Configuration.model_validate({
        "extensions":[{"number":"101","name":"Fixture","password":"synthetic-secret-password"}],
        "auto_attendants":[{"number":"201","name":"Menu","prompt":identifier,
                            "choices":[{"digit":"1","destination":"101"}],"fallback":"101"}]}))
    return store,identifier

class ImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.source,self.identifier=fixture(self.root)
        self.file=self.source.prompts/(self.identifier+".wav")

    def test_preview_binds_media_source_and_target_identity(self):
        before=hashlib.sha256(self.source.path.read_bytes()).hexdigest()
        result=preview(self.source.path,UUID)
        self.assertEqual(result["greetings"],1)
        self.assertEqual(result["source_revision"],1)
        self.assertEqual(preview(self.source.path,UUID),result)
        self.assertNotEqual(preview(self.source.path,"b1111111-2222-4333-8444-555555555555")["plan_digest"],result["plan_digest"])
        self.assertEqual(hashlib.sha256(self.source.path.read_bytes()).hexdigest(),before)
        self.assertFalse((self.root/"target").exists())

    def test_refuse_wrong_digest_and_existing_or_overlapping_target(self):
        target=self.root/"target"
        with self.assertRaises(Refused):
            durable_import(self.source.path,None,UUID,target,"wrong")
        self.assertFalse(target.exists())
        digest=preview(self.source.path,UUID)["plan_digest"]
        with self.assertRaises(Refused):
            durable_import(self.source.path,None,UUID,self.source.directory/"nested",digest)
        target.mkdir()
        with self.assertRaises(FileExistsError):
            durable_import(self.source.path,None,UUID,target,digest)
        self.assertFalse((target/IMPORT_PENDING).exists())

    def test_refuse_missing_extra_symlink_and_tampered_media(self):
        data=self.file.read_bytes()
        self.file.unlink()
        with self.assertRaises(Refused):preview(self.source.path,UUID)
        self.file.write_bytes(data)
        self.file.chmod(0o600)
        extra=self.source.prompts/"unexpected.wav"
        extra.touch()
        with self.assertRaises(Refused):preview(self.source.path,UUID)
        extra.unlink()
        self.file.chmod(0o644)
        with self.assertRaises(Refused):preview(self.source.path,UUID)
        self.file.chmod(0o600)
        self.file.write_bytes(data[:-2]+b"\x01\x00")
        with self.assertRaises(Refused):preview(self.source.path,UUID)
        self.file.unlink()
        outside=self.root/"outside.wav"
        outside.write_bytes(data)
        self.file.symlink_to(outside)
        with self.assertRaises(OSError):preview(self.source.path,UUID)

    def test_refuse_symlink_source_or_target_ancestry(self):
        alias=self.root/"alias"
        alias.symlink_to(self.source.directory,target_is_directory=True)
        with self.assertRaises(Refused):preview(alias/"pbx.sqlite3",UUID)
        digest=preview(self.source.path,UUID)["plan_digest"]
        with self.assertRaises(Refused):
            durable_import(self.source.path,None,UUID,alias/"target",digest)

    def test_failure_leaves_protected_pending_and_blocks_both_stores(self):
        target=self.root/"target"
        digest=preview(self.source.path,UUID)["plan_digest"]
        with patch("postgres_core_import.RehearsalConnection",side_effect=CoreUnavailable("synthetic unavailable")):
            with self.assertRaises(CoreUnavailable):
                durable_import(self.source.path,None,UUID,target,digest)
        self.assertEqual((target/IMPORT_PENDING).read_text().strip(),digest)
        self.assertEqual((target/"prompts"/self.file.name).read_bytes(),self.file.read_bytes())
        self.assertEqual((target/IMPORT_PENDING).stat().st_mode&0o777,0o600)
        self.assertFalse((target/MARKER).exists())
        self.assertFalse((target/RECEIPT).exists())
        with self.assertRaises(RuntimeError):Store(target,self.root/"generated")
        with self.assertRaises(CoreUnavailable):PostgresCoreLabStore(target,self.root/"generated",self.root/"password")
        self.assertFalse((target/"pbx.sqlite3").exists())

if __name__=="__main__":unittest.main()
