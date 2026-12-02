# frontend

The InterviewLens page: plain HTML, CSS and JavaScript served by nginx on http://localhost:3000.
nginx forwards `/api/*` to api-service (see `nginx.conf`), so the page only ever calls `/api/...`.

| File | What it is |
|---|---|
| `index.html` | markup for the four screens: Practice, Results, Progress, Settings |
| `styles.css` | styles |
| `app.js` | page behavior: views, recording, API calls, rendering (ES module) |
| `logic.js` | pure logic with no DOM or network: measures, exercises, goal checks |
| `tests/logic.test.js` | unit tests for `logic.js` (Node's built-in test runner) |

## Screens and the API calls behind them

- **Practice**: `POST /questions` (JD + résumé), `GET /companies`, then record in the browser (MediaRecorder,
  webcam + mic, stops at 3 min) or upload a file, and `POST /analyze` with `client_id` (the random browser id
  `grc_client_id` from localStorage) so the answer is saved to this browser's history. A retry also sends
  `parent_session_id`. If the upload fails, the recording is kept and a "Try the upload again" button appears.
  Optional eye-contact calibration: `POST /sessions/{id}/consent`, then `/calibration`; after consent the page
  shows the `withdraw_code` and keeps it in Settings.
- **Results**: content scores, speech, eye contact, and exercises from `POST /sessions/{id}/followups`
  (items `{kind, area, instruction, goal: {metric, op, target}, baseline}`; a list, `{followups: [...]}` or a
  single item are all accepted). `goal.metric` is a tracked measure (`filler_count`, `fillers_per_min`,
  `duration_s`, `speaking_rate_wpm`, `long_pause_count`, `gaze_on_camera`, `score_mean`) or a rubric dimension
  (`specificity`, `scores.specificity`, or `score` with `area`); `op` is `<`, `<=`, `>`, `>=`, `==` (or
  `lt`/`le`/`gt`/`ge`/`eq`) or `between` with `[low, high]`. If the endpoint fails or returns nothing, the page
  picks its own (content: rubric's weakest dimension; delivery: fillers, length, pace, long pauses; eye
  contact: only look-aways of 6 s or more); `#re-exercises[data-source]` says which (`api` or `local`).
  Starting an exercise is a retry; the retry's result checks the goal against the new answer and shows a
  first-attempt vs this-attempt table from `GET /sessions/{id}` (`attempts`).
  States: "Eye-contact feedback unavailable for this answer" (visual down), "We couldn't see your face"
  (no visible windows, never "0%"), "We didn't hear an answer", grading unavailable, not saved to history.
- **Progress**: `GET /progress` (one card per metric with a sparkline and first → latest) and `GET /sessions`
  (past answers; Open → `GET /sessions/{id}`). Empty and "history unavailable" states.
- **Settings**: `DELETE /sessions`, `POST /consent/withdraw` with `client_id` or a pasted `withdraw_code`.

History calls send the browser id in the `X-Client-ID` header.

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
