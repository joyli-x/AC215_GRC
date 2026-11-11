# Audio baseline: experiments log

The machine-written log is `experiments/index.csv` (one row per run), with full details in
`experiments/{run_id}/`: settings, library versions, git commit, DVC data version, per-clip
scores and every prediction. Since MS3, every run is also tracked in Weights & Biases (team
`benzyl`, project `grc-audio`, logged with `experiments.py run --wandb` or `sync`), with its
settings, data version, git commit, seconds per clip and peak memory. This page is the human
summary: what we tried, what we found, and what we'll do next.

## Baseline model

We adapt pretrained models rather than training from scratch: the adaptation is the
transcription prompt, the measurement rules in `app/config.py` and `app/stages/`, and the
choices recorded below.

| Component | Model / tool | Version | Notes |
|---|---|---|---|
| Transcription | Whisper `base` via WhisperX (faster-whisper backend) | whisperx 3.8.6, faster-whisper 1.2.1, ctranslate2 4.8.3 | `int8` on CPU; size set by `WHISPER_MODEL` (default `base`) |
| Word timing | wav2vec2 forced alignment (`WAV2VEC2_ASR_BASE_960H`) | torch 2.8.0, transformers 4.57.6 | Gives each word's start/end and its alignment `score` |
| Pitch / loudness | Praat via `praat-parselmouth` | pinned in `uv.lock` | 75–500 Hz, 10 ms frames |

Python 3.12.14. All packages are pinned in `src/audio/uv.lock`; each run's exact versions are in
`experiments/{run_id}/environment.json` and `aligned/{setting}/run_info.json`.

### Key hyperparameters

| Setting | Value | Where |
|---|---|---|
| Whisper model size | `base` | `WHISPER_MODEL` env var; `asr_dump.py --model` |
| Disfluency prompt | `"Umm, let me think like, hmm... Okay, here's what I'm, like, thinking. Uh, so, yeah."` | `app/stages/s1_transcribe.py` (`INITIAL_PROMPT`); `asr_dump.py --no-prompt` turns it off |
| Batch size / compute type | 8 / `int8` (CPU) | `s1_transcribe.py`, `asr_dump.py` |
| `pause_min_s` / `long_pause_s` | 0.3 s / 1.5 s | `app/config.py` |
| `rate_mode` | articulation (pauses excluded, so thinking time is not penalised) | `app/config.py` |
| `min_words_for_rate` | 5 | `app/config.py` |
| Filler rules | um/uh/er/hm always; "like", "basically" only next to a comma; "so", "well" only at a clause start with a comma; "you know", "I mean" always | `app/stages/s4_fillers.py` |
| Low-confidence threshold | alignment score < 0.5, or estimated timing | `app/config.py` |

## Dataset

| Version | Contents | Labels |
|---|---|---|
| `data@d75ab114` (DVC, `data.dvc`) | 2 team-recorded browser clips (webm): `long_pause` (26.6 s, several "uh"s and long gaps) and `umms` (14.5 s, frequent "um"s) | Typed by listening, in `eval/labels/` (versioned by git; each run records the commit): verbatim transcript including fillers, and the approximate time (±0.5 s) of each filler. 11 fillers in total. Pauses not hand-marked. |

Labelling conventions: um-like sounds are written "um" and uh-like sounds "uh"; stutters (e.g.
"m machine") are counted as fillers. Recordings live in the DVC remote (`gs://ac215_grc`, `dvc pull`).

## Experiments

### Run 1: disfluency prompt on vs off (2026-10-20)

Question: does priming Whisper with a filler-heavy prompt make it keep the fillers our feature
depends on? Same model (`base`), same clips, same scoring; only the prompt differs.

| Run | Prompt | WER | Filler precision | Filler recall | Mean WPM |
|---|---|---|---|---|---|
| `2026-10-20_171837_prompt` | on (service setting) | **0.153** | **0.89** (8 of 9) | **0.73** (8 of 11) | 141.5 |
| `2026-10-20_171837_noprompt` | off | 0.271 | n/a (none detected) | 0.00 (0 of 11) | 119.8 |

Runtime on CPU: about 2–4 s per clip with the model loaded. Audio offsets measured by ffprobe:
0.065 s (`long_pause`) and 0.233 s (`umms`).

