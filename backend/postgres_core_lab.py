"""Native PostgreSQL implementation of the core Store contract in a lab ONLY.

No production runtime selection, account retention, online migration, cross-volume
atomicity or HA. Fixed endpoints are reserved for the disposable native CI and
private core Compose databases; neither can connect to the CDR service.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime,timezone
import os
import hashlib
from pathlib import Path
import re
import uuid

from postgres_cdr import read_password, ArchiveUnavailable
from store import Store,StoreUnavailable

DB = "pbx_core_lab"
USER = "pbx_core_lab_app"
PORT = 55433
VERSION = 6
MARKER = "core-postgres-lab.identity"
IMPORT_PENDING = "core-postgres-import.pending"

# Startup structural contract. Exact owner, role grants and revocation
# trigger function bodies are checked; a damaged schema never becomes a lab
# runtime. This is not a substitute for a production database audit.
BOOTSTRAP = "pbx_core_lab_bootstrap"
TABLES = frozenset((
    "schema_version","settings","previous_settings","audit","prompts","calendar_identity",
    "accounts","account_sessions","shared_contacts","oidc_bindings","declared_availability",
    "login_attempts","calendar_signal_grants","chat_members","chat_messages","enrollments",
    "device_inventory","branch_fleet_sites","branch_delivery_sites","message_attempts",
    "message_origins","message_text_history","portal_sms_grant","portal_sms_attempts",
    "portal_sms_secondary_grants",
))
TABLE_GRANTS = {name:frozenset(("SELECT","INSERT","UPDATE","DELETE")) for name in TABLES}
TABLE_GRANTS.update({
    "schema_version":frozenset(("SELECT",)),
    "calendar_identity":frozenset(("SELECT",)),
    "settings":frozenset(("SELECT","UPDATE")),
    "previous_settings":frozenset(("SELECT","INSERT","UPDATE")),
    "audit":frozenset(("SELECT","INSERT","DELETE")),
})
PRIVILEGES=("SELECT","INSERT","UPDATE","DELETE","TRUNCATE","REFERENCES","TRIGGER")
SEQUENCES=frozenset(("account_sessions_session_order_seq",
                     "chat_messages_message_order_seq","message_attempts_attempt_order_seq"))
TRIGGERS={
    ("settings","calendar_signal_revision"):("calendar_revision_revocation",17,True),
    ("accounts","account_privacy_update"):("account_privacy_revocation",17,False),
    ("accounts","account_privacy_delete"):("account_privacy_revocation",9,False),
    ("oidc_bindings","binding_privacy_change"):("binding_privacy_revocation",29,False),
    ("message_attempts","message_attempt_deleted"):("message_attempt_revocation",9,False),
    ("portal_sms_grant","personal_primary_deleted"):("personal_grant_revocation",9,False),
    ("portal_sms_secondary_grants","personal_secondary_deleted"):("personal_grant_revocation",9,False),
}
INDEXES={
    "enabled_extension_account":("accounts",True),
    "device_asset_nocase":("device_inventory",False),
    "branch_name_nocase":("branch_fleet_sites",False),
}
FUNCTION_SHA256 = {'calendar_revision_revocation': '15d1d4c6ea78085517703ef819d2673dc39bad7b80110a6c77620001aa7f824e', 'account_privacy_revocation': '15891007cc058c177f8c53ae7f6a268b4fd99ce934fd5f89b1af302db78cbc19', 'binding_privacy_revocation': 'd19cac49a045645a794de2db8beaf8758f07b5e9ac3f1c655cc37cdd931fb391', 'message_attempt_revocation': 'e7dc10e46174804c15cc644ad7c7730eb957cc52bb1b5a2b2b9ef92b0348ba2d', 'personal_grant_revocation': '0659c269ac270d71982af668824470c7b65995422c6e8f9a41e6aab125fd8f5a'}



class CoreUnavailable(StoreUnavailable):
    pass


class Connection:
    """Only the core Store's fixed parameterized DML uses this dialect bridge."""
    def __init__(self, raw):
        self.raw=raw

    def execute(self, sql, params=()):
        # Core queries are code-controlled. Never interpolate external values.
        return self.raw.execute(sql.replace("?","%s"),params)

    def executemany(self, sql, params):
        with self.raw.cursor() as cursor:
            cursor.executemany(sql.replace("?","%s"),params)


class AccountRow:
    """Tuple iteration/indexing and named lookup, like SQLite Row."""
    def __init__(self, names, values):
        self.names=names
        self.values=values
        self.index={name:i for i,name in enumerate(names)}

    def __getitem__(self,key):
        return self.values[self.index[key] if isinstance(key,str) else key]

    def __iter__(self):
        return iter(self.values)

    def __len__(self):
        return len(self.values)

    def keys(self):
        return self.names


