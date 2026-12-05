import os
from pathlib import Path

# Must happen before anything imports app.config, since Settings() is built
# once at module import time and these three fields have no code-level
# defaults (by design — see app/config.py).
os.environ.setdefault("OLLAMA_BASE_URL", "http://127.0.0.1:1")
os.environ.setdefault("ADMIN_EMAIL", "admin@test.local")
os.environ.setdefault("ADMIN_PASSWORD", "test-admin-password-123")
os.environ.setdefault("SESSION_COOKIE_SECURE", "false")
os.environ.setdefault(
    "QUESTION_BANK_PATH", str(Path(__file__).parent / "fixtures" / "question_bank.sample.json")
)

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db import init_db
from app.main import app, limiter
from app.users import seed_admin


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path):
    """Give every test its own SQLite file so attempts/sessions/users never
    leak across tests, and reset the rate limiter so one test's requests
    never trip a 429 in a later, unrelated test."""
    settings.db_path = tmp_path / "test.db"
    init_db()
    seed_admin()
    limiter.reset()
    yield


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def admin_client(client):
    resp = client.post(
        "/api/auth/login",
        json={"email": settings.admin_email, "password": settings.admin_password},
    )
    assert resp.status_code == 200
    return client


@pytest.fixture
def user_client(client):
    resp = client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "password": "correct-horse-battery", "name": "Alice"},
    )
    assert resp.status_code == 200
    return client
