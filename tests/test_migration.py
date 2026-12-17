"""Offline vendor-neutral CSV adapter; source secrets never leave the local converter."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "tools"), str(root / "backend")]
from migrate_extensions import convert, main, MAX_INPUT
from onboarding import parse_extensions


class MigrationTests(unittest.TestCase):
    def test_explicit_mapping_bom_semicolon_and_importer_interop(self):
        raw = "\ufeffDisplay;Secret;Number;Email\r\nFront Desk;SECRET-123;103;user@example.com\r\nOffice;OTHER;104;none\r\n".encode()
        result, count = convert(raw, "Number", "Display", ";")
        self.assertEqual(count, 2)
        self.assertEqual([(e.number, e.name) for e in parse_extensions(result)], [("103", "Front Desk"), ("104", "Office")])
        self.assertNotIn("SECRET", result)
        self.assertNotIn("example.com", result)
        result, count = convert(b"Ext\tName\n105\tOffice\n", "Ext", "Name", "\t")
        self.assertEqual(count, 1)

    def test_invalid_inputs_fail_without_source_values(self):
        header = b"Ext,Name,Secret\n"
        for raw in (b"", b"\xff", b"x" * (MAX_INPUT + 1), b"Ext,Ext,Name\n103,104,Office\n",
                    b"Ext,Name,\n103,Office,SECRET\n", header + b"911,Office,SECRET\n",
                    header + b"103,-1+2,SECRET\n", header + b"103,-Office,SECRET\n",
                    header + b"103,Office,SECRET\n103,Office,SECRET\n",
                    header + b"103,Office\n", header + b'103,"Office,SECRET\n',
                    header + b"103,Office,SECRET,extra\n", header,
                    header + b"103,Office,SE\x00CRET\n",
                    header + b"".join(f"{n},Office,SECRET\n".encode() for n in range(1000,1101))):
            with self.subTest(length=len(raw)):
                with self.assertRaises(ValueError) as exc:
                    convert(raw, "Ext", "Name")
                self.assertNotIn("SECRET", str(exc.exception))
        with self.assertRaises(ValueError):
            convert(header + b"103,Office,SECRET\n", "Ext", "Ext")
        with self.assertRaises(ValueError):
            convert(header + b"103,Office,SECRET\n", "Ext", "Wrong")

    def test_cli_no_overwrite_no_discarded_values_and_no_partial_invalid_output(self):
        with tempfile.TemporaryDirectory() as d:
            source, target = Path(d)/"export.csv", Path(d)/"safe.csv"
            source.write_text("Ext,Name,Secret\n103,Office,SECRET\n", encoding="utf-8")
            args = [str(source), str(target), "--number-column", "Ext", "--name-column", "Name"]
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                self.assertEqual(main(args), 0)
                original = target.read_bytes()
                self.assertEqual(main(args), 1)
                self.assertEqual(target.read_bytes(), original)
                target.unlink()
                source.write_text("Ext,Name,Secret\n103,Office,SECRET\n911,Invalid,SECRET\n", encoding="utf-8")
                self.assertEqual(main(args), 1)
                self.assertFalse(target.exists())
            self.assertNotIn("SECRET", original.decode() + stdout.getvalue() + stderr.getvalue())

if __name__ == "__main__":
    unittest.main()
