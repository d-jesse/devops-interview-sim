"""Scenario interviews: one production situation that unfolds in parts.

The candidate is given a briefing and a first question. Each answer moves
the situation on: the next part arrives with new information (what the
dashboards showed, what a teammate found) and a new question. A part is
graded like any other question, with the story so far given to the
grader as context.

Like the question bank, the scenario file holds rubrics and reference
answers and stays on the server. On top of that, a browser is only ever
sent the parts the candidate has reached: later parts give away what the
earlier ones were asking for.
"""

import json
import logging
import random
from functools import lru_cache

from app.config import settings

# Every part is filed under one topic in history, whichever scenario it
# came from.
CATEGORY = "Incident scenarios"
CATEGORY_ID = "incident-scenarios"

logger = logging.getLogger("devops-interview-sim")


def _check(scenarios) -> None:
    """Raise if the file is not in the shape the rest of this module
    relies on."""
    if not isinstance(scenarios, list):
        raise ValueError("'scenarios' must be a list")
    for scenario in scenarios:
        for key in ("id", "title", "briefing"):
            if not isinstance(scenario.get(key), str) or not scenario[key].strip():
                raise ValueError(f"a scenario has no {key}")
        if not scenario.get("stages"):
            raise ValueError(f"{scenario['id']} has no stages")
        # Optional: how the story ended, shown once every part is answered.
        if "debrief" in scenario and not (isinstance(scenario["debrief"], str) and scenario["debrief"].strip()):
            raise ValueError(f"{scenario['id']} has an empty debrief")
        for n, stage in enumerate(scenario["stages"], 1):
            required = ("question", "rubric", "model_answer") + (("update",) if n > 1 else ())
            missing = [key for key in required if not stage.get(key)]
            if missing:
                raise ValueError(f"{scenario['id']} part {n} is missing {', '.join(missing)}")
    if len({s["id"] for s in scenarios}) != len(scenarios):
        raise ValueError("scenario ids must be unique")
    # Which scenarios someone has played is remembered by title.
    if len({s["title"] for s in scenarios}) != len(scenarios):
        raise ValueError("scenario titles must be unique")


@lru_cache
def load_scenarios() -> list[dict]:
    """The scenarios, or an empty list when no file is deployed (the mode
    is then simply not offered)."""
    if not settings.scenario_bank_path.exists():
        return []
    # A broken scenario file must not take ordinary interviews down with
    # it: say so in the log and carry on without the mode.
    try:
        with open(settings.scenario_bank_path) as f:
            scenarios = json.load(f).get("scenarios")
        _check(scenarios)
    except (OSError, ValueError, AttributeError) as exc:
        logger.error("Scenario file %s is unusable, scenario mode is off: %s", settings.scenario_bank_path, exc)
        return []
    return scenarios


def available() -> bool:
    return bool(load_scenarios())


def stage_ids(scenario: dict) -> list[str]:
    return [f"{scenario['id']}.{n}" for n in range(1, len(scenario["stages"]) + 1)]


@lru_cache
def _index() -> dict[str, tuple[dict, int]]:
    return {
        stage_id: (scenario, position)
        for scenario in load_scenarios()
        for position, stage_id in enumerate(stage_ids(scenario))
    }


def clear_cache() -> None:
    """Forget the loaded file (tests swap it)."""
    load_scenarios.cache_clear()
    _index.cache_clear()


def pick_scenario(seen_titles: list[str]) -> dict | None:
    """A scenario the candidate has not done yet if there is one,
    otherwise any but the one they did last."""
    scenarios = load_scenarios()
    if not scenarios:
        return None
    seen = set(seen_titles)
    fresh = [s for s in scenarios if s["title"] not in seen]
    if fresh:
        return random.choice(fresh)
    last = seen_titles[-1] if seen_titles else None
    return random.choice([s for s in scenarios if s["title"] != last] or scenarios)


def by_title(title: str) -> dict | None:
    return next((s for s in load_scenarios() if s["title"] == title), None)


def _context(scenario: dict, position: int) -> str:
    """Everything the candidate has been told up to and including this
    part, for the grader."""
    lines = [f"Briefing: {scenario['briefing']}"]
    for n, stage in enumerate(scenario["stages"][: position + 1], 1):
        if n > 1:
            lines.append(f"After part {n - 1}, the candidate was told: {stage['update']}")
    return "\n".join(lines)


def stage_question(scenario: dict, position: int) -> dict:
    """One part as a full question (rubric and reference answer
    included), in the shape the rest of the app uses for bank questions.
    For the grader and the server's own records only."""
    stage = scenario["stages"][position]
    return {
        "id": stage_ids(scenario)[position],
        "prompt": stage["question"],
        # What the candidate is told on arriving at this part. The first
        # part has none: the briefing sets the scene.
        "update": stage["update"] if position else "",
        "rubric": stage["rubric"],
        "model_answer": stage["model_answer"],
        "category": CATEGORY,
        "category_id": CATEGORY_ID,
        "scenario": scenario["title"],
        "context": _context(scenario, position),
        # How the story ended. Carried by the last part only, and handed
        # over once that part has been answered.
        "debrief": scenario.get("debrief", "") if position == len(scenario["stages"]) - 1 else "",
    }


def find_stage(stage_id: str) -> dict | None:
    found = _index().get(stage_id)
    return stage_question(*found) if found else None


def public_stage(stage: dict) -> dict:
    """A part as a browser may see it, once the candidate has reached it."""
    return {"prompt": stage["prompt"], "category": stage["category"], "update": stage["update"]}


def overview(stage_id: str) -> dict | None:
    """What a browser is told about the scenario as a whole."""
    found = _index().get(stage_id)
    if found is None:
        return None
    scenario = found[0]
    return {"title": scenario["title"], "briefing": scenario["briefing"]}


def cheatsheet_category() -> dict:
    """Every part with its rubric and reference answer, shaped like a
    bank category. Admin eyes only."""
    questions = []
    for scenario in load_scenarios():
        for position, stage_id in enumerate(stage_ids(scenario)):
            stage = scenario["stages"][position]
            lead = scenario["briefing"] if position == 0 else stage["update"]
            questions.append(
                {
                    "id": stage_id,
                    "prompt": f"{scenario['title']} (part {position + 1}): {lead} {stage['question']}",
                    "rubric": stage["rubric"],
                    "model_answer": stage["model_answer"],
                }
            )
    return {"id": CATEGORY_ID, "name": CATEGORY, "questions": questions}
