-- Dedicated disposable database only. Never run against the CDR DB or an
-- existing PBX. No IF NOT EXISTS: unexpected schema/roles must fail.
\set ON_ERROR_STOP on
\getenv password PBX_CORE_LAB_APP_PASSWORD
BEGIN;
CREATE ROLE pbx_core_lab_app LOGIN PASSWORD :'password' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
\unset password
-- Independent audit reader stays NOLOGIN unless explicitly provisioned by
-- the operator of the disposable native lab. It never receives app privileges.
CREATE ROLE pbx_core_lab_audit NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
REVOKE ALL ON DATABASE pbx_core_lab FROM PUBLIC;
GRANT CONNECT ON DATABASE pbx_core_lab TO pbx_core_lab_app;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA pbx_core;
REVOKE ALL ON SCHEMA pbx_core FROM PUBLIC;
GRANT USAGE ON SCHEMA pbx_core TO pbx_core_lab_app;
CREATE TABLE pbx_core.schema_version (id integer PRIMARY KEY CHECK(id=1),
    version integer NOT NULL CHECK(version=6), instance_id uuid NOT NULL DEFAULT gen_random_uuid());
INSERT INTO pbx_core.schema_version(id,version) VALUES(1,6);
CREATE TABLE pbx_core.settings (id integer PRIMARY KEY CHECK(id=1),
    revision bigint NOT NULL CHECK(revision>=0), data text NOT NULL);
INSERT INTO pbx_core.settings VALUES(1,0,'{}');
CREATE TABLE pbx_core.previous_settings (id integer PRIMARY KEY CHECK(id=1),
    revision bigint NOT NULL CHECK(revision>=0), data text NOT NULL);
CREATE TABLE pbx_core.audit (id bigint PRIMARY KEY CHECK(id>0),
    at text NOT NULL, action text NOT NULL, revision bigint NOT NULL CHECK(revision>=0),
    actor text NOT NULL DEFAULT '',subject text NOT NULL DEFAULT '');
CREATE TABLE pbx_core.prompts (id text PRIMARY KEY, label text NOT NULL,
    seconds double precision NOT NULL CHECK(seconds>=0 AND seconds<'Infinity'::double precision));
CREATE TABLE pbx_core.calendar_identity (id integer PRIMARY KEY CHECK(id=1),
    namespace text NOT NULL CHECK(namespace ~ '^[a-f0-9]{32}$'));
INSERT INTO pbx_core.calendar_identity VALUES(1,replace(gen_random_uuid()::text,'-',''));
GRANT CONNECT ON DATABASE pbx_core_lab TO pbx_core_lab_audit;
GRANT USAGE ON SCHEMA pbx_core TO pbx_core_lab_audit;
GRANT SELECT ON pbx_core.schema_version,pbx_core.audit TO pbx_core_lab_audit;
GRANT SELECT(revision) ON pbx_core.settings TO pbx_core_lab_audit;
GRANT SELECT ON pbx_core.schema_version,pbx_core.calendar_identity TO pbx_core_lab_app;
GRANT SELECT,UPDATE ON pbx_core.settings TO pbx_core_lab_app;
GRANT SELECT,INSERT,UPDATE ON pbx_core.previous_settings TO pbx_core_lab_app;
GRANT SELECT,INSERT,DELETE ON pbx_core.audit TO pbx_core_lab_app;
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
    directory_favorites text NOT NULL DEFAULT '[]',private_contacts text NOT NULL DEFAULT '[]',
    private_call_journal text NOT NULL DEFAULT '{}');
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
CREATE TABLE pbx_core.calendar_signal_grants(
    username text PRIMARY KEY,extension text NOT NULL,revision bigint NOT NULL,
    digest text NOT NULL UNIQUE,expires bigint NOT NULL,last_seen bigint NOT NULL DEFAULT 0,
    status text NOT NULL DEFAULT '',status_expires bigint NOT NULL DEFAULT 0);
CREATE TABLE pbx_core.chat_members(
    username text PRIMARY KEY,extension text NOT NULL,member_id text NOT NULL UNIQUE);
CREATE TABLE pbx_core.chat_messages(
    id text PRIMARY KEY,sender text NOT NULL,recipient text NOT NULL,
    at bigint NOT NULL,body text NOT NULL,seen integer NOT NULL DEFAULT 0 CHECK(seen IN (0,1)),
    message_order bigint GENERATED ALWAYS AS IDENTITY UNIQUE);
