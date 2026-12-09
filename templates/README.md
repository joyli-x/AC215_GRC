# Module data contracts

**Runtime LLM contract:** `03_evaluation.json`, `04_profile.json` and `05_session.json`
are historical design examples, not the current runtime LLM/memory schema. The live
RAG response uses `evaluation.scores` with seven dimensions (including `structure`).
Current contracts are in [interview-rag/README.md](../src/interview-rag/README.md) and
[LLM_RAG_MS4.md](../docs/LLM_RAG_MS4.md). RAG's CI mock now returns that runtime shape.

Each service writes one JSON file per session in a fixed shape, so the others can build and test
against it before the real module exists. The `.json` files here are examples; a
`.schema.json` file is the enforced contract.

| File | Produced by | Consumed by |
|------|-------------|-------------|
| 01_audio_features.json | Speech & Audio (`src/audio`) | Merge/timeline, Evaluator |
| 02_visual_features.json | Visual Behavior (`src/visual`) | Merge/timeline, Evaluator |
| 03_evaluation.json | Interview Intelligence (`src/interview-rag`) | Backend, Frontend |
| 04_profile.json | Backend (learner profile) | Frontend |
| 05_session.json | Backend (job status) | Frontend (polls this) |

`05_session.json` is the status object the frontend polls. It is also where graceful degradation
lives: status can be `"done"` with `modules_done: ["audio"]` if visual failed.

The audio output is validated against `01_audio_features.schema.json` (v1.0.0) before it is
written. Any change to a contract needs sign-off from the services that read it, plus a
`schema_version` bump: patch for wording, minor for a new optional field, major for a renamed,
removed or retyped field.

Side files that are not part of the contract: `01_audio_frames.parquet` (pitch and loudness every
10 ms) and `audio_16k.wav`. They live in a temporary folder that audio deletes after each run.

---

## 1. Units and formats

