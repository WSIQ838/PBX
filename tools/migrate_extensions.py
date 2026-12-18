"""Offline, explicit two-column conversion; never import or print discarded data."""
import argparse
import csv
import io
import os
from pathlib import Path
import re
import sys

MAX_INPUT = 1024 * 1024
MAX_OUTPUT = 16000
RESERVED = {"911", "933", "112", "999", "988"}
DELIMITERS = {"comma": ",", "semicolon": ";", "tab": "\t"}


def convert(raw: bytes, number_column: str, name_column: str, delimiter: str = ","):
    if not raw or len(raw) > MAX_INPUT or b"\x00" in raw:
        raise ValueError("Source must be nonempty UTF-8 CSV of at most 1 MiB")
    try:
        data = raw.decode("utf-8-sig")
    except UnicodeError:
        raise ValueError("Source is not UTF-8") from None
    try:
        reader = csv.reader(io.StringIO(data, newline=""), delimiter=delimiter, strict=True)
        header = next(reader, [])
        if not header or any(not h.strip() for h in header) or len(set(header)) != len(header):
            raise ValueError("Source header has empty or duplicate columns")
        if number_column == name_column or number_column not in header or name_column not in header:
            raise ValueError("Select two distinct existing source columns")
        number_index, name_index = header.index(number_column), header.index(name_column)
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\r\n")
        writer.writerow(("extension", "name"))
        seen = set()
        for row in reader:
            if not row:
                continue
            line = reader.line_num
            if len(row) != len(header):
                raise ValueError(f"Unexpected field count on source row {line}")
            number, name = row[number_index].strip(), row[name_index].strip()
            if not re.fullmatch(r"[1-9][0-9]{2,3}", number) or number in RESERVED:
                raise ValueError(f"Invalid or reserved extension on source row {line}")
            if not re.fullmatch(r"[A-Za-z0-9 ._\-']{1,60}", name) or name.startswith(("-", "'")):
                raise ValueError(f"Invalid or spreadsheet-sensitive name on source row {line}")
            if number in seen:
                raise ValueError(f"Duplicate extension on source row {line}")
            seen.add(number)
            if len(seen) > 100:
                raise ValueError("The PBX supports at most 100 phone extensions")
            writer.writerow((number, name))
        if not seen:
            raise ValueError("No extension rows found")
        result = output.getvalue()
        if len(result) > MAX_OUTPUT:
            raise ValueError("Normalized CSV exceeds the importer size limit")
        return result, len(seen)
    except csv.Error:
        raise ValueError("Malformed source CSV") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path, help="New file; existing files are never overwritten")
    parser.add_argument("--number-column", required=True, help="Exact source phone-extension header")
    parser.add_argument("--name-column", required=True, help="Exact source display-name header")
    parser.add_argument("--delimiter", choices=DELIMITERS, default="comma")
    args = parser.parse_args(argv)
    try:
        if not args.source.is_file():
            raise ValueError("Source must be an existing file")
        with args.source.open("rb") as source:
            raw = source.read(MAX_INPUT + 1)
        result, count = convert(raw, args.number_column, args.name_column, DELIMITERS[args.delimiter])
        fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as out:
                out.write(result)
        except BaseException:
            args.output.unlink(missing_ok=True)
            raise
    except ValueError as exc:
        print(f"Conversion refused: {exc}", file=sys.stderr)
        return 1
    except OSError:
        print("Conversion refused: could not read the source or exclusively create the output", file=sys.stderr)
        return 1
    print(f"Prepared {count} extensions. Review the new CSV locally, then use the PBX import preview.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
