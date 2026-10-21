# App mock-up (MS2)

Overview (also shown in the root README):
- `interview-practice-questions.png`: JD + résumé in, four questions out, each with why it was picked.
- `interview-practice-results.png`: the question, the transcript, content scores, what to improve, delivery.

Screenshots of the working app at `http://localhost:8000`, taken on 2026-10-19 from one real run:
the sample Airbnb Data Scientist JD + `resume_jordan_lee.md`, answered with the clip `long_pause.webm`.

| Screen | File |
|---|---|
| 1. Paste a job description and résumé | `1_questions_input.jpg` |
| 2. Four questions picked from the bank, each with why it was chosen | `2_questions_selected.jpg` |
| 3. The chosen question, and the video upload | `3_upload_answer.jpg` |
| 4. Results: question, transcript, content scores (1–5 per rubric dimension) | `4_results_answer_and_scores.jpg` |
| 5. Results: what to improve, delivery feedback, try again, speech metrics | `5_results_feedback_and_speech.jpg` |
| 6. Results: video quality, face and gaze, timeline per 2 s window | `6_results_face_and_gaze.jpg` |

Design notes:
- Question selection comes first: the user gets questions for their target role before recording.
- Feedback is split into **content** (what you said, graded by the RAG evaluator) and **delivery**
  (speech and face metrics), and the evaluator uses the delivery numbers in its comments.
- A video-quality check flags lighting and framing problems, so weak measurements are labeled.

Placeholders for later milestones: *Sessions* (history), *Export CSV*, *Advanced settings*.
The clip above is off-topic on purpose, so the low content scores are expected.
