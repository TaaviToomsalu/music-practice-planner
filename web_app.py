"""Local browser interface for the Music Practice Planner prototype."""

from __future__ import annotations

import json
import hmac
import base64
import os
import secrets
import sqlite3
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, abort, g, redirect, render_template, request, session, url_for
from openai import OpenAI, OpenAIError
from pydantic import ValidationError
import qrcode
from qrcode.image.svg import SvgPathImage
from werkzeug.middleware.proxy_fix import ProxyFix

import auth_store
from lesson_planner import LessonDraft, PracticeSuggestion, create_draft
from privacy_guard import contains_student_data
from practice_log import load_latest_assignments
from notifications import notify_new_teacher_request


PROJECT_DIR = Path(__file__).parent
DATA_DIR = PROJECT_DIR / "data"
load_dotenv(PROJECT_DIR / ".env")
app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
secret_key = os.getenv("SECRET_KEY")
if os.getenv("APP_ENV") == "production" and (not secret_key or len(secret_key) < 32):
    raise RuntimeError("Production requires a SECRET_KEY of at least 32 characters.")
app.secret_key = secret_key or secrets.token_hex(32)
app.config.update(
    MAX_CONTENT_LENGTH=1_000_000,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("APP_ENV") == "production",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
)
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
auth_store.init_db()


@app.template_filter("format_date_et")
def format_date_et(value: str | date, include_time: bool = False) -> str:
    """Show ISO dates in a compact Estonian format, omitting the current year."""
    months = (
        "jaan", "veebr", "märts", "apr", "mai", "juuni",
        "juuli", "aug", "sept", "okt", "nov", "dets",
    )
    parsed_datetime = None
    if isinstance(value, date):
        parsed_date = value
    else:
        raw_value = str(value or "")
        try:
            if "T" in raw_value:
                parsed_datetime = datetime.fromisoformat(raw_value.replace("Z", "+00:00"))
                parsed_date = parsed_datetime.date()
            else:
                parsed_date = date.fromisoformat(raw_value[:10])
        except ValueError:
            return raw_value
    year = f" {parsed_date.year}" if parsed_date.year != date.today().year else ""
    result = f"{parsed_date.day}. {months[parsed_date.month - 1]}{year}"
    if include_time and parsed_datetime:
        result += f" kell {parsed_datetime:%H:%M}"
    return result


def write_private_json(path: Path, record: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    serialized = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
    temporary_path = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    descriptor = os.open(temporary_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(serialized)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, path)
        os.chmod(path, 0o600)
    finally:
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            pass


def csrf_token() -> str:
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(32)
    return session["_csrf_token"]


@app.context_processor
def inject_template_context():
    return {"csrf_token": csrf_token, "current_user": getattr(g, "user", None)}


@app.before_request
def load_user_and_enforce_access():
    g.user = auth_store.get_user(session.get("user_id"))
    if g.user and session.get("auth_version") != g.user["auth_version"]:
        session.clear()
        g.user = None
    if request.method == "POST":
        supplied = request.form.get("_csrf_token", "")
        expected = session.get("_csrf_token", "")
        if not supplied or not expected or not hmac.compare_digest(supplied, expected):
            abort(400, description="Vormi turvakontroll ebaõnnestus. Laadi leht uuesti.")
    if request.endpoint in {"login", "register", "teacher_register", "static"}:
        return None
    if not g.user:
        return redirect(url_for("login"))
    if g.user["status"] == "pending":
        if request.endpoint in {"account_pending", "logout"}:
            return None
        return redirect(url_for("account_pending"))
    if g.user["status"] != "active":
        session.clear()
        g.user = None
        return redirect(url_for("login"))
    return None


@app.after_request
def set_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Robots-Tag", "noindex, nofollow, noarchive")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self'; "
        "script-src 'self'; form-action 'self'; base-uri 'self'; frame-ancestors 'none'",
    )
    if g.get("user") or request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    if os.getenv("APP_ENV") == "production":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


