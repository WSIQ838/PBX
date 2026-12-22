"""Runs inside the disposable private-DB Compose lab, never a live PBX."""
import csv
import io
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date,datetime,timezone
from pathlib import Path

from call_archive import CallArchive
from postgres_cdr import PostgresCallArchive

assert os.environ.get("PBX_CI_POSTGRES_CDR")=="1"
now=int(time.time())
stamp=datetime.fromtimestamp(now,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
day=date.fromisoformat(stamp[:10])

def line(id,source="101",dest="102",disposition="ANSWERED",at=stamp):
    out=io.StringIO()
    csv.writer(out,lineterminator="\n").writerow(["",source,dest,"phone-101","","","","","",at,at,at,"20","15",disposition,"DOC",id])
    return out.getvalue().encode()

with tempfile.TemporaryDirectory() as folder:
    root=Path(folder);cdr=root/"Master.csv"
    pg=PostgresCallArchive(cdr,30,1000)
    lite=CallArchive(root/"archive.sqlite",cdr,30,1000)
    first=line("first",source="=danger")
    second=line("second",dest="103",disposition="BUSY")
    cdr.write_bytes(first+second[:-3])
    for archive in (pg,lite):
        assert archive.ingest_once(now)==1
        assert archive.ingest_once(now)==0
    with cdr.open("ab") as f:f.write(second[-3:]+first+b"bad\x00record\n")
    for archive in (pg,lite):
        assert archive.ingest_once(now)==1
        r=archive.query()
        assert r["summary"]=={"records":2,"answered":1,"other":1,"answered_seconds":30}
        assert r["ingest"]["invalid"]==1
        assert archive.query(destination="103",date_from=day,date_to=day)["summary"]["records"]==1
        assert archive.query(source="' OR 1=1 --")["summary"]["records"]==0
        assert archive.export(source="",destination="",disposition="",date_from=None,date_to=None)[0].count("'=danger")==1
    assert pg.query()["daily"]==lite.query()["daily"]
    assert pg.query()["summary"]==lite.query()["summary"]

    with pg.transaction() as conn:
        assert conn.execute("SHOW transaction_read_only").fetchone()=={"transaction_read_only":"on"}
    try:
        with pg.connect() as conn:conn.execute("CREATE TABLE pbx_cdr.unauthorized(id integer)")
    except pg.driver.errors.InsufficientPrivilege:pass
    else:raise AssertionError("runtime role had schema-write privilege")
    try:
        with pg.connect() as conn:conn.execute("UPDATE pbx_cdr.schema_version SET version=1")
    except pg.driver.errors.InsufficientPrivilege:pass
    else:raise AssertionError("runtime role could modify schema identity")

    # Two transactions racing the same source cursor cannot ingest twice.
    with cdr.open("ab") as f:f.write(line("concurrent"))
    second_reader=PostgresCallArchive(cdr,30,1000)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda a:a.ingest_once(now),(pg,second_reader)))
    assert sorted(results)==[0,1],results
    assert pg.query()["summary"]["records"]==3
    assert PostgresCallArchive(cdr,30,1000).ingest_once(now)==0

    cdr.rename(root/"rotated.csv")
    old=datetime.fromtimestamp(now-31*86400,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    cdr.write_bytes(first+line("old",at=old)+b"".join(line(f"many-{i}") for i in range(1005)))
    assert pg.ingest_once(now)==1006
    r=pg.query(limit=25)
    assert r["summary"]["records"]==1000 and r["ingest"]["rotations"]==1
    assert len(r["records"])==25
    page=pg.query(before=r["next_before"],limit=25)
    assert len(page["records"])==25 and page["records"][0]["id"]<r["records"][-1]["id"]
    assert not any(x["unique_id"]=="old" for x in r["records"])

    # Leave one identifiable synthetic row for the live admin HTTP check.
    with cdr.open("ab") as f:f.write(line("api-final",source="API-ONLY"))
    assert pg.ingest_once(now)==1
    assert pg.query(source="API-ONLY")["summary"]["records"]==1
    print("PostgreSQL CDR: parity, dedup, partial lines, malformed record, cursor lock, rotation, retention, pagination, privilege refusal and restart verified")
