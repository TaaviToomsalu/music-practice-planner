"""Turn one teacher's lesson note into a reviewable lesson/homework draft."""

from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from openai import OpenAI, OpenAIError
from pydantic import BaseModel, Field


class PracticeSuggestion(BaseModel):
    title: str = Field(
        description=(
            "A very short label for one homework card. Group related theory under its "
            "key or scale title, e.g. 'C duur'; never use a separate title for each chord "
            "or inversion that belongs to that key. Keep playing details out of the title."
        )
    )
    instructions: str = Field(
        description=(
            "A concise student-facing instruction that combines related theory items. "
            "Put any method, hands, or octave details here."
        )
    )
    basis: Literal["explicit", "suggested"] = Field(
        description=(
            "Use explicit when the teacher clearly assigned the task; use suggested "
            "when it is a proposal based on an activity from the lesson."
        )
    )
    source_activity: str = Field(
        description="The phrase or activity in the teacher's note this task comes from."
    )


class LessonDraft(BaseModel):
    lesson_summary: str = Field(
        description="A factual, concise summary of what happened in the lesson."
    )
    practice_suggestions: list[PracticeSuggestion] = Field(
        description="Teacher-reviewable practice tasks for the student."
    )
    teacher_tasks: list[str] = Field(
        description=(
            "Concrete follow-up tasks assigned to the teacher, separate from student practice."
        )
    )
    questions_for_teacher: list[str] = Field(
        description="Short questions when the note does not make an assignment clear."
    )


INSTRUCTIONS = """You help a music teacher turn lesson notes into a clear draft.
Write all content in Estonian.
Never include a student's name, contact detail, or other identifying or sensitive
personal information in generated content. If such information is present in the input
despite the local preflight check, omit it and ask the teacher to rewrite the note
without personal details.

Keep these sections distinct:
- lesson_summary: only describe what the teacher says happened in the lesson.
- practice_suggestions: include student practice based on practical activities in
  the note, such as a named worksheet or piece. Also make optional homework for clearly
  taught music theory, but group related theory into one card instead of making a card
  for every element. Use the governing key or scale as the title when one is named.
  Chords, triads, inversions, key signatures, and note names that belong to that key
  all go into that same card's instruction. Create at most one theory card per named
  key/scale; do not make separate cards for its chords, inversions, accidentals, or
  notes. If no key/scale is named, group the related theory points into one card with
  a concise umbrella title. Do not make a theory card for a concept only mentioned
  in passing.
- Examples of the grouping rule:
  * "Learned C major in two octaves with one hand; also learned triads and inversions
    separately with both hands in two octaves" becomes one suggested card titled
    "C duur", with an instruction combining all three activities and their stated
    hand/octave details. Do not create separate "Kolmkõlad" or "Pöörded" cards.
  * "Learned G major, the first sharp, and the F-sharp note" becomes one suggested
    card titled "G duur" with the instruction "Mängi G-duuri." Do not create separate
    cards for the sharp or F-sharp note.
- Keep titles short: use only the key/scale, worksheet, or piece name. Put playing
  method and details such as hands or octaves in instructions, never in the title.
  Include a specific hand or octave count only when the teacher's note provides it;
  do not invent those details. If the note provides no method or detail for a theory
  card, use "Korda tunnis õpitut." so the teacher can add their own instruction.
- teacher_tasks: include concrete actions explicitly assigned to the teacher, such as
  choosing a piece for the next lesson. These are teacher to-dos and must never appear
  as student practice suggestions.
- questions_for_teacher: ask when it is unclear what a task refers to or who owns a
  follow-up task. If an action clearly belongs to the teacher, put it in teacher_tasks
  and leave it out of student practice suggestions.

For example, "the teacher should choose a piece for next lesson" belongs in
teacher_tasks, not practice_suggestions. A clearly taught theory topic is part of its
grouped theory card and is marked suggested unless the teacher explicitly assigned it.
Explicitly assigned worksheet or piece practice is marked explicit.

Do not invent practice duration, frequency, repertoire, fingering, tempo, octave
count, hand arrangement, or pedagogical advice. Preserve the teacher's terminology
and keep student instructions short and natural in Estonian. Use correct Estonian case forms; for example, write
"Harjuta C-duuri kahes oktavis eraldi kätega" rather than "Harjuta C-duuri kahe
oktaviga eraldi kätega".
The teacher reviews the generated draft before saving it to their private records."""


def read_lesson_note() -> str:
    print("Paste or write the lesson note. Finish with an empty line:\n")
    lines: list[str] = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if not line:
            break
        lines.append(line)
    return "\n".join(lines).strip()