def require_role(role: str):
    def decorate(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not g.user or g.user["role"] != role:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorate


teacher_required = require_role("teacher")
student_required = require_role("student")


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.user or g.user["role"] != "teacher" or not g.user["is_admin"]:
            abort(403)
        return view(*args, **kwargs)

    return wrapped


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        if g.user["status"] == "pending":
            return redirect(url_for("account_pending"))
        return redirect(url_for("home"))
    error = None
    if request.method == "POST":
        username = request.form.get("username", "")
        if auth_store.login_is_limited(username):
            user = None
        else:
            user = auth_store.authenticate(username, request.form.get("password", ""))
        if user:
            auth_store.clear_login_failures(username)
            session.clear()
            session["user_id"] = user["id"]
            session["auth_version"] = user["auth_version"]
            session.permanent = True
            if user["status"] == "pending":
                return redirect(url_for("account_pending"))
            return redirect(url_for("home"))
        error = "Kasutajatunnus või parool ei sobi."
        if not user:
            auth_store.note_failed_login(username)
    return render_template("login.html", error=error)


@app.route("/teacher/register", methods=["GET", "POST"])
def teacher_register():
    if g.user:
        if g.user["status"] == "pending":
            return redirect(url_for("account_pending"))
        return redirect(url_for("home"))
    form = {
        "display_name": "",
        "contact_email": "",
        "username": "",
        "request_note": "",
    }
    error = None
    if request.method == "POST":
        remote_addr = request.remote_addr or "unknown"
        ip_hash = hmac.new(
            str(app.secret_key).encode(), remote_addr.encode(), digestmod="sha256"
        ).hexdigest()
        if not auth_store.reserve_teacher_signup_attempt(ip_hash):
            return render_template(
                "teacher_register.html",
                form=form,
                error="Liiga palju taotlusi. Proovi tunni aja pärast uuesti.",
            ), 429

        form = {
            "display_name": request.form.get("display_name", "").strip(),
            "contact_email": request.form.get("contact_email", "").strip(),
            "username": request.form.get("username", "").strip(),
            "request_note": request.form.get("request_note", "").strip(),
        }
        password = request.form.get("password", "")
        if password != request.form.get("password_confirm", ""):
            error = "Paroolid ei kattu."
        else:
            try:
                user_id = auth_store.create_teacher_request(
                    form["username"],
                    form["display_name"],
                    form["contact_email"],
                    form["request_note"],
                    password,
                )
            except ValueError as exc:
                error = str(exc)
            except sqlite3.IntegrityError:
                error = "See kasutajatunnus on juba kasutusel."
            else:
                notify_new_teacher_request(
                    form["display_name"],
                    form["username"],
                )
                session.clear()
                session["user_id"] = user_id
                session["auth_version"] = 0
                session.permanent = True
                return redirect(url_for("account_pending"))
    return render_template("teacher_register.html", form=form, error=error)


@app.get("/account-pending")
def account_pending():
    if not g.user:
        return redirect(url_for("login"))
    if g.user["role"] != "teacher":
        abort(404)
    if g.user["status"] == "active":
        return redirect(url_for("home"))
    return render_template("account_pending.html")


@app.get("/admin/teacher-requests")
@admin_required
def teacher_requests_page():
    return render_template(
        "teacher_requests.html",
        requests=auth_store.list_teacher_requests(),
        message=request.args.get("message", ""),
    )


@app.post("/admin/teacher-requests/<user_id>/approve")
@admin_required
def approve_teacher(user_id: str):
    if not auth_store.approve_teacher_request(user_id, g.user["id"]):
        abort(404)
    return redirect(url_for("teacher_requests_page", message="approved"))


@app.post("/admin/teacher-requests/<user_id>/reject")
@admin_required
def reject_teacher(user_id: str):
    if not auth_store.reject_teacher_request(user_id, g.user["id"]):
        abort(404)
    return redirect(url_for("teacher_requests_page", message="rejected"))


@app.get("/admin/usage")
@admin_required
def api_usage_page():
    usage_month = request.args.get("month", datetime.now(timezone.utc).strftime("%Y-%m"))
    try:
        datetime.strptime(usage_month, "%Y-%m")
        if len(usage_month) != 7:
            raise ValueError
    except ValueError:
        abort(400, description="Kuu peab olema kujul YYYY-MM.")
    usage = auth_store.get_api_usage(usage_month)
    return render_template("api_usage.html", usage_month=usage_month, usage=usage)


@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for("home"))
    error = None
    if request.method == "POST":
        username = request.form.get("username", "")
        invite_code = request.form.get("invite_code", "")
        password = request.form.get("password", "")
        if password != request.form.get("password_confirm", ""):
            error = "Paroolid ei kattu."
        else:
            try:
                user_id = auth_store.create_student(invite_code, username, password)
            except ValueError as exc:
                error = str(exc)
            except Exception as exc:
                if "UNIQUE constraint failed" in str(exc):
                    error = "See kasutajatunnus on juba kasutusel."
                else:
                    raise
            else:
                session.clear()
                session["user_id"] = user_id
                session["auth_version"] = 0
                session.permanent = True
                return redirect(url_for("home"))
        return render_template(
            "register.html",
            error=error,
            username=username,
            invite_code=invite_code,
        )
    invite_code = request.args.get("code", "").strip().upper()
    return render_template("register.html", error=None, username="", invite_code=invite_code)


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.get("/students")
@teacher_required
def students_page():
    return render_template(
        "students.html",
        students=auth_store.list_students(g.user["id"]),
        invites=auth_store.list_invites(g.user["id"]),
        new_invite=None,
        invite_error=None,
    )


