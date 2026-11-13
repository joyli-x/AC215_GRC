# Visual Component: Face and Body Language Analysis

Analyzes an input face video with MediaPipe's Face Landmarker. Each video is decoded at a fixed fps, run through the landmarker, turned into features (face visibility, gaze, head pose, expression).

## Structure

```
src/visual/
├── scripts/
│   ├── frames.py
│   ├── landmarks.py
│   ├── features.py
│   └── recompile.py
│   └── video_quality.py
│   ├── aggregate.py
│   └── feature_config.py
├── config.py
├── pipeline.py
├── test.py
├── api.py
├── Dockerfile
└── models/
```

## Setup

Before doing anything else, for development and testing run:

```bash
uv sync

mkdir -p models

curl -L -o models/face_landmarker.task \
  https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task

ls -lh models/face_landmarker.task
```

Keep `models/*.task` in `.gitignore`. In Docker, download it in the image build.

## Quick check

Run the sanity test on a short input clip (5-20 s):

```bash
uv run test.py my_clip.mp4 --model models/face_landmarker.task
```

Using Google FaceLandmarker, it checks timestamps, frame spacing, detection rate, and landmark/blendshape/matrix shapes, then writes images to `debug_out/`. Open them:

- `frame_first.jpg` / `frame_mid.jpg` / `frame_last.jpg`: the face should be **upright**.
- `contact_sheet.jpg`: green dots on the face, red dots on the irises.

Run all commands from `src/visual/` so imports resolve.

## Running the pipeline

```bash
uv run pipeline.py path/to/video.mp4              # run all stages, reuse cached outputs
uv run pipeline.py path/to/video.mp4 --from v2    # rerun v2 onward
uv run pipeline.py path/to/video.mp4 --force      # rerun everything
```

Outputs go to `out/<video_stem>/` with one parquet file per stage, plus a `config.json` recording the settings used.

 
```
out/<video_stem>/
├── config.json              # settings used for this run
├── visual.json              # output json
├── landmarks.parquet        # raw per-frame output
├── video_quality.parquet    # lighting/video output
├── evaluate.parquet         # per-frame features
├── recompile.parquet        # per-window aggregates
```
 
`landmarks.parquet` columns: `t_ms`, `detected`, `landmarks` (1434 floats = 478x3, null if no face), `matrix` (16 floats = 4x4, null if no face), and one `bs_<name>` column per blendshape (52, NaN if no face). `pipeline.py` reshapes these back to arrays when loading.


## Stages


| Stage | Input | Output |
|---|---|---|
| v0: frames | video file | stream of `(timestamp_ms, RGB frame)` at `fps` |
| v1: landmark | v0 frames | per frame: 478 landmarks, 52 blendshapes, 4x4 transform matrix; `detected=False` rows where no face is found |
| video_quality | video + v1 landmarks | per-frame exposure metrics and flags, measured on the face (see `lighting.py`) |
| v2: evaluate | v1 output | per-frame: usability, head pose, eye-in-head angles, gaze error, `on_camera`, blendshape columns |
| v3: recompile | v2 + lighting | per-window medians / ratios / lighting flag fractions |
| v4: aggregate | v3 + v2 | final JSON in the schema below |

v1 is the slow stage. It stores raw output only, so you can change v2 formulas without rerunning the landmarker.


## Configuration
 
Edit `config.py`: `fps`, `window_s`, `model_path`, `out_root`, `min_face_frac`. `pipeline.py` compares the current config to the `config.json` saved in the output folder and reruns every stage if they differ, so changing `fps` or `window_s` won't silently reuse stale output.

## Things to know

- **Timestamps must be strictly increasing** in VIDEO mode, or MediaPipe raises an error.
- **Phone video:** variable frame rate and rotation metadata are common. Check the saved frames for orientation, and prefer real timestamps (`CAP_PROP_POS_MSEC`) over `index / fps`.
- **Gaze is relative to the head**, not a calibrated screen position.
- **Blendshapes are model estimates** and degrade with large head turns, glasses, and poor lighting.
- **Multiple faces:** `num_faces=1` by default.
- **fps:** 10-15 is enough for expression and gaze. Use about 30 if you need blinks.


