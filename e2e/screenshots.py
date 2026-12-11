"""Regenerate the README screenshots.

    python e2e/screenshots.py            # writes docs/screenshots/*.png

Runs the real app on the sample question bank and plays three interviews
and one incident scenario through it in a browser. The grading model is replaced by scripted
results (below), so the pictures are reproducible and show no content
from the private question bank.
"""

import os
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).parent))

import serve  # noqa: E402  (sets up the environment and the app)
import uvicorn  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from app.scenarios import load_scenarios  # noqa: E402

PORT = 8014
BASE = f"http://127.0.0.1:{PORT}"
OUT = ROOT / "docs" / "screenshots"

# What the "candidate" types for each sample question, improving each round.
ANSWERS = {
    "t1": [
        "I'd look at ps output and try to work out which process it is.",
        "lsof on the file path shows which process has it open.",
        "lsof <path> or fuser -v <path>. Both read /proc/<pid>/fd. I check this before an unmount, "
        "or when a deleted log is still holding disk space.",
    ],
    "t2": [
        "A symlink is a shortcut to a file. A hard link is a copy.",
        "A hard link is another name for the same inode. A symlink is its own file that stores a path, "
        "so it breaks if the target is removed.",
        "A hard link is a second directory entry for the same inode, so it survives the original being "
        "deleted but cannot cross filesystems. A symlink stores a path, can point anywhere, and dangles "
        "if the target goes away.",
    ],
    "t3": [
        "A StatefulSet is for stateful apps and a Deployment is for stateless ones.",
        "A StatefulSet gives each pod a stable name like db-0, and they start in order. Deployment pods "
        "are interchangeable.",
        "Deployment pods are interchangeable. StatefulSet pods get a stable ordinal identity and their "
        "own PersistentVolumeClaim from a volumeClaimTemplate, which is what a database replica needs.",
    ],
    "t4": [
        "They both check whether the container is healthy.",
        "Readiness decides whether the pod gets traffic. Liveness restarts the container if it fails.",
        "Readiness gates Service endpoints: a failing pod is pulled out of rotation but left running. "
        "Liveness is for a hung process: the kubelet restarts the container when it fails.",
    ],
}

# Scripted grades, one per question per round.
GRADES = {
    "t1": [
        (3, "Missing the direct tool", [], ["Does not name lsof or fuser", "No mention of /proc/<pid>/fd"]),
        (6, "Right tool, little depth", ["Names lsof as the direct tool"],
         ["No mention of /proc/<pid>/fd as the mechanism", "Does not say when this matters"]),
        (9, "Strong answer", ["Names lsof and fuser", "Knows both read /proc/<pid>/fd",
                              "Ties it to unmounts and deleted-but-open files"], []),
    ],
    "t2": [
        (2, "Core idea is wrong", [], ["A hard link is not a copy: it is the same inode",
                                         "Nothing about filesystem boundaries"]),
        (7, "Solid, one gap", ["Correct on shared inode versus stored path", "Knows a symlink dangles"],
         ["Does not mention that a hard link cannot cross filesystems"]),
        (10, "Strong answer", ["Inode versus path, stated precisely", "Filesystem boundary",
                               "Behaviour when the original is deleted"], []),
    ],
    "t3": [
        (3, "Too vague to score well", [], ["Restates the names without saying what differs",
                                              "No mention of stable identity or per-pod storage"]),
        (5, "On the right track", ["Stable, ordered pod identity", "Deployment pods are interchangeable"],
         ["Says nothing about stable storage per pod, which is the main reason to use one",
          "No concrete use case"]),
        (9, "Strong answer", ["Stable identity and per-pod storage", "volumeClaimTemplates",
                              "Concrete database use case"], []),
    ],
    "t4": [
        (2, "Does not distinguish them", [], ["Treats the two probes as the same thing"]),
        (7, "Correct, could go further", ["Readiness controls traffic", "Liveness triggers a restart"],
         ["Does not spell out that a failing readiness probe leaves the container running"]),
        (9, "Strong answer", ["Service endpoints versus kubelet restart", "Clear on what each failure does"], []),
    ],
}

FEEDBACK = {
    3: "This restates the question more than it answers it. Name the tool or mechanism you would actually use.",
    2: "The central claim here is incorrect, so start by fixing that before adding detail.",
    5: "You have the first half. The part an interviewer is listening for is why you would choose one "
       "over the other: stable storage per replica. Give one real workload as an example.",
    6: "Correct as far as it goes. Add what the tool is reading underneath and one situation where you "
       "needed it, and this becomes a strong answer.",
    7: "Accurate and clear. One more sentence on the missing point would make it complete.",
    9: "Precise and complete, with the practical context an interviewer wants to hear.",
    10: "Nothing to add. This is the answer.",
}

