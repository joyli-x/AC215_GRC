"""Browser system tests: Playwright drives the real page at http://localhost:3000.

The stack is the CI one (docs/TESTING.md): nginx frontend → real api-service → postgres, with
audio, visual and interview-rag in MOCK=1. No GCP key, no camera: answers are uploaded as a tiny
.webm file through the "Upload a video" tab, which takes the same /analyze path as a recording.

Each test gets a fresh browser context, so a fresh localStorage and a new anonymous browser id:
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


@pytest.fixture
def app(page: Page) -> Page:
    page.set_default_timeout(30_000)
    page.goto(FRONTEND_URL + "/")
    expect(page.locator("#view-practice")).to_be_visible()
    return page


def shot(page: Page, name: str):
    SHOTS.mkdir(exist_ok=True)
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


def choose_first_question(page: Page):
    page.fill("#jd", JD)
    page.fill("#cv", CV)
    page.click("#q-go")
    first = page.locator("#q-list .qitem").first
    expect(first).to_be_visible(timeout=60_000)
    text = first.locator("p").first.inner_text()
    first.get_by_role("button", name="Answer this").click()
    expect(page.locator("#q-chosen-text")).to_have_text(text)
    return text


def upload_and_analyze(page: Page, clip: Path):
    page.click("#tab-upload")
    page.set_input_files("#file", str(clip))
    expect(page.locator("#go")).to_be_enabled()
    page.click("#go")
    expect(page.locator("#view-results")).to_be_visible(timeout=ANALYZE_TIMEOUT)


def test_health_pill_shows_api_reachable(app: Page):
    expect(app.locator("#pill-text")).to_have_text(re.compile(r"API · (ok|.* down)"))
    expect(app.locator("#pill-text")).not_to_have_text("API · unreachable")


def test_analyze_stays_disabled_until_an_answer_is_chosen(app: Page, tmp_path):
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
    choose_first_question(app)
    upload_and_analyze(app, clip)
    expect(app.locator("#re-exercises")).to_have_attribute("data-source", re.compile("api|local"))
    cards = app.locator("#re-exercises .exercise:not(.optional)")
    if cards.count() == 0:
        pytest.skip("this mocked answer had no weak area to practice")
    goal = cards.first.locator(".goal")
    has_goal = goal.count() > 0
    cards.first.get_by_role("button").click()
    expect(app.locator("#view-retry")).to_be_visible()
    if has_goal:
        expect(app.locator("#retry-goal")).to_contain_text("Goal:")
    upload_and_analyze(app, clip)
    if has_goal:
        expect(app.locator("#re-goal-check .goal-line").first).to_be_visible()
        expect(app.locator("#goal-hero")).to_be_visible()
        expect(app.locator("#goal-head")).not_to_be_empty()
        shot(app, "2b_exercise_result")


FOLLOWUPS = [
    {"kind": "delivery", "area": "fillers", "instruction": "Pause silently instead of saying um.",
     "goal": {"metric": "filler_count", "op": "<", "target": 3}, "baseline": 4},
    {"kind": "content", "area": "specificity", "instruction": "Name the tool, the number and the decision.",
     "goal": {"metric": "specificity", "op": ">", "target": 1}, "baseline": 1},
]


def test_followups_from_the_api_drive_the_exercises_and_goal_check(app: Page, clip: Path):
    """POST /sessions/{id}/followups items replace the page's own picks; the retry checks metric op target.
    The reply is stubbed so the test doesn't depend on which weak areas the mocked services produce."""
    calls = []

    def followups(route):
        calls.append(route.request.headers.get("x-client-id"))
        route.fulfill(json=FOLLOWUPS)
    app.route("**/api/sessions/*/followups", followups)
    choose_first_question(app)
    upload_and_analyze(app, clip)
    cards = app.locator("#re-exercises .exercise")
    expect(cards).to_have_count(2)
    expect(app.locator("#re-exercises")).to_have_attribute("data-source", "api")
    expect(cards.nth(0)).to_contain_text("Pause silently instead of saying um.")
    expect(cards.nth(0).locator(".goal")).to_have_text("Goal: fillers under 3 (now 4)")
    expect(cards.nth(1)).to_contain_text("Strengthen specificity")
    assert calls and calls[0], "the followups call must send the browser id"

    cards.nth(0).get_by_role("button").click()
    expect(app.locator("#view-retry")).to_be_visible()
    expect(app.locator("#retry-title")).to_have_text("Cut the filler words")
    expect(app.locator("#retry-goal")).to_contain_text("fillers under 3")
    expect(app.locator("#retry-tips li").first).to_be_visible()
    shot(app, "2c_exercise_page")
    upload_and_analyze(app, clip)
    line = app.locator("#re-goal-check .goal-line").first
    expect(line).to_contain_text("Fillers: 4 →")
    expect(line).to_contain_text("goal: fillers under 3")


def test_exercises_fall_back_when_followups_fail(app: Page, clip: Path):
    app.route("**/api/sessions/*/followups", lambda route: route.fulfill(status=503, json={"detail": "down"}))
    choose_first_question(app)
    upload_and_analyze(app, clip)
    expect(app.locator("#re-exercises")).to_have_attribute("data-source", "local")
    expect(app.locator("#re-exercises .exercise, #re-exercises .placeholder").first).to_be_visible()


def test_leaving_the_retry_page_drops_the_retry(app: Page, clip: Path):
    """Back to results, then a normal answer from Practice: not saved as a retry, and the Practice
    page's own question is used again."""
    question = choose_first_question(app)
    upload_and_analyze(app, clip)
    app.click("#re-retry")
    expect(app.locator("#view-retry")).to_be_visible()
    app.click("#retry-back")
    expect(app.locator("#view-results")).to_be_visible()
    app.click("nav button[data-view=practice]")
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


def test_consent_withdraw_code_in_settings(app: Page):
    # give consent the way a calibration does (the calibration itself needs a camera)
    client_id = app.evaluate("localStorage.getItem('grc_client_id')")
    resp = app.request.post(FRONTEND_URL + "/api/sessions/uitest_consent/consent", data={
        "training_consent": True, "consent_version": "2026-11-v1", "client_id": client_id})
    assert resp.ok, resp.text()
    code = resp.json()["withdraw_code"]
    app.evaluate("c => localStorage.setItem('grc_withdraw_code', c)", code)
    app.click("nav button[data-view=settings]")
    expect(app.locator("#st-code-text")).to_have_text(code)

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
