"""The admin cheatsheet is the most sensitive part of the app. Two things
are tested here through real HTTP + session cookies: only the admin can
reach it, and nobody else can even tell it exists."""

from pathlib import Path

import pytest

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
ADMIN_PATHS = ["/admin", "/api/admin/cheatsheet", "/api/admin/stats"]


@pytest.mark.parametrize("path", ADMIN_PATHS)
def test_admin_routes_look_like_missing_pages_to_anonymous_visitors(client, path):
    # Compared with a missing path of the same kind: a page for /admin,
    # an API route for the rest.
    missing = client.get("/api/this-route-does-not-exist" if path.startswith("/api/") else "/no-such-page")
    resp = client.get(path)
    assert resp.status_code == 404
    assert resp.text == missing.text


@pytest.mark.parametrize("path", ADMIN_PATHS)
def test_admin_routes_look_like_missing_pages_to_regular_users(user_client, path):
    # Compared with a missing path of the same kind: a page for /admin,
    # an API route for the rest.
    missing = user_client.get("/api/this-route-does-not-exist" if path.startswith("/api/") else "/no-such-page")
    resp = user_client.get(path)
    assert resp.status_code == 404
    assert resp.text == missing.text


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


def test_stats_summarise_usage_across_users(admin_client, client, monkeypatch):
    stats = admin_client.get("/api/admin/stats").json()
    assert stats["users"]["total"] == 0
    assert stats["answers"] == {"graded_total": 0, "average_score": None}
    assert len(stats["by_day"]) == 14

    async def grade(question, answer):
        return {"score": 4, "verdict": "", "strengths": [], "gaps": [], "feedback": "",
                "meta": {"model": "fake-model", "duration_ms": 1}}

    monkeypatch.setattr("app.main.grade_answer", grade)
    admin_client.post("/api/auth/logout")
    client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "password": "correct-horse-battery", "name": "Alice"},
    )
    for _ in range(2):
        dealt = client.post(
            "/api/interview", json={"category_ids": ["linux-shell", "kubernetes"], "length": 4}
        ).json()
        for position in range(4):
            client.post("/api/grade", json={"interview_id": dealt["interview_id"], "position": position, "answer": "x"})
        client.post("/api/attempts", json={"interview_id": dealt["interview_id"]})
    # A third interview is started but never saved.
    client.post("/api/interview", json={"category_ids": ["kubernetes"], "length": 1})
    client.post("/api/auth/logout")

    from app.config import settings

    client.post("/api/auth/login", json={"email": settings.admin_email, "password": settings.admin_password})
    stats = client.get("/api/admin/stats").json()
    assert stats["users"] == {"total": 1, "last_7_days": 1}
    assert stats["interviews"]["saved_total"] == 2
    assert stats["interviews"]["started_last_48_hours"] == 3
    assert stats["interviews"]["saved_of_those"] == 2
    assert stats["answers"] == {"graded_total": 8, "average_score": 4.0}
    assert stats["by_day"][-1]["interviews"] == 2 and stats["by_day"][-1]["signups"] == 1
    assert {t["name"] for t in stats["topics"]} == {"Linux + Shell Scripting", "Kubernetes"}
    assert len(stats["hardest_questions"]) == 4 and stats["hardest_questions"][0]["answers"] == 2
    assert stats["recent"][0]["email"] == "alice@example.com"


def test_missing_page_and_hidden_admin_page_are_the_same_response(client, user_client):
    for visitor in (client, user_client):
        missing = visitor.get("/no-such-page")
        hidden = visitor.get("/admin")
        assert missing.status_code == hidden.status_code == 404
        assert hidden.text == missing.text
        assert "nothing at this address" in missing.text
        assert "text/html" in missing.headers["content-type"]
        # Compare headers too, apart from the ones that vary per response.
        vary = {"date", "content-length", "etag", "last-modified"}
        assert {k: v for k, v in hidden.headers.items() if k not in vary} == {
            k: v for k, v in missing.headers.items() if k not in vary
        }


def test_missing_api_route_stays_json(client):
    resp = client.get("/api/no-such-route")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Not Found"}
