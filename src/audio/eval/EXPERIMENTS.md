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
| `pause_min_s` / `long_pause_s` | 0.4 s (was 0.3 s; changed after Run 6) / 1.5 s | `app/config.py` |
| `rate_mode` | articulation (pauses excluded, so thinking time is not penalised) | `app/config.py` |
| `min_words_for_rate` | 5 | `app/config.py` |
| Filler rules | um/uh/er/hm always; "like", "basically" only next to a comma; "so", "well" only at a clause start with a comma; "you know", "I mean" always | `app/stages/s4_fillers.py` |
| Low-confidence threshold | alignment score < 0.5, or estimated timing | `app/config.py` |

## Dataset

| Version | Contents | Labels |
|---|---|---|
| `data@d75ab114` (DVC, `data.dvc`) | 2 team-recorded browser clips (webm): `long_pause` (26.6 s, several "uh"s and long gaps) and `umms` (14.5 s, frequent "um"s) | Typed by listening, in `eval/labels/` (versioned by git; each run records the commit): verbatim transcript including fillers, and the approximate time (±0.5 s) of each filler. 11 fillers in total. Pauses not hand-marked. |

| MS3 evaluation set: 5 clips, 4 speakers, from `data@f8317e06` | `long_pause` (Kefan, 26.5 s), `umms` (Elizabeth, 14.3 s), `yide_01_learn_fast_laptopmic` and `yide_02_surprising_result_room2` (Yide, first 60 s each), `zhuoying_clip_1` (Zhuoying, first 37 s) | Re-labelled in Audacity: verbatim transcript, fillers, **pauses** and technical terms. 21 fillers, 45 pauses, 25 terms. |

**How the evaluation clips were made.** Audio only, 16 kHz mono, from the DVC recordings in `data/clips/`:
`ffmpeg -i <clip> -t 60 -vn -ac 1 -ar 16000 data/clips_eval/<clip>.wav` (`-t 37` for Zhuoying's clip, cut
before the scripted gaze section; `long_pause` and `umms` whole). Only spontaneous answers are used:
the gaze-script recordings (single words with long holds) would distort pause scores. Yide's answers
were partly read from a prepared script; Yide and Zhuoying are non-native English speakers.

**Labelling conventions** (full rules in `templates/README.md` section 7): transcripts are typed by
listening, verbatim (repeats and grammar slips kept; misreadings written as said; accented words
written as the intended word). Fillers are non-word sounds and discourse markers used as filler, not
partial or repeated words. Pauses are silences between words that a listener hears as a pause (about
0.15 s or more), so labels reflect perceived pausing rather than every gap in the waveform. Technical
terms are field-specific words a speech model could mishear, not everyday words. Recordings live in
the DVC remote (`gs://ac215_grc`, `dvc pull`).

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
comparison will be repeated on the larger labelled set (Run 4).

### Run 3: prompt on vs off on the larger set (2026-11-14)

Same comparison as Run 1, on the MS3 evaluation set (5 clips, 4 speakers). W&B: `ms3_eval_base`,
`ms3_eval_noprompt`.

| Run | WER | Filler precision | Filler recall | Pause precision | Pause recall | Mean WPM |
|---|---|---|---|---|---|---|
| Prompt on (service) | **0.177** | **0.76** | **0.62** (13 of 21) | 0.68 | 0.91 | 165.7 |
| Prompt off | 0.213 | 0.00 (every filler it reported was wrong) | 0.00 | 0.72 | 0.84 | 154.6 |

**Finding:** the MS2 result replicates on new speakers: without the prompt Whisper drops every filler.
Recall is lower than on the two MS2 clips (0.62 vs 0.73), a more realistic estimate across speakers.

**Per speaker** (prompt on, pause threshold 0.3 s at the time of the run):

