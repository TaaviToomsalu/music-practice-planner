"""Checks for private, restorable data snapshots."""

from __future__ import annotations

import os
import sqlite3
import tarfile
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from deploy import backup_data


class BackupDataTests(unittest.TestCase):
    def test_backup_contains_json_and_consistent_sqlite_copy_with_private_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            data_dir = root / "data"
            data_dir.mkdir(mode=0o700)
            lessons = data_dir / "lessons"
            lessons.mkdir(mode=0o700)
            (lessons / "lesson.json").write_text('{"lesson":"private"}', encoding="utf-8")
            database = data_dir / "accounts.sqlite3"
            with closing(sqlite3.connect(database)) as db:
                with db:
                    db.execute("CREATE TABLE account_test (value TEXT)")
                    db.execute("INSERT INTO account_test VALUES ('preserved')")
            backup_dir = root / "backups"

            with patch.object(backup_data, "DATA_DIR", data_dir), patch.object(
                backup_data, "BACKUP_DIR", backup_dir
            ):
                archive_path = backup_data.create_backup()

            self.assertEqual(archive_path.stat().st_mode & 0o777, 0o600)
            with tarfile.open(archive_path, "r:gz") as archive:
                self.assertIn("data/lessons/lesson.json", archive.getnames())
                extracted = root / "restored"
                archive.extractall(extracted, filter="data")

            with closing(sqlite3.connect(extracted / "data" / "accounts.sqlite3")) as restored_db:
                value = restored_db.execute("SELECT value FROM account_test").fetchone()[0]
            self.assertEqual(value, "preserved")

    def test_backup_removes_archives_past_retention(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            data_dir = root / "data"
            data_dir.mkdir()
            backup_dir = root / "backups"
            backup_dir.mkdir()
            old_path = backup_dir / f"{backup_data.BACKUP_PREFIX}old.tar.gz"
            old_path.write_bytes(b"old")
            old_time = (datetime.now(timezone.utc) - timedelta(days=31)).timestamp()
            os.utime(old_path, (old_time, old_time))

            with patch.object(backup_data, "DATA_DIR", data_dir), patch.object(
                backup_data, "BACKUP_DIR", backup_dir
            ):
                backup_data.create_backup()

            self.assertFalse(old_path.exists())


if __name__ == "__main__":
    unittest.main()
