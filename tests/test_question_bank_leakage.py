"""The entire point of keeping the question bank server-side: a normal
visitor must never be able to see a rubric or model_answer, and must
never be handed the whole bank to read or count. These tests guard that
at the pure-function level and through the real HTTP endpoints."""

from app.question_bank import (
    MAX_INTERVIEW_LENGTH,
    find_question,
    full_bank,
    public_categories,
    sample_questions,
)

ALL_FIXTURE_CATEGORIES = ["linux-shell", "kubernetes"]


def test_public_categories_are_names_only():
    categories = public_categories()
    assert categories
    for cat in categories:
        assert set(cat.keys()) == {"id", "name"}


def test_sample_questions_never_include_rubric_or_answer():
    for q in sample_questions(set(ALL_FIXTURE_CATEGORIES), 10):
        assert set(q.keys()) == {"id", "prompt", "category"}


def test_sample_questions_respects_category_filter():
    questions = sample_questions({"kubernetes"}, 10)
    assert questions
    assert {q["category"] for q in questions} == {"Kubernetes"}


def test_sample_questions_respects_requested_length():
    assert len(sample_questions(set(ALL_FIXTURE_CATEGORIES), 3)) == 3


def test_sample_questions_never_exceeds_hard_cap(monkeypatch):
    big_bank = {
        "categories": [
            {
                "id": "big",
                "name": "Big",
                "questions": [
                    {"id": f"b{i}", "prompt": f"p{i}", "rubric": ["r"], "model_answer": "a"}
                    for i in range(MAX_INTERVIEW_LENGTH + 20)
                ],
            }
        ]
    }
    monkeypatch.setattr("app.question_bank.load_bank", lambda: big_bank)
    assert len(sample_questions({"big"}, 1000)) == MAX_INTERVIEW_LENGTH


def test_full_bank_includes_rubric_and_answer():
    categories = full_bank()
    assert categories, "fixture bank should not be empty"
    for cat in categories:
        for q in cat["questions"]:
            assert "rubric" in q and len(q["rubric"]) > 0
            assert "model_answer" in q and q["model_answer"]


def test_find_question_attaches_category_name():
    question = find_question("t1")
    assert question is not None
    assert question["category"] == "Linux + Shell Scripting"
    assert question["category_id"] == "linux-shell"
    assert "rubric" in question


def test_find_question_unknown_id_returns_none():
    assert find_question("does-not-exist") is None


def test_categories_endpoint_exposes_no_questions(client):
    resp = client.get("/api/categories")
    assert resp.status_code == 200
    assert resp.json() == public_categories()
    assert "prompt" not in resp.text
    assert "questions" not in resp.text


def test_interview_endpoint_deals_only_requested_questions(client):
    resp = client.post(
        "/api/interview", json={"category_ids": ALL_FIXTURE_CATEGORIES, "length": 2}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {"interview_id", "questions"}
    assert len(body["questions"]) == 2
    for q in body["questions"]:
        # No bank ids: sequential ids would hint at the size of the bank.
        assert set(q.keys()) == {"prompt", "category"}


def test_interview_endpoint_never_leaks_grading_content(client):
    resp = client.post(
        "/api/interview", json={"category_ids": ALL_FIXTURE_CATEGORIES, "length": 25}
    )
    raw_body = resp.text
    assert "rubric" not in raw_body
    assert "model_answer" not in raw_body
    assert "lsof" not in raw_body  # from t1's model_answer
    assert "StatefulSet gives" not in raw_body  # from t3's rubric


def test_interview_endpoint_rejects_empty_or_unknown_categories(client):
    assert client.post("/api/interview", json={"category_ids": [], "length": 5}).status_code == 400
    resp = client.post("/api/interview", json={"category_ids": ["nope"], "length": 5})
    assert resp.status_code == 400


def test_interview_endpoint_rejects_non_positive_length(client):
    resp = client.post(
        "/api/interview", json={"category_ids": ALL_FIXTURE_CATEGORIES, "length": 0}
    )
    assert resp.status_code == 400


def test_api_docs_are_not_exposed(client):
    for path in ["/docs", "/redoc", "/openapi.json"]:
        assert client.get(path).status_code == 404
