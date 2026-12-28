"""Scenario interviews: one situation that unfolds a part at a time. The
later parts give away what the earlier ones were asking for, so a browser
must only ever be sent the parts the candidate has reached."""

import asyncio
import json

from app.config import settings
from app.deferred import drain_pending
from app.grader_health import grader_health
from app.grading import _build_user_prompt
from app.question_bank import find_question
from app.scenarios import CATEGORY, clear_cache, load_scenarios, pick_scenario

DISK = "The disk that keeps filling"
CERT = "The certificate nobody renewed"


def _grader(score, seen=None, follow_up="Anything else?"):
    async def grade(question, answer):
        if seen is not None:
            seen.append(question)
        return {"score": score, "verdict": "v", "strengths": [], "gaps": [], "feedback": "f",
                "follow_up": follow_up, "meta": {"model": "fake-model", "duration_ms": 1}}

    return grade


def _start(client, seen=(CERT,)):
    """Starts the three-part disk scenario by default."""
    resp = client.post("/api/interview", json={"mode": "scenario", "length": 1, "seen": list(seen)})
    assert resp.status_code == 200
    return resp.json()


def _answer(client, interview_id, position, answer="my answer", **extra):
    return client.post(
        "/api/grade", json={"interview_id": interview_id, "position": position, "answer": answer, **extra}
    )


def test_starting_reveals_only_the_first_part(client):
    resp = client.post("/api/interview", json={"mode": "scenario", "length": 1, "seen": [CERT]})
    body = resp.json()
    assert set(body) == {"interview_id", "questions", "total", "scenario"}
    assert body["scenario"] == {
        "title": DISK,
        "briefing": "You are on call. An alert says the root filesystem on a web server is at 97 percent and climbing.",
    }
    assert body["total"] == 3
    assert body["questions"] == [{"prompt": "What do you check first?", "category": CATEGORY, "update": ""}]
    # Nothing from later parts, no rubric, no reference answer, no ids.
    for hidden in ("log rotation", "/proc", "40 GB", "rubric", "model_answer", "s-disk"):
        assert hidden not in resp.text


def test_each_answer_reveals_the_next_part_and_no_more(client, monkeypatch):
    monkeypatch.setattr("app.main.grade_answer", _grader(6))
    dealt = _start(client)

    first = _answer(client, dealt["interview_id"], 0)
    assert first.status_code == 200
    assert first.json()["next"]["prompt"] == "What explains the gap, and how do you prove it?"
    assert "log rotation job" in first.json()["next"]["update"]
    assert "40 GB" not in first.text and "rubric" not in first.text

    second = _answer(client, dealt["interview_id"], 1)
    assert "40 GB" in second.json()["next"]["update"]

    last = _answer(client, dealt["interview_id"], 2)
    assert last.status_code == 200 and "next" not in last.json()


def test_a_part_cannot_be_answered_before_the_one_before_it(client, monkeypatch):
    monkeypatch.setattr("app.main.grade_answer", _grader(6))
    dealt = _start(client)
    assert _answer(client, dealt["interview_id"], 1).status_code == 404
    assert _answer(client, dealt["interview_id"], 2, skipped=True).status_code == 404
    assert _answer(client, dealt["interview_id"], 0).status_code == 200
    assert _answer(client, dealt["interview_id"], 1).status_code == 200


def test_resume_shows_only_the_parts_reached(client, monkeypatch):
    monkeypatch.setattr("app.main.grade_answer", _grader(6))
    dealt = _start(client)

    state = client.get(f"/api/interview/{dealt['interview_id']}")
    assert len(state.json()["questions"]) == 1 and state.json()["total"] == 3
    assert state.json()["scenario"]["title"] == DISK
    assert "log rotation" not in state.text

    _answer(client, dealt["interview_id"], 0)
    state = client.get(f"/api/interview/{dealt['interview_id']}")
    assert len(state.json()["questions"]) == 2
    assert "40 GB" not in state.text


def test_ordinary_interview_snapshot_has_no_scenario(client, interview_id):
    state = client.get(f"/api/interview/{interview_id}").json()
    assert state["scenario"] is None
    assert state["total"] == len(state["questions"]) == 4
    assert all(set(q) == {"prompt", "category"} for q in state["questions"])


