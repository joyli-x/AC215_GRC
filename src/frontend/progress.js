// Pure logic for the "Analyzing your answer" steps. No DOM, no network: app.js draws what this returns,
// tests/progress.test.js tests it.
//
// What we really know: the browser sees upload progress byte by byte, and the server answers once, when
// everything is done. In between, api-service runs speech and eye contact at the same time, then grades
// the transcript (main.py, /analyze). So upload is measured; the server steps are estimates from the
// answer's length, and they never reach 100% until the answer arrives.

export const STEPS = ["upload", "speech", "face", "grade"];

const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
// Fills quickly at first, then slows: about 89% at the estimate, 95% at most while still waiting.
const ease = (x) => Math.min(0.95, 1 - Math.exp(-2.2 * Math.max(0, x)));

// Rough server times in seconds. Unknown length: assume a one-minute answer.
export function estimate(durationS) {
  const d = typeof durationS === "number" && Number.isFinite(durationS) && durationS > 0 ? durationS : 60;
  return { media: clamp(8 + 0.3 * d, 10, 120), grade: 8 };
}

// state per step: "waiting" | "active" | "done" | "skipped"; frac in [0, 1].
// uploadFrac: bytes sent / total (null if the browser can't tell); sinceUpload: seconds since the last
// byte left, or null while uploading; finished: the answer arrived.
export function analysisProgress({ uploadFrac = 0, sinceUpload = null, hasQuestion = true, durationS = null, finished = false } = {}) {
  const grade0 = hasQuestion ? { state: "waiting", frac: 0 } : { state: "skipped", frac: 0 };
  if (finished) {
    const done = { state: "done", frac: 1 };
    return { steps: { upload: done, speech: done, face: done, grade: hasQuestion ? done : grade0 }, slow: false };
  }
  if (sinceUpload === null) {
    const f = typeof uploadFrac === "number" && Number.isFinite(uploadFrac) ? clamp(uploadFrac, 0, 1) : 0;
    return { steps: { upload: { state: "active", frac: f }, speech: { state: "waiting", frac: 0 },
      face: { state: "waiting", frac: 0 }, grade: grade0 }, slow: false };
  }
  const est = estimate(durationS), t = Math.max(0, sinceUpload);
  const media = { state: "active", frac: ease(t / est.media) };
  let grade = grade0;
  if (hasQuestion && t >= est.media) grade = { state: "active", frac: ease((t - est.media) / est.grade) };
  const expected = est.media + (hasQuestion ? est.grade : 0);
  return { steps: { upload: { state: "done", frac: 1 }, speech: media, face: { ...media }, grade },
    slow: t > expected + 20 };
}

// Short tips shown while waiting; one at a time.
export const WAIT_TIPS = [
  "Lead with the result, then explain how you got there.",
  "A one-second pause sounds like thinking. An “um” sounds like hesitation.",
  "Look at the camera lens, not at your own face on screen.",
  "Name your part: say “I”, not only “we”.",
  "Two or three specific details beat ten general ones.",
  "End with what you learned or would do differently.",
];
