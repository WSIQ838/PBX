"""Offline encrypted volume archive. Only run inside the isolated recovery helper."""
from __future__ import annotations
import argparse
from contextlib import closing
import getpass
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import sqlite3
from schema import identity as core_schema_identity
from postgres_cdr import MARKER as POSTGRES_CDR_MARKER, MARKER_CONTENT as PG_MARKER_CONTENT, marker_bytes, postgres_selected
import tarfile
import tempfile

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

VOLUMES=("state","generated","asterisk-data","asterisk-spool","cdr","telemetry","voice-preview")
INBOX_VOLUME="inbound-messages"
INBOX_DB="messages.sqlite3"
POSTGRES_VOLUME="cdr-postgres-data"
PG_CONTROL=("global","pg_control")
PG_REJECT=("postmaster.pid","backup_label","tablespace_map","standby.signal","recovery.signal")
MAGIC=b"PBXVOLUMES\x01"
HEADER_LEN=len(MAGIC)+16+12
MAX_ARCHIVE=50*1024**3
CHUNK=1024*1024


def key_for(passphrase,salt):
    if len(passphrase.strip())<18 or len(passphrase)>256 or "\x00" in passphrase:raise ValueError("Use a passphrase of 18–256 characters")
    return hashlib.scrypt(passphrase.encode(),salt=salt,n=2**17,r=8,p=1,maxmem=192*1024**2,dklen=32)


class EncryptWriter:
    def __init__(self,sink,cipher):
        self.sink=sink;self.cipher=cipher
    def write(self,data):
        if self.sink.tell()+len(data)+16>MAX_ARCHIVE:raise ValueError("Archive exceeds 50 GiB limit")
        self.sink.write(self.cipher.update(data))
        return len(data)
    def flush(self):self.sink.flush()


class DecryptReader(io.RawIOBase):
    def __init__(self,source,ctx,length):
        self.source=source;self.ctx=ctx;self.remaining=length;self.finished=False
    def readable(self):return True
    def readinto(self,b):
        if not self.remaining:
            if not self.finished:self.ctx.finalize();self.finished=True
            return 0
        raw=self.source.read(min(len(b),self.remaining,CHUNK))
        if not raw:raise ValueError("Truncated archive")
        self.remaining-=len(raw)
        clear=self.ctx.update(raw);b[:len(clear)]=clear
        return len(clear)


def volume_scope(include_inbox=False,include_postgres=False):
    return VOLUMES+((INBOX_VOLUME,) if include_inbox else ())+((POSTGRES_VOLUME,) if include_postgres else ())


def postgres_control_digest(root):
    """Check the supported physical layout; native pg_controldata separately proves clean shutdown."""
    directory=root/POSTGRES_VOLUME
    if directory.is_symlink() or not directory.is_dir():raise ValueError("Missing PostgreSQL volume")
    version=directory/"PG_VERSION"
    control=directory.joinpath(*PG_CONTROL)
    tablespaces=directory/"pg_tblspc"
    if (version.is_symlink() or not version.is_file() or version.stat().st_size!=3 or version.read_bytes()!=b"17\n"
        or control.is_symlink() or not control.is_file() or control.stat().st_size!=8192
        or control.parent.is_symlink() or tablespaces.is_symlink() or not tablespaces.is_dir() or any(tablespaces.iterdir())
        or any(os.path.lexists(directory/name) for name in PG_REJECT)):
        raise ValueError("Unsupported or active PostgreSQL physical cluster")
    return hashlib.sha256(control.read_bytes()).hexdigest()


def validate_postgres(root,expected_digest=None):
    if postgres_selected(root/"state") is None:raise ValueError("PostgreSQL selection marker required")
    digest=postgres_control_digest(root)
    if expected_digest is not None and (not re.fullmatch(r"[a-f0-9]{64}",expected_digest) or digest!=expected_digest):
        raise ValueError("PostgreSQL control file changed after native offline check")
    return digest


