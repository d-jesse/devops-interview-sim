"""Sending the few emails this site sends (password resets).

Off unless an SMTP server is configured: with SMTP_HOST or SMTP_FROM
empty nothing is sent and the features that need email are not offered.
"""

import logging
import smtplib
from email.message import EmailMessage

from app.config import settings

logger = logging.getLogger("devops-interview-sim")


def enabled() -> bool:
    return bool(settings.smtp_host and settings.smtp_from)


def send(to: str, subject: str, body: str) -> None:
    """Send one plain-text message. Blocking: call it from a thread.
    Failures are logged, never raised: whether an email went out must
    not change what the person who triggered it is told."""
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    try:
        if settings.smtp_port == 465:
            server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=20)
        else:
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
            server.starttls()
        with server:
            if settings.smtp_username:
                server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        # Not the address: logs should not collect who asked for a reset.
        logger.error("Could not send email (%s): %s", subject, type(exc).__name__)
