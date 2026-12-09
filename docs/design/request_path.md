# Request path: one recorded answer, from upload to results

This is the main user flow, for `DESIGN.md` (sequence diagram). It shows every hop, what runs in
parallel, when grading is allowed to run, and what each failure turns into.

```mermaid
sequenceDiagram
    autonumber
    actor U as User (browser)
    participant F as Frontend
    participant G as api-service (gateway, public)
    participant S as Session storage<br/>(local /sessions or gs://ac215-grc-sessions)
    participant A as audio (private)
    participant V as visual (private)
    participant R as interview-rag (private)
    participant L as Gemini on Vertex AI

    U->>F: Record answer, press Submit
    F->>G: POST /analyze (video, session_id, question)
    Note over G: 422 if file type or session id is invalid
    G->>S: Save raw video (media_uri)
    par Audio and visual run at the same time
        G->>A: POST /analyze {session_id, media_uri}
        A->>S: Read video
        Note over A: ffmpeg, Whisper (filler prompt),<br/>wav2vec2 word timing, pauses, fillers, pitch
        A-->>G: 01_audio_features (transcript, metrics, warnings)
    and
        G->>V: POST /analyze {session_id, media_uri}
        V->>S: Read video
        Note over V: face landmarks, gaze per 2 s window,<br/>quality flags
        V-->>G: 02_visual_features
    end
    Note over G: Both failed: 502. One failed: keep the other, status "partial"
    alt question chosen AND audio succeeded AND transcript not blank
        G->>R: POST /v1/answers/evaluate (transcript, delivery signals, question)
        R->>L: Rubric prompt with retrieved context
        L-->>R: Scores and feedback
        R-->>G: 03_evaluation
        Note over G: grading = done (or rag_unavailable, status "partial")
    else no question / audio failed / blank transcript
        Note over G: Grading skipped: grading.reason =<br/>no_question / audio_unavailable / no_speech
    end
    G->>S: Save result.json
    G-->>F: Result {status, unavailable, audio, visual, evaluation, grading}
    F-->>U: Scores, speech, eye contact (+ notice if partial)
```

## Reading it

1. **Gateway.** The browser talks to the frontend service, whose nginx forwards `/api/*` to api-service
   (so the page and the API share one origin and one cookie). A big video goes straight to the sessions
   bucket through a signed URL from `POST /uploads`. audio, visual and interview-rag are private (only
   api-service's service account may call them), so if api-service is down no job is dispatched.
2. **Shared storage, not file uploads between services.** api-service saves the video once and passes
   its address (`media_uri`); each service reads it from the same place.
3. **Parallel.** Audio and visual are independent, so they run together (`asyncio.gather`); the wait is
   the slower of the two, not the sum.
4. **Grading needs a transcript.** It runs only when a question was chosen, audio succeeded and the
   transcript is not blank, so Gemini is never asked to grade an empty answer.
5. **Failures become fields, not crashes.** A failed service is listed in `unavailable` and the result is
   `partial`; a silent recording is `complete` with `grading.reason = "no_speech"`. See `docs/FAILURE_MODES.md`.