def account_row(cursor):
    names=tuple(col.name for col in (cursor.description or ()))
    return lambda values:AccountRow(names,values)


class PostgresCoreLabStore(Store):
    host="127.0.0.1"
    port=PORT
    allow_live_messaging=False
    message_order="attempt_order"
    session_order="session_order"
    chat_order="message_order"
    chat_unbounded_limit="LIMIT ALL"

    def __init__(self, directory: Path, generated: Path, password_file: Path):
        self.instance=None
        self.password_file=Path(password_file)
        self.directory=Path(directory)
        self.generated=Path(generated)
        if os.path.lexists(self.directory/IMPORT_PENDING):
            raise CoreUnavailable("Incomplete core import; isolate target for manual recovery")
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
            self.verify_catalog(c)
            self.current(c)
            namespace=c.execute("SELECT namespace FROM calendar_identity WHERE id=1").fetchone()
            if not namespace or not re.fullmatch(r"[a-f0-9]{32}",namespace[0]):
                raise CoreUnavailable("Invalid core calendar installation identity")
            # Probe actual table/column contracts without writing data.
            c.execute("SELECT id,revision,data FROM previous_settings LIMIT 0")
            c.execute("SELECT id,at,action,revision,actor,subject FROM audit LIMIT 0")
            c.execute("SELECT id,label,seconds FROM prompts LIMIT 0")
            if not marker.exists():
                self.validate_first_selection(c)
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

    def validate_first_selection(self,conn):
        # The in-process lab is also an explicit isolated test harness.
        pass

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
            with psycopg.connect(host=self.host,port=self.port,dbname=DB,user=USER,
                    password=password,connect_timeout=5,sslmode="disable",gssencmode="disable",
                    options="-c search_path=pg_catalog,pbx_core -c statement_timeout=10000 -c lock_timeout=5000 -c idle_in_transaction_session_timeout=15000") as raw:
                self.require_writable_primary(raw)
                role=raw.execute("""SELECT current_database(),current_user,
                    rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls,
                    has_schema_privilege(current_user,'pbx_core','CREATE'),
                    has_database_privilege(current_user,current_database(),'CREATE'),
                    has_database_privilege(current_user,current_database(),'TEMP'),
                    EXISTS(SELECT 1 FROM pg_catalog.pg_auth_members m WHERE m.member=pg_roles.oid)
                    FROM pg_catalog.pg_roles WHERE rolname=current_user""").fetchone()
                if role!=(DB,USER,False,False,False,False,False):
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

    @staticmethod
    def require_writable_primary(raw):
        # Reject hot standbys and read-only primaries before issuing any Store
        # operations, even reads. A writable server alone does NOT prove
        # exclusive leadership or fencing of another primary.
        if raw.execute("SELECT pg_is_in_recovery(),current_setting('transaction_read_only')").fetchone()!=(False,"off"):
            raise CoreUnavailable("Core lab requires a writable primary")

    @staticmethod
    def verify_catalog(conn):
        table_rows=conn.execute("""SELECT c.relname,pg_get_userbyid(c.relowner),p.privilege,
            has_table_privilege(current_user,c.oid,p.privilege)
            FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p(privilege)
            WHERE n.nspname='pbx_core' AND c.relkind='r'""").fetchall()
        grants={}
        for name,owner,privilege,allowed in table_rows:
            if owner!=BOOTSTRAP or privilege not in PRIVILEGES:
                raise CoreUnavailable("Unexpected core lab table ownership")
            grants.setdefault(name,set())
            if allowed:
                grants[name].add(privilege)
        if grants!=TABLE_GRANTS or len(table_rows)!=len(TABLES)*len(PRIVILEGES):
            raise CoreUnavailable("Unexpected core lab table or grants")
        # A column-only grant must not bypass immutable identity privileges.
        identity_privileges=conn.execute("""SELECT c.relname,
            has_any_column_privilege(current_user,c.oid,'INSERT'),
            has_any_column_privilege(current_user,c.oid,'UPDATE'),
            has_any_column_privilege(current_user,c.oid,'REFERENCES')
            FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='pbx_core' AND c.relname IN ('schema_version','calendar_identity')""").fetchall()
        if set(identity_privileges)!={("schema_version",False,False,False),("calendar_identity",False,False,False)}:
            raise CoreUnavailable("Unexpected identity column privilege")
        sequence_rows=conn.execute("""SELECT c.relname,pg_get_userbyid(c.relowner),
            has_sequence_privilege(current_user,c.oid,'USAGE'),
            has_sequence_privilege(current_user,c.oid,'SELECT'),
            has_sequence_privilege(current_user,c.oid,'UPDATE')
            FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='pbx_core' AND c.relkind='S'""").fetchall()
        if set(sequence_rows)!={(name,BOOTSTRAP,True,False,False) for name in SEQUENCES}:
            raise CoreUnavailable("Unexpected core lab sequence grants")
        actual={}
        for table,trigger,enabled,kind,condition,function,namespace,owner,definer,source,options in conn.execute("""
            SELECT c.relname,t.tgname,t.tgenabled::text,t.tgtype::integer,t.tgqual IS NOT NULL,
            p.proname,pn.nspname,pg_get_userbyid(p.proowner),p.prosecdef,p.prosrc,p.proconfig
            FROM pg_catalog.pg_trigger t JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
            JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            JOIN pg_catalog.pg_proc p ON p.oid=t.tgfoid
            JOIN pg_catalog.pg_namespace pn ON pn.oid=p.pronamespace
            WHERE n.nspname='pbx_core' AND NOT t.tgisinternal"""):
            if (enabled!="O" or namespace!="pbx_core" or owner!=BOOTSTRAP or definer
                    or options!=["search_path=pg_catalog"]
                    or hashlib.sha256(source.encode()).hexdigest()!=FUNCTION_SHA256.get(function)):
                raise CoreUnavailable("Unexpected or disabled core lab revocation trigger")
            actual[(table,trigger)]=(function,kind,condition)
        if actual!=TRIGGERS:
            raise CoreUnavailable("Missing or unexpected core lab revocation trigger")
        indexes={}
        for name,table,unique,valid,ready,partial in conn.execute("""SELECT i.relname,t.relname,x.indisunique,x.indisvalid,x.indisready,x.indpred IS NOT NULL
            FROM pg_catalog.pg_index x JOIN pg_catalog.pg_class i ON i.oid=x.indexrelid
            JOIN pg_catalog.pg_class t ON t.oid=x.indrelid JOIN pg_catalog.pg_namespace n ON n.oid=t.relnamespace
            WHERE n.nspname='pbx_core' AND i.relname IN ('enabled_extension_account','device_asset_nocase','branch_name_nocase')"""):
            if not (unique and valid and ready):
                raise CoreUnavailable("Invalid core lab uniqueness index")
            indexes[name]=(table,partial)
        if indexes!=INDEXES:
            raise CoreUnavailable("Missing core lab uniqueness index")

    def audit_event(self, conn, action, revision, actor="local-recovery", subject=""):
        # PostgreSQL sequences advance even when a write rolls back. Allocate
        # committed audit IDs under the shared transaction lock instead, so the
        # signed checkpoint's contiguous retained-history contract is preserved.
        self.begin_write(conn)
        conn.execute("""INSERT INTO audit(id,at,action,revision,actor,subject)
            SELECT COALESCE(MAX(id),0)+1,?,?,?,?,? FROM audit""",
            (datetime.now(timezone.utc).isoformat(),action,revision,actor,subject))
        conn.execute("DELETE FROM audit WHERE id <= (SELECT COALESCE(MAX(id),0)-1000 FROM audit)")

    def begin_write(self, conn):
        # Every core mutation serializes on the singleton, including prompt
        # metadata and generated snapshot publication. Subsequent statements
        # see the newly committed revision under READ COMMITTED.
        row=conn.execute("SELECT id FROM settings WHERE id=1 FOR UPDATE").fetchone()
        if row is None or row[0]!=1:
            raise CoreUnavailable("Missing core settings singleton")

    def begin_read(self, conn):
        # Called only before the business query. Discard the identity-probe
        # transaction, then recheck identity inside the consistent read.
        conn.raw.rollback()
        conn.raw.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        row=conn.execute("SELECT version,instance_id::text FROM schema_version WHERE id=1").fetchone()
        if row is None or tuple(row)!=(VERSION,self.instance):
            raise CoreUnavailable("Core lab database identity changed")

    def has_table(self,conn,name):
        if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}",name):
            raise CoreUnavailable("Unexpected feature table")
        return conn.execute("SELECT to_regclass(?)",("pbx_core."+name,)).fetchone()[0] is not None

    def initialize_accounts(self, ddl):
        # The restricted app never runs DDL. Require all owner-provisioned
        # tables and explicit columns before any account operation.
        with self.connect() as conn:
            for table,fields in {
                "accounts":"username,display_name,department,role,extension,enabled,salt,password_hash,mfa_secret,mfa_last_step,mfa_pending,mfa_pending_until,directory_favorites,private_contacts",
                "account_sessions":"digest,username,issued,last_seen,session_order",
                "shared_contacts":"identifier,version,name,number",
                "oidc_bindings":"username,provider,subject",
                "declared_availability":"username,extension,revision,status,expires",
                "login_attempts":"username,at",
            }.items():
                conn.execute("SELECT "+fields+" FROM "+table+" LIMIT 0")
            # Optional additive schema-v6 field: existing owner-provisioned
            # databases without it continue to run, with history unavailable.
            field=conn.execute("""SELECT data_type,is_nullable,column_default FROM information_schema.columns
                WHERE table_schema='pbx_core' AND table_name='accounts' AND column_name='private_call_journal'""").fetchone()
            if field is not None and tuple(field)!=("text","NO","'{}'::text"):
                raise CoreUnavailable("Invalid browser history column")
            self.browser_history_supported=field is not None

    def initialize_feature(self,name,ddl):
        contracts={
            "messaging":{"message_attempts":"request_id,timestamp,actor,recipient,mode,kind,provider_id,status,attempt_order",
                         "message_origins":"request_id,sender","message_text_history":"request_id,sender,body"},
            "personal_messaging":{"portal_sms_grant":"singleton,grant_id,username,extension,policy,since",
                                  "portal_sms_attempts":"request_id,grant_id",
                                  "portal_sms_secondary_grants":"sender,grant_id,username,extension,policy,since"},
            "enrollment":{"enrollments":"digest,extension,revision,kind,mac,expires,issuer",
                          "device_inventory":"extension,version,asset_tag,model,mac,template,claimed_at,claimed_revision"},
            "branch_fleet":{"branch_fleet_sites":"identifier,name,expected_phones,version,digest,expires,last_seen,sampled_at,report"},
            "branch_delivery":{"branch_delivery_sites":"identifier,site_version,revision,digest,expires,recipient,signer,package_id,package_expires,capsule"},
            "calendar_presence":{"calendar_signal_grants":"username,extension,revision,digest,expires,last_seen,status,status_expires"},
            "internal_chat":{"chat_members":"username,extension,member_id",
                             "chat_messages":"id,sender,recipient,at,body,seen,message_order"},
        }
        if name not in contracts:
            raise CoreUnavailable("Unsupported synthetic feature schema")
        with self.connect() as conn:
            for table,fields in contracts[name].items():
                conn.execute("SELECT "+fields+" FROM "+table+" LIMIT 0")

    def enable_secure_delete(self,conn):
        # Logical row revocation only, for disposable synthetic lab data.
        # PostgreSQL cannot offer the SQLite secure_delete guarantee here.
        pass

    @contextmanager
    def account_connection(self):
        # Explicitly synthetic only. No claim of equivalence to SQLite's
        # secure_delete setting: PostgreSQL MVCC and WAL keep old versions.
        with self.connect() as conn:
            conn.raw.row_factory=account_row
            yield conn


