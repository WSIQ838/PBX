"""Independent, read-only signed audit checkpoint for the disposable native core lab.

Fixed loopback CI endpoint only. Does not use the admin credential, access
configuration or read account secrets. The existing signed archive format
and overlap verification are reused without weakening validation.
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime,timezone
import os
from pathlib import Path
import sys

from audit_checkpoint import (FIELDS,FORMAT,INSTANCE,canonical,key_fingerprint,load_private,
                              validate_payload)
from postgres_core_lab import DB,PORT,VERSION,TABLES,PostgresCoreLabStore,CoreUnavailable
from postgres_cdr import read_password,ArchiveUnavailable

READER="pbx_core_lab_audit"


def create_postgres_checkpoint(password_file,key,instance,expected_uuid,now=None):
    if not INSTANCE.fullmatch(instance):
        raise ValueError("Invalid nonsecret deployment label")
    PostgresCoreLabStore.check_uuid(expected_uuid)
    if any(name.startswith("PG") for name in os.environ):
        raise CoreUnavailable("Unexpected libpq environment")
    try:
        import psycopg
        password=read_password(password_file)
    except (ArchiveUnavailable,ImportError):
        raise CoreUnavailable("Audit reader credential or driver unavailable") from None
    try:
        with psycopg.connect(host="127.0.0.1",port=PORT,dbname=DB,user=READER,password=password,
             sslmode="disable",gssencmode="disable",connect_timeout=5,
             options="-c search_path=pg_catalog,pbx_core -c statement_timeout=10000 -c lock_timeout=5000") as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            role=conn.execute("""SELECT current_database(),current_user,
                rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls,
                has_schema_privilege(current_user,'pbx_core','CREATE'),
                has_database_privilege(current_user,current_database(),'CREATE'),
                has_database_privilege(current_user,current_database(),'TEMP'),
                EXISTS(SELECT 1 FROM pg_catalog.pg_auth_members m WHERE m.member=pg_roles.oid)
                FROM pg_catalog.pg_roles WHERE rolname=current_user""").fetchone()
            if role!=(DB,READER,False,False,False,False,False):
                raise CoreUnavailable("Audit reader role is not isolated")
            rights=conn.execute("""SELECT c.relname,
                has_table_privilege(current_user,c.oid,'SELECT'),
                has_any_column_privilege(current_user,c.oid,'SELECT'),
                has_any_column_privilege(current_user,c.oid,'INSERT,UPDATE,REFERENCES'),
                has_table_privilege(current_user,c.oid,'DELETE,TRUNCATE,TRIGGER')
                FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname='pbx_core' AND c.relkind='r'""").fetchall()
            expected={(name,name in {"audit","schema_version"},name in {"audit","schema_version","settings"},
                       False,False) for name in TABLES}
            if set(rights)!=expected:
                raise CoreUnavailable("Unexpected audit reader grants")
            columns=conn.execute("""SELECT a.attname,has_column_privilege(current_user,c.oid,a.attnum,'SELECT')
                FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                JOIN pg_attribute a ON a.attrelid=c.oid
                WHERE n.nspname='pbx_core' AND c.relname='settings' AND a.attnum>0 AND NOT a.attisdropped""").fetchall()
            if set(columns)!={("id",False),("revision",True),("data",False)}:
                raise CoreUnavailable("Unexpected audit reader settings grants")
            meta=conn.execute("SELECT version,instance_id::text FROM pbx_core.schema_version WHERE id=1").fetchone()
            if meta!=(VERSION,expected_uuid):
                raise CoreUnavailable("Audit reader installation identity changed")
            # No access to settings.id: the schema enforces a singleton.
            revisions=conn.execute("SELECT revision FROM pbx_core.settings").fetchall()
            if len(revisions)!=1:
                raise CoreUnavailable("Missing audit reader revision")
            if conn.execute("""SELECT 1 FROM pbx_core.audit WHERE length(at)>128 OR
                length(action)>128 OR length(actor)>128 OR length(subject)>512 LIMIT 1""").fetchone():
                raise ValueError("Audit field exceeds checkpoint limits")
            events=conn.execute("SELECT id,at,action,revision,actor,subject FROM pbx_core.audit ORDER BY id LIMIT 1001").fetchall()
            payload=validate_payload({"format":FORMAT,"instance":instance,
                "created_at":(now or datetime.now(timezone.utc)).isoformat(),
                "key_fingerprint":key_fingerprint(key.public_key()),"revision":revisions[0][0],
                "events":[dict(zip(FIELDS,row)) for row in events]})
    except psycopg.Error:
        raise CoreUnavailable("Audit reader database operation refused") from None
    return {"payload":payload,"signature":base64.b64encode(key.sign(canonical(payload))).decode("ascii")}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--password-file",type=Path,required=True)
    parser.add_argument("--key",type=Path,required=True)
    parser.add_argument("--instance",required=True)
    parser.add_argument("--database-uuid",required=True)
    args=parser.parse_args()
    try:
        result=create_postgres_checkpoint(args.password_file,load_private(args.key),args.instance,args.database_uuid)
        print(canonical(result).decode("utf-8"))
    except (CoreUnavailable,OSError,ValueError,TypeError):
        print("Native core audit checkpoint refused; verify protected inputs, reader grants and database identity.",file=sys.stderr)
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
