from app.config import settings


def test_register_sets_session_cookie_and_returns_user(client):
    resp = client.post(
        "/api/auth/register",
        json={"email": "bob@example.com", "password": "correct-horse-battery", "name": "Bob"},
    )
    assert resp.status_code == 200
    assert resp.json()["user"]["email"] == "bob@example.com"
    assert resp.json()["user"]["is_admin"] is False
    assert "dis_session" in resp.cookies


def test_register_rejects_invalid_email(client):
    resp = client.post(
        "/api/auth/register",
        json={"email": "not-an-email", "password": "correct-horse-battery", "name": "Bob"},
    )
    assert resp.status_code == 400


def test_register_rejects_short_password(client):
    resp = client.post(
        "/api/auth/register",
        json={"email": "bob@example.com", "password": "short", "name": "Bob"},
    )
    assert resp.status_code == 400


def test_register_rejects_duplicate_email(client):
    payload = {"email": "bob@example.com", "password": "correct-horse-battery", "name": "Bob"}
    assert client.post("/api/auth/register", json=payload).status_code == 200
    resp = client.post("/api/auth/register", json=payload)
    assert resp.status_code == 409


def test_login_with_wrong_password_fails(client):
    client.post(
        "/api/auth/register",
        json={"email": "bob@example.com", "password": "correct-horse-battery", "name": "Bob"},
    )
    resp = client.post(
        "/api/auth/login", json={"email": "bob@example.com", "password": "wrong-password"}
    )
    assert resp.status_code == 401


def test_login_unknown_email_fails(client):
    resp = client.post(
        "/api/auth/login", json={"email": "nobody@example.com", "password": "whatever123"}
    )
    assert resp.status_code == 401


def test_logout_clears_session(user_client):
    assert user_client.get("/api/auth/me").json()["user"] is not None
    resp = user_client.post("/api/auth/logout")
    assert resp.status_code == 204
    assert user_client.get("/api/auth/me").json()["user"] is None


def test_auth_me_anonymous_returns_null_user(client):
    resp = client.get("/api/auth/me")
    assert resp.status_code == 200
    assert resp.json() == {"user": None}


def test_login_rate_limit_locks_out_after_five_attempts(client):
    for _ in range(5):
        resp = client.post(
            "/api/auth/login", json={"email": "nobody@example.com", "password": "wrong"}
        )
        assert resp.status_code == 401
    resp = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrong"})
    assert resp.status_code == 429


def test_post_login_redirect_target_must_be_a_path_on_this_site():
    from app.main import _safe_next_path

    assert _safe_next_path("/history") == "/history"
    assert _safe_next_path("/app?review=1") == "/app?review=1"
    hostile_values = (
        "//example.com", "/\\example.com", "https://example.com", "example.com", "", None,
        "/\t/example.com", "/\n/example.com", "/\r\n/example.com",  # browsers drop these before parsing
    )
    for hostile in hostile_values:
        assert _safe_next_path(hostile) == "/app"


def test_session_cookie_value_is_not_what_the_database_stores(user_client):
    from app.db import get_connection

    cookie = user_client.cookies.get(settings.session_cookie_name)
    conn = get_connection()
    stored = [row["token"] for row in conn.execute("SELECT token FROM sessions")]
    conn.close()
    assert stored and cookie not in stored
    assert all(len(token) == 64 for token in stored)


def test_sessions_stored_raw_by_an_older_version_keep_working_after_upgrade(client):
    from app.auth import session_key
    from app.db import get_connection, init_db
    from app.users import get_user_by_email

    admin = get_user_by_email(settings.admin_email)
    conn = get_connection()
    conn.execute(
        "INSERT INTO sessions (token, user_id, expires_at) VALUES (?, ?, ?)",
        ("r" * 43, admin["id"], "2999-01-01T00:00:00+00:00"),
    )
    conn.commit()
    conn.close()

    init_db()

    conn = get_connection()
    stored = [row["token"] for row in conn.execute("SELECT token FROM sessions")]
    conn.close()
    assert stored == [session_key("r" * 43)]
    client.cookies.set(settings.session_cookie_name, "r" * 43)
    assert client.get("/api/auth/me").json()["user"]["email"] == settings.admin_email


def test_expired_session_is_rejected_and_purged(user_client):
    from app.auth import purge_expired_sessions
    from app.db import get_connection

    conn = get_connection()
    conn.execute("UPDATE sessions SET expires_at = '2000-01-01T00:00:00+00:00'")
    conn.commit()
    conn.close()
    assert user_client.get("/api/auth/me").json()["user"] is None

    purge_expired_sessions()
    conn = get_connection()
    assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
    conn.close()


def test_register_rejects_a_password_bcrypt_would_truncate(client):
    resp = client.post(
        "/api/auth/register",
        json={"email": "long@example.com", "password": "x" * 73, "name": "Long"},
    )
    assert resp.status_code == 400


def test_register_caps_name_length(client):
    resp = client.post(
        "/api/auth/register",
        json={"email": "n@example.com", "password": "correct-horse-battery", "name": "n" * 150},
    )
    assert resp.status_code == 200
    assert len(resp.json()["user"]["name"]) == 80
