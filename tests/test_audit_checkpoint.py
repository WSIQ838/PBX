"""Offline signature and overlap checks on a disposable SQLite store."""
import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from audit_checkpoint import create_checkpoint,verify,compare,generate_keys,load_private,load_public,read_document,MAX_RECORDS
from store import Store

class AuditCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();root=Path(self.tmp.name);self.root=root
        self.store=Store(root/"state",root/"generated")
        self.key=Ed25519PrivateKey.generate()
        self.event("first")
    def tearDown(self):self.tmp.cleanup()
    def event(self,action):
        with self.store.connect() as c:self.store.audit_event(c,action,0,"lab-operator","fixture")
    def snapshot(self):return create_checkpoint(self.store.path,self.key,"pbx-lab")
    def checked(self,doc):return verify(doc,self.key.public_key(),"pbx-lab")
    def test_signed_exact_snapshot_and_tamper(self):
        doc=self.snapshot();data=self.checked(doc)
        self.assertEqual(data["events"][0]["action"],"first")
        self.assertNotIn("PRIVATE KEY",json.dumps(doc))
        bad=copy.deepcopy(doc);bad["payload"]["events"][0]["action"]="altered"
        with self.assertRaises(InvalidSignature):self.checked(bad)
        with self.assertRaises(ValueError):verify(doc,Ed25519PrivateKey.generate().public_key(),"pbx-lab")
        with self.assertRaises(ValueError):verify(doc,self.key.public_key(),"wrong")
        duplicate=self.root/"duplicate.json";duplicate.write_text('{"payload":{},"payload":{}}')
        with self.assertRaisesRegex(ValueError,"Duplicate"):read_document(duplicate)
    def test_compare_append_changes_missing_and_rollback(self):
        old=self.checked(self.snapshot());self.event("second")
        new=self.checked(self.snapshot())
        self.assertEqual(compare(old,new)["overlap"],1)
        modified=copy.deepcopy(new);modified["events"][0]["subject"]="modified"
        with self.assertRaisesRegex(ValueError,"changed"):compare(old,modified)
        truncated=copy.deepcopy(new);truncated["events"].pop(0)
        with self.assertRaisesRegex(ValueError,"disappeared"):compare(old,truncated)
        with self.assertRaises(ValueError):compare(new,old)
    def test_retention_and_no_overlap(self):
        old=self.checked(self.snapshot())
        with self.store.connect() as c:
            for _ in range(MAX_RECORDS):self.store.audit_event(c,"fill",0,"lab","")
        new=self.checked(self.snapshot())
        self.assertEqual(len(new["events"]),MAX_RECORDS)
        self.assertEqual(compare(old,new)["status"],"no-overlap")
        with self.store.connect() as c:c.execute("DELETE FROM audit WHERE id=800")
        with self.assertRaisesRegex(ValueError,"gap"):self.snapshot()
    def test_keygen_refuses_overwrite_and_signs(self):
        private=self.root/"private.pem";public=self.root/"public.pem"
        fp=generate_keys(private,public)
        self.assertEqual(len(fp),64)
        self.assertEqual(private.stat().st_mode&0o777,0o600)
        with self.assertRaises(FileExistsError):generate_keys(private,public)
        doc=create_checkpoint(self.store.path,load_private(private),"pbx-lab")
        self.assertEqual(verify(doc,load_public(public),"pbx-lab")["key_fingerprint"],fp)
        with self.assertRaises(ValueError):create_checkpoint(self.store.path,self.key,"bad label")