## Things to consider as we develop

- **Does this work for people of varying skintones?** Brightness/contrast related indicators may need to change.
- **What if there are people with vision impairment like lazy eye, which impacts their ability to hold a gaze under our calculations?:** Need to check this against some videos, but may need eye gaze to be optional.
- **Expressions and Smiling** needs more tuning.
- **The subjectivity of body language:** Is a problem.
- **Config:** Many values are manually set right now, should cross check if they make sense.


## Troubleshooting

| Error | Cause / fix |
|---|---|
| `ModuleNotFoundError: No module named 'frames'` | Sibling imports in `scripts/` need `from scripts.frames import ...` (or a relative import), and you must run from `src/visual/`. |
| `model not found: ...` | `face_landmarker.task` isn't at the path given. See Setup, and pass `--model`. |
| No faces detected | Check `frame_*.jpg` for rotation, lighting, and face size in frame. |




`landmarks.parquet` columns: `t_ms`, `detected`, `landmarks` (1434 floats = 478x3, null if no face), `matrix` (16 floats = 4x4, null if no face), and one `bs_<name>` column per blendshape (52, NaN if no face). `pipeline.py` reshapes these back to arrays when loading.

View any stage directly:

```python
import json, pandas as pd
result = json.load(open("out/my_clip/02_visual_features.json"))
frames = pd.read_parquet("out/my_clip/v2_features.parquet")   # any intermediate stage
```

### Final JSON

```json
{
  "session_id": "abc123",
  "fps_analyzed": 10,
  "windows": [{
    "start": 0.0, "end": 2.0,
    "face_visible": true,
    "face_frac": 1.0,
    "gaze_on_camera_ratio": 0.81,
    "head_pose": {"yaw": -4.2, "pitch": 2.1, "roll": 0.3},
    "expression_variation": 0.34,
    "quality_flags": ["ok"]
  }],
  "quality_flags": ["ok"]
}
```

- `face_visible`: at least `min_face_frac` of the window's frames have a usable face (detected, fully in frame, big enough). `face_frac` is that fraction.
- **`null` means "not measurable"**, never "low". When the face isn't visible, `head_pose`, `gaze_on_camera_ratio` and `expression_variation` are null.
- `head_pose`: degrees, median over the window. yaw > 0 = nose toward image-right, pitch > 0 = nose up, roll > 0 = top of head toward image-right.
- `gaze_on_camera_ratio`: fraction of frames (with open eyes) where head pose + eye-in-head angle, corrected for where the face sits in the frame, points within `gaze_yaw_deg` / `gaze_pitch_deg` of the camera.
- `expression_variation`: 0-1, how much expressive blendshapes (brows, cheeks, mouth, nose, squint/wide; not blinks or eye direction) vary within the window. Speech movement counts.
- `quality_flags` (window and video level): `face_not_visible`, `underexposed`, `overexposed`, `low_contrast`, `uneven_lighting`, `backlit`, `hazy`, plus `yaw_sign_suspect` / `pitch_sign_suspect` (video-level; the head-pose sign convention looks flipped) and `short_video`. `["ok"]` when none apply. A window gets a lighting flag if >= `flag_frac` of its face frames have it; the video gets one if >= `video_flag_frac` of windows do.

## Deploying to Cloud Run

`deploy.sh` builds the image with Cloud Build and deploys (or redeploys) the `visual` service. The
same command does both: each run builds a new image tagged with the git commit and time, and Cloud
Run switches traffic to it.

```zsh
cd src/visual
./deploy.sh
```

| Setting | Value | Why |
|---|---|---|
| Access | private (`--no-allow-unauthenticated`) | only api-service's service account may call it, plus anyone in `INVOKERS` |
| Service account | `visual@ac215-peter.iam.gserviceaccount.com` | reads uploads from (and writes shadow results to) `gs://ac215-grc-sessions` |
| CPU / memory | 2 / 4 GiB | MediaPipe runs on CPU; the downloaded video lives in memory-backed `/tmp` |
| Concurrency | 1 | one video per instance, so analyses don't compete for CPU |
| Timeout | 900 s | analysis takes about 1–2x the clip's length |
| Instances | 0–3 | scales to zero when idle (no cost); first request after idle has a cold start |

