"""The admin cheatsheet is the most sensitive part of the app. Two things
are tested here through real HTTP + session cookies: only the admin can
reach it, and nobody else can even tell it exists."""

from pathlib import Path

import pytest

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
ADMIN_PATHS = ["/admin", "/api/admin/cheatsheet"]


@pytest.mark.parametrize("path", ADMIN_PATHS)
def test_admin_routes_look_like_missing_pages_to_anonymous_visitors(client, path):
    missing = client.get("/api/this-route-does-not-exist")
    resp = client.get(path)
    assert resp.status_code == 404
    assert resp.json() == missing.json()


@pytest.mark.parametrize("path", ADMIN_PATHS)
def test_admin_routes_look_like_missing_pages_to_regular_users(user_client, path):
    missing = user_client.get("/api/this-route-does-not-exist")
    resp = user_client.get(path)
    assert resp.status_code == 404
    assert resp.json() == missing.json()


def test_legacy_admin_html_path_is_gone(client):
    assert client.get("/admin.html", follow_redirects=False).status_code == 404


def test_cheatsheet_allows_admin_and_includes_full_content(admin_client):
    resp = admin_client.get("/api/admin/cheatsheet")
    assert resp.status_code == 200
    categories = resp.json()
    assert categories
    for cat in categories:
        for q in cat["questions"]:
            assert "rubric" in q
            assert "model_answer" in q


def test_admin_page_is_served_to_admin(admin_client):
    resp = admin_client.get("/admin")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]


def test_seeded_admin_gets_admin_flag_and_nav_link(admin_client):
    user = admin_client.get("/api/auth/me").json()["user"]
    assert user["is_admin"] is True
    assert user["links"] == [{"label": "Cheatsheet", "href": "/admin"}]


def test_regular_user_gets_no_extra_nav_links(user_client):
    user = user_client.get("/api/auth/me").json()["user"]
    assert user["is_admin"] is False
    assert user["links"] == []


def test_no_public_file_mentions_admin_pages():
    """Everything under static/ is downloadable by any visitor, so none of
    it may reference the cheatsheet or the admin page."""
    for path in STATIC_DIR.iterdir():
        if path.suffix not in {".html", ".txt", ".xml", ".js", ".css"}:
            continue
        text = path.read_text().lower()
        assert "cheatsheet" not in text, f"{path.name} mentions the cheatsheet"
        assert "/admin" not in text, f"{path.name} references /admin"
