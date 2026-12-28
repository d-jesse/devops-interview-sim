import base64
import hashlib

from app.config import settings
from app.security_headers import content_security_policy, inline_script_hashes


def _hash(text):
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'"


def test_inline_scripts_are_hashed_and_data_blocks_and_external_scripts_are_not():
    html = (
        '<script>let a = 1;</script>'
        '<script type="application/ld+json">{"x": 1}</script>'
        '<script src="/x.js"></script>'
        "<SCRIPT>\nlet b = 2;\n</SCRIPT>"
    )
    assert inline_script_hashes(html) == [_hash("let a = 1;"), _hash("\nlet b = 2;\n")]


def test_policy_never_allows_arbitrary_inline_or_remote_script():
    policy = content_security_policy(["'sha256-abc'"])
    script_src = next(part for part in policy.split("; ") if part.startswith("script-src"))
    assert script_src == "script-src 'sha256-abc'"
    assert "default-src 'none'" in policy
    assert "frame-ancestors 'none'" in policy


def test_every_inline_script_on_every_public_page_is_allowed_by_its_policy(client):
    for path in ("/", "/app", "/history", "/signin", "/status"):
        resp = client.get(path)
        policy = resp.headers["content-security-policy"]
        hashes = inline_script_hashes(resp.text)
        assert hashes, path
        for value in hashes:
            assert value in policy, f"{path} has an inline script its policy would block"
        assert "unsafe-inline' 'sha" not in policy
        assert "script-src" in policy and "'unsafe-inline'" not in policy.split("script-src")[1].split(";")[0]


def test_admin_page_has_its_own_policy_and_its_hash_is_not_sent_to_visitors(client, admin_client):
    admin = admin_client.get("/admin")
    admin_hashes = inline_script_hashes(admin.text)
    public_policy = client.get("/app").headers["content-security-policy"]
    # The theme snippet is shared by every page; the page's main script is not.
    main_script_hash = admin_hashes[-1]
    assert main_script_hash in admin.headers["content-security-policy"]
    assert main_script_hash not in public_policy


def test_base_headers_on_pages_and_api(client):
    for path in ("/", "/api/healthz", "/api/categories", "/favicon.svg"):
        headers = client.get(path).headers
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["x-frame-options"] == "DENY"
        assert headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "content-security-policy" in headers
    assert client.get("/api/healthz").headers["content-security-policy"].startswith("default-src 'none'")


def test_hsts_only_when_served_over_https(client, monkeypatch):
    assert "strict-transport-security" not in client.get("/").headers
    monkeypatch.setattr(settings, "session_cookie_secure", True)
    assert client.get("/").headers["strict-transport-security"] == "max-age=31536000"


def test_not_modified_response_does_not_carry_the_api_policy(client):
    first = client.get("/")
    again = client.get("/", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304
    # A browser that merges 304 headers into its cached copy must not be
    # told the page may load nothing.
    assert "content-security-policy" not in again.headers
    assert again.headers["cache-control"] == "no-cache"


def test_only_the_microphone_is_allowed_and_only_for_this_site(client):
    policy = client.get("/app").headers["permissions-policy"]
    assert "microphone=(self)" in policy
    assert "camera=()" in policy and "geolocation=()" in policy and "payment=()" in policy
