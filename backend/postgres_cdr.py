"""Optional single-engine PostgreSQL CDR runtime; not the core PBX store."""
from __future__ import annotations
from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat
import uuid

from call_archive import ArchiveUnavailable, CallArchive, FIELDS

DB_HOST="cdr-db"
DB_NAME="pbx_cdr_runtime"
DB_USER="pbx_cdr_app"
PASSWORD_FILE=Path("/run/pbx-cdr/app-password")
MARKER="cdr-postgres.enabled"
MARKER_CONTENT=b"PBX PostgreSQL CDR runtime v1\n"
SCHEMA_VERSION=1


def read_password(path=PASSWORD_FILE):
    """Read a separate mounted secret, never a DSN, environment value or URL."""
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError()
            raw=stream.read(129)
        secret=raw.rstrip(b"\r\n")
        if len(raw)>128 or not re.fullmatch(rb"[a-f0-9]{64}",secret):
            raise ValueError()
        return secret.decode("ascii")
    except (OSError,ValueError):
        raise ArchiveUnavailable("Invalid or unavailable PostgreSQL CDR secret") from None


def marker_bytes(instance):
    try:
        if str(uuid.UUID(instance))!=instance:raise ValueError()
    except (ValueError,TypeError,AttributeError):
        raise ArchiveUnavailable("Invalid PostgreSQL CDR instance identity") from None
    return MARKER_CONTENT+instance.encode("ascii")+b"\n"


def postgres_selected(directory):
    """Return the sticky selected database identity, or None before selection."""
    marker=Path(directory)/MARKER
    if marker.is_symlink():
        raise ArchiveUnavailable("Invalid PostgreSQL CDR selection marker")
    if not marker.exists():return None
    try:
        if not marker.is_file() or marker.stat().st_size!=len(MARKER_CONTENT)+37:raise ValueError()
        content=marker.read_bytes()
        instance=content[len(MARKER_CONTENT):-1].decode("ascii")
        if content!=marker_bytes(instance):raise ValueError()
    except (ValueError,OSError,UnicodeError):
        raise ArchiveUnavailable("Invalid PostgreSQL CDR selection marker") from None
    return instance


def require_fresh_archive(directory):
    # No implicit migration or silent orphaning of the prior SQLite backlog.
    directory=Path(directory)
    for suffix in ("","-wal","-shm","-journal"):
        path=directory/("cdr-archive.sqlite3"+suffix)
        if path.exists() or path.is_symlink():
            raise ArchiveUnavailable("Existing SQLite call archive requires an explicit migration")


def mark_postgres(directory,instance):
    content=marker_bytes(instance)
    selected=postgres_selected(directory)
    if selected is not None:
        if selected!=instance:raise ArchiveUnavailable("PostgreSQL CDR database identity changed")
        return
    try:
        fd=os.open(Path(directory)/MARKER,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"wb") as stream:
            stream.write(content);stream.flush();os.fsync(stream.fileno())
    except FileExistsError:
        if postgres_selected(directory)!=instance:raise ArchiveUnavailable("CDR selection changed")
    except OSError:
        raise ArchiveUnavailable("Unable to persist PostgreSQL CDR selection") from None


class PostgresCallArchive(CallArchive):
    storage="postgresql"
    records_table="pbx_cdr.cdr_archive"
    cursor_table="pbx_cdr.cursor_state"
    substring_function="strpos"
    cursor_lock=" FOR UPDATE"

    def __init__(self,source,retention_days=90,max_records=100000,password_file=PASSWORD_FILE):
        self._configure(source,retention_days,max_records)
        self.password_file=Path(password_file)
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError:
            raise ArchiveUnavailable("PostgreSQL CDR driver unavailable") from None
        self.driver=psycopg
        self.row_factory=dict_row
        self.instance_id=None
        with self.transaction() as c:
            self.instance_id=c.execute("SELECT instance_id::text AS instance FROM pbx_cdr.schema_version WHERE id=1").fetchone()["instance"]
            marker_bytes(self.instance_id)
            role=c.execute("""SELECT current_database() AS db,current_user AS login,
                rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls AS privileged,
                has_schema_privilege(current_user,'pbx_cdr','CREATE') AS schema_create,
                has_database_privilege(current_user,current_database(),'CREATE') AS db_create,
                has_database_privilege(current_user,current_database(),'TEMP') AS db_temp
                FROM pg_catalog.pg_roles WHERE rolname=current_user""").fetchone()
            if not role or role["db"]!=DB_NAME or role["login"]!=DB_USER or any(role[k] for k in ("privileged","schema_create","db_create","db_temp")):
                raise ArchiveUnavailable("PostgreSQL CDR role or database is not isolated")
            if c.execute(f"SELECT id FROM {self.cursor_table} WHERE id=1").fetchone()!={"id":1}:
                raise ArchiveUnavailable("PostgreSQL CDR cursor unavailable")
            c.execute(f"SELECT id,digest,{','.join(FIELDS)} FROM {self.records_table} LIMIT 0")

    def connect(self):
        # Refuse implicit libpq routing/configuration overrides. This adapter
        # only uses the private Compose network and fixed database identity.
        if any(k.startswith("PG") for k in os.environ):
            raise ArchiveUnavailable("Unexpected PostgreSQL client environment")
        try:
            return self.driver.connect(host=DB_HOST,port=5432,dbname=DB_NAME,user=DB_USER,
                password=read_password(self.password_file),connect_timeout=5,
                sslmode="disable",gssencmode="disable",row_factory=self.row_factory,
                options="-c search_path=pg_catalog -c statement_timeout=10000 -c lock_timeout=5000 -c idle_in_transaction_session_timeout=15000")
        except self.driver.Error:
            raise ArchiveUnavailable("PostgreSQL CDR archive unavailable") from None

    @contextmanager
    def transaction(self,write=False):
        try:
            with self.connect() as c:
                if not write:c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                metadata=c.execute("SELECT version,instance_id::text AS instance FROM pbx_cdr.schema_version WHERE id=1").fetchone()
                if not metadata or metadata["version"]!=SCHEMA_VERSION:
                    raise ArchiveUnavailable("Unsupported PostgreSQL CDR schema")
                if self.instance_id is not None and metadata["instance"]!=self.instance_id:
                    raise ArchiveUnavailable("PostgreSQL CDR database identity changed")
                yield c
        except self.driver.Error:
            raise ArchiveUnavailable("PostgreSQL CDR archive unavailable") from None

    @staticmethod
    def execute(c,sql,args=()):
        # Only the shared archive's fixed SQL templates reach this method.
        # User-entered filter values and record text remain bound parameters.
        return c.execute(sql.replace("?","%s"),args)


def select_archive(directory,source,enabled,backend,days,max_records,password_file=PASSWORD_FILE):
    """Explicitly choose one backend; never silently change stores."""
    if enabled not in ("0","1") or backend not in ("sqlite","postgresql"):
        raise ValueError("Invalid CDR archive selection")
    if enabled=="0":
        if backend!="sqlite":raise ValueError("PostgreSQL CDR requires enabled archive")
        return None
    days,max_records=int(days),int(max_records)
    directory=Path(directory)
    selected=postgres_selected(directory)
    if backend=="sqlite":
        if selected:raise ArchiveUnavailable("PostgreSQL CDR selected; explicit offline rollback required")
        return CallArchive(directory/"cdr-archive.sqlite3",source,days,max_records)
    require_fresh_archive(directory)
    archive=PostgresCallArchive(source,days,max_records,password_file)
    mark_postgres(directory,archive.instance_id)
    return archive
