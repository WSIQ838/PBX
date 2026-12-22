"""Independent archive drain never advances on unconfirmed receipts."""
import base64
from datetime import datetime,timezone,timedelta
import os
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from audit_drain import seed,drain,current_receipt,staged_record
from audit_archive import initialize,verify_archive
from audit_checkpoint import canonical,FORMAT,key_fingerprint
from audit_transport import stage

INSTANCE="audit-lab"

@unittest.skipUnless(hasattr(os,"geteuid"),"Linux protected collector filesystem")
class AuditDrainTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.spool=root/"spool";self.receipts=root/"receipts";self.archive=root/"archive"/"audit.sqlite3"
        for path in (self.spool,self.receipts,self.archive.parent):path.mkdir(mode=0o700)
        self.key=Ed25519PrivateKey.generate();self.pub=self.key.public_key();self.now=datetime.now(timezone.utc)
        self.initial=initialize(self.archive,self.doc(1,self.now),self.pub,INSTANCE,self.now)
    def doc(self,n,when,action="saved"):
        payload={"format":FORMAT,"instance":INSTANCE,"created_at":when.isoformat(),"key_fingerprint":key_fingerprint(self.pub),"revision":1,
                 "events":[{"id":i,"at":self.now.isoformat(),"action":action,"actor":"test","subject":"synthetic","revision":1} for i in range(1,n+1)]}
        return {"payload":payload,"signature":base64.b64encode(self.key.sign(canonical(payload))).decode("ascii")}
    def seed(self):
        return seed(self.archive,self.spool,self.receipts,self.pub,INSTANCE,self.initial["sequence"],self.initial["receipt_sha256"])
    def stage(self,n,offset,action="saved"):
        when=self.now+timedelta(seconds=offset)
        return stage(self.spool,canonical(self.doc(n,when,action)),self.pub,INSTANCE,when)
    def drain(self,remove=False):
        return drain(self.archive,self.spool,self.receipts,self.pub,INSTANCE,self.now+timedelta(seconds=10),remove)
    def test_explicit_seed_ordered_append_and_cleanup(self):
        with self.assertRaises(ValueError):self.drain()
        self.seed()
        with self.assertRaises(ValueError):self.seed()
        self.stage(3,2);self.stage(2,1)
        first=self.drain()
        self.assertEqual((first["sequence"],first["pending"],first["staged_copies_removed"]),(2,1,0))
        second=self.drain(remove=True)
        self.assertEqual((second["sequence"],second["pending"],second["staged_copies_removed"]),(3,0,2))
        self.assertEqual(list(self.spool.iterdir()),[])
        self.assertEqual(current_receipt(self.receipts,INSTANCE),(3,second["receipt_sha256"]))
        self.assertEqual(verify_archive(self.archive,self.pub,INSTANCE,3,second["receipt_sha256"])["sequence"],3)
        self.assertEqual(self.drain()["status"],"no-new-checkpoint")
    def test_unconfirmed_receipt_stops_future_processing(self):
        self.seed();self.stage(2,1)
        with patch("audit_drain.publish_receipt",side_effect=OSError("test failure")):
            with self.assertRaises(OSError):self.drain(remove=True)
        self.assertEqual(current_receipt(self.receipts,INSTANCE),(1,self.initial["receipt_sha256"]))
        self.assertEqual(verify_archive(self.archive,self.pub,INSTANCE,1,self.initial["receipt_sha256"])["sequence"],2)
        with self.assertRaises(ValueError):self.drain(remove=True)
        self.assertEqual(len(list(self.spool.iterdir())),1)
    def test_changed_overlap_and_external_scope_refused(self):
        with self.assertRaises(ValueError):
            seed(self.archive,self.spool,self.archive.parent,self.pub,INSTANCE,1,self.initial["receipt_sha256"])
        self.seed();self.stage(2,1,action="changed")
        with self.assertRaises(ValueError):self.drain(remove=True)
        self.assertEqual(verify_archive(self.archive,self.pub,INSTANCE,1,self.initial["receipt_sha256"])["sequence"],1)
        self.assertEqual(len(list(self.spool.iterdir())),1)
    def test_selected_checkpoint_revalidated_after_spool_scan(self):
        self.seed();self.stage(2,1)
        invoked=0
        def changed(path,key,instance):
            nonlocal invoked
            invoked+=1
            if invoked==2:path.write_bytes(b"changed after scan")
            return staged_record(path,key,instance)
        with patch("audit_drain.staged_record",side_effect=changed):
            with self.assertRaises(ValueError):self.drain(remove=True)
        self.assertEqual(invoked,2)
        self.assertEqual(verify_archive(self.archive,self.pub,INSTANCE,1,self.initial["receipt_sha256"])["sequence"],1)

    def test_stale_unknown_and_tampered_staging_refused(self):
        self.seed()
        self.stage(2,1)
        with self.assertRaises(ValueError):
            drain(self.archive,self.spool,self.receipts,self.pub,INSTANCE,self.now+timedelta(hours=1),True)
        file=next(self.spool.iterdir());file.write_bytes(b"tampered")
        with self.assertRaises(ValueError):self.drain(remove=True)
        self.assertTrue(file.exists())

if __name__=="__main__":unittest.main()
