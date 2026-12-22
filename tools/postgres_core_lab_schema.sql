-- Dedicated disposable database only. Never run against the CDR DB or an
-- existing PBX. No IF NOT EXISTS: unexpected schema/roles must fail.
\set ON_ERROR_STOP on
\getenv password PBX_CORE_LAB_APP_PASSWORD
BEGIN;
CREATE ROLE pbx_core_lab_app LOGIN PASSWORD :'password' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
\unset password
REVOKE ALL ON DATABASE pbx_core_lab FROM PUBLIC;
GRANT CONNECT ON DATABASE pbx_core_lab TO pbx_core_lab_app;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA pbx_core;
REVOKE ALL ON SCHEMA pbx_core FROM PUBLIC;
GRANT USAGE ON SCHEMA pbx_core TO pbx_core_lab_app;
CREATE TABLE pbx_core.schema_version (id integer PRIMARY KEY CHECK(id=1),
    version integer NOT NULL CHECK(version=2), instance_id uuid NOT NULL DEFAULT gen_random_uuid());
INSERT INTO pbx_core.schema_version(id,version) VALUES(1,2);
CREATE TABLE pbx_core.settings (id integer PRIMARY KEY CHECK(id=1),
    revision bigint NOT NULL CHECK(revision>=0), data text NOT NULL);
INSERT INTO pbx_core.settings VALUES(1,0,'{}');
CREATE TABLE pbx_core.previous_settings (id integer PRIMARY KEY CHECK(id=1),
    revision bigint NOT NULL CHECK(revision>=0), data text NOT NULL);
CREATE TABLE pbx_core.audit (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at text NOT NULL, action text NOT NULL, revision bigint NOT NULL CHECK(revision>=0),
    actor text NOT NULL DEFAULT '',subject text NOT NULL DEFAULT '');
CREATE TABLE pbx_core.prompts (id text PRIMARY KEY, label text NOT NULL,
    seconds double precision NOT NULL CHECK(seconds>=0 AND seconds<'Infinity'::double precision));
CREATE TABLE pbx_core.calendar_identity (id integer PRIMARY KEY CHECK(id=1),
    namespace text NOT NULL CHECK(namespace ~ '^[a-f0-9]{32}$'));
INSERT INTO pbx_core.calendar_identity VALUES(1,replace(gen_random_uuid()::text,'-',''));
GRANT SELECT ON pbx_core.schema_version,pbx_core.calendar_identity TO pbx_core_lab_app;
GRANT SELECT,UPDATE ON pbx_core.settings TO pbx_core_lab_app;
GRANT SELECT,INSERT,UPDATE ON pbx_core.previous_settings TO pbx_core_lab_app;
GRANT SELECT,INSERT,DELETE ON pbx_core.audit TO pbx_core_lab_app;
GRANT USAGE ON SEQUENCE pbx_core.audit_id_seq TO pbx_core_lab_app;
GRANT SELECT,INSERT,UPDATE,DELETE ON pbx_core.prompts TO pbx_core_lab_app;
-- Synthetic account/session data only: PostgreSQL MVCC/WAL retention differs
-- from SQLite secure_delete. No production retention claim is made.
CREATE TABLE pbx_core.accounts(
    username text PRIMARY KEY, display_name text NOT NULL, department text NOT NULL,
    role text NOT NULL CHECK(role IN ('admin','operator','user')), extension text NOT NULL,
    enabled integer NOT NULL CHECK(enabled IN (0,1)),
    salt bytea NOT NULL CHECK(octet_length(salt)=16),
    password_hash bytea NOT NULL CHECK(octet_length(password_hash)=32),
    mfa_secret text NOT NULL DEFAULT '',mfa_last_step bigint NOT NULL DEFAULT -1,
    mfa_pending text NOT NULL DEFAULT '',mfa_pending_until bigint NOT NULL DEFAULT 0,
    directory_favorites text NOT NULL DEFAULT '[]',private_contacts text NOT NULL DEFAULT '[]');
CREATE UNIQUE INDEX enabled_extension_account ON pbx_core.accounts(extension) WHERE enabled=1 AND role='user';
CREATE TABLE pbx_core.account_sessions(
    digest text PRIMARY KEY, username text NOT NULL, issued bigint NOT NULL,last_seen bigint NOT NULL,
    session_order bigint GENERATED ALWAYS AS IDENTITY UNIQUE);
CREATE INDEX account_sessions_user ON pbx_core.account_sessions(username);
CREATE TABLE pbx_core.shared_contacts(identifier text PRIMARY KEY,version bigint NOT NULL,
    name text NOT NULL,number text NOT NULL UNIQUE);
CREATE TABLE pbx_core.oidc_bindings(username text PRIMARY KEY,provider text NOT NULL,subject text NOT NULL,
    UNIQUE(provider,subject));
CREATE TABLE pbx_core.declared_availability(username text PRIMARY KEY,extension text NOT NULL,
    revision bigint NOT NULL,status text NOT NULL,expires bigint NOT NULL);
CREATE TABLE pbx_core.login_attempts(username text NOT NULL,at bigint NOT NULL);
GRANT SELECT,INSERT,UPDATE,DELETE ON pbx_core.accounts,pbx_core.account_sessions,
    pbx_core.shared_contacts,pbx_core.oidc_bindings,pbx_core.declared_availability,pbx_core.login_attempts
    TO pbx_core_lab_app;
GRANT USAGE ON SEQUENCE pbx_core.account_sessions_session_order_seq TO pbx_core_lab_app;
COMMIT;
