"""Record a student's local music practice session without an API call."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path


def ask_date() -> date:
    today = date.today()
    while True:
        value = input(f"Practice date (YYYY-MM-DD) [{today.isoformat()}]: ").strip()
        if not value:
            return today
        try:
            return date.fromisoformat(value)
        except ValueError:
            print("Please enter the date as YYYY-MM-DD, for example 2026-11-28.")


def ask_duration() -> int:
    while True:
        value = input("How many minutes did you practice? ").strip()
        try:
            minutes = int(value)
        except ValueError:
            print("Enter the duration as a whole number of minutes.")
            continue
        if minutes > 0:
            return minutes
        print("Duration must be at least 1 minute.")


def load_latest_assignments(
    student_id: str, account_id: str | None = None
) -> tuple[str | None, list[dict[str, str]]]:
    lesson_dir = Path(__file__).parent / "data" / "lessons"
    matching_lessons: list[dict] = []
    if lesson_dir.exists():
        for path in lesson_dir.glob("*.json"):
            try:
                lesson = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if (
                lesson.get("account_id") == account_id
                if account_id is not None
                else lesson.get("student_id") == student_id
            ):
                matching_lessons.append(lesson)

    if not matching_lessons:
        return None, []

    latest = max(
        matching_lessons,
        key=lambda lesson: (lesson.get("lesson_date", ""), lesson.get("saved_at", "")),
    )
    return latest.get("lesson_date"), latest.get("approved_practice", [])


def select_assigned_tasks(tasks: list[dict[str, str]]) -> list[dict[str, str]]:
    if not tasks:
        print("No saved practice assignments found for this student yet.")
        return []

    print("\nPractice assignments from the latest saved lesson:")
    for index, task in enumerate(tasks, start=1):
        print(f"{index}. {task.get('title', 'Practice task')}: {task.get('instructions', '')}")

    while True:
        value = input("Enter the numbers you practiced (e.g. 1,3; Enter for none): ").strip()
        if not value:
            return []
        try:
            indices = [int(part.strip()) for part in value.split(",")]
        except ValueError:
            print("Enter task numbers separated by commas, for example 1,3.")
            continue
        if any(index < 1 or index > len(tasks) for index in indices):
            print(f"Choose numbers from 1 to {len(tasks)}.")
            continue
        return [tasks[index - 1] for index in dict.fromkeys(indices)]


def main() -> int:
    student_id = input("Student first name or label (e.g. Mari): ").strip()
    while not student_id:
        student_id = input("Please enter a student first name or label: ").strip()

    practice_date = ask_date()
    duration_minutes = ask_duration()
    latest_lesson_date, assigned_tasks = load_latest_assignments(student_id)
    if latest_lesson_date:
        print(f"Assignments are from the lesson on {latest_lesson_date}.")
    selected_tasks = select_assigned_tasks(assigned_tasks)
    additional_activities = input("Anything else you practiced? (optional): ").strip()
    if not selected_tasks and not additional_activities:
        print("No practice activities entered. Nothing saved.")
        return 1
    reflection = input("How did it feel? (optional): ").strip()

    now = datetime.now().astimezone()
    log_dir = Path(__file__).parent / "data" / "practice_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{practice_date.isoformat()}-{now.strftime('%H%M%S-%f')}.json"
    path = log_dir / filename
    record = {
        "student_id": student_id,
        "practice_date": practice_date.isoformat(),
        "duration_minutes": duration_minutes,
        "assigned_tasks": selected_tasks,
        "additional_activities": additional_activities,
        "reflection": reflection,
        "saved_at": now.isoformat(timespec="seconds"),
    }
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Practice log saved locally: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