CREATE INDEX chat_sender_time ON pbx_core.chat_messages(sender,at);
CREATE INDEX chat_recipient_time ON pbx_core.chat_messages(recipient,at);
CREATE INDEX chat_time ON pbx_core.chat_messages(at);
GRANT SELECT,INSERT,UPDATE,DELETE ON pbx_core.calendar_signal_grants,pbx_core.chat_members,pbx_core.chat_messages TO pbx_core_lab_app;
GRANT USAGE ON SEQUENCE pbx_core.chat_messages_message_order_seq TO pbx_core_lab_app;
-- Native revocation triggers are transactional with the same settings/account
-- mutation. Fully qualify relations; no security-definer privilege escalation.
CREATE FUNCTION pbx_core.calendar_revision_revocation() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    DELETE FROM pbx_core.calendar_signal_grants;
    RETURN NEW;
END;
$$;
CREATE TRIGGER calendar_signal_revision AFTER UPDATE OF revision ON pbx_core.settings
FOR EACH ROW WHEN (OLD.revision<>NEW.revision)
EXECUTE FUNCTION pbx_core.calendar_revision_revocation();
CREATE FUNCTION pbx_core.account_privacy_revocation() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE revoke_calendar boolean; revoke_chat boolean;
BEGIN
    IF TG_OP='DELETE' THEN
        revoke_calendar:=true; revoke_chat:=true;
    ELSE
        revoke_calendar:=OLD.extension<>NEW.extension OR OLD.role<>NEW.role OR OLD.enabled<>NEW.enabled
                         OR OLD.salt<>NEW.salt OR OLD.mfa_secret<>NEW.mfa_secret;
        revoke_chat:=OLD.extension<>NEW.extension OR OLD.role<>NEW.role OR OLD.enabled<>NEW.enabled
                     OR OLD.salt<>NEW.salt OR (OLD.mfa_secret<>'' AND NEW.mfa_secret='');
    END IF;
    IF revoke_calendar THEN
        DELETE FROM pbx_core.calendar_signal_grants WHERE username=OLD.username;
    END IF;
    IF revoke_chat THEN
        DELETE FROM pbx_core.portal_sms_grant WHERE username=OLD.username;
        DELETE FROM pbx_core.portal_sms_secondary_grants WHERE username=OLD.username;
        DELETE FROM pbx_core.chat_messages WHERE sender IN
            (SELECT member_id FROM pbx_core.chat_members WHERE username=OLD.username)
            OR recipient IN (SELECT member_id FROM pbx_core.chat_members WHERE username=OLD.username);
        DELETE FROM pbx_core.chat_members WHERE username=OLD.username;
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER account_privacy_update AFTER UPDATE OF extension,role,enabled,salt,mfa_secret ON pbx_core.accounts
FOR EACH ROW EXECUTE FUNCTION pbx_core.account_privacy_revocation();
CREATE TRIGGER account_privacy_delete AFTER DELETE ON pbx_core.accounts
FOR EACH ROW EXECUTE FUNCTION pbx_core.account_privacy_revocation();
CREATE FUNCTION pbx_core.binding_privacy_revocation() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE owner_name text;
BEGIN
    IF TG_OP='INSERT' THEN owner_name:=NEW.username; ELSE owner_name:=OLD.username; END IF;
    DELETE FROM pbx_core.calendar_signal_grants WHERE username=owner_name;
    IF TG_OP='UPDATE' THEN
        DELETE FROM pbx_core.calendar_signal_grants WHERE username=NEW.username;
    END IF;
    DELETE FROM pbx_core.portal_sms_grant WHERE username=owner_name;
    DELETE FROM pbx_core.portal_sms_secondary_grants WHERE username=owner_name;
    DELETE FROM pbx_core.chat_messages WHERE sender IN
        (SELECT member_id FROM pbx_core.chat_members WHERE username=owner_name)
        OR recipient IN (SELECT member_id FROM pbx_core.chat_members WHERE username=owner_name);
    DELETE FROM pbx_core.chat_members WHERE username=owner_name;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER binding_privacy_change AFTER INSERT OR UPDATE OR DELETE ON pbx_core.oidc_bindings
FOR EACH ROW EXECUTE FUNCTION pbx_core.binding_privacy_revocation();
REVOKE ALL ON FUNCTION pbx_core.calendar_revision_revocation(),pbx_core.account_privacy_revocation(),pbx_core.binding_privacy_revocation() FROM PUBLIC;
CREATE TABLE pbx_core.enrollments(
    digest text PRIMARY KEY,extension text UNIQUE,revision bigint,kind text,mac text,expires bigint,issuer text);
CREATE TABLE pbx_core.device_inventory(
    extension text PRIMARY KEY,version bigint NOT NULL,asset_tag text NOT NULL,
    model text NOT NULL,mac text NOT NULL UNIQUE,template text NOT NULL,
    claimed_at bigint,claimed_revision bigint);
