"""Password reset by emailed link.

The link carries a random token. Only its SHA-256 is stored, so a copy
of the database is not a set of working reset links. A token works once
and for half an hour.
"""

import hashlib
import secrets

from app.db import get_connection

TOKEN_MINUTES = 30


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_token(user_id: int) -> str:
    """A new token for this user. Any earlier unused one stops working,
    so only the latest email's link is live."""
    token = secrets.token_urlsafe(32)
    conn = get_connection()
    try:
        conn.execute("DELETE FROM password_resets WHERE user_id = ? OR expires_at < datetime('now')", (user_id,))
        conn.execute(
            "INSERT INTO password_resets (token_hash, user_id, expires_at) VALUES (?, ?, datetime('now', ?))",
            (_digest(token), user_id, f"+{TOKEN_MINUTES} minutes"),
        )
        conn.commit()
    finally:
        conn.close()
    return token


def consume_token(token: str) -> int | None:
    """The user this token belongs to, if it is still good. Using it
    removes it: a reset link works once."""
    conn = get_connection()
    try:
        row = conn.execute(
            "DELETE FROM password_resets WHERE token_hash = ? AND expires_at >= datetime('now') RETURNING user_id",
            (_digest(token),),
        ).fetchone()
        conn.commit()
    finally:
        conn.close()
    return row["user_id"] if row else None
