# Consented training data for the gaze classifier

With a user's consent, the app runs a one-minute guided **calibration task** and keeps the
measurements from it (never the video) as labeled training data for the gaze classifier. Because
the app tells the user where to look and when, the labels are exact and automatic: no cue words,
no hand labeling. The same task also gives the classifier what it lacks most: minutes of real eye
contact, needed to measure how often it would wrongly say "you looked away."

| Who | Does | Section |
|---|---|---|
| Frontend (Yide) | Consent checkbox, the calibration task, uploading it | done: `src/frontend/app.js` (Record → "Calibrate eye contact" popup, Settings → Withdraw; the old api-service page is gone); spec in [Frontend](#frontend) |
| api-service (Yide) | Saving consent and the task, calling visual, withdrawal | done: `POST /sessions/{id}/consent`, `POST /sessions/{id}/calibration`, `POST /consent/withdraw` in `src/api-service/main.py`, 8 tests; spec in [api-service](#api-service) |
| Visual | Keeps features when asked (`keep_features`) | done |
| Training | Ingests consented sessions into the pipeline | done: [Training](#training) |

## How it flows

```
user ticks "help improve eye-contact feedback"      (optional, unticked by default)
  → frontend: POST /sessions/{id}/consent            → api-service writes consent.json
  → frontend runs the calibration task, recording it
  → frontend: POST /sessions/{id}/calibration         → api-service writes calibration.webm + gaze_task.json
      → api-service calls visual /analyze with keep_features = (user consented)
          → visual writes calibration_evaluate.parquet  (only if keep_features)
  → training: ingest_sessions.py → new pipeline inputs → pipeline → promotion gate
```

Without consent, the calibration task still runs (it will drive per-person calibration later),
but `keep_features` is false and nothing is kept.

## The contract

Everything lives in the session's folder:

```
gs://ac215-grc-sessions/sessions/<session_id>/
├── consent.json                     written by api-service
├── calibration.webm                 uploaded by frontend, saved by api-service
├── gaze_task.json                   built by frontend, saved by api-service
└── calibration_evaluate.parquet     written by visual, only with consent
```

### consent.json

```json
{
  "schema_version": 1,
  "session_id": "a1b2c3",
  "user_hash": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  "training_consent": true,
  "consent_version": "2026-11-v1",
  "consented_at": "2026-11-13T18:04:12Z",
  "withdrawn_at": null
}
```

- `user_hash`: a pseudonymous id, the same for all of one user's sessions (so the classifier's
  evaluation can keep each person's sessions together), and never their name or email. See
  [api-service](#api-service) for how to compute it.
- `consent_version`: which consent text the user saw. Change it whenever the text changes.
- `training_consent: false` is valid and means: don't keep anything.
- `withdrawn_at`: set when the user withdraws; from then on the session is ignored.

### gaze_task.json

```json
{
  "schema_version": 1,
  "session_id": "a1b2c3",
  "completed": true,
  "app_version": "0.4.2",
  "screen": {"width_px": 1512, "height_px": 982},
  "steps": [
    {"target": "camera",        "start_s": 2.1,  "end_s": 12.1},
    {"target": "screen_script", "start_s": 12.9, "end_s": 27.9},
    {"target": "top_left",      "start_s": 28.7, "end_s": 33.7},
    {"target": "top_right",     "start_s": 34.5, "end_s": 39.5},
    {"target": "bottom_left",   "start_s": 40.3, "end_s": 45.3},
    {"target": "bottom_right",  "start_s": 46.1, "end_s": 51.1},
    {"target": "camera",        "start_s": 51.9, "end_s": 61.9}
  ]
}
```

- `start_s` / `end_s`: seconds **from the start of the recording**, when the prompt for that step
  appeared and disappeared. Don't try to add a "settling" delay; the training side trims the
  edges of every step.
- `target` must be one of: `camera`, `screen_script`, `desk_note`, `top_left`, `top_right`,
  `bottom_left`, `bottom_right`. Left and right are the **user's** own (the left of their screen).
- `completed: false` if the user skipped or quit partway; the session is then not used.
- There must be at least one `camera` step, and should be two (first and last).

## Frontend

### 1. Consent

A separate, optional checkbox, **unticked by default**, before the calibration task. Using the
app must not depend on it. Suggested text (if you change it, change `consent_version`):

> **Help improve eye-contact feedback (optional).** If you agree, we keep measurements of where
> your face and eyes were pointing during the one-minute calibration exercise, not the video
> itself, to train our eye-contact model. They're stored under a random ID, never your name. You
> can withdraw at any time in Settings, and we'll delete them. Your feedback works the same either way.

Send it before the task: `POST /sessions/{id}/consent` with
`{"training_consent": true|false, "consent_version": "2026-11-v1"}`, using a session id of its own
for the calibration (not an interview answer's). The browser is identified by the HttpOnly
`grc_learner` cookie that api-service sets (`src/api-service/identity.py`); the page sends no id and
can't read the cookie. The first browser to use a session id owns it; another browser gets 409.

Settings needs a **Withdraw** button calling `POST /consent/withdraw` with `{}` (this browser, by its
cookie). Show the `withdraw_code` from the consent response so the user can withdraw from elsewhere.

### 2. The calibration task

About one minute, full screen if possible, recorded with the same `getUserMedia` + `MediaRecorder`
setup as the interview recording, but **as its own clip**. The sequence:

| Step | Target | Seconds | What the screen shows |
|---|---|---|---|
| 1 | `camera` | 10 | "Look into your camera" with an arrow pointing at where the camera usually is (top center); no dot to look at on screen |
| 2 | `screen_script` | 15 | A short paragraph in the middle of the screen: "Read this silently" |
| 3 | `top_left` | 5 | A dot in the top-left corner of the screen |
| 4 | `top_right` | 5 | A dot in the top-right corner |
| 5 | `bottom_left` | 5 | A dot in the bottom-left corner |
| 6 | `bottom_right` | 5 | A dot in the bottom-right corner |
| 7 | `camera` | 10 | "Look into your camera" again |

Optional extra step, only if you can ask for it naturally: `desk_note`, "look down at a paper on
your desk, as if reading notes," for 5 seconds.

Show each prompt with a short gap (about 0.8 s, blank screen) between steps, so eye movements
between targets fall outside the labeled times.

### 3. Timing (the part that has to be right)

All times are relative to when recording actually started:

```js
let t0 = null;
const steps = [];
recorder.onstart = () => { t0 = performance.now(); runSteps(); };

function showStep(target) {                 // call when the prompt appears
  steps.push({ target, start_s: (performance.now() - t0) / 1000 });
}
function hideStep() {                       // call when the prompt disappears
  steps[steps.length - 1].end_s = (performance.now() - t0) / 1000;
}
```

Start the first step only after `onstart` fires, round times to 2 decimals, and if the user
leaves or cancels, still upload with `"completed": false` (or don't upload at all).

> **TODO:** the current calibration card writes the planned schedule rather than measured times
> (seen in session `cal20261115020146_edac74`). Switch to the measured times above before
> collecting data from real users.

### 4. Upload

When the task ends: `POST /sessions/{id}/calibration` as `multipart/form-data` with
`video` (the `.webm`) and `gaze_task` (the JSON above as a string).

### 5. Check before handing over

- [ ] Consent checkbox is unticked by default; the app works fully without it.
- [ ] `gaze_task.json` validates against the example: every step has a valid `target`,
      `end_s > start_s`, times increase, two `camera` steps.
- [ ] Record yourself, then play the video back and check at two step start times that you're
      looking where the step says (times off by more than about half a second is a bug).
- [ ] The corner dots are in the user's own corners (top-left is the left of their screen).
- [ ] The video isn't mirrored when saved (the live preview may be mirrored; the file shouldn't be).

## api-service

### 1. `POST /sessions/{id}/consent`

Body: `{"training_consent": bool, "consent_version": str}`. The session id is claimed for this
browser (`owner.json`; 409 if another browser owns it). Write `sessions/<id>/consent.json` (format
above) with the browser's pseudonym, computed from its `grc_learner` cookie token:

```python
import hashlib, hmac, os
salt = os.environ["GAZE_USER_HASH_SALT"]          # from Secret Manager, never in the repo
user_hash = hmac.new(salt.encode(), browser_token.encode(), hashlib.sha256).hexdigest()
```

The same `user_hash` keys the browser's saved answers and session ownership. Using a secret salt
means the hash can't be reversed into the token by guessing. Create the secret once
(`gcloud secrets create gaze-user-hash-salt` with a long random value) and give api-service's
service account `roles/secretmanager.secretAccessor` on it. Never log the token.

### 2. `POST /sessions/{id}/calibration`

Multipart: `video` and `gaze_task`.

1. Validate `gaze_task` against the contract (valid targets, `end_s > start_s`, `schema_version` 1).
   Reject with 422 otherwise.
2. Save `sessions/<id>/calibration.webm` and `sessions/<id>/gaze_task.json`.
3. Read `consent.json`. Call visual exactly as for the interview video, plus one field:

   ```json
   {"session_id": "a1b2c3", "media_uri": "gs://ac215-grc-sessions/sessions/a1b2c3/calibration.webm",
    "keep_features": true}
   ```

   `keep_features` is true **only** if `training_consent` is true and `withdrawn_at` is null.
   Visual then writes `calibration_evaluate.parquet` next to the video (its service account
   already has write access to the sessions bucket). Consent is read again once visual is done:
   if it was withdrawn meanwhile, what visual wrote is deleted.
4. The calibration clip doesn't need to appear in the user's feedback.

### 3. `POST /consent/withdraw`

Body: `{}` (this browser: `user_hash` from its cookie) or `{"withdraw_code": "<64 hex>"}` (the code
returned at consent, usable from any device). For every session whose `consent.json` has that hash:
set `withdrawn_at` to now and delete `calibration_evaluate.parquet` and any calibration clip left. Those
sessions are found through an index written with each consent, `consents/<user_hash>/<session_id>` (not by
reading every `consent.json`; the first withdrawal on an older bucket builds it once); a withdrawn
session's entry is then removed (a consent given again adds it back). Then let the
training owner know the hash (or its first 12 characters), so it's removed from existing training
inputs (see [Withdrawal](#withdrawal-and-deletion)).

### 4. Check before handing over

- [ ] With consent: after a calibration upload, the session folder has all four files.
- [ ] Without consent: `consent.json` says `false`, and there's no `calibration_evaluate.parquet`.
- [ ] Two sessions from the same browser get the same `user_hash`; different browsers don't.
- [ ] Withdrawing sets `withdrawn_at` and deletes the features for all that user's sessions.
- [ ] No cookie token appears in any log.

## Training

Already built (`src/training/ingest_sessions.py`). It reads every session folder, keeps only
sessions with consent that wasn't withdrawn, a completed task and saved features, and checks
quality before using any: the face is visible in at least 70% of task frames, there are at least
5 seconds of eye contact, the camera step measures roughly like eye contact, and left and right
point the right way (catching mirrored videos). Every session's outcome, accepted or why not, goes
into `ingest_report.json`. Only the features are copied, never video.

```zsh
cd "$ROOT/src/training"
rm -rf inputs_team_v1 && mkdir inputs_team_v1 &&
  gcloud storage rsync -r gs://ac215-grc-ml/training/gaze/inputs/v1 inputs_team_v1 &&
  gcloud storage cp gs://ac215-grc-ml/training/gaze/automation/approved_sessions.json . &&
  uv run python ingest_sessions.py --sessions gs://ac215-grc-sessions/sessions --base inputs_team_v1 --out inputs_v2 \
    --approved approved_sessions.json &&
  gcloud storage cp -r inputs_v2/* gs://ac215-grc-ml/training/gaze/inputs/v2/ &&
  ./run_pipeline.sh v2
```

`rsync` into a fresh folder puts `frames/` and `labels/` at its top (`cp -r` into an existing folder
nests them one level down; ingest refuses such a `--base` rather than silently leave out the team's data).
The steps are chained with `&&`: if ingest stops partway, nothing is uploaded or trained, and `inputs_v2`
is left as it was (ingest builds `inputs_v2.partial` and swaps it in only once everything worked).

App users appear in results as `app_<first 12 characters of their hash>`, and the evaluation
holds each of them out as a person, like the team members.

### Review before training

Anyone can get a cookie, consent and send a calibration whose step labels are whatever they chose, and each
cookie counts as one more person in the gate's held-out checks. So only sessions a reviewer has approved
train: read `ingest_report.json` and keep the sessions you can vouch for (people you recruited, who told you
their session id). `--write-approval` lists every accepted session with hashes of its labels and features; a
session relabelled or re-recorded after review no longer matches and waits again.

```zsh
uv run python ingest_sessions.py --sessions gs://ac215-grc-sessions/sessions --out inputs_review \
  --write-approval approved_sessions.json
# delete the entries you can't vouch for, then:
gcloud storage cp approved_sessions.json gs://ac215-grc-ml/training/gaze/automation/approved_sessions.json &&
  rm -rf inputs_review     # it holds every consenting user's features, reviewed or not
```

The list covers every valid session, the ones approved in an earlier review too (an ingest checks clips already
in `--out` again), so keep their entries: the uploaded file replaces the old one. A manual ingest needs
`--approved`, `--write-approval` or, for local experiments never uploaded, `--unreviewed`.

The automatic retrain (`prepare_inputs.py`, `retrain.yml`) reads that file and takes no other app session;
without it, it trains on the curated team data alone. For a manual run, pass `--approved approved_sessions.json`
to the ingest above.

## Withdrawal and deletion

When a user withdraws, api-service removes their features from the sessions bucket. The training
owner then removes them from every training input version and re-runs the pipeline, so no future
model is trained on them:

```zsh
H=<first 12 characters of the user_hash>
gcloud storage rm -r "gs://ac215-grc-ml/training/gaze/inputs/*/frames/app_${H}_*"
gcloud storage rm "gs://ac215-grc-ml/training/gaze/inputs/*/labels/app_${H}_gaze_labels.json"
```

Local ingest folders on every machine that ran one (`src/training/inputs_*`, `inputs_review`, and any
`.partial` left by a stopped run) hold them too: delete them, or run the same ingest again, which drops the
withdrawn user's clips.

Earlier pipeline runs hold the user's per-frame features too: each run's frame table
(`pipeline_runs/<tag>/table/*.csv`) and each model's list of misclassified frames
(`pipeline_runs/<tag>/runs/*/errors.csv`: person, clip, time and every feature). Older runs also left a
scratch copy of the latter in `pipeline_runs/<tag>/work/`, which nothing reads. Delete those of every run
whose table lists the user:

```zsh
for info in $(gcloud storage ls "gs://ac215-grc-ml/training/gaze/pipeline_runs/*/table/*.info.json"); do
  if gcloud storage cat "$info" | grep -q "\"app_${H}\""; then
    run="${info%/table/*}"
    gcloud storage rm "$run/table/*.csv" || true
    gcloud storage rm "$run/runs/*/errors.csv" || true
    gcloud storage rm -r "$run/work" || true
  fi
done
```

A training job started by hand with `src/training/submit.sh` on a table that holds app users writes the
same file to `gs://ac215-grc-ml/training/<config name>/runs/<tag>/model/errors.csv`: delete that job's
whole `runs/<tag>/` folder too (`gcloud storage rm -r`).

Older promoted models also kept a copy of `errors.csv` in their registry folder. Nothing reads it there
(serving and `release.py` use only `model.joblib`, `metrics.json` and `run_info.json`), so delete it from
every candidate:

```zsh
gcloud storage rm "gs://ac215-grc-ml/training/gaze/registry/candidates/*/errors.csv" || true
```

If W&B logging was on, older runs sent the same frames to W&B: a `top_errors` table and an `errors.csv`
in the run's `model` artifact (newer runs send neither). Deleting a run keeps its artifacts unless you
ask, so delete each run whose `cv_folds` table lists `app_<H>` together with its artifacts: tick "Delete
artifacts" in the UI, or `wandb.Api().run("benzyl/grc-training/<run id>").delete(delete_artifacts=True)`.
Then check the project's Artifacts tab that no `model` version or `run-<run id>-top_errors` table from
those runs is left.

What these steps leave: each run's `metrics.json` (in `runs/*/`, the registry and, for older runs,
`work/`) keeps the user's own results under `app_<H>`: frame and look counts, share of frames on camera,
and the model's and rule's accuracy, F1, recall and false flags on them. No frames, clips, times or
features. `run_info.json` (its `split`) and the table's `*.info.json` name the person too. A
registered model's `metrics.json` and `run_info.json` are checksummed in its `release.json`, so they
can't be edited; to remove them, delete the whole run and candidate folder (see below).

Each uploaded `inputs/*/ingest_report.json` lists the user's sessions too (an accepted row holds stats
taken from their features). Rewrite each without the user's rows:

```zsh
for f in $(gcloud storage ls "gs://ac215-grc-ml/training/gaze/inputs/*/ingest_report.json"); do
  gcloud storage cp "$f" report.json &&
    uv run python -c 'import sys, ingest_sessions as i; print(i.scrub_report(sys.argv[1], sys.argv[2]), "rows")' \
      report.json "app_${H}" &&
    gcloud storage cp report.json "$f"
done
rm -f report.json
```

`automation/approved_sessions.json` holds only session ids and hashes, no features; a withdrawn session in it
is skipped by the consent check, so it can stay (or be deleted from the file).

Training images (`grc-training` in Artifact Registry) hold no inputs: `src/training/.dockerignore` leaves out
`inputs_*/`, `*.partial/`, `report.json` and every CSV and parquet file at any depth. An image built from
`src/training` before that rule while an `inputs_*` folder sat there (after an ingest, as in the steps above)
may hold app users' features and labels. If that happened, delete those image versions:

```zsh
gcloud artifacts docker images list us-central1-docker.pkg.dev/ac215-peter/grc/grc-training --include-tags
gcloud artifacts docker images delete us-central1-docker.pkg.dev/ac215-peter/grc/grc-training@<digest> --delete-tags
```

The ML bucket has soft delete turned off (`infra/gcp_setup.sh`), like the sessions and learners
buckets, so these files can't be restored afterwards.

Consents given on the page api-service served at its own address until 2 December 2026 were filed under
that page's random id (kept in that browser) and never showed a withdraw code. Opening the api-service
address in the same browser shows a small page with a **Withdraw that consent** button
(`POST /consent/withdraw {"client_id": ...}`; that id grants withdrawal only).

This deliberately breaks exact reproduction of earlier runs that used their data: honoring
withdrawal comes first. Models already trained on the user's data are not replaced: each promoted model
keeps its own folder, `registry/candidates/<run name>-<hash>/`, for good, and a later run only adds a
folder and moves `CANDIDATE.json`. For a real product, retrain without the user, then delete the older
candidate folders (`gcloud storage rm -r`) and their `pipeline_runs/<tag>/` folders. Keep the live
release's: the `visual` deployment's `GAZE_MODEL_MANIFEST` names its `pipeline_runs/<tag>/release.json`,
whose `model_dir` is its candidate folder, and a `visual` pod that starts without them is never ready.

## Privacy rules

- Opt-in, separate from using the app, and withdrawable at any time.
- Training uses features derived from face landmarks, never video. The calibration video stays in
  the sessions bucket under the same retention as interview videos.
- Pseudonymous ids only; the salt that makes them stays in Secret Manager.
- Only the team's service accounts can read the training inputs.
- For this class project, test with team members as the users. Collecting real users' face data
  for training would need properly reviewed informed consent and possibly an ethics review.
