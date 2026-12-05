def test_healthz_ok(client):
    resp = client.get("/api/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_healthz_grading_reports_unreachable_backend(client):
    # conftest points OLLAMA_BASE_URL at a dead loopback port on purpose —
    # this asserts the endpoint fails closed with a clear 503 rather than
    # hanging or raising an unhandled exception.
    resp = client.get("/api/healthz/grading")
    assert resp.status_code == 503
    assert resp.json() == {"status": "unreachable"}