Options: `SHADOW_MODEL=gs://...` turns on shadow mode (below); `INVOKERS="user:tf@harvard.edu"`
lets extra people call it directly (for the teaching staff); `DRY_RUN=1` prints the commands
without running them. `.gcloudignore` keeps local outputs and videos out of the upload.

## API

The service is called by api-service, not the browser. Both endpoints need an identity token for
an account with `roles/run.invoker`.

### `GET /health`

```json
{"ok": true, "shadow_model": "gaze-blendshapes-balanced-20261113-213722", "shadow_error": null}
```

`shadow_model` is the loaded shadow model's run name (or `null`), and `shadow_error` says why it
couldn't be loaded, if it couldn't.

### `POST /analyze`

Request (JSON):

| Field | Type | Required | Meaning |
|---|---|---|---|
| `session_id` | string | yes | letters, digits, `-`, `_`; up to 100 characters |
| `media_uri` | string | yes (or `media_path`) | `gs://<bucket>/sessions/<id>/raw.webm` on Cloud Run, or a local path |
| `media_path` | string | no | older name for a local path, still accepted |
| `keep_features` | bool | no (`false`) | only for users who consented to training: saves the per-frame features next to the video (`docs/gaze_training_data.md`) |

Response (200): `visual.json`, the rule's analysis in 2-second windows (schema in
`scripts/aggregate.py`):

```json
{"session_id": "demo1", "fps_analyzed": 10,
 "windows": [{"start": 0.0, "end": 2.0, "face_visible": true, "face_frac": 1.0,
              "gaze_on_camera_ratio": 0.95, "head_pose": {"yaw": -3.2, "pitch": -1.3, "roll": 1.6},
              "expression_variation": 0.16, "quality_flags": ["ok"]}],
 "quality_flags": ["ok"]}
```

Errors: `422` if the request is invalid or the video doesn't exist; `500` if the analysis failed
(the logs for that `session_id` say why).

Example:

```zsh
URL=$(gcloud run services describe visual --region us-central1 --format='value(status.url)')
TOKEN=$(gcloud auth print-identity-token)
gcloud storage cp data/clips/kefan_clip_1.mov gs://ac215-grc-sessions/sessions/demo1/raw.mov
curl -H "Authorization: Bearer $TOKEN" $URL/health
curl -X POST $URL/analyze -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"session_id":"demo1","media_uri":"gs://ac215-grc-sessions/sessions/demo1/raw.mov"}'
```

Tests: `uv run pytest -q` (the HTTP API, shadow mode and `keep_features`, with a stand-in for the
video pipeline, so no video or MediaPipe is needed).

## Shadow mode

With `SHADOW_MODEL` set at deploy time, the trained gaze classifier also scores every frame, next to
the rule. The response is unchanged (users only ever see the rule); the comparison is logged and,
for `gs://` uploads, saved as `visual_shadow.json` next to the video. See
`src/training/GAZE_RUNBOOK.md`, section 5.

```zsh
SHADOW_MODEL=gs://ac215-grc-ml/training/gaze/registry/CANDIDATE.json ./deploy.sh
gcloud storage cat gs://ac215-grc-sessions/sessions/demo1/visual_shadow.json
```

## Monitoring

Every request logs one JSON line per stage to stdout, which Cloud Logging turns into searchable
fields: `session_id`, `service`, `stage`, `duration_ms`, `status`, `error`, `severity`.

| Stage | Logged when |
|---|---|
| `shadow_load` | a container starts with a shadow model (its version, or the load error) |
| `fetch` | the video was downloaded |
| `v1`, `video_quality`, `v2`, `v3`, `v4` | each pipeline stage ran (or failed) |
| `shadow` | model vs rule for this video: frame agreement, look-away events each flagged, events only the model flagged, feature ranges (for drift) |
| `keep_features` | consented features were saved |
| `request` | the request finished, with total time, or the error |

Logs Explorer (console → Logging → Logs Explorer, project `ac215-peter`):

