# Backend coverage gaps

Measured in the local Linux ARM64 service images on 2026-12-09. Every service exceeds the enforced 70% line minimum. These are line/partial-function gaps, not a claim that a whole function is untested. External cloud/model behavior still requires live acceptance.

The exact measurement scopes are in `infra/ci/unit.sh`. Deployment wrappers and exploratory scripts are outside those runtime scopes; see `../../TESTING.md` for that boundary.

## api-service

Line coverage: 90.8%

Generated from this test run. Missing lines include untested branches inside otherwise tested functions.

- `followups.py`: missing lines 29, 41, 45, 58, 59, 60, 64
  Functions with uncovered lines: `exercises`
- `learner_store.py`: missing lines 72, 90, 91, 111
  Functions with uncovered lines: `mutate`, `changed`
- `main.py`: missing lines 99, 101, 105, 109, 110, 114, 115, 116, 120, 159, 226, 227, 231, 232, 237, 239, 240, 260, 295, 303, 330, 331, 337, 338, 339, 350, 364, 367, 368, 372, 373, 374, 375, 376, 377, 378, 379, 416, 435, 439, 467, 519, 520, 521, 522, 523, 566, 571, 578, 579, 583, 596, 597, 636, 671, 672
  Functions with uncovered lines: `_bucket`, `bucket_write`, `bucket_read`, `bucket_delete`, `bucket_list`, `store_sessions_with`, `post_json`, `service_status`, `index`, `health`, `history_status`, `sample`, `questions`, `companies`, `company_catalog`, `analyze`, `validate_gaze_task`, `session_consent`, `session_calibration`, `consent_withdraw`
- `practice.py`: missing lines 72, 74, 79, 94, 118, 166, 193, 213, 214, 228, 232, 238, 248, 256, 260, 265, 285, 314, 321, 336
  Functions with uncovered lines: `mutate`, `get_round`, `profile_changes`, `prepare_answer`, `record_answer`, `install`, `save`, `update_memory`, `delete_memory`, `create_round`, `text_answer`, `followup`, `save`, `save`
- `sessions_db.py`: missing lines 154, 199, 274, 292, 293, 301, 302
  Functions with uncovered lines: `_row`, `attempt_chain`, `install`, `sessions_get`, `sessions_progress`, `sessions_forget`


## audio

Line coverage: 93.3%

Generated from this test run. Missing lines include untested branches inside otherwise tested functions.

- `app/config.py`: missing lines 33, 38
  Functions with uncovered lines: `_default_schema_dir`
- `app/mock.py`: missing lines 24
  Functions with uncovered lines: `_example_path`
- `app/pipeline.py`: missing lines 71, 78, 94, 95, 122, 123, 124, 125
  Functions with uncovered lines: `audio_offset_s`, `shift_to_media_time`, `media_duration_s`, `run_pipeline`
- `app/stages/s0_prep.py`: missing lines 24, 25, 55, 62
  Functions with uncovered lines: `_to_float`, `prep_audio`
- `app/stages/s1_transcribe.py`: missing lines 23, 24, 30, 31, 32, 33, 34, 38, 39, 46, 47, 48, 49, 50, 51, 52, 56
  Functions with uncovered lines: `_whisperx`, `load_models`, `transcribe_and_align`
- `app/stages/s2_timing.py`: missing lines 46, 141
  Functions with uncovered lines: `speaking_rate`, `speech_bounds`
- `app/stages/s3_prosody.py`: missing lines 97
  Functions with uncovered lines: `extract`
- `app/stages/s4_fillers.py`: missing lines 76
  Functions with uncovered lines: `_passes_rule`
- `app/stages/s6_assemble.py`: missing lines 118, 119
  Functions with uncovered lines: `build`


## visual

Line coverage: 87.7%

Generated from this test run. Missing lines include untested branches inside otherwise tested functions.

- `api.py`: missing lines 117, 127, 137, 139, 140, 141, 142, 143, 144, 145, 152, 154, 155, 156, 158, 168, 170, 171, 172, 173, 189, 190, 220, 221, 222
  Functions with uncovered lines: `health`, `ready`, `fetch`, `save_next_to`, `keep_features`, `run_shadow`, `analyze`
- `mock.py`: missing lines 23
  Functions with uncovered lines: `_example_path`
- `pipeline.py`: missing lines 118, 119, 138, 139, 140, 141, 142, 143
  Functions with uncovered lines: `main`
- `scripts/aggregate.py`: missing lines 29, 61
  Functions with uncovered lines: `_num`, `run`
- `scripts/evaluate.py`: missing lines 36, 51
  Functions with uncovered lines: `head_pose`, `_eye`
- `scripts/frames.py`: missing lines 10, 27
  Functions with uncovered lines: `iter_frames`
- `scripts/landmarks.py`: missing lines 36
  Functions with uncovered lines: `gestures`
- `scripts/recompile.py`: missing lines 62, 76
  Functions with uncovered lines: `run`
- `scripts/video_quality.py`: missing lines 79, 182, 183, 184, 196, 197, 198, 203, 204, 205, 206, 207, 208, 209, 210, 212, 213, 214, 215, 216, 217, 218, 219, 221, 222, 223, 224, 225, 226, 227, 228, 229, 230, 231, 232
  Functions with uncovered lines: `eye_white_level`, `window_summary`
