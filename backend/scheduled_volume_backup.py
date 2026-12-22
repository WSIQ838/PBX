"""Noninteractive offline volume archive: use only during an approved stopped-PBX window."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile

from volume_backup import backup, verify_archive


def read_passphrase(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Passphrase must be a regular file")
        data=stream.read(1025)
    if len(data)>1024:
        raise ValueError("Passphrase file too large")
    value=data.decode("utf-8").rstrip("\r\n")
    if not 18<=len(value.strip())<=256 or len(value)>256 or any(ch in value for ch in "\r\n\x00"):
        raise ValueError("Invalid passphrase")
    return value


@contextmanager
def lock_directory(directory,project):
    fd=os.open(directory/f".pbx-volume-{project}.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Invalid lock file")
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def archive_once(root,directory,passphrase_file,project,retain=0,now=None,include_inbox=False,include_postgres=False,expected_pg_control=None):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}",project) or retain not in (0,*range(2,91)):
        raise ValueError("Invalid project or retention")
    root,directory,passphrase_file=map(Path,(root,directory,passphrase_file))
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError("Expected a dedicated archive directory")
    if include_postgres and not (expected_pg_control and re.fullmatch(r"[a-f0-9]{64}",expected_pg_control)):
        raise ValueError("Native PostgreSQL clean-shutdown check required")
    if not include_postgres and expected_pg_control is not None:raise ValueError("Unexpected PostgreSQL control digest")
    prefix=("scheduledpg9" if include_inbox else "scheduledpg8") if include_postgres else ("scheduled8" if include_inbox else "scheduled")
    scope={"include_inbox":include_inbox,"include_postgres":include_postgres}
    pattern=re.compile(rf"{prefix}-{re.escape(project)}-\d{{8}}T\d{{6}}Z-[a-f0-9]{{16}}\.pbxvolume")
    with lock_directory(directory,project):
        secret=read_passphrase(passphrase_file)
        stamp=datetime.fromtimestamp(now,timezone.utc) if now is not None else datetime.now(timezone.utc)
        suffix=secrets.token_hex(8)
        target=directory/f"{prefix}-{project}-{stamp:%Y%m%dT%H%M%SZ}-{suffix}.pbxvolume"
        with tempfile.TemporaryDirectory(prefix=f".pending-{project}-",dir=directory) as stage:
            pending=Path(stage)/"archive"
            backup(root,pending,secret,expected_pg_control=expected_pg_control,**scope)
            verify_archive(pending,secret,**scope)
            # Exclusive, atomic publication. A filesystem without hard-link
            # support fails rather than replacing an existing archive.
            os.link(pending,target,follow_symlinks=False)
        pruned=0;skipped=0
        if retain:
            candidates=[]
            for p in directory.iterdir():
                if p==target or not pattern.fullmatch(p.name):continue
                info=p.lstat()
                if stat.S_ISREG(info.st_mode):
                    candidates.append((p.name,p,info))
            candidates.sort(reverse=True)
            # Preserve the just-verified archive and the newest prior ones.
            for _,p,info in candidates[retain-1:]:
                try:
                    verify_archive(p,secret,**scope)
                    current=p.lstat()
                    if (current.st_dev,current.st_ino,current.st_size,current.st_mtime_ns)!=(info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns):
                        raise ValueError("Archive changed during verification")
                    p.unlink()
                    pruned+=1
                except Exception:
                    # Keep corrupt, foreign-key, changed or inaccessible archives.
                    skipped+=1
        return {"archive":target.name,"verified":True,"pruned":pruned,"retention_skipped":skipped}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("retain",type=int)
    parser.add_argument("--include-inbox",action="store_true")
    parser.add_argument("--include-postgres-cdr",action="store_true")
    parser.add_argument("--expected-pg-control-sha256")
    args=parser.parse_args()
    try:
        result=archive_once(Path("/volumes"),Path("/archives"),Path("/run/pbx-recovery/passphrase"),
                            args.project,args.retain,include_inbox=args.include_inbox,include_postgres=args.include_postgres_cdr,expected_pg_control=args.expected_pg_control_sha256)
    except Exception:
        raise SystemExit("Offline scheduled recovery archive failed; inspect protected directory, passphrase file, filesystem and stopped-volume state.") from None
    print("Verified encrypted archive:",result["archive"],"pruned:",result["pruned"],"retention skipped:",result["retention_skipped"])


if __name__=="__main__":main()
