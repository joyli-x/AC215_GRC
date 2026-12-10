# frontend

The InterviewLens page: plain HTML, CSS and JavaScript served by nginx on http://localhost:3000.
nginx forwards `/api/*` to api-service (see `nginx.conf`), so the page only ever calls `/api/...`.

| File | What it is |
|---|---|
| `index.html` | markup for the screens: Home, Record, Results, Follow-up (retry), Drills, Progress, Settings, and the calibration popup |
| `styles.css` | styles |
| `app.js` | page behavior: views, recording, API calls, rendering (ES module) |
| `logic.js` | pure logic with no DOM or network: measures, exercises, goal checks |
| `drills.js` | the targeted-drill library (tracks, model contrasts, prompts, goals) and helpers, pure |
| `progress.js` | the "Analyzing your answer" steps: upload is measured, the server steps are estimated from the answer's length, pure |
| `gaze.js` | live eye contact: a port of the visual service's on-camera rule (`src/visual/scripts/evaluate.py`), plus the smoothing for the ring, pure |
| `lighting.js` | live lighting: a port of `src/visual/scripts/video_quality.py` (`frame_metrics`), same thresholds, plus the smoothing for the chip, pure |
| `live-gaze.js` | runs MediaPipe Face Landmarker on the camera preview and feeds `gaze.js` and `lighting.js`; the only file that touches the camera frames |
| `logo.svg` | the logo |
| `tests/*.test.js` | unit tests for the pure modules (Node's built-in test runner) |
| `tests/fixtures/` | frames with values computed by the Python code, and the scripts that make them (`make_gaze_fixture.py`, `make_lighting_fixture.py`), so the JavaScript ports are checked against Python |

## Screens and the API calls behind them

- **Home**: a hero at the top: "Start practicing" scrolls to what's next (an unfinished question, the active round,
  or the job card, opened with the JD field focused) and "See a sample result" opens a sample Results page.
  Below it, three ways to start, each a card that opens in place: match a question to a job, type a question,
  or skip (no question). All three lead to Record.
- **Practice rounds** (docs/LLM_RAG_MS4.md): "Start a practice round" sends the JD + résumé to `POST /practice-rounds`
  (with `revision` from `GET /learner/memory` when the learner has one; a 409 re-reads it and retries once). Home
  then shows the round's questions with progress. Each round answer goes to `/analyze` with `practice_id`,
  `question_id` and an `attempt_id` that stays the same when an upload is retried. Results shows "n of 4" and the
  next question. After all four, `POST /practice-rounds/{id}/followup` returns a related question for the weakest
  area; it opens on the Follow-up page with its goal (`content.scores.<dim>`), and the result shows
  `practice.comparison`. `practice.memory_updated: false` shows a "didn't count toward your round" notice. The active
  round id and answered questions are kept in localStorage `grc_round` and restored with `GET /practice-rounds/{id}`.
  A saved résumé/JD pre-fills the card. If rounds are unavailable (RAG down, or mock mode, where the endpoint
  returns 502), the page falls back to untracked `POST /questions` and says so. `GET /companies` fills the company list.
- **Record**: the chosen question, then record in the browser (MediaRecorder,
  webcam + mic, stops at 3 min) or upload a file, and `POST /analyze` with `client_id` (the random browser id
  `grc_client_id` from localStorage) so the answer is saved to this browser's history. A retry also sends
  `parent_session_id`. "Hide video" covers the live preview while the camera keeps recording (remembered in
  localStorage `grc_hide_video`). If the upload fails, the recording is kept and a "Try the upload again" button appears.
  **Think time**: "Start recording" first shows the question with time to think ("I'm ready" skips it, Cancel or
  Esc goes back), then a 3-2-1, then the recorder starts (`prepPhase` in `logic.js`). The "Think time" choice
  (None, 15 s, 30 s, 1 min, 2 min; default 30 s) is kept for every question (localStorage `grc_think`); None still
  keeps the countdown.
  **Live hints** (`live-gaze.js`, on by default, the checkbox "Live hints: eye contact and lighting" is kept in
  localStorage `grc_live_gaze`): while the camera is on, about 10 frames a second go to MediaPipe Face Landmarker
  (tasks-vision 1.3.0 from jsdelivr, the same `face_landmarker.task` model the visual service uses) and to
  `gaze.js`. The ring around the preview is green when you look at the camera, amber after 1.2 s of looking away,
  dashed after 1 s with no face. About once a second a 480-px-wide copy of the frame goes to `lighting.js`; a
  problem is shown only when it appears in at least half of the last 4 checks (and at least 3 were judged), most
  important first: too bright, backlit, too dark, light from one side. Everything runs in the browser and nothing
  is uploaded. If the model can't load (offline, old browser, blocked CDN) the hint says so and recording works as
  before.
  The Calibrate button opens a popup (also opened by Re-calibrate in Settings): `POST /sessions/{id}/consent`,
  then `/calibration`; after consent the popup shows the `withdraw_code` and Settings keeps it.