def test_grader_is_given_the_story_so_far_but_not_what_comes_next(client, monkeypatch):
    seen = []
    monkeypatch.setattr("app.main.grade_answer", _grader(6, seen))
    dealt = _start(client)
    _answer(client, dealt["interview_id"], 0)
    _answer(client, dealt["interview_id"], 1)

    prompt = _build_user_prompt(seen[1], "an answer")
    assert f"Scenario: {DISK}" in prompt
    assert "root filesystem on a web server is at 97 percent" in prompt
    assert "log rotation job ran an hour ago" in prompt
    assert "Question: What explains the gap" in prompt
    assert "40 GB" not in prompt


def test_bank_question_prompt_is_unchanged_by_scenarios():
    prompt = _build_user_prompt(find_question("t1"), "an answer")
    assert prompt.startswith("Category: Linux + Shell Scripting\nQuestion: How do you find")
    assert "Scenario" not in prompt


def test_a_part_has_no_follow_up_question(client, monkeypatch):
    monkeypatch.setattr("app.main.grade_answer", _grader(4, follow_up="And then?"))
    dealt = _start(client)
    assert _answer(client, dealt["interview_id"], 0).json()["follow_up"] == ""
    resp = client.post(
        "/api/grade/follow-up", json={"interview_id": dealt["interview_id"], "position": 0, "answer": "more"}
    )
    assert resp.status_code == 404


def test_skipping_a_part_moves_the_scenario_on(client):
    dealt = _start(client)
    skipped = _answer(client, dealt["interview_id"], 0, answer="", skipped=True).json()
    assert skipped["score"] == 1 and "review list" not in skipped["feedback"]
    assert skipped["next"]["prompt"].startswith("What explains the gap")


def test_resubmitting_an_answered_part_returns_the_same_grade_and_next_part(client, monkeypatch):
    monkeypatch.setattr("app.main.grade_answer", _grader(6))
    dealt = _start(client)
    first = _answer(client, dealt["interview_id"], 0).json()
    monkeypatch.setattr("app.main.grade_answer", _grader(10))
    again = _answer(client, dealt["interview_id"], 0, "a better answer").json()
    assert again["score"] == 6 and again["next"] == first["next"]


def test_scenario_carries_on_while_the_grader_is_offline(user_client, monkeypatch):
    dealt = _start(user_client)
    grader_health.mark(False)
    first = _answer(user_client, dealt["interview_id"], 0)
    assert first.status_code == 202
    assert first.json()["next"]["prompt"].startswith("What explains the gap")
    assert _answer(user_client, dealt["interview_id"], 1).status_code == 202

    state = user_client.get(f"/api/interview/{dealt['interview_id']}").json()
    assert state["pending"] == [0, 1] and len(state["questions"]) == 3

    grader_health.mark(True)
    monkeypatch.setattr("app.deferred.grade_answer", _grader(8, follow_up="And then?"))
    assert asyncio.run(drain_pending()) == 2
    grades = user_client.get(f"/api/interview/{dealt['interview_id']}").json()["grades"]
    assert grades["0"]["score"] == 8 and grades["0"]["follow_up"] == ""


def test_saved_scenario_appears_in_history_under_one_topic(user_client, monkeypatch):
    monkeypatch.setattr("app.main.grade_answer", _grader(7))
    dealt = _start(user_client)
    for position in range(3):
        _answer(user_client, dealt["interview_id"], position)
    assert user_client.post("/api/attempts", json={"interview_id": dealt["interview_id"]}).status_code == 200

    attempt = user_client.get("/api/attempts").json()[0]
    assert attempt["length"] == 3 and attempt["avg_score"] == 7
    for q in attempt["questions"]:
        assert q["category"] == CATEGORY and q["scenario"] == DISK
        assert "question_id" not in q
    assert attempt["questions"][0]["update"] == ""
    assert "log rotation job" in attempt["questions"][1]["update"]
    # Scenario parts are not offered in review mode, which deals bank questions.
    assert user_client.get("/api/review").json() == {"due": 0}


