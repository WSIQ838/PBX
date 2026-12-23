"""Synthetic Microsoft Graph contact export; never contacts a provider."""
from pathlib import Path
import csv
import io
import ssl
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from microsoft_directory_connector import (capture,export,contact_url,validate_approval,private_bytes,ME)

ACCOUNT="12345678-1234-1234-1234-123456789abc"
A="Synthetic+A/B="
B="Synthetic-B_="
TOKEN="synthetic."+"x"*40
APPROVED={"account_id":ACCOUNT,"contacts":[{"id":A,"phone":"business"},{"id":B,"phone":"mobile"}]}

def response(identifier):
    return {"id":identifier,"displayName":"Sales, East" if identifier==A else "Réception",
        "businessPhones":["+12025550101"],"mobilePhone":"+12025550102","notes":"PRIVATE-NOTES"}

class GraphDirectoryTests(unittest.TestCase):
    def test_exact_delegated_account_and_selected_fields(self):
        calls=[]
        def transport(token,url,context):
            self.assertEqual(token,TOKEN);self.assertTrue(context.check_hostname)
            calls.append(url)
            if url==ME:return {"id":ACCOUNT,"displayName":"PRIVATE-MAILBOX"}
            return response(A if url==contact_url(A) else B)
        data=capture(TOKEN,APPROVED,transport)
        self.assertEqual(calls,[ME,contact_url(A),contact_url(B),ME])
        self.assertIn("Synthetic%2BA%2FB%3D",calls[1])
        self.assertEqual(list(csv.reader(io.StringIO(data.decode()))),
            [["name","number"],["Sales, East","+12025550101"],["Réception","+12025550102"]])
        for secret in (A,B,ACCOUNT,"PRIVATE","synthetic."):self.assertNotIn(secret,data.decode())

    def test_exact_approved_ids_and_phone_choice_failure(self):
        for approval in ({"account_id":"bad","contacts":APPROVED["contacts"]},
            {"account_id":ACCOUNT,"contacts":[{"id":"https://evil.invalid","phone":"business"}]},
            {"account_id":ACCOUNT,"contacts":[{"id":A,"phone":"auto"}]},
            {"account_id":ACCOUNT,"contacts":[{"id":A,"phone":"business"}]*2}):
            with self.assertRaises(ValueError):validate_approval(approval)
        for malformed in ({"id":"different"}, {**response(A),"@odata.nextLink":"https://evil.invalid"},
            {**response(A),"businessPhones":["+12025550101","+12025550103"]},
            {**response(A),"businessPhones":["(202) 555-0101"]},
            {**response(A),"displayName":"=FORMULA()"}):
            def transport(token,url,context):
                return {"id":ACCOUNT} if url==ME else malformed
            with self.assertRaises(ValueError):capture(TOKEN,APPROVED,transport)
        calls=[]
        def wrong(token,url,context):calls.append(url);return {"id":"wrong-account"}
        with self.assertRaises(ValueError):capture(TOKEN,APPROVED,wrong)
        self.assertEqual(calls,[ME])

    def test_no_partial_snapshot_duplicate_number_or_wrong_final_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            output=Path(folder)/"directory.csv"
            def duplicate(token,url,context):
                if url==ME:return {"id":ACCOUNT}
                return response(A) if url==contact_url(A) else {**response(B),"mobilePhone":"+12025550101"}
            with self.assertRaises(ValueError):export(TOKEN,APPROVED,output,duplicate)
            self.assertFalse(output.exists())
            counter=0
            def changed(token,url,context):
                nonlocal counter
                if url==ME:
                    counter+=1;return {"id":ACCOUNT if counter==1 else "wrong"}
                return response(A if url==contact_url(A) else B)
            with self.assertRaises(ValueError):export(TOKEN,APPROVED,output,changed)
            self.assertFalse(output.exists())
            def good(token,url,context):return {"id":ACCOUNT} if url==ME else response(A if url==contact_url(A) else B)
            self.assertEqual(export(TOKEN,APPROVED,output,good),2)
            before=output.read_bytes()
            with self.assertRaises(ValueError):export(TOKEN,APPROVED,output,good)
            self.assertEqual(output.read_bytes(),before)

    def test_deadline_and_protected_source(self):
        times=iter([0,0,61])
        with self.assertRaises(ValueError):capture(TOKEN,APPROVED,lambda *_:{"id":ACCOUNT},lambda:next(times))
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"credential";path.write_text(TOKEN);path.chmod(0o600)
            self.assertEqual(private_bytes(path,100),TOKEN.encode())
            if sys.platform!="win32":
                path.chmod(0o644)
                with self.assertRaises(ValueError):private_bytes(path,100)
                path.chmod(0o600)
                symlink=Path(folder)/"link";symlink.symlink_to(path)
                with self.assertRaises(ValueError):private_bytes(symlink,100)

if __name__=="__main__":unittest.main()
