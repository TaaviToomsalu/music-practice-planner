"""Create the initial teacher account without placing its password in shell history."""

from __future__ import annotations

import getpass
import sqlite3
import sys

from auth_store import create_teacher, init_db, reset_password


def main() -> int:
    args = sys.argv[1:]
    is_create = args == ["create-teacher"]
    reset_username = args[1] if len(args) == 2 and args[0] == "reset-password" else None
    if not is_create and not reset_username:
        print("Usage: python manage_accounts.py create-teacher")
        print("       python manage_accounts.py reset-password USERNAME")
        return 2
    init_db()
    username = reset_username or input("Teacher username (3–32 chars): ").strip()
    display_name = "" if reset_username else input("Teacher display name: ").strip()
    password = getpass.getpass("Password (at least 10 chars): ")
    confirm = getpass.getpass("Repeat password: ")
    if password != confirm:
        print("Passwords did not match.")
        return 1
    try:
        if reset_username:
            if not reset_password(username, password):
                print("No account found with that username.")
                return 1
        else:
            create_teacher(username, display_name, password)
    except ValueError as exc:
        print(exc)
        return 1
    except sqlite3.IntegrityError:
        print("That username already exists.")
        return 1
    print("Password reset." if reset_username else "Teacher account created.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
