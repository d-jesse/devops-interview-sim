from fastapi.testclient import TestClient

from app.config import settings
from app.main import app


def test_metrics_is_a_plain_404_for_ordinary_visitors(client):
    # TestClient's requests come from the host "testclient", i.e. not the
    # same machine, which is what a real visitor looks like to the app.
    resp = client.get("/metrics")
    assert resp.status_code == 404
    assert resp.json() == client.get("/api/definitely-not-a-route").json()


def test_metrics_served_to_a_scraper_on_the_same_host():
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.get("/api/healthz")
        resp = local.get("/metrics")
    assert resp.status_code == 200
    assert 'http_requests_total{method="GET",path="/api/healthz",status="200"}' in resp.text
    assert "grading_queue_waiting" in resp.text
    assert "grader_up" in resp.text


def test_metrics_served_with_the_right_token_only(client, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", "scrape-secret")
    assert client.get("/metrics", headers={"Authorization": "Bearer scrape-secret"}).status_code == 200
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 404
    assert client.get("/metrics").status_code == 404


def test_empty_token_never_authorizes(client):
    # With no token configured, "Bearer " must not match an empty secret.
    assert client.get("/metrics", headers={"Authorization": "Bearer "}).status_code == 404


def test_request_paths_are_recorded_as_route_templates_not_raw_urls(client, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", "scrape-secret")
    client.get("/some/random/path/a8f3c1")
    body = client.get("/metrics", headers={"Authorization": "Bearer scrape-secret"}).text
    assert "a8f3c1" not in body


def test_grading_outcomes_are_counted(client, monkeypatch, interview_id):
    async def fake(question, answer):
        return {"score": 8, "verdict": "", "strengths": [], "gaps": [], "feedback": "", "meta": {}}

    monkeypatch.setattr("app.main.grade_answer", fake)
    monkeypatch.setattr(settings, "metrics_token", "scrape-secret")
    headers = {"Authorization": "Bearer scrape-secret"}

    def ok_count():
        for line in client.get("/metrics", headers=headers).text.splitlines():
            if line.startswith('grading_requests_total{outcome="ok"}'):
                return float(line.split()[-1])
        return 0.0

    before = ok_count()
    client.post("/api/grade", json={"interview_id": interview_id, "position": 0, "answer": "Use lsof."})
    assert ok_count() == before + 1