def test_signed_in_user_is_not_dealt_a_scenario_already_in_their_history(user_client, monkeypatch):
    monkeypatch.setattr("app.main.grade_answer", _grader(7))
    dealt = _start(user_client)
    _answer(user_client, dealt["interview_id"], 0)
    user_client.post("/api/attempts", json={"interview_id": dealt["interview_id"]})
    for _ in range(5):
        assert _start(user_client, seen=())["scenario"]["title"] == CERT


def test_pick_prefers_unseen_then_avoids_the_last_one():
    assert pick_scenario([DISK])["title"] == CERT
    for _ in range(10):
        assert pick_scenario([CERT, DISK])["title"] == CERT


def test_someone_elses_scenario_is_not_reachable(user_client, client, monkeypatch):
    dealt = _start(user_client)
    user_client.post("/api/auth/logout")
    assert _answer(client, dealt["interview_id"], 0).status_code == 404


def test_mode_is_not_offered_without_a_scenario_file(client, tmp_path, monkeypatch):
    assert client.get("/api/scenarios").json() == {"available": True}
    monkeypatch.setattr(settings, "scenario_bank_path", tmp_path / "missing.json")
    clear_cache()
    try:
        assert client.get("/api/scenarios").json() == {"available": False}
        resp = client.post("/api/interview", json={"mode": "scenario", "length": 1})
        assert resp.status_code == 404
    finally:
        clear_cache()


def test_admin_cheatsheet_lists_scenario_parts(admin_client):
    sheet = admin_client.get("/api/admin/cheatsheet").json()
    topic = sheet[-1]
    assert topic["name"] == CATEGORY and len(topic["questions"]) == 5
    assert topic["questions"][1]["prompt"].startswith(f"{DISK} (part 2): du accounts for only half")
    assert all(q["rubric"] and q["model_answer"] for q in topic["questions"])


def test_fixture_and_bank_ids_do_not_collide():
    bank = json.loads(settings.question_bank_path.read_text())
    bank_ids = {q["id"] for cat in bank["categories"] for q in cat["questions"]}
    assert not bank_ids & {f"{s['id']}.{n}" for s in load_scenarios() for n in range(1, len(s["stages"]) + 1)}


def test_a_broken_scenario_file_turns_the_mode_off_and_nothing_else(client, interview_id, tmp_path, monkeypatch):
    broken = [
        "not json",
        '{"scenarios": [{"id": "x", "title": "T", "briefing": "B", "stages": []}]}',
        '{"scenarios": [{"id": "x", "title": "T", "briefing": "B", "stages": ['
        '{"question": "q", "rubric": ["r"], "model_answer": "a"},'
        ' {"question": "q", "rubric": ["r"], "model_answer": "a"}]}]}',  # second part has no update
    ]
    path = tmp_path / "scenarios.json"
    monkeypatch.setattr(settings, "scenario_bank_path", path)
    try:
        for content in broken:
            path.write_text(content)
            clear_cache()
            assert client.get("/api/scenarios").json() == {"available": False}
            assert client.get(f"/api/interview/{interview_id}").status_code == 200
    finally:
        clear_cache()


def test_history_numbers_parts_by_position_and_records_live_grading(user_client, monkeypatch):
    dealt = _start(user_client)
    grader_health.mark(False)
    _answer(user_client, dealt["interview_id"], 0)
    grader_health.mark(True)
    monkeypatch.setattr("app.main.grade_answer", _grader(7))
    _answer(user_client, dealt["interview_id"], 1)
    user_client.post("/api/attempts", json={"interview_id": dealt["interview_id"], "grading_mode": "end"})
    attempt = user_client.get("/api/attempts").json()[0]
    assert [q["part"] for q in attempt["questions"]] == [2]
    assert attempt["grading_mode"] == "live"


def test_admin_usage_shows_how_each_scenario_is_scored(user_client, monkeypatch):
    monkeypatch.setattr("app.main.grade_answer", _grader(6))
    dealt = _start(user_client)
    for position in range(3):
        _answer(user_client, dealt["interview_id"], position)
    user_client.post("/api/attempts", json={"interview_id": dealt["interview_id"]})
    user_client.post("/api/auth/logout")

    user_client.post("/api/auth/login", json={"email": settings.admin_email, "password": settings.admin_password})
    stats = user_client.get("/api/admin/stats").json()
    assert stats["scenarios"] == [{"title": DISK, "plays": 1, "average": 6.0}]


