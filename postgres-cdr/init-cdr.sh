#!/bin/sh
set -eu
# Executed only for a freshly initialized dedicated database, by the upstream
# entrypoint. The app credential is distinct from the bootstrap administrator.
app_password=$(cat /run/pbx-cdr/app-password)
case "$app_password" in
  *[!a-f0-9]*) echo 'Invalid app password format' >&2; exit 1;;
esac
[ "${#app_password}" -eq 64 ] || { echo 'Invalid app password length' >&2; exit 1; }
case "${POSTGRES_PASSWORD:-}" in
  *[!a-f0-9]*) echo 'Invalid bootstrap password format' >&2; exit 1;;
esac
[ "${#POSTGRES_PASSWORD}" -eq 64 ] && [ "$POSTGRES_PASSWORD" != "$app_password" ] || {
  echo 'Provision two independent 64-hex passwords' >&2; exit 1;
}
# psql obtains the secret from its short-lived environment, not argv or a SQL
# file. Disable statement/error-query logging for this provisioning transaction.
export PBX_CDR_INIT_PASSWORD="$app_password"
unset app_password
PGOPTIONS='-c log_statement=none -c log_min_error_statement=panic' \
psql -X -q --no-password --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -v ON_ERROR_STOP=1 <<'SQL'
\getenv password PBX_CDR_INIT_PASSWORD
BEGIN;
CREATE ROLE pbx_cdr_app LOGIN PASSWORD :'password' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
\unset password
REVOKE ALL ON DATABASE pbx_cdr_runtime FROM PUBLIC;
GRANT CONNECT ON DATABASE pbx_cdr_runtime TO pbx_cdr_app;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA pbx_cdr;
REVOKE ALL ON SCHEMA pbx_cdr FROM PUBLIC;
GRANT USAGE ON SCHEMA pbx_cdr TO pbx_cdr_app;
CREATE TABLE pbx_cdr.schema_version(id integer PRIMARY KEY CHECK(id=1),version integer NOT NULL CHECK(version=1),instance_id uuid NOT NULL DEFAULT gen_random_uuid());
INSERT INTO pbx_cdr.schema_version(id,version) VALUES(1,1);
CREATE TABLE pbx_cdr.cdr_archive(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    digest text UNIQUE NOT NULL CHECK(digest ~ '^[a-f0-9]{64}$'),
    start_utc text NOT NULL CHECK(length(start_utc)=19),
    source text NOT NULL CHECK(length(source)<=100),
    destination text NOT NULL CHECK(length(destination)<=100),
    context text NOT NULL CHECK(length(context)<=100),
    duration_seconds integer NOT NULL CHECK(duration_seconds BETWEEN 0 AND 604800),
    answered_seconds integer NOT NULL CHECK(answered_seconds BETWEEN 0 AND duration_seconds),
    disposition text NOT NULL CHECK(length(disposition)<=50),
    unique_id text NOT NULL CHECK(length(unique_id)<=100));
CREATE INDEX cdr_archive_date ON pbx_cdr.cdr_archive(start_utc,id);
CREATE TABLE pbx_cdr.cursor_state(
    id integer PRIMARY KEY CHECK(id=1),device bigint NOT NULL,inode bigint NOT NULL,
    position bigint NOT NULL CHECK(position>=0),
    prefix_length integer NOT NULL CHECK(prefix_length BETWEEN 0 AND 256),
    prefix_hash text NOT NULL CHECK(prefix_hash='' OR prefix_hash ~ '^[a-f0-9]{64}$'),
    skipping integer NOT NULL CHECK(skipping IN (0,1)),
    invalid bigint NOT NULL CHECK(invalid>=0),
    initial_truncated integer NOT NULL CHECK(initial_truncated IN (0,1)),
    rotations bigint NOT NULL CHECK(rotations>=0),last_sync bigint NOT NULL CHECK(last_sync>=0));
INSERT INTO pbx_cdr.cursor_state VALUES(1,-1,-1,0,0,'',0,0,0,0,0);
GRANT SELECT ON pbx_cdr.schema_version TO pbx_cdr_app;
GRANT SELECT,INSERT,DELETE ON pbx_cdr.cdr_archive TO pbx_cdr_app;
GRANT USAGE ON SEQUENCE pbx_cdr.cdr_archive_id_seq TO pbx_cdr_app;
GRANT SELECT,UPDATE ON pbx_cdr.cursor_state TO pbx_cdr_app;
COMMIT;
SQL
unset PBX_CDR_INIT_PASSWORD
