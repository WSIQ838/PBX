"""Fail-closed observation; no Docker operations, election, or promotion."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
from postgres_core_replica_probe import Observation,lsn_value,caught_up,probe,CoreUnavailable
from postgres_core_lab import PostgresCoreLabStore

P=Observation("12345678-1234-1234-1234-123456789abc",2,"a"*64,5,False,"1/FF")
S=replace(P,recovery=True)
class ReplicaTests(unittest.TestCase):
    def test_writable_primary_guard(self):
        raw=Mock()
        for row in ((True,"on"),(True,"off"),(False,"on"),None,(None,"off")):
            raw.execute.return_value.fetchone.return_value=row
            with self.assertRaises(CoreUnavailable):
                PostgresCoreLabStore.require_writable_primary(raw)
        raw.execute.return_value.fetchone.return_value=(False,"off")
        PostgresCoreLabStore.require_writable_primary(raw)
    def test_wal_positions_not_lexical(self):
        self.assertGreater(lsn_value("1/100"),lsn_value("1/FF"))
        self.assertGreater(lsn_value("2/0"),lsn_value("1/FFFFFFFF"))
        for value in (None,"","-1/0","0/ZZ","1/123456789","1/0\n"):
            with self.assertRaises(CoreUnavailable):lsn_value(value)
    def test_exact_stable_source_and_replayed_revision(self):
        self.assertTrue(caught_up(P,replace(S,position="1/100"),P))
        for replica,last in ((replace(S,position="1/FE"),P),(replace(S,revision=1),P),
                             (replace(S,state_digest="b"*64),P),(replace(S,audit_id=4),P),
                             (S,replace(P,position="1/100")),(S,replace(P,revision=3))):
            self.assertFalse(caught_up(P,replica,last))
        for bad in (replace(S,instance="wrong"),replace(S,recovery=False)):
            with self.assertRaises(CoreUnavailable):caught_up(P,bad,P)
    def test_probe_never_authorizes_promotion(self):
        with patch("postgres_core_replica_probe.observe",side_effect=[P,S,P]):
            result=probe(Path("unused"),P.instance)
        self.assertEqual(result["status"],"synthetic-replay-observed")
        self.assertFalse(result["fencing_verified"])
        self.assertFalse(result["promotion_authorized"])
        self.assertNotIn(P.state_digest,str(result))
        for dur in (0,31,True):
            with self.assertRaises(CoreUnavailable):probe(Path("unused"),P.instance,dur)

if __name__=="__main__":unittest.main()
