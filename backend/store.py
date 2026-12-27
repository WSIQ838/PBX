"""Transactional SQLite state for the single-host lab build."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import secrets
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from config import Configuration, Network, render
from prompts import canonical_prompt, MAX_PROMPTS, MAX_WAV_BYTES
from onboarding import parse_extensions,plan
from schema import migrate_core


class Conflict(Exception):
    pass


class StoreUnavailable(RuntimeError):
    """Sanitized backend unavailability, not a fallback invitation."""


class Store:
    def __init__(self, directory: Path, generated: Path):
        if any(os.path.lexists(directory / name) for name in ("core-postgres-lab.identity","core-postgres-import.pending")):
            raise RuntimeError("PostgreSQL core lab directory cannot be opened by SQLite")
        self.prepare_directories(directory, generated)
        self.path = directory / "pbx.sqlite3"
        with self.connect() as c:
            migrate_core(c,Configuration().model_dump_json())
            # Fail before startup if a legacy/current configuration cannot be
            # loaded; rollback all schema changes on this path.
            self.current(c)
        self.path.chmod(0o600)

    def prepare_directories(self, directory, generated):
        self.directory, self.generated = directory, generated
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        generated.mkdir(parents=True, exist_ok=True)
        if not os.access(directory, os.W_OK) or not os.access(generated, os.W_OK):
            raise RuntimeError("PBX state/generated named volumes must be writable by admin UID 10001")
        self.prompts = directory / "prompts"
        self.prompts.mkdir(exist_ok=True, mode=0o700)

    def connect(self):
        return sqlite3.connect(self.path, timeout=15)

    allow_live_messaging = True
    browser_history_supported = False
    message_order = "rowid"
    session_order = "rowid"
    chat_order = "rowid"
    chat_unbounded_limit = "LIMIT -1"

    def initialize_feature(self, name, ddl):
        with self.connect() as c:
            c.executescript(ddl)

    def enable_secure_delete(self, conn):
        conn.execute("PRAGMA secure_delete=ON")

    def initialize_accounts(self, ddl):
        with self.connect() as c:
            c.executescript(ddl)
            existing={r[1] for r in c.execute("PRAGMA table_info(accounts)")}
            for field,default in (("directory_favorites","[]"),("private_contacts","[]"),("private_call_journal","{}")):
                if field not in existing:
                    c.execute("ALTER TABLE accounts ADD COLUMN "+field+" TEXT NOT NULL DEFAULT '"+default+"'")
        self.browser_history_supported=True

    def account_connection(self):
        c=self.connect()
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA secure_delete=ON")
        return c

    def begin_write(self, conn):
        conn.execute("BEGIN IMMEDIATE")

    def begin_read(self, conn):
        conn.execute("BEGIN")

    def has_table(self,conn,name):
        return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())

    def has_accounts(self, conn):
        return self.has_table(conn,"accounts")

    def current(self, conn):
        rev, data = conn.execute("SELECT revision, data FROM settings WHERE id=1").fetchone()
        return rev, Configuration.model_validate_json(data)

    def read(self):
        with self.connect() as c:
            rev, config = self.current(c)
        return rev, config

    def save(self, expected: int, config: Configuration, actor: str = "local-recovery"):
        with self.connect() as c:
            self.begin_write(c)
            current, previous = self.current(c)
            if expected != current:
                raise Conflict("Configuration changed; refresh and try again.")
            config = config.with_secrets(previous)
            self.validate_prompts(c, config)
            self.validate_account_extensions(c, config)
            c.execute("INSERT INTO previous_settings VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,data=excluded.data", (current, previous.model_dump_json()))
            c.execute("UPDATE settings SET revision=?, data=? WHERE id=1", (current + 1, config.model_dump_json()))
            self.audit_event(c, "save", current + 1, actor)
        return current + 1, config

    def preview_import(self,expected,raw):
        rows=parse_extensions(raw)
        with self.connect() as c:
            current,previous=self.current(c)
            if current!=expected:
                raise Conflict("Configuration changed; refresh and preview again.")
            plan(previous,rows)
        return [{"number":e.number,"name":e.name} for e in rows]

    def import_extensions(self,expected,raw,actor):
        rows=parse_extensions(raw)
        with self.connect() as c:
            self.begin_write(c)
            current,previous=self.current(c)
            if current!=expected:
                raise Conflict("Configuration changed; refresh and preview again.")
            planned=plan(previous,rows).model_dump()
            new_numbers={e.number for e in rows}
            credentials=[]
            for phone in planned["extensions"]:
                if phone["number"] not in new_numbers:continue
                phone["password"]=secrets.token_hex(24)
                credentials.append({k:phone[k] for k in ("number","name","password")})
            config=Configuration.model_validate(planned).with_secrets(previous)
            self.validate_prompts(c,config)
            self.validate_account_extensions(c,config)
            c.execute("INSERT INTO previous_settings VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,data=excluded.data",(current,previous.model_dump_json()))
            c.execute("UPDATE settings SET revision=?,data=? WHERE id=1",(current+1,config.model_dump_json()))
            self.audit_event(c,"extension-csv-import",current+1,actor,str(len(credentials)))
        return current+1,credentials

    def rotate_sip_password(self, expected: int, number: str, actor: str):
        """Create a new draft secret and return it only to the initiating admin."""
        with self.connect() as c:
            self.begin_write(c)
            current, previous = self.current(c)
            if expected != current:
                raise Conflict("Configuration changed; refresh and try again.")
            data = previous.model_dump()
            phone = next((e for e in data["extensions"] if e["number"] == number), None)
            if phone is None:
                raise ValueError("Unknown phone extension")
            password=secrets.token_hex(24)
            phone["password"]=password
            config=Configuration.model_validate(data).with_secrets(Configuration())
            c.execute("INSERT INTO previous_settings VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,data=excluded.data",(current,previous.model_dump_json()))
            c.execute("UPDATE settings SET revision=?,data=? WHERE id=1",(current+1,config.model_dump_json()))
            self.audit_event(c,"sip-credential-rotate",current+1,actor,number)
        return current+1,password

    @staticmethod
    def rotation_plan(revision,config,numbers):
        # Selection is complete and exact; never fall back to all extensions.
        if not 2<=len(numbers)<=100 or len(set(numbers))!=len(numbers):
            raise ValueError("Select 2–100 distinct existing extensions")
        phones={e.number:e for e in config.extensions}
        if any(number not in phones for number in numbers):
            raise ValueError("Unknown phone extension in selection")
        selected=[{"number":n,"name":phones[n].name} for n in sorted(numbers)]
        digest=hashlib.sha256(json.dumps({"action":"bulk-sip-rotation-v1","revision":revision,"extensions":selected},
                                      sort_keys=True,separators=(",",":")).encode()).hexdigest()
        return selected,digest

    def preview_sip_rotation(self,expected,numbers):
        with self.connect() as c:
            self.begin_read(c)
            revision,config=self.current(c)
            if revision!=expected:raise Conflict("Configuration changed; refresh and preview again.")
            rows,digest=self.rotation_plan(revision,config,numbers)
            return {"revision":revision,"extensions":rows,"preview_digest":digest}

    def rotate_sip_passwords(self,expected,numbers,digest,actor):
        with self.connect() as c:
            self.begin_write(c)
            current,previous=self.current(c)
            if current!=expected:raise Conflict("Configuration changed; refresh and preview again.")
            selected,actual=self.rotation_plan(current,previous,numbers)
            if not secrets.compare_digest(actual,digest):
                raise Conflict("Rotation selection changed; preview again.")
            # Preserve every unselected field and password. No generated
            # engine snapshot, session or inventory is mutated by this call.
            data=previous.model_dump()
            credentials=[]
            for phone in data["extensions"]:
                if phone["number"] not in numbers:continue
                phone["password"]=secrets.token_hex(24)
                credentials.append({k:phone[k] for k in ("number","name","password")})
            config=Configuration.model_validate(data).with_secrets(Configuration())
            c.execute("INSERT INTO previous_settings VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,data=excluded.data",(current,previous.model_dump_json()))
            c.execute("UPDATE settings SET revision=?,data=? WHERE id=1",(current+1,config.model_dump_json()))
            self.audit_event(c,"sip-credential-bulk-rotate",current+1,actor,str(len(selected)))
            return {"revision":current+1,"credentials":sorted(credentials,key=lambda r:r["number"]),"status":"draft-rotated"}

    def audit_event(self, conn, action, revision, actor="local-recovery", subject=""):
        conn.execute("INSERT INTO audit(at,action,revision,actor,subject) VALUES (?,?,?,?,?)",
                     (datetime.now(timezone.utc).isoformat(), action, revision, actor, subject))
        # Cap records; no secrets or raw configuration in the audit log.
        conn.execute("DELETE FROM audit WHERE id <= (SELECT COALESCE(MAX(id),0)-1000 FROM audit)")

    def audit_log(self):
        with self.connect() as c:
            rows = c.execute("SELECT at,action,revision,actor,subject FROM audit ORDER BY id DESC LIMIT 200").fetchall()
        return [{"at": a, "action": b, "revision": r, "actor": u or "legacy-token", "subject": v} for a,b,r,u,v in rows]

    def previous_revision(self):
        with self.connect() as c:
            row = c.execute("SELECT revision FROM previous_settings WHERE id=1").fetchone()
        return None if row is None else row[0]

    def restore_previous(self, expected: int, expected_previous: int, actor: str = "local-recovery"):
        with self.connect() as c:
            self.begin_write(c)
            current, config = self.current(c)
            row = c.execute("SELECT revision,data FROM previous_settings WHERE id=1").fetchone()
            if current != expected or row is None or row[0] != expected_previous:
                raise Conflict("Configuration or recovery point changed; refresh and try again.")
            previous = Configuration.model_validate_json(row[1]).with_secrets(Configuration())
            self.validate_prompts(c, previous)
            self.validate_account_extensions(c, previous)
            c.execute("INSERT INTO previous_settings VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,data=excluded.data", (current,config.model_dump_json()))
            c.execute("UPDATE settings SET revision=?,data=? WHERE id=1", (current+1,previous.model_dump_json()))
            self.audit_event(c, "restore", current+1, actor)
        return current+1, previous

    def prompt_list(self):
        with self.connect() as c:
            rows = c.execute("SELECT id,label,seconds FROM prompts ORDER BY label,id").fetchall()
        return [{"id": i, "label": l, "seconds": d} for i,l,d in rows]

    def upload_prompt(self, label: str, encoded: str, actor: str = "local-recovery"):
        identifier, wav, seconds = canonical_prompt(encoded)
        with self.connect() as c:
            self.begin_write(c)
            existing = c.execute("SELECT label FROM prompts WHERE id=?", (identifier,)).fetchone()
            if existing is not None and (self.prompts / (identifier + ".wav")).is_file():
                return identifier
            count = c.execute("SELECT COUNT(*) FROM prompts").fetchone()[0]
            if existing is None and count >= MAX_PROMPTS:
                raise ValueError("greeting library is full (60 recordings)")
            target = self.prompts / (identifier + ".wav")
            with tempfile.NamedTemporaryFile(dir=self.prompts, delete=False) as tmp:
                path = Path(tmp.name)
                tmp.write(wav)
            try:
                path.chmod(0o600)
                os.replace(path, target)
                c.execute("INSERT INTO prompts VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET label=excluded.label,seconds=excluded.seconds", (identifier,label,seconds))
                rev,_=self.current(c)
                self.audit_event(c,"greeting-upload",rev,actor,identifier)
            finally:
                path.unlink(missing_ok=True)
        return identifier

    def read_prompt(self, identifier: str):
        # Check registry and digest inside a lock shared with removal/upload.
        with self.connect() as c:
            self.begin_write(c)
            if not c.execute("SELECT 1 FROM prompts WHERE id=?",(identifier,)).fetchone():
                raise FileNotFoundError("Greeting not found")
            with (self.prompts/(identifier+".wav")).open("rb") as f:
                data=f.read(MAX_WAV_BYTES+1)
            if len(data)>MAX_WAV_BYTES or identifier!="custom-"+hashlib.sha256(data).hexdigest():
                raise ValueError("Greeting integrity check failed")
            return data

    def remove_prompt(self, identifier: str, expected: int, actor: str):
        with self.connect() as c:
            self.begin_write(c)
            current,config=self.current(c)
            if current!=expected:
                raise Conflict("Configuration changed; refresh and try again.")
            row=c.execute("SELECT data FROM previous_settings WHERE id=1").fetchone()
            versions=[config]
            if row:
                versions.append(Configuration.model_validate_json(row[0]))
            if any(identifier in version.custom_prompts() for version in versions):
                raise Conflict("Greeting is referenced by the current draft or its recovery point; remove those references first.")
            if not c.execute("DELETE FROM prompts WHERE id=?",(identifier,)).rowcount:
                raise FileNotFoundError("Greeting not found")
            self.audit_event(c,"greeting-remove",current,actor,identifier)
        # Registry transaction commits first. Never unlink a file re-uploaded since that commit.
        # A failed filesystem cleanup leaves only an unregistered, unusable orphan.
        with self.connect() as c:
            self.begin_write(c)
            if c.execute("SELECT 1 FROM prompts WHERE id=?",(identifier,)).fetchone():
                return False
            try:
                (self.prompts/(identifier+".wav")).unlink(missing_ok=True)
                return True
            except OSError:
                return False

    def validate_prompts(self, conn, config):
        available = {row[0] for row in conn.execute("SELECT id FROM prompts")}
        for identifier in config.custom_prompts():
            if identifier not in available or not (self.prompts / (identifier + ".wav")).is_file():
                raise ValueError("referenced greeting or recording notice is not uploaded")

    def validate_account_extensions(self, c, config):
        if self.has_accounts(c):
            assigned = {r[0] for r in c.execute("SELECT extension FROM accounts WHERE enabled=1 AND role='user'")}
            if assigned - {e.number for e in config.extensions}:
                raise ValueError("Disable or reassign enabled user accounts before removing their phone extension")

    def update_portal(self, actor, change):
        with self.connect() as c:
            self.begin_write(c)
            current, previous = self.current(c)
            if current != change.revision:
                raise Conflict("Configuration changed; refresh and try again.")
            account = c.execute("SELECT extension FROM accounts WHERE username=? AND role='user' AND enabled=1", (actor.username,)).fetchone()
            if not account or account[0] != actor.extension:
                raise ValueError("Account assignment changed")
            data = previous.model_dump()
            phone = next((e for e in data["extensions"] if e["number"] == actor.extension), None)
            if phone is None:
                raise ValueError("No phone extension assigned")
            phone.update(change.model_dump(exclude={"revision"},exclude_none=True))
            config = Configuration.model_validate(data).with_secrets(Configuration())
            c.execute("INSERT INTO previous_settings VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,data=excluded.data",(current,previous.model_dump_json()))
            c.execute("UPDATE settings SET revision=?,data=? WHERE id=1",(current+1,config.model_dump_json()))
            self.audit_event(c,"user-extension-save",current+1,actor.username,actor.extension)

    def generated_revision(self):
        try:
            value = json.loads((self.generated / "current" / "revision.json").read_text())
            return int(value["revision"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def generate(self, expected: int, network: Network, actor: str = "local-recovery"):
        # Lock state edits until the complete snapshot is published.
        with self.connect() as c:
            self.begin_write(c)
            current, config = self.current(c)
            if current != expected:
                raise Conflict("Configuration changed; refresh and try again.")
            self.validate_prompts(c, config)
            files = render(config, network)
            active = {e.number for e in config.extensions if not e.do_not_disturb}
            supervisor = {"revision":current,"queues":{q.number:{"dynamic":q.dynamic_membership,"members":{n:q.member_penalties.get(n,0) for n in q.members if n in active}} for q in config.queues if q.supervisor_controls}}
            wallboard = {"revision":current,"queues":{q.number:{"dynamic":q.dynamic_membership,"members":[n for n in q.members if n in active]} for q in config.queues if q.live_wallboard}}
            directory = Path(tempfile.mkdtemp(prefix="revision-", dir=self.generated))
            link = self.generated / (".next-" + directory.name)
            try:
                directory.chmod(0o755)
                # The engine container mounts this Linux named volume read-only.
                # Asterisk is a different UID. Only containers with this volume can read it.
                for name, data in {**files, "revision.json": json.dumps({"revision": current, "sip_security":network.sip_security,"network":network.model_dump()}), "supervisor-policy.json":json.dumps(supervisor),"queue-wallboard-policy.json":json.dumps(wallboard),"parking-status-policy.json":json.dumps({"revision":current,"lots":[str(base) for base in sorted(config.parking_map())]}),"live-call-policy.json":json.dumps({"revision":current,"members":config.active_call_members}),"conference-policy.json":json.dumps({"revision":current,"rooms":[r.number for r in config.conferences if r.moderator_controls],"participant_rooms":{r.number:sorted(set(r.members)-set(r.hosts)) for r in config.conferences if r.moderator_participant_removal or r.moderator_participant_audio},"removal_rooms":[r.number for r in config.conferences if r.moderator_participant_removal],"audio_rooms":[r.number for r in config.conferences if r.moderator_participant_audio]}),"queue-agent-policy.json":json.dumps({q.number:q.members for q in config.queues if q.agent_statistics}),"queue-history-policy.json":json.dumps({q.number:(q.members if q.agent_statistics else []) for q in config.queues if q.historical_statistics}),"voicemail-web.json":json.dumps({"mailboxes":[m.extension for m in config.mailboxes if m.web_access]}),"voicemail-management.json":json.dumps({"revision":current,"mailboxes":[m.extension for m in config.mailboxes if m.web_access and m.web_manage]}),"recording-policy.json":json.dumps({"revision":current,"allow_deletion":config.recording.allow_deletion,"retention_days":config.recording.retention_days,"enabled":config.recording.enabled,"notice":config.recording.prompt if config.recording.enabled else "","queue_notices":[config.recording.queue_consent_prompt,config.recording.queue_agent_prompt] if config.recording.queue_numbers else []}),"voicemail-email.json":json.dumps({"recipients":{m.email:all(x.email_attachment for x in config.mailboxes if x.email==m.email) for m in config.mailboxes if m.email}})}.items():
                    target = directory / name
                    target.write_text(data, encoding="utf-8")
                    target.chmod(0o644)
                custom = config.custom_prompts()
                if custom:
                    prompt_dir = directory / "prompts"
                    prompt_dir.mkdir(mode=0o755)
                    # umask is restrictive; engine needs read access to this Docker-only directory.
                    prompt_dir.chmod(0o755)
                    for identifier in custom:
                        target = prompt_dir / (identifier + ".wav")
                        shutil.copyfile(self.prompts / target.name, target)
                        target.chmod(0o644)
                old = (self.generated / "current").resolve() if (self.generated / "current").is_symlink() else None
                link.symlink_to(directory.name, target_is_directory=True)
                os.replace(link, self.generated / "current")
                # Keep one previous snapshot for diagnostics and remove older generated secrets.
                for child in self.generated.glob("revision-*"):
                    if child.is_dir() and not child.is_symlink() and child not in (directory, old):
                        shutil.rmtree(child)
                self.audit_event(c, "generate", current, actor)
            except BaseException:
                link.unlink(missing_ok=True)
                if not (self.generated / "current").is_symlink() or (self.generated / "current").resolve() != directory:
                    shutil.rmtree(directory, ignore_errors=True)
                raise
        return current