def validate_inbox(root):
    directory=root/INBOX_VOLUME
    path=directory/INBOX_DB
    # The inbound receiver uses a single rollback-journal SQLite file.
    # Sidecars or unknown files indicate an unclean or unsupported layout.
    if directory.is_symlink() or set(p.name for p in directory.iterdir())!={INBOX_DB} or path.is_symlink() or not path.is_file():
        raise ValueError("Inbound message volume must contain one offline database")
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as conn:
        if conn.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
            raise ValueError("Inbound message integrity check failed")
        if conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()!=[("inbox",)]:
            raise ValueError("Unsupported inbound message schema")
        expected=[("fingerprint","TEXT",0,1),("inserted","INTEGER",1,0),("received","TEXT",1,0),
                  ("sender","TEXT",1,0),("recipient","TEXT",1,0),("body","TEXT",1,0),("media_count","INTEGER",1,0)]
        actual=[(r[1],r[2],r[3],r[5]) for r in conn.execute("PRAGMA table_info(inbox)")]
        if actual!=expected:raise ValueError("Unsupported inbound message columns")


def backup(root,archive,passphrase,include_inbox=False,include_postgres=False,expected_pg_control=None):
    volumes=volume_scope(include_inbox,include_postgres)
    marker=root/"state"/POSTGRES_CDR_MARKER
    if include_postgres:
        if not expected_pg_control:raise ValueError("Native PostgreSQL shutdown check required")
        validate_postgres(root,expected_pg_control)
    elif marker.exists() or marker.is_symlink():
        raise ValueError("PostgreSQL CDR volume requires explicit PostgreSQL recovery scope")
    if not (root/"state"/"pbx.sqlite3").is_file() or (root/"state"/"pbx.sqlite3").is_symlink():raise ValueError("No regular PBX state database found")
    if any(not (root/name).is_dir() or (root/name).is_symlink() for name in volumes):raise ValueError("A required volume is absent")
    if include_inbox:validate_inbox(root)
    salt,nonce=secrets.token_bytes(16),secrets.token_bytes(12)
    header=MAGIC+salt+nonce
    key=key_for(passphrase,salt)
    cipher=Cipher(algorithms.AES(key),modes.GCM(nonce)).encryptor()
    cipher.authenticate_additional_data(header)
    # Exclusive creation prevents overwriting an existing backup.
    created=False
    try:
        with archive.open("xb") as sink:
            created=True
            sink.write(header)
            writer=EncryptWriter(sink,cipher)
            def validate_backup(member):
                checked_filter(member,root,volumes)
                return member
            with tarfile.open(fileobj=writer,mode="w|",format=tarfile.PAX_FORMAT) as tar:
                for name in volumes:
                    tar.add(root/name,arcname=name,recursive=True,filter=validate_backup)
            if include_postgres:validate_postgres(root,expected_pg_control)
            sink.write(cipher.finalize());sink.write(cipher.tag);sink.flush();os.fsync(sink.fileno())
    except BaseException:
        if created:archive.unlink(missing_ok=True)
        raise


def cipher_reader(stream,key,header,tag,length):
    stream.seek(HEADER_LEN)
    ctx=Cipher(algorithms.AES(key),modes.GCM(header[-12:],tag)).decryptor()
    ctx.authenticate_additional_data(header)
    return io.BufferedReader(DecryptReader(stream,ctx,length),buffer_size=CHUNK)


def checked_filter(member,destination,volumes=VOLUMES):
    # Python's data filter enforces extraction boundaries and rejects special files.
    # Preserve only ordinary ownership and safe access bits needed by the containers.
    path=PurePosixPath(member.name)
    if path.is_absolute() or not path.parts or path.parts[0] not in volumes or ".." in path.parts:
        raise ValueError("Invalid volume member")
    if len(path.parts)==1 and not member.isdir():raise ValueError("Volume root must be a directory")
    if path.parts==("state","pbx.sqlite3") and not member.isfile():raise ValueError("PBX state must be a regular file")
    if path.parts[0]==INBOX_VOLUME and len(path.parts)>1 and (path.parts!=(INBOX_VOLUME,INBOX_DB) or not member.isfile()):
        raise ValueError("Unexpected inbound message archive member")
    if path.parts==("state",POSTGRES_CDR_MARKER) and (POSTGRES_VOLUME not in volumes or not member.isfile()):
        raise ValueError("PostgreSQL marker requires explicit matching scope")
    if path.parts[0]==POSTGRES_VOLUME:
        if not (member.isfile() or member.isdir()):raise ValueError("PostgreSQL links and special files are unsupported")
        if len(path.parts)>1 and (path.parts[1] in PG_REJECT or (path.parts[1]=="pg_tblspc" and len(path.parts)>2)):
            raise ValueError("Active or unsupported PostgreSQL cluster member")
        if path.parts==(POSTGRES_VOLUME,"pg_tblspc") and not member.isdir():raise ValueError("Expected empty tablespace directory")
        for metadata,size in (((POSTGRES_VOLUME,"PG_VERSION"),3),((POSTGRES_VOLUME,*PG_CONTROL),8192)):
            if path.parts==metadata and (not member.isfile() or member.size!=size):raise ValueError("Expected regular cluster metadata")
    if member.islnk():raise ValueError("Hardlink restoration is not supported")
    if member.issym():
        link=PurePosixPath(member.linkname)
        if link.is_absolute() or ".." in link.parts:raise ValueError("Unsafe volume symlink")
        actual=path.parent/link
        if not actual.parts or actual.parts[0]!=path.parts[0]:raise ValueError("Cross-volume symlink")
    if not 0<=member.uid<=2**31-1 or not 0<=member.gid<=2**31-1:raise ValueError("Invalid file owner")
    clean=tarfile.data_filter(member,destination)
    # Preserve sticky/setgid bits for volume roots but never setuid executables.
    mode=(member.mode&0o3777) if member.isdir() else (member.mode&0o777)
    return clean.replace(deep=False,uid=member.uid,gid=member.gid,uname=None,gname=None,mode=None if member.issym() else mode)


