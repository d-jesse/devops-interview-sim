import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import HTTPException, Request

from app.config import settings
from app.db import get_connection


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), password_hash.encode())
    except ValueError:
        return False


# Compared against when the email is unknown, so a login attempt costs the
# same bcrypt work whether or not the account exists.
_DUMMY_HASH = bcrypt.hashpw(b"no-such-account", bcrypt.gensalt()).decode()


def check_login(password: str, password_hash: str | None) -> bool:
    """verify_password that takes equally long for an account that does
    not exist or has no password (Google-only)."""
    if not password_hash:
        verify_password(password, _DUMMY_HASH)
        return False
    return verify_password(password, password_hash)


def session_key(token: str) -> str:
    """What is stored for a session: a hash of the cookie value, never
    the value itself. A copy of the database (a backup, say) therefore
    holds nothing that can be replayed as a login."""
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    expires_at = (datetime.now(timezone.utc) + timedelta(days=settings.session_ttl_days)).isoformat()
    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO sessions (token, user_id, expires_at) VALUES (?, ?, ?)",
            (session_key(token), user_id, expires_at),
        )
        conn.commit()
    finally:
        conn.close()
    return token


def destroy_session(token: str) -> None:
    conn = get_connection()
    try:
        conn.execute("DELETE FROM sessions WHERE token = ?", (session_key(token),))
        conn.commit()
    finally:
        conn.close()


def destroy_user_sessions(user_id: int) -> None:
    conn = get_connection()
    try:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()


def purge_expired_sessions() -> None:
    conn = get_connection()
    try:
        conn.execute(
            "DELETE FROM sessions WHERE expires_at <= ?", (datetime.now(timezone.utc).isoformat(),)
        )
        conn.commit()
    finally:
        conn.close()


def get_user_by_session(token: str | None) -> dict | None:
    if not token:
        return None
    conn = get_connection()
    try:
        row = conn.execute(
            """SELECT u.id, u.email, u.name, u.is_admin, u.password_hash IS NOT NULL AS has_password
               FROM sessions s JOIN users u ON u.id = s.user_id
               WHERE s.token = ? AND s.expires_at > ?""",
            (session_key(token), datetime.now(timezone.utc).isoformat()),
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def current_user(request: Request) -> dict | None:
    token = request.cookies.get(settings.session_cookie_name)
    return get_user_by_session(token)


def require_user(request: Request) -> dict:
    user = current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Not signed in")
    return user


def require_admin(request: Request) -> dict:
    # 404 rather than 401/403, with the same body as any unknown path, so
    # a non-admin can't tell an admin route from one that doesn't exist.
    user = current_user(request)
    if not user or not user["is_admin"]:
        raise HTTPException(status_code=404, detail="Not Found")
    return user
