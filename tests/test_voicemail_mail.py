"""Voicemail mail relay tests. No external connection or mail sent."""
from email.message import EmailMessage
import io
from pathlib import Path
import ssl
import sys
import unittest
from unittest.mock import patch, MagicMock
import wave

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"));sys.path.insert(0,str(ROOT/"asterisk"))
from config import Configuration,Network,render
from voicemail_mail import parse_message,relay
from pydantic import ValidationError


class MailTests(unittest.TestCase):
    def fixture(self,to="desk@example.test",cc=None):
        msg=EmailMessage();msg["To"]=to;msg["From"]="ignored@example.test";msg["Subject"]="Untrusted original"
        if cc:msg["Cc"]=cc
        msg.set_content("Original caller metadata")
        audio=io.BytesIO()
        with wave.open(audio,"wb") as w:
            w.setparams((1,2,8000,0,"NONE","not compressed"));w.writeframes(bytes(16000))
        msg.add_attachment(audio.getvalue(),maintype="audio",subtype="wav",filename="original.wav")
        return msg.as_bytes()

    def test_recipient_and_attachment_scope(self):
        body=self.fixture()
        out=parse_message(body,{"desk@example.test":False},"pbx@example.test")
        self.assertEqual(out["Subject"],"New PBX voicemail")
        self.assertNotIn("Original caller metadata",out.as_string())
        self.assertFalse(list(out.iter_attachments()))
        out=parse_message(body,{"desk@example.test":True},"pbx@example.test")
        self.assertEqual(len(list(out.iter_attachments())),1)
        for invalid in (self.fixture("other@example.test"),self.fixture("desk@example.test, other@example.test"),self.fixture(cc="other@example.test")):
            with self.assertRaises(ValueError):
                parse_message(invalid,{"desk@example.test":True},"pbx@example.test")

    def test_tls_before_auth_and_non_tls_rejected(self):
        msg=parse_message(self.fixture(),{"desk@example.test":False},"pbx@example.test")
        with patch("voicemail_mail.smtplib.SMTP") as smtp:
            client=smtp.return_value.__enter__.return_value
            relay(msg,"smtp.example.test",587,"user","test-secret","starttls")
            names=[name for name,*_ in client.method_calls]
            self.assertEqual(names,["ehlo","starttls","ehlo","login","send_message"])
            ctx=client.starttls.call_args.kwargs["context"]
            self.assertTrue(ctx.check_hostname)
            self.assertEqual(ctx.verify_mode,ssl.CERT_REQUIRED)
        with patch("voicemail_mail.smtplib.SMTP_SSL") as smtp:
            relay(msg,"smtp.example.test",465,"user","test-secret","implicit")
            self.assertTrue(smtp.call_args.kwargs["context"].check_hostname)
        with self.assertRaises(ValueError):
            relay(msg,"smtp.example.test",25,"user","secret","plaintext")

    def test_mailbox_render_and_invalid_fields(self):
        config={"extensions":[{"number":"100","name":"Reception","password":"test-secret-123456789"}],
                "mailboxes":[{"extension":"100","pin":"123456","email":"desk@example.test","email_attachment":True}]}
        vm=render(Configuration.model_validate(config),Network())["voicemail.conf"]
        self.assertIn("mailcmd=/usr/local/bin/pbx-voicemail-mail",vm)
        self.assertIn("100 => 123456,Reception,desk@example.test,,attach=yes",vm)
        config["mailboxes"][0]["email"]="desk@example.test,evil@example.test"
        with self.assertRaises(ValidationError):Configuration.model_validate(config)
        config["mailboxes"][0]["email"]=""
        with self.assertRaises(ValidationError):Configuration.model_validate(config)

if __name__=="__main__":unittest.main()
