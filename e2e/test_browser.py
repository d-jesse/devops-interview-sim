"""Browser tests: the real pages, driven in a real browser, against the
real app with a stand-in grading model (see serve.py).

    pip install -r requirements-e2e.txt
    playwright install chromium        # or: export E2E_BROWSER_CHANNEL=chrome
    pytest e2e
"""

import re

from conftest import ADMIN

PUBLIC_PAGES = ["/", "/app", "/signin", "/history", "/status", "/privacy", "/reset"]


def run_interview(page, answers, grade_at_end=False):
    """Answer every dealt question with the given answers, in order, and
    stop on the results screen."""
    page.evaluate("localStorage.setItem('dis_tooltip_hide', '1')")
    page.click("#length-pills .pill:text-is('5')")
    if grade_at_end:
        page.click("#gradingmode-pills .pill:has-text('at the end')")
    page.click("#start-btn")
    page.wait_for_selector("#screen-interview:not(.hidden)")
    total = int(re.search(r"of (\d+)", page.inner_text("#progress-label")).group(1))
    for i in range(total):
        page.wait_for_selector("#answer-box:not([disabled])")
        page.fill("#answer-box", answers[i % len(answers)])
        page.click("#submit-btn")
        page.wait_for_selector("#next-btn:not(.hidden)")
        page.click("#next-btn")
    page.wait_for_selector("#screen-summary:not(.hidden) #summary-score")
    return total


def test_interview_is_graded_saved_and_reviewable_in_history(visitor):
    visitor.register("Alice")
    page = visitor.page
    total = run_interview(page, ["a strong answer", "a weak answer"])

    page.wait_for_selector("#summary-save-note:has-text('Saved to your history')")
    assert page.locator(".summary-row").count() == total
    expected = sum(9 if i % 2 == 0 else 2 for i in range(total)) / total
    assert page.inner_text("#summary-score") == f"{expected:.1f}"

    page = visitor.goto("/history")
    page.wait_for_selector(".attempt-card")
    assert page.inner_text(".attempt-score") == f"{expected:.1f}"
    assert "By topic, weakest first" in page.inner_text("#progress")

    page.click(".attempt-head")
    page.click(".detail-row.has-more >> nth=0")
    detail = page.inner_text(".detail-more >> nth=0")
    assert "a strong answer" in detail
    assert "Add the exact commands you would run." in detail

    # The study sheet lists what was missing from the weak answers only.
    study = page.inner_text("#study")
    assert "What you keep missing" in study
    weak = sum(1 for i in range(total) if i % 2)
    assert page.locator("#study .study-q").count() == weak
    assert page.locator("#study .study-q .detail-chip:has-text('9/10')").count() == 0
    # Printing one interview opens every answer out and hides the rest of the page.
    page.emulate_media(media="print")
    page.evaluate(
        "document.querySelector('.attempt-card').classList.add('print-target');"
        "document.body.classList.add('printing-one')"
    )
    assert page.locator(".print-target .detail-more:visible").count() == total
    assert not page.is_visible("#study") and not page.is_visible("#account")
    assert visitor.errors == []


def test_grade_at_the_end_waits_for_every_grade_before_showing_results(visitor):
    visitor.register("Bob")
    page = visitor.page
    total = run_interview(page, ["a strong answer"], grade_at_end=True)
    page.wait_for_selector("#summary-content:not(.hidden)")
    assert page.inner_text("#summary-score") == "9.0"
    assert page.locator(".summary-score-chip:has-text('9/10')").count() == total
    assert visitor.errors == []


def test_practice_link_preselects_the_weakest_topics(visitor):
    visitor.register("Carol")
    run_interview(visitor.page, ["a weak answer"])
    visitor.page.wait_for_selector("#summary-save-note:has-text('Saved')")

    page = visitor.goto("/history")
    href = page.get_attribute("a[href^='/app?topics=']", "href")
    wanted = href.split("=")[1].split(",")

    page = visitor.goto(href)
    page.wait_for_selector(".category-pill")
    assert page.locator(".category-pill.active").count() == len(wanted)


