from app.grader_health import availability_history, grader_health, record_check


def test_status_reports_grader_state_and_queue(client):
    body = client.get("/api/status").json()
    assert body["app"] == "ok"
    assert body["grader"] == {"state": "online", "waiting": 0, "in_flight": 0}

    grader_health.mark(False)
    assert client.get("/api/status").json()["grader"]["state"] == "offline"


def test_history_is_24_hourly_buckets_with_no_data_until_checks_exist(client):
    history = client.get("/api/status").json()["history"]
    assert len(history["hours"]) == 24
    assert all(hour["checks"] == 0 for hour in history["hours"])
    # No checks is "unknown", not "100% up".
    assert history["uptime_24h"] is None
    assert history["uptime_7d"] is None


def test_recorded_checks_show_up_in_the_current_hour_and_percentages():
    for up in (True, True, True, False):
        record_check(up, 12)
    history = availability_history()
    assert history["hours"][-1] == {"hour": history["hours"][-1]["hour"], "checks": 4, "ok": 3}
    assert history["uptime_24h"] == 75.0
    assert history["uptime_7d"] == 75.0


def test_status_page_is_served(client):
    resp = client.get("/status")
    assert resp.status_code == 200
    assert "Status" in resp.text


def test_status_never_reveals_question_bank_details(client):
    text = client.get("/api/status").text
    assert "question" not in text.lower()


def test_pages_are_revalidated_so_deploys_show_up_immediately(client):
    for path in ("/", "/app", "/status"):
        assert client.get(path).headers["cache-control"] == "no-cache"
    # Images may be kept for a day; API responses carry no caching header.
    assert client.get("/favicon.svg").headers["cache-control"] == "public, max-age=86400"
    assert "cache-control" not in client.get("/api/healthz").headers


def test_healthz_reports_the_running_version(client):
    body = client.get("/api/healthz").json()
    assert body["status"] == "ok"
    assert body["version"]


def test_version_is_read_from_a_git_checkout_without_git(tmp_path):
    from app.version import _read_git_head

    git = tmp_path / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    (git / "refs" / "heads" / "main").write_text("abc123\n")
    assert _read_git_head(tmp_path) == "abc123"

    # After `git gc` the ref lives in packed-refs instead of its own file.
    (git / "refs" / "heads" / "main").unlink()
    (git / "packed-refs").write_text("# pack-refs with: peeled\ndef456 refs/heads/main\n")
    assert _read_git_head(tmp_path) == "def456"

    (git / "HEAD").write_text("0123abcd\n")  # detached
    assert _read_git_head(tmp_path) == "0123abcd"
    assert _read_git_head(tmp_path / "nowhere") is None
