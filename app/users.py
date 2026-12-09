from app.auth import hash_password
from app.config import settings
from app.db import get_connection


def get_user_by_id(user_id: int) -> dict | None:
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def get_user_by_email(email: str) -> dict | None:
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email.lower(),)).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def get_user_by_google_sub(sub: str) -> dict | None:
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM users WHERE google_sub = ?", (sub,)).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def create_user(
    email: str,
    name: str,
    password_hash: str | None = None,
    google_sub: str | None = None,
    is_admin: bool = False,
) -> dict:
    conn = get_connection()
    try:
        cur = conn.execute(
            "INSERT INTO users (email, name, password_hash, google_sub, is_admin) VALUES (?, ?, ?, ?, ?)",
            (email.lower(), name, password_hash, google_sub, int(is_admin)),
        )
        conn.commit()
        user_id = cur.lastrowid
    finally:
        conn.close()
    return get_user_by_id(user_id)


def link_google_account(user_id: int, google_sub: str) -> None:
    """Attach a Google identity to an existing account and make Google
    the only way in.

    Registration does not verify email addresses, so the existing
    password may have been set by someone else who registered this
    address first, hoping its real owner would later sign in with Google
    and share the account with them. Dropping the password and every
    open session at the moment of linking closes that door."""
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE users SET google_sub = ?, password_hash = NULL WHERE id = ?", (google_sub, user_id)
        )
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()


def seed_admin() -> None:
    """Keep a single fixed admin account in sync with ADMIN_EMAIL / ADMIN_PASSWORD."""
    existing = get_user_by_email(settings.admin_email)
    password_hash = hash_password(settings.admin_password)
    if existing:
        conn = get_connection()
        try:
            conn.execute(
                "UPDATE users SET password_hash = ?, is_admin = 1 WHERE id = ?",
                (password_hash, existing["id"]),
            )
            conn.commit()
        finally:
            conn.close()
    else:
        create_user(settings.admin_email, "Admin", password_hash=password_hash, is_admin=True)


def delete_user(user_id: int) -> None:
    """Remove the account and, through ON DELETE CASCADE, its sessions,
    saved interviews and any interview still in progress."""
    conn = get_connection()
    try:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()


def set_password(user_id: int, password_hash: str, keep_session_key: str | None = None) -> None:
    """Change the password and sign out every other session, so a
    password change actually locks out whoever else was signed in."""
    conn = get_connection()
    try:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))
        conn.execute(
            "DELETE FROM sessions WHERE user_id = ? AND token != ?", (user_id, keep_session_key or "")
        )
        conn.commit()
    finally:
        conn.close()