def test_signed_out_visitor_can_finish_an_interview_and_is_invited_to_sign_in(visitor):
    page = visitor.goto("/app")
    run_interview(page, ["a strong answer"])
    assert "Sign in" in page.inner_text("#summary-save-note")
    assert visitor.errors == []


def test_no_page_reports_an_error_or_a_blocked_script(visitor):
    for path in PUBLIC_PAGES:
        visitor.goto(path)
        visitor.page.wait_for_load_state("networkidle")
    assert visitor.errors == []


def test_pages_fit_a_phone_screen_without_sideways_scrolling(phone):
    phone.register("Dana")
    for path in PUBLIC_PAGES:
        page = phone.goto(path)
        page.wait_for_load_state("networkidle")
        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        assert overflow <= 0, f"{path} scrolls sideways by {overflow}px at 390px wide"


def test_regular_user_sees_no_trace_of_the_admin_page(visitor):
    visitor.register("Erin")
    page = visitor.page
    assert page.locator("#auth-bar a[href='/history']").count() == 1
    assert "Cheatsheet" not in page.content()
    assert page.locator("a[href='/admin']").count() == 0

    response = page.goto(visitor.base_url + "/admin")
    assert response.status == 404
    assert "Cheatsheet" not in page.content()


def test_admin_can_search_and_filter_the_cheatsheet(visitor):
    visitor.sign_in(ADMIN["email"], ADMIN["password"])
    page = visitor.page
    page.click("#auth-bar a[href='/admin']")
    page.wait_for_selector(".q-card")
    everything = page.locator(".q-card").count()

    page.fill("#search-box", "lsof")
    page.wait_for_function(f"() => document.querySelectorAll('.q-card').length < {everything}")
    assert page.locator(".q-card").count() == 1
    assert page.locator("mark").count() >= 1
    assert "#q=lsof" in page.url

    page.reload()
    page.wait_for_selector(".q-card")
    assert page.input_value("#search-box") == "lsof", "filters survive a reload"

    page.click("#clear-filters")
    page.click(".chip >> nth=0")
    shown = page.locator(".q-card").count()
    assert 0 < shown < everything
    assert visitor.errors == []


def test_review_mode_redeals_missed_questions_until_they_are_answered_well(visitor):
    visitor.register("Frank")
    page = visitor.page
    total = run_interview(page, ["a weak answer"])
    page.wait_for_selector("#summary-save-note:has-text('Saved')")

    page = visitor.goto("/history")
    page.click(f"a:has-text('Retry the {total} questions you missed')")
    page.wait_for_selector("#review-banner:not(.hidden)")
    assert f"{total} questions to retry" in page.inner_text("#review-banner")
    assert page.locator("#topic-picker").is_hidden()

    run_interview(page, ["a strong answer"])
    page.wait_for_selector("#summary-save-note:has-text('Saved')")

    page = visitor.goto("/history")
    page.wait_for_selector(".attempt-card")
    assert page.locator("a[href='/app?review=1']").count() == 0, "nothing left to retry"
    assert visitor.errors == []


def test_review_link_sends_a_signed_out_visitor_to_sign_in(visitor):
    page = visitor.goto("/app?review=1")
    page.wait_for_function("() => location.pathname === '/signin'")
    assert "review" in page.url


def test_sign_in_never_redirects_off_site(visitor):
    for hostile in ("//example.com", "/\\\\example.com", "https://example.com", "/\t/example.com/x"):
        visitor.sign_in_expecting("/app", next_value=hostile)
        visitor.context.clear_cookies()


