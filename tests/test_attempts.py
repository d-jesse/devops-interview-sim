def test_create_attempt_requires_auth(client):
    resp = client.post(
        "/api/attempts",
        json={"length": 5, "model": "x", "grading_mode": "live", "questions": []},
    )
    assert resp.status_code == 401


def test_get_attempts_requires_auth(client):
    resp = client.get("/api/attempts")
    assert resp.status_code == 401


def test_save_and_list_attempt_roundtrip(user_client):
    payload = {
        "length": 2,
        "model": "qwen3.6:35b",
        "grading_mode": "live",
        "avg_score": 7.5,
        "questions": [
            {"category": "Kubernetes", "prompt": "t3 prompt", "score": 8, "verdict": "Strong"},
            {"category": "Kubernetes", "prompt": "t4 prompt", "score": 7, "verdict": "Good"},
        ],
    }
    create_resp = user_client.post("/api/attempts", json=payload)
    assert create_resp.status_code == 200
    attempt_id = create_resp.json()["id"]

    list_resp = user_client.get("/api/attempts")
    assert list_resp.status_code == 200
    attempts = list_resp.json()
    assert len(attempts) == 1
    assert attempts[0]["id"] == attempt_id
    assert attempts[0]["avg_score"] == 7.5
    assert len(attempts[0]["questions"]) == 2


def test_attempts_are_isolated_per_user(client):
    client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "password": "correct-horse-battery", "name": "Alice"},
    )
    client.post(
        "/api/attempts",
        json={"length": 1, "model": "x", "grading_mode": "live", "questions": []},
    )
    client.post("/api/auth/logout")

    client.post(
        "/api/auth/register",
        json={"email": "carol@example.com", "password": "correct-horse-battery", "name": "Carol"},
    )
    resp = client.get("/api/attempts")
    assert resp.status_code == 200
    assert resp.json() == []
