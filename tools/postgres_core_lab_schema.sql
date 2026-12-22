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
    version integer NOT NULL CHECK(version=1), instance_id uuid NOT NULL DEFAULT gen_random_uuid());
INSERT INTO pbx_core.schema_version(id,version) VALUES(1,1);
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
COMMIT;