| Speaker | Clips | Fillers found | Pauses found / reported | Terms correct |
|---|---|---|---|---|
| Kefan | 1 | 6 of 7 | 7 of 8 / 11 | 3 of 4 |
| Elizabeth | 1 | 2 of 4 | 4 of 5 / 5 | 1 of 1 |
| Yide | 2 | 4 of 8 | 24 of 26 / 37 | 10 of 15 |
| Zhuoying | 1 | 1 of 2 | 6 of 6 / 7 | 4 of 5 |

Filler recall is similar for three of four speakers (about half), so this sample shows no clear
accent effect on fillers; the counts per speaker are small. Yide's clips have the most over-reported
pauses (37 reported for 26 heard) and the lowest technical-term recall; they were partly read aloud,
which may produce more regular short gaps.

### Run 4: model size on the larger set, with cost (2026-11-14)

Repeats Run 2 on the MS3 set. Cost is Cloud Run request-based pricing for a 90 s answer on the
audio service's size (2 vCPU, 4 GiB), from measured seconds of processing per second of audio
(`eval/cost_estimate.py`; laptop CPU, so cloud cost may be higher by the CPU speed ratio).

| Run | WER | Filler recall | Filler precision | Term recall | Seconds per audio second | Peak memory | USD per 1,000 answers |
|---|---|---|---|---|---|---|---|
| `base` (service) | 0.177 | **0.62** | 0.76 | 0.72 | **0.068** | **2,249 MB** | **0.35** |
| `small.en` | **0.156** | 0.38 | 0.80 | **0.88** | 0.113 | 2,674 MB | 0.59 |

**Finding:** the Run 2 trade-off holds on new speakers: `small.en` transcribes words and technical
terms better but keeps far fewer fillers, and costs about 70% more. **Decision:** keep `base`, since
filler feedback depends on keeping fillers; Run 5 recovers technical terms in a cheaper way.

**Measured on Cloud Run** (`docs/evidence/ms3/cloud_logging_one_session_all_services.txt`): a 125 s answer took 64 s in the audio service (transcription 61 s), 0.51 s per audio second, about 7.5x the laptop. With that measured speed, `base` costs about $2.68 per 1,000 90-second answers and takes about 46 s per answer on 2 vCPU. Still cheap, but slow enough to matter to users: more vCPUs or a GPU would cut the wait, at a higher cost per answer.

### Run 5: technical-term vocabulary in the prompt (2026-11-14)

Whisper is given a vocabulary in its prompt, before the filler examples (Whisper keeps the end of a
prompt that is too long, so the filler examples must not be the part cut off). The vocabulary
simulates what the app knows **before** the answer, so it never comes from the labels:

- **Generic** (`context_terms_ds.txt`): a broad data-science skills list (30 terms).
- **From a real job description** (`context_terms_airbnb.txt`): extracted automatically by
  `eval/extract_terms.py` from the Airbnb data scientist posting in `interview-rag/examples/`
  (10 terms: LLM, ML, AI, data science, API, causal inference, personalization, Python, R, SQL).

| Run | WER | Term recall | Filler recall | "k-nearest neighbor" in Kefan's clip | USD per 1,000 answers |
|---|---|---|---|---|---|
| No vocabulary (service) | 0.177 | 0.72 (18 of 25) | 0.62 | "Kenya's neighbor" | 0.35 |
| Job-description vocabulary | 0.174 | 0.72 | 0.62 | "Canier's neighbor" | 0.37 |
| Generic vocabulary | **0.161** | **0.76** | 0.62 | **"k-nearest neighbor"** | about 0.37 (not measured separately; same model) |
| `small.en`, no vocabulary (Run 4) | 0.156 | 0.88 | 0.38 | "k-nearest neighbor" | 0.59 |

**Findings:**
- A relevant vocabulary fixes the MS2 mistranscription with the cheap model, at almost no extra cost.
- Filler recall is unchanged with either vocabulary, so the prompt order works as intended.
- The real job description helps nothing: job postings name broad skills, while the specific methods
  people talk about appear in their résumés and answers. The vocabulary should come from the job
  description **and** the résumé, which the app already receives with the question request.
- One more term out of 25 is a small difference; the effect needs more clips to measure precisely.

