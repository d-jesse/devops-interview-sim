"""A user can take their data with them and delete it."""

from app.config import settings
from app.db import get_connection


async def _grade(question, answer):
    return {"score": 6, "verdict": "Fine", "strengths": [], "gaps": [], "feedback": "ok",
            "meta": {"model": "fake-model", "duration_ms": 1}}


def _save_one_interview(client, monkeypatch):
    monkeypatch.setattr("app.main.grade_answer", _grade)
    dealt = client.post(
        "/api/interview", json={"category_ids": ["linux-shell", "kubernetes"], "length": 2}
    ).json()
    client.post("/api/grade", json={"interview_id": dealt["interview_id"], "position": 0, "answer": "my answer"})
    client.post("/api/attempts", json={"interview_id": dealt["interview_id"]})


def _count(table):
    conn = get_connection()
    try:
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # nosec B608 - fixed names
    finally:
        conn.close()


def test_export_and_delete_require_sign_in(client):
    assert client.get("/api/account/export").status_code == 401
    assert client.post("/api/account/delete", json={"email": "x@example.com"}).status_code == 401


def test_export_contains_the_users_account_and_interviews_and_no_secrets(user_client, monkeypatch):
    _save_one_interview(user_client, monkeypatch)
    resp = user_client.get("/api/account/export")
    assert resp.status_code == 200
    assert "attachment" in resp.headers["content-disposition"]
    body = resp.json()
    assert body["account"]["email"] == "alice@example.com"
    assert body["interviews"][0]["questions"][0]["answer"] == "my answer"
    assert "password" not in resp.text
    assert "question_id" not in resp.text


def test_delete_needs_the_matching_email(user_client):
    resp = user_client.post("/api/account/delete", json={"email": "someone-else@example.com"})
    assert resp.status_code == 400
    assert user_client.get("/api/auth/me").json()["user"] is not None


def test_delete_removes_the_account_and_everything_attached_to_it(user_client, monkeypatch):
    _save_one_interview(user_client, monkeypatch)
    # Baseline is the seeded admin, who must be untouched.
    assert (_count("users"), _count("attempts"), _count("interviews"), _count("interview_grades")) == (2, 1, 1, 1)

    resp = user_client.post("/api/account/delete", json={"email": " Alice@Example.com "})
    assert resp.status_code == 204

    assert user_client.get("/api/auth/me").json()["user"] is None
    assert (_count("users"), _count("attempts"), _count("interviews"), _count("interview_grades")) == (1, 0, 0, 0)
    assert _count("sessions") == 0
    login = user_client.post(
        "/api/auth/login", json={"email": "alice@example.com", "password": "correct-horse-battery"}
    )
    assert login.status_code == 401


def test_admin_account_cannot_be_deleted(admin_client):
    resp = admin_client.post("/api/account/delete", json={"email": settings.admin_email})
    assert resp.status_code == 400
    assert admin_client.get("/api/auth/me").json()["user"]["is_admin"] is True


def test_privacy_page_is_served(client):
    resp = client.get("/privacy")
    assert resp.status_code == 200
    assert "Privacy" in resp.text


def test_change_password_requires_the_current_one_and_signs_out_other_sessions(client):
    from fastapi.testclient import TestClient

    from app.main import app

    creds = {"email": "alice@example.com", "password": "correct-horse-battery"}
    client.post("/api/auth/register", json={**creds, "name": "Alice"})
    assert client.get("/api/auth/me").json()["user"]["has_password"] is True

    with TestClient(app) as other_device:
        assert other_device.post("/api/auth/login", json=creds).status_code == 200

        wrong = client.post(
            "/api/account/password", json={"current_password": "nope", "new_password": "a-new-password-1"}
        )
        assert wrong.status_code == 403
        short = client.post(
            "/api/account/password", json={"current_password": creds["password"], "new_password": "short"}
        )
        assert short.status_code == 400

        ok = client.post(
            "/api/account/password",
            json={"current_password": creds["password"], "new_password": "a-new-password-1"},
        )
        assert ok.status_code == 204

        # This session survives, the other device is signed out.
        assert client.get("/api/auth/me").json()["user"] is not None
        assert other_device.get("/api/auth/me").json()["user"] is None
        assert other_device.post("/api/auth/login", json=creds).status_code == 401
        new_creds = {**creds, "password": "a-new-password-1"}
        assert other_device.post("/api/auth/login", json=new_creds).status_code == 200


def test_admin_password_cannot_be_changed_here(admin_client):
    resp = admin_client.post(
        "/api/account/password",
        json={"current_password": settings.admin_password, "new_password": "something-else-1"},
    )
    assert resp.status_code == 400


def test_change_password_requires_sign_in(client):
    resp = client.post("/api/account/password", json={"current_password": "a", "new_password": "b" * 10})
    assert resp.status_code == 401