| Item | Rule |
|---|---|
| Time | Seconds as decimals (`2.35`), never milliseconds |
| Precision | 3 decimal places (1 ms) |
| Pitch | Hz; pitch variation in semitones (standard deviation relative to the speaker's own median pitch) |
| Loudness | dB (Praat intensity), relative to the recording level: compare within a clip, not across microphones |
| Speaking rate | Words per minute |
| Missing values | `null`, never `0`, `-1` or `NaN` |

## 2. Timebase

Audio and visual must agree on this, so their outputs line up on one timeline.

| Item | Rule |
|---|---|
| Time zero | The start of the uploaded media file (ffprobe `format.start_time`) |
| Audio offset | Browser recordings often start the audio track slightly late (we measured 0.065 s and 0.233 s on our clips). s0 measures `audio start − format start`; the audio pipeline adds it to every word time right after transcription and passes it to s3. Applied exactly once. |
| Video | Uses each frame's real timestamp, not `frame_index / fps` (browser webm has a variable frame rate) |
| Windows | Visual summarises per 2 s window. Audio reports times per word, pause and filler, so any window can be computed from it. |

## 3. Audio definitions

| Item | Rule |
|---|---|
| Pause | A gap of **≥ 0.4 s** between one word's end and the next word's start (`pause_min_s`; chosen by the MS3 threshold sweep). Reported for information and feedback: pauses do not affect content score |
| Long pause | A pause of **≥ 1.5 s** (`long_pause_s`), flagged `long: true` |
| Leading / trailing silence | Ignored: not a pause, not counted in WPM |
| Speaking rate | **Articulation rate**: words ÷ (last word end − first word start − total pause time) × 60. Pauses are excluded so thinking time doesn't lower the score; they are reported separately. |
| Words counted in WPM | All words, fillers included. WPM is `null` (with a `TOO_SHORT_FOR_RATE` warning) below 5 words. |
| Filled pauses (`filled_pause`) | um, uh, er, erm, ah, eh, hm, mm, in any spelling ("ummm", "hmm") |
| Discourse markers (`discourse_marker`) | "you know" and "I mean" always; "like" and "basically" only next to a comma; "so" and "well" only at the start of a clause with a comma after. Tagged separately so the evaluator can weigh them less than um/uh. |
| Filler detection | Keyword match on the transcript, so it can only find fillers Whisper keeps. Whisper runs with a filler-heavy prompt so it keeps them (recall 0.62 with the prompt vs 0.00 without across 4 speakers in MS3; 0.73 on the two MS2 clips; see `src/audio/eval/EXPERIMENTS.md`). |
| Word `score` | The wav2vec2 **alignment** score (0–1): how well the word lines up with the audio, not the transcription model's confidence that the word is right |
| Unaligned words | Their times are estimated across the gap; `interpolated: true`, `score: null` |
| Low-confidence span | Neighbouring words with `score < 0.5`, or with estimated times, merged into one span (s5) |
| Pitch range searched | 75–500 Hz |
| `pitch_mean_hz`, `energy_mean_db` | Averaged over voiced frames between the first and last word only |

## 4. Visual definitions

Defined in `src/visual/README.md`: face visibility, gaze, head pose and sign conventions,
expression measures, the 2 s window summaries and the `quality_flags`.

## 5. Warnings and quality flags

Audio outputs carry a `warnings` array of `{"code": ..., "message": ...}`. The code is
UPPER_SNAKE_CASE so the frontend can map it to a friendly message; the message is for people.

| Code | From | Meaning |
|---|---|---|
| `NO_SPEECH` | audio s2 | No words were transcribed |
| `UNALIGNED_WORDS` | audio s2 | More than 5% of words have estimated times |
| `TOO_SHORT_FOR_RATE` | audio s2 | Fewer than 5 words, so no WPM |
| `LOW_VOICING` | audio s3 | Under 10% of speech frames had a detectable pitch |
| `PROSODY_UNAVAILABLE` | audio s6 | Pitch/loudness extraction failed; those fields are `null` |

Visual reports `quality_flags` per window and per video instead (for example `face_not_visible`,
`underexposed`, `backlit`; `["ok"]` when none apply). See `src/visual/README.md`.

## 6. Service interface

```
POST /analyze   {"session_id": "abc123", "media_path": "/sessions/abc123/raw.webm"}
→ 200  writes sessions/{session_id}/0X_*.json and returns the same JSON
→ 422  bad input (missing file, no audio track, invalid session id)
→ 500  {"error": "...", "stage": "s3_prosody"}
```

Audio writes its output atomically (temporary file, then rename), so a reader never sees a
half-written file.

### Cloud conventions (Milestone 3, agreed Nov 5)

| Item | Rule |
|---|---|
| Media address | `media_uri`: a local path under `/sessions` (docker compose) **or** `gs://ac215-grc-sessions/sessions/<session_id>/raw.<ext>` (Cloud Run). api-service sends both `media_uri` and `media_path` (same value) until every service reads `media_uri`. Services support both forms, so local development keeps working. |
| Bucket layout | `gs://ac215-grc-sessions/sessions/<session_id>/` holds `raw.<ext>`, each service's output JSON, and api-service's `result.json` |
| Technical terms (optional) | audio may accept `context_terms: ["k-nearest neighbors", ...]`; api-service fills it from the JD and résumé once audio supports it. Optional, so older calls still work. |
| Service addresses | api-service reads `AUDIO_URL`, `VISUAL_URL`, `RAG_URL`; `https://` addresses get an identity token |
| Log line | one JSON line per stage: `{"session_id", "service", "stage", "duration_ms", "status": "ok"\|"error", "error": null\|"..."}` (add `"severity"` so Cloud Logging colours it) |
| Mock mode | `MOCK=1` makes a service answer with its example JSON from `templates/` (api-service: `static/sample.json`) without calling anything |
| Names | region `us-central1`; images `us-central1-docker.pkg.dev/ac215-peter/grc/<service>`; Cloud Run services `api-service`, `audio`, `visual`, `interview-rag`; W&B entity `benzyl`, projects `grc-audio` (audio experiments) and `grc-training` (training and the gaze pipeline) (see `infra/README.md`) |
| Access | api-service public; the other three private (only api-service's service account may invoke them) |
| Training | the gaze classifier: Vertex AI custom jobs and a Vertex AI Pipeline with a promotion gate, tracked in W&B (`grc-training`); see `src/training/GAZE_RUNBOOK.md` |
| ChromaDB in the cloud | interview-rag keeps the in-memory fallback (1,000 vectors); no hosted database |

## 7. Evaluation labels (audio)

| Item | Rule |
|---|---|
| Location | `src/audio/eval/labels/{clip}.labels.json`; recordings in DVC (`data/clips/`) |
| Transcript | Exactly what was said, fillers, repeats and grammar slips included; case and punctuation don't matter. Um-like sounds written "um", uh-like "uh"; numbers as digits. A clearly spoken different word (a misreading) is written as said; an accented pronunciation of the intended word is written as the intended word. Typed from listening, never copied from Whisper. |
| Fillers | `{"text": "um", "t": 1.2}`, the approximate time of each one heard; a detection within 0.5 s counts as a match. Fillers are non-word sounds (um, uh, er, hm, a lone "m" stutter) and discourse markers used as filler (like, so, well, basically, you know, I mean). Partial or repeated words ("tin tiny", "our ours") are not fillers. |
| Terms | Technical terms actually said (field-specific and easy to mishear, not everyday words), for technical-term recall |
| Pauses | `[start, end]` for each silence between words that a listener hears as a pause (at least about 0.15 s), marked in Audacity and converted with `eval/audacity_to_labels.py`. Labelled since MS3. |

---

## Decision log

| Date | Decision |
|---|---|
| 2026-10-15 | Units, timebase, warning format and the audio schema (v1.0.0) agreed |
| 2026-10-17 | Discourse markers extended to "basically", "so", "well", with position rules so normal uses aren't counted |
| 2026-10-18 | Pauses kept as information only; pauses do not affect content score |
| 2026-10-18 | Speaking rate switched from speech rate to articulation rate, so thinking time isn't counted against the speaker |
| 2026-10-18 | Recordings moved to DVC; test inputs kept with the audio tests so they run without `dvc pull` |
| 2026-10-20 | Disfluency prompt kept on: filler recall 0.73 with it vs 0.00 without, on our labelled clips |
| 2026-11-05 | Cloud conventions for MS3 (section 6): `media_uri` local-or-gs://, sessions bucket layout, one log format, mock mode, service names |
| 2026-11-14 | Pause threshold raised from 0.3 s to 0.4 s: on 5 labelled clips from 4 speakers, pause F1 0.78 -> 0.81 (precision 0.68 -> 0.80, recall 0.91 -> 0.82). Leave-one-speaker-out chose 0.3-0.5 s (2 of 4 folds chose 0.4), so the best value varies by speaker |
| 2026-11-14 | Comma rule for "like" / "so" / "well" kept: it raised filler precision from 0.68 to 0.76 with no loss of recall |

## Open questions for the next milestone

- **Filler list and detection method:** revisit after more labelled clips. If recall stays low,
  move from transcript keywords to a dedicated disfluency detector.
- **Discourse markers:** check against more samples whether the comma rules miss too many real fillers.
- **Alignment score:** check on labelled clips whether low-score spans really mark unclear audio.
- **`pitch_mean_hz` / `energy_mean_db`:** keep for now; decide whether they are useful feedback
  once the evaluator uses them.
