"""The installer packages only a bounded x64 staging tree and removes owned files."""
from pathlib import Path
import sys
import tempfile
import unittest
import struct

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"desktop"))
from make_installer import manifests,REQUIRED

class DesktopInstallerManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.stage=Path(self.tmp.name)
        for item in REQUIRED:
            path=self.stage/item
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(b"fixture")
        pe=bytearray(70);pe[:2]=b"MZ";struct.pack_into("<I",pe,60,64)
        pe[64:]=b"PE\x00\x00\x64\x86"
        (self.stage/"PBX Desktop.exe").write_bytes(pe)

    def test_manifest_precise_installed_and_uninstalled_paths(self):
        install,uninstall=manifests(self.stage)
        self.assertIn('File "stage/PBX Desktop.exe"',install)
        self.assertIn('Delete "$INSTDIR\\resources\\app\\main.cjs"',uninstall)
        self.assertIn('IfFileExists "$INSTDIR\\resources\\app\\main.cjs" uninstall_failed',uninstall)
        self.assertNotIn("RMDir /r",uninstall)
        self.assertNotIn("Delete $",uninstall)
        self.assertLess(uninstall.index('RMDir "$INSTDIR\\resources\\app"'),uninstall.index('RMDir "$INSTDIR\\resources"'))

    def test_block_unsafe_paths_and_non_x64(self):
        for name in ("bad$name","CON.txt","case."):
            p=self.stage/name;p.write_text("fixture")
            with self.assertRaises(ValueError):manifests(self.stage)
            p.unlink()
        p=self.stage/"resources"/"default_app.asar";p.write_text("unexpected")
        with self.assertRaises(ValueError):manifests(self.stage)
        p.unlink()
        (self.stage/"PBX Desktop.exe").write_bytes(b"not-pe")
        with self.assertRaises(ValueError):manifests(self.stage)

if __name__=="__main__":unittest.main()
