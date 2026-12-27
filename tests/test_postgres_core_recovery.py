"""Synthetic archive authentication, typed recovery and fail-closed publication."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"tools"),str(ROOT/"backend"),str(ROOT/"tests")]
from postgres_core_recovery import (pack,unpack,seal,unseal,preview,restore,protected_file,
                                    sanitize,Refused,MARKER,IMPORT_PENDING,CoreUnavailable)
from postgres_core_rehearsal import source_plan
from postgres_core_import import media_plan
from test_postgres_core_import import fixture,UUID
from messaging import Messaging
from store import Store
from postgres_core_lab import PostgresCoreLabStore
from postgres_stage import Column

TARGET="b1111111-2222-4333-8444-555555555555"
PHRASE="synthetic-local-recovery-archive-password"

class LogicalRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.source,self.prompt=fixture(self.root)
        Messaging(self.source,"preview","+12025550101",["+12025550102"],history=True)
        with self.source.connect() as c:
            for rid in ("b"*32,"a"*32):
                c.execute("INSERT INTO message_attempts VALUES(?,?,?,?,?,?,?,?)",
                    (rid,123,"synthetic","+12025550102","preview","sms","","preview"))
                c.execute("INSERT INTO message_origins VALUES(?,?)",(rid,"+12025550101"))
        _,self.tables,self.order,*_=source_plan(self.source.path)
        _,_,self.files=media_plan(self.source.path,self.tables)
        self.payload=pack(self.tables,self.order,self.files,UUID)

    def archive(self):
        path=self.root/"recovery.pbxcore"
        path.write_bytes(seal(self.payload,PHRASE));path.chmod(0o600)
        return path

    def test_authenticated_typed_roundtrip_and_preview(self):
        path=self.archive()
        payload,(tables,order,revision,cfg,files)=unseal(path.read_bytes(),PHRASE)
        self.assertEqual(payload,self.payload)
        self.assertEqual(order,["b"*32,"a"*32]);self.assertEqual(revision,1)
        self.assertEqual({n:t.digest for n,t in tables.items()},{n:t.digest for n,t in self.tables.items()})
        self.assertEqual(files[self.prompt+".wav"][0],self.files[self.prompt+".wav"][0])
        self.assertNotIn(b"synthetic-secret-password",path.read_bytes())
        result=preview(path,PHRASE,TARGET)
        self.assertEqual(result["source_uuid"],UUID);self.assertEqual(result["target_uuid"],TARGET)
        self.assertEqual(result["greetings"],1)
        self.assertEqual(preview(path,PHRASE,TARGET),result)
        for target in (UUID,):
            with self.assertRaises(Refused):preview(path,PHRASE,target)

    def test_unauthenticated_and_modified_archives_refused(self):
        path=self.archive();blob=path.read_bytes()
        for raw,phrase in ((blob,"incorrect-local-recovery-password"),(blob[:-1]+bytes([blob[-1]^1]),PHRASE)):
            with self.assertRaises(Refused):unseal(raw,phrase)
        with self.assertRaises(Refused):unseal(b"unknown",PHRASE)
        path.chmod(0o644)
        with self.assertRaises(Refused):protected_file(path,96*1024*1024)

    def test_invalid_typed_data_and_revocable_tables_refused(self):
        for change in ("digest","duplicate","greeting","order","session","width"):
            payload=copy.deepcopy(self.payload)
            if change=="digest":payload["tables"][0]["digest"]="0"*64
            elif change=="duplicate":payload["tables"][1]=payload["tables"][0]
            elif change=="greeting":payload["greetings"]={}
            elif change=="order":payload["order"].reverse();payload["order"].append(payload["order"][0])
            elif change=="session":
                table=next(t for t in payload["tables"] if t["name"]=="account_sessions")
                table["rows"]=["T61|T62|I1|I1"]
                from postgres_stage import digest_rows
                table["digest"]=digest_rows([("a","b",1,1)],[Column(c["name"],c["kind"],c["required"],0) for c in table["columns"]])
            elif change=="width":
                table=next(t for t in payload["tables"] if t["name"]=="settings")
                table["rows"]=["I1"]
            with self.subTest(change=change),self.assertRaises((Refused,ValueError,KeyError)):unpack(payload)

    def test_sanitize_ephemeral_claim_and_mfa_without_source_mutation(self):
        cols=[Column("mfa_pending","TEXT",True,0),Column("mfa_pending_until","INTEGER",True,0),
              Column("private_call_journal","TEXT",True,0)]
        original=("mfa-pending",100,"private observations")
        self.assertEqual(sanitize("accounts",cols,original),("",0,"{}"));self.assertEqual(original,("mfa-pending",100,"private observations"))
        cols=[Column("claimed_at","INTEGER",False,0),Column("claimed_revision","INTEGER",False,0)]
        self.assertEqual(sanitize("device_inventory",cols,(100,1)),(None,None))

    def test_wrong_plan_no_write_and_interruption_blocks_both_stores(self):
        path=self.archive();target=self.root/"restored"
        with self.assertRaises(Refused):restore(path,PHRASE,None,TARGET,target,"wrong")
        self.assertFalse(target.exists())
        result=preview(path,PHRASE,TARGET)
        with patch("postgres_core_recovery.RehearsalConnection",side_effect=CoreUnavailable("fixture outage")):
            with self.assertRaises(CoreUnavailable):restore(path,PHRASE,None,TARGET,target,result["plan_digest"])
        self.assertTrue((target/IMPORT_PENDING).exists());self.assertFalse((target/MARKER).exists())
        with self.assertRaises(RuntimeError):Store(target,self.root/"generated")
        with self.assertRaises(CoreUnavailable):PostgresCoreLabStore(target,self.root/"generated",self.root/"password")

if __name__=="__main__":unittest.main()