def test_user_can_download_their_data_and_delete_their_account(visitor):
    visitor.register("Gina")
    page = visitor.page
    run_interview(page, ["a strong answer"])
    page.wait_for_selector("#summary-save-note:has-text('Saved')")

    page = visitor.goto("/history")
    page.wait_for_selector("#account:not(.hidden)")
    with page.expect_download() as download:
        page.click("a:has-text('Download my data')")
    assert download.value.suggested_filename == "devops-interview-sim-data.json"

    page.click("#delete-open")
    page.fill("#delete-email", "wrong@e2e.test")
    page.click("#delete-go")
    page.wait_for_selector("#delete-error:not(.hidden)")

    email = page.evaluate("() => fetch('/api/auth/me').then(r => r.json()).then(d => d.user.email)")
    page.fill("#delete-email", email)
    page.click("#delete-go")
    page.wait_for_function("() => location.pathname === '/'")

    page = visitor.goto("/history")
    page.wait_for_selector("#gate-signin-btn:not(.hidden)")


def test_skip_counts_as_one_and_goes_on_the_review_list(visitor):
    visitor.register("Hugo")
    page = visitor.page
    page.evaluate("localStorage.setItem('dis_tooltip_hide', '1')")
    page.click("#start-btn")
    page.wait_for_selector("#screen-interview:not(.hidden)")
    total = int(re.search(r"of (\d+)", page.inner_text("#progress-label")).group(1))

    page.click("#skip-btn")
    page.wait_for_selector("#next-btn:not(.hidden)")
    assert "1/10" in page.inner_text("#feedback-slot")
    assert "Skipped" in page.inner_text("#feedback-slot")
    page.click("#next-btn")
    for _ in range(total - 1):
        page.wait_for_selector("#answer-box:not([disabled])")
        page.fill("#answer-box", "a strong answer")
        page.click("#submit-btn")
        page.wait_for_selector("#next-btn:not(.hidden)")
        page.click("#next-btn")
    page.wait_for_selector("#summary-save-note:has-text('Saved')")

    page = visitor.goto("/history")
    page.wait_for_selector("a:has-text('Retry the question you missed')")
    assert visitor.errors == []


def test_time_limit_submits_what_was_typed_and_skips_an_empty_answer(visitor):
    page = visitor.goto("/app")
    page.evaluate("localStorage.setItem('dis_tooltip_hide', '1')")
    page.click("#timelimit-pills .pill:has-text('2 minutes')")
    # Two seconds instead of two minutes, so the test does not wait.
    page.evaluate("() => { timeLimitSec = 2; }")
    page.click("#start-btn")
    page.wait_for_selector("#q-timer:not(.hidden)")

    page.fill("#answer-box", "a strong answer")
    page.wait_for_selector("#next-btn:not(.hidden)", timeout=10000)
    assert "9/10" in page.inner_text("#feedback-slot")

    page.click("#next-btn")
    page.wait_for_selector("#next-btn:not(.hidden)", timeout=10000)
    assert "Skipped" in page.inner_text("#feedback-slot")
    assert visitor.errors == []


def test_interview_can_be_set_up_and_history_opened_from_the_keyboard(visitor):
    visitor.register("Ivy")
    page = visitor.page
    page.evaluate("localStorage.setItem('dis_tooltip_hide', '1')")

    # Option pills are real buttons that report their state.
    pills = page.locator(".pill")
    assert pills.count() > 0
    assert page.evaluate(
        "() => [...document.querySelectorAll('.pill')]"
        ".every(p => p.tagName === 'BUTTON' && p.hasAttribute('aria-pressed'))"
    )
    five = page.locator("#length-pills .pill:text-is('5')")
    five.focus()
    page.keyboard.press("Enter")
    assert five.get_attribute("aria-pressed") == "true"
    assert page.locator("#length-pills .pill[aria-pressed='true']").count() == 1

    run_interview(page, ["a strong answer"])
    page.wait_for_selector("#summary-save-note:has-text('Saved')")

    page = visitor.goto("/history")
    head = page.locator(".attempt-head").first
    head.focus()
    page.keyboard.press("Enter")
    assert head.get_attribute("aria-expanded") == "true"
    row = page.locator(".detail-row.has-more").first
    row.focus()
    page.keyboard.press("Space")
    assert page.locator(".detail-more").first.is_visible()
    assert visitor.errors == []


