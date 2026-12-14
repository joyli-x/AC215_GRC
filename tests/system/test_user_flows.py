"""Browser system tests: Playwright drives the real page at http://localhost:3000.

The stack is the CI one (docs/TESTING.md): nginx frontend → real api-service → postgres, with
audio, visual and interview-rag in MOCK=1. No GCP key, no camera: answers are uploaded as a tiny
.webm file through the "Upload a video" tab, which takes the same /analyze path as a recording.

Each test gets a fresh browser context, so a fresh localStorage and a new grc_learner cookie:
the saved history it sees is its own.

Run (stack already up):
    cd tests
    uv run --with pytest --with pytest-playwright --with httpx playwright install --with-deps chromium
    uv run --with pytest --with pytest-playwright --with httpx pytest system/test_user_flows.py -m system -v
Settings: FRONTEND_URL (default http://localhost:3000). Screenshots go to tests/system/screenshots/.
"""
import copy
import os
import re
import uuid
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.system

FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:3000").rstrip("/")
SHOTS = Path(__file__).parent / "screenshots"
ANALYZE_TIMEOUT = 120_000           # mocked services answer fast; real-ish gateway still uploads and merges

JD = "Backend engineer building reliable Python APIs with a small product team."
CV = "Built a Python backend for course scheduling; led the migration to Postgres."


