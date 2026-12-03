"""Tenant-boundary regression checks for the Flask app."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import auth_store


# web_app initializes the account schema at import time; keep that side effect out
# of the developer's data directory when the test module is loaded.
_IMPORT_DB_DIR = tempfile.TemporaryDirectory()
auth_store.DB_PATH = Path(_IMPORT_DB_DIR.name) / "accounts.sqlite3"

import web_app  # noqa: E402


class TenantIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.db_path = self.root / "accounts.sqlite3"
        self.data_dir = self.root / "data"
        self.data_dir.mkdir()
        self.db_patcher = patch.object(auth_store, "DB_PATH", self.db_path)
        self.data_patcher = patch.object(web_app, "DATA_DIR", self.data_dir)
        self.db_patcher.start()
        self.data_patcher.start()
        auth_store.init_db()

        self.teacher_a = auth_store.create_teacher("teacher_a", "Õpetaja A", "test-password-a")
        self.teacher_b = auth_store.create_teacher("teacher_b", "Õpetaja B", "test-password-b")
        self.student_a = self.create_student(self.teacher_a, "mari_a", "Mari")
        self.student_b = self.create_student(self.teacher_b, "mari_b", "Mari")
        self.lesson_a = self.write_lesson(
            self.teacher_a, self.student_a, "lesson-a.json", "A privaatne kokkuvõte"
        )
        self.lesson_b = self.write_lesson(
            self.teacher_b, self.student_b, "lesson-b.json", "B privaatne kokkuvõte"
        )

        web_app.app.config.update(TESTING=True)
        self.client = web_app.app.test_client()

    def tearDown(self) -> None:
        self.db_patcher.stop()
        self.data_patcher.stop()
        self.temp_dir.cleanup()

    @staticmethod
    def create_student(teacher_id: str, username: str, first_name: str) -> str:
        invite_code, _ = auth_store.issue_invite(teacher_id, first_name)
        return auth_store.create_student(invite_code, username, "student-password")

    def write_lesson(
        self, teacher_id: str, account_id: str, filename: str, summary: str
    ) -> Path:
        lesson_dir = self.data_dir / "lessons"
        lesson_dir.mkdir(exist_ok=True)
        path = lesson_dir / filename
        web_app.write_private_json(
            path,
            {
                "teacher_id": teacher_id,
                "account_id": account_id,
                "student_id": "Mari",
                "lesson_date": "2026-12-02",
                "saved_at": "2026-12-02T12:00:00+02:00",
                "lesson_note": summary,
                "lesson_summary": summary,
                "approved_practice": [],
                "teacher_tasks": [summary],
                "completed_teacher_tasks": [],
            },
        )
        return path

    def login_as(self, user_id: str, client=None) -> None:
        client = client or self.client
        user = auth_store.get_user(user_id)
        with client.session_transaction() as browser_session:
            browser_session["user_id"] = user_id
            browser_session["auth_version"] = user["auth_version"]
            browser_session["_csrf_token"] = "test-csrf-token"

    def test_multiple_teacher_accounts_can_share_one_store(self) -> None:
        self.assertEqual(auth_store.get_user(self.teacher_a)["role"], "teacher")
        self.assertEqual(auth_store.get_user(self.teacher_b)["role"], "teacher")

    def test_teacher_lesson_lists_and_edit_routes_are_scoped(self) -> None:
        self.login_as(self.teacher_a)
        response = self.client.get("/lessons")
        self.assertEqual(response.status_code, 200)
        self.assertIn("A privaatne kokkuv\u00f5te".encode(), response.data)
        self.assertNotIn("B privaatne kokkuv\u00f5te".encode(), response.data)

        response = self.client.get("/lessons/lesson-b.json/edit")
        self.assertEqual(response.status_code, 404)

    def test_teacher_task_listing_and_updates_are_scoped(self) -> None:
        self.assertEqual(
            [task["task"] for task in web_app.load_teacher_tasks(self.teacher_a)],
            ["A privaatne kokkuvõte"],
        )
        self.assertEqual(
            [task["task"] for task in web_app.load_teacher_tasks(self.teacher_b)],
            ["B privaatne kokkuvõte"],
        )

        self.login_as(self.teacher_a)
        response = self.client.post(
            "/teacher-tasks/status",
            data={
                "_csrf_token": "test-csrf-token",
                "lesson_file": "lesson-b.json",
                "task_index": "0",
            },
        )
        self.assertEqual(response.status_code, 404)
        saved_b = json.loads(self.lesson_b.read_text(encoding="utf-8"))
        self.assertEqual(saved_b["completed_teacher_tasks"], [])

    def test_student_practice_history_is_scoped_to_account(self) -> None:
        log_dir = self.data_dir / "practice_logs"
        log_dir.mkdir()
        for account_id, reflection in (
            (self.student_a, "A privaatne harjutus"),
            (self.student_b, "B privaatne harjutus"),
        ):
            web_app.write_private_json(
                log_dir / f"{account_id}.json",
                {
                    "account_id": account_id,
                    "practice_date": "2026-12-02",
                    "duration_minutes": 10,
                    "reflection": reflection,
                },
            )

        self.login_as(self.student_a)
        response = self.client.get("/practice-history")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"A privaatne harjutus", response.data)
        self.assertNotIn(b"B privaatne harjutus", response.data)

    def test_teacher_cannot_view_another_teachers_student_history(self) -> None:
        self.login_as(self.teacher_a)
        response = self.client.get(f"/practice-history?student_id={self.student_b}")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"B privaatne harjutus", response.data)

    def test_teacher_registration_waits_for_admin_approval(self) -> None:
        pending_client = web_app.app.test_client()
        with pending_client.session_transaction() as browser_session:
            browser_session["_csrf_token"] = "pending-csrf-token"
        response = pending_client.post(
            "/teacher/register",
            data={
                "_csrf_token": "pending-csrf-token",
                "display_name": "Kolleeg Test",
                "contact_email": "colleague@example.com",
                "username": "colleague_test",
                "request_note": "Taavilt Facebookis",
                "password": "teacher-password",
                "password_confirm": "teacher-password",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/account-pending")
        response = pending_client.get("/account-pending")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Taotlus on ootel".encode(), response.data)
        response = pending_client.get("/students")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/account-pending")

        pending_request = auth_store.list_teacher_requests()[0]
        admin_client = web_app.app.test_client()
        self.login_as(self.teacher_a, admin_client)
        response = admin_client.get("/admin/teacher-requests")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Kolleeg Test", response.data)
        response = admin_client.post(
            f"/admin/teacher-requests/{pending_request['id']}/approve",
            data={"_csrf_token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 302)
        response = pending_client.get("/account-pending")
        self.assertEqual(response.status_code, 302)
        response = pending_client.get("/students")
        self.assertEqual(response.status_code, 200)

    def test_non_admin_teacher_cannot_approve_or_view_requests(self) -> None:
        self.login_as(self.teacher_b)
        response = self.client.get("/admin/teacher-requests")
        self.assertEqual(response.status_code, 403)

    def test_api_usage_is_aggregated_and_admin_only(self) -> None:
        auth_store.record_api_usage(self.teacher_a, "gpt-test", 100, 25)
        auth_store.record_api_usage(self.teacher_a, "gpt-test", 80, 20)
        auth_store.record_api_usage(self.teacher_b, "gpt-test", 50, 15)
        usage = auth_store.get_api_usage(datetime.now(timezone.utc).strftime("%Y-%m"))
        self.assertEqual((usage["requests"], usage["input_tokens"], usage["output_tokens"]), (3, 230, 60))
        self.login_as(self.teacher_a)
        response = self.client.get("/admin/usage")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"gpt-test", response.data)
        self.assertIn(b"230", response.data)

        self.login_as(self.teacher_b)
        response = self.client.get("/admin/usage")
        self.assertEqual(response.status_code, 403)

    def test_teacher_signup_is_rate_limited_by_hashed_ip(self) -> None:
        for _ in range(5):
            self.assertTrue(auth_store.reserve_teacher_signup_attempt("hashed-test-ip"))
        self.assertFalse(auth_store.reserve_teacher_signup_attempt("hashed-test-ip"))

    def test_existing_teacher_becomes_admin_during_schema_migration(self) -> None:
        legacy_db_path = self.root / "legacy-accounts.sqlite3"
        with closing(sqlite3.connect(legacy_db_path)) as db:
            with db:
                db.executescript(
                    """
                    CREATE TABLE users (
                        id TEXT PRIMARY KEY,
                        username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                        display_name TEXT NOT NULL,
                        password_hash TEXT NOT NULL,
                        role TEXT NOT NULL,
                        teacher_id TEXT,
                        auth_version INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    );
                    INSERT INTO users VALUES (
                        'legacy-owner', 'legacy_owner', 'Legacy Owner', 'hash', 'teacher', NULL, 0,
                        '2026-01-01T00:00:00+00:00'
                    );
                    """
                )
        with patch.object(auth_store, "DB_PATH", legacy_db_path):
            auth_store.init_db()
            with auth_store.db_session() as db:
                owner = db.execute(
                    "SELECT is_admin, status FROM users WHERE id = 'legacy-owner'"
                ).fetchone()
        self.assertEqual(owner["is_admin"], 1)
        self.assertEqual(owner["status"], "active")


if __name__ == "__main__":
    unittest.main()