@app.post("/students/invite")
@teacher_required
def create_student_invite():
    try:
        student_label = request.form.get("student_label", "").strip()
        code, expires_at = auth_store.issue_invite(g.user["id"], student_label)
        register_path = url_for("register", code=code)
        if PUBLIC_BASE_URL:
            invite_url = PUBLIC_BASE_URL + register_path
        elif os.getenv("APP_ENV") == "production":
            invite_url = "https://harjutamine.taavitoomsalu.com" + register_path
        else:
            invite_url = request.host_url.rstrip("/") + register_path
        qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_Q, box_size=8, border=4)
        qr.add_data(invite_url)
        qr.make(fit=True)
        qr_svg = qr.make_image(image_factory=SvgPathImage).to_string()
        qr_data_uri = "data:image/svg+xml;base64," + base64.b64encode(qr_svg).decode("ascii")
    except ValueError as exc:
        return render_template(
            "students.html",
            students=auth_store.list_students(g.user["id"]),
            invites=auth_store.list_invites(g.user["id"]),
            new_invite=None,
            invite_error=str(exc),
        ), 400
    except Exception:
        return "Kutsekoodi loomine ebaõnnestus.", 500
    return render_template(
        "students.html",
        students=auth_store.list_students(g.user["id"]),
        invites=auth_store.list_invites(g.user["id"]),
        new_invite={
            "code": code,
            "expires_at": expires_at,
            "student_label": student_label,
            "url": invite_url,
            "qr_data_uri": qr_data_uri,
        },
        invite_error=None,
    )


def parse_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def save_lesson_record(
    student_id: str,
    account_id: str,
    teacher_id: str,
    lesson_date: date,
    lesson_note: str,
    lesson_summary: str,
    approved_practice: list[PracticeSuggestion],
    teacher_tasks: list[str],
    questions_for_teacher: list[str],
) -> Path:
    now = datetime.now().astimezone()
    lesson_dir = DATA_DIR / "lessons"
    lesson_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{lesson_date.isoformat()}-{now.strftime('%H%M%S-%f')}.json"
    path = lesson_dir / filename
    record = {
        "student_id": student_id,
        "account_id": account_id,
        "teacher_id": teacher_id,
        "lesson_date": lesson_date.isoformat(),
        "saved_at": now.isoformat(timespec="seconds"),
        "lesson_note": lesson_note,
        "lesson_summary": lesson_summary,
        "approved_practice": [task.model_dump() for task in approved_practice],
        "teacher_tasks": teacher_tasks,
        "questions_for_teacher": questions_for_teacher,
    }
    write_private_json(path, record)
    return path


def load_teacher_lessons(teacher_id: str) -> list[dict]:
    lesson_dir = DATA_DIR / "lessons"
    lessons: list[dict] = []
    if lesson_dir.exists():
        for path in lesson_dir.glob("*.json"):
            try:
                lesson = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if lesson.get("teacher_id") != teacher_id:
                continue
            student = auth_store.get_student(teacher_id, lesson.get("account_id", ""))
            if lesson.get("account_id") and not student:
                continue
            lesson["student_name"] = (
                student["display_name"] if student else lesson.get("student_id", "")
            )
            lesson["filename"] = path.name
            lesson["practice_tasks"] = lesson.get("approved_practice", [])
            lessons.append(lesson)
    return sorted(
        lessons,
        key=lambda item: (item.get("lesson_date", ""), item.get("saved_at", "")),
        reverse=True,
    )


