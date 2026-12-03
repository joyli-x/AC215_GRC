# MS4 frontend evidence

Screenshots of the frontend (`src/frontend`, http://localhost:3000) calling api-service through `/api`.
The browser system tests in `tests/system/test_user_flows.py` captured them, so every screenshot is a
state the tests check. Regenerate them with the steps in [docs/TESTING.md](../../TESTING.md); the tests
write to `tests/system/screenshots/`.

**How they were made:** api-service ran in mock mode (`MOCK=1`), so `/analyze` returns the fixed sample result
(the "API · ok · mock" pill and the "Mock mode" notice). Mock mode has no question bank, so two flows use
stubbed responses in the same shape as the real API: the practice round (`POST /practice-rounds`, `/followup`)
and the drill questions from the bank (`POST /questions`). The in-browser recording (03) used Chromium's fake
camera.

| File | Screen | What it shows |
|---|---|---|
| `01_home.png` | Home | Three ways to start; "Match a question to a job" opened |
| `02_record.png` | Record | "Respond": the chosen question, record or upload, Analyze on the right, Calibrate button |
| `03_record_video_hidden.png` | Record | Webcam on with the preview hidden; recording still works |
| `04_calibrate_popup.png` | Record / Settings | Eye-contact calibration popup with the optional training consent |
| `05_results.png` | Results | Metrics on the left (content, speech, eye contact); "Next steps recommended" on the right |
| `06_followup_exercise_page.png` | Follow-up | One exercise: goal across the top, question and recorder, tips and "last time" |
| `07_exercise_goal_check.png` | Results | After an exercise: goal check ("Not yet"), first vs this attempt |
| `08_retry_compared.png` | Results | A plain retry compared with the first attempt (`parent_session_id`) |
| `09_practice_round.png` | Home | A practice round: four questions picked for the role, progress |
| `10_drills.png` | Drills | Targeted drill: model contrast (weak vs strong), prompt, goal, syllabus |
| `11_drill_from_question_bank.png` | Drills | Drill prompt taken from the question bank, with its source link |
| `12_progress.png` | Progress | Trend per skill (`GET /progress`) and past answers (`GET /sessions`), retry marked |
| `13_settings.png` | Settings | Re-calibrate, practice memory, saved history, withdrawal code |
| `14_state_no_face.png` | Results | "We couldn't see your face", never "0%" |
| `15_state_partial_result.png` | Results | Visual service down: "Eye-contact feedback unavailable", the rest still shown |
| `16_state_upload_failed.png` | Record | Upload failed: the recording is kept, "Try the upload again" |
| `17_state_progress_empty.png` | Progress | Empty state for a new browser |
| `18_ci_green_run.png` | GitHub Actions | CI run #25 on `main` (commit 0f201f3): lint, build, unit tests with coverage per service, integration and browser system tests, all green |
| `18_ci_green_run.png` | GitHub Actions | CI run #25 on `main` (commit 0f201f3): lint, build, unit tests with coverage per service, integration and browser system tests, all green |

Not shown here: a run against the real services (audio, visual, interview-rag). The MS3 cloud run of one
answer end to end is in `../ms3/cloud_full_analyze.json`.
