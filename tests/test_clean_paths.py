import pytest

LEGACY_TO_CLEAN = [
    ("/app.html", "/app"),
    ("/history.html", "/history"),
    ("/admin.html", "/admin"),
    ("/signin.html", "/signin"),
]


@pytest.mark.parametrize("legacy,clean", LEGACY_TO_CLEAN)
def test_legacy_html_path_redirects_to_clean_path(client, legacy, clean):
    resp = client.get(legacy, follow_redirects=False)
    assert resp.status_code == 301
    assert resp.headers["location"] == clean


@pytest.mark.parametrize("legacy,clean", LEGACY_TO_CLEAN)
def test_redirect_preserves_query_string(client, legacy, clean):
    resp = client.get(f"{legacy}?next=/app&mode=register", follow_redirects=False)
    assert resp.status_code == 301
    assert resp.headers["location"] == f"{clean}?next=/app&mode=register"


@pytest.mark.parametrize("clean", ["/app", "/history", "/admin", "/signin"])
def test_clean_path_serves_200(client, clean):
    resp = client.get(clean)
    assert resp.status_code == 200
