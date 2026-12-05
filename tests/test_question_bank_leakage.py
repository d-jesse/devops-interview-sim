"""The entire point of keeping the question bank server-side: a normal
visitor must never be able to see a rubric or model_answer, no matter
which path they come in through. These tests guard that invariant both
at the pure-function level and through the real HTTP endpoint."""

from app.question_bank import find_question, full_bank, public_categories


def test_public_categories_never_include_rubric_or_answer():
    for cat in public_categories():
        assert set(cat.keys()) == {"id", "name", "questions"}
        for q in cat["questions"]:
            assert set(q.keys()) == {"id", "prompt"}
            assert "rubric" not in q
            assert "model_answer" not in q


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
    assert "rubric" in question


def test_find_question_unknown_id_returns_none():
    assert find_question("does-not-exist") is None


def test_categories_endpoint_matches_public_categories(client):
    resp = client.get("/api/categories")
    assert resp.status_code == 200
    body = resp.json()
    assert body == public_categories()


def test_categories_endpoint_never_leaks_grading_content(client):
    resp = client.get("/api/categories")
    raw_body = resp.text
    # Defense in depth beyond the key-shape check above: neither secret
    # ever appears anywhere in the raw response body as a substring.
    assert "lsof" not in raw_body  # from t1's model_answer
    assert "StatefulSet gives" not in raw_body  # from t3's model_answer phrasing
    for cat in resp.json():
        for q in cat["questions"]:
            assert "rubric" not in q
            assert "model_answer" not in q
