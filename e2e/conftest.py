import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

PORT = int(os.environ.get("E2E_PORT", "8011"))
BASE_URL = f"http://127.0.0.1:{PORT}"
ADMIN = {"email": "admin@e2e.test", "password": "e2e-admin-password"}


def _serve(port: int, **extra_env):
    """Start the app on a port and yield its base URL once it answers."""
    url = f"http://127.0.0.1:{port}"
    server = subprocess.Popen(
        [sys.executable, str(Path(__file__).parent / "serve.py")],
        env={**os.environ, "E2E_PORT": str(port), **extra_env},
    )
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"{url}/api/healthz", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("test server did not start")
        yield url
    finally:
        server.terminate()
        server.wait(timeout=10)


@pytest.fixture(scope="session")
def base_url():
    yield from _serve(PORT)


@pytest.fixture(scope="session")
def offline_url():
    """A second copy of the app whose grading machine is unreachable."""
    yield from _serve(PORT + 1, E2E_GRADER="offline")


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as playwright:
        # E2E_BROWSER picks the engine: chromium (default), firefox or
        # webkit. CI runs all three. Locally, E2E_BROWSER_CHANNEL=chrome
        # uses an installed Chrome instead of downloading a browser.
        engine = getattr(playwright, os.environ.get("E2E_BROWSER", "chromium"))
        channel = os.environ.get("E2E_BROWSER_CHANNEL") or None
        browser = engine.launch(channel=channel)
        yield browser
        browser.close()


class Session:
    """One visitor: a browser context, a page, and every error the page
    reported (console errors include Content-Security-Policy blocks)."""

    def __init__(self, browser, base_url, viewport):
        self.base_url = base_url
        self.context = browser.new_context(viewport=viewport)
        self.page = self.context.new_page()
        self.errors: list[str] = []
        self.page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))

    def goto(self, path):
        self.page.goto(self.base_url + path)
        return self.page

    def _arrive(self, path):
        # Not wait_for_url: the sign-in URL itself ends in "next=/app".
        self.page.wait_for_function("path => location.pathname === path", arg=path)
        if path == "/app":
            self.page.wait_for_selector("#auth-bar .user-chip")

    def register(self, name):
        page = self.goto("/signin?mode=register&next=/app")
        page.fill("#name", name)
        page.fill("#email", f"{name.lower()}-{time.time_ns()}@e2e.test")
        page.fill("#password", "correct-horse-battery")
        page.click("#submit-btn")
        self._arrive("/app")

    def sign_in(self, email, password, next_path="/app"):
        page = self.goto(f"/signin?next={next_path}")
        page.fill("#email", email)
        page.fill("#password", password)
        page.click("#submit-btn")
        self._arrive(next_path)


    def sign_in_expecting(self, landing, next_value):
        """Sign in as the admin with an arbitrary ?next= value and check
        where the browser ends up."""
        from urllib.parse import quote

        page = self.goto("/signin?next=" + quote(next_value, safe=""))
        page.fill("#email", ADMIN["email"])
        page.fill("#password", ADMIN["password"])
        page.click("#submit-btn")
        page.wait_for_function("() => location.pathname !== '/signin'")
        assert page.url == self.base_url + landing, f"next={next_value!r} led to {page.url}"


@pytest.fixture
def visitor(browser, base_url):
    session = Session(browser, base_url, {"width": 1100, "height": 900})
    yield session
    session.context.close()


@pytest.fixture
def phone(browser, base_url):
    session = Session(browser, base_url, {"width": 390, "height": 800})
    yield session
    session.context.close()
