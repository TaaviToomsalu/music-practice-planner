# Muusikaharjutuste planeerija

An Estonian-first web app that helps private music teachers turn lesson notes into clear lesson summaries and useful home-practice tasks. Teachers review and edit every AI suggestion before it is saved; students can then see their assignments and keep a simple practice log.

**Live beta:** [harjutamine.taavitoomsalu.com](https://harjutamine.taavitoomsalu.com)

## How it works

1. A teacher writes a free-form lesson note.
2. The app creates a draft summary, suggested practice cards, and separate teacher follow-ups.
3. The teacher reviews, edits, accepts, or removes suggestions before saving.
4. The student opens the approved lesson and records what they practised, for how long, and an optional reflection.

## Features

### For teachers

- Create lesson summaries and homework drafts from free-form notes.
- Keep student practice tasks separate from private teacher reminders and questions.
- Group related theory practice under a key or scale rather than creating a card for every element.
- Review, edit, and browse saved lessons; filter the lesson list by student.
- View students' practice history and mark teacher follow-ups complete.
- Invite students with a one-time link or QR code, with manual code entry as a fallback.
- Review new teacher account requests before granting access.
- View monthly AI request and token totals by teacher and model.

### For students

- Create an account with a teacher's one-time invite link, QR code, or code.
- View teacher-approved lesson summaries and assignments.
- Record practice duration, activities, and an optional reflection.
- Review personal practice history.

The app is a responsive Progressive Web App (PWA) that can be added to a phone's home screen. It does not currently provide offline access to student data or a native App Store / Google Play app.

## AI and data

The app sends the teacher's lesson note to the OpenAI API to create the draft. Student account IDs and the teacher's student label are not included in that request. A local preflight check blocks common direct identifiers and sensitive-data terms before the request, but it is a heuristic and cannot catch every name or indirect identifying detail. Teachers should keep identifying details out of lesson notes.

The app does not connect to Stuudium. Accounts are stored in SQLite; lesson and practice records are private JSON files in `data/`. The web app scopes student access to their own account. The production container stores persistent data on the host and serves the app over HTTPS.

## Run locally

Requirements: Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Add an OpenAI API key to `.env`, then create the first teacher account:

```bash
python manage_accounts.py create-teacher
```

Run the web app:

```bash
python web_app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000). Keep the terminal running while you use the app.

To use email notifications for new teacher requests, configure the optional `MAIL_*` and `ADMIN_NOTIFICATION_EMAIL` variables shown in `.env.example`. For production, set a unique `SECRET_KEY` and `APP_ENV=production`; never use a real API key or production secret in a public commit.

## Tests

Run the test suite with:

```bash
python -m unittest discover -s tests
```

## Production deployment

The production setup uses Docker Compose and Nginx. See [`deploy/README.md`](deploy/README.md) for deployment details. Keep `.env`, `data/`, and account backups out of source control.

## Project status

This is an early beta for private music teachers. The current focus is on validating the lesson workflow with teachers and students before deciding on paid plans or native mobile apps.
