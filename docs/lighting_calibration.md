# Lighting thresholds: calibration (2026-12-07)

The visual service flags lighting per frame (`src/visual/scripts/video_quality.py`), then per 2 s window
and per video (`recompile.py`, `aggregate.py`). The record page's live hint uses the same rule
(`src/frontend/lighting.js`). The first thresholds were starting guesses (`dim_eye` was marked
UNCALIBRATED). On ordinary, well-lit practice clips they fired constantly. For example, one clip filmed
against a white wall was flagged "too dark" and "backlit" on 96% of frames. This note records how they were tuned.

## Data

- **The team's 21 practice clips** in `data/clips/` (not in git), sampled at 1 frame per second, about
  1,500 frames with a face. Each clip was labelled by eye from its frames:
  - 19 have acceptable lighting;
  - `elizabeth_2` is too dark, with the face in shadow under bright ceiling lights;
  - `umms` is backlit, with a bright window right behind the head.
- **Controlled bad versions of every frame**, with the original landmarks:
  - darker: pixel values x0.40 and x0.25 (should be "too dark");
  - brighter: x1.8, clipped (should be "too bright");
  - side light: a 3:1 gain ramp across the face's own width (should be "light from one side").

Nothing derived from the clips (frames, landmarks, metrics) was committed.

## What was wrong

| Rule | Old | Problem |
|---|---|---|
| too dark | eye-white p90 ≤ 90 | Eye whites read 70–85 in good light when people look down, squint, or film at a distance. 7 good clips were flagged on more than 10% of frames. |
| backlit (ratio) | eye whites < 0.6 x background | A plain white wall behind a well-lit face gives about 0.55, so 6 good clips were flagged. |
| backlit (near the head) | ≥ 8% of pixels around the head blown out | Ceiling lights in frame give 6–7%, too close to the line. On a smaller frame the live hint crossed it. A window right behind the head gives 13–16%. |
| too bright | face mean ≥ 190 or ≥ 10% clipped | It missed most of the x1.8 versions (face mean 175–185). |
| side light | asymmetry ≥ 0.25 | A 3:1 ramp across the face only reaches about 0.22–0.28, so half of the strong side light went unflagged. |

## New values (Python and JS)

| Parameter | Old | New |
|---|---|---|
| `dim_eye` | 90 | 75 |
| `dim_face` (new; too dark also needs face mean below it) | none | 100 |
| `backlit_ratio` | 0.6 | 0.45 |
| `backlit_face` (new; backlit also needs face mean below it x background) | none | 0.6 |
| `bright_mean` | 190 | 175 |
| `clip_frac` | 0.10 | 0.05 |
| `uneven` | 0.25 | 0.22 |
| `near_clip_frac` (backlit: blown-out light right around the head) | 0.08 | 0.10 |

Too dark still keys on the eye whites, so the rule stays fair across skin tones. A darker face in good
light keeps bright eye whites and isn't flagged. The face-brightness conditions on too dark and on
backlit only stop shadowed eyes (looking down, squinting) in a well-lit face from setting them off.
A real backlight darkens the whole face, not just the eyes. The face-to-background ratio is 0.54 in
`elizabeth_2` and at least 0.64 in every good clip.

## Result (fraction of frames flagged)

| | too dark | too bright | backlit | side light |
|---|---|---|---|---|
| 19 good clips, worst clip, old | 0.96 | 0 | 0.98 | 0 |
| 19 good clips, worst clip, new | 0 | 0 | 0 | 0.96 (kefan_clip_3 / long_pause, see below) |
| `elizabeth_2` (too dark), new | 0.73 | 0 | 0.48 | 0 |
| `umms` (backlit), new | 0 | 0 | 1.00 | 0 |
| x0.40 and x0.25 darker, new | 0.92 | 0 | 0 | 0.04 |
| x1.8 brighter, new | 0 | 0.95 | 0.25 | 0 |
| 3:1 side ramp, new | 0.10 | 0 | 0.19 | 0.49 |

`kefan_clip_3` (and `long_pause`, which is the same recording) is flagged for side light. That's
correct: one side of the face is clearly brighter, about the same as the synthetic 3:1 ramp.

Brighter frames also trip backlit, because the background blows out too. The app shows "too bright"
first.

## Not done yet

- `low_contrast`, `hazy` and `color_cast` are unchanged. There are no bad examples of them to tune on.
- The labelled set is small and all indoor, mostly light-to-medium skin tones. Re-check when more clips
  are added, especially darker skin tones and real dim rooms.
- To repeat this, run the visual service's `video_quality.frame_metrics` over sampled frames, then
  compare flag rates per clip.
