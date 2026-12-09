"""Google sign-in, with Google itself replaced by a stand-in. What matters
here is which local account a Google identity is allowed to become."""

import pytest

from app.config import settings
from app.users import get_user_by_email


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


def _fake_google(userinfo):
    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, data=None):
            return _FakeResponse({"access_token": "fake-access-token"})

        async def get(self, url, headers=None):
            return _FakeResponse(userinfo)

    return FakeClient


@pytest.fixture
def google(client, monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "client-id")
    monkeypatch.setattr(settings, "google_client_secret", "client-secret")

    def sign_in(userinfo):
        monkeypatch.setattr("app.main.httpx.AsyncClient", _fake_google(userinfo))
        start = client.get("/api/auth/google/login", follow_redirects=False)
        state = start.headers["location"].split("state=")[1].split("&")[0]
        return client.get(
            "/api/auth/google/callback", params={"code": "abc", "state": state}, follow_redirects=False
        )

    return sign_in


def test_new_google_user_gets_an_account(client, google):
    resp = google({"sub": "g-1", "email": "new@example.com", "email_verified": True, "name": "New"})
    assert resp.status_code == 307
    assert client.get("/api/auth/me").json()["user"]["email"] == "new@example.com"


def test_callback_rejects_a_missing_or_wrong_state(client, google):
    google({"sub": "g-1", "email": "new@example.com", "email_verified": True})
    client.post("/api/auth/logout")
    resp = client.get("/api/auth/google/callback", params={"code": "abc", "state": "forged"})
    assert resp.status_code == 400


def test_unverified_google_email_never_reaches_an_existing_account(client, google):
    client.post(
        "/api/auth/register",
        json={"email": "victim@example.com", "password": "correct-horse-battery", "name": "Victim"},
    )
    client.post("/api/auth/logout")

    google({"sub": "g-attacker", "email": "victim@example.com", "email_verified": False})

    signed_in_as = client.get("/api/auth/me").json()["user"]["email"]
    assert signed_in_as != "victim@example.com"
    assert get_user_by_email("victim@example.com")["google_sub"] is None


def test_google_can_never_become_the_admin(client, google):
    resp = google({"sub": "g-x", "email": settings.admin_email, "email_verified": True})
    assert resp.status_code == 403
    assert client.get("/api/auth/me").json()["user"] is None
    assert get_user_by_email(settings.admin_email)["google_sub"] is None


def test_linking_google_removes_a_password_someone_else_may_have_set(client, google):
    # An attacker registers the victim's address first and stays signed in.
    client.post(
        "/api/auth/register",
        json={"email": "victim@example.com", "password": "attacker-knows-this", "name": "Not the victim"},
    )
    attacker_cookie = client.cookies.get(settings.session_cookie_name)
    client.cookies.clear()

    # The real owner arrives with Google.
    google({"sub": "g-victim", "email": "victim@example.com", "email_verified": True})
    assert client.get("/api/auth/me").json()["user"]["email"] == "victim@example.com"
    client.cookies.clear()

    # The attacker's open session is gone and the password no longer works.
    client.cookies.set(settings.session_cookie_name, attacker_cookie)
    assert client.get("/api/auth/me").json()["user"] is None
    client.cookies.clear()
    login = client.post(
        "/api/auth/login", json={"email": "victim@example.com", "password": "attacker-knows-this"}
    )
    assert login.status_code == 401