- **Processing**: "Analyzing your answer" shows four steps (`progress.js`): upload (real bytes sent), speech and
  eye contact (in parallel on the server), grading (skipped when there is no question). The server answers once,
  so the server steps are estimates that never reach 100% before the answer arrives.
- **Results**: metrics on the left (content scores, speech, eye contact); on the right, "Next steps recommended" from `POST /sessions/{id}/followups`
  (items `{kind, area, instruction, goal: {metric, op, target}, baseline}`; a list, `{followups: [...]}` or a
  single item are all accepted). The gateway implements this endpoint from the saved result and checks
  `X-Client-ID` ownership. It returns measurable retries and, when available, the grader's answerable
  follow-up question (free text with no inherited bank ID). Answers go through `/analyze` again;
  `parent_session_id` links the before/after history. `goal.metric` is a tracked measure (`filler_count`, `fillers_per_min`,
  `duration_s`, `speaking_rate_wpm`, `long_pause_count`, `gaze_on_camera`, `score_mean`) or a rubric dimension
  (`specificity`, `scores.specificity`, or `score` with `area`); `op` is `<`, `<=`, `>`, `>=`, `==` (or
  `lt`/`le`/`gt`/`ge`/`eq`) or `between` with `[low, high]`. If the endpoint fails or returns nothing, the page
  picks its own (content: rubric's weakest dimension; delivery: fillers, length, pace, long pauses; eye
  contact: only look-aways of 6 s or more); `#re-exercises[data-source]` says which (`api` or `local`).
  Starting an exercise opens the **Follow-up** page: the goal across the top, question and recorder on the left,
  tips and "last time" on the right. "Answer a different question" keeps the exercise and lets you write a
  question or get one suggested (`POST /questions` again with the Home page's JD + résumé, else the grader's
  `recommended_follow_up`). It is still a retry; its result checks the goal against the new answer and shows a
  first-attempt vs this-attempt table from `GET /sessions/{id}` (`attempts`).
  **Speech extras**: *Pace over time* charts words per minute in 10-second stretches (every 5 s) with the 120–160
  band shaded and one sentence on the shape (steady, sped up, slowed down); it uses the audio service's
  `rate_mode`, so with "articulation" pauses don't count as speaking time and the chart agrees with the Speaking
  rate tile (`paceSeries`, `paceSummary` in `logic.js`; hover or focus a point for its value, "As a table" lists
  them). *Hedging words* ("I think", "kind of", "maybe", …; `findHedges`) are listed and marked in the
  transcript next to the fillers; it's a word list, so the page calls it worth noticing, not a score.
  **Try a different question** (Results header): goes straight to Record with a question you haven't answered in
  this tab: the rest of Home's list, else a new one for the role (`POST /questions` with Home's JD + résumé), else
  the grader's `recommended_follow_up`; with none of those it opens Home's "Type a question". Hidden for practice-round
  answers, which have their own "Next question".
  **Review your video with timestamps** (optional, closed until clicked): the video of the answer just analyzed
  (kept as an object URL in this tab only; reopened past answers and the sample have no video) with a strip and a
  list of moments from `reviewMoments` in `logic.js`: look-aways and face-out-of-view stretches (merged 2-second
  windows), filler words, long pauses. Clicking a moment plays from a second before it; the strip is clickable.
  **Goal met**: the goal card shows the change big (before struck through → after) and a short confetti burst
  (none with reduced motion).
  Video quality: each problem in the visual result's `quality_flags` (too bright, backlit, too dark, side lighting, low contrast,
  hazy, face not visible, short video) is listed with the share of the video's windows it affected and what to
  change (`qualityTips` in `logic.js`).
  States: "Eye-contact feedback unavailable for this answer" (visual down), "We couldn't see your face"
  (no visible windows, never "0%"), "We didn't hear an answer", grading unavailable, not saved to history.
