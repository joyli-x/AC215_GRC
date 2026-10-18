# Audio baseline: experiments log

The machine-written log is `experiments/index.csv` (one row per run) with full details in
`experiments/{run_id}/`. This page is the human summary: what we tried, what we found, and
what we'll do next. Update it after each meaningful run.

## Baseline model

We adapt pretrained models rather than training from scratch.

| Component | Model / tool | Version | Notes |
|---|---|---|---|
| Transcription | Whisper `small.en` via WhisperX (faster-whisper backend) | *fill from `asr_run_info.json`* | `int8` on CPU, `float16` on GPU |
| Word timing | wav2vec2 forced alignment (`WAV2VEC2_ASR_BASE_960H`) | *fill* | Gives word start/end and the alignment `score` |
| Pitch / loudness | Praat via `praat-parselmouth` | *fill from `environment.json`* | 75–500 Hz, 10 ms frames |

### Key hyperparameters

| Setting | Value | Where |
|---|---|---|
| Whisper model size | `small.en` | `asr_dump.py --model` |
| Disfluency prompt | `"Um, uh, so, like, I mean, you know, ..."` | `asr_dump.py --prompt` / `--no-prompt` |
| Batch size | 8 | `asr_dump.py --batch-size` |
| `pause_min_s` | 0.3 | `app/config.py` |
| `long_pause_s` | 3.0 | `app/config.py` |
| `rate_mode` | articulation (pauses excluded, so thinking time is not penalised) | `app/config.py` |
| `min_words_for_rate` | 5 | `app/config.py` |
| Filler matching | keyword list; "like" only next to a comma | `app/stages/s4_fillers.py` |

## Dataset

| Version | Contents | Labels |
|---|---|---|
| *v1* | *N team-recorded browser clips (webm), ~X s each: normal answer, many fillers, long pauses, ...* | *hand-marked transcript, pauses, fillers (Audacity)* |

Recordings and labels are versioned with DVC. Every experiment's `data.json` records the md5
of each committed `.dvc` file and the git commit that last changed it, and `index.csv` shows
it as e.g. `clips@3f2a91c0`.

## Experiments

| Run | Question | Result | Takeaway |
|---|---|---|---|
| *prompt vs noprompt* | *Does the disfluency prompt make Whisper keep more fillers?* | *filler recall X → Y, WER X → Y* | *...* |
| *small.en vs base.en* | *Is the smaller/faster model accurate enough?* | *WER X vs Y, runtime X vs Y s/clip* | *...* |
| *pause_min_s 0.25 vs 0.3* | *Which threshold best matches human-marked pauses?* | *pause P/R ...* | *...* |

## Known limitations

- Filler detection only finds fillers Whisper keeps in the transcript (option a).
- `score` is an alignment score, not transcription confidence.
- A pause next to an unaligned word (often a number) is hidden by interpolation.
- Loudness (dB) is relative to the microphone, so it isn't comparable across users.

## Next iteration

- *e.g. If filler recall stays low with the prompt, try a dedicated disfluency model (option b).*
- *e.g. Add per-window audio summaries to match the visual timeline.*
