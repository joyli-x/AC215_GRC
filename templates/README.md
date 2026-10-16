# Module data contracts (MS2)

Build and test against these as mocks before the real modules exist.

| File | Produced by | Consumed by |
|------|-------------|-------------|
| 01_audio_features.json | Speech & Audio | Merge/timeline, Evaluator |
| 02_visual_features.json | Visual Behavior | Merge/timeline, Evaluator |
| 03_evaluation.json | Interview Intelligence | Backend, Frontend |
| 04_profile.json | Backend (learner profile) | Frontend |
| 05_session.json | Backend (job status) | Frontend (polls this) |

Note: 05_session.json is the status object the frontend polls; it's also where
graceful degradation lives (e.g. status can be "done" with modules_done:
["audio"] if visual failed).

# Schemas & shared conventions

This folder is the contract between modules. Every service's output must validate against its
schema here, and every number must follow the definitions below.

**Rule:** changing anything in this folder needs sign-off from the affected owners. Bump
`schema_version` on any change (patch = wording/description only, minor = new optional field,
major = renamed/removed/retyped field).

## Files

| Schema | Producer | Output file | Version |
|---|---|---|---|
| `01_audio_features.schema.json` | `services/audio` (Parts 1) | `sessions/{id}/01_audio_features.json` | 1.0.0 |
| `02_visual_features.schema.json` | `services/visual` (Part 2) | `sessions/{id}/02_visual_features.json` | 1.0.0 |

Side files (not part of the JSON contract, safe to ignore downstream):
`01_audio_frames.parquet` (per-10 ms pitch and loudness), `audio_16k.wav`.

---

## 1. Units and formats

| Decision | Value | Status |
|---|---|---|
| Time unit | Seconds, as decimal numbers (e.g. `2.35`). Never milliseconds in JSON. | proposed |
| Time precision | 3 decimal places (1 ms) | proposed |
| Pitch | Hz | proposed |
| Pitch variation | Semitones (standard deviation, relative to the speaker's own median pitch) | proposed |
| Loudness | dB (Praat intensity). Relative to recording level: compare within a clip, not across microphones. | proposed |
| Speaking rate | Words per minute (WPM) | proposed |
| Missing values | `null` (never `0`, `-1`, or `NaN`) | proposed |

## 2. Timebase (audio and visual must match)

| Decision | Value | Status |
|---|---|---|
| Time zero | The start of the uploaded media file (ffprobe `format.start_time`) | proposed |
| Audio offset | s0 measures `audio_stream.start_time - format.start_time`; **Person A** adds it to all word times right after s1, and passes it to s3. Applied exactly once. | proposed |
| Video times | Each frame's real presentation timestamp minus `format.start_time`, never `frame_index / fps` | proposed |
| Window size | 1.0 s, non-overlapping, window *i* covers `[i, i+1)` seconds; last window may be partial | proposed (confirm with Person C) |

## 3. Audio definitions (Part 1)

| Decision | Value | Status |
|---|---|---|
| Pause | Any gap between one word's end and the next word's start that is **≥ 0.3 s** (`pause_min_s`) **Note: Pauses are reported for information and feedback only. The evaluator must not penalize them.** | accepted |
| Long pause | A pause **≥ 3.0 s** (`long_pause_s`), flagged `long: true` | accepted |
| Leading / trailing silence | Ignored: not counted as pauses, not counted in WPM | accepted |
| Speaking rate | **Speech rate**: words ÷ (last word end − first word start) × 60. Includes pauses, since pauses are reported separately. | accepted |
| Words counted in WPM | All words, including fillers | accepted |
| Filled pauses (`filled_pause`) | um, uh, er, erm, ah, eh, hm, mm (any spelling, e.g. "ummm") **re-evaluate after seeing transcription**| proposed |
| Discourse markers (`discourse_marker`) | "like" (only when next to a comma), "you know", "I mean". Tagged separately so the evaluator can weigh them less. **re-evaluate after reviewing samples/training data** | proposed (confirm with Part 3) |
| Filler detection method | Keyword match on transcript (option a). Known limitation: misses fillers Whisper drops. **re-evaluate after MS2 whether to keep as a method or disclaimer** | proposed |
| Word `score` | wav2vec2 **alignment** score (0–1), NOT the ASR model's confidence **basically if transcript matches what was actually spoken according to visual component, re-evaluate during training**| proposed |
| Unaligned words | s2 estimates their times and sets `interpolated: true`, `score: null` | proposed |
| Low-confidence span | Words with `score < 0.5` **or** `interpolated: true`; adjacent ones merged into one span (s5) | proposed (confirm with Person A) |
| Pitch range searched | 75–500 Hz | accepted |
| `pitch_mean_hz`, `energy_mean_db` | Averaged over voiced frames inside the speech span only **keep for now, re-evaluate practicality after training**| accept |

## 4. Visual definitions (Part 2)

*Person C fills this in: face visibility rule, gaze proxy, head pose angles and sign
conventions, expression measures, how low-visibility windows are marked.*

## 5. Warnings

Every output has a `warnings` array of `{"code": ..., "message": ...}`. `code` is
UPPER_SNAKE_CASE and listed here so the frontend can map each one to a friendly message.

| Code | Producer | Meaning |
|---|---|---|
| `NO_SPEECH` | audio s2 | No words were transcribed |
| `UNALIGNED_WORDS` | audio s2 | More than 5% of words had estimated times |
| `LOW_VOICING` | audio s3 | Under 10% of speech frames had detectable pitch |
| `PROSODY_UNAVAILABLE` | audio s6 | Pitch/loudness extraction failed; those fields are `null` |
| `LOW_ASR_CONFIDENCE` | audio s5 | *(Person A to define threshold)* |
| `NO_FACE` | visual | *(Person C)* |
| `LOW_LIGHT` | visual | *(Person C)* |

## 6. Service interface

```
POST /analyze   {"session_id": "abc123", "media_path": "/data/sessions/abc123/raw.webm"}
→ 200: writes sessions/{session_id}/0X_*.json and returns the same JSON
→ 422: bad input (missing file, unreadable media)
→ 500: {"error": "...", "stage": "s3_prosody"}
```

Output files are written atomically (temp file, then rename), so a reader never sees a
partial file.

## 7. Evaluation label conventions

| Decision | Value | Status |
|---|---|---|
| Label file | `fixtures/labels/{clip}.labels.json` | proposed |
| Reference transcript | Exactly what was said, **including** fillers, lowercase, no punctuation | proposed |
| Numbers | Written as digits ("2023"), matching what Whisper usually outputs | proposed |
| Pauses | `[start, end]` in seconds for every silence ≥ 0.3 s between words (marked in Audacity) | proposed |
| Fillers | `{"text": "um", "t": 1.2}`, approximate time of each one heard | proposed |
| Match tolerance | A detected pause is correct if it overlaps a labelled one; a detected filler is correct if within 0.5 s of a labelled one | proposed |

---

## Decision log

| Date | Decision | Agreed by |
|---|---|---|
| 2026-10-15 | *e.g. Pause threshold set to 0.3 s* | *names* |