```
resource.type="cloud_run_revision" AND resource.labels.service_name="visual"
resource.labels.service_name="visual" AND jsonPayload.session_id="demo1"
resource.labels.service_name="visual" AND severity>=ERROR
resource.labels.service_name="visual" AND jsonPayload.stage="shadow"
```

From a terminal:

```zsh
gcloud logging read 'resource.labels.service_name="visual" AND jsonPayload.stage="request"' --limit 20 --format json
```

Useful log-based metrics for a dashboard: request latency (`jsonPayload.duration_ms` where
`stage="request"`), error count (`severity>=ERROR`), and for shadow mode `jsonPayload.frame_agreement`
and `jsonPayload.model_only_events`. Cloud Run's own metrics (requests, latency, instances, memory)
are on the service's Metrics tab.
## Deploying to Cloud Run

`deploy.sh` builds the image with Cloud Build and deploys (or redeploys) the `visual` service. The
same command does both: each run builds a new image tagged with the git commit and time, and Cloud
Run switches traffic to it.

```zsh
cd src/visual
./deploy.sh
```

| Setting | Value | Why |
|---|---|---|
| Access | private (`--no-allow-unauthenticated`) | only api-service's service account may call it, plus anyone in `INVOKERS` |
| Service account | `visual@ac215-peter.iam.gserviceaccount.com` | reads uploads from (and writes shadow results to) `gs://ac215-grc-sessions` |
| CPU / memory | 2 / 4 GiB | MediaPipe runs on CPU; the downloaded video lives in memory-backed `/tmp` |
| Concurrency | 1 | one video per instance, so analyses don't compete for CPU |
| Timeout | 900 s | analysis takes about 1–2x the clip's length |
| Instances | 0–3 | scales to zero when idle (no cost); first request after idle has a cold start |

Options: `SHADOW_MODEL=gs://...` turns on shadow mode (below); `INVOKERS="user:tf@harvard.edu"`
lets extra people call it directly (for the teaching staff); `DRY_RUN=1` prints the commands
without running them. `.gcloudignore` keeps local outputs and videos out of the upload.

## API

The service is called by api-service, not the browser. Both endpoints need an identity token for
an account with `roles/run.invoker`.

### `GET /health`

```json
{"ok": true, "shadow_model": "gaze-blendshapes-balanced-20261113-213722", "shadow_error": null}
```

`shadow_model` is the loaded shadow model's run name (or `null`), and `shadow_error` says why it
couldn't be loaded, if it couldn't.

### `POST /analyze`

Request (JSON):

| Field | Type | Required | Meaning |
|---|---|---|---|
| `session_id` | string | yes | letters, digits, `-`, `_`; up to 100 characters |
| `media_uri` | string | yes (or `media_path`) | `gs://<bucket>/sessions/<id>/raw.webm` on Cloud Run, or a local path |
| `media_path` | string | no | older name for a local path, still accepted |
| `keep_features` | bool | no (`false`) | only for users who consented to training: saves the per-frame features next to the video (`docs/gaze_training_data.md`) |

Response (200): `visual.json`, the rule's analysis in 2-second windows (schema in
`scripts/aggregate.py`):

```json
{"session_id": "demo1", "fps_analyzed": 10,
 "windows": [{"start": 0.0, "end": 2.0, "face_visible": true, "face_frac": 1.0,
              "gaze_on_camera_ratio": 0.95, "head_pose": {"yaw": -3.2, "pitch": -1.3, "roll": 1.6},
              "expression_variation": 0.16, "quality_flags": ["ok"]}],
 "quality_flags": ["ok"]}
```

Errors: `422` if the request is invalid or the video doesn't exist; `500` if the analysis failed
(the logs for that `session_id` say why).

Example:

```zsh
URL=$(gcloud run services describe visual --region us-central1 --format='value(status.url)')
TOKEN=$(gcloud auth print-identity-token)
gcloud storage cp data/clips/kefan_clip_1.mov gs://ac215-grc-sessions/sessions/demo1/raw.mov
curl -H "Authorization: Bearer $TOKEN" $URL/health
curl -X POST $URL/analyze -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"session_id":"demo1","media_uri":"gs://ac215-grc-sessions/sessions/demo1/raw.mov"}'
```

