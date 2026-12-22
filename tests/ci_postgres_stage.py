"""Disposable native PostgreSQL staging rehearsal; synthetic state only."""
from pathlib import Path
from contextlib import closing
import hashlib
import os
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"));sys.path.insert(0,str(ROOT/"tools"))
from store import Store
from config import Configuration,Network
from main import create_app
from postgres_stage import main as migrate
from call_archive import CallArchive
from inbox import InboxWriter

folder=Path(os.environ["PBX_MIGRATION_TEST_DIR"])
store=Store(folder/"state",folder/"generated")
create_app(store,"synthetic-only-"+("a"*40),Network())
with store.connect() as c:
    c.execute("INSERT INTO accounts(username,display_name,department,role,extension,enabled,salt,password_hash) VALUES (?,?,?,?,?,?,?,?)",
              ("synthetic","Test é","lab","admin","",1,bytes(range(256)),b"\x00\xff\n"))
    c.execute("INSERT INTO audit(at,action,revision,actor,subject) VALUES (?,?,?,?,?)",
              ("2026-12-21","synthetic",0,"lab","tab\tnewline\nbackslash\\ ' quotes Unicode é"))
    c.execute("INSERT INTO prompts VALUES (?,?,?)",("custom-test","Synthetic",0.125))
    c.execute("INSERT INTO device_inventory(extension,version,asset_tag,model,mac,template) VALUES (?,?,?,?,?,?)",
              ("101",1,"synthetic","Synthetic","020000000001","manual"))
cdr=store.directory/"cdr-archive.sqlite3"
archive=CallArchive(cdr,folder/"Master.csv")
with closing(archive.connect()) as c,c:
    c.execute("INSERT INTO cdr_archive(digest,start_utc,source,destination,context,duration_seconds,answered_seconds,disposition,unique_id) VALUES (?,?,?,?,?,?,?,?,?)",
              ("a"*64,"2026-12-21 00:00:00","101","102","test",7,6,"ANSWERED","synthetic"))
inbox=store.directory/"messages.sqlite3"
writer=InboxWriter(inbox,["+12025550101"],["+12025550102"])
with closing(writer.connect()) as c,c:
    c.execute("INSERT INTO inbox VALUES (?,?,?,?,?,?,?)",("b"*64,1,"2026-12-21T00:00:00Z","+12025550102","+12025550101","Synthetic message é",0))
inbox.chmod(0o600)
sources=(store.path,cdr,inbox)
original=[hashlib.sha256(p.read_bytes()).hexdigest() for p in sources]
base=["--source",str(store.path),"--cdr-source",str(cdr),"--inbox-source",str(inbox),"--confirm-offline-copy"]
target=["--database","pbx_migration_native","--user","pbx_migration_lab","--port","55432",
        "--passfile",str(folder/"pgpass"),"--confirm-isolated-target"]
assert migrate(base+["preview"])==0
assert migrate(base+["stage",*target])==0
assert migrate(base+["verify",*target])==0
# An already-staged database must not be overwritten.
assert migrate(base+["stage",*target])==1
assert migrate(base+["verify",*target])==0

def sql(query):
    env={k:v for k,v in os.environ.items() if not k.startswith("PG")}
    env["PGPASSFILE"]=str(folder/"pgpass")
    result=subprocess.run(["psql","-X","-qAt","-w","-v","ON_ERROR_STOP=1","--host","127.0.0.1","--port","55432",
                           "--username","pbx_migration_lab","--dbname","pbx_migration_native","-c",query],
                           env=env,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=15)
    return result.stdout.decode().strip()

# Assert actual PostgreSQL typed fields, not just generated statements.
assert sql("SELECT encode(salt,'hex') FROM pbx_migration_stage.accounts")==bytes(range(256)).hex()
assert sql("SELECT seconds FROM pbx_migration_stage.prompts")=="0.125"
assert sql("SELECT answered_seconds FROM pbx_migration_stage.cdr_archive")=="6"
assert sql("SELECT body FROM pbx_migration_stage.inbox")=="Synthetic message é"
sql("UPDATE pbx_migration_stage.inbox SET body='changed'")
assert migrate(base+["verify",*target])==1
sql("UPDATE pbx_migration_stage.inbox SET body='Synthetic message é'")
assert migrate(base+["verify",*target])==0
sql("UPDATE pbx_migration_stage.accounts SET display_name='altered'")
assert migrate(base+["verify",*target])==1
sql("UPDATE pbx_migration_stage.accounts SET display_name='Test é'")
assert migrate(base+["verify",*target])==0
sql("ALTER TABLE pbx_migration_stage.accounts ADD COLUMN extra text")
assert migrate(base+["verify",*target])==1
sql("ALTER TABLE pbx_migration_stage.accounts DROP COLUMN extra")
assert migrate(base+["verify",*target])==0
assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in sources]==original
print("Native PostgreSQL typed staging, exact digest, non-overwrite, mutation detection, and read-only source passed")
