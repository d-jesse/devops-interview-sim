"""The admin cheatsheet is the single most sensitive endpoint in the app —
these tests exercise the real gate through actual HTTP + session cookies,
not just the dependency function in isolation."""


def test_cheatsheet_requires_auth(client):
    resp = client.get("/api/admin/cheatsheet")
    assert resp.status_code == 401


def test_cheatsheet_rejects_regular_user(user_client):
    resp = user_client.get("/api/admin/cheatsheet")
    assert resp.status_code == 403


def test_cheatsheet_allows_admin_and_includes_full_content(admin_client):
    resp = admin_client.get("/api/admin/cheatsheet")
    assert resp.status_code == 200
    categories = resp.json()
    assert categories
    for cat in categories:
        for q in cat["questions"]:
            assert "rubric" in q
            assert "model_answer" in q


def test_seeded_admin_account_is_flagged_admin(admin_client):
    resp = admin_client.get("/api/auth/me")
    assert resp.status_code == 200
    user = resp.json()["user"]
    assert user is not None
    assert user["is_admin"] is True