def sanitize_restored_state(root):
    # Persist real state but never revive previously issued web sessions, MFA enrollment or phone links.
    path=root/"state"/"pbx.sqlite3"
    with sqlite3.connect(path) as conn:
        core_schema_identity(conn)
        if conn.execute("PRAGMA quick_check").fetchone()!=("ok",):
            raise ValueError("Restored SQLite integrity check failed")
        tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "settings" not in tables:raise ValueError("PBX settings missing")
        conn.execute("PRAGMA secure_delete=ON")
        for name in ("account_sessions","login_attempts","enrollments","oidc_bindings","declared_availability","calendar_signal_grants","branch_delivery_sites","branch_fleet_sites","chat_messages","chat_members","portal_sms_attempts","portal_sms_grant","portal_sms_secondary_grants"):
            if name in tables:conn.execute("DELETE FROM "+name)
        if "device_inventory" in tables:
            conn.execute("UPDATE device_inventory SET claimed_at=NULL,claimed_revision=NULL")
        if "accounts" in tables:
            conn.execute("UPDATE accounts SET mfa_pending='',mfa_pending_until=0")
            if "private_call_journal" in {r[1] for r in conn.execute("PRAGMA table_info(accounts)")}:
                conn.execute("UPDATE accounts SET private_call_journal='{}'")
    # These are derived reports, not original customer voicemail/CDR. Never serve restored telemetry as live.
    for name in ("status.txt","queues.json","queue-wallboard.json","parking-status.json","queue-history.json","queue-hourly.json","supervisor.json","conferences.json",
                 "live-calls.json","voicemail-actions.json","recording-control.json"):
        (root/"telemetry"/name).unlink(missing_ok=True)
    # Restored commands have no valid worker boot and must not be offered for
    # execution. Preserve configuration snapshots, not pending control files.
    for name in ("live-call-requests","recording-delete-requests"):
        directory=root/"generated"/name
        if directory.is_symlink():directory.unlink()
        elif directory.is_dir():shutil.rmtree(directory)
    for folder in (root/"voice-preview").iterdir():
        if folder.is_dir() and not folder.is_symlink() and (re.fullmatch(r"[1-9][0-9]{2,3}",folder.name) or folder.name=="recordings"):
            (folder/"manifest.json").unlink(missing_ok=True)


def authenticated_stream(source,passphrase):
    size=source.seek(0,2)
    if not HEADER_LEN+16<size<=MAX_ARCHIVE:raise ValueError("Invalid archive size")
    source.seek(0);header=source.read(HEADER_LEN)
    if not header.startswith(MAGIC):raise ValueError("Unsupported archive format")
    source.seek(-16,2);tag=source.read(16)
    key=key_for(passphrase,header[len(MAGIC):len(MAGIC)+16]);length=size-HEADER_LEN-16
    with cipher_reader(source,key,header,tag,length) as reader:
        while reader.read(CHUNK):pass
    return key,header,tag,length