def test_started_interviews_are_counted_by_kind(client, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", "scrape-secret")

    def started(kind):
        body = client.get("/metrics", headers={"Authorization": "Bearer scrape-secret"}).text
        for line in body.splitlines():
            if line.startswith(f'interviews_started_total{{kind="{kind}"}}'):
                return float(line.split()[-1])
        return 0.0

    before = started("scenario"), started("questions")
    _start(client)
    client.post("/api/interview", json={"category_ids": ["kubernetes"], "length": 1})
    assert (started("scenario"), started("questions")) == (before[0] + 1, before[1] + 1)


def test_two_scenarios_with_one_title_are_rejected(client, tmp_path, monkeypatch):
    scenarios = json.loads(settings.scenario_bank_path.read_text())["scenarios"]
    scenarios[1]["title"] = scenarios[0]["title"]
    path = tmp_path / "scenarios.json"
    path.write_text(json.dumps({"scenarios": scenarios}))
    monkeypatch.setattr(settings, "scenario_bank_path", path)
    clear_cache()
    try:
        assert client.get("/api/scenarios").json() == {"available": False}
    finally:
        monkeypatch.undo()
        clear_cache()


def test_how_it_ended_is_told_only_after_the_last_part(user_client, monkeypatch):
    monkeypatch.setattr("app.main.grade_answer", _grader(8))
    dealt = _start(user_client)
    interview_id = dealt["interview_id"]
    assert "debrief" not in dealt
    for position in range(2):
        assert "debrief" not in _answer(user_client, interview_id, position).json()
        assert user_client.get(f"/api/interview/{interview_id}").json()["debrief"] is None
    last = _answer(user_client, interview_id, 2).json()
    assert "41 percent" in last["debrief"] and "next" not in last
    # A reload still has it, and so does the saved interview.
    assert "41 percent" in user_client.get(f"/api/interview/{interview_id}").json()["debrief"]
    user_client.post("/api/attempts", json={"interview_id": interview_id})
    questions = user_client.get("/api/attempts").json()[0]["questions"]
    assert [("debrief" in q) for q in questions] == [False, False, True]


def test_a_scenario_without_an_ending_simply_has_none(client, monkeypatch):
    monkeypatch.setattr("app.main.grade_answer", _grader(8))
    dealt = _start(client, seen=(DISK,))
    _answer(client, dealt["interview_id"], 0)
    last = _answer(client, dealt["interview_id"], 1).json()
    assert "debrief" not in last
    assert client.get(f"/api/interview/{dealt['interview_id']}").json()["debrief"] is None


def test_a_played_scenario_can_be_replayed_and_an_unplayed_one_cannot_be_asked_for(user_client, monkeypatch):
    monkeypatch.setattr("app.main.grade_answer", _grader(4))
    dealt = _start(user_client)
    for position in range(3):
        _answer(user_client, dealt["interview_id"], position)
    user_client.post("/api/attempts", json={"interview_id": dealt["interview_id"]})

    # Without "replay" the one already played is avoided; with it, it is dealt again.
    again = user_client.post("/api/interview", json={"mode": "scenario", "length": 1, "replay": DISK}).json()
    assert again["scenario"]["title"] == DISK and len(again["questions"]) == 1
    # A title is not a way to probe for scenarios: one not in this user's history is refused,
    # in the same words as a title that does not exist.
    unplayed = user_client.post("/api/interview", json={"mode": "scenario", "length": 1, "replay": CERT})
    missing = user_client.post("/api/interview", json={"mode": "scenario", "length": 1, "replay": "No such scenario"})
    assert unplayed.status_code == missing.status_code == 404
    assert unplayed.json() == missing.json()


def test_replay_needs_an_account(client):
    resp = client.post("/api/interview", json={"mode": "scenario", "length": 1, "replay": DISK})
    assert resp.status_code == 404