class PostgresCoreRuntimeLabStore(PostgresCoreLabStore):
    """Fixed private Compose endpoint, explicitly separate from production."""
    host="core-db"
    port=5432

    def __init__(self,directory,generated,password_file=Path("/run/pbx-core/app-password")):
        state=Path(directory)
        generated=Path(generated)
        if not os.path.lexists(state/MARKER):
            # A first lab activation requires new, empty named volumes.
            # Permit only an empty prompt directory left by a failed attempt.
            if state.exists():
                for child in state.iterdir():
                    if child.name!="prompts" or child.is_symlink() or not child.is_dir() or any(child.iterdir()):
                        raise CoreUnavailable("PostgreSQL core lab requires a new state volume")
            if generated.exists() and any(generated.iterdir()):
                raise CoreUnavailable("PostgreSQL core lab requires a new generated volume")
        super().__init__(state,generated,password_file)


    def validate_first_selection(self,conn):
        # Lost state markers must not silently attach to a used database.
        from config import Configuration
        revision,config=self.current(conn)
        if revision!=0 or config!=Configuration():
            raise CoreUnavailable("PostgreSQL core lab target is not pristine")
        for table in ("previous_settings","audit","prompts","accounts","account_sessions",
                      "shared_contacts","oidc_bindings","declared_availability","login_attempts",
                      "calendar_signal_grants","chat_members","chat_messages","enrollments",
                      "device_inventory","branch_fleet_sites","branch_delivery_sites","message_attempts",
                      "message_origins","message_text_history","portal_sms_grant","portal_sms_attempts",
                      "portal_sms_secondary_grants"):
            if conn.execute("SELECT 1 FROM "+table+" LIMIT 1").fetchone() is not None:
                raise CoreUnavailable("PostgreSQL core lab target is not pristine")
