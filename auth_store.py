"""SQLite account store for the music practice planner."""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from werkzeug.security import check_password_hash, generate_password_hash


DB_PATH = Path(__file__).parent / "data" / "accounts.sqlite3"
USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,32}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(DB_PATH.parent, 0o700)
    db = sqlite3.connect(DB_PATH, timeout=10)
    os.chmod(DB_PATH, 0o600)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


@contextmanager
def db_session() -> Iterator[sqlite3.Connection]:
    db = connect()
    try:
        with db:
            yield db
    finally:
        db.close()


def init_db() -> None:
    with db_session() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                display_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('teacher', 'student')),
                teacher_id TEXT REFERENCES users(id),
                auth_version INTEGER NOT NULL DEFAULT 0,
                is_admin INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                contact_email TEXT,
                request_note TEXT,
                approved_by TEXT,
                approved_at TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS invites (
                code_hash TEXT PRIMARY KEY,
                teacher_id TEXT NOT NULL REFERENCES users(id),
                first_name TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                used_at TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS login_failures (
                username TEXT PRIMARY KEY COLLATE NOCASE,
                attempts INTEGER NOT NULL,
                window_started_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS teacher_signup_attempts (
                ip_hash TEXT PRIMARY KEY,
                attempts INTEGER NOT NULL,
                window_started_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS api_usage_monthly (
                teacher_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                usage_month TEXT NOT NULL,
                model TEXT NOT NULL,
                request_count INTEGER NOT NULL DEFAULT 0,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (teacher_id, usage_month, model)
            );
            """
        )
        invite_columns = {row["name"] for row in db.execute("PRAGMA table_info(invites)")}
        if "first_name" not in invite_columns:
            db.execute("ALTER TABLE invites ADD COLUMN first_name TEXT NOT NULL DEFAULT ''")
        user_columns = {row["name"] for row in db.execute("PRAGMA table_info(users)")}
        if "auth_version" not in user_columns:
            db.execute("ALTER TABLE users ADD COLUMN auth_version INTEGER NOT NULL DEFAULT 0")
        migrations = {
            "is_admin": "INTEGER NOT NULL DEFAULT 0",
            "status": "TEXT NOT NULL DEFAULT 'active'",
            "teacher_view_hidden": "INTEGER NOT NULL DEFAULT 0",
            "contact_email": "TEXT",
            "request_note": "TEXT",
            "approved_by": "TEXT",
            "approved_at": "TEXT",
        }
        for column, declaration in migrations.items():
            if column not in user_columns:
                db.execute(f"ALTER TABLE users ADD COLUMN {column} {declaration}")
        if not db.execute("SELECT 1 FROM users WHERE is_admin = 1 LIMIT 1").fetchone():
            first_teacher = db.execute(
                "SELECT id FROM users WHERE role = 'teacher' AND status = 'active' "
                "ORDER BY created_at, id LIMIT 1"
            ).fetchone()
            if first_teacher:
                db.execute("UPDATE users SET is_admin = 1 WHERE id = ?", (first_teacher["id"],))


def record_api_usage(teacher_id: str, model: str, input_tokens: int, output_tokens: int) -> None:
    """Store monthly aggregate usage only; never persist request or lesson content."""
    safe_model = (model or "unknown")[:100]
    in_count = max(0, int(input_tokens or 0))
    out_count = max(0, int(output_tokens or 0))
    usage_month = datetime.now(timezone.utc).strftime("%Y-%m")
    with db_session() as db:
        db.execute(
            "INSERT INTO api_usage_monthly "
            "(teacher_id, usage_month, model, request_count, input_tokens, output_tokens) "
            "VALUES (?, ?, ?, 1, ?, ?) "
            "ON CONFLICT(teacher_id, usage_month, model) DO UPDATE SET "
            "request_count = request_count + 1, input_tokens = input_tokens + excluded.input_tokens, "
            "output_tokens = output_tokens + excluded.output_tokens",
            (teacher_id, usage_month, safe_model, in_count, out_count),
        )


def get_api_usage(usage_month: str) -> dict:
    """Return per-teacher/model and total aggregates for a UTC calendar month."""
    with db_session() as db:
        rows = db.execute(
            "SELECT u.id AS teacher_id, u.display_name, u.username, a.model, "
            "a.request_count, a.input_tokens, a.output_tokens "
            "FROM api_usage_monthly a JOIN users u ON u.id = a.teacher_id "
            "WHERE a.usage_month = ? AND u.role = 'teacher' AND u.status = 'active' "
            "ORDER BY u.display_name COLLATE NOCASE, a.model",
            (usage_month,),
        ).fetchall()
    records = [dict(row) for row in rows]
    return {
        "rows": records,
        "requests": sum(row["request_count"] for row in records),
        "input_tokens": sum(row["input_tokens"] for row in records),
        "output_tokens": sum(row["output_tokens"] for row in records),
    }


def normalize_username(value: str) -> str:
    return value.strip().lower()


def validate_username(value: str) -> str:
    username = normalize_username(value)
    if not USERNAME_RE.fullmatch(username):
        raise ValueError("Kasutajatunnuses kasuta 3–32 märki: tähed, numbrid, punkt, sidekriips või alakriips.")
    return username


def create_teacher(username: str, display_name: str, password: str) -> str:
    username = validate_username(username)
    if len(password) < 10:
        raise ValueError("Parool peab olema vähemalt 10 märki pikk.")
    user_id = uuid.uuid4().hex
    with db_session() as db:
        is_admin = int(not db.execute("SELECT 1 FROM users WHERE is_admin = 1 LIMIT 1").fetchone())
        db.execute(
            "INSERT INTO users (id, username, display_name, password_hash, role, is_admin, status, created_at) "
            "VALUES (?, ?, ?, ?, 'teacher', ?, 'active', ?)",
            (
                user_id,
                username,
                display_name.strip() or username,
                generate_password_hash(password),
                is_admin,
                _now(),
            ),
        )
    return user_id


def create_teacher_request(
    username: str,
    display_name: str,
    contact_email: str,
    request_note: str,
    password: str,
) -> str:
    username = validate_username(username)
    display_name = display_name.strip()
    contact_email = contact_email.strip().lower()
    request_note = request_note.strip()
    if not display_name or len(display_name) > 80:
        raise ValueError("Sisesta kuvatav nimi (kuni 80 märki).")
    if not EMAIL_RE.fullmatch(contact_email) or len(contact_email) > 254:
        raise ValueError("Sisesta kehtiv e-posti aadress.")
    if len(request_note) > 300:
        raise ValueError("Tutvustus võib olla kuni 300 märki.")
    if len(password) < 10:
        raise ValueError("Parool peab olema vähemalt 10 märki pikk.")
    user_id = uuid.uuid4().hex
    with db_session() as db:
        db.execute(
            "INSERT INTO users "
            "(id, username, display_name, password_hash, role, status, contact_email, request_note, created_at) "
            "VALUES (?, ?, ?, ?, 'teacher', 'pending', ?, ?, ?)",
            (
                user_id,
                username,
                display_name,
                generate_password_hash(password),
                contact_email,
                request_note,
                _now(),
            ),
        )
    return user_id


def reserve_teacher_signup_attempt(ip_hash: str, limit: int = 5) -> bool:
    now = datetime.now(timezone.utc)
    with db_session() as db:
        db.execute(
            "DELETE FROM teacher_signup_attempts WHERE window_started_at < ?",
            ((now - timedelta(days=1)).isoformat(timespec="seconds"),),
        )
        row = db.execute(
            "SELECT attempts, window_started_at FROM teacher_signup_attempts WHERE ip_hash = ?",
            (ip_hash,),
        ).fetchone()
        if row and now - datetime.fromisoformat(row["window_started_at"]) < timedelta(hours=1):
            if row["attempts"] >= limit:
                return False
            db.execute(
                "UPDATE teacher_signup_attempts SET attempts = attempts + 1 WHERE ip_hash = ?",
                (ip_hash,),
            )
            return True
        db.execute(
            "INSERT INTO teacher_signup_attempts (ip_hash, attempts, window_started_at) "
            "VALUES (?, 1, ?) ON CONFLICT(ip_hash) DO UPDATE SET attempts = 1, "
            "window_started_at = excluded.window_started_at",
            (ip_hash, now.isoformat(timespec="seconds")),
        )
        return True


def list_teacher_requests() -> list[dict]:
    with db_session() as db:
        rows = db.execute(
            "SELECT id, username, display_name, contact_email, request_note, created_at "
            "FROM users WHERE role = 'teacher' AND status = 'pending' ORDER BY created_at"
        ).fetchall()
    return [dict(row) for row in rows]


def approve_teacher_request(user_id: str, admin_id: str) -> bool:
    with db_session() as db:
        result = db.execute(
            "UPDATE users SET status = 'active', approved_by = ?, approved_at = ? "
            "WHERE id = ? AND role = 'teacher' AND status = 'pending' "
            "AND EXISTS (SELECT 1 FROM users WHERE id = ? AND role = 'teacher' "
            "AND is_admin = 1 AND status = 'active')",
            (admin_id, _now(), user_id, admin_id),
        )
    return result.rowcount == 1


def reject_teacher_request(user_id: str, admin_id: str) -> bool:
    with db_session() as db:
        result = db.execute(
            "DELETE FROM users WHERE id = ? AND role = 'teacher' AND status = 'pending' "
            "AND EXISTS (SELECT 1 FROM users WHERE id = ? AND role = 'teacher' "
            "AND is_admin = 1 AND status = 'active')",
            (user_id, admin_id),
        )
    return result.rowcount == 1


def reset_password(username: str, password: str) -> bool:
    username = validate_username(username)
    if len(password) < 10:
        raise ValueError("Parool peab olema vähemalt 10 märki pikk.")
    with db_session() as db:
        result = db.execute(
            "UPDATE users SET password_hash = ?, auth_version = auth_version + 1 WHERE username = ?",
            (generate_password_hash(password), username),
        )
        db.execute("DELETE FROM login_failures WHERE username = ?", (username,))
    return result.rowcount > 0


def create_student(code: str, username: str, password: str) -> str:
    username = validate_username(username)
    if len(password) < 10:
        raise ValueError("Parool peab olema vähemalt 10 märki pikk.")
    code_hash = hashlib.sha256(code.strip().upper().encode()).hexdigest()
    now = _now()
    with db_session() as db:
        db.execute("BEGIN IMMEDIATE")
        invite = db.execute(
            "SELECT teacher_id, first_name, expires_at, used_at FROM invites WHERE code_hash = ?",
            (code_hash,),
        ).fetchone()
        if not invite or invite["used_at"] or invite["expires_at"] <= now:
            raise ValueError("Kutse kood ei kehti või on juba kasutatud.")
        user_id = uuid.uuid4().hex
        db.execute(
            "INSERT INTO users (id, username, display_name, password_hash, role, teacher_id, created_at) "
            "VALUES (?, ?, ?, ?, 'student', ?, ?)",
            (
                user_id,
                username,
                invite["first_name"],
                generate_password_hash(password),
                invite["teacher_id"],
                now,
            ),
        )
        db.execute("UPDATE invites SET used_at = ? WHERE code_hash = ?", (now, code_hash))
    return user_id


def authenticate(username: str, password: str) -> dict | None:
    username = normalize_username(username)
    with db_session() as db:
        row = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if not row or not check_password_hash(row["password_hash"], password):
        return None
    return dict(row)


def login_is_limited(username: str) -> bool:
    username = normalize_username(username)
    with db_session() as db:
        row = db.execute(
            "SELECT attempts, window_started_at FROM login_failures WHERE username = ?", (username,)
        ).fetchone()
    if not row:
        return False
    started = datetime.fromisoformat(row["window_started_at"])
    if datetime.now(timezone.utc) - started >= timedelta(minutes=15):
        with db_session() as db:
            db.execute("DELETE FROM login_failures WHERE username = ?", (username,))
        return False
    return row["attempts"] >= 8


def note_failed_login(username: str) -> None:
    username = normalize_username(username)
    now = datetime.now(timezone.utc)
    with db_session() as db:
        row = db.execute(
            "SELECT attempts, window_started_at FROM login_failures WHERE username = ?", (username,)
        ).fetchone()
        if not row or now - datetime.fromisoformat(row["window_started_at"]) >= timedelta(minutes=15):
            db.execute(
                "INSERT INTO login_failures (username, attempts, window_started_at) VALUES (?, 1, ?) "
                "ON CONFLICT(username) DO UPDATE SET attempts = 1, window_started_at = excluded.window_started_at",
                (username, now.isoformat(timespec="seconds")),
            )
        else:
            db.execute("UPDATE login_failures SET attempts = attempts + 1 WHERE username = ?", (username,))


def clear_login_failures(username: str) -> None:
    with db_session() as db:
        db.execute("DELETE FROM login_failures WHERE username = ?", (normalize_username(username),))


def get_user(user_id: str | None) -> dict | None:
    if not user_id:
        return None
    with db_session() as db:
        row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        return None
    user = dict(row)
    user.pop("password_hash", None)
    return user


def list_students(teacher_id: str) -> list[dict]:
    with db_session() as db:
        rows = db.execute(
            "SELECT id, username, display_name, created_at FROM users "
            "WHERE role = 'student' AND status = 'active' AND teacher_view_hidden = 0 "
            "AND teacher_id = ? "
            "ORDER BY display_name COLLATE NOCASE",
            (teacher_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_student(teacher_id: str, user_id: str) -> dict | None:
    with db_session() as db:
        row = db.execute(
            "SELECT id, username, display_name FROM users "
            "WHERE id = ? AND role = 'student' AND status = 'active' "
            "AND teacher_view_hidden = 0 AND teacher_id = ?",
            (user_id, teacher_id),
        ).fetchone()
    return dict(row) if row else None


def issue_invite(teacher_id: str, student_label: str) -> tuple[str, str]:
    student_label = student_label.strip()
    if not student_label or len(student_label) > 40:
        raise ValueError("Sisesta õpilase nimi või tähis (kuni 40 märki).")
    code = secrets.token_urlsafe(9).replace("-", "A").replace("_", "B").upper()
    now = datetime.now(timezone.utc)
    expiry = (now + timedelta(days=7)).isoformat(timespec="seconds")
    code_hash = hashlib.sha256(code.encode()).hexdigest()
    with db_session() as db:
        db.execute(
            "INSERT INTO invites (code_hash, teacher_id, first_name, expires_at, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (code_hash, teacher_id, student_label, expiry, now.isoformat(timespec="seconds")),
        )
    return code, expiry


def list_invites(teacher_id: str) -> list[dict]:
    now = _now()
    with db_session() as db:
        rows = db.execute(
            "SELECT first_name, expires_at, created_at FROM invites "
            "WHERE teacher_id = ? AND used_at IS NULL AND expires_at > ? ORDER BY created_at DESC",
            (teacher_id, now),
        ).fetchall()
    return [dict(row) for row in rows]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