Tests: `uv run pytest -q` (the HTTP API, shadow mode and `keep_features`, with a stand-in for the
video pipeline, so no video or MediaPipe is needed).

## Shadow mode

With `SHADOW_MODEL` set at deploy time, the trained gaze classifier also scores every frame, next to
the rule. The response is unchanged (users only ever see the rule); the comparison is logged and,
for `gs://` uploads, saved as `visual_shadow.json` next to the video. See
`src/training/GAZE_RUNBOOK.md`, section 5.

```zsh
SHADOW_MODEL=gs://ac215-grc-ml/training/gaze/registry/CANDIDATE.json ./deploy.sh
gcloud storage cat gs://ac215-grc-sessions/sessions/demo1/visual_shadow.json
```

## Monitoring

Every request logs one JSON line per stage to stdout, which Cloud Logging turns into searchable
fields: `session_id`, `service`, `stage`, `duration_ms`, `status`, `error`, `severity`.

| Stage | Logged when |
|---|---|
| `shadow_load` | a container starts with a shadow model (its version, or the load error) |
| `fetch` | the video was downloaded |
| `v1`, `video_quality`, `v2`, `v3`, `v4` | each pipeline stage ran (or failed) |
| `shadow` | model vs rule for this video: frame agreement, look-away events each flagged, events only the model flagged, feature ranges (for drift) |
| `keep_features` | consented features were saved |
| `request` | the request finished, with total time, or the error |

Logs Explorer (console → Logging → Logs Explorer, project `ac215-peter`):

```
resource.type="cloud_run_revision" AND resource.labels.service_name="visual"
resource.labels.service_name="visual" AND jsonPayload.session_id="demo1"
resource.labels.service_name="visual" AND severity>=ERROR
resource.labels.service_name="visual" AND jsonPayload.stage="shadow"
```

From a terminal:

```zsh
gcloud logging read 'resource.labels.service_name="visual" AND jsonPayload.stage="request"' --limit 20 --format json
```

Useful log-based metrics for a dashboard: request latency (`jsonPayload.duration_ms` where
`stage="request"`), error count (`severity>=ERROR`), and for shadow mode `jsonPayload.frame_agreement`
and `jsonPayload.model_only_events`. Cloud Run's own metrics (requests, latency, instances, memory)
are on the service's Metrics tab.
## Deploying to Cloud Run

`deploy.sh` builds the image with Cloud Build and deploys (or redeploys) the `visual` service. The
same command does both: each run builds a new image tagged with the git commit and time, and Cloud
Run switches traffic to it.

```zsh
cd src/visual
./deploy.sh
```

| Setting | Value | Why |
|---|---|---|
| Access | private (`--no-allow-unauthenticated`) | only api-service's service account may call it, plus anyone in `INVOKERS` |
| Service account | `visual@ac215-peter.iam.gserviceaccount.com` | reads uploads from (and writes shadow results to) `gs://ac215-grc-sessions` |
| CPU / memory | 2 / 4 GiB | MediaPipe runs on CPU; the downloaded video lives in memory-backed `/tmp` |
| Concurrency | 1 | one video per instance, so analyses don't compete for CPU |
| Timeout | 900 s | analysis takes about 1–2x the clip's length |
| Instances | 0–3 | scales to zero when idle (no cost); first request after idle has a cold start |

Options: `SHADOW_MODEL=gs://...` turns on shadow mode (below); `INVOKERS="user:tf@harvard.edu"`
lets extra people call it directly (for the teaching staff); `DRY_RUN=1` prints the commands
without running them. `.gcloudignore` keeps local outputs and videos out of the upload.

## API

The service is called by api-service, not the browser. Both endpoints need an identity token for
an account with `roles/run.invoker`.

### `GET /health`

```json
{"ok": true, "shadow_model": "gaze-blendshapes-balanced-20261113-213722", "shadow_error": null}
```

`shadow_model` is the loaded shadow model's run name (or `null`), and `shadow_error` says why it
couldn't be loaded, if it couldn't.