# The sample incident scenario, one answer and one scripted grade per part.
SCENARIO = "The disk that keeps filling"
SCENARIO_PARTS = [
    (
        "df -h to confirm which filesystem is full and how fast it is growing, then du -xh --max-depth=1 "
        "from the root of that filesystem to find the directory that grew.",
        (8, "Strong answer", ["Confirms with df before acting", "Uses du to find what grew"], []),
        "A sound first move: confirm, then narrow down. Saying what you would do if du came up short "
        "would make it complete.",
    ),
    (
        "The rotation job deleted the old log but the web server still has it open, so the space is not "
        "freed. I'd restart the web server.",
        (6, "Right cause, no proof",
         ["Identifies a deleted file still held open by a process", "Connects it to the log rotation"],
         ["Does not show how to prove it, for example through /proc/<pid>/fd or lsof +L1",
          "Jumps to a restart before confirming which process holds the file"]),
        "You have the cause. The question also asked how you would prove it: list the deleted files a "
        "process still has open before you restart anything.",
    ),
]

rounds = {question_id: 0 for question_id in ANSWERS}
by_prompt: dict[str, str] = {}


async def scripted_grade(question: dict, answer: str) -> dict:
    question_id = question["id"]
    if question.get("scenario"):
        _, (score, verdict, strengths, gaps), feedback = SCENARIO_PARTS[int(question_id.rsplit(".", 1)[1]) - 1]
        return {
            "score": score, "verdict": verdict, "strengths": strengths, "gaps": gaps, "feedback": feedback,
            "meta": {"model": serve.main.settings.grading_model, "duration_ms": 300},
        }
    score, verdict, strengths, gaps = GRADES[question_id][rounds[question_id]]
    rounds[question_id] = min(rounds[question_id] + 1, 2)
    return {
        "score": score, "verdict": verdict, "strengths": strengths, "gaps": gaps,
        "feedback": FEEDBACK[score],
        "meta": {"model": serve.main.settings.grading_model, "duration_ms": 300},
    }


def start_server() -> None:
    serve.main.grade_answer = scripted_grade
    for category in serve.main.full_bank():
        for question in category["questions"]:
            by_prompt[question["prompt"]] = question["id"]
    config = uvicorn.Config(serve.main.app, host="127.0.0.1", port=PORT, log_level="warning")
    threading.Thread(target=uvicorn.Server(config).run, daemon=True).start()
    for _ in range(100):
        try:
            urllib.request.urlopen(f"{BASE}/api/healthz", timeout=1)
            return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("server did not start")


def play_round(page, round_index: int, capture_feedback_for: str | None = None) -> None:
    page.goto(f"{BASE}/app")
    page.evaluate("() => localStorage.setItem('dis_tooltip_hide', '1')")
    page.click("#length-pills .pill:text-is('5')")
    if round_index == 0:
        page.screenshot(path=OUT / "start.png")
    page.click("#start-btn")
    page.wait_for_selector("#screen-interview:not(.hidden)")
    for _ in range(len(ANSWERS)):
        page.wait_for_selector("#answer-box:not([disabled])")
        question_id = by_prompt[page.inner_text("#q-prompt")]
        page.fill("#answer-box", ANSWERS[question_id][round_index])
        page.click("#submit-btn")
        page.wait_for_selector("#next-btn:not(.hidden)")
        if question_id == capture_feedback_for:
            page.wait_for_timeout(900)  # let the grading bar fade out
            page.screenshot(path=OUT / "feedback.png", full_page=True)
        page.click("#next-btn")
    page.wait_for_selector("#summary-save-note:has-text('Saved')")


def play_scenario(page) -> None:
    page.goto(f"{BASE}/app?mode=scenario")
    page.wait_for_selector("#mode-pills .pill.active:has-text('scenario')")
    # Every other sample scenario counts as already played, so this one is dealt.
    others = [s["title"] for s in load_scenarios() if s["title"] != SCENARIO]
    page.evaluate("titles => localStorage.setItem('dis_seen_scenarios_v1', JSON.stringify(titles))", others)
    page.click("#start-btn")
    for part, (answer, _, _) in enumerate(SCENARIO_PARTS):
        page.wait_for_selector("#answer-box:not([disabled])")
        page.fill("#answer-box", answer)
        page.click("#submit-btn")
        page.wait_for_selector("#next-btn:not(.hidden)")
        if part == len(SCENARIO_PARTS) - 1:
            page.wait_for_timeout(900)  # let the grading bar fade out
            page.screenshot(path=OUT / "scenario.png", full_page=True)
        else:
            page.click("#next-btn")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    start_server()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.environ.get("E2E_BROWSER_CHANNEL") or None)
        page = browser.new_page(viewport={"width": 1000, "height": 860}, device_scale_factor=2)
        page.goto(f"{BASE}/signin?mode=register&next=/app")
        page.fill("#name", "Sam")
        page.fill("#email", "sam@example.com")
        page.fill("#password", "correct-horse-battery")
        page.click("#submit-btn")
        page.wait_for_selector("#auth-bar .user-chip")

        play_round(page, 0)
        play_round(page, 1, capture_feedback_for="t3")
        play_round(page, 2)
        play_scenario(page)

        page.goto(f"{BASE}/history")
        page.wait_for_selector(".attempt-card")
        page.click(".attempt-head >> nth=1")
        page.click("#detail-1 .detail-row.has-more:has-text('StatefulSet')")
        page.screenshot(path=OUT / "history.png", full_page=True)
        browser.close()
    print("wrote", ", ".join(sorted(p.name for p in OUT.glob("*.png"))))


if __name__ == "__main__":
    main()
