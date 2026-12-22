"""Source tests for explicit PostgreSQL CDR selection and failure safety."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
from call_archive import ArchiveUnavailable, CallArchive, parse
from postgres_cdr import MARKER,marker_bytes,read_password,select_archive,postgres_selected,offline_archive_digest
from volume_backup import VOLUMES,backup
from config import Network
from main import create_app
from store import Store
from fastapi.testclient import TestClient

INSTANCE="12345678-1234-4234-8234-123456789abc"
TOKEN="synthetic-"+("x"*48)
H={"Authorization":"Bearer "+TOKEN}


class PostgresCDRSourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)
        self.source=self.path/"Master.csv"

    def tearDown(self):self.tmp.cleanup()

    def test_selection_refuses_prior_sqlite_or_sidecar_and_sticky_marker(self):
        with patch("postgres_cdr.PostgresCallArchive") as pg:
            pg.return_value.instance_id=INSTANCE
            sql=self.path/"cdr-archive.sqlite3-wal"
            sql.touch()
            with self.assertRaisesRegex(ArchiveUnavailable,"explicit migration"):
                select_archive(self.path,self.source,"1","postgresql",90,1000)
            pg.assert_not_called()
            sql.unlink()
            select_archive(self.path,self.source,"1","postgresql",90,1000)
            self.assertEqual((self.path/MARKER).read_bytes(),marker_bytes(INSTANCE))
            self.assertEqual(postgres_selected(self.path),INSTANCE)
            pg.return_value.instance_id="12345678-1234-4234-8234-123456789abd"
            with self.assertRaisesRegex(ArchiveUnavailable,"database identity changed"):
                select_archive(self.path,self.source,"1","postgresql",90,1000)
            with self.assertRaisesRegex(ArchiveUnavailable,"offline rollback"):
                select_archive(self.path,self.source,"1","sqlite",90,1000)
            self.assertFalse((self.path/"cdr-archive.sqlite3").exists())
            self.assertIsNone(select_archive(self.path,self.source,"0","sqlite",90,1000))

    def test_marker_only_after_healthy_database_and_flags_fail_closed(self):
        with patch("postgres_cdr.PostgresCallArchive",side_effect=ArchiveUnavailable("unavailable")):
            with self.assertRaises(ArchiveUnavailable):
                select_archive(self.path,self.source,"1","postgresql",90,1000)
        self.assertFalse((self.path/MARKER).exists())
        for enabled,backend in (("yes","sqlite"),("0","postgresql"),("1","unknown")):
            with self.assertRaises(ValueError):
                select_archive(self.path,self.source,enabled,backend,90,1000)
        (self.path/MARKER).write_text("unknown")
        with self.assertRaises(ArchiveUnavailable):
            select_archive(self.path,self.source,"1","postgresql",90,1000)

    def test_existing_sqlite_requires_exact_receipt_and_is_not_modified(self):
        p=self.path/"cdr-archive.sqlite3"
        CallArchive(p,self.source,max_records=1000)
        original=p.read_bytes()
        digest=offline_archive_digest(self.path)
        with patch("postgres_cdr.PostgresCallArchive") as pg:
            pg.return_value.instance_id=INSTANCE
            pg.return_value.imported_source.return_value="0"*64
            with self.assertRaisesRegex(ArchiveUnavailable,"verified migration"):
                select_archive(self.path,self.source,"1","postgresql",90,1000)
            self.assertFalse((self.path/MARKER).exists())
            pg.return_value.imported_source.return_value=digest
            select_archive(self.path,self.source,"1","postgresql",90,1000)
            self.assertEqual(p.read_bytes(),original)
            self.assertEqual(postgres_selected(self.path),INSTANCE)
            with sqlite3.connect(p) as c:c.execute("UPDATE cursor SET invalid=1 WHERE id=1")
            with self.assertRaisesRegex(ArchiveUnavailable,"verified migration"):
                select_archive(self.path,self.source,"1","postgresql",90,1000)

    def test_secret_regular_file_strict_format_and_no_symlink(self):
        p=self.path/"secret";p.write_bytes(b"a"*64+b"\r\n")
        self.assertEqual(read_password(p),"a"*64)
        link=self.path/"link";link.symlink_to(p)
        with self.assertRaises(ArchiveUnavailable):read_password(link)
        for value in (b"secret",b"A"*64,b"a"*65,b"a"*64+b" \n",b"a"*1000):
            p.write_bytes(value)
            with self.assertRaises(ArchiveUnavailable):read_password(p)

    def test_backup_does_not_silently_omit_postgres_cdr(self):
        root=self.path/"source"
        for name in VOLUMES:(root/name).mkdir(parents=True)
        with sqlite3.connect(root/"state"/"pbx.sqlite3") as c:c.execute("CREATE TABLE settings(value TEXT)")
        (root/"state"/MARKER).write_bytes(marker_bytes(INSTANCE))
        target=self.path/"archive.pbxvolume"
        with self.assertRaisesRegex(ValueError,"PostgreSQL CDR"):
            backup(root,target,"synthetic archive passphrase")
        self.assertFalse(target.exists())

    def test_malformed_nul_and_503_does_not_disclose_error(self):
        self.assertIsNone(parse(b"malformed\x00record"))
        archive=CallArchive(self.path/"archive.db",self.source,max_records=1000)
        store=Store(self.path/"state",self.path/"generated")
        with TestClient(create_app(store,TOKEN,Network(),call_archive=archive)) as client:
            with patch.object(archive,"query",side_effect=ArchiveUnavailable("sensitive database detail")):
                response=client.get("/api/call-archive",headers=H)
                self.assertEqual(response.status_code,503)
                self.assertNotIn("sensitive",response.text)
            with patch.object(archive,"export",side_effect=ArchiveUnavailable("sensitive database detail")):
                response=client.get("/api/call-archive/export",headers=H)
                self.assertEqual(response.status_code,503)
                self.assertNotIn("sensitive",response.text)


if __name__=="__main__":unittest.main()