def load_student_lessons(account_id: str, teacher_id: str) -> list[dict]:
    """Load only lesson summaries and approved tasks tied to this student account."""
    lesson_dir = DATA_DIR / "lessons"
    lessons: list[dict] = []
    if lesson_dir.exists():
        for path in lesson_dir.glob("*.json"):
            try:
                lesson = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if lesson.get("account_id") != account_id or lesson.get("teacher_id") != teacher_id:
                continue
            lessons.append(
                {
                    "lesson_date": lesson.get("lesson_date", ""),
                    "lesson_summary": lesson.get("lesson_summary", ""),
                    "practice_tasks": lesson.get("approved_practice", []),
                }
            )
    return sorted(lessons, key=lambda item: item.get("lesson_date", ""), reverse=True)


def get_teacher_lesson(teacher_id: str, filename: str) -> tuple[Path, dict]:
    if Path(filename).name != filename or not filename.endswith(".json"):
        abort(404)
    path = DATA_DIR / "lessons" / filename
    try:
        lesson = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        abort(404)
    except (OSError, json.JSONDecodeError):
        abort(404)
    if lesson.get("teacher_id") != teacher_id:
        abort(404)
    student = auth_store.get_student(teacher_id, lesson.get("account_id", ""))
    if not student:
        abort(404)
    lesson["student_name"] = student["display_name"]
    lesson["filename"] = path.name
    lesson["practice_tasks"] = lesson.get("approved_practice", [])
    lesson["teacher_tasks"] = lesson.get("teacher_tasks", lesson.get("teacher_reminders", []))
    return path, lesson


def load_teacher_tasks(teacher_id: str) -> list[dict[str, str | int | bool]]:
    lesson_dir = DATA_DIR / "lessons"
    tasks: list[dict[str, str | int | bool]] = []
    if lesson_dir.exists():
        for path in lesson_dir.glob("*.json"):
            try:
                lesson = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if lesson.get("teacher_id") != teacher_id:
                continue
            if lesson.get("account_id") and not auth_store.get_student(
                teacher_id, lesson.get("account_id", "")
            ):
                continue
            saved_tasks = lesson.get("teacher_tasks", lesson.get("teacher_reminders", []))
            completed = {
                index
                for index in lesson.get("completed_teacher_tasks", [])
                if isinstance(index, int) and not isinstance(index, bool)
            }
            for index, task in enumerate(saved_tasks):
                tasks.append(
                    {
                        "student_id": lesson.get("student_id", ""),
                        "lesson_date": lesson.get("lesson_date", ""),
                        "task": task,
                        "lesson_file": path.name,
                        "task_index": index,
                        "completed": index in completed,
                    }
                )
    return sorted(tasks, key=lambda item: str(item["lesson_date"]), reverse=True)


def load_practice_logs(account_id: str) -> list[dict]:
    log_dir = DATA_DIR / "practice_logs"
    logs: list[dict] = []
    if log_dir.exists():
        for path in log_dir.glob("*.json"):
            try:
                log = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if log.get("account_id") == account_id:
                logs.append(log)
    return sorted(
        logs,
        key=lambda log: (log.get("practice_date", ""), log.get("saved_at", "")),
        reverse=True,
    )


@app.get("/")
def home():
    if g.user["role"] == "student":
        return render_template("student_home.html")
    return render_template("index.html", students=auth_store.list_students(g.user["id"]))


@app.get("/teacher-tasks")
@teacher_required
def teacher_tasks_page():
    return render_template("teacher_tasks.html", tasks=load_teacher_tasks(g.user["id"]))


@app.get("/lessons")
@teacher_required
def teacher_lessons_page():
    students = auth_store.list_students(g.user["id"])
    selected_student_id = request.args.get("student_id", "")
    if selected_student_id not in {student["id"] for student in students}:
        selected_student_id = ""
    lessons = load_teacher_lessons(g.user["id"])
    if selected_student_id:
        lessons = [lesson for lesson in lessons if lesson.get("account_id") == selected_student_id]
    return render_template(
        "lessons.html",
        lessons=lessons,
        students=students,
        selected_student_id=selected_student_id,
        deleted=request.args.get("deleted") == "1",
    )


