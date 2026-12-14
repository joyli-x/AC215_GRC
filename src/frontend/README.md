# frontend

The InterviewLens page: plain HTML, CSS and JavaScript served by nginx on http://localhost:3000.
nginx forwards `/api/*` to api-service (see `nginx.conf`), so the page only ever calls `/api/...`. The page's own
files are served with `Cache-Control: no-cache`: their URLs carry no version, so the browser checks each one on every
load (a cheap 304 when unchanged) and never pairs a new `app.js` with an older cached `logic.js` or `index.html`.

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
| `tests/*.test.js` | unit tests for the pure modules (Node's built-in test runner); `app.test.js` drives `app.js` itself in a fake browser (`tests/fake-dom.js`: index.html's ids, a fake `fetch`/`XMLHttpRequest` with a one-cookie jar set only by `GET /me` with `X-GRC-Page: 1`, a file input that, like Chromium, fires no `change` for the file it already holds, an optional fake camera and recorder whose tracks a test can end, an optional fake face model for the live hints (`tests/fake-mediapipe.js`), `pavlos.js` run first with its "Ask Pavlos" buttons, and a way to run the page's timers early) |
| `tests/fixtures/` | frames with values computed by the Python code, and the scripts that make them (`make_gaze_fixture.py`, `make_lighting_fixture.py`), so the JavaScript ports are checked against Python |

## Screens and the API calls behind them

- **Home**: a hero at the top: "Start practicing" scrolls to what's next (an unfinished question, the active round,
  or the job card, opened with the JD field focused) and "See a sample result" opens a sample Results page (both
  sample buttons wait while it loads; a reply that comes after the user moved on or started an answer is dropped).
  If the sample can't be loaded, Home says so under the button pressed until the next press (never in the Record
  page's error box).
  Below it, three ways to start, each a card that opens in place: match a question to a job, type a question,
  or skip (no question). All three lead to Record.
