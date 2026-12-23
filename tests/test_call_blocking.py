"""Inbound caller blocking actions; no engine or network."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from call_blocking import caller_forms,screened,MAX_BLOCKED

class CallBlockingTests(unittest.TestCase):
    def test_empty_list_changes_nothing(self):
        self.assertEqual(screened(["Hangup()"],[]),["Hangup()"])

    def test_north_american_spellings(self):
        expected=("2025550101","12025550101","+12025550101")
        for number in expected:
            self.assertEqual(caller_forms(number),expected)
        self.assertEqual(caller_forms("+442079460000"),("+442079460000",))

    def test_checks_run_before_the_route(self):
        result=screened(["Dial(PJSIP/101,25)","Hangup()"],["+12025550101"])
        self.assertIn("FILTER",result[0])
        self.assertEqual(sum(a.startswith("GotoIf") for a in result),3)
        self.assertEqual(result[-3:],["Dial(PJSIP/101,25)","Hangup()","(blocked)Hangup(21)"])

    def test_refuses_unsafe_or_oversized_input(self):
        for bad in ("","911",'2025550101"]?x',"202-555-0101","2025550101\n",None):
            with self.assertRaises(ValueError):
                screened(["Hangup()"],[bad])
        with self.assertRaises(ValueError):
            screened(["Hangup()"],["2025550101"]*(MAX_BLOCKED+1))

if __name__=="__main__":unittest.main()
