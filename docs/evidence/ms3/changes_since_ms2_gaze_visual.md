### Gaze classifier and visual service (Elaine)

Overview, results and how to run everything: [`docs/ms3_gaze_and_visual.md`](docs/ms3_gaze_and_visual.md).

- **Trained a gaze classifier** to replace the fixed 12°/15° eye-contact rule, on labeled
  recordings from seven people, evaluated with each person held out. The rule treats reading as
  eye contact (desk notes 17%, screen reading 2% recognized); the best model recognizes 98% and
  65%, and is better than the rule for six of seven people.
- **Evaluated it the way users experience it:** sustained look-aways only (never brief glances),
  with false "you looked away" flags per minute of real eye contact, plus a sweep over decision
  settings with an honest estimate on unseen people.
- **Training on Vertex AI**, tracked in W&B with commit, data version, config and seed per run.
- **Vertex AI Pipeline with a promotion gate:** build table → train three configs in parallel →
  gate with rules fixed in advance. It ran on Vertex and rejected all three models for raising too
  many false alarms, so the rule stays live.
- **Visual service on Cloud Run** (private, `deploy.sh`), with `gs://` inputs, a fresh folder per
  request, and one structured log line per stage in Cloud Logging.
- **Shadow mode in production:** the classifier scores every video next to the rule, without
  changing what users see; the comparison is logged and saved per session.
- **Consented training data (designed, partly built):** a guided calibration task whose
  measurements become labeled training data with the user's consent. Visual and training sides
  are built and tested; frontend and api-service instructions are in
  [`docs/gaze_training_data.md`](docs/gaze_training_data.md).