-- Asset tags and site labels are restricted to ASCII by the application;
-- the C collation matches SQLite NOCASE's ASCII-only case folding.
CREATE UNIQUE INDEX device_asset_nocase ON pbx_core.device_inventory(lower(asset_tag COLLATE "C"));
CREATE TABLE pbx_core.branch_fleet_sites(
    identifier text PRIMARY KEY,name text NOT NULL,expected_phones integer NOT NULL,version bigint NOT NULL,
    digest text UNIQUE,expires bigint NOT NULL DEFAULT 0,last_seen bigint NOT NULL DEFAULT 0,
    sampled_at bigint NOT NULL DEFAULT 0,report text NOT NULL DEFAULT '');
CREATE UNIQUE INDEX branch_name_nocase ON pbx_core.branch_fleet_sites(lower(name COLLATE "C"));
CREATE TABLE pbx_core.branch_delivery_sites(
    identifier text PRIMARY KEY,site_version bigint NOT NULL,revision bigint NOT NULL,
    digest text UNIQUE,expires bigint NOT NULL,recipient text NOT NULL,signer text NOT NULL,
    package_id text NOT NULL DEFAULT '',package_expires bigint NOT NULL DEFAULT 0,capsule text NOT NULL DEFAULT '');
GRANT SELECT,INSERT,UPDATE,DELETE ON pbx_core.enrollments,pbx_core.device_inventory,pbx_core.branch_fleet_sites,pbx_core.branch_delivery_sites TO pbx_core_lab_app;
-- Synthetic preview messaging only; no carrier transport or credentials.
CREATE TABLE pbx_core.message_attempts(
    request_id text PRIMARY KEY,timestamp bigint NOT NULL,actor text NOT NULL,
    recipient text NOT NULL,mode text NOT NULL CHECK(mode='preview'),kind text NOT NULL,
    provider_id text NOT NULL DEFAULT '',status text NOT NULL,
    attempt_order bigint GENERATED ALWAYS AS IDENTITY UNIQUE);
CREATE TABLE pbx_core.message_origins(request_id text PRIMARY KEY,sender text NOT NULL);
CREATE TABLE pbx_core.message_text_history(request_id text PRIMARY KEY,sender text NOT NULL,body text NOT NULL);
CREATE TABLE pbx_core.portal_sms_grant(
    singleton integer PRIMARY KEY CHECK(singleton=1),grant_id text NOT NULL UNIQUE,
    username text NOT NULL,extension text NOT NULL,policy text NOT NULL,since bigint NOT NULL);
CREATE TABLE pbx_core.portal_sms_attempts(request_id text PRIMARY KEY,grant_id text NOT NULL);
CREATE TABLE pbx_core.portal_sms_secondary_grants(
    sender text PRIMARY KEY,grant_id text NOT NULL UNIQUE,username text NOT NULL UNIQUE,
    extension text NOT NULL UNIQUE,policy text NOT NULL,since bigint NOT NULL);
GRANT SELECT,INSERT,UPDATE,DELETE ON pbx_core.message_attempts,pbx_core.message_origins,pbx_core.message_text_history,
    pbx_core.portal_sms_grant,pbx_core.portal_sms_attempts,pbx_core.portal_sms_secondary_grants TO pbx_core_lab_app;
GRANT USAGE ON SEQUENCE pbx_core.message_attempts_attempt_order_seq TO pbx_core_lab_app;
CREATE FUNCTION pbx_core.message_attempt_revocation() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    DELETE FROM pbx_core.message_origins WHERE request_id=OLD.request_id;
    DELETE FROM pbx_core.portal_sms_attempts WHERE request_id=OLD.request_id;
    RETURN OLD;
END;
$$;
CREATE FUNCTION pbx_core.personal_grant_revocation() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    DELETE FROM pbx_core.portal_sms_attempts WHERE grant_id=OLD.grant_id;
    RETURN OLD;
END;
$$;
CREATE TRIGGER message_attempt_deleted AFTER DELETE ON pbx_core.message_attempts
FOR EACH ROW EXECUTE FUNCTION pbx_core.message_attempt_revocation();
CREATE TRIGGER personal_primary_deleted AFTER DELETE ON pbx_core.portal_sms_grant
FOR EACH ROW EXECUTE FUNCTION pbx_core.personal_grant_revocation();
CREATE TRIGGER personal_secondary_deleted AFTER DELETE ON pbx_core.portal_sms_secondary_grants
FOR EACH ROW EXECUTE FUNCTION pbx_core.personal_grant_revocation();
REVOKE ALL ON FUNCTION pbx_core.message_attempt_revocation(),pbx_core.personal_grant_revocation() FROM PUBLIC;
COMMIT;