- **Practice rounds** (docs/LLM_RAG_MS4.md): "Start a practice round" sends the JD + résumé to `POST /practice-rounds`
  (with `revision` from `GET /learner/memory` when the learner has one; a 409 re-reads it and retries once, except
  when the memory was deleted meanwhile: the server's 409 says so, or "Delete practice memory" was sent from this page
  since. Then the request isn't sent again, which would save the deleted résumé and JD anew, nor sent to
  `POST /questions` instead, and Home says the round wasn't started; `roundMemoryDeleted`). Home
  then shows the round's questions with progress. Each round answer goes to `/analyze` with `practice_id`,
  `question_id` and an `attempt_id` that stays the same when an upload is retried. Results shows "n of 4" and the
  next question. After all four, `POST /practice-rounds/{id}/followup` returns a related question for the weakest
  area; it opens on the Follow-up page with its goal (`content.scores.<dim>`), and the result shows
  `practice.comparison`. `practice.memory_updated: false` shows a "didn't count toward your round" notice, with "Record it again"
  unless the practice memory is too large to save (then the server's text, to delete it; `notCountedText`). The active
  round id and answered questions are kept in localStorage `grc_round` (merged, not overwritten, when two tabs
  answer the same round) and restored with `GET /practice-rounds/{id}`. That start-up reply is dropped when the round
  changed while it was out (a new round, a deleted memory, another tab's round in `grc_round`), so a late one never
  brings back the old round or removes the new one. Its `answered` (`{question_id: {session_id, mean}}`: the server's
  record of the first valid answer to each question and to the follow-up, which a retry can't change) is merged in
  and wins for a question it lists (`mergeAnswered`; an older api-service sends none, and this browser's record
  stays), so Home shows the server's score for it. Only a 401/404 drops the saved round (it is gone); any
  other failure of that start-up read (no answer, a 5xx, a 429) keeps `grc_round`, and Home says the round couldn't be
  loaded, with "Try again" (one read at a time), and reads it again whenever Home is shown. A 413 for a practice
  memory too large to load shows the server's text (delete it in Settings) instead, without "Try again". Starting a new round
  meanwhile replaces it, as it would a round on screen (the notice says so). The page reads the round again whenever Home is shown, right
  after a round answer it stopped waiting for (Cancel once the video was sent, a 504, no answer;
  `analysisMayFinish`), and when a round answer's result counts more of the round than the page does
  (`practice.progress.answered`), so an answer the server counted anyway isn't offered again, on Home or in
  Results' round box; that reply too is dropped if the round changed meanwhile, and a failed read changes nothing.
  A later answer to a question already marked keeps the first one's score, as the server does. After a round starts the page re-reads
  `GET /learner/memory` (204 = no memory), so Settings is current. A saved résumé/JD pre-fills the card (only when
  both fields are empty); "Delete practice memory" clears a field only while it still holds that filled-in text, never
  what was typed or pasted since. Each is
  checked against the server's 18,000-character limit before sending. If rounds are unavailable (RAG down, or mock
  mode, where the endpoint returns 503 "Practice rounds aren't available in this demo"; a round answer's mock
  `/analyze` is refused 422 with the same text, and no retry is offered), the question service has no unused question left (a 4xx with
  `detail: {message, rag}`) or the request had no cookie (403, after the identity safety net below), the page falls
  back to untracked `POST /questions` and says why, with the server's own message when it gave one
  (`roundFallbackNote`; with cookies on, that the server couldn't set up this browser and to reload, never "cookies
  are off"); api-service's own 422s (bad
  inputs) are shown instead, and so is its 413 for a practice memory too large to load or save (`memoryTooLarge`:
  `reason: "memory_too_large"`, or that text from an older api-service), which says to delete it in Settings; a Delete
  that goes through (or answers 404) clears that advice wherever it is still shown (Home's error, Record's, the
  follow-up's, one kept with a Record take set aside for an exercise), and no other error. With cookies off no round is started at all (the button reads "Find questions", Home
  says rounds need cookies, and the résumé and JD go only to the untracked `POST /questions`, which keeps nothing).
  If a round answer comes back 401/404 and `GET /practice-rounds/{id}` confirms the round is
  gone, the page drops the round and returns Home, keeping the recording (a round follow-up's take goes with its
  Follow-up page, and Home says it was discarded); "Get my follow-up question" answered
  401/404 by api-service itself drops it too and says the round is gone (another tab may have deleted the memory), if Home is still on screen
  with nothing recording, counting down or analyzing; otherwise the next click finds out again. The question service's
  404 (passed on with `detail.rag`: the round's question left the question bank) keeps the round and says its
  questions changed, so start a new round for a follow-up (`followupRoundGone`). One follow-up request per round at
  a time: while it is out, Home drawn again (it is read again when shown) keeps the button disabled ("Picking a
  question…"), and a click sends nothing. Its error shows under the button on Home, also after Home is drawn again,
  until the next click; its reply counts only for the round it asked for. A follow-up that arrives after the
  user opened another result (the sample, a past answer) changes Results' round box only for that round's answers.
  That box is drawn again whenever the round changes (a new round or none, another tab's answer, the server's record):
  on an answer of a round since replaced it is hidden, and otherwise it names the question its "Next question" opens.
  Dropping a round (that, or "Delete practice memory") also drops a question picked from it: the Record page then
  shows "No question", as Skip does, and the next answer is sent without one. A Delete that answers while the Record or Follow-up page shows a round question
  (opened while the Delete was out) goes back to Home, which says the round is gone; while it is out, Start
  recording and Analyze on a round question wait (so no round answer is being analyzed when it answers), and
  Delete itself is refused during think time or a recording. "Start a new
  round", and a new round, drop a question picked from the old one too (no continue strip, no "question i of N"),
  unless an answer to it is under way (think time, a recording, a take or chosen video waiting for Analyze, also one
  set aside while a drill or retry runs, or its analysis, with the pick as the question; a drill or retry's own answer
  doesn't keep it): that answer still counts for
  the old round, which the server keeps, and its result clears the pick, so the next answer starts the new round.
  `GET /companies` fills the company list.
- **Record**: the chosen question, then record in the browser (MediaRecorder, webcam + mic, capped at
  1.2 Mbit/s video + 96 kbit/s audio, stops at 3 min, so an answer stays under 30 MB) or upload a file. Sending
  it (`runAnalysis` in `app.js`, `uploadStep` in `logic.js`): `POST /uploads` `{filename, content_type, size}`,
  then a `PUT` of the file to the signed `url` with exactly its `headers` (the progress bar tracks it), then
  `POST /analyze` with `upload_id` instead of `video`. Cloud Run refuses request bodies over 32 MiB, hence the
  direct upload. `/uploads` 404 (local compose, no bucket) sends the file to `/analyze` as multipart, as before;
  if `/uploads` or the PUT fails, a file of 30 MiB or less falls back to multipart, a larger one gets an error:
  "check your connection" only when nothing came back, otherwise the server's own reason (e.g. a 429 or 503
  detail, `uploadErrorText`), with "Try the upload again" (which re-runs the whole sequence) when that can help.
  A 429 from `/uploads` (busy) stops there for every size, with its message and "Try the upload again": `/analyze`
  would refuse the whole video the same way, only after receiving all of it. `/analyze` itself answers 429 when
  this browser already has 2 answers being analyzed or the server is busy with others (api-service `running`;
  `/uploads` says so before the PUT): its message, with "Try the upload again", which uploads the video anew.
  The one 429 that says the server (this instance) is busy with other answers (`serverBusy`) is first sent again by
  itself where the analysis starts, `POST /uploads` or a multipart `/analyze` (`busyRetry` in `app.js`): up to 3
  times, after its `Retry-After` seconds (10 without one, kept between 2 and 30: `busyWaitSeconds`), while the
  processing page says "Server busy, trying again in N s…", so Cloud Run can send it to an instance with room.
  Cancel ends the wait at once. Still busy after that, its message and "Try the upload again" as above. The other
  429s (this browser's 2 analyses, a rate limit) aren't sent again by themselves, and neither is an `/analyze` with
  an `upload_id`: the server drops that upload however it answers.
  `POST /uploads` answers 403 when the request had no cookie (it couldn't be found again): the page asks `GET /me`
  and asks for the ticket once more; still refused, a file of 30 MiB or less goes as multipart and a larger one
  says the server couldn't set up this browser (reload), without "Try the upload again". When that `GET /me`
  answered (so the cookie isn't being kept), an answer that needs the cookie (a typed Session ID, a round answer)
  isn't sent as multipart either, since `/analyze` would refuse it only after the whole upload: it gets the same
  reload message, without a retry.
  If `/analyze` answers 422 "upload wasn't found" and the file is 30 MiB or less, it is sent once more as
  multipart (`uploadLost`); a larger one gets "Try the upload again" (`analysisFailure`) once, after a `GET /me`
  in case the cookie changed; lost again, a final message says sending it again won't help (reload, or send 30 MB
  or less; `UPLOAD_LOST_AGAIN_TEXT`). With cookies off (`navigator.cookieEnabled === false`) `/analyze` can't find a direct
  upload, so a file of 30 MiB or less skips `/uploads` and goes as multipart (`uploadRoute`). A larger one still
  asks `POST /uploads`: a 404 (no direct upload, local compose) sends it as multipart; a ticket or the 403 for no
  cookie (the server does upload directly) stops there with a message that big videos need cookies, without
  "Try the upload again" (`uploadStep`). **Length**: speech and face analysis each give up after
  900 s, and nginx waits up to 1900 s for `/analyze` (`nginx.conf`), so grading after them still fits; measured on
  Cloud Run, analysis takes about half to two thirds of the video's length (docs/evidence/ms3), so the limit is
  10 minutes. A chosen file's duration is read first with a detached `<video>`, before it replaces the answer on the
  page; over 10 minutes it is refused with its length and the limit, and that answer stays (`MAX_VIDEO_S`,
  `videoTooLong`, `chooseUpload`). When the browser can't read it (gives up after 5 s or on error) the file is taken
  and sent, the speech and face services measure it, and over 10 minutes
  `/analyze` answers 422 with a message that is shown as is, without "Try the upload again" (`analysisFailure`).
  A 413 says the video is too large (`TOO_LARGE_TEXT`) only without a `detail` (nginx's body limit); api-service's
  (a round answer whose practice memory is too large) shows its text, to delete the memory in Settings. Neither
  offers "Try the upload again": a shorter video gets the same 413.
  A 502 says both speech and face analysis failed only when it carries api-service's own string `detail`; any other
  502 (nginx's HTML page when api-service is unreachable) says the analysis server couldn't be reached.
  A 504 from `/analyze` (nginx stopped waiting), or no answer once the whole request was sent, says the analysis
  may still finish and be saved, and to check Progress before sending the answer again, without "Try the upload
  again" (`ANALYSIS_MAY_FINISH_TEXT`): api-service keeps going, so an immediate re-upload would analyze it twice.
  In-page recording stops itself at 3 minutes and says so
  (`recordingStoppedText`). The answer is saved to this browser's history
  (the cookie, see below). A retry also sends `parent_session_id`, and a retry or exercise of a company practice
  answer sends the same `company_specific`/`company` (`questionOf` reads the result's `evaluation.company_context`),
  so it is graded with the same company guidance; the interviewer's follow-up, a new question, isn't. A round answer sends `practice_id` and an
  `attempt_id` that changes with the question. The Advanced Session ID is sent for the Record page's answer only
  and cleared after it is used: after a result, and also when that answer may still be saved under it (Cancel once
  the request was sent whole, a 504, no answer; `analysisMayFinish`), with a note next to the field, so the next
  answer never silently replaces that one. It is not sent with a practice-round answer (the round gives the answer its own ID),
  where a note next to the field says so and it stays for the next other answer. It is refused before anything is
  uploaded (`sessionIdProblem`; api-service would refuse it only after the whole video) with cookies off (Advanced
  says it needs cookies; the server's 403) and when it has the form of a round answer's own ID, `p` + 24 hex + `_`
  + attempt (the server's 422). A 409 "That upload was
  already analyzed." is shown as is, without "Try the upload again" (`uploadAlreadyAnalyzed`). The main menu waits
  while recording or analyzing, until the result or the error is on screen (a click before that would drop the
  exercise or drill the answer belongs to). Analyze waits during think time (disabled until it is cancelled or the
  recording is done) and while recording; Calibrate and Ask Pavlos cancel think time; a video chosen on the Upload tab while a
  recording runs is refused, and one chosen after a recording replaces the take (also right after Stop, before the
  recorder has handed the take over: see Follow-up): the Record tab drops its player,
  "Live estimate" and "Record again", so it never shows a take Analyze won't send. A file the page refuses (its type, such as an iPhone
  .m4v the picker offers, over 500 MB, empty, over 10 minutes, or not a video dropped on the drop zone) only shows why: the answer
  before it (a take with its player, or another video) stays, and Analyze with it. While a chosen video's length is
  read (at most 5 s) the answer before it stays and Analyze waits ("Checking the video's length…"); a later choice
  (also a refused one), a take or think time started, or the page left meanwhile wins and the video is dropped. The file input is cleared once its file is read, so
  choosing the same video again (after a take replaced it, or after it was refused) still counts. If the camera stops on its own (unplugged, or its permission taken back: its tracks
  end), the page turns it off, ends think time, gives back Start recording and Analyze and says "The camera stopped.
  Turn it on again."; the same if the recorder can't start. That message (only that one) goes when the camera is on again,
  and the text under the preview goes back to its usual wording (not "access was blocked" from an earlier refusal). The camera turns off when the analysis starts, and Results' "Review your video" plays
  the file that was analyzed. "Hide video" covers the live
  preview while the camera keeps recording (remembered in localStorage `grc_hide_video`). If the upload fails, the
  recording is kept and a "Try the upload again" button appears, also through a drill, retry or follow-up started
  meanwhile (see Follow-up); the line next to it says it is kept until you record or choose another (on the Follow-up
  page: how long that page keeps it). Recording needs https or localhost; on plain
  http the page says so.
  **Think time**: "Start recording" first shows the question with time to think ("I'm ready" skips it, Cancel or
  Esc goes back), then a 3-2-1, then the recorder starts (`prepPhase` in `logic.js`). The "Think time" choice
  (None, 15 s, 30 s, 1 min, 2 min; default 30 s) is kept for every question (localStorage `grc_think`); None still
  keeps the countdown. It and the Live hints checkbox are read from the controls (storage only sets them at load),
  so with storage blocked (cookies off for the site) the choice still holds until the page is reloaded.
  **Live hints** (`live-gaze.js`, on by default, the checkbox "Live hints: eye contact and lighting" is kept in
  localStorage `grc_live_gaze`): while the camera is on, about 10 frames a second go to MediaPipe Face Landmarker
  (tasks-vision 1.3.0 from jsdelivr, the same `face_landmarker.task` model the visual service uses) and to
  `gaze.js`. The ring around the preview is green when you look at the camera, amber after 1.2 s of looking away,
  dashed after 1 s with no face. About once a second a 480-px-wide copy of the frame goes to `lighting.js`; a
  problem is shown only when it appears in at least half of the last 4 checks (and at least 3 were judged), most
  important first: too bright, backlit, too dark, light from one side. Everything runs in the browser and nothing
  is uploaded. If the model can't load (offline, old browser, blocked CDN) the hint says so (it needs an internet
  connection) and recording works as before. If it loaded but 20 frames in a row fail (no WebGL, a lost GPU), the
  hints stop with their own notice that doesn't blame the connection (`live-gaze.js` sends `reason: "load"` or
  `"frames"`, `liveHintsOffText`). The notice stays through a recording and after it (no update comes once the
  hints give up, so the page keeps it); if they give up during one, are turned on during one (say, off and on
  again), or are still loading their model when it starts (a first visit, a slow network), there is no "Live
  estimate", which would cover only part of the take (`recordingShare`).
  The Calibrate button opens a popup (also opened by Re-calibrate in Settings): a new `cal…` session id of its
  own (never the Session ID field, and never reused by an answer), `POST /sessions/{id}/consent`
  `{training_consent, consent_version}`, then `/calibration`; after consent the popup shows the `withdraw_code` and
  Settings keeps it. Every code is kept in localStorage `grc_withdraw_codes` (a JSON array, oldest first, each once;
  `addWithdrawCode`); the one code older pages kept in `grc_withdraw_code` is copied into it on load and left in
  place (`withdrawCodesFrom`). Settings shows the newest. Cancel stops the task at once. With cookies off the popup
  says the calibration needs cookies and Start refuses before the task (consent and the clip would reach the server
  as two different browsers); a 403 from either call is shown with the server's message. When analyses are already running, api-service refuses
  the consent with a 429 before the task; places that fill during the minute can still get the upload a 429. The 429
  that says the server is busy with other answers is sent again by itself, as an answer's is (up to 3 times, after its
  `Retry-After`, the popup and Settings saying "Server busy, trying again in N s…"): the consent before the task until
  the popup is closed (then the calibration is cancelled), the upload (and a consent sent again before it) also with
  the popup closed, as the upload goes on. After a
  429, a 5xx, no answer, or a 409 saying an earlier upload of the same calibration is still being measured (its text
  shown as is; `calibrationRetryable`), the clip and step times are kept and "Upload again" sends them as they are
  (same session, no new task), until the popup is closed or a new calibration starts (an upload that fails after the
  popup was closed keeps nothing; Settings shows its outcome). An "Upload again" whose earlier upload already kept the
  measurements gets `already_measured: true` and shows as saved. The server keeps measurements by the consent it
  holds, so the box counts when the clip is sent: changed since Start (while consent was saved or the camera awaited,
  or before "Upload again"), its choice is sent to `/consent` again (same session) before the clip, and the box is
  held (disabled) until the upload's reply. Start runs a new calibration. While consent is sent and
  the camera is asked for, the status says so ("Saving your consent…", "Waiting for the camera…"); closing the popup
  then gives the calibration up (any camera it gets is stopped), and so does a recording, think time or an analysis
  started meanwhile. Reopening the popup before they answer takes that back: the status stays and the run goes on
  (a consent then refused as the server busy is still sent again by itself).
  During the task the overlay has the keyboard focus (on Cancel), the page behind it (header and main) is `inert`
  (also out of fullscreen), and Calibrate, Re-calibrate and Ask Pavlos do nothing: a popup or dialog would cover the
  targets, so only Cancel stops the task. Reopened during the upload, the popup and Settings keep
  "Uploading calibration…" until the outcome arrives; only a reopen after the run clears the old outcome.
  If the camera stops during the task (unplugged, or its permission taken back), nothing is uploaded and the popup
  says to start again: only a task that ran every step is sent, with `completed: true`.
  Every status is written to the popup and to Settings' calibration line, so an outcome that comes after the popup
  was closed (an upload that fails) still shows in Settings.
- **Processing**: "Analyzing your answer" shows four steps (`progress.js`): upload (real bytes sent), speech and
  eye contact (in parallel on the server), grading (skipped when there is no question). The server answers once,
  so the server steps are estimates that never reach 100% before the answer arrives. Upload is "Done" only once
  `/analyze` is sent whole (the video, or its `upload_id` after storage answered the `PUT` with 2xx); until then a
  full bar still reads as uploading. Cancel stops the upload;
  once the video is uploaded the server still finishes and saves the analysis, and a round answer still counts
  toward its round (the page reads the round again, see Practice rounds). Cancel also ends at once a wait for
  `GET /me` (the start-up one, or the one asked after a refused `POST /uploads`) and goes back to Record. After a
  round answer refused with 401/404, Cancel also stops the check whether the round still exists, and the error is shown.
- **Results**: metrics on the left (content scores, speech, eye contact); on the right, "Next steps recommended":
  items `{kind, area, instruction, goal: {metric, op, target}, baseline}` (content: rubric's weakest dimension;
  delivery: fillers, length, pace, long pauses; eye contact: only look-aways of 6 s or more), at most two, plus
  an optional follow-up question (`{kind: "content", area: "follow-up", optional: true, question}`, the grader's
  `recommended_follow_up`; answering it is a retry of this answer with that question and no `question_id`).
  The page's own picks (`localFollowups` in `logic.js`) show at once with `#re-exercises[data-source]` = `local`.
  For an answer api-service keeps for this browser (`keptOnServer`: not the sample, `history.saved` with its result
  stored, or reopened from History) the page also sends `POST /sessions/{id}/followups` (api-service `followups.py`;
  only the browser whose `grc_learner` cookie saved the answer gets them, others get 404). A non-empty list
  (`{followups: [...]}`, a list or one item) replaces the cards, with `data-source` = `api`; a 404 (another
  browser's answer, or a result no longer stored), any other error, no answer or an empty list keeps the local
  ones. A reply for a result no longer on screen, or older than the latest ask, is dropped, and so is one that
  comes while an exercise started from this answer is open: the card that opened it stays. The page's own goals
  are written as `followups.py` writes them (content: `content.scores.<dim>` `>=` one point up, at most 5), so its
  card and the server's for the same weakness are the same exercise (`sameExercise`). `goal.metric` is a
  tracked measure (`filler_count`, `fillers_per_min`, `duration_s`, `speaking_rate_wpm`, `long_pause_count`,
  `gaze_on_camera`, `score_mean`) or a rubric dimension (`specificity`, `scores.specificity`,
  `content.scores.specificity`, or `score` with `area`); `op` is `<`, `<=`, `>`, `>=`, `==` (or
  `lt`/`le`/`gt`/`ge`/`eq`) or `between` with `[low, high]`. With nothing to suggest, it says "nothing stands
  out" only when speech and face were both measured; otherwise it says what wasn't. When the speech or eye-contact
  service failed (named in the result's `unavailable`) it says that feedback was unavailable and to try again
  later, instead of blaming the microphone or the framing (`noExercisesText`). When content grading failed (`rag`)
  it never says "nothing to fix": only delivery was checked, try again later for content feedback. A saved grade
  shown without its full result (`storage` in `unavailable`, `history.reason: "graded_earlier"`) says the answer was
  graded earlier: one notice ("only its saved grade is shown", `historyNote`), and the Speech and Eye contact cards
  say their feedback wasn't kept, never "unavailable, try again later".
  Starting an exercise opens the **Follow-up** page: the goal across the top, question and recorder on the left,
  tips and "last time" on the right. "Answer a different question" keeps the exercise and lets you write a
  question or get one suggested (`POST /questions` again with the Home page's JD + résumé, else the grader's
  `recommended_follow_up`). It is still a retry; its result checks the goal against the new answer and shows a
  first-attempt vs this-attempt table from `GET /sessions/{id}` (`attempts`). Neither way changes the question of a
  recording in progress or during think time (the countdown shows the question; it says to cancel it first), and a suggestion that arrives after the user left this retry, or started recording, think
  time or an analysis, is dropped. One that arrives after a take was recorded or a video chosen since the press
  doesn't change that take's question either (it is sent with the question it was recorded under): it is kept, and
  the next press uses it without asking again. Leaving the page by the menu (Home, Drills, or Results and then its
  "Next question") drops the retry and the take made for it, as its Back does, so that take never becomes another
  question's answer on the Record page. That holds for a take stopped just before: the recorder hands it over a
  moment after Stop (longer in Firefox and Safari), and a take whose answer was reset or replaced since it started
  (the page left, an exercise started, a video chosen) is dropped then (`finishRec`, `answerGen`). A take waiting
  on the Record page is set aside when an exercise starts (a retry, a drill, a round follow-up), which always starts with no take and never sends it, and comes back to the Record page
  when the exercise ends (its Back, the menu, or its own result) with its player and "Live estimate" (none for a chosen video), its `attempt_id`
  and its error with "Try the upload again", so Home's Continue shows it again (`keepRecordTake`, `restoreRecordTake`). Recording or
  choosing another on the Record page replaces it as usual. Settings, Progress and Results (the menu's tab for a
  retry or follow-up) keep the retry: their Back returns to the Follow-up page with its take, question and goal, also
  when one of them was already behind it (Progress → Open → an exercise → Progress). Results' Back says so ("← Back
  to the exercise") while that page is open, and goes where it usually does once the exercise has ended (`resultsBack`;
  a past answer opened from Progress goes back to Progress first). Pressing the button that opened that exercise
  again on Results ("Retry this question", its Next steps card or "Try again") does the same while the page has a
  take: the same kind, answer, goal and question (`sameExercise` in `logic.js`) is the open exercise, so it goes back
  to it instead of starting it afresh. Any other exercise or question started from Results ("Try a different
  question", "Next question", another card) discards the take. After a failed upload there, the line next to "Try
  the upload again" says just that: "Your recording is kept while you stay on this exercise (Back from Settings,
  Progress or Results returns here); Home, Drills, this page's Back, or starting another exercise or question
  discards it." (the Record page keeps "…until you record or choose another").
  **Speech extras**: *Pace over time* charts words per minute in 10-second stretches (every 5 s) with the 120–160
  band shaded and one sentence on the shape (steady, sped up, slowed down); it uses the audio service's
  `rate_mode`, so with "articulation" pauses don't count as speaking time and the chart agrees with the Speaking
  rate tile (`paceSeries`, `paceSummary` in `logic.js`; hover or focus a point for its value, "As a table" lists
  them). *Hedging words* ("I think", "kind of", "maybe", …; `findHedges`) are listed and marked in the
  transcript next to the fillers; it's a word list, so the page calls it worth noticing, not a score.
  **Try a different question** (Results header): goes straight to Record with a question you haven't answered in
  this tab: the rest of Home's list, else a new one for the role (`POST /questions` with Home's JD + résumé), else
  the grader's `recommended_follow_up`; with none of those it opens Home's "Type a question". A new one for the role
  can take a minute: it is used only if Results is still on screen and nothing is recording, counting down or being
  analyzed; otherwise the page stays as it is and the questions are kept for the next press. A take waiting on the
  Record page stays, now under that question, as when a question is picked on Home. Hidden for practice-round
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
  (no visible windows, never "0%"), "We didn't hear an answer", grading unavailable, not saved to history (history
  storage down, or `history.reason: "no_cookie"`: the request had no cookie, so nothing was kept; `historyNote`
  says cookies are off only when they are, else that the server couldn't set up this browser). `"session_id_taken"`
  says the page has cleared the Session ID, so the next answer gets a new one. Saved with `history.result_stored:
  false` (its full result couldn't be stored), it says only the scores will be in the history and to download the JSON.
- **Progress**: `GET /progress` (one card per metric with a sparkline of the newest 500 answers and first → latest over all of them) and `GET /sessions`
  (past answers; Open → `GET /sessions/{id}`, shown only if Progress is still on screen and no answer was started
  meanwhile). `GET /sessions` lists at most 200 answers, newest first, and its `total` counts all of this browser's:
  the header says the total ("205 saved answers in this browser."), and while fewer are listed a "Show older
  answers" button adds the next ones (`GET /sessions?offset=<rows listed>`), skipping any already listed (an answer
  saved meanwhile moves the rows down one). Without `total` (an older api-service) the header counts the rows listed
  and there is no button. Empty and "history unavailable" states.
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
- **Settings**: Re-calibrate, practice memory (`GET` / `DELETE /learner/memory`, re-read whenever Settings opens;
  deleting it keeps the history; "Nothing saved" and no Delete button only when the read answered 204: when it
  fails, Settings says it couldn't check and keeps Delete (a 413 for a memory too large to load shows the server's
  text, to delete it; a Delete that goes through clears that advice on Home and Record too), and a Delete answered
  404 says there was nothing; only the
  newest read counts, and a read answered after a Delete is ignored, so it can't bring the deleted résumé back;
  a delete status such as "Deleted." or "Couldn't delete: …" goes once a read sent after that Delete answered finds a
  memory again (a slower one sent before it leaves the status), but "Deleting…" stays until the DELETE answers),
  `DELETE /sessions` (saved answers and their stored results; the reply's `not_deleted` counts answers that
  couldn't be deleted now, and the page says how many and to press the button again, never "nothing to delete",
  `forgetText`), `POST /consent/withdraw` (the button sends `{}` for this browser's cookie, then `{withdraw_code}`
  once per code in `grc_withdraw_codes`, and reports the total; a refusal such as a 429 is shown with the server's
  message), or a pasted `{withdraw_code}`, and the browser id from `GET /me`, with a note on losing the cookie (see Identity).

Look: one colour per skill (content, speech, eye contact) used in Results, Drills and Progress; dark mode follows
the system and the toggle in the top bar overrides it (localStorage `grc_theme`).

Back buttons: Record → Home, Follow-up → Results (or Drills), Results → Home (or Progress or Drills when opened from
there; the Follow-up page while it is still open), Drills, Progress and Settings → the page you came from. Those three retrace the way you came (Record → Settings →
Progress: Back, Back is Record), and one opened again from the menu goes back where it went the first time, so Back
never bounces between two of them. They skip the processing screen, a Follow-up page whose retry has ended
(answered, or its round deleted), and Record once nothing is chosen there and no take of its own waits (its answer
was analyzed, which clears Home's pick and Record's question box: the next question is picked on Home). A Follow-up
page still open comes back with its take, however the way there went (a page
opened again from the menu that was behind it keeps it on the trail). Results' Back to Progress or Drills counts as
a Back, so their own Back never returns to Results. A past answer opened from Progress is a new visit to Results: Back goes to Progress,
then on the way Progress was reached (an open Follow-up page with its take, Settings, Record while a question is
chosen there), never round between the two.

Identity: api-service's HttpOnly cookie `grc_learner` is the only browser identity (history, practice memory,
rounds, consent and withdrawal). Without it (a private window closed, cookies cleared, a year without a visit) the
browser loses access to its history and practice memory: they stay on the server, and only a browser holding the
cookie can delete them, so Settings says to delete them there first. Same-origin requests send it on their own; the page sends no `X-Client-ID` or
`client_id`, and removes the old localStorage `grc_client_id` on load. Every API call (fetch and XHR to `/api`, never
the PUT to storage) sends `X-GRC-Page: 1`: api-service gives a new cookie only to a `GET /me` with it, which a link or
form from another site can't send. On start the page calls `GET /me` first, and
every later API call waits until it has answered (or failed), the user's own included (starting a round, the
calibration, Analyze, Settings' own `GET /me`), so a first visit gets one cookie before any other call. A start-up
`GET /me` that fails (no answer, or Cloud Run's own 429/503, which sets no cookie) is tried again after 1 s and 3 s.
Safety net, with cookies on (the tries all failed, or the site's cookies were cleared mid-tab): a 403 "Cookies are
off in this browser…" makes the page send one more `GET /me` (calls made meanwhile wait for it) and repeat the
refused request once (`call()`: rounds, `POST /uploads`, consent, calibration; api-service refuses these before
doing anything). An `/analyze` refused that way, or answered with `history.reason: "no_cookie"`, also triggers the
`GET /me`, but is never sent again by itself: a refused one, once that `GET /me` has answered, says the server
couldn't set up this browser for this answer, with "Try the upload again" (`IDENTITY_RETRY_TEXT`), which keeps the
recording; once per video: refused again after a `GET /me` that answered (the cookie isn't being kept), it says to
reload, without the retry, and so does one whose `POST /uploads` was already refused again after an answered `GET /me`
(`stuck` in `runAnalysis`). Any other no-cookie refusal shown with cookies on (or that one when the `GET /me` failed too) says the
server couldn't set up this browser and to reload (`identityText`), not that cookies are off.
api-service keeps nothing for a request without its cookie: `/analyze` still answers, with `history: {saved: false, reason: "no_cookie"}` (Results says so), and practice rounds,
`PUT /learner/memory`, `POST /uploads`, consent and calibration answer 403 with a message the page shows. With cookies off
(`navigator.cookieEnabled === false`) Home, Settings, Progress and Advanced say what needs cookies (history, practice
rounds and memory, calibration, videos over 30 MB where the server uploads them directly, a Session ID), and the page doesn't start a round or a calibration
or send a Session ID.

Health pill: `GET /health` once a minute while the tab is visible, one at a time, given up after 10 s ("unreachable");
a service reported `starting` (waking from zero) shows as "starting", not "down".

**Ask Pavlos** (header and Results): a lighthearted guidance dialog showing a fictional $500/session
price. Choose a topic to prepare a `mailto:` draft to Pavlos Protopapas at the address on his
[Harvard faculty profile](https://seas.harvard.edu/person/pavlos-protopapas). The user sends it from
their email app; no answer data is attached automatically and there is no booking or payment flow.
The independent classic script `pavlos.js` lets this dialog work in a direct `file://` preview too. Before it
opens, it sends a cancelable `pavlos:open` event to `document`: `app.js` ends think time (as Calibrate does) and,
while recording, cancels the event (no dialog) and says "Stop your recording first, then ask Pavlos.", since the
modal would hide Stop. During the calibration task it cancels it too, without a hint (the task overlay hides the page).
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