**Findings**

- Without the prompt, Whisper removes every filler from the transcript, so keyword-based filler
  detection finds nothing. The prompt is what makes the filler feature work at all.
- With the prompt, 8 of 11 labelled fillers are detected and 8 of 9 detections are real. The
  remaining misses and the one false alarm are listed per clip in `per_clip.csv` and the run's
  `predictions/`.
- Most of the WER gap comes from the fillers themselves: the reference transcripts include them,
  so each deleted filler counts as a word error.
- WPM depends on transcription too: dropping fillers lowers the word count, so speaking rate is
  only comparable between runs with the same prompt. We keep the prompt fixed in the service.
- The measured audio offset differs between recordings (0.065 vs 0.233 s), which confirms that
  shifting word times into media time (README timebase convention) is necessary to line audio up
  with the visual timeline.

**Decision:** keep the disfluency prompt on in the service (already the default).

**Caveat:** two clips and 59 reference words is a small sample. These results show direction,
not final accuracy.

### Run 2: model size, `base` vs `small.en` (2026-11-09, MS3)

Question: is the larger English-only model worth it? Same clips, same disfluency prompt, same
scoring; only the Whisper model differs. Both runs are in W&B (`benzyl/grc-audio`).

| Run | Model | WER | Filler precision | Filler recall | Mean WPM | Seconds per clip | Peak memory |
|---|---|---|---|---|---|---|---|
| `2026-11-09_140701_base` | `base` (service setting) | 0.153 | **0.89** (8 of 9) | **0.73** (8 of 11) | 141.5 | **1.52** | 2,153 MB |
| `2026-11-09_140708_smallen` | `small.en` | **0.136** | 0.80 (4 of 5) | 0.36 (4 of 11) | 145.7 | 2.42 | 2,173 MB |

**Findings**

- `small.en` gets slightly more words right (about one fewer error in 59 words) but finds **half
  as many fillers**: it cleans up disfluencies more aggressively, and the prompt doesn't hold it
  back as well.
- It is about **1.6× slower** on CPU.
- Peak memory is almost the same (about 2.2 GB). It is measured for the whole process, which is
  dominated by parts both runs share (torch, the alignment model, voice-activity detection), so
  model size barely moves it. The audio Cloud Run service is sized at 4 GiB for headroom.
- **Reproducibility check:** the new `base` run reproduces Run 1 exactly (same WER, precision,
  recall and WPM) from the same data version.

**Decision:** keep `base`. Filler detection is the feature that depends most on transcription,
and `base` is better at it, faster and cheaper to run.

**Caveat:** 11 fillers in 2 clips; a 4-versus-8 difference could shift with more data, so this
comparison will be repeated on the larger labelled set.

## Known limitations

- **Technical terms can be misheard with a good alignment score.** "k-nearest neighbor" was
  transcribed as "Kenya's neighbor" (alignment score 0.61, above the 0.5 flag), so it was not
  marked as uncertain. Planned fix: give Whisper the job description's technical terms as context
  for each answer, and flag words using Whisper's own confidence as well as alignment.
- Filler detection only finds fillers Whisper keeps in the transcript; recall is 0.73 even with
  the prompt.
- `score` is the alignment model's match score, not transcription confidence.
- A pause next to a word that could not be aligned (often a number) is hidden by interpolation.
- Loudness (dB) is relative to the microphone, so it isn't comparable across users.
- Pause detection is not yet evaluated (no hand-marked pauses).

## Next iteration

1. **More data:** 7 new recordings are versioned in DVC (`data@4b57aacd`, 15 files); next we label
   them (transcript, fillers, pauses) and re-run both experiments on the larger set.
2. **Repeat the model-size comparison** on the larger set, and try whether a stronger
   disfluency prompt recovers `small.en`'s filler recall.
3. **Filler recall:** inspect the misses in `per_clip.csv`. If recall stays low, try a dedicated
   disfluency detector or acoustic filled-pause detection instead of transcript keywords.
4. **Rule tuning:** test whether the comma rules for "like" / "so" / "well" cost recall
   (`experiments.py run --set markers_require_context=false`).