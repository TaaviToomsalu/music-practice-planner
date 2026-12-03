"""Email notifications for application events."""

from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage


logger = logging.getLogger(__name__)


def notify_new_teacher_request(
    display_name: str,
    username: str,
) -> bool:
    """Email the configured app owner about a pending teacher application."""
    host = os.getenv("MAIL_HOST", "").strip()
    try:
        port = int(os.getenv("MAIL_PORT", "587"))
    except ValueError:
        logger.error("Teacher request email notification has invalid MAIL_PORT.")
        return False
    security = os.getenv("MAIL_SECURITY", "starttls").strip().lower()
    mail_username = os.getenv("MAIL_USERNAME", "").strip()
    mail_password = os.getenv("MAIL_PASSWORD", "")
    sender = os.getenv("MAIL_FROM", "").strip()
    recipient = os.getenv("ADMIN_NOTIFICATION_EMAIL", "").strip()

    if not all((host, sender, recipient)):
        logger.warning("Teacher request email notification is not configured.")
        return False
    if security not in {"starttls", "ssl", "none"}:
        logger.error("Teacher request email notification has invalid MAIL_SECURITY.")
        return False

    try:
        message = EmailMessage()
        message["Subject"] = "Uus õpetajakonto taotlus"
        message["From"] = sender
        message["To"] = recipient
        message.set_content(
            "Rakendusse tuli uus õpetajakonto taotlus.\n\n"
            f"Nimi: {display_name}\n"
            f"Kasutajanimi: {username}\n"
            "Ava admini leht, et vaadata taotleja kontaktandmeid ja märkust:\n"
            "https://harjutamine.taavitoomsalu.com/admin/teacher-requests\n"
        )
        if security == "ssl":
            with smtplib.SMTP_SSL(
                host, port, timeout=8, context=ssl.create_default_context()
            ) as smtp:
                if mail_username:
                    smtp.login(mail_username, mail_password)
                smtp.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=8) as smtp:
                if security == "starttls":
                    smtp.starttls(context=ssl.create_default_context())
                if mail_username:
                    smtp.login(mail_username, mail_password)
                smtp.send_message(message)
    except (OSError, ValueError, smtplib.SMTPException) as exc:
        logger.warning("Teacher request email notification failed: %s", exc)
        return False
    return True