### `POST /analyze`

Request (JSON):

| Field | Type | Required | Meaning |
|---|---|---|---|
| `session_id` | string | yes | letters, digits, `-`, `_`; up to 100 characters |
| `media_uri` | string | yes (or `media_path`) | `gs://<bucket>/sessions/<id>/raw.webm` on Cloud Run, or a local path |
| `media_path` | string | no | older name for a local path, still accepted |
| `keep_features` | bool | no (`false`) | only for users who consented to training: saves the per-frame features next to the video (`docs/gaze_training_data.md`) |

Response (200): `visual.json`, the rule's analysis in 2-second windows (schema in
`scripts/aggregate.py`):

```json
{"session_id": "demo1", "fps_analyzed": 10,
 "windows": [{"start": 0.0, "end": 2.0, "face_visible": true, "face_frac": 1.0,
              "gaze_on_camera_ratio": 0.95, "head_pose": {"yaw": -3.2, "pitch": -1.3, "roll": 1.6},
              "expression_variation": 0.16, "quality_flags": ["ok"]}],
 "quality_flags": ["ok"]}
```

Errors: `422` if the request is invalid or the video doesn't exist; `500` if the analysis failed
(the logs for that `session_id` say why).

Example:

```zsh
URL=$(gcloud run services describe visual --region us-central1 --format='value(status.url)')
TOKEN=$(gcloud auth print-identity-token)
gcloud storage cp data/clips/kefan_clip_1.mov gs://ac215-grc-sessions/sessions/demo1/raw.mov
curl -H "Authorization: Bearer $TOKEN" $URL/health
curl -X POST $URL/analyze -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"session_id":"demo1","media_uri":"gs://ac215-grc-sessions/sessions/demo1/raw.mov"}'
```

Tests: `uv run pytest -q` (the HTTP API, shadow mode and `keep_features`, with a stand-in for the
video pipeline, so no video or MediaPipe is needed).

## Shadow mode

With `SHADOW_MODEL` set at deploy time, the trained gaze classifier also scores every frame, next to
the rule. The response is unchanged (users only ever see the rule); the comparison is logged and,
for `gs://` uploads, saved as `visual_shadow.json` next to the video. See
`src/training/GAZE_RUNBOOK.md`, section 5.

```zsh
SHADOW_MODEL=gs://ac215-grc-ml/training/gaze/registry/CANDIDATE.json ./deploy.sh
gcloud storage cat gs://ac215-grc-sessions/sessions/demo1/visual_shadow.json
```

## Monitoring

Every request logs one JSON line per stage to stdout, which Cloud Logging turns into searchable
fields: `session_id`, `service`, `stage`, `duration_ms`, `status`, `error`, `severity`.

| Stage | Logged when |
|---|---|
| `shadow_load` | a container starts with a shadow model (its version, or the load error) |
| `fetch` | the video was downloaded |
| `v1`, `video_quality`, `v2`, `v3`, `v4` | each pipeline stage ran (or failed) |
| `shadow` | model vs rule for this video: frame agreement, look-away events each flagged, events only the model flagged, feature ranges (for drift) |
| `keep_features` | consented features were saved |
| `request` | the request finished, with total time, or the error |

Logs Explorer (console → Logging → Logs Explorer, project `ac215-peter`):

```
resource.type="cloud_run_revision" AND resource.labels.service_name="visual"
resource.labels.service_name="visual" AND jsonPayload.session_id="demo1"
resource.labels.service_name="visual" AND severity>=ERROR
resource.labels.service_name="visual" AND jsonPayload.stage="shadow"
```

From a terminal:

```zsh
gcloud logging read 'resource.labels.service_name="visual" AND jsonPayload.stage="request"' --limit 20 --format json
```

Useful log-based metrics for a dashboard: request latency (`jsonPayload.duration_ms` where
`stage="request"`), error count (`severity>=ERROR`), and for shadow mode `jsonPayload.frame_agreement`
and `jsonPayload.model_only_events`. Cloud Run's own metrics (requests, latency, instances, memory)
are on the service's Metrics tab.
