"""Offline import source checks; native database covered by its own CI lab."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"));sys.path.insert(0,str(ROOT/"tools"))
from call_archive import CallArchive,ArchiveUnavailable
from postgres_cdr import MARKER,marker_bytes
import postgres_cdr_import as importer


class CDRImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.state=Path(self.tmp.name)
        self.db=self.state/"cdr-archive.sqlite3"
        self.a=CallArchive(self.db,self.state/"Master.csv",max_records=1000)
        with contextlib.closing(self.a.connect()) as c,c:
            for i in range(1,4):
                c.execute("INSERT INTO cdr_archive(digest,start_utc,source,destination,context,duration_seconds,answered_seconds,disposition,unique_id) VALUES(?,?,?,?,?,?,?,?,?)",
                          (str(i)*64,"2026-12-21 01:02:03","101","102","internal",20,15,"ANSWERED",str(i)))
            c.execute("DELETE FROM cdr_archive WHERE id=3")
            c.execute("UPDATE cursor SET invalid=2,rotations=3 WHERE id=1")
    def tearDown(self):self.tmp.cleanup()

    def test_exact_source_identity_and_highwater_preserved(self):
        old=self.db.read_bytes()
        data=importer.read_source(self.state)
        self.assertEqual(data.sha256,hashlib.sha256(old).hexdigest())
        self.assertEqual([row[0] for row in data.records],[1,2])
        self.assertEqual(data.highwater,3)
        self.assertEqual(data.cursor["invalid"],2)
        self.assertEqual(data.cursor["rotations"],3)
        self.assertEqual(self.db.read_bytes(),old)

    def test_nonconforming_source_and_unexpected_sidecars_refused(self):
        with contextlib.closing(self.a.connect()) as c,c:
            c.execute("UPDATE cdr_archive SET duration_seconds=-1 WHERE id=1")
        with self.assertRaises(importer.Refused):importer.read_source(self.state)
        (self.state/"cdr-archive.sqlite3-wal").touch()
        with self.assertRaises(ArchiveUnavailable):importer.read_source(self.state)

    def test_confirmation_and_exact_preview_required_no_database_access(self):
        output=io.StringIO()
        with patch.object(importer,"STATE",self.state),patch.object(importer,"import_archive") as apply,contextlib.redirect_stdout(output):
            self.assertEqual(importer.main(["preview"]),1)
            self.assertEqual(importer.main(["preview","--confirm-offline-admin-stopped"]),0)
            preview=json.loads(output.getvalue().splitlines()[-1])
            self.assertEqual(preview["records"],2)
            self.assertEqual(importer.main(["import","--confirm-offline-admin-stopped","--confirm-pristine-target","--expected-source-sha256","wrong"]),1)
            apply.assert_not_called()
            self.assertEqual(importer.main(["import","--confirm-offline-admin-stopped","--confirm-pristine-target","--expected-source-sha256",preview["source_sha256"]]),0)
            apply.assert_called_once()

    def test_activated_runtime_refuses_import(self):
        (self.state/MARKER).write_bytes(marker_bytes("12345678-1234-4234-8234-123456789abc"))
        with self.assertRaises(importer.Refused):importer.read_source(self.state)


if __name__=="__main__":unittest.main()
