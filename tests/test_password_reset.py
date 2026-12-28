"""Password reset by emailed link: no hint about which addresses have
accounts, a link that works once and briefly, and every old session
signed out when it is used."""

import re
import time

import pytest

from app.config import settings
from app.db import get_connection

EMAIL = "sam@example.com"
OLD = "correct-horse-battery"
NEW = "a-brand-new-password"


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from", "noreply@example.com")
    monkeypatch.setattr(settings, "site_url", "https://sim.example.com")
    monkeypatch.setattr("app.mailer.send", lambda to, subject, body: sent.append((to, subject, body)))
    return sent


def _register(client):
    assert client.post("/api/auth/register", json={"email": EMAIL, "password": OLD, "name": "Sam"}).status_code == 200
    client.post("/api/auth/logout")


def _wait_for(outbox, count=1):
    for _ in range(100):
        if len(outbox) >= count:
            return
        time.sleep(0.02)
    raise AssertionError("no email was sent")


def _token(outbox):
    return re.search(r"/reset\?token=([\w-]+)", outbox[-1][2]).group(1)


def test_reset_is_not_offered_or_reachable_without_a_mail_server(client):
    assert client.get("/api/auth/config").json()["reset_enabled"] is False
    assert client.post("/api/auth/forgot", json={"email": EMAIL}).status_code == 404


def test_forgot_answers_the_same_for_known_and_unknown_addresses(client, outbox):
    _register(client)
    known = client.post("/api/auth/forgot", json={"email": EMAIL})
    unknown = client.post("/api/auth/forgot", json={"email": "nobody@example.com"})
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()
    _wait_for(outbox)
    time.sleep(0.1)
    assert [to for to, _, _ in outbox] == [EMAIL]
    assert "https://sim.example.com/reset?token=" in outbox[0][2]


def test_the_link_sets_a_new_password_once_and_signs_out_old_sessions(client, outbox):
    assert client.post("/api/auth/register", json={"email": EMAIL, "password": OLD, "name": "Sam"}).status_code == 200
    assert client.get("/api/auth/me").json()["user"]            # a session that is still open
    client.post("/api/auth/forgot", json={"email": EMAIL})
    _wait_for(outbox)
    token = _token(outbox)

    assert client.post("/api/auth/reset", json={"token": token, "password": NEW}).status_code == 200
    assert client.get("/api/auth/me").json()["user"] is None    # the old session is gone
    assert client.post("/api/auth/login", json={"email": EMAIL, "password": OLD}).status_code == 401
    assert client.post("/api/auth/login", json={"email": EMAIL, "password": NEW}).status_code == 200
    # The same link a second time:
    assert client.post("/api/auth/reset", json={"token": token, "password": "another-password-1"}).status_code == 400


def test_a_weak_password_is_refused_without_spending_the_link(client, outbox):
    _register(client)
    client.post("/api/auth/forgot", json={"email": EMAIL})
    _wait_for(outbox)
    token = _token(outbox)
    assert client.post("/api/auth/reset", json={"token": token, "password": "short"}).status_code == 400
    assert client.post("/api/auth/reset", json={"token": token, "password": NEW}).status_code == 200


def test_only_the_latest_link_works_and_links_expire(client, outbox):
    _register(client)
    client.post("/api/auth/forgot", json={"email": EMAIL})
    _wait_for(outbox, 1)
    first = _token(outbox)
    client.post("/api/auth/forgot", json={"email": EMAIL})
    _wait_for(outbox, 2)
    second = _token(outbox)
    assert client.post("/api/auth/reset", json={"token": first, "password": NEW}).status_code == 400

    conn = get_connection()
    conn.execute("UPDATE password_resets SET expires_at = datetime('now', '-1 minute')")
    conn.commit()
    conn.close()
    assert client.post("/api/auth/reset", json={"token": second, "password": NEW}).status_code == 400


def test_the_token_is_stored_only_as_a_hash(client, outbox):
    _register(client)
    client.post("/api/auth/forgot", json={"email": EMAIL})
    _wait_for(outbox)
    conn = get_connection()
    stored = [row["token_hash"] for row in conn.execute("SELECT token_hash FROM password_resets")]
    conn.close()
    assert stored and _token(outbox) not in stored and all(len(h) == 64 for h in stored)


def test_the_admin_password_cannot_be_reset_by_email(client, outbox):
    client.post("/api/auth/forgot", json={"email": settings.admin_email})
    time.sleep(0.2)
    assert outbox == []


def test_a_google_only_account_is_told_to_use_google_and_gets_no_link(client, outbox):
    from app.users import create_user

    create_user("g@example.com", "G", google_sub="google-123")
    client.post("/api/auth/forgot", json={"email": "g@example.com"})
    _wait_for(outbox)
    assert "signs in with Google" in outbox[0][2] and "token=" not in outbox[0][2]


def test_reset_page_is_served(client):
    resp = client.get("/reset")
    assert resp.status_code == 200 and "Reset your password" in resp.text