def create_draft(client: OpenAI, lesson_note: str, usage_callback=None) -> LessonDraft:
    response = client.responses.parse(
        model=os.getenv("OPENAI_MODEL", "gpt-5.4-mini"),
        instructions=INSTRUCTIONS,
        input=lesson_note,
        text_format=LessonDraft,
        store=False,
    )
    if response.output_parsed is None:
        raise RuntimeError("The model returned no structured lesson draft.")
    if usage_callback and response.usage:
        usage_callback(
            getattr(response, "model", None) or os.getenv("OPENAI_MODEL", "unknown"),
            getattr(response.usage, "input_tokens", 0),
            getattr(response.usage, "output_tokens", 0),
        )
    return response.output_parsed


def print_draft(draft: LessonDraft) -> None:
    print("\n=== Lesson record ===")
    print(draft.lesson_summary or "No lesson summary returned.")

    print("\n=== Suggested practice (review before assigning) ===")
    if draft.practice_suggestions:
        for index, task in enumerate(draft.practice_suggestions, start=1):
            label = "Explicitly assigned" if task.basis == "explicit" else "Suggested"
            print(f"{index}. {task.title} [{label}]")
            print(f"   {task.instructions}")
            print(f"   Based on: {task.source_activity}")
    else:
        print("No practice tasks suggested.")

    print("\n=== Teacher tasks ===")
    if draft.teacher_tasks:
        for task in draft.teacher_tasks:
            print(f"- {task}")
    else:
        print("None.")

    print("\n=== Questions for teacher ===")
    if draft.questions_for_teacher:
        for question in draft.questions_for_teacher:
            print(f"- {question}")
    else:
        print("None.")

    print("\nReview the practice suggestions below. Nothing is saved until you choose to save.")


def review_practice_suggestions(
    suggestions: list[PracticeSuggestion],
) -> list[PracticeSuggestion]:
    approved: list[PracticeSuggestion] = []
    if not suggestions:
        return approved

    print("\nReview each practice task: [j] accept, [e] edit, [n] skip. Enter accepts.")
    for index, task in enumerate(suggestions, start=1):
        print(f"\n{index}. {task.title}\n   {task.instructions}")
        choice = input("Choice [j/e/n]: ").strip().lower()
        if choice in {"", "j", "jah", "y", "yes"}:
            approved.append(task)
        elif choice in {"e", "edit", "muuda"}:
            title = input(f"Title [{task.title}]: ").strip() or task.title
            instructions = input(f"Instructions [{task.instructions}]: ").strip() or task.instructions
            approved.append(
                task.model_copy(update={"title": title, "instructions": instructions})
            )
        else:
            print("Skipped.")
    return approved


def ask_lesson_date() -> date:
    today = date.today()
    while True:
        value = input(f"Lesson date (YYYY-MM-DD) [{today.isoformat()}]: ").strip()
        if not value:
            return today
        try:
            return date.fromisoformat(value)
        except ValueError:
            print("Please enter the date as YYYY-MM-DD, for example 2026-11-28.")


def save_lesson(
    student_id: str,
    lesson_date: date,
    lesson_note: str,
    draft: LessonDraft,
    approved_practice: list[PracticeSuggestion],
) -> Path:
    now = datetime.now().astimezone()
    lesson_dir = Path(__file__).parent / "data" / "lessons"
    lesson_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{lesson_date.isoformat()}-{now.strftime('%H%M%S-%f')}.json"
    path = lesson_dir / filename
    record = {
        "student_id": student_id,
        "lesson_date": lesson_date.isoformat(),
        "saved_at": now.isoformat(timespec="seconds"),
        "lesson_note": lesson_note,
        "lesson_summary": draft.lesson_summary,
        "approved_practice": [task.model_dump() for task in approved_practice],
        "teacher_tasks": draft.teacher_tasks,
        "questions_for_teacher": draft.questions_for_teacher,
    }
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def main() -> int:
    load_dotenv()
    if not os.getenv("OPENAI_API_KEY"):
        print("OPENAI_API_KEY is missing. Add it to your local .env file.", file=sys.stderr)
        return 1

    lesson_note = read_lesson_note()
    if not lesson_note:
        print("No lesson note entered. Nothing to generate.", file=sys.stderr)
        return 1

    try:
        draft = create_draft(OpenAI(), lesson_note)
    except OpenAIError as error:
        print(f"OpenAI request failed: {error}", file=sys.stderr)
        return 1
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 1

    print_draft(draft)

    approved_practice = review_practice_suggestions(draft.practice_suggestions)
    if input("\nSave this lesson on this computer? [j/N]: ").strip().lower() not in {
        "j", "jah", "y", "yes"
    }:
        print("Nothing saved.")
        return 0

    student_id = input("Student first name or label (e.g. Mari): ").strip()
    while not student_id:
        student_id = input("Please enter a student first name or label: ").strip()
    lesson_date = ask_lesson_date()
    try:
        saved_path = save_lesson(
            student_id, lesson_date, lesson_note, draft, approved_practice
        )
    except OSError as error:
        print(f"Could not save lesson: {error}", file=sys.stderr)
        return 1
    print(f"Lesson saved locally: {saved_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
