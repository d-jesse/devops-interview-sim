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
    for hostile in ("//example.com", "/\\example.com", "https://example.com", "example.com", "", None):
        assert _safe_next_path(hostile) == "/app"
