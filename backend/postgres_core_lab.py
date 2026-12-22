"""Native PostgreSQL implementation of the core Store contract in a lab ONLY.

No main.py/Compose runtime selection, account/session store, online migration,
cross-volume atomicity or HA. A fixed loopback endpoint is reserved for the
disposable native CI database; it cannot connect to the CDR service.
"""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import re
import uuid

from postgres_cdr import read_password, ArchiveUnavailable
from store import Store

DB = "pbx_core_lab"
USER = "pbx_core_lab_app"
PORT = 55433
VERSION = 1
MARKER = "core-postgres-lab.identity"


class CoreUnavailable(RuntimeError):
    pass


class Connection:
    """Only the core Store's fixed parameterized DML uses this dialect bridge."""
    def __init__(self, raw):
        self.raw=raw

    def execute(self, sql, params=()):
        # Core queries are code-controlled. Never interpolate external values.
        return self.raw.execute(sql.replace("?","%s"),params)


class PostgresCoreLabStore(Store):
    def __init__(self, directory: Path, generated: Path, password_file: Path):
        self.instance=None
        self.password_file=Path(password_file)
        self.directory=Path(directory)
        self.generated=Path(generated)
        for suffix in ("","-wal","-shm","-journal"):
            if os.path.lexists(self.directory/("pbx.sqlite3"+suffix)):
                raise CoreUnavailable("SQLite state cannot be attached to the PostgreSQL core lab")
        self.prepare_directories(self.directory,self.generated)
        marker=self.directory/MARKER
        if os.path.lexists(marker):
            if marker.is_symlink() or not marker.is_file() or marker.stat().st_size!=37:
                raise CoreUnavailable("Invalid PostgreSQL core lab identity")
            self.instance=marker.read_text().strip()
            self.check_uuid(self.instance)
        with self.connect() as c:
            self.current(c)
            namespace=c.execute("SELECT namespace FROM calendar_identity WHERE id=1").fetchone()
            if not namespace or not re.fullmatch(r"[a-f0-9]{32}",namespace[0]):
                raise CoreUnavailable("Invalid core calendar installation identity")
            # Probe actual table/column contracts without writing data.
            c.execute("SELECT id,revision,data FROM previous_settings LIMIT 0")
            c.execute("SELECT id,at,action,revision,actor,subject FROM audit LIMIT 0")
            c.execute("SELECT id,label,seconds FROM prompts LIMIT 0")
        if not marker.exists():
            try:
                fd=os.open(marker,os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_WRONLY,0o600)
                with os.fdopen(fd,"w") as stream:
                    stream.write(self.instance+"\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                fd=os.open(self.directory,os.O_RDONLY|os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError:
                raise CoreUnavailable("Unable to persist core lab identity") from None

    @staticmethod
    def check_uuid(value):
        try:
            if str(uuid.UUID(value))!=value:
                raise ValueError()
        except (TypeError,ValueError,AttributeError):
            raise CoreUnavailable("Invalid core lab identity") from None

    @contextmanager
    def connect(self):
        if any(k.startswith("PG") for k in os.environ):
            raise CoreUnavailable("Unexpected libpq environment")
        try:
            import psycopg
            password=read_password(self.password_file)
        except (ArchiveUnavailable,ImportError):
            raise CoreUnavailable("Core lab credential or driver unavailable") from None
        try:
            with psycopg.connect(host="127.0.0.1",port=PORT,dbname=DB,user=USER,
                    password=password,connect_timeout=5,sslmode="disable",gssencmode="disable",
                    options="-c search_path=pg_catalog,pbx_core -c statement_timeout=10000 -c lock_timeout=5000 -c idle_in_transaction_session_timeout=15000") as raw:
                role=raw.execute("""SELECT current_database(),current_user,
                    rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls,
                    has_schema_privilege(current_user,'pbx_core','CREATE'),
                    has_database_privilege(current_user,current_database(),'CREATE'),
                    has_database_privilege(current_user,current_database(),'TEMP')
                    FROM pg_catalog.pg_roles WHERE rolname=current_user""").fetchone()
                if role!=(DB,USER,False,False,False,False):
                    raise CoreUnavailable("Core lab role is not isolated")
                meta=raw.execute("SELECT version,instance_id::text FROM pbx_core.schema_version WHERE id=1").fetchone()
                if not meta or meta[0]!=VERSION:
                    raise CoreUnavailable("Unsupported core lab database version")
                self.check_uuid(meta[1])
                if self.instance is not None and self.instance!=meta[1]:
                    raise CoreUnavailable("Core lab database identity changed")
                self.instance=meta[1]
                yield Connection(raw)
        except psycopg.Error:
            raise CoreUnavailable("Core lab database operation refused or unconfirmed") from None

    def begin_write(self, conn):
        # Every core mutation serializes on the singleton, including prompt
        # metadata and generated snapshot publication. Subsequent statements
        # see the newly committed revision under READ COMMITTED.
        if conn.execute("SELECT id FROM settings WHERE id=1 FOR UPDATE").fetchone()!=(1,):
            raise CoreUnavailable("Missing core settings singleton")

    def begin_read(self, conn):
        # The only explicit core preview reads one atomic settings row; the
        # connection already has an active transaction after identity checks.
        pass

    def has_accounts(self, conn):
        if conn.execute("SELECT to_regclass('pbx_core.accounts')").fetchone()!=(None,):
            raise CoreUnavailable("Accounts are not supported by the isolated core lab")
        return False
