"""Opt-in scheduled configuration archive worker. Never restarts or restores PBX."""
from __future__ import annotations
import logging
import os
import re
import secrets
import stat
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Thread
from backup import BackupRequest, create_backup, BackupBusy

NAME = re.compile(r"scheduled-\d{8}T\d{6}Z-[a-f0-9]{16}\.pbxbackup")
log = logging.getLogger("pbx.scheduled_backup")

class ScheduledBackup:
    def __init__(self, directory: Path, secret_file: Path, interval_hours=24, retain=14):
        if not 1 <= interval_hours <= 168 or not 2 <= retain <= 90:
            raise ValueError("Backup interval must be 1–168 hours; retention 2–90 archives")
        self.directory, self.secret_file = directory, secret_file
        self.interval, self.retain = interval_hours*3600, retain
        self.stop_event=Event()
        self.thread=None
        self.status={"enabled":True,"status":"waiting","last_success":None,"interval_hours":interval_hours,"retain":retain}

    def archives(self):
        result=[]
        for p in self.directory.iterdir():
            if NAME.fullmatch(p.name):
                info=p.lstat()
                if stat.S_ISREG(info.st_mode):
                    result.append((info.st_mtime,p))
        return sorted(result, key=lambda x:(x[0],x[1].name),reverse=True)

    def passphrase(self):
        with self.secret_file.open("rb") as stream:
            raw=stream.read(1025)
        if len(raw)>1024:
            raise ValueError("Scheduled archive secret file too large")
        return BackupRequest(passphrase=raw.decode("utf-8").rstrip("\r\n")).passphrase

    def run_once(self,store,now=None):
        now=time.time() if now is None else now
        previous=self.archives()
        if previous and now-previous[0][0]<self.interval:
            self.status.update(status="waiting",last_success=datetime.fromtimestamp(previous[0][0],timezone.utc).isoformat())
            return None
        blob=create_backup(store,self.passphrase(),"scheduled-backup")
        name="scheduled-"+datetime.fromtimestamp(now,timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+secrets.token_hex(8)+".pbxbackup"
        target=self.directory/name
        fd,temp=tempfile.mkstemp(prefix=".pbx-scheduled-",dir=self.directory)
        try:
            with os.fdopen(fd,"wb") as output:
                output.write(blob)
                output.flush()
                os.fsync(output.fileno())
            os.utime(temp,(now,now))
            # Atomic same-directory publish; no partial archive becomes eligible for pruning.
            os.replace(temp,target)
        finally:
            Path(temp).unlink(missing_ok=True)
        self.status.update(status="ok",last_success=datetime.fromtimestamp(now,timezone.utc).isoformat())
        # Only prune archives with this worker's exact filename pattern, after successful archive publication.
        for _,old in self.archives()[self.retain:]:
            old.unlink(missing_ok=True)
        return target

    def start(self,store):
        if self.thread is not None:
            return
        if not self.directory.is_dir() or not os.access(self.directory,os.W_OK):
            raise RuntimeError("Scheduled archive destination must exist and be writable")
        self.passphrase()
        def work():
            while not self.stop_event.is_set():
                try:self.run_once(store)
                except BackupBusy:self.status.update(status="busy")
                except Exception:
                    # Errors may include paths or validation input; keep passphrases and data out of logs.
                    self.status.update(status="error")
                    log.warning("Scheduled configuration archive failed; check destination, secret and disk space")
                self.stop_event.wait(60)
        self.thread=Thread(target=work,daemon=True,name="pbx-scheduled-backup")
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=15)
