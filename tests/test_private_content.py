"""Checks on the real question bank and scenario file, which are not in
the repository. They run on a machine that has the files (before a
deploy) and are skipped everywhere else, including CI."""

import json
from pathlib import Path

import pytest

from app.scenarios import _check, stage_ids

DATA = Path(__file__).resolve().parent.parent / "data"
BANK = DATA / "question_bank.json"
SCENARIOS = DATA / "scenarios.json"


@pytest.fixture(scope="module")
def bank():
    if not BANK.exists():
        pytest.skip("the private question bank is not on this machine")
    return json.loads(BANK.read_text())["categories"]


@pytest.fixture(scope="module")
def scenarios():
    if not SCENARIOS.exists():
        pytest.skip("the private scenario file is not on this machine")
    return json.loads(SCENARIOS.read_text())["scenarios"]


def test_every_bank_question_can_be_graded(bank):
    questions = [q for category in bank for q in category["questions"]]
    assert len({q["id"] for q in questions}) == len(questions)
    assert len({q["prompt"] for q in questions}) == len(questions)
    for q in questions:
        assert q["prompt"].strip() and q["model_answer"].strip(), q["id"]
        assert len(q["rubric"]) >= 3 and all(point.strip() for point in q["rubric"]), q["id"]


def test_scenario_file_is_one_the_app_will_accept(scenarios):
    _check(scenarios)
    for scenario in scenarios:
        assert len(scenario["stages"]) >= 2, scenario["id"]
        for stage in scenario["stages"]:
            assert len(stage["rubric"]) >= 3, scenario["id"]


def test_scenario_part_ids_do_not_collide_with_bank_ids(bank, scenarios):
    bank_ids = {q["id"] for category in bank for q in category["questions"]}
    part_ids = {part_id for scenario in scenarios for part_id in stage_ids(scenario)}
    assert not bank_ids & part_ids