- `serving.py`: missing lines 50, 69, 73
  Functions with uncovered lines: `__init__`, `apply`
- `shadow.py`: missing lines 38, 66, 68, 69, 77, 79, 80, 81, 82, 83, 84, 85, 86, 140
  Functions with uncovered lines: `find_events`, `_read_text`, `_fetch_dir`, `compare`


## interview-rag

Line coverage: 83.6%

Generated from this test run. Missing lines include untested branches inside otherwise tested functions.

- `bank_workflow.py`: missing lines 14, 15, 16, 17, 18, 24, 30, 34, 43, 46, 85, 101, 102, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 117
  Functions with uncovered lines: `read_bytes`, `validate_bank`, `ensure_embeddings`, `main`
- `main.py`: missing lines 148, 149, 150, 151, 152, 153, 154, 155, 156, 157, 158, 159, 160, 161, 162, 163, 167, 175, 180, 181, 188, 191, 215, 216, 223, 229, 235, 267, 289, 294, 302, 303, 304, 305, 313, 361, 405, 420, 446, 475, 489, 490, 491, 493, 494, 495, 500, 501, 506, 511, 536, 547, 550, 551, 552, 553, 575, 576, 577, 589, 596, 606, 608, 614, 663, 671, 677, 687, 709, 710, 734, 735, 736, 746, 766, 799
  Functions with uncovered lines: `_json_from_text`, `_generate_json`, `_download_bank`, `_vector_collection`, `_vector_db_info`, `_role_vocabulary`, `_extract_profile`, `_embed_queries`, `_cosine`, `_retrieve`, `_rerank`, `index`, `health`, `question_bank_stats`, `companies`, `select_questions`, `evaluate_answer`, `select_similar_question`, `score_value`
- `mock.py`: missing lines 45, 49, 53, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 79
  Functions with uncovered lines: `install`, `_mock`
- `observability.py`: missing lines 16
  Functions with uncovered lines: `emit`
- `personalization.py`: missing lines 66
  Functions with uncovered lines: `similar_question`
- `selection.py`: missing lines 15, 66
  Functions with uncovered lines: `choose`
- `vector_store.py`: missing lines 32, 102
  Functions with uncovered lines: `client_from_env`, `dense_similarities`


## training

Line coverage: 77.0%

Generated from this test run. Missing lines include untested branches inside otherwise tested functions.

- `gate.py`: missing lines 119, 120, 146, 147, 148, 149, 150, 151, 153, 154, 155, 156, 157, 158, 161, 162, 163, 164, 168
  Functions with uncovered lines: `register`, `main`
- `gaze_tasks.py`: missing lines 50, 67, 68, 69, 70, 71, 75, 76, 77, 78, 79, 80, 81, 82, 83, 86, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 114, 115, 116, 117, 118, 119, 120, 122, 123, 124, 125, 127, 131
  Functions with uncovered lines: `build_table`, `wandb_mode`, `train_one`, `main`
- `ingest_sessions.py`: missing lines 50, 52, 53, 58, 59, 60, 61, 62, 66, 67, 73, 74, 75, 76, 77, 89, 91, 97, 105, 110, 113, 116, 118, 148, 152, 231, 232, 233, 234, 235, 236, 237, 238, 240, 245
  Functions with uncovered lines: `check_consent`, `check_task`, `check_quality`, `main`, `__init__`, `sessions`, `read_json`, `fetch`
- `make_gaze_table.py`: missing lines 57, 59, 69, 74, 75, 76, 77, 78, 79, 80, 94, 109, 110, 111, 112, 113, 114, 115, 116, 117, 118, 119, 120, 121, 123, 124, 125, 126, 127, 129, 130, 131, 133, 134, 136, 143, 151, 152, 156, 157, 158, 161, 168, 169, 170, 172, 173, 174, 176, 178, 179, 180, 181, 183, 184, 189
  Functions with uncovered lines: `labels_from_json`, `load_labels`, `parse_frames`, `label_frames`, `calibrate`, `build`, `main`
- `prepare_inputs.py`: missing lines 32, 43, 44, 45, 46, 47, 48, 50, 51, 52, 64, 92, 98, 99, 100, 101, 102, 103, 104, 105, 106, 107, 109, 110, 111, 112, 113
  Functions with uncovered lines: `snapshot_digest`, `download_base`, `prepare`
- `release.py`: missing lines 25, 32, 34, 49, 51, 53, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68
  Functions with uncovered lines: `make_release`, `verify`
- `train.py`: missing lines 60, 61, 68, 70, 71, 72, 73, 84, 86, 87, 88, 89, 153, 155, 164, 197, 247, 280, 282, 294, 295, 317, 408, 473, 520, 524, 526, 540, 542, 543, 544, 561, 562, 566, 569, 675, 676, 677, 678, 679, 681, 683, 684, 685, 686, 687, 689, 693
  Functions with uncovered lines: `_split_gs`, `fetch`, `publish`, `split`, `build_model`, `person_weights`, `breakdown`, `baseline_predict`, `versions`, `find_events`, `sweep_operating_points`, `cross_validate`, `git_commit`, `wandb_key_available`, `log_to_wandb`, `main`