- **Progress**: `GET /progress` (one card per metric with a sparkline and first → latest) and `GET /sessions`
  (past answers; Open → `GET /sessions/{id}`). Empty and "history unavailable" states.
- **Drills** (nav): single-skill drills in three tracks (STAR structure, Delivery, Presence). Each has a weak vs
  strong example, a prompt (↻ for another), and one goal on a measure the pipeline already returns (a rubric
  dimension, fillers, length, pace, eye contact). Prompts come from the question bank: "Get questions for your
  role" calls `POST /questions` with the JD + résumé from Home or learner memory (`num_questions: 6`, skipping
  the active round's questions) and keeps the pool in localStorage `grc_drill_pool`. Each drill takes the pool
  questions whose `competencies` match its `fits` list first (then other behavioral ones), and sends the bank
  `question_id`, so the answer is graded against that question. The written prompts in `drills.js` are only a
  fallback until there is a pool; the page labels which one you're looking at. "Record drill answer" opens the Follow-up page and sends the
  prompt as the question, so the answer is graded and saved to history like any other (not as a retry). The
  result shows the goal check; met/tried per drill is kept in localStorage `grc_drills`. Results' exercise
  cards link to the matching drill, and the syllabus marks drills suggested by your latest answer.
- **Settings**: Re-calibrate, practice memory (`GET` / `DELETE /learner/memory`), `DELETE /sessions`, `POST /consent/withdraw` with `client_id` or a pasted `withdraw_code`.

Look: one colour per skill (content, speech, eye contact) used in Results, Drills and Progress; dark mode follows
the system and the toggle in the top bar overrides it (localStorage `grc_theme`).

Back buttons: Record → Home, Follow-up → Results (or Drills), Drills → the page you came from, Results → Home (or Progress when opened from there),
Progress and Settings → the page you came from.

History calls send the browser id in the `X-Client-ID` header.

**Ask Pavlos** (header and Results): a lighthearted guidance dialog showing a fictional $100/session
price. Choose a topic to prepare a `mailto:` draft to Pavlos Protopapas at the address on his
[Harvard faculty profile](https://seas.harvard.edu/person/pavlos-protopapas). The user sends it from
their email app; no answer data is attached automatically and there is no booking or payment flow.
The independent classic script `pavlos.js` lets this dialog work in a direct `file://` preview too.
The interview app itself uses ES modules and `/api`, so run it over HTTP as described below.

## Run it

With the whole stack: `docker compose up`, then open http://localhost:3000.

Without Docker, against api-service in mock mode:

```bash
cd src/api-service && MOCK=1 uv run uvicorn main:app --port 8000
```

then serve this folder with anything that forwards `/api/*` to `localhost:8000` (nginx with `nginx.conf`, or a
small dev proxy). Mock mode returns `static/sample.json` for every upload, so any small `.webm` file works.

## Lint and unit tests

```bash
cd src/frontend && npm install && npm run lint && npm test
```

Browser tests for the whole flow are in `tests/system/test_user_flows.py` (see docs/TESTING.md).
The `test_real_session_followups_and_retry_evaluation` and `test_real_round_related_question_and_evaluation`
regressions use the real gateway without stubbing business API routes; downstream inference is mocked.
For a local run without Docker, run `tests/run_backend_smoke.py --browser` with pytest-playwright and
httpx in the invoking Python environment and Chrome installed. It uses a local proxy in place of nginx.