@pytest.fixture
def clip(tmp_path) -> Path:
    """A small .webm file. The mocked audio/visual services don't decode it."""
    p = tmp_path / "answer.webm"
    p.write_bytes(b"\x1aE\xdf\xa3" + b"mock-recording" * 64)
    return p


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args):
    # Chromium's built-in fake camera and microphone, so recording in the browser can be tested.
    return {**browser_type_launch_args,
            "args": ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"]}


def open_app(page: Page) -> Page:
    page.set_default_timeout(30_000)
    # The live eye-contact hint loads MediaPipe from public CDNs. Block them so every test sees the same
    # thing whether or not CI has internet: the hint says it couldn't load and recording carries on.
    for cdn in ("https://cdn.jsdelivr.net/**", "https://storage.googleapis.com/**"):
        page.route(cdn, lambda route: route.abort("internetdisconnected"))
    page.goto(FRONTEND_URL + "/")
    expect(page.locator("#view-practice")).to_be_visible()
    return page


@pytest.fixture
def app(page: Page) -> Page:
    return open_app(page)


def shot(page: Page, name: str):
    SHOTS.mkdir(exist_ok=True)
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


def no_rounds(page: Page):
    """Turn practice rounds off, so Home lists untracked questions (POST /questions). Whether rounds work
    depends on the stack: CI runs the real api-service against the mocked question bank, so they do;
    api-service with MOCK=1 answers 502. Tests about other flows shouldn't depend on that."""
    def handle(route):
        if route.request.method == "POST":
            return route.fulfill(status=503, json={"detail": "practice rounds turned off for this test"})
        return route.fallback()
    page.route("**/api/practice-rounds", handle)


def choose_first_question(page: Page):
    no_rounds(page)
    page.click("#opt-jd-toggle")                     # Home: the "match a question to a job" card opens
    page.fill("#jd", JD)
    page.fill("#cv", CV)
    page.click("#q-go")
    first = page.locator("#q-list .qitem").first
    expect(first).to_be_visible(timeout=60_000)
    text = first.locator("p").first.inner_text()
    first.get_by_role("button", name="Answer this").click()
    expect(page.locator("#view-record")).to_be_visible()
    expect(page.locator("#q-chosen-text")).to_have_text(text)
    return text


def upload_and_analyze(page: Page, clip: Path):
    page.click("#tab-upload")
    page.set_input_files("#file", str(clip))
    expect(page.locator("#go")).to_be_enabled()
    page.click("#go")
    expect(page.locator("#view-results")).to_be_visible(timeout=ANALYZE_TIMEOUT)


@pytest.mark.parametrize("proto, hsts", [("https", "max-age=31536000"), ("http", None)])
def test_https_visits_are_told_to_stay_on_https(proto, hsts):
    """Audit: on GKE the page was also served over plain http, where the identity cookie goes out without Secure.
    Behind https the frontend now sends HSTS, on the page and on /api; plain http (compose) gets none."""
    import httpx
    for path in ("/", "/api/health"):
        reply = httpx.get(FRONTEND_URL + path, headers={"X-Forwarded-Proto": proto}, timeout=30)
        assert reply.headers.get("strict-transport-security") == hsts, path


def test_health_pill_shows_api_reachable(app: Page):
    # "starting" is a scaled-to-zero service waking up (GET /health), not an outage
    expect(app.locator("#pill-text")).to_have_text(re.compile(r"API · (ok|.* (down|starting))"))
    expect(app.locator("#pill-text")).not_to_have_text("API · unreachable")


def test_analyze_stays_disabled_until_an_answer_is_chosen(app: Page, tmp_path):
    app.click("#q-skip")
    expect(app.locator("#view-record")).to_be_visible()
    expect(app.locator("#go")).to_be_disabled()
    bad = tmp_path / "notes.txt"
    bad.write_text("not a video")
    app.click("#tab-upload")
    app.set_input_files("#file", str(bad))
    expect(app.locator("#err")).to_contain_text("isn't supported")
    expect(app.locator("#go")).to_be_disabled()


def test_question_record_results_retry_progress(app: Page, clip: Path):
    """The primary flow: pick a question → answer → results → retry → see it on Progress."""
    question = choose_first_question(app)
    upload_and_analyze(app, clip)
    expect(app.locator("#re-q")).to_have_text(question)
    expect(app.locator("#re-sid")).to_contain_text("session ")
    # content: graded scores, or a clear reason why not; never an empty box
    expect(app.locator("#re-content")).not_to_be_empty()
    # exercises: at least one card, or the explicit "nothing stands out" state
    expect(app.locator("#re-exercises .exercise, #re-exercises .placeholder").first).to_be_visible()
    # the answer was saved to this browser's history (no "wasn't saved" notice)
    expect(app.locator("#re-notices")).not_to_contain_text("wasn't saved")
    first_sid = app.locator("#re-sid").inner_text().removeprefix("session ")
    shot(app, "1_results")

    # retry the same question on its own page, then a before/after comparison
    app.click("#re-retry")
    expect(app.locator("#view-retry")).to_be_visible()
    expect(app.locator("#view-practice")).to_be_hidden()
    expect(app.locator("#retry-q")).to_have_text(question)
    expect(app.locator("#retry-last-body")).not_to_be_empty()        # last time's numbers
    shot(app, "2a_retry_page")
    upload_and_analyze(app, clip)
    expect(app.locator("#re-compare")).to_be_visible()
    expect(app.locator("#re-attempt")).to_have_text("attempt 2")
    expect(app.locator("#cmp-rows tr").first).to_be_visible()
    retry_sid = app.locator("#re-sid").inner_text().removeprefix("session ")
    assert retry_sid != first_sid
    shot(app, "2_retry_compared")

    # Progress: two saved answers, the retry marked, metric cards drawn
    app.click("nav button[data-view=progress]")
    expect(app.locator("#hist-rows tr")).to_have_count(2)
    expect(app.locator("#pg-sub")).to_contain_text("2 saved answers")
    expect(app.locator("#hist-rows .tag", has_text="retry")).to_have_count(1)
    expect(app.locator("#pg-metrics .metric").first).to_be_visible()
    shot(app, "3_progress")

    # reopen the first answer from history
    app.locator("#hist-rows tr").last.get_by_role("button").click()
    expect(app.locator("#view-results")).to_be_visible()
    expect(app.locator("#re-sid")).to_have_text("session " + first_sid)


def test_exercise_starts_a_retry_with_a_goal(app: Page, clip: Path):
    """The mocked grader always scores specificity below 5/5, so the gateway's picks (POST /sessions/{id}/followups)
    start with a content exercise that carries a goal; it opens the retry page and the retry is checked against it."""
    choose_first_question(app)
    upload_and_analyze(app, clip)
    expect(app.locator("#re-exercises")).to_have_attribute("data-source", "api")
    cards = app.locator("#re-exercises .exercise:not(.optional)")
    expect(cards.first).to_be_visible()
    expect(cards.first.locator(".goal")).to_contain_text("Goal:")
    cards.first.locator(".btn:not(.ex-drill)").click()
    expect(app.locator("#view-retry")).to_be_visible()
    expect(app.locator("#retry-goal")).to_contain_text("Goal:")
    upload_and_analyze(app, clip)
    expect(app.locator("#re-goal-check .goal-line").first).to_be_visible()
    expect(app.locator("#goal-hero")).to_be_visible()
    expect(app.locator("#goal-head")).not_to_be_empty()
    shot(app, "2b_exercise_result")
    # the mocked grade never meets the goal: "Keep going" opens the exercise again on a new question
    expect(app.locator("#goal-pop")).to_be_visible()
    first_q = app.locator("#re-q").text_content()
    app.click("#goal-keep")
    expect(app.locator("#goal-pop")).to_be_hidden()
    expect(app.locator("#view-retry")).to_be_visible()
    expect(app.locator("#retry-attempt")).to_have_text("attempt 3")
    expect(app.locator("#retry-q")).not_to_have_text(first_q or "")
    expect(app.locator("#view-results")).to_have_attribute("data-behind", "")   # still drawn behind the popup


# ---------- next steps: the page's own picks (logic.js localFollowups), when the gateway has none ----------
def _graded(result: dict) -> dict:
    """The rubric block of an /analyze result (the same lookup as logic.js graded)."""
    e = result["evaluation"]
    return e["evaluation"] if isinstance(e.get("evaluation"), dict) else e


def _answers_with_fillers(page: Page, fillers: list[int]) -> list[dict]:
    """Let each /api/analyze call run for real (the gateway saves it to this browser's history), then edit
    the reply so the page's picks are known: every rubric score 5/5, no interviewer follow-up, a 30 s answer
    at 140 wpm with no long pauses, eye contact on camera, and the next filler count from `fillers`.
    localFollowups then has exactly one thing to pick: "fillers under 3" when the count is 3 or more.
    The gateway's own picks come from the saved, unedited result, so POST /sessions/{id}/followups answers 404
    here, as for a result it no longer holds: the page then uses its own picks.
    Returns the edited replies, in order."""
    left, served = list(fillers), []
    page.route(re.compile(r".*/api/sessions/[^/]+/followups$"),
               lambda route: route.fulfill(status=404, json={"detail": "The saved analysis for this session is no longer available."}))

    def handle(route):
        r = route.fetch()
        if not r.ok:                      # pass the failure on: the page shows it and the test fails there
            return route.fulfill(response=r)
        body = r.json()
        g = _graded(body)
        g["scores"] = dict.fromkeys(g["scores"], 5)
        g["recommended_follow_up"] = None
        body["audio"]["duration_s"] = 30.0
        n = left.pop(0) if left else fillers[-1]
        body["audio"]["metrics"].update(filler_count=n, long_pause_count=0, speaking_rate_wpm=140.0)
        for w in body["visual"]["windows"]:
            w.update(face_visible=True, gaze_on_camera_ratio=0.9)
        served.append(body)
        route.fulfill(response=r, json=body)
    page.route("**/api/analyze", handle)
    return served


def _watch_followup_calls(page: Page) -> list[str]:
    """Every request to a /followups URL (the page asks the gateway once per saved answer it shows)."""
    urls = []
    page.on("request", lambda req: urls.append(req.url) if "/followups" in req.url else None)
    return urls


def test_next_steps_are_the_pages_own_filler_goal_and_the_retry_checks_it(app: Page, clip: Path):
    """6 fillers → the page's own pick is "Cut the filler words" with the goal fillers under 3; the retry page
    shows that goal and its tips; a retry with 4 fillers is checked against it: not met, but closer."""
    asked = _watch_followup_calls(app)
    _answers_with_fillers(app, [6, 4])
    choose_first_question(app)
    upload_and_analyze(app, clip)
    expect(app.locator("#re-exercises")).to_have_attribute("data-source", "local")
    cards = app.locator("#re-exercises .exercise")
    expect(cards).to_have_count(1)
    expect(cards.first.locator("h3")).to_have_text("Cut the filler words")
    expect(cards.first.locator(".goal")).to_have_text("Goal: fillers under 3 (now 6)")

    cards.first.locator(".btn:not(.ex-drill)").click()
    expect(app.locator("#view-retry")).to_be_visible()
    expect(app.locator("#retry-title")).to_have_text("Cut the filler words")
    expect(app.locator("#retry-goal")).to_have_text("Goal: fillers under 3 (now 6)")
    expect(app.locator("#retry-tips li").first).to_be_visible()
    shot(app, "2c_exercise_page")
    upload_and_analyze(app, clip)
    line = app.locator("#re-goal-check .goal-line").first
    expect(line).to_have_class(re.compile(r"\bmissed\b"))
    expect(line).to_contain_text("○ not yet")
    expect(line).to_contain_text("Fillers: 6 → 4 (goal: fillers under 3)")
    expect(app.locator("#goal-head")).to_have_text("Not yet, but closer.")
    expect(app.locator("#re-attempt")).to_have_text("attempt 2")       # saved as a retry of the first answer
    assert len(asked) == 2, asked                                      # once per answer; both 404: own picks


def test_nothing_to_fix_says_so(app: Page, clip: Path):
    """No weak area (all 5/5, 0 fillers, steady pace, on camera) and no picks from the gateway: no exercise and
    the explicit "nothing stands out" state."""
    asked = _watch_followup_calls(app)
    _answers_with_fillers(app, [0])
    choose_first_question(app)
    upload_and_analyze(app, clip)
    box = app.locator("#re-exercises")
    expect(box).to_have_attribute("data-source", "local")
    expect(box.locator(".exercise")).to_have_count(0)
    expect(box.locator(".placeholder")).to_have_text(re.compile(r"^Nothing stands out to fix in this answer\."))
    assert len(asked) == 1, asked


def test_leaving_the_retry_page_drops_the_retry(app: Page, clip: Path):
    """Back to results, then a normal answer from Practice: not saved as a retry. An answered question
    isn't offered as "ready" on Home again; picking it from Home's list answers it afresh."""
    question = choose_first_question(app)
    upload_and_analyze(app, clip)
    app.click("#re-retry")
    expect(app.locator("#view-retry")).to_be_visible()
    app.click("#retry-back")
    expect(app.locator("#view-results")).to_be_visible()
    app.click("nav button[data-view=practice]")
    expect(app.locator("#q-continue")).to_be_hidden()
    app.locator("#q-list .qitem", has_text=question).get_by_role("button", name="Answer this").click()
    expect(app.locator("#q-chosen-text")).to_have_text(question)
    upload_and_analyze(app, clip)
    expect(app.locator("#re-compare")).to_be_hidden()
    app.click("nav button[data-view=progress]")
    expect(app.locator("#hist-rows tr")).to_have_count(2)
    expect(app.locator("#hist-rows .tag", has_text="retry")).to_have_count(0)


def test_failed_retry_upload_stays_on_the_retry_page(app: Page, clip: Path):
    choose_first_question(app)
    upload_and_analyze(app, clip)
    app.click("#re-retry")
    app.click("#tab-upload")
    app.set_input_files("#file", str(clip))
    app.route("**/api/analyze", lambda route: route.abort("connectionrefused"))
    app.click("#go")
    expect(app.locator("#view-retry")).to_be_visible()
    expect(app.locator("#err-retry")).to_be_visible()
    app.unroute("**/api/analyze")
    app.click("#err-retry")
    expect(app.locator("#re-attempt")).to_have_text("attempt 2", timeout=ANALYZE_TIMEOUT)


def test_progress_empty_state_for_a_new_browser(app: Page):
    app.click("nav button[data-view=progress]")
    expect(app.locator("#pg-empty")).to_be_visible()
    expect(app.locator("#pg-history")).to_be_hidden()
    shot(app, "4_progress_empty")


def test_an_answer_stays_in_this_browsers_history_and_no_other(app: Page, clip: Path, browser, browser_context_args):
    """The TF's bug: an answer analysed here must show on Progress (history table and metrics) in the same
    browser, also after a reload, because /analyze and /sessions now share one identity (the grc_learner
    cookie). A second, fresh browser has its own cookie and sees none of it."""
    question = f"Tell me about a launch that slipped ({uuid.uuid4().hex[:8]})."
    app.click("#opt-own-toggle")
    app.fill("#own-q", question)
    app.click("#own-q-go")
    upload_and_analyze(app, clip)
    expect(app.locator("#re-notices")).not_to_contain_text("wasn't saved")
    sid = app.locator("#re-sid").inner_text().removeprefix("session ")
    me = app.request.get(FRONTEND_URL + "/api/me").json()["id"]

    app.reload()                                       # nothing kept in page memory; only the cookie
    expect(app.locator("#view-practice")).to_be_visible()
    app.click("nav button[data-view=progress]")
    rows = app.locator("#hist-rows tr")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text(question)
    expect(app.locator("#pg-sub")).to_have_text("1 saved answer in this browser.")
    expect(app.locator("#pg-metrics .metric").first).to_be_visible()
    rows.first.get_by_role("button").click()
    expect(app.locator("#view-results")).to_be_visible()
    expect(app.locator("#re-sid")).to_have_text("session " + sid)
    expect(app.locator("#re-q")).to_have_text(question)
    shot(app, "4b_history_after_reload")

    other_context = browser.new_context(**browser_context_args)
    try:
        other = open_app(other_context.new_page())
        assert other.request.get(FRONTEND_URL + "/api/me").json()["id"] != me, "a fresh browser got the same identity"
        other.click("nav button[data-view=progress]")
        expect(other.locator("#pg-empty")).to_be_visible()
        expect(other.locator("#pg-history")).to_be_hidden()
        assert other.request.get(FRONTEND_URL + "/api/sessions").json() == {"sessions": [], "total": 0}
        assert other.request.get(FRONTEND_URL + f"/api/sessions/{sid}").status == 404
    finally:
        other_context.close()


def test_failed_upload_keeps_the_answer_and_retries(app: Page, clip: Path):
    app.click("#q-skip")
    app.click("#tab-upload")
    app.set_input_files("#file", str(clip))
    app.route("**/api/analyze", lambda route: route.abort("connectionrefused"))
    app.click("#go")
    expect(app.locator("#err")).to_contain_text("Couldn't reach the server")
    expect(app.locator("#err-retry")).to_be_visible()
    expect(app.locator("#go")).to_be_enabled()          # the answer is still there
    shot(app, "5_upload_failed")
    app.unroute("**/api/analyze")
    app.click("#err-retry")
    expect(app.locator("#view-results")).to_be_visible(timeout=ANALYZE_TIMEOUT)
    expect(app.locator("#re-sid")).to_contain_text("session ")
    expect(app.locator("#err")).to_be_hidden()


def _serve_result(page: Page, change):
    """Answer /api/analyze with the sample result, edited by `change`, to reach rare states."""
    sample = page.request.get(FRONTEND_URL + "/api/sample").json()
    sample.pop("sample", None)

    def handle(route):
        body = copy.deepcopy(sample)
        body["session_id"] = "uitest_state"
        change(body)
        route.fulfill(json=body)
    page.route("**/api/analyze", handle)


def test_no_face_says_we_could_not_see_you(app: Page, clip: Path):
    def no_face(r):
        for w in r["visual"]["windows"]:
            w.update(face_visible=False, gaze_on_camera_ratio=None, head_pose=None, expression_variation=None)
    _serve_result(app, no_face)
    app.click("#q-skip")
    upload_and_analyze(app, clip)
    expect(app.locator("#re-face-na")).to_contain_text("We couldn't see your face")
    expect(app.locator("#re-face")).to_be_hidden()
    expect(app.locator("#re-face-na")).not_to_contain_text("0%")
    shot(app, "6_no_face")


def test_partial_result_names_what_is_missing(app: Page, clip: Path):
    def visual_down(r):
        r.update(visual=None, status="partial", unavailable=[{"service": "visual", "detail": "timed out"}])
    _serve_result(app, visual_down)
    app.click("#q-skip")
    upload_and_analyze(app, clip)
    expect(app.locator("#re-notices")).to_contain_text("Eye-contact feedback unavailable for this answer")
    expect(app.locator("#re-speech")).to_be_visible()      # the rest still shows
    shot(app, "7_partial")


def test_lighting_problems_come_with_a_fix(app: Page, clip: Path):
    """Video quality flags from the visual service show as plain advice, with how much of the video they hit."""
    def dark_and_backlit(r):
        W = r["visual"]["windows"]
        for i, w in enumerate(W):
            w["quality_flags"] = ["underexposed", "backlit"] if i % 2 == 0 else ["ok"]
        r["visual"]["quality_flags"] = ["backlit", "underexposed"]
    _serve_result(app, dark_and_backlit)
    app.click("#q-skip")
    upload_and_analyze(app, clip)
    tips = app.locator("#re-flags .quality-tips li")
    expect(tips).to_have_count(2)
    expect(tips.first).to_contain_text("Bright light behind you")
    expect(tips.first).to_contain_text("of the video")
    expect(tips.first).to_contain_text("Face the light")
    expect(tips.nth(1)).to_contain_text("Too dark")
    shot(app, "17_lighting_tips")


def test_random_question_from_home(app: Page):
    app.click("#opt-skip-toggle")                    # the third card opens (and the first closes)
    app.click("#q-random")
    expect(app.locator("#view-record")).to_be_visible()
    expect(app.locator("#q-chosen-label")).to_have_text("A random question")
    expect(app.locator("#q-chosen-text")).not_to_be_empty()


def test_start_practicing_opens_the_job_card(app: Page):
    app.click("#hero-start")
    expect(app.locator("#opt-jd-body")).to_be_visible()
    expect(app.locator("#jd")).to_be_focused()


def test_consent_withdraw_code_in_settings(app: Page):
    # give consent the way a calibration does (the calibration itself needs a camera).
    # app.request shares the page's cookies, so this is the same browser identity.
    resp = app.request.post(FRONTEND_URL + f"/api/sessions/uitest_consent_{uuid.uuid4().hex[:8]}/consent", data={
        "training_consent": True, "consent_version": "2026-11-v1"})
    assert resp.ok, resp.text()
    code = resp.json()["withdraw_code"]
    app.evaluate("c => localStorage.setItem('grc_withdraw_code', c)", code)
    app.click("nav button[data-view=settings]")
    expect(app.locator("#st-code-text")).to_have_text(code)

    app.click("#code-more summary")          # the code field sits in a closed "Withdraw with a code" section
    app.fill("#code-in", "not-a-code")
    app.click("#withdraw-code")
    expect(app.locator("#withdraw-code-status")).to_contain_text("64 characters")

    app.fill("#code-in", code)
    app.click("#withdraw-code")
    expect(app.locator("#withdraw-code-status")).to_contain_text("Done: consent withdrawn")
    shot(app, "8_settings")


def test_delete_history(app: Page, clip: Path):
    app.click("#q-skip")
    upload_and_analyze(app, clip)
    app.click("nav button[data-view=settings]")
    app.once("dialog", lambda d: d.accept())
    app.click("#forget")
    expect(app.locator("#forget-status")).to_contain_text("Deleted 1 saved answer")
    app.click("nav button[data-view=progress]")
    expect(app.locator("#pg-empty")).to_be_visible()


def test_home_cards_open_one_at_a_time(app: Page):
    expect(app.locator("#opt-jd-body")).to_be_visible()       # the résumé + job description card starts open
    app.click("#opt-jd-toggle")                               # clicking the open card leaves it open
    expect(app.locator("#opt-jd-body")).to_be_visible()
    expect(app.locator("#opt-jd-toggle")).to_have_attribute("aria-expanded", "true")
    shot(app, "0a_home")
    app.click("#opt-own-toggle")
    expect(app.locator("#opt-own-body")).to_be_visible()
    expect(app.locator("#opt-jd-body")).to_be_hidden()
    app.fill("#own-q", "Tell me about a deadline you missed.")
    app.click("#own-q-go")
    expect(app.locator("#view-record")).to_be_visible()
    expect(app.locator("#q-chosen-text")).to_have_text("Tell me about a deadline you missed.")
    shot(app, "0_record_page")


def test_back_buttons(app: Page, clip: Path):
    """Record → Home, Results → Home, Progress/Settings → where you were, reopened Results → Progress."""
    app.click("#q-skip")
    app.click("#record-back")
    expect(app.locator("#view-practice")).to_be_visible()
    expect(app.locator("#q-continue")).to_be_visible()
    app.click("#q-continue-go")
    upload_and_analyze(app, clip)
    app.click("nav button[data-view=settings]")
    app.click("#settings-back")
    expect(app.locator("#view-results")).to_be_visible()
    app.click("#re-progress")
    app.click("#progress-back")
    expect(app.locator("#view-results")).to_be_visible()
    expect(app.locator("#results-back")).to_have_text("← Back to home")
    app.click("#results-back")
    expect(app.locator("#view-practice")).to_be_visible()
    app.click("nav button[data-view=progress]")
    app.locator("#hist-rows tr").first.get_by_role("button").click()
    expect(app.locator("#results-back")).to_have_text("← Back to progress")
    app.click("#results-back")
    expect(app.locator("#view-progress")).to_be_visible()


def test_retry_with_a_different_question(app: Page, clip: Path):
    """The follow-up page keeps the exercise but lets you write a new question; still saved as a retry."""
    choose_first_question(app)
    upload_and_analyze(app, clip)
    app.click("#re-retry")
    app.click("#retry-alt summary")
    app.fill("#retry-own", "What would you do differently next time?")
    app.click("#retry-own-go")
    expect(app.locator("#retry-q")).to_have_text("What would you do differently next time?")
    expect(app.locator("#retry-q-label")).to_have_text("Your question")
    upload_and_analyze(app, clip)
    expect(app.locator("#re-attempt")).to_have_text("attempt 2")


def test_suggest_a_new_question_on_the_retry_page(app: Page, clip: Path):
    choose_first_question(app)
    upload_and_analyze(app, clip)
    app.click("#re-retry")
    before = app.locator("#retry-q").inner_text()
    app.click("#retry-alt summary")
    app.click("#retry-regen")
    # either a new question (from the bank or the interviewer's follow-up) or a clear message
    expect(app.locator("#retry-q").filter(has_not_text=before).or_(
        app.locator("#retry-alt-status").filter(has_text="Write your own"))).to_be_visible(timeout=60_000)


def test_calibrate_popup_opens_from_record_and_settings(app: Page):
    app.click("#q-skip")
    app.click("#cal-open")
    expect(app.locator("#cal-dialog")).to_be_visible()
    expect(app.locator("#consent")).not_to_be_checked()
    shot(app, "9_calibrate_popup")
    app.click("#cal-close")
    expect(app.locator("#cal-dialog")).to_be_hidden()
    app.click("nav button[data-view=settings]")
    app.click("#st-recal")
    expect(app.locator("#cal-dialog")).to_be_visible()


def start_recording(app: Page):
    """Start recording: skip the think time, wait out the 3-2-1."""
    app.click("#rec-start")
    app.click("#prep-skip")
    expect(app.locator("#rec-badge")).to_be_visible(timeout=8000)


def test_think_time_then_countdown_before_recording(app: Page):
    """Start recording shows the question with 30 s to think; "I'm ready" goes to 3-2-1, then it records.
    Cancel goes back. The length is a choice kept across questions; "None" goes straight to the countdown."""
    app.click("#opt-own-toggle")
    app.fill("#own-q", "Tell me about a time you disagreed with a teammate.")
    app.click("#own-q-go")
    app.click("#cam-on")
    app.click("#rec-start")
    expect(app.locator("#prep")).to_be_visible()
    expect(app.locator("#prep-label")).to_have_text("Think time")
    expect(app.locator("#prep-num")).to_have_text(re.compile(r"0:(30|29|28)"))
    expect(app.locator("#prep-q")).to_contain_text("disagreed with a teammate")
    expect(app.locator("#rec-badge")).to_be_hidden()
    shot(app, "14_think_time")
    app.click("#prep-cancel")
    expect(app.locator("#prep")).to_be_hidden()
    expect(app.locator("#rec-start")).to_be_visible()

    app.click("#rec-start")
    app.click("#prep-skip")
    expect(app.locator("#prep-label")).to_have_text("Recording in")
    expect(app.locator("#prep-num")).to_have_text(re.compile(r"^[123]$"))
    expect(app.locator("#rec-badge")).to_be_hidden()
    expect(app.locator("#rec-badge")).to_be_visible(timeout=8000)
    expect(app.locator("#prep")).to_be_hidden()
    app.click("#rec-stop")
    expect(app.locator("#go")).to_be_enabled()

    app.select_option("#think-opt", "120")
    assert app.evaluate("localStorage.getItem('grc_think')") == "120"
    app.click("#rec-redo")
    app.click("#rec-start")
    expect(app.locator("#prep-num")).to_have_text(re.compile(r"^(2:00|1:59|1:58)$"))
    app.click("#prep-cancel")
    app.reload()
    app.click("#q-skip")
    expect(app.locator("#think-opt")).to_have_value("120")    # kept for the next question
    app.select_option("#think-opt", "0")
    assert app.evaluate("localStorage.getItem('grc_think')") == "0"
    app.click("#cam-on")
    app.click("#rec-start")
    expect(app.locator("#prep-label")).to_have_text("Recording in")
    expect(app.locator("#prep-skip")).to_be_hidden()
    expect(app.locator("#rec-badge")).to_be_visible(timeout=8000)


def test_record_in_browser_with_the_video_hidden(app: Page):
    """Webcam recording works with the preview hidden; the choice is remembered."""
    app.click("#q-skip")
    app.click("#cam-on")
    expect(app.locator("#cam-hide")).to_be_visible()
    app.click("#cam-hide")
    expect(app.locator("#cam-hidden-note")).to_be_visible()
    expect(app.locator("#cam-hide")).to_have_text("Show video")
    expect(app.locator("#preview")).to_be_hidden()          # covered, but the stream keeps running
    shot(app, "13_video_hidden")
    start_recording(app)
    app.wait_for_timeout(2500)
    app.click("#rec-stop")
    expect(app.locator("#playback")).to_be_visible()
    expect(app.locator("#file-hint")).to_contain_text("Recorded answer")
    expect(app.locator("#go")).to_be_enabled()
    app.click("#go")
    expect(app.locator("#view-results")).to_be_visible(timeout=ANALYZE_TIMEOUT)
    assert app.evaluate("localStorage.getItem('grc_hide_video')") == "1"


def test_live_eye_contact_hint_degrades_and_can_be_turned_off(app: Page):
    """Without the MediaPipe CDN the hint says it couldn't run and recording still works; turning it off is remembered."""
    app.click("#q-skip")
    expect(app.locator("#gaze-live")).to_be_checked()
    app.click("#cam-on")
    expect(app.locator("#gaze-summary")).to_contain_text("couldn't run in this browser")
    expect(app.locator("#gaze-ring")).to_be_hidden()
    start_recording(app)
    app.wait_for_timeout(1500)
    app.click("#rec-stop")
    expect(app.locator("#go")).to_be_enabled()
    app.uncheck("#gaze-live")
    expect(app.locator("#gaze-summary")).to_be_hidden()
    assert app.evaluate("localStorage.getItem('grc_live_gaze')") == "0"
    app.reload()
    app.click("#q-skip")
    expect(app.locator("#gaze-live")).not_to_be_checked()


def test_processing_shows_the_analysis_steps(app: Page, clip: Path):
    """While /analyze runs, the page lists the steps (upload first, speech and eye contact side by side);
    then the results. Playwright's interception sends no upload-progress events, so the upload stays active."""
    held = []
    app.route("**/api/analyze", lambda route: held.append(route))
    app.click("#q-skip")
    app.click("#tab-upload")
    app.set_input_files("#file", str(clip))
    app.click("#go")
    steps = app.locator("#pc-steps")
    expect(steps).to_be_visible()
    expect(steps.locator('[data-step="upload"]')).to_have_attribute("data-state", "active")
    expect(steps.locator('[data-step="speech"]')).to_have_attribute("data-state", "waiting")
    expect(steps.locator('[data-step="face"]')).to_have_attribute("data-state", "waiting")
    expect(steps.locator('[data-step="grade"]')).to_have_attribute("data-state", "skipped")   # no question chosen
    expect(steps.locator('[data-step="grade"] .pstep-sub')).to_contain_text("no question")
    expect(app.locator("#elapsed")).not_to_be_empty()
    expect(app.locator("#pc-tip")).not_to_be_empty()
    shot(app, "15_processing_steps")
    assert held, "the analyze request should be waiting"
    held[0].continue_()
    expect(app.locator("#view-results")).to_be_visible(timeout=ANALYZE_TIMEOUT)


def test_theme_toggle_is_remembered(app: Page):
    html = app.locator("html")
    start = app.evaluate("document.documentElement.dataset.theme || 'light'")
    app.click("#theme-toggle")
    other = "light" if start == "dark" else "dark"
    expect(html).to_have_attribute("data-theme", other)
    app.reload()
    expect(html).to_have_attribute("data-theme", other)
    if other == "dark":
        shot(app, "16_home_dark")


def test_hero_sample_opens_a_sample_result(app: Page):
    expect(app.locator("#pr-h")).to_contain_text("practice round")
    app.click("#hero-sample")
    expect(app.locator("#view-results")).to_be_visible()


def test_targeted_drill_from_the_nav(app: Page, clip: Path):
    app.click("nav button[data-view=drills]")
    expect(app.locator("#view-drills")).to_be_visible()
    expect(app.locator("#dr-title")).not_to_be_empty()
    expect(app.locator("#dr-weak")).not_to_be_empty()
    expect(app.locator("#dr-strong")).not_to_be_empty()
    shot(app, "10_drills")
    # pick the second drill, try another prompt
    app.locator("#dr-list button").nth(1).click()
    expect(app.locator("#dr-badge")).to_have_text(re.compile(r"Drill 2 of \d"))
    title = app.locator("#dr-title").text_content()
    first_prompt = app.locator("#dr-prompt").inner_text()
    app.click("#dr-shuffle")
    expect(app.locator("#dr-prompt")).not_to_have_text(first_prompt)
    prompt = app.locator("#dr-prompt").inner_text().strip("“”")
    # record it on the follow-up page
    app.click("#dr-start")
    expect(app.locator("#view-retry")).to_be_visible()
    expect(app.locator("#retry-title")).to_have_text(title)
    expect(app.locator("#retry-q")).to_have_text(prompt)
    expect(app.locator("#retry-back")).to_have_text("← Back to drills")
    expect(app.locator("#retry-attempt")).to_be_hidden()
    expect(app.locator("nav button[data-view=drills]")).to_have_attribute("aria-current", "page")
    upload_and_analyze(app, clip)
    expect(app.locator("#goal-hero")).to_be_visible()
    expect(app.locator("#goal-pop #goal-hero")).to_be_visible()   # first in a popup over Results
    app.click("#goal-close")
    expect(app.locator("#goal-pop")).to_be_hidden()
    expect(app.locator("#re-compare #goal-hero")).to_be_visible()  # then at the top of the comparison
    expect(app.locator("#cmp-table")).to_be_hidden()        # no first attempt to compare with
    expect(app.locator("#results-back")).to_have_text("← Back to drills")
    app.click("#results-back")
    expect(app.locator("#dr-status")).to_be_visible()       # tried (or met) is remembered
    expect(app.locator("#dr-list li").nth(1)).to_have_class(re.compile(r"tried|met"))


def test_results_link_to_a_matching_drill(app: Page, clip: Path):
    app.click("#q-skip")
    upload_and_analyze(app, clip)
    link = app.locator("#re-exercises .ex-drill").first
    expect(link).to_be_visible()
    name = link.inner_text().split(": ", 1)[1].rstrip(" →")
    link.click()
    expect(app.locator("#view-drills")).to_be_visible()
    expect(app.locator("#dr-list button[aria-current=true]")).to_contain_text(name)


# ---------- practice rounds (POST /practice-rounds; mock mode can't run them, so the API is stubbed) ----------
ROUND_QS = [{"question_id": f"bq{i}", "question_text": f"Round question number {i}?"} for i in range(1, 5)]
FOLLOWUP = {"practice_id": "rtest", "question": {"question_id": "bq9", "question_text": "Tell me about a time you changed your mind."},
            "instruction": "Explain what you learned and what you'd do differently.", "source_question_id": "bq2",
            "source_session_id": "p_x", "exercise": {"kind": "content", "area": "reflection", "instruction": "Reflect.",
            "goal": {"metric": "content.scores.reflection", "op": ">=", "target": 2}, "baseline": 1}}


def _stub_round(page: Page):
    sample = page.request.get(FRONTEND_URL + "/api/sample").json()
    sample.pop("sample", None)
    sent = []

    def rounds(route):
        if route.request.method != "POST":
            return route.fallback()
        body = route.request.post_data_json
        assert body["job_description"] == JD and body["resume_text"] == CV
        route.fulfill(json={"practice_id": "rtest", "questions": ROUND_QS, "progress": {"answered": 0, "total": 4},
                            "memory_revision": 1, "data_persisted": True})

    def analyze(route):
        form = route.request.post_data_buffer.decode("latin-1")
        field = lambda name: re.search(rf'name="{name}"\r\n\r\n([^\r]*)', form)
        qid, pid, aid = (field(n) and field(n).group(1) for n in ("question_id", "practice_id", "attempt_id"))
        sent.append({"question_id": qid, "practice_id": pid, "attempt_id": aid})
        body = copy.deepcopy(sample)
        text = next((q["question_text"] for q in ROUND_QS + [FOLLOWUP["question"]] if q["question_id"] == qid), "")
        body.update(session_id="p_" + aid, question={"question_id": qid, "question_text": text},
                    practice={"practice_id": pid, "session_id": "p_" + aid, "memory_updated": True,
                              "progress": {"answered": min(4, len(sent)), "total": 4}})
        if qid == "bq9":
            body["practice"]["comparison"] = {"target_dimension": "reflection", "baseline": 1, "current": 1, "delta": 0,
                                              "notice": "Different questions."}
        route.fulfill(json=body)

    page.route("**/api/practice-rounds", rounds)
    page.route("**/api/practice-rounds/rtest/followup", lambda route: route.fulfill(json=FOLLOWUP))
    page.route("**/api/analyze", analyze)
    return sent


def test_practice_round_four_answers_then_follow_up(app: Page, clip: Path):
    sent = _stub_round(app)
    app.click("#opt-jd-toggle")
    app.fill("#jd", JD)
    app.fill("#cv", CV)
    app.click("#q-go")
    expect(app.locator("#round-panel")).to_be_visible()
    expect(app.locator("#round-count")).to_have_text("0 of 4 answered")
    expect(app.locator("#round-list li")).to_have_count(4)
    shot(app, "11_round")

    app.locator("#round-list li").first.get_by_role("button").click()
    expect(app.locator("#q-chosen-label")).to_have_text("Practice round · question 1 of 4")
    upload_and_analyze(app, clip)
    assert sent[-1]["practice_id"] == "rtest" and sent[-1]["question_id"] == "bq1" and len(sent[-1]["attempt_id"]) == 32
    expect(app.locator("#re-round")).to_be_visible()
    expect(app.locator("#re-round-count")).to_have_text("1 of 4")
    for i in range(2, 5):                      # the rest, from Results' "Next question"
        app.click("#re-round-next")
        expect(app.locator("#q-chosen-label")).to_have_text(f"Practice round · question {i} of 4")
        upload_and_analyze(app, clip)
        assert sent[-1]["question_id"] == f"bq{i}"
    expect(app.locator("#re-round-count")).to_have_text("4 of 4")
    expect(app.locator("#re-round-next")).to_have_text("Get my follow-up question →")

    app.click("#re-round-next")                # Home: the round is complete
    expect(app.locator("#round-count")).to_have_text("4 of 4 answered")
    app.click("#round-get-followup")
    expect(app.locator("#round-followup")).to_contain_text("Tell me about a time you changed your mind.")
    app.click("#round-answer-followup")
    expect(app.locator("#view-retry")).to_be_visible()
    expect(app.locator("#retry-q-label")).to_have_text("Practice round · follow-up")
    expect(app.locator("#retry-goal")).to_contain_text("reflection at least 2 / 5")
    expect(app.locator("#retry-alt")).to_be_hidden()
    upload_and_analyze(app, clip)
    assert sent[-1]["question_id"] == "bq9" and sent[-1]["practice_id"] == "rtest"
    expect(app.locator("#re-notices")).to_contain_text("compared with your weakest round answer")
    expect(app.locator("#goal-hero")).to_be_visible()

    # the round survives a reload (GET /practice-rounds/{id} restores it)
    app.route("**/api/practice-rounds/rtest", lambda route: route.fulfill(json={
        "practice_id": "rtest", "questions": ROUND_QS, "progress": {"answered": 4, "total": 4}, "followup": FOLLOWUP}))
    app.reload()
    expect(app.locator("#round-count")).to_have_text("4 of 4 answered")
    expect(app.locator("#round-followup")).to_contain_text("follow-up answered")


def test_round_falls_back_to_untracked_questions(app: Page):
    """When POST /practice-rounds fails (here: turned off), the page uses POST /questions and says so."""
    choose_first_question(app)
    expect(app.locator("#round-panel")).to_be_hidden()
    app.click("#q-change")
    expect(app.locator("#q-list")).to_contain_text("won't count toward a round")


# These integration regressions must use the real gateway, with only downstream inference mocked.
# In particular, never stub /analyze, /sessions/*/followups or /practice-rounds here.
def test_real_session_followups_and_retry_evaluation(app: Page, clip: Path):
    app.click("#opt-own-toggle")
    app.fill("#own-q", "Tell me about a project you led.")
    app.click("#own-q-go")
    with app.expect_response(re.compile(r"/api/sessions/[^/]+/followups$")) as picked:
        upload_and_analyze(app, clip)
    assert picked.value.status == 200
    items = picked.value.json()["followups"]
    assert items and items[0]["goal"]
    expect(app.locator("#re-exercises")).to_have_attribute("data-source", "api")
    first_sid = app.locator("#re-sid").inner_text().removeprefix("session ")
    app.locator("#re-exercises .exercise button").first.click()
    expect(app.locator("#view-retry")).to_be_visible()
    expect(app.locator("#retry-goal")).to_contain_text("Goal:")
    with app.expect_response("**/api/analyze") as graded:
        upload_and_analyze(app, clip)
    result = graded.value.json()
    assert result["grading"]["status"] == "done" and result["evaluation"]["evaluation"]["scores"]
    assert result["history"]["parent_session_id"] == first_sid
    expect(app.locator("#goal-hero")).to_be_visible()
    expect(app.locator("#cmp-table")).to_be_visible()
    expect(app.locator("#re-attempt")).to_have_text("attempt 2")


def test_real_round_related_question_and_evaluation(app: Page, clip: Path):
    app.click("#opt-jd-toggle")
    app.fill("#jd", JD)
    app.fill("#cv", CV)
    app.click("#q-go")
    expect(app.locator("#round-list li")).to_have_count(4)
    app.locator("#round-list li").first.get_by_role("button").click()
    for i in range(4):
        upload_and_analyze(app, clip)
        expect(app.locator("#re-round-count")).to_have_text(f"{i + 1} of 4")
        app.click("#re-round-next")
    with app.expect_response(re.compile(r"/api/practice-rounds/[^/]+/followup$")) as selected:
        app.click("#round-get-followup")
    assert selected.value.status == 200
    followup = selected.value.json()
    expect(app.locator("#round-followup")).to_contain_text(followup["question"]["question_text"])
    app.click("#round-answer-followup")
    expect(app.locator("#retry-q")).to_have_text(followup["question"]["question_text"])
    with app.expect_response("**/api/analyze") as graded:
        upload_and_analyze(app, clip)
    result = graded.value.json()
    assert result["question"]["question_id"] == followup["question"]["question_id"]
    assert result["grading"]["status"] == "done" and result["practice"]["memory_updated"] is True
    comparison = result["practice"]["comparison"]
    expect(app.locator("#re-notices")).to_contain_text(
        f"{comparison['baseline']} → {comparison['current']} / 5 compared with your weakest round answer")
    expect(app.locator("#goal-hero")).to_be_visible()


def test_saved_practice_memory_prefills_and_can_be_deleted(app: Page):
    profile = {"schema_version": 1, "revision": 3, "updated_at": "2026-12-01T00:00:00Z",
               "profile": {"job_description": JD, "resume_text": CV},
               "coaching_memory": {"attempt_count": 4, "recurring_weaknesses": [{"dimension": "reflection"}]}}
    deleted = []

    def memory(route):
        if route.request.method == "DELETE":
            deleted.append(True)
            return route.fulfill(json={"deleted": True})
        return route.fulfill(json=profile) if not deleted else route.fulfill(status=204)   # 204: nothing saved
    app.route("**/api/learner/memory", memory)
    app.reload()
    app.click("#opt-jd-toggle")
    expect(app.locator("#jd")).to_have_value(JD)
    expect(app.locator("#q-saved")).to_be_visible()
    app.click("nav button[data-view=settings]")
    expect(app.locator("#mem-status")).to_contain_text("4 graded round answers")
    expect(app.locator("#mem-status")).to_contain_text("weak areas: reflection")
    app.once("dialog", lambda d: d.accept())
    app.click("#mem-delete")
    expect(app.locator("#mem-delete-status")).to_have_text("Deleted.")
    expect(app.locator("#mem-delete")).to_be_hidden()


def test_drill_prompts_come_from_the_question_bank(app: Page, clip: Path):
    pool = [{"question_id": "bank_team", "question_text": "Tell me about a disagreement on your team.",
             "competencies": ["collaboration"], "question_type": "behavioral"},
            {"question_id": "bank_learn", "question_text": "Describe a time you had to learn something new quickly.",
             "competencies": ["continuous_learning"], "question_type": "behavioral",
             "source_url": "https://hr.berkeley.edu/example"}]
    asked = []

    def questions(route):
        asked.append(route.request.post_data_json)
        route.fulfill(json={"questions": pool})
    app.route("**/api/questions", questions)
    sent = []

    def analyze(route):
        form = route.request.post_data_buffer.decode("latin-1")
        sent.append(re.search(r'name="question_id"\r\n\r\n([^\r]*)', form).group(1))
        route.fallback()
    app.route("**/api/analyze", analyze)

    # without a job description and résumé, the bank can't pick questions
    app.click("nav button[data-view=drills]")
    expect(app.locator("#dr-source")).to_contain_text("A practice prompt we wrote")
    app.click("#dr-bank")
    expect(app.locator("#dr-bank-err")).to_contain_text("job description and résumé")

    app.click("nav button[data-view=practice]")
    app.click("#opt-jd-toggle")
    app.fill("#jd", JD)
    app.fill("#cv", CV)
    app.click("nav button[data-view=drills]")
    app.click("#dr-bank")
    expect(app.locator("#dr-source")).to_contain_text("From the question bank")
    assert asked[-1]["job_description"] == JD and asked[-1]["num_questions"] == 6
    # the reflection drill picks the continuous-learning question, with its source link
    app.locator("#dr-tracks button", has_text="STAR").click()
    app.locator("#dr-list button", has_text="reflection").click()
    expect(app.locator("#dr-prompt")).to_have_text("“Describe a time you had to learn something new quickly.”")
    expect(app.locator("#dr-source-link")).to_have_attribute("href", "https://hr.berkeley.edu/example")
    shot(app, "12_drill_from_bank")
    app.click("#dr-start")
    upload_and_analyze(app, clip)
    assert sent[-1] == "bank_learn"              # graded against the bank question
    expect(app.locator("#re-q")).to_have_text("Describe a time you had to learn something new quickly.")


def test_real_practice_round_when_the_api_supports_it(app: Page, clip: Path):
    """No stubs: a round from the running api-service and question bank (interview-rag MOCK=1 in CI serves
    rounds and grades), one tracked answer, which must count: the gateway records it in this browser's
    practice memory, Results and Home say 1 of N, and the server's round agrees.
    The one stack where this can't run: api-service itself in MOCK=1 (tracked answers there are refused
    with 503 by design). Anything else that stops the round is a failure, not a skip."""
    health = app.request.get(FRONTEND_URL + "/api/health").json()
    if health.get("mock"):
        pytest.skip("missing prerequisite: api-service runs with MOCK=1, which refuses tracked practice "
                    "answers (503); run api-service for real (docker-compose.ci.yml mocks only downstream)")
    app.click("#opt-jd-toggle")
    app.fill("#jd", JD)
    app.fill("#cv", CV)
    is_round = lambda r: r.url.endswith("/api/practice-rounds") and r.request.method == "POST"
    with app.expect_response(is_round, timeout=60_000) as created:
        app.click("#q-go")
    resp = created.value
    assert resp.status == 200, f"POST /api/practice-rounds answered {resp.status}: {resp.text()} (health: {health})"
    pid = resp.json()["practice_id"]
    expect(app.locator("#round-panel")).to_be_visible()
    expect(app.locator("#round-count")).to_have_text(re.compile(r"^0 of \d answered$"))
    total = int(re.search(r"of (\d)", app.locator("#round-count").inner_text()).group(1))
    first = app.locator("#round-list li").first
    text = first.locator(".stack span").first.inner_text()
    first.get_by_role("button", name="Answer").click()
    expect(app.locator("#q-chosen-label")).to_have_text(f"Practice round · question 1 of {total}")
    expect(app.locator("#q-chosen-text")).to_have_text(text)

    is_analyze = lambda r: r.url.endswith("/api/analyze") and r.request.method == "POST"
    with app.expect_response(is_analyze, timeout=ANALYZE_TIMEOUT) as analyzed:
        upload_and_analyze(app, clip)
    assert analyzed.value.status == 200, analyzed.value.text()
    practice = analyzed.value.json().get("practice")
    assert practice and practice["practice_id"] == pid, f"the answer wasn't tracked in round {pid}: {practice}"
    assert practice["memory_updated"] is True, f"the round answer wasn't recorded: {practice}"
    assert practice["progress"]["answered"] == 1, practice

    expect(app.locator("#re-q")).to_have_text(text)
    expect(app.locator("#re-round-count")).to_have_text(f"1 of {total}")
    expect(app.locator("#re-notices")).not_to_contain_text("didn't count toward your practice round")
    server = app.request.get(FRONTEND_URL + f"/api/practice-rounds/{pid}")
    assert server.ok, server.text()
    assert server.json()["progress"] == {"answered": 1, "total": total}
    app.click("nav button[data-view=practice]")
    expect(app.locator("#round-count")).to_have_text(f"1 of {total} answered")


def test_try_a_different_question_goes_to_one_not_answered_yet(app: Page, clip: Path):
    """Results → "Try a different question" opens Record with the next question you haven't answered;
    when the list runs out it offers the interviewer's follow-up or Home's "Type a question"."""
    qs = [{"question_id": "q_a", "question_text": "Tell me about a project you led."},
          {"question_id": "q_b", "question_text": "Describe a time you missed a deadline."}]
    app.route("**/api/questions", lambda route: route.fulfill(json={"questions": qs}))
    first = choose_first_question(app)
    upload_and_analyze(app, clip)
    expect(app.locator("#re-another")).to_be_visible()
    app.click("#re-another")
    expect(app.locator("#view-record")).to_be_visible()
    second = next(q["question_text"] for q in qs if q["question_text"] != first)
    expect(app.locator("#q-chosen-text")).to_have_text(second)
    upload_and_analyze(app, clip)
    app.click("#re-another")
    app.wait_for_function("() => !document.getElementById('view-record').hidden"
                          " || !document.getElementById('opt-own-body').hidden", timeout=60_000)
    if app.locator("#view-record").is_visible():
        expect(app.locator("#q-chosen-text")).not_to_have_text(re.compile("project you led|missed a deadline"))
    else:
        expect(app.locator("#own-q")).to_be_focused()


def test_review_your_video_with_timestamps(app: Page, clip: Path):
    """Results offer a replay of the answer just analyzed (folded, behind a "Watch" button), with the look-aways,
    fillers and long pauses as moments to jump to. The sample result (no video) has none."""
    app.click("#q-skip")
    upload_and_analyze(app, clip)
    expect(app.locator("#re-review")).to_be_visible()
    expect(app.locator("#rv-body")).to_be_hidden()          # folded until asked for
    expect(app.locator("#rv-cta")).to_have_text("▶ Watch")
    app.click("#rv-toggle")
    expect(app.locator("#rv-body")).to_be_visible()
    expect(app.locator("#rv-cta")).to_have_text("Hide")
    assert app.locator("#rv-video").get_attribute("src").startswith("blob:")
    items = app.locator("#rv-list .rv-item")
    expect(items.first).to_be_visible()
    n = items.count()
    expect(app.locator("#rv-marks i")).to_have_count(n)
    expect(app.locator("#rv-sub")).to_contain_text(f"{n} moment")
    kinds = {c.split()[-1] for c in items.evaluate_all("els => els.map(e => e.className)")}
    assert kinds <= {"away", "noface", "filler", "pause"} and kinds
    shot(app, "15_review_video")
    app.click("#rv-toggle")
    expect(app.locator("#rv-body")).to_be_hidden()
    app.click("nav button[data-view=practice]")
    app.click("#hero-sample")
    expect(app.locator("#view-results")).to_be_visible()
    expect(app.locator("#re-review")).to_be_hidden()


def test_goal_met_shows_the_change_and_celebrates(app: Page, clip: Path):
    """A retry that meets its goal: 6 fillers → the page's own "fillers under 3" exercise → a retry with 1.
    The card says so, shows before → after big, and bursts once."""
    _answers_with_fillers(app, [6, 1])
    choose_first_question(app)
    upload_and_analyze(app, clip)
    expect(app.locator("#re-exercises .exercise:not(.optional) .goal")).to_have_text("Goal: fillers under 3 (now 6)")
    app.locator("#re-exercises .exercise:not(.optional) .btn:not(.ex-drill)").first.click()
    expect(app.locator("#view-retry")).to_be_visible()
    upload_and_analyze(app, clip)
    line = app.locator("#re-goal-check .goal-line").first
    expect(line).to_contain_text("✓ met")
    expect(line).to_contain_text("Fillers: 6 → 1 (goal: fillers under 3)")
    hero = app.locator("#goal-hero")
    expect(hero).to_have_class(re.compile(r"\bmet\b.*\bcelebrate\b|\bcelebrate\b.*\bmet\b"))
    expect(app.locator("#goal-head")).to_have_text("Goal met. Nice work.")
    expect(app.locator("#goal-from")).to_have_text("6")
    expect(app.locator("#goal-to")).to_have_text("1")
    expect(app.locator("#goal-what")).to_have_text("fillers")
    expect(app.locator("#goal-burst i")).to_have_count(18)
    shot(app, "16_goal_met")


def test_pace_over_time_and_hedging_words(app: Page, clip: Path):
    """The Speech card charts words per minute over the answer and lists hedging words; the transcript marks
    fillers and hedges. The mocked answer gets one known hedge ("kind of") so the check doesn't depend on it."""
    def analyze(route):
        r = route.fetch()
        body = r.json()
        words = body["audio"]["words"]
        words[5:5] = [{"word": "kind", "start": words[5]["start"], "end": words[5]["start"] + 0.1},
                      {"word": "of", "start": words[5]["start"] + 0.1, "end": words[5]["start"] + 0.2}]
        route.fulfill(response=r, json=body)
    app.route("**/api/analyze", analyze)
    app.click("#q-skip")
    upload_and_analyze(app, clip)
    expect(app.locator("#re-pace")).to_be_visible()
    expect(app.locator("#pace-sum")).to_contain_text("words per minute")
    dots = app.locator("#pace-chart .pace-dot")
    assert dots.count() >= 2
    expect(app.locator("#pace-rows tr")).to_have_count(dots.count())
    app.locator("#pace-chart .pace-hit").first.hover()
    expect(app.locator("#pace-chart .pace-tip")).to_contain_text("wpm")
    expect(app.locator("#re-hedges")).to_be_visible()
    expect(app.locator("#hedge-text")).to_contain_text("“kind of”")
    expect(app.locator("#re-transcript")).to_be_hidden()                        # folded until asked for
    app.locator("#re-transcript-more summary").click()
    expect(app.locator("#re-transcript-more summary .when-open")).to_be_visible()   # the button now says "Hide transcript"
    expect(app.locator("#re-transcript mark.hedge").first).to_have_text("kind")
    expect(app.locator("#re-transcript mark:not(.hedge)").first).to_be_visible()
    app.locator("#re-pace").scroll_into_view_if_needed()
    shot(app, "17_pace_and_hedges")

