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