def test_admin_usage_tab_shows_activity(visitor, browser, base_url):
    from conftest import Session

    player = Session(browser, base_url, {"width": 1000, "height": 800})
    player.register("Jack")
    run_interview(player.page, ["a weak answer"])
    player.page.wait_for_selector("#summary-save-note:has-text('Saved')")
    player.context.close()

    visitor.sign_in(ADMIN["email"], ADMIN["password"], next_path="/admin")
    page = visitor.page
    page.click(".tab[data-tab='usage']")
    page.wait_for_selector("#usage .u-card")
    text = page.inner_text("#usage")
    assert "interviews saved" in text
    assert "Topics, hardest first" in text
    assert "@e2e.test" in text
    assert "#tab=usage" in page.url
    assert visitor.errors == []


def test_follow_up_question_can_be_answered_and_shows_in_history(visitor):
    visitor.register("Kim")
    page = visitor.page
    page.evaluate("localStorage.setItem('dis_tooltip_hide', '1')")
    page.click("#start-btn")
    page.wait_for_selector("#screen-interview:not(.hidden)")
    total = int(re.search(r"of (\d+)", page.inner_text("#progress-label")).group(1))

    page.fill("#answer-box", "a weak answer")
    page.click("#submit-btn")
    page.wait_for_selector("#follow-up")
    assert "How would you confirm that it worked?" in page.inner_text("#follow-up-q")
    page.fill("#follow-up-box", "a strong answer to the follow-up")
    page.click("#follow-up-btn")
    page.wait_for_selector(".follow-up-graded")
    assert "9/10" in page.inner_text("#follow-up-result")
    page.click("#next-btn")

    for _ in range(total - 1):
        page.wait_for_selector("#answer-box:not([disabled])")
        page.fill("#answer-box", "a strong answer")
        page.click("#submit-btn")
        page.wait_for_selector("#next-btn:not(.hidden)")
        # A strong answer leaves nothing to probe.
        assert page.locator("#follow-up").count() == 0
        page.click("#next-btn")
    page.wait_for_selector("#summary-save-note:has-text('Saved')")

    page = visitor.goto("/history")
    page.click(".attempt-head")
    page.click(".detail-row.has-more >> nth=0")
    detail = page.inner_text(".detail-more >> nth=0")
    assert "How would you confirm that it worked?" in detail
    assert "a strong answer to the follow-up" in detail
    assert visitor.errors == []


def test_interview_survives_a_reload(visitor):
    visitor.register("Lena")
    page = visitor.page
    page.evaluate("localStorage.setItem('dis_tooltip_hide', '1')")
    page.click("#start-btn")
    page.wait_for_selector("#screen-interview:not(.hidden)")
    total = int(re.search(r"of (\d+)", page.inner_text("#progress-label")).group(1))

    page.fill("#answer-box", "a strong answer")
    page.keyboard.press("Control+Enter")  # the submit shortcut
    page.wait_for_selector("#next-btn:not(.hidden)")
    page.click("#next-btn")
    page.wait_for_selector("#answer-box:not([disabled])")
    second_question = page.inner_text("#q-prompt")
    # Typed but not submitted: it must still be there after the reload.
    page.fill("#answer-box", "half an answer, not sent yet")

    page.reload()
    page.wait_for_selector("#resume-banner:not(.hidden)")
    assert f"1 of {total} questions answered" in page.inner_text("#resume-banner")
    page.click("#resume-btn")
    page.wait_for_selector("#screen-interview:not(.hidden)")
    assert page.inner_text("#progress-label") == f"Question 2 of {total}"
    assert page.inner_text("#q-prompt") == second_question
    assert page.input_value("#answer-box") == "half an answer, not sent yet"

    for later in range(total - 1):
        page.wait_for_selector("#answer-box:not([disabled])")
        if later:
            # A draft belongs to one question: the next one starts empty.
            assert page.input_value("#answer-box") == ""
        page.fill("#answer-box", "a weak answer")
        page.click("#submit-btn")
        page.wait_for_selector("#next-btn:not(.hidden)")
        page.click("#next-btn")
    page.wait_for_selector("#summary-save-note:has-text('Saved')")
    # The answer given before the reload is in the result.
    assert page.locator(".summary-row").count() == total
    assert page.locator(".summary-score-chip:has-text('9/10')").count() == 1

    # Finished, so nothing is offered next time.
    page.goto(visitor.base_url + "/app")
    page.wait_for_selector(".category-pill")
    page.wait_for_timeout(400)
    assert page.locator("#resume-banner").is_hidden()
    assert visitor.errors == []


