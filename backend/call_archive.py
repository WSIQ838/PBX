"""Opt-in bounded incremental CDR archive. The original engine CSV is never modified."""
from __future__ import annotations
import csv,hashlib,os,sqlite3,time
from datetime import datetime,timezone,timedelta
from pathlib import Path
from threading import Event,Thread
from history import csv_report

BATCH=512*1024
INITIAL=16*1024*1024
MAX_LINE=8192
FIELDS=("start_utc","source","destination","context","duration_seconds","answered_seconds","disposition","unique_id")

def parse(line):
    if len(line)>MAX_LINE:return None
    try:
        fields=next(csv.reader([line.decode("utf-8",errors="replace")],strict=True))
        if len(fields)<16:return None
        start=datetime.strptime(fields[9],"%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        duration,talk=int(fields[12]),int(fields[13])
        if not 0<=talk<=duration<=604800:return None
        return (start.strftime("%Y-%m-%d %H:%M:%S"),fields[1][:100],fields[2][:100],fields[3][:100],duration,talk,fields[14][:50],fields[16][:100] if len(fields)>16 else "")
    except (ValueError,IndexError,csv.Error,StopIteration):return None

class CallArchive:
    def __init__(self,path,source,retention_days=90,max_records=100000):
        if not 1<=retention_days<=365 or not 1000<=max_records<=500000:raise ValueError("Archive retention 1–365 days; max records 1000–500000")
        self.path,self.source=Path(path),Path(source)
        self.retention_days,self.max_records=retention_days,max_records
        self.stop_event=Event();self.thread=None;self.status="waiting"
        with self.connect() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS cdr_archive(
                id INTEGER PRIMARY KEY AUTOINCREMENT,digest TEXT UNIQUE NOT NULL,
                start_utc TEXT NOT NULL,source TEXT NOT NULL,destination TEXT NOT NULL,context TEXT NOT NULL,
                duration_seconds INTEGER NOT NULL,answered_seconds INTEGER NOT NULL,disposition TEXT NOT NULL,unique_id TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS cdr_archive_date ON cdr_archive(start_utc,id);
            CREATE TABLE IF NOT EXISTS cursor(id INTEGER PRIMARY KEY CHECK(id=1),device INTEGER,inode INTEGER,
                position INTEGER NOT NULL,prefix_length INTEGER NOT NULL,prefix_hash TEXT NOT NULL,skipping INTEGER NOT NULL,
                invalid INTEGER NOT NULL,initial_truncated INTEGER NOT NULL,rotations INTEGER NOT NULL,last_sync INTEGER NOT NULL);
            INSERT OR IGNORE INTO cursor VALUES(1,-1,-1,0,0,'',0,0,0,0,0);
            """)
        self.path.chmod(0o600)
    def connect(self):
        c=sqlite3.connect(self.path,timeout=10)
        c.row_factory=sqlite3.Row
        return c
    def prune(self,c,now):
        cutoff=(datetime.fromtimestamp(now,timezone.utc)-timedelta(days=self.retention_days)).strftime("%Y-%m-%d %H:%M:%S")
        c.execute("DELETE FROM cdr_archive WHERE start_utc < ?",(cutoff,))
        excess=c.execute("SELECT MAX(COUNT(*)-?,0) FROM cdr_archive",(self.max_records,)).fetchone()[0]
        if excess:c.execute("DELETE FROM cdr_archive WHERE id IN (SELECT id FROM cdr_archive ORDER BY start_utc,id LIMIT ?)",(excess,))
    def ingest_once(self,now=None):
        now=int(time.time() if now is None else now)
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            old=dict(c.execute("SELECT * FROM cursor WHERE id=1").fetchone())
            try:f=self.source.open("rb")
            except FileNotFoundError:
                self.prune(c,now);self.status="waiting";return 0
            with f:
                st=os.fstat(f.fileno());size=st.st_size
                prefix=f.read(min(256,size));length=old["prefix_length"]
                same=st.st_dev==old["device"] and st.st_ino==old["inode"] and size>=old["position"] and len(prefix)>=length and (not length or hashlib.sha256(prefix[:length]).hexdigest()==old["prefix_hash"])
                position=old["position"] if same else max(0,size-INITIAL)
                skipped=bool(old["skipping"]) if same else position>0
                truncated=old["initial_truncated"] or (not same and position>0)
                rotations=old["rotations"]+int(not same and old["inode"]!=-1)
                f.seek(position);data=f.read(BATCH);consumed=0;count=0;invalid=old["invalid"]
                if skipped and data:
                    n=data.find(b"\n")
                    if n<0:consumed=len(data);data=b""
                    else:consumed=n+1;data=data[consumed:];skipped=False
                max_date=datetime.fromtimestamp(now+86400,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                last=data.rfind(b"\n")
                if last>=0:
                    complete=data[:last+1];consumed+=len(complete)
                    for line in complete.splitlines():
                        parsed=parse(line)
                        if parsed is None or parsed[0]>max_date:invalid+=1;continue
                        row=c.execute("INSERT OR IGNORE INTO cdr_archive(digest,start_utc,source,destination,context,duration_seconds,answered_seconds,disposition,unique_id) VALUES(?,?,?,?,?,?,?,?,?)",
                                      (hashlib.sha256(line).hexdigest(),*parsed))
                        count+=row.rowcount
                elif len(data)>MAX_LINE:
                    invalid+=1;consumed+=len(data);skipped=True
                position+=consumed
                c.execute("UPDATE cursor SET device=?,inode=?,position=?,prefix_length=?,prefix_hash=?,skipping=?,invalid=?,initial_truncated=?,rotations=?,last_sync=? WHERE id=1",
                          (st.st_dev,st.st_ino,position,len(prefix),hashlib.sha256(prefix).hexdigest(),int(skipped),invalid,int(truncated),rotations,now))
            self.prune(c,now)
        self.status="importing" if position<size and size-position>MAX_LINE else "ready"
        return count
    def start(self):
        if self.thread:return
        def work():
            while not self.stop_event.is_set():
                try:self.ingest_once()
                except (OSError,sqlite3.Error,ValueError):self.status="error"
                self.stop_event.wait(10)
        self.thread=Thread(target=work,daemon=True,name="pbx-cdr-archive");self.thread.start()
    def stop(self):
        self.stop_event.set()
        if self.thread:self.thread.join(timeout=15)
    @staticmethod
    def filters(source,destination,disposition,date_from,date_to):
        where=[];args=[]
        if source:where.append("instr(source,?)>0");args.append(source)
        if destination:where.append("instr(destination,?)>0");args.append(destination)
        if disposition:where.append("disposition=?");args.append(disposition)
        if date_from:where.append("start_utc>=?");args.append(date_from.isoformat())
        if date_to:where.append("start_utc<=?");args.append(date_to.isoformat()+" 23:59:59")
        return (" WHERE "+" AND ".join(where) if where else ""),args
    def query(self,source="",destination="",disposition="",date_from=None,date_to=None,before=None,limit=100):
        clause,args=self.filters(source,destination,disposition,date_from,date_to)
        with self.connect() as c:
            c.execute("BEGIN")
            summary=c.execute("SELECT COUNT(*) AS records,COALESCE(SUM(disposition='ANSWERED'),0) AS answered,COALESCE(SUM(answered_seconds),0) AS answered_seconds FROM cdr_archive"+clause,args).fetchone()
            days=c.execute("SELECT substr(start_utc,1,10) AS day,COUNT(*) AS records,COALESCE(SUM(disposition='ANSWERED'),0) AS answered,COALESCE(SUM(answered_seconds),0) AS answered_seconds FROM cdr_archive"+clause+" GROUP BY day ORDER BY day DESC LIMIT 366",args).fetchall()
            page_clause=clause+(" AND " if clause else " WHERE ")+"id<?" if before is not None else clause
            page_args=args+[before] if before is not None else args
            rows=c.execute("SELECT id,"+",".join(FIELDS)+" FROM cdr_archive"+page_clause+" ORDER BY id DESC LIMIT ?",(*page_args,limit+1)).fetchall()
            cursor=dict(c.execute("SELECT invalid,initial_truncated,rotations,last_sync FROM cursor WHERE id=1").fetchone())
        records=[dict(row) for row in rows[:limit]]
        return {"enabled":True,"status":self.status,"retention_days":self.retention_days,"max_records":self.max_records,
                "ingest":cursor,"summary":{**dict(summary),"other":summary["records"]-summary["answered"]},
                "daily":[dict(d) for d in days],"records":records,"next_before":records[-1]["id"] if len(rows)>limit else None}
    def export(self,**filters):
        clause,args=self.filters(**filters)
        with self.connect() as c:
            rows=c.execute("SELECT "+",".join(FIELDS)+" FROM cdr_archive"+clause+" ORDER BY id DESC LIMIT 5001",args).fetchall()
        return csv_report([dict(r) for r in rows[:5000]]),len(rows)>5000