@app.get("/my-lessons")
@student_required
def student_lessons_page():
    return render_template(
        "student_lessons.html",
        lessons=load_student_lessons(g.user["id"], g.user["teacher_id"]),
    )


@app.route("/lessons/<filename>/edit", methods=["GET", "POST"])
@teacher_required
def edit_teacher_lesson(filename: str):
    lesson_path, lesson = get_teacher_lesson(g.user["id"], filename)
    if request.method == "GET":
        return render_template("edit_lesson.html", lesson=lesson)

    lesson_date = parse_date(request.form.get("lesson_date", "").strip())
    if lesson_date is None:
        return render_template(
            "edit_lesson.html", lesson=lesson, error="Sisesta kuupäev kujul YYYY-MM-DD."
        ), 400

    lesson["lesson_date"] = lesson_date.isoformat()
    lesson["lesson_note"] = request.form.get("lesson_note", "").strip()
    lesson["lesson_summary"] = request.form.get("lesson_summary", "").strip()

    old_practice = lesson.get("approved_practice", [])
    practice_tasks = []
    for index, task in enumerate(old_practice):
        if request.form.get(f"remove_practice_{index}") == "on":
            continue
        title = request.form.get(f"practice_title_{index}", task.get("title", "")).strip()
        instructions = request.form.get(
            f"practice_instructions_{index}", task.get("instructions", "")
        ).strip()
        if title and instructions:
            practice_tasks.append({**task, "title": title, "instructions": instructions})

    new_title = request.form.get("new_practice_title", "").strip()
    new_instructions = request.form.get("new_practice_instructions", "").strip()
    if new_title and new_instructions:
        practice_tasks.append(
            {
                "title": new_title,
                "instructions": new_instructions,
                "basis": "explicit",
                "source_activity": "Õpetaja lisatud",
            }
        )
    elif new_title or new_instructions:
        return render_template(
            "edit_lesson.html",
            lesson=lesson,
            error="Uue kodutöö lisamiseks täida nii pealkiri kui ka juhis.",
        ), 400
    lesson["approved_practice"] = practice_tasks

    old_teacher_tasks = lesson.get("teacher_tasks", [])
    teacher_tasks = []
    completed_old = set(lesson.get("completed_teacher_tasks", []))
    completed_new = []
    for index, task in enumerate(old_teacher_tasks):
        if request.form.get(f"remove_teacher_task_{index}") == "on":
            continue
        value = request.form.get(f"teacher_task_{index}", task).strip()
        if value:
            if index in completed_old:
                completed_new.append(len(teacher_tasks))
            teacher_tasks.append(value)
    new_teacher_task = request.form.get("new_teacher_task", "").strip()
    if new_teacher_task:
        teacher_tasks.append(new_teacher_task)
    lesson["teacher_tasks"] = teacher_tasks
    lesson["completed_teacher_tasks"] = completed_new
    lesson["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        write_private_json(lesson_path, lesson)
    except OSError as exc:
        return f"Tunni salvestamine ebaõnnestus: {exc}", 500
    return redirect(url_for("teacher_lessons_page"))


@app.get("/lessons/<filename>/delete")
@teacher_required
def confirm_delete_teacher_lesson(filename: str):
    _lesson_path, lesson = get_teacher_lesson(g.user["id"], filename)
    return render_template("confirm_delete_lesson.html", lesson=lesson)


@app.post("/lessons/<filename>/delete")
@teacher_required
def delete_teacher_lesson(filename: str):
    lesson_path, _lesson = get_teacher_lesson(g.user["id"], filename)
    try:
        lesson_path.unlink()
    except OSError:
        return "Tunni kustutamine ebaõnnestus.", 500
    return redirect(url_for("teacher_lessons_page", deleted="1"))


@app.post("/teacher-tasks/status")
@teacher_required
def update_teacher_task_status():
    filename = request.form.get("lesson_file", "")
    try:
        task_index = int(request.form.get("task_index", ""))
    except ValueError:
        return "Ülesande viide ei olnud loetav.", 400
    if not filename or Path(filename).name != filename or not filename.endswith(".json"):
        return "Ülesande viide ei olnud loetav.", 400
    lesson_path, lesson = get_teacher_lesson(g.user["id"], filename)

    teacher_tasks = lesson.get("teacher_tasks", lesson.get("teacher_reminders", []))
    if task_index < 0 or task_index >= len(teacher_tasks):
        return "Õpetaja ülesannet ei leitud.", 404
    completed = {
        index
        for index in lesson.get("completed_teacher_tasks", [])
        if isinstance(index, int) and not isinstance(index, bool)
    }
    if task_index in completed:
        completed.discard(task_index)
    else:
        completed.add(task_index)
    lesson["completed_teacher_tasks"] = sorted(completed)
    try:
        write_private_json(lesson_path, lesson)
    except OSError as exc:
        return f"Ülesande oleku salvestamine ebaõnnestus: {exc}", 500
    return redirect(url_for("teacher_tasks_page"))


@app.get("/practice-history")
def practice_history_page():
    if g.user["role"] == "student":
        logs = load_practice_logs(g.user["id"])
        return render_template(
            "practice_history.html", student_id=g.user["display_name"], logs=logs, students=[]
        )
    student_id = request.args.get("student_id", "").strip()
    students = auth_store.list_students(g.user["id"])
    selected = next((student for student in students if student["id"] == student_id), None)
    logs = load_practice_logs(selected["id"]) if selected else []
    return render_template(
        "practice_history.html",
        student_id=student_id,
        selected_student=selected,
        students=students,
        logs=logs,
    )


@app.get("/lesson")
@teacher_required
def lesson_form():
    return render_template(
        "lesson.html",
        student_id="",
        students=auth_store.list_students(g.user["id"]),
        lesson_date=date.today().isoformat(),
        note="",
        error=None,
    )


@app.post("/lesson/draft")
@teacher_required
def create_lesson_draft():
    student_id = request.form.get("student_id", "").strip()
    student = auth_store.get_student(g.user["id"], student_id)
    lesson_date = request.form.get("lesson_date", "").strip()
    note = request.form.get("note", "").strip()
    parsed_date = parse_date(lesson_date)
    error = None
    if not student:
        error = "Vali enda kontoga seotud õpilane."
    elif not parsed_date:
        error = "Sisesta kuupäev kujul YYYY-MM-DD."
    elif not note:
        error = "Lisa tunni kirjeldus."
    elif student and contains_student_data(note, student["display_name"], student["username"]):
        error = (
            "Tunnikirjeldus võib sisaldada õpilase isikuandmeid. Eemalda nimi ja muud "
            "tuvastavad või isiklikud üksikasjad; seda teksti AI-le ei saadetud."
        )
    elif not os.getenv("OPENAI_API_KEY"):
        error = "OPENAI_API_KEY puudub. Lisa võti projekti .env-faili."

    if error:
        return render_template(
            "lesson.html", student_id=student_id,
            students=auth_store.list_students(g.user["id"]),
            lesson_date=lesson_date, note=note, error=error
        ), 400

    try:
        draft = create_draft(
            OpenAI(), note,
            usage_callback=lambda model, input_tokens, output_tokens: auth_store.record_api_usage(
                g.user["id"], model, input_tokens, output_tokens
            ),
        )
    except (OpenAIError, RuntimeError) as exc:
        return render_template(
            "lesson.html",
            student_id=student_id,
            students=auth_store.list_students(g.user["id"]),
            lesson_date=lesson_date,
            note=note,
            error=f"Mustandi loomine ebaõnnestus: {exc}",
        ), 502

    return render_template(
        "review_lesson.html",
        student_id=student_id,
        student_name=student["display_name"],
        lesson_date=lesson_date,
        note=note,
        draft=draft,
    )


@app.post("/lesson/save")
@teacher_required
def save_reviewed_lesson():
    student_id = request.form.get("student_id", "").strip()
    student = auth_store.get_student(g.user["id"], student_id)
    lesson_date_value = request.form.get("lesson_date", "").strip()
    parsed_date = parse_date(lesson_date_value)
    note = request.form.get("note", "")
    try:
        draft = LessonDraft.model_validate_json(request.form.get("draft_json", ""))
    except ValidationError:
        return "Tunni mustand ei olnud loetav. Palun loo see uuesti.", 400

    if not student or parsed_date is None:
        return "Vali enda kontoga seotud õpilane ja tunni kuupäev.", 400

    approved_practice: list[PracticeSuggestion] = []
    for index, task in enumerate(draft.practice_suggestions):
        if request.form.get(f"approve_{index}") == "on":
            approved_practice.append(
                task.model_copy(
                    update={
                        "title": request.form.get(f"title_{index}", task.title).strip()
                        or task.title,
                        "instructions": request.form.get(
                            f"instructions_{index}", task.instructions
                        ).strip()
                        or task.instructions,
                    }
                )
            )

    teacher_tasks = [
        request.form.get(f"teacher_task_text_{index}", task).strip()
        for index, task in enumerate(draft.teacher_tasks)
        if request.form.get(f"teacher_task_{index}") == "on"
        and request.form.get(f"teacher_task_text_{index}", task).strip()
    ]

    lesson_summary = request.form.get("lesson_summary", draft.lesson_summary).strip()
    try:
        save_lesson_record(
            student["display_name"],
            student["id"],
            g.user["id"],
            parsed_date,
            note,
            lesson_summary,
            approved_practice,
            teacher_tasks,
            draft.questions_for_teacher,
        )
    except OSError as exc:
        return f"Tunni salvestamine ebaõnnestus: {exc}", 500

    return render_template("saved.html")


@app.route("/practice", methods=["GET", "POST"])
@student_required
def practice_form():
    if request.method == "POST" and request.form.get("action") == "load":
        return redirect(url_for("practice_form"))

    if request.method == "POST" and request.form.get("action") == "save":
        student = g.user
        student_id = student["display_name"]
        practice_date_value = request.form.get("practice_date", "").strip()
        parsed_date = parse_date(practice_date_value)
        additional = request.form.get("additional_activities", "").strip()
        try:
            duration = int(request.form.get("duration_minutes", ""))
        except ValueError:
            duration = 0

        lesson_date, tasks = load_latest_assignments(student_id, account_id=student["id"])
        indices = request.form.getlist("task_indices")
        selected: list[dict[str, str]] = []
        try:
            selected_indices = list(dict.fromkeys(int(value) for value in indices))
        except ValueError:
            selected_indices = []
        if any(index < 0 or index >= len(tasks) for index in selected_indices):
            selected_indices = []
        selected = [tasks[index] for index in selected_indices]

        if parsed_date is None or duration <= 0:
            error = "Kontrolli kuupäeva ja harjutamise kestust."
        elif not selected and not additional:
            error = "Vali vähemalt üks ülesanne või kirjelda muud harjutamist."
        else:
            now = datetime.now().astimezone()
            log_dir = DATA_DIR / "practice_logs"
            try:
                log_dir.mkdir(parents=True, exist_ok=True)
                filename = f"{parsed_date.isoformat()}-{now.strftime('%H%M%S-%f')}.json"
                path = log_dir / filename
                record = {
                    "student_id": student_id,
                    "account_id": student["id"],
                    "teacher_id": student["teacher_id"],
                    "practice_date": parsed_date.isoformat(),
                    "duration_minutes": duration,
                    "assigned_tasks": selected,
                    "additional_activities": additional,
                    "reflection": request.form.get("reflection", "").strip(),
                    "saved_at": now.isoformat(timespec="seconds"),
                }
                write_private_json(path, record)
            except OSError as exc:
                return f"Harjutamise salvestamine ebaõnnestus: {exc}", 500
            return render_template(
                "saved.html",
            )

        return render_template(
            "practice.html",
            student_id=student_id,
            today=date.today().isoformat(),
            lesson_date=lesson_date,
            tasks=tasks,
            duration=request.form.get("duration_minutes", ""),
            practice_date=practice_date_value,
            additional_activities=additional,
            reflection=request.form.get("reflection", ""),
            error=error,
        ), 400

    student_id = g.user["display_name"]
    lesson_date, tasks = load_latest_assignments(student_id, account_id=g.user["id"])
    return render_template(
        "practice.html",
        student_id=student_id,
        today=date.today().isoformat(),
        lesson_date=lesson_date,
        tasks=tasks,
        duration="",
        practice_date=date.today().isoformat(),
        additional_activities="",
        reflection="",
        error=None,
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")), debug=False)