def test_unfinished_interview_can_be_discarded(visitor):
    page = visitor.goto("/app")
    page.evaluate("localStorage.setItem('dis_tooltip_hide', '1')")
    page.click("#start-btn")
    page.wait_for_selector("#screen-interview:not(.hidden)")
    page.reload()
    page.wait_for_selector("#resume-banner:not(.hidden)")
    page.click("#resume-discard-btn")
    page.reload()
    page.wait_for_selector(".category-pill")
    page.wait_for_timeout(400)
    assert page.locator("#resume-banner").is_hidden()


def test_enter_submits_the_sign_in_form(visitor):
    # Fields are labelled for screen readers and password managers.
    page = visitor.goto("/signin?next=/history")
    assert page.locator("label[for='email']").count() == 1
    assert page.get_attribute("#password", "autocomplete") == "current-password"
    page.click("#switch-link")
    assert page.get_attribute("#password", "autocomplete") == "new-password"
    page.click("#switch-link")

    page.fill("#email", ADMIN["email"])
    page.fill("#password", ADMIN["password"])
    page.keyboard.press("Enter")
    page.wait_for_function("() => location.pathname === '/history'")
    assert visitor.errors == []


def test_grader_outage_is_explained_and_the_interview_can_still_be_taken(browser, offline_url):
    from conftest import Session

    visitor = Session(browser, offline_url, {"width": 1000, "height": 800})
    try:
        page = visitor.goto("/app")
        page.evaluate("localStorage.setItem('dis_tooltip_hide', '1')")
        page.wait_for_selector("#grader-notice:not(.hidden)")
        assert "offline" in page.inner_text("#grader-notice")

        page.click("#start-btn")
        page.wait_for_selector("#answer-box:not([disabled])")
        page.fill("#answer-box", "an answer I do not want to retype")
        page.click("#submit-btn")
        # Accepted for later rather than refused: the interview goes on.
        page.wait_for_selector("#next-btn:not(.hidden)")
        assert "saved and will be graded" in page.inner_text("#feedback-slot")
        page.click("#next-btn")
        # Skipping does not need the grader at all.
        page.wait_for_selector("#answer-box:not([disabled])")
        page.click("#skip-btn")
        page.wait_for_selector("#next-btn:not(.hidden)")
        assert "Skipped" in page.inner_text("#feedback-slot")

        page = visitor.goto("/status")
        page.wait_for_function("() => document.getElementById('headline').textContent.includes('offline')")
        assert page.inner_text("#grader-state").strip() == "Offline"
        assert page.inner_text("#app-state").strip() == "Operational"
    finally:
        visitor.context.close()
    assert visitor.errors == []


