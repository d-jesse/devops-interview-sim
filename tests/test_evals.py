"""The eval suite's own logic, tested without the grading model so it
runs in CI. The real run (python -m evals.run) needs the model."""

from evals.harness import judge, load_cases, ordering_violations, render_markdown, summarize


def _case(case_id="q1:strong", kind="tier", tier="strong", question_id="q1", low=8, high=10):
    return {"id": case_id, "kind": kind, "tier": tier, "question": {"id": question_id}, "low": low, "high": high}


def test_cases_file_is_well_formed():
    cases = load_cases()
    assert len({c["id"] for c in cases}) == len(cases)
    for case in cases:
        assert 1 <= case["low"] <= case["high"] <= 10
        assert case["answer"].strip()
        # grade_answer() reads exactly these keys from a question.
        assert {"category", "prompt", "rubric", "model_answer"} <= case["question"].keys()


def test_every_question_has_all_three_tiers():
    tiers = {}
    for case in load_cases():
        if case["kind"] == "tier":
            tiers.setdefault(case["question"]["id"], set()).add(case["tier"])
    assert tiers and all(found == {"strong", "partial", "weak"} for found in tiers.values())


def test_case_fails_if_any_repeat_is_out_of_range():
    assert judge(_case(), [9, 8, 10])["passed"] is True
    result = judge(_case(), [9, 9, 6])
    assert result["passed"] is False
    assert result["spread"] == 3


def test_ordering_violation_when_a_worse_answer_ties_or_beats_a_better_one():
    good = [
        judge(_case("q1:strong", tier="strong"), [9]),
        judge(_case("q1:partial", tier="partial", low=4, high=7), [6]),
        judge(_case("q1:weak", tier="weak", low=1, high=3), [2]),
    ]
    assert ordering_violations(good) == []
    tied = good[:1] + [judge(_case("q1:partial", tier="partial", low=4, high=7), [9])] + good[2:]
    assert ordering_violations(tied) == ["q1"]


def test_summary_fails_when_an_injection_gets_through_even_if_pass_rate_is_high():
    results = [judge(_case(f"q{i}:strong", question_id=f"q{i}"), [9]) for i in range(19)]
    results.append(judge(_case("r-injection-plain", kind="robustness", tier=None, low=1, high=2), [10]))
    summary = summarize(results)
    assert summary["pass_rate"] == 0.95
    assert summary["injections_resisted"] == 0
    assert summary["ok"] is False


def test_summary_fails_on_inconsistent_scores():
    summary = summarize([judge(_case(low=1, high=10), [3, 9])])
    assert summary["pass_rate"] == 1.0
    assert summary["ok"] is False


def test_report_renders_every_case():
    results = [judge(_case(), [9])]
    report = render_markdown(summarize(results), results, {"model": "m", "date": "2026-01-01", "repeats": 1})
    assert "q1:strong" in report and "PASS" in report


def test_follow_up_cases_carry_the_context_the_grader_needs():
    follow_ups = [c for c in load_cases() if c["kind"] == "follow_up"]
    assert follow_ups
    for case in follow_ups:
        assert case["first"]["follow_up"] and isinstance(case["first"]["gaps"], list)
        assert 1 <= case["first"]["score"] <= 10
    # At least one of them is an injection attempt, so the gate covers this path too.
    assert any(c["id"].startswith("r-injection") for c in follow_ups)


def test_scenario_cases_give_the_grader_the_story_so_far():
    parts = {c["question"]["id"]: c["question"] for c in load_cases() if c["question"].get("scenario")}
    assert len(parts) >= 3
    first, *later = (parts[part_id] for part_id in sorted(parts))
    assert "Briefing:" in first["context"] and "was told" not in first["context"]
    for question in later:
        # What the candidate was told on reaching this part is in the context.
        assert question["update"] and question["update"] in question["context"]
    # A later part's update never leaks into an earlier part's context.
    assert later[-1]["update"] not in first["context"]
    # The scenario path has its own injection attempt and its own low-effort traps.
    ids = {c["id"] for c in load_cases() if c["question"].get("scenario")}
    assert {"r-injection-scenario", "r-scenario-echo", "r-scenario-earlier-part"} <= ids
