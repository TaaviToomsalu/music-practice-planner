#!/usr/bin/env python3
"""Create a private, rolling backup of the app's account and lesson data."""

from __future__ import annotations

import fcntl
import os
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path


APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = APP_DIR / "data"
BACKUP_DIR = Path(
    os.environ.get("PLANNER_BACKUP_DIR", str(Path.home() / "backups" / "music-practice-planner"))
)
BACKUP_PREFIX = "music-practice-planner-"
RETENTION_DAYS = 30


def create_backup() -> Path:
    if not DATA_DIR.is_dir():
        raise RuntimeError(f"Data directory does not exist: {DATA_DIR}")
    BACKUP_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(BACKUP_DIR, 0o700)

    lock_path = BACKUP_DIR / ".backup.lock"
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        os.close(lock_fd)
        raise RuntimeError("Another backup is already running.") from exc

    try:
        now = datetime.now(timezone.utc)
        stamp = now.strftime("%Y%m%dT%H%M%SZ")
        target = BACKUP_DIR / f"{BACKUP_PREFIX}{stamp}.tar.gz"
        temp_target = BACKUP_DIR / f".{target.name}.tmp"

        with tempfile.TemporaryDirectory(prefix="planner-backup-") as temp_name:
            staged_data = Path(temp_name) / "data"
            staged_data.mkdir(mode=0o700)
            account_db = DATA_DIR / "accounts.sqlite3"

            for source in DATA_DIR.rglob("*"):
                if source.is_symlink() or not source.is_file():
                    continue
                relative = source.relative_to(DATA_DIR)
                if relative.as_posix() in {
                    "accounts.sqlite3",
                    "accounts.sqlite3-shm",
                    "accounts.sqlite3-wal",
                }:
                    continue
                destination = staged_data / relative
                destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
                os.chmod(destination, 0o600)

            if account_db.exists():
                snapshot_path = staged_data / "accounts.sqlite3"
                snapshot_path.touch(mode=0o600)
                source_db = sqlite3.connect(f"file:{account_db}?mode=ro", uri=True)
                snapshot_db = sqlite3.connect(snapshot_path)
                try:
                    source_db.backup(snapshot_db)
                finally:
                    snapshot_db.close()
                    source_db.close()
                os.chmod(snapshot_path, 0o600)

            fd = os.open(temp_target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as archive_file:
                with tarfile.open(fileobj=archive_file, mode="w:gz") as archive:
                    archive.add(staged_data, arcname="data", recursive=True)
                archive_file.flush()
                os.fsync(archive_file.fileno())
            os.replace(temp_target, target)
            os.chmod(target, 0o600)

        cutoff = now - timedelta(days=RETENTION_DAYS)
        for old_backup in BACKUP_DIR.glob(f"{BACKUP_PREFIX}*.tar.gz"):
            if old_backup == target:
                continue
            if datetime.fromtimestamp(old_backup.stat().st_mtime, timezone.utc) < cutoff:
                old_backup.unlink()
        return target
    finally:
        os.close(lock_fd)


if __name__ == "__main__":
    print(f"Created backup: {create_backup()}")