### Run 6: pause threshold and filler rules, with leave-one-speaker-out (2026-11-14)

`eval/sweep.py` scored 12 settings (pause threshold 0.2–0.5 s, comma rules for "like"/"so"/"well"
on and off) against the labels, re-using the cached transcripts. W&B Sweep `ownaixxq` (grid search).

| Pause threshold | Pause precision | Pause recall | Pause F1 |
|---|---|---|---|
| 0.2 s | 0.54 | 0.96 | 0.69 |
| 0.3 s (previous) | 0.68 | 0.91 | 0.78 |
| 0.35 s | 0.76 | 0.84 | 0.80 |
| **0.4 s** | **0.80** | **0.82** | **0.81** |
| 0.5 s | 0.87 | 0.76 | 0.81 |

Comma rules on vs off: filler precision 0.76 vs 0.68, same recall (0.62), so the rules stay.

**Leave-one-speaker-out:** for each speaker, the setting was chosen using only the other speakers'
labels, then tested on that speaker.

| Held-out speaker | Chosen threshold | Mean F1 on them | Their own best |
|---|---|---|---|
| Elizabeth | 0.4 s | 0.62 | 0.69 |
| Kefan | 0.5 s | 0.82 | 0.90 |
| Yide | 0.3 s | 0.65 | 0.70 |
| Zhuoying | 0.4 s | 0.70 | 0.79 |

**Findings:** at 0.3 s the detector reports many silences people don't hear as pauses (precision
0.68). 0.4 s gives the best pooled balance. Leave-one-speaker-out chose 0.3–0.5 s (2 of 4 folds chose
0.4), scoring 0.05–0.10 below each speaker's own best: one threshold works reasonably for people it
wasn't tuned on (held-out mean F1 about 0.70), but pausing style varies between speakers.

**Decision:** raise `pause_min_s` from 0.3 s to 0.4 s. For coaching feedback, telling someone they
paused when they didn't (a false alarm) is worse than missing a short pause, and 0.4 s cuts false
pauses most while keeping 82% recall. Pauses remain information only; they don't affect any score.

## Known limitations

- **Technical terms can be misheard with a good alignment score.** "k-nearest neighbor" was
  transcribed as "Kenya's neighbor" (alignment score 0.61, above the 0.5 flag), so it was not
  marked as uncertain. Run 5 shows a relevant vocabulary fixes it; the service doesn't pass a
  vocabulary yet.
- Filler detection only finds fillers Whisper keeps in the transcript; recall is 0.62 across four
  speakers even with the prompt.
- The evaluation set is small: 5 clips, 4 speakers, 21 fillers, 45 pauses, 25 terms. Differences of one
  or two items move the scores by several points.
- The best pause threshold differs between speakers (Run 6); one fixed threshold is a compromise.
- A few words were uncertain while labelling (e.g. a spoken project name), and Yide's clips were partly
  read aloud, which is not quite natural interview speech.
- `score` is the alignment model's match score, not transcription confidence.
- A pause next to a word that could not be aligned (often a number) is hidden by interpolation.
- Loudness (dB) is relative to the microphone, so it isn't comparable across users.

## Next iteration

1. **Vocabulary in the service:** extract terms from the job description and résumé when questions
   are requested (`eval/extract_terms.py` is the starting point), pass them with the answer, and add
   them to Whisper's prompt per request. Run 5 shows this fixes errors like "Kenya's neighbor" at
   almost no cost.
2. **Speaker-adaptive pauses:** since the best threshold varies by speaker, test a threshold relative
   to each speaker's own gap lengths (for example a percentile) against the fixed 0.4 s.
3. **Filler recall (0.62):** inspect the misses in `per_clip.csv`; try acoustic filled-pause detection
   (voiced, flat stretches) so fillers Whisper drops can still be found.
4. **More and more varied data:** more speakers, fully spontaneous answers, a balance of native and
   non-native speakers, then repeat Runs 3–6 with `eval/sweep.py`.