def test_answers_given_during_an_outage_are_graded_when_the_grader_returns(visitor):
    import urllib.request

    def control(path):
        urllib.request.urlopen(urllib.request.Request(visitor.base_url + path, method="POST"), timeout=10)

    visitor.register("Mona")
    page = visitor.page
    page.evaluate("localStorage.setItem('dis_tooltip_hide', '1')")
    page.click("#start-btn")
    page.wait_for_selector("#screen-interview:not(.hidden)")
    total = int(re.search(r"of (\d+)", page.inner_text("#progress-label")).group(1))
    try:
        control("/__e2e__/grader/offline")
        for i in range(total):
            page.wait_for_selector("#answer-box:not([disabled])")
            page.fill("#answer-box", "a strong answer")
            page.click("#submit-btn")
            page.wait_for_selector("#next-btn:not(.hidden)")
            if i == 0:
                assert "saved and will be graded" in page.inner_text("#feedback-slot")
            page.click("#next-btn")

        page.wait_for_selector("#summary-waiting-note:not(.hidden)")
        assert page.locator(".summary-score-chip:has-text('Waiting')").count() == total
        page.wait_for_selector("#summary-save-note:has-text('Saved')")

        # History shows the interview with its answers still waiting.
        other = visitor.context.new_page()
        other.goto(visitor.base_url + "/history")
        other.wait_for_selector(".attempt-card")
        assert f"{total} waiting for the grader" in other.inner_text(".attempt-meta")
    finally:
        control("/__e2e__/grader/online")

    control("/__e2e__/drain")
    # The summary page checks back on a timer; ask it to check now.
    page.evaluate("() => refreshWaitingAnswers()")
    page.wait_for_function(
        "n => document.querySelectorAll('.summary-score-chip.good').length === n", arg=total
    )
    assert page.inner_text("#summary-score") == "9.0"
    assert page.locator("#summary-waiting-note").is_hidden()

    other.reload()
    other.wait_for_selector(".attempt-card")
    assert other.inner_text(".attempt-score") == "9.0"
    assert "waiting for the grader" not in other.inner_text(".attempt-meta")
    assert [e for e in visitor.errors if "503" not in e] == []


def test_signing_in_after_finishing_saves_the_interview(visitor):
    page = visitor.goto("/app")
    total = run_interview(page, ["a strong answer"])
    page.click("#summary-save-note a:has-text('create an account')")
    page.fill("#name", "Nell")
    page.fill("#email", f"nell-{total}-{id(page)}@e2e.test")
    page.fill("#password", "correct-horse-battery")
    page.click("#submit-btn")
    page.wait_for_function("() => location.pathname === '/app'")
    # Offered, not done silently: the person signing in may not be the
    # person who took it.
    page.wait_for_selector("#resume-banner:has-text('You finished an interview before signing in')")
    page.click("#resume-btn")
    page.wait_for_selector("#resume-banner:has-text('Saved.')")

    page = visitor.goto("/history")
    page.wait_for_selector(".attempt-card")
    assert page.inner_text(".attempt-score") == "9.0"
    # And it is not offered or saved again.
    page = visitor.goto("/app")
    page.wait_for_selector("#auth-bar .user-chip")
    page.wait_for_timeout(400)
    assert page.locator("#resume-banner").is_hidden()
    assert visitor.errors == []


def test_starting_another_interview_stops_watching_the_previous_one(visitor):
    import urllib.request

    def control(path):
        urllib.request.urlopen(urllib.request.Request(visitor.base_url + path, method="POST"), timeout=10)

    visitor.register("Opal")
    page = visitor.page
    try:
        control("/__e2e__/grader/offline")
        run_interview(page, ["a strong answer"])
        page.wait_for_selector("#summary-waiting-note:not(.hidden)")
        assert page.evaluate("() => waitingTimer !== null")
    finally:
        control("/__e2e__/grader/online")

    page.click("#restart-btn")
    assert page.evaluate("() => waitingTimer === null")
    page.click("#start-btn")
    page.wait_for_selector("#answer-box:not([disabled])")
    control("/__e2e__/drain")
    # A check left over from the first interview must not end this one.
    page.evaluate("() => refreshWaitingAnswers()")
    page.wait_for_timeout(300)
    assert page.locator("#screen-interview").is_visible()
    assert page.locator("#screen-summary").is_hidden()


DISK = "The disk that keeps filling"
CERT = "The certificate nobody renewed"


def start_scenario(page, seen=(CERT,)):
    """Start a scenario interview; by default the three-part disk one."""
    page.evaluate(
        "seen => { localStorage.setItem('dis_tooltip_hide', '1');"
        " localStorage.setItem('dis_seen_scenarios_v1', JSON.stringify(seen)); }",
        list(seen),
    )
    page.click("#mode-pills .pill:has-text('Incident scenario')")
    page.click("#start-btn")
    page.wait_for_selector("#screen-interview:not(.hidden)")


def answer_part(page, text):
    page.wait_for_selector("#answer-box:not([disabled])")
    page.fill("#answer-box", text)
    page.click("#submit-btn")
    page.wait_for_selector("#next-btn:not(.hidden)")


def test_scenario_unfolds_one_part_at_a_time_and_is_saved(visitor):
    visitor.register("Sam")
    page = visitor.page
    page.wait_for_selector("#mode-pills .pill")
    page.click("#mode-pills .pill:has-text('Incident scenario')")
    # Options that do not apply to a scenario are put away.
    assert not page.is_visible("#length-pills") and not page.is_visible("#category-toggles")
    assert not page.is_visible("#gradingmode-pills") and page.is_visible("#timelimit-pills")
    assert page.inner_text("#start-btn") == "Start scenario"

    start_scenario(page)
    assert page.inner_text("#progress-label") == "Part 1 of 3"
    assert DISK.lower() in page.inner_text("#q-category").lower()
    assert "97 percent" in page.inner_text("#scenario-log")
    assert page.locator(".scenario-entry").count() == 1
    # What comes next is not on the page until it is reached.
    assert "log rotation" not in page.content() and "40 GB" not in page.content()
    assert "41 percent" not in page.content()

    answer_part(page, "a weak answer")
    # The stand-in grader offers a follow-up for a weak answer; in a
    # scenario the next part takes its place.
    assert page.locator("#follow-up").count() == 0
    assert page.inner_text("#next-btn") == "Continue →"
    page.click("#next-btn")
    assert page.inner_text("#progress-label") == "Part 2 of 3"
    assert "log rotation job" in page.inner_text(".scenario-entry.latest")
    assert "40 GB" not in page.content()

    answer_part(page, "a strong answer")
    page.click("#next-btn")
    assert page.locator(".scenario-entry").count() == 3
    assert "40 GB" in page.inner_text(".scenario-entry.latest")
    answer_part(page, "a strong answer")
    assert page.inner_text("#next-btn") == "See results →"
    page.click("#next-btn")

    page.wait_for_selector("#summary-save-note:has-text('Saved to your history')")
    assert page.inner_text("#summary-score") == f"{(2 + 9 + 9) / 3:.1f}"
    assert DISK in page.inner_text("#summary-score-label")
    assert [t.lower() for t in page.locator(".summary-cat").all_inner_texts()] == ["part 1", "part 2", "part 3"]
    # With every part answered, the candidate is told how it ended.
    assert "dropped to 41 percent" in page.inner_text("#summary-debrief")

    page = visitor.goto("/history")
    page.wait_for_selector(".attempt-card")
    assert f"Scenario: {DISK} · 3 parts" in page.inner_text(".attempt-meta")
    assert "Incident scenarios" in page.inner_text("#progress")
    # The scenario is listed with its result, and only because it was played.
    assert DISK in page.inner_text(".scenario-row") and "6.7" in page.inner_text(".scenario-row")
    assert CERT not in page.inner_text("#progress")
    assert page.locator("a[href='/app?mode=scenario']").count() == 1
    page.click(".attempt-head")
    page.click(".detail-row.has-more >> nth=1")
    assert "log rotation job" in page.inner_text(".detail-more >> nth=1")
    assert "dropped to 41 percent" in page.inner_text(".attempt-debrief")
    # A scenario is not a topic the picker offers, so it is never in the practice link.
    assert page.locator("a[href*='incident-scenarios']").count() == 0
    assert visitor.errors == []


def test_scenario_survives_a_reload_and_the_next_one_is_different(visitor):
    page = visitor.goto("/app")
    page.wait_for_selector("#mode-pills .pill")
    start_scenario(page)
    answer_part(page, "a strong answer")

    page.reload()
    page.wait_for_selector("#resume-banner:not(.hidden)")
    assert "1 of 3 parts answered" in page.inner_text("#resume-detail")
    page.click("#resume-btn")
    assert page.inner_text("#progress-label") == "Part 2 of 3"
    assert page.locator(".scenario-entry").count() == 2
    answer_part(page, "a strong answer")
    page.click("#next-btn")
    answer_part(page, "a strong answer")
    page.click("#next-btn")
    page.wait_for_selector("#screen-summary:not(.hidden) #summary-score")
    assert page.inner_text("#summary-score") == "9.0"

    # The browser remembers which scenarios it has seen.
    page.click("#restart-btn")
    page.click("#start-btn")
    page.wait_for_selector("#screen-interview:not(.hidden)")
    assert CERT.lower() in page.inner_text("#q-category").lower()
    assert page.inner_text("#progress-label") == "Part 1 of 2"
    assert visitor.errors == []


def test_scenario_link_opens_with_the_scenario_chosen_and_fits_a_phone(phone):
    page = phone.goto("/app?mode=scenario")
    page.wait_for_selector("#mode-pills .pill.active:has-text('Incident scenario')")
    assert page.inner_text("#start-btn") == "Start scenario"
    start_scenario(page)
    answer_part(page, "a weak answer")
    page.click("#next-btn")
    page.wait_for_selector(".scenario-entry.latest")
    overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0


def test_landing_page_offers_the_scenario_where_it_is_available(visitor):
    page = visitor.goto("/")
    page.wait_for_selector("#scenario-card:not(.hidden)")
    page.click("#scenario-card a")
    page.wait_for_selector("#mode-pills .pill.active:has-text('Incident scenario')")
    assert visitor.errors == []


FAKE_SPEECH = """
window.SpeechRecognition = class {
  start() { window.__speech = this; }
  stop() { if (this.onend) this.onend(); }
};
window.__say = (text) => {
  const results = [[{ transcript: text }]];
  results[0].isFinal = true;
  window.__speech.onresult({ resultIndex: 0, results });
};
"""


def test_dictation_types_what_is_said_and_stops_when_the_answer_is_sent(visitor):
    page = visitor.page
    page.add_init_script(FAKE_SPEECH)
    page.goto(visitor.base_url + "/app")
    page.evaluate("localStorage.setItem('dis_tooltip_hide', '1')")
    page.click("#start-btn")
    page.wait_for_selector("#answer-box:not([disabled])")

    page.fill("#answer-box", "First I would check the logs.")
    page.click("#dictate-btn")
    assert page.get_attribute("#dictate-btn", "aria-pressed") == "true"
    # The note about where the audio goes is shown while listening.
    assert "receives only the text" in page.inner_text("#dictate-note")
    page.evaluate("window.__say('then a strong answer about lsof')")
    assert page.input_value("#answer-box") == "First I would check the logs. then a strong answer about lsof"

    page.click("#submit-btn")
    page.wait_for_selector("#next-btn:not(.hidden)")
    assert page.get_attribute("#dictate-btn", "aria-pressed") == "false"
    assert page.is_hidden("#dictate-btn") and page.is_hidden("#dictate-note")
    assert visitor.errors == []


def test_no_dictate_button_where_the_browser_cannot_do_it(visitor):
    page = visitor.page
    page.add_init_script("delete window.SpeechRecognition; delete window.webkitSpeechRecognition;")
    page.goto(visitor.base_url + "/app")
    page.evaluate("localStorage.setItem('dis_tooltip_hide', '1')")
    page.click("#start-btn")
    page.wait_for_selector("#answer-box:not([disabled])")
    assert page.is_hidden("#dictate-btn")