def inspect_members(source,params,volumes):
    # Authenticated scope and required regular files are checked before the
    # destination is touched. Keep legacy seven-volume archives compatible.
    required={(name,) for name in volumes}|{("state","pbx.sqlite3")}
    if INBOX_VOLUME in volumes:required.add((INBOX_VOLUME,INBOX_DB))
    if POSTGRES_VOLUME in volumes:
        required.update({("state",POSTGRES_CDR_MARKER),(POSTGRES_VOLUME,"PG_VERSION"),(POSTGRES_VOLUME,*PG_CONTROL),(POSTGRES_VOLUME,"pg_tblspc")})
    seen=set()
    with tempfile.TemporaryDirectory(prefix="pbx-verify-") as directory:
        with cipher_reader(source,*params) as reader:
            with tarfile.open(fileobj=reader,mode="r|") as tar:
                for member in tar:
                    if len(seen)>=200000:raise ValueError("Too many archive entries")
                    checked_filter(member,directory,volumes)
                    parts=PurePosixPath(member.name).parts
                    if POSTGRES_VOLUME in volumes:
                        if parts==(POSTGRES_VOLUME,"PG_VERSION") and tar.extractfile(member).read(4)!=b"17\n":
                            raise ValueError("Unsupported PostgreSQL archive version")
                        if parts==("state",POSTGRES_CDR_MARKER):
                            if member.size!=len(PG_MARKER_CONTENT)+37:raise ValueError("Invalid PostgreSQL marker")
                            raw=tar.extractfile(member).read(member.size)
                            if raw!=marker_bytes(raw[len(PG_MARKER_CONTENT):-1].decode("ascii")):raise ValueError("Invalid PostgreSQL marker")
                    if parts in seen:raise ValueError("Duplicate archive member")
                    seen.add(parts)
            while reader.read(CHUNK):pass
    if not required<=seen:raise ValueError("Archive lacks required volume data")


def verify_archive(archive,passphrase,include_inbox=False,include_postgres=False):
    """Authenticate the stream and inspect exact volume scope without extraction."""
    archive=Path(archive)
    if archive.is_symlink():raise ValueError("Archive must not be a symlink")
    with archive.open("rb") as source:
        params=authenticated_stream(source,passphrase)
        inspect_members(source,params,volume_scope(include_inbox,include_postgres))


def restore(root,archive,passphrase,include_inbox=False,include_postgres=False):
    volumes=volume_scope(include_inbox,include_postgres)
    if any(not (root/name).is_dir() or (root/name).is_symlink() or any((root/name).iterdir()) for name in volumes):
        raise ValueError("Restore requires all fresh, empty target volumes")
    if archive.is_symlink():raise ValueError("Archive must not be a symlink")
    with archive.open("rb") as source:
        params=authenticated_stream(source,passphrase)
        inspect_members(source,params,volumes)
        with cipher_reader(source,*params) as reader:
            with tarfile.open(fileobj=reader,mode="r|") as tar:
                tar.extractall(path=root,filter=lambda member,destination:checked_filter(member,destination,volumes),numeric_owner=True)
            while reader.read(CHUNK):pass
        if include_inbox:validate_inbox(root)
        if include_postgres:validate_postgres(root)
        sanitize_restored_state(root)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=["backup","restore"])
    parser.add_argument("archive")
    parser.add_argument("--include-inbox",action="store_true")
    parser.add_argument("--include-postgres-cdr",action="store_true")
    parser.add_argument("--expected-pg-control-sha256")

    args=parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}\.pbxvolume",args.archive):
        parser.error("Use a simple .pbxvolume filename")
    secret=getpass.getpass("Archive passphrase (18+ characters): ")
    if args.mode=="backup" and getpass.getpass("Confirm passphrase: ")!=secret:
        parser.error("Passphrases differ")
    try:
        action=backup if args.mode=="backup" else restore
        options={"include_inbox":args.include_inbox,"include_postgres":args.include_postgres_cdr}
        if args.mode=="backup":options["expected_pg_control"]=args.expected_pg_control_sha256
        path=Path("/archives")/args.archive
        action(Path("/volumes"),path,secret,**options)
        if args.mode=="backup" and args.include_postgres_cdr:
            verify_archive(path,secret,include_inbox=args.include_inbox,include_postgres=True)
        print("Completed "+args.mode+". Keep the encrypted archive and passphrase separately.")
    except Exception:
        # Do not disclose paths, raw archive contents, secrets or exception internals.
        raise SystemExit("Recovery operation failed. Verify passphrase, archive, volume state and permissions. A failed restore may have partially populated the fresh target; do not start it.") from None


if __name__=="__main__":main()
