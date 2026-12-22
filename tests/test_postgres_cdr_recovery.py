"""Explicit PostgreSQL physical archive scope and fail-closed offline layout."""
from pathlib import Path
import hashlib
import sqlite3
import sys
import tarfile
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from volume_backup import VOLUMES,POSTGRES_VOLUME,backup,restore,verify_archive,checked_filter,postgres_control_digest
from postgres_cdr import mark_postgres

PASSPHRASE="synthetic-postgres-recovery-passphrase"
INSTANCE="488f63a6-37b4-4f21-aaa9-807e88dc42ae"

class PostgresRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name);self.src=root/"src";self.dst=root/"dst";self.archive=root/"test.pbxvolume"
        for folder in (self.src,self.dst):
            for name in VOLUMES+(POSTGRES_VOLUME,):(folder/name).mkdir(parents=True)
        with sqlite3.connect(self.src/"state"/"pbx.sqlite3") as c:c.execute("CREATE TABLE settings(value TEXT)")
        mark_postgres(self.src/"state",INSTANCE)
        self.pg=self.src/POSTGRES_VOLUME
        (self.pg/"PG_VERSION").write_text("17\n")
        (self.pg/"global").mkdir();(self.pg/"pg_tblspc").mkdir()
        (self.pg/"global"/"pg_control").write_bytes(b"x"*8192)
        (self.pg/"data").write_bytes(b"synthetic fixture")
        self.digest=hashlib.sha256(b"x"*8192).hexdigest()

    def test_exact_scope_and_restore(self):
        with self.assertRaises(ValueError):backup(self.src,self.archive,PASSPHRASE)
        with self.assertRaises(ValueError):backup(self.src,self.archive,PASSPHRASE,include_postgres=True)
        with self.assertRaises(ValueError):backup(self.src,self.archive,PASSPHRASE,include_postgres=True,expected_pg_control="0"*64)
        self.assertFalse(self.archive.exists())
        backup(self.src,self.archive,PASSPHRASE,include_postgres=True,expected_pg_control=self.digest)
        self.assertNotIn(b"synthetic fixture",self.archive.read_bytes())
        with self.assertRaises(ValueError):verify_archive(self.archive,PASSPHRASE)
        with self.assertRaises(ValueError):restore(self.dst,self.archive,PASSPHRASE)
        self.assertTrue(all(not list((self.dst/n).iterdir()) for n in VOLUMES+(POSTGRES_VOLUME,)))
        verify_archive(self.archive,PASSPHRASE,include_postgres=True)
        restore(self.dst,self.archive,PASSPHRASE,include_postgres=True)
        self.assertEqual(postgres_control_digest(self.dst),self.digest)
        self.assertEqual((self.dst/POSTGRES_VOLUME/"data").read_bytes(),b"synthetic fixture")

    def test_unsupported_or_dirty_layout(self):
        for name in ("postmaster.pid","backup_label","standby.signal","tablespace_map","recovery.signal"):
            path=self.pg/name;path.touch()
            with self.subTest(name=name),self.assertRaises(ValueError):postgres_control_digest(self.src)
            path.unlink()
        (self.pg/"pg_tblspc"/"linked").symlink_to("/tmp")
        with self.assertRaises(ValueError):postgres_control_digest(self.src)
        (self.pg/"pg_tblspc"/"linked").unlink()
        (self.pg/"PG_VERSION").write_text("18\n")
        with self.assertRaises(ValueError):postgres_control_digest(self.src)

    def test_postgres_links_and_marker_scope(self):
        member=tarfile.TarInfo(POSTGRES_VOLUME+"/pg_wal");member.type=tarfile.SYMTYPE;member.linkname="other"
        with self.assertRaises(ValueError):checked_filter(member,self.src,VOLUMES+(POSTGRES_VOLUME,))
        marker=tarfile.TarInfo("state/cdr-postgres.enabled")
        with self.assertRaises(ValueError):checked_filter(marker,self.src,VOLUMES)

if __name__=="__main__":unittest.main()
