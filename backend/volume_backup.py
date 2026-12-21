"""Offline encrypted volume archive. Only run inside the isolated recovery helper."""
from __future__ import annotations
import argparse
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
import tarfile
import tempfile

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

VOLUMES=("state","generated","asterisk-data","asterisk-spool","cdr","telemetry","voice-preview")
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


def backup(root,archive,passphrase):
    if not (root/"state"/"pbx.sqlite3").is_file():raise ValueError("No PBX state database found")
    if any(not (root/name).is_dir() for name in VOLUMES):raise ValueError("A required volume is absent")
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
                checked_filter(member,root)
                return member
            with tarfile.open(fileobj=writer,mode="w|",format=tarfile.PAX_FORMAT) as tar:
                for name in VOLUMES:
                    tar.add(root/name,arcname=name,recursive=True,filter=validate_backup)
            sink.write(cipher.finalize());sink.write(cipher.tag);sink.flush();os.fsync(sink.fileno())
    except BaseException:
        if created:archive.unlink(missing_ok=True)
        raise


def cipher_reader(stream,key,header,tag,length):
    stream.seek(HEADER_LEN)
    ctx=Cipher(algorithms.AES(key),modes.GCM(header[-12:],tag)).decryptor()
    ctx.authenticate_additional_data(header)
    return io.BufferedReader(DecryptReader(stream,ctx,length),buffer_size=CHUNK)


def checked_filter(member,destination):
    # Python's data filter enforces extraction boundaries and rejects special files.
    # Preserve only ordinary ownership and safe access bits needed by the containers.
    path=PurePosixPath(member.name)
    if path.is_absolute() or not path.parts or path.parts[0] not in VOLUMES or ".." in path.parts:
        raise ValueError("Invalid volume member")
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
    # These are derived reports, not original customer voicemail/CDR. Never serve restored telemetry as live.
    for name in ("status.txt","queues.json","queue-wallboard.json","queue-history.json","supervisor.json","conferences.json",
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


def verify_archive(archive,passphrase):
    """Authenticate the entire encrypted stream and inspect required tar members without extraction."""
    archive=Path(archive)
    if archive.is_symlink():raise ValueError("Archive must not be a symlink")
    with archive.open("rb") as source:
        size=source.seek(0,2)
        if not HEADER_LEN+16<size<=MAX_ARCHIVE:raise ValueError("Invalid archive size")
        source.seek(0);header=source.read(HEADER_LEN)
        if not header.startswith(MAGIC):raise ValueError("Unsupported archive format")
        source.seek(-16,2);tag=source.read(16)
        key=key_for(passphrase,header[len(MAGIC):len(MAGIC)+16]);length=size-HEADER_LEN-16
        # Authenticate before interpreting any decrypted tar metadata.
        with cipher_reader(source,key,header,tag,length) as reader:
            while reader.read(CHUNK):pass
        seen=set();found_state=False;count=0
        with tempfile.TemporaryDirectory(prefix="pbx-verify-") as directory:
            with cipher_reader(source,key,header,tag,length) as reader:
                with tarfile.open(fileobj=reader,mode="r|") as tar:
                    for member in tar:
                        count+=1
                        if count>200000:raise ValueError("Too many archive entries")
                        checked_filter(member,directory)
                        parts=PurePosixPath(member.name).parts
                        if len(parts)==1 and parts[0] in VOLUMES and member.isdir():seen.add(parts[0])
                        if parts==("state","pbx.sqlite3") and member.isfile():found_state=True
                while reader.read(CHUNK):pass
        if seen!=set(VOLUMES) or not found_state:raise ValueError("Archive lacks required volume data")


def restore(root,archive,passphrase):
    if any(not (root/name).is_dir() or any((root/name).iterdir()) for name in VOLUMES):
        raise ValueError("Restore requires all fresh, empty target volumes")
    with archive.open("rb") as source:
        size=source.seek(0,2)
        if not HEADER_LEN+16<size<=MAX_ARCHIVE:raise ValueError("Invalid archive size")
        source.seek(0);header=source.read(HEADER_LEN)
        if not header.startswith(MAGIC):raise ValueError("Unsupported archive format")
        salt=header[len(MAGIC):len(MAGIC)+16]
        source.seek(-16,2);tag=source.read(16)
        length=size-HEADER_LEN-16;key=key_for(passphrase,salt)
        # Authenticate the entire archive before writing any extracted data. No plaintext temp file.
        with cipher_reader(source,key,header,tag,length) as reader:
            while reader.read(CHUNK):pass
        seen=set();count=0
        with cipher_reader(source,key,header,tag,length) as reader:
            with tarfile.open(fileobj=reader,mode="r|") as tar:
                def entries():
                    nonlocal count
                    for member in tar:
                        count+=1
                        if count>200000:raise ValueError("Too many archive entries")
                        parts=PurePosixPath(member.name).parts
                        if len(parts)==1 and parts[0] in VOLUMES and member.isdir():seen.add(parts[0])
                        yield member
                tar.extractall(path=root,members=entries(),filter=checked_filter,numeric_owner=True)
            while reader.read(CHUNK):pass
        if seen!=set(VOLUMES) or not (root/"state"/"pbx.sqlite3").is_file():
            raise ValueError("Archive lacks required volume data")
        sanitize_restored_state(root)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=["backup","restore"])
    parser.add_argument("archive")
    args=parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}\.pbxvolume",args.archive):
        parser.error("Use a simple .pbxvolume filename")
    secret=getpass.getpass("Archive passphrase (18+ characters): ")
    if args.mode=="backup" and getpass.getpass("Confirm passphrase: ")!=secret:
        parser.error("Passphrases differ")
    try:
        action=backup if args.mode=="backup" else restore
        action(Path("/volumes"),Path("/archives")/args.archive,secret)
        print("Completed "+args.mode+". Keep the encrypted archive and passphrase separately.")
    except Exception:
        # Do not disclose paths, raw archive contents, secrets or exception internals.
        raise SystemExit("Recovery operation failed. Verify passphrase, archive, volume state and permissions. A failed restore may have partially populated the fresh target; do not start it.") from None


if __name__=="__main__":main()
