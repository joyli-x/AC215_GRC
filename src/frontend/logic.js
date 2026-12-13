// Pure logic behind the page: no DOM, no network. app.js imports it; tests/logic.test.js tests it.
// What it covers: reading an /analyze result (measures, grading, look-aways), choosing exercises,
// turning exercise items into cards, checking a goal against a new answer, reading api-service
// replies (error details, the health pill, which way to upload a video, why an answer failed or wasn't saved,
// what "Delete my history" did), what needs cookies, the video length limit, and the saved consent-withdrawal codes.

export const LOOKAWAY_S = 6;          // only sustained look-aways become an exercise, never brief glances

export const num = (x) => (typeof x === "number" && Number.isFinite(x) ? x : null);
export const nums = (xs) => xs.filter((x) => num(x) !== null);
export const mean = (xs) => { xs = nums(xs); return xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null; };
export const median = (xs) => { xs = nums(xs).sort((a, b) => a - b); if (!xs.length) return null; const m = xs.length >> 1; return xs.length % 2 ? xs[m] : (xs[m - 1] + xs[m]) / 2; };
export const fmt = (x, d) => (num(x) === null ? "—" : x.toFixed(d));
export const pct = (x) => (num(x) === null ? "—" : Math.round(x * 100) + "%");
export const pretty = (k) => String(k).replace(/_/g, " ");
export const clock = (s) => Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");
export const when = (iso) => { const d = iso ? new Date(iso) : new Date(); return isNaN(d) ? "" : d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }); };

// The question an answer was for, as /analyze takes it again (a retry, an exercise), or null. A company practice
// answer keeps its company (the grader's `evaluation.company_context`), so the retry is graded with the same guidance.
export function questionOf(r) {
  const q = r.question || {};
  if (!q.question_text && !q.question_id) return null;
  const out = { question_id: q.question_id || "", question_text: q.question_text || "" };
  const c = r.evaluation && r.evaluation.company_context;
  if (c && typeof c.company === "string" && c.company) out.company_context = { company: c.company };
  return out;
}

export const NOT_GRADED = {
  no_question: "No question was chosen, so the content wasn't graded. Pick a question next time to get content scores.",
  no_speech: "We didn't hear an answer, so there was nothing to grade. Check your microphone and try again.",
  audio_unavailable: "Speech analysis was unavailable, so the content couldn't be graded. Please try again.",
  rag_unavailable: "Content grading is unavailable right now (it needs the grading service and its cloud credentials). Speech and eye contact are below.",
};
export function notGradedReason(r) {
  const reason = r.grading && r.grading.reason;
  if (reason && NOT_GRADED[reason]) return reason;
  const missing = (r.unavailable || []).map((u) => u.service);
  if (!questionOf(r)) return "no_question";
  if (missing.includes("audio")) return "audio_unavailable";
  if (missing.includes("rag")) return "rag_unavailable";
  return "no_speech";
}
export function graded(r) {
  const e = r.evaluation;
  if (!e) return null;
  const g = e.evaluation && typeof e.evaluation === "object" ? e.evaluation : e;
  return g && g.scores ? g : null;
}

// The numbers we track, from a full /analyze result (same definitions as sessions_db.summarize).
export function measures(r) {
  const a = r.audio || {}, m = a.metrics || {}, sig = r.delivery_signals || {};
  const W = (r.visual && r.visual.windows) || [];
  const dur = num(a.duration_s) ?? num(m.speaking_duration_s);
  const fillers = num(m.filler_count);
  const g = graded(r);
  const scores = g ? Object.values(g.scores).filter((v) => num(v) !== null) : [];
  return {
    duration_s: dur,
    speaking_rate_wpm: num(m.speaking_rate_wpm),
    filler_count: fillers,
    fillers_per_min: fillers !== null && dur ? fillers / (dur / 60) : null,
    long_pause_count: num(m.long_pause_count),
    gaze_on_camera: num(sig.gaze_on_camera_ratio_mean) ?? mean(W.map((w) => w.gaze_on_camera_ratio)),
    score_mean: scores.length ? scores.reduce((x, y) => x + y, 0) / scores.length : null,
    scores: g ? g.scores : {},
    lookaway: longestLookaway(W),
  };
}
// Longest run of visible windows where the eyes were mostly off camera. Missing face ≠ looking away.
export function longestLookaway(W) {
  let best = null, run = null;
  for (const w of W) {
    const away = w.face_visible && num(w.gaze_on_camera_ratio) !== null && w.gaze_on_camera_ratio < 0.5;
    if (away) { run = run ? { start: run.start, end: w.end } : { start: w.start, end: w.end }; }
    else run = null;
    if (run && (!best || run.end - run.start > best.end - best.start)) best = { ...run };
  }
  return best ? { ...best, seconds: best.end - best.start } : { start: null, end: null, seconds: 0 };
}

// The page's own picks for "Next steps": items {kind, area, instruction, goal: {metric, op, target}, baseline}
// (the shape of a practice round's follow-up exercise too, so one renderer serves both): one measurable goal
// per exercise, weakest area first, at most two (plus a follow-up question). Each goal is written as api-service's
// followups.py writes it, so this card and the server's for the same weakness are one exercise (sameExercise).
export function localFollowups(r) {
  const g = graded(r), m = measures(r), out = [];
  if (g) {
    const dim = g.highest_priority_weakness || Object.entries(g.scores).sort((a, b) => a[1] - b[1])[0]?.[0];
    const score = dim ? num(g.scores[dim]) : null;
    if (dim && score !== null && score < 5) {
      out.push({ kind: "content", area: dim, baseline: score, goal: { metric: "content.scores." + dim, op: ">=", target: Math.min(5, score + 1) },
        instruction: g.retry_instruction || "Answer the same question again, focusing on " + pretty(dim) + "." });
    }
  }
  if (m.filler_count !== null && m.filler_count >= 3) {
    out.push({ kind: "delivery", area: "fillers", baseline: m.filler_count, goal: { metric: "filler_count", op: "<", target: 3 },
      instruction: "Pause silently where you'd say “um”. A one-second silence sounds like thinking; a filler sounds like hesitation." });
  }
  if (m.duration_s !== null && m.duration_s > 120) {
    out.push({ kind: "delivery", area: "length", baseline: m.duration_s, goal: { metric: "duration_s", op: "<", target: 90 },
      instruction: "Say the result in your first sentence, then give only the two or three details that prove it." });
  }
  if (m.speaking_rate_wpm !== null && (m.speaking_rate_wpm < 110 || m.speaking_rate_wpm > 170)) {
    out.push({ kind: "delivery", area: "pace", baseline: m.speaking_rate_wpm, goal: { metric: "speaking_rate_wpm", op: "between", target: [120, 160] },
      instruction: m.speaking_rate_wpm > 170 ? "You spoke quickly. Breathe at the end of each sentence and let the key numbers land."
        : "You spoke slowly. Know your first sentence before you start, and keep each point to one breath." });
  }
  if (m.long_pause_count !== null && m.long_pause_count >= 2) {
    out.push({ kind: "delivery", area: "pauses", baseline: m.long_pause_count, goal: { metric: "long_pause_count", op: "<=", target: 1 },
      instruction: "Sketch the answer in three beats before you start (situation, what you did, result) so you never lose the thread." });
  }
  if (m.lookaway.seconds >= LOOKAWAY_S) {
    out.push({ kind: "eye_contact", area: "eye contact", baseline: m.lookaway.seconds, goal: { metric: "lookaway_s", op: "<=", target: LOOKAWAY_S - 2 },
      instruction: "From " + fmt(m.lookaway.start, 0) + " to " + fmt(m.lookaway.end, 0) + " s you looked away for about " + Math.round(m.lookaway.seconds) +
        " s. Glancing away to think is fine; come back to the camera for your main point." });
  }
  const picked = out.slice(0, 2);
  if (g && g.recommended_follow_up) {
    picked.push({ kind: "content", area: "follow-up", optional: true, question: g.recommended_follow_up,
      instruction: "Interviewers often dig in with a question like this. Answer it as you would in the room." });
  }
  return picked;
}

// Whether api-service keeps this answer's full result for this browser, so POST /sessions/{id}/followups can pick from
// it: not the sample; saved to history with its result stored, or reopened from History (`saved`, the GET
// /sessions/{id} body, has its result; a stored result has no `history` of its own).
export function keptOnServer(r, saved) {
  if (!r || r.sample || !r.session_id) return false;
  if (saved) return !!saved.result;
  const h = r.history;
  return !!h && h.saved === true && h.result_stored !== false;
}
// POST /sessions/{id}/followups's answer as a list: {followups: [...]}, a list, or one item. Items with no
// instruction, goal or follow-up question are dropped.
export function serverFollowups(j) {
  const list = Array.isArray(j) ? j : j && typeof j === "object" ? ("followups" in j ? j.followups : [j]) : [];
  return (Array.isArray(list) ? list : []).filter((x) => x && typeof x === "object" &&
    (x.instruction || (x.goal && x.goal.metric) || followupOf(x)));
}

// One line per goal: before → now, and whether `metric op target` holds for the new answer.
export function goalCheck(goal, r) {
  if (!goal) return [];
  const metric = metricOf(goal, goal.area), now = metricValue(r, metric), op = OPS[goal.op];
  const before = goal.baseline !== null && goal.baseline !== undefined ? metric.f(goal.baseline) + " → " : "";
  return [{ text: metric.label[0].toUpperCase() + metric.label.slice(1) + ": " + before + (now === null ? "—" : metric.f(now)) + " (goal: " + goalText(goal, goal.area) + ")",
    met: now === null || !op ? null : op[1](now, goal.target), now, metric }];
}

export const METRIC_ALIASES = {
  wpm: "speaking_rate_wpm", fillers: "filler_count", duration: "duration_s", length_s: "duration_s",
  gaze_on_camera_ratio: "gaze_on_camera", gaze_on_camera_ratio_mean: "gaze_on_camera",
  long_pauses: "long_pause_count", lookaway_s: "lookaway", longest_lookaway_s: "lookaway",
};
export const METRIC_LABELS = {
  duration_s: ["length", (x) => fmt(x, 0) + " s"], speaking_rate_wpm: ["pace", (x) => fmt(x, 0) + " wpm"],
  filler_count: ["fillers", (x) => fmt(x, 0)], fillers_per_min: ["fillers per minute", (x) => fmt(x, 1)],
  long_pause_count: ["long pauses", (x) => fmt(x, 0)], pause_count: ["pauses", (x) => fmt(x, 0)],
  gaze_on_camera: ["eye contact", pct], lookaway: ["longest look-away", (x) => fmt(x, 0) + " s"],
  score_mean: ["content score", (x) => fmt(x, 1) + " / 5"],
};
export const OPS = {
  "<": ["under", (a, b) => a < b], lt: ["under", (a, b) => a < b],
  "<=": ["at most", (a, b) => a <= b], le: ["at most", (a, b) => a <= b], lte: ["at most", (a, b) => a <= b],
  ">": ["above", (a, b) => a > b], gt: ["above", (a, b) => a > b],
  ">=": ["at least", (a, b) => a >= b], ge: ["at least", (a, b) => a >= b], gte: ["at least", (a, b) => a >= b],
  "==": ["exactly", (a, b) => a === b], eq: ["exactly", (a, b) => a === b],
  between: ["between", (a, b) => Array.isArray(b) && a >= b[0] && a <= b[1]],
};
// Where a goal metric lives in a result: tracked measures, a rubric dimension, or the content score.
export function metricOf(goal, area) {
  const raw = String(goal.metric || "").replace(/^content\./, "");   // practice rounds send content.scores.<dim>
  const key = METRIC_ALIASES[raw] || raw;
  if (METRIC_LABELS[key]) return { key, label: METRIC_LABELS[key][0], f: METRIC_LABELS[key][1] };
  const dim = raw.replace(/^scores?[.:]/, "") === "score" || raw === "score" ? area : raw.replace(/^scores?[.:]/, "");
  return { key: "score:" + dim, label: pretty(dim), f: (x) => fmt(x, 0) + " / 5" };
}
export function metricValue(r, metric) {
  const m = measures(r);
  if (metric.key.startsWith("score:")) return num(m.scores[metric.key.slice(6)]);
  if (metric.key === "lookaway") return r.visual && (r.visual.windows || []).some((w) => w.face_visible) ? m.lookaway.seconds : null;
  if (metric.key === "pause_count") return num(((r.audio || {}).metrics || {}).pause_count);
  return num(m[metric.key]);
}
export function goalText(goal, area) {
  const metric = metricOf(goal, area), op = OPS[goal.op] || [String(goal.op), null];
  const target = Array.isArray(goal.target) ? metric.f(goal.target[0]) + "–" + metric.f(goal.target[1]) : metric.f(num(goal.target));
  return metric.label + " " + op[0] + " " + target;
}
// The three skills, each with one colour on every screen: content (what you said), speech (how you
// said it), eye (where you looked).
export function skillOf(kind) {
  const k = String(kind || "").toLowerCase();
  if (["content", "score", "follow-up"].some((s) => k.startsWith(s))) return "content";
  if (["eye", "gaze", "face", "lookaway", "presence"].some((s) => k.startsWith(s))) return "eye";
  if (["delivery", "speech", "filler", "speaking", "pause", "long_pause", "duration", "pace", "length"].some((s) => k.startsWith(s))) return "speech";
  return "";
}
export const KIND_LABELS = { content: "Content", delivery: "Delivery", eye_contact: "Eye contact", eye: "Eye contact", gaze: "Eye contact" };
export const TITLES = {
  filler_count: "Cut the filler words", fillers_per_min: "Cut the filler words", duration_s: "Get to the point faster",
  speaking_rate_wpm: "Find a steady pace", long_pause_count: "Smooth out the long pauses", pause_count: "Smooth out the pauses",
  lookaway: "Come back to the camera", gaze_on_camera: "Hold eye contact longer", score_mean: "Raise your content score",
};
export const STAR = ["Situation: one sentence of context", "Task: what you were responsible for", "Action: what you did, in the first person", "Result: what changed, with a number if you have one"];
export const TIPS = {
  filler_count: ["Know your first sentence before you start: most fillers come in the opening.", "At transitions (“so”, “and then”) pause instead of filling.", "Silence of a second sounds like thinking, not hesitating."],
  duration_s: ["Open with the outcome in one sentence.", "Keep only the two or three details that prove it.", "Finish with what changed, then stop."],
  speaking_rate_wpm: ["Breathe at the end of each sentence.", "Slow down on names and numbers; they set your pace.", "Aim for about two sentences every ten seconds."],
  long_pause_count: ["Sketch three beats first: situation, what you did, result.", "Lost the thread? Repeat the question's key word and carry on."],
  lookaway: ["Put a sticky note next to your camera as a target.", "Look away to think if you need to; come back for your main point.", "Keep notes right under the camera so reading doesn't pull your eyes down."],
  specificity: ["Name the tool, the number and the people involved.", "Swap “we improved it” for “latency fell from 800 ms to 200 ms”."],
  relevance: ["Repeat the question's key words in your first sentence.", "Pick the story that answers what they asked, not your favourite one."],
  individual_contribution: ["Say “I” for what you did yourself; save “we” for the team.", "Name one decision you made and why."],
  evidence: ["Back each claim with a result or a concrete example.", "One number beats three adjectives."],
  reflection: ["End with what you learned.", "Say what you'd do differently next time."],
  concision: ["Keep the background to one sentence.", "Stop after the result; don't start a second story."],
  structure: STAR,
};
TIPS.fillers_per_min = TIPS.filler_count; TIPS.pause_count = TIPS.long_pause_count; TIPS.gaze_on_camera = TIPS.lookaway;

// An item's follow-up question, the grader's text or api-service's {question_id: "", question_text}, trimmed; null
// without text.
function followupOf(item) {
  const raw = item && (item.question || item.follow_up_question);
  const text = String((raw && typeof raw === "object" ? raw.question_text : raw) || "").trim();
  return text ? { question_id: (raw && raw.question_id) || "", question_text: text } : null;
}

export function fromFollowup(item, r) {
  const goal = item.goal && item.goal.metric ? item.goal : null;
  const kind = String(item.kind || "");
  const fq = followupOf(item), q = fq || questionOf(r);
  const baseline = num(item.baseline) ?? (item.baseline && num(item.baseline.value));
  const metric = goal ? metricOf(goal, item.area) : null;
  const dim = metric && metric.key.startsWith("score:") ? metric.key.slice(6) : null;
  const tipKey = dim || (metric && metric.key) || "";
  return {
    item, metric, dim,
    kind: fq ? "Follow-up question" : KIND_LABELS[kind] || pretty(kind || "exercise"),
    title: fq ? "Answer the interviewer's follow-up" : dim ? "Strengthen " + pretty(dim) : (metric && TITLES[metric.key]) || "Work on " + pretty(item.area || kind),
    text: item.instruction || "",
    optional: !!item.optional || (!!fq && !goal),
    goalText: goal ? goalText(goal, item.area) + (baseline !== null && baseline !== goal.target ? " (now " + metric.f(baseline) + ")" : "") : "",
    goal: goal ? { metric: goal.metric, op: goal.op, target: goal.target, area: item.area, baseline } : null,
    tips: TIPS[tipKey] || (kind === "content" ? STAR : []),
    star: kind === "content" && !fq,
    question: q, followup: fq,
    cta: fq ? "Answer the follow-up" : q ? "Re-answer this question" : "Try it",
  };
}

export function verdict(better, a, b, key) {
  if (a === null || b === null) return { cls: "na", text: "—" };
  const d = b - a;
  const size = key === "gaze_on_camera" ? Math.round(Math.abs(d) * 100) + " pts"
    : fmt(Math.abs(d), key === "fillers_per_min" || key === "score_mean" ? 1 : 0);
  const text = (d > 0 ? "↑ " : d < 0 ? "↓ " : "") + size;
  if (!better || Math.abs(d) < 1e-9) return { cls: "", text: Math.abs(d) < 1e-9 ? "same" : text };
  let good;
  if (better === "target") good = Math.abs(b - 140) < Math.abs(a - 140);
  else good = better === "higher" ? d > 0 : d < 0;
  return { cls: good ? "better" : "worse", text: text + (good ? " better" : " worse") };
}

// Video quality flags from the visual service (src/visual/scripts/recompile.py, aggregate.py) → what it
// means and how to fix it next time. share = fraction of 2 s windows with the flag (null if unknown).
export const QUALITY_TIPS = {
  overexposed: ["Too bright", "Parts of your face are washed out. Move back from the light, or turn it down."],
  backlit: ["Bright light behind you", "The camera darkens your face to cope with a window or lamp behind you. Face the light, or close the blind."],
  underexposed: ["Too dark", "Your face is in shadow. Put a lamp or a window in front of you, not behind or above."],
  uneven_lighting: ["Light from one side", "Half your face is in shadow. Add light on the darker side, or face the window."],
  low_contrast: ["Flat, low-contrast picture", "Wipe the camera lens, and keep strong light from shining straight into it."],
  hazy: ["Hazy picture", "Light may be glaring into the lens. Wipe it and move the light out of the camera's view."],
  face_not_visible: ["Face not visible", "Keep your whole face in the frame, about an arm's length from the camera."],
  short_video: ["Very short video", "Answer for at least 20 seconds so there is enough to measure."],
};
const QUALITY_ORDER = Object.keys(QUALITY_TIPS);

export function qualityTips(videoFlags, windows) {
  const W = windows || [];
  const share = (f) => (W.length ? W.filter((w) => (w.quality_flags || []).includes(f)).length / W.length : null);
  return (videoFlags || [])
    .filter((f) => f !== "ok" && f !== "partial_window")
    .sort((a, b) => (QUALITY_ORDER.indexOf(a) + 1 || 99) - (QUALITY_ORDER.indexOf(b) + 1 || 99))
    .map((f) => {
      const [label, tip] = QUALITY_TIPS[f] || [pretty(f), ""];
      return { flag: f, label, tip, share: f === "short_video" ? null : share(f) };
    });
}

// Before recording: think time with the question on screen (skippable), then a 3-2-1 countdown, then record.
export const PREP = { think_s: 30, count_s: 3 };
export const THINK_CHOICES = [0, 15, 30, 60, 120];   // seconds; 0 = no think time, the 3-2-1 still runs
// The saved think time (localStorage `grc_think`): one of THINK_CHOICES, else the default. "1" was the old
// "on" checkbox, which meant 30 s.
export function thinkSeconds(saved) {
  const n = Number(saved);
  return saved !== null && saved !== undefined && saved !== "" && THINK_CHOICES.includes(n) ? n : PREP.think_s;
}
// elapsedS: seconds since "Start recording" was pressed (Skip moves the start back to the end of think time).
// Returns the phase and the whole seconds to show: think 0:30 → 0:01, then 3, 2, 1, then "go".
export function prepPhase(elapsedS, thinkS = PREP.think_s, countS = PREP.count_s) {
  const t = Math.max(0, num(elapsedS) ?? 0);
  if (t < thinkS) return { phase: "think", left: Math.ceil(thinkS - t) };
  if (t < thinkS + countS) return { phase: "count", left: Math.ceil(thinkS + countS - t) };
  return { phase: "go", left: 0 };
}

// Moments worth re-watching, for the optional video review on Results: look-aways and stretches with the face
// out of view (merged 2-second windows from the visual service), filler words and long pauses (audio).
// Sorted by time: [{kind: "away"|"noface"|"filler"|"pause", start, end, label}].
export function reviewMoments(r) {
  const out = [];
  const W = ((r && r.visual && r.visual.windows) || []).filter((w) => num(w.start) !== null && num(w.end) !== null);
  const kindOf = (w) => (!w.face_visible ? "noface" : num(w.gaze_on_camera_ratio) !== null && w.gaze_on_camera_ratio < 0.5 ? "away" : null);
  let run = null;
  const flush = () => {
    if (!run) return;
    const secs = run.end - run.start;      // a short last window can be under a second: never "about 0 s"
    out.push({ kind: run.kind, start: run.start, end: run.end,
      label: (run.kind === "away" ? "Looked away" : "Face out of view") + " for " + (secs < 1 ? "under 1 s" : "about " + Math.round(secs) + " s") });
    run = null;
  };
  W.forEach((w) => {
    const k = kindOf(w);
    if (run && (k !== run.kind || w.start > run.end + 0.01)) flush();
    if (!k) return;
    if (run) run.end = w.end; else run = { kind: k, start: w.start, end: w.end };
  });
  flush();
  const m = (r && r.audio && r.audio.metrics) || {};
  (m.filler_words || []).forEach((f) => {
    if (num(f.start) === null) return;
    const word = String(f.text || "").replace(/[^\p{L}' ]/gu, "").trim().toLowerCase() || "filler";
    out.push({ kind: "filler", start: f.start, end: num(f.end) ?? f.start, label: "Filler: “" + word + "”" });
  });
  (m.pauses || []).forEach((p) => {
    if (!p.long || num(p.start) === null) return;
    const d = num(p.duration) ?? (num(p.end) !== null ? p.end - p.start : null);
    out.push({ kind: "pause", start: p.start, end: num(p.end) ?? p.start, label: "Long pause" + (d !== null ? " (" + d.toFixed(1) + " s)" : "") });
  });
  return out.sort((a, b) => a.start - b.start || a.kind.localeCompare(b.kind));
}

// Pace over time: words per minute in 10-second stretches (every 5 s), from the transcript's word times.
// Measured from the first word to the last, so a silent start doesn't look slow. A short last stretch (< 6 s)
// is skipped; fewer than 2 stretches means there's nothing to chart. Same definition as the audio service's
// speaking_rate_wpm (src/audio/app/stages/s2_timing.py): with rate_mode "articulation" (its default) the pauses
// inside a stretch don't count as speaking time, with "speech" they do.
export const PACE = { win_s: 10, step_s: 5, min_s: 6, band: [120, 160], steady: 30, shift: 25 };
export function paceSeries(words, { pauses = [], mode = "speech" } = {}, P = PACE) {
  const W = (words || []).filter((w) => num(w.start) !== null);
  if (W.length < 2) return [];
  const t0 = W[0].start, t1 = Math.max(...W.map((w) => num(w.end) ?? w.start));
  const out = [];
  for (let s = t0; s < t1; s += P.step_s) {
    const e = Math.min(s + P.win_s, t1), len = e - s;
    if (len < P.min_s) break;
    const n = W.filter((w) => w.start >= s && w.start < e).length;
    const paused = mode === "articulation"
      ? (pauses || []).reduce((sum, p) => sum + Math.max(0, Math.min(e, num(p.end) ?? 0) - Math.max(s, num(p.start) ?? 0)), 0) : 0;
    const talk = len - paused;
    out.push({ start: s, end: e, t: (s + e) / 2, wpm: talk > 1 ? (n * 60) / talk : 0 });
    if (e >= t1) break;
  }
  return out.length >= 2 ? out : [];
}
// One sentence about the shape: steady, sped up, slowed down, or varied.
export function paceSummary(series, P = PACE) {
  if (!series.length) return "";
  const v = series.map((p) => p.wpm), lo = Math.round(Math.min(...v)), hi = Math.round(Math.max(...v));
  if (hi - lo < P.steady) return "Steady pace: " + lo + "–" + hi + " words per minute throughout.";
  const third = Math.max(1, Math.floor(series.length / 3));
  const a = mean(v.slice(0, third)), b = mean(v.slice(-third));
  if (b - a >= P.shift) return "You sped up: about " + Math.round(a) + " words per minute at the start, " + Math.round(b) + " by the end.";
  if (a - b >= P.shift) return "You slowed down: about " + Math.round(a) + " words per minute at the start, " + Math.round(b) + " by the end.";
  return "Your pace moved between " + lo + " and " + hi + " words per minute.";
}

// Hedging: phrases that make a claim sound unsure ("I think", "kind of", "maybe"). A word list, so it's shown
// as something to notice, not a score. "what kind of problem" (a noun use) doesn't count.
export const HEDGES = [
  "i'm not sure", "i don't know", "i feel like", "i think", "i guess", "i suppose", "kind of", "sort of",
  "maybe", "probably", "hopefully", "somewhat", "a little bit",
];
const NOUN_BEFORE = new Set(["what", "which", "that", "this", "the", "a", "an", "any", "some", "every", "one", "same", "my", "our", "their"]);
const norm = (w) => String(w || "").toLowerCase().replace(/[’‘]/g, "'").replace(/[^\p{L}' ]/gu, "").trim();
// words: [{word, start}] → [{phrase, start, end, i, n}] where i is the first word's index and n the phrase length.
export function findHedges(words) {
  const W = (words || []).map((w) => norm(w.word));
  const phrases = HEDGES.map((h) => h.split(" ")).sort((a, b) => b.length - a.length);
  const out = [];
  for (let i = 0; i < W.length; i++) {
    const p = phrases.find((ph) => ph.every((x, k) => W[i + k] === x));
    if (!p) continue;
    if ((p[0] === "kind" || p[0] === "sort") && NOUN_BEFORE.has(W[i - 1])) continue;
    out.push({ phrase: p.join(" "), start: num(words[i].start), end: num(words[i + p.length - 1].end), i, n: p.length });
    i += p.length - 1;
  }
  return out;
}
// "“I think” ×2, “kind of”" for the summary line.
export function hedgeCounts(found) {
  const c = new Map();
  found.forEach((h) => c.set(h.phrase, (c.get(h.phrase) || 0) + 1));
  return [...c.entries()].sort((a, b) => b[1] - a[1]).map(([phrase, n]) => ({ phrase, n }));
}

// "Next steps" with no exercise: say so only when there was something to judge. A muted mic or a face out of
// frame means nothing was measured, which is not the same as nothing to fix. Neither is a service that failed
// (the result's `unavailable` names it): that is ours, not the microphone's or the framing's.
export function noExercisesText(r) {
  const a = r && r.audio, W = (r && r.visual && r.visual.windows) || [];
  const heard = !!a && ((a.words || []).length > 0 || !!String(a.transcript || "").trim());
  const seen = W.some((w) => w && w.face_visible);
  const down = ((r && r.unavailable) || []).map((u) => u && u.service);
  const noAudio = down.includes("audio"), noVisual = down.includes("visual");
  const noGrading = down.includes("rag") || (r && r.grading && r.grading.reason) === "rag_unavailable";
  // a tracked answer graded before whose full result wasn't stored (saved_grade_result): no speech or face data
  // came back, and that is not a muted mic or an empty frame
  if (down.includes("storage")) return "This answer was graded earlier, and its speech and eye-contact details weren't kept, so there's nothing more to suggest. Retry it, or practice a new question.";
  if (noAudio && noVisual) return "Speech and eye-contact feedback were unavailable for this answer, so there's nothing to suggest. Please try again later.";
  if (noAudio) {
    return "Speech feedback was unavailable for this answer, so there's nothing to suggest about what you said. " +
      (seen ? "Nothing stands out in your eye contact. " : "We also couldn't see your face: face the camera with light in front of you. ") +
      "Try again later for speech feedback.";
  }
  if (noGrading) {                 // the content was never judged: only delivery can be "nothing stands out"
    return "Content grading was unavailable for this answer, so only delivery was checked. " +
      (!heard ? "We didn't hear any words: check your microphone. "
        : noVisual ? "Nothing stands out in how you said it; eye-contact feedback was unavailable too. "
        : seen ? "Nothing stands out in how you said it or in your eye contact. "
        : "Nothing stands out in how you said it. We couldn't see your face, so eye contact wasn't checked: face the camera with light in front of you. ") +
      "Try again later for content feedback.";
  }
  if (noVisual) {
    return (heard ? "Nothing stands out in what you said or how you said it. " : "We didn't hear any words: check your microphone. ") +
      "Eye-contact feedback was unavailable for this answer; try again later for it.";
  }
  if (!heard && !seen) return "We couldn't measure this answer: no speech was heard and no face was seen. Check your microphone and camera, then record again.";
  if (!heard) return "We didn't hear any words, so there's nothing to suggest yet. Check your microphone, then record again.";
  if (!seen) return "Nothing stands out in what you said or how you said it. We couldn't see your face, so eye contact wasn't checked: face the camera with light in front of you.";
  return "Nothing stands out to fix in this answer. Retry it to check it holds up, or practice a new question.";
}

/* ---------- reading api-service replies ---------- */

// The message in an error reply. FastAPI's `detail` is a string, an object ({message|error|reason}; the question
// service puts its text in `error` and a code in `reason`) or, for a validation error, a list of {loc, msg}.
export function errorDetail(body, status) {
  const d = body && body.detail;
  if (typeof d === "string" && d.trim()) return d;
  if (Array.isArray(d)) {
    const msgs = d.map((x) => {
      if (typeof x === "string") return x;
      if (!x || typeof x.msg !== "string") return "";
      const field = Array.isArray(x.loc) ? x.loc[x.loc.length - 1] : null;
      return typeof field === "string" && field !== "body" ? pretty(field) + ": " + x.msg : x.msg;
    }).filter(Boolean);
    if (msgs.length) return msgs.join("; ");
  }
  if (d && typeof d === "object") {
    for (const k of ["message", "error", "reason"]) if (typeof d[k] === "string" && d[k].trim()) return d[k];
  }
  if (body && typeof body.error === "string" && body.error.trim()) return body.error;
  return "The server rejected the request (" + status + ").";
}
// A server message as a sentence: the question service's ("Not enough matching questions") has no final period.
export const sentence = (s) => { const t = String(s || "").trim(); return !t || /[.!?…]$/.test(t) ? t : t + "."; };

// The question service's own 4xx, passed on by api-service as {detail: {message, rag: <status>}} (practice.rag);
// a top-level `rag` is accepted too.
export const fromRag = (body) =>
  !!(body && (body.rag || (body.detail && typeof body.detail === "object" && !Array.isArray(body.detail) && body.detail.rag)));
// api-service's 413 when the learner's practice memory is too large to load or save (main.py memory_too_large):
// {detail, reason: "memory_too_large"}, or the detail alone from an older api-service. Its text says to delete the
// memory in Settings, the only fix: a shorter video or another try gets the same 413. nginx's own 413 (a request
// body over its limit) has no detail.
const MEMORY_TOO_LARGE = /^Your practice memory has grown too large\b/;
export const memoryTooLarge = (status, body) => status === 413 && !!body &&
  (body.reason === "memory_too_large" || MEMORY_TOO_LARGE.test(errorDetail(body, status)));
// "Start a practice round" failed: try untracked POST /questions instead? Not for api-service's own 422s
// (blank, too long or invalid inputs: show them) or its practice memory too large (show how to fix it), but yes
// for the question service's 4xx (it says `rag`, e.g. no unused question left for this role), for a 403 (no
// cookie) and for outages.
export const fallsBackToQuestions = (status, body) => (status !== 422 && !memoryTooLarge(status, body)) || fromRag(body);
// POST /practice-rounds refused (409) because the practice memory was deleted while it ran (api-service practice.py
// mutate), here or in another tab. Unlike a stale revision it is never sent again (that would save the deleted résumé
// and JD anew), and Home doesn't send them to /questions instead: the user has just deleted them.
export function roundMemoryDeleted(status, body) {
  const d = body && body.detail;
  const text = typeof d === "string" ? d : d && typeof d.reason === "string" ? d.reason : "";
  return status === 409 && /deleted/i.test(text);
}
export const ROUND_MEMORY_DELETED_TEXT = "Your practice memory was deleted while this round was being set up, so the " +
  "round wasn't started and nothing was saved. Start it again if you want one.";
// The note above those untracked questions: the server's own reason when it gave one (a 403 says rounds need
// cookies, or with cookies on that the server couldn't set up this browser; the question service's says why it had
// no round), else that rounds are unavailable.
export function roundFallbackNote(status, body, cookieEnabled) {
  if (status === 403) return sentence(identityText(status, body, cookieEnabled)) + " " + UNTRACKED_TEXT;
  if (fromRag(body)) return sentence(errorDetail(body, status)) + " These questions aren't part of a round, and some may repeat ones you've answered.";
  return "Practice rounds are unavailable right now, so these answers won't count toward a round.";
}
const UNTRACKED_TEXT = "These questions aren't part of a round: your answers get feedback but don't count toward one.";
// A round answer analyzed but not counted toward its round (practice.memory_updated false): why, then "Record it
// again" where that can help. Not when the practice memory is too large to save: recording again fails the same
// way, and the server's text says to delete the memory in Settings.
export function notCountedText(practice, grading) {
  const e = practice && practice.error;
  const why = typeof e === "string" ? e : e && typeof e.reason === "string" ? e.reason : "";
  const head = "This answer didn't count toward your practice round";
  if (MEMORY_TOO_LARGE.test(why)) return head + ". " + sentence(why);
  return head + (why ? " (" + why + ")" : grading && grading.status !== "done" ? " because it wasn't graded" : "") +
    ". Record it again to count it.";
}
// "Get my follow-up question" answered 401/404 by api-service itself: the round is gone (memory deleted, maybe in
// another tab). The question service's 404 comes with `rag` and is not that: the round is still there, but the
// question its follow-up starts from has left the question bank, so every click gets it (FOLLOWUP_BANK_CHANGED_TEXT).
export const followupRoundGone = (status, body) => (status === 401 || status === 404) && !fromRag(body);
export const FOLLOWUP_BANK_CHANGED_TEXT = "This round's questions changed in the question bank, so we can't pick its " +
  "follow-up. Start a new round to get one.";
// A round's answered questions, {question_id: {session_id, mean}}: this browser's, with the server's record
// (GET /practice-rounds/{id} `answered`: the first valid answer to each question, which a retry can't change) winning
// for a question it lists. It may list an answer the page never saw come back (Cancel once sent, a 504, a reload).
// An older api-service sends no `answered`; then this browser's stays as it is.
export function mergeAnswered(local, server) {
  const out = { ...(local || {}) };
  if (!server || typeof server !== "object" || Array.isArray(server)) return out;
  for (const [qid, a] of Object.entries(server)) {
    if (!a || typeof a !== "object" || Array.isArray(a)) continue;
    out[qid] = { session_id: typeof a.session_id === "string" ? a.session_id : "", mean: num(a.mean) };
  }
  return out;
}

// Cookies off: every request is a new browser to api-service, so the calls of a round (or of a calibration:
// consent, then the clip) can't be tied together, and api-service keeps nothing for a request without its cookie.
// The page doesn't start them (nor send the résumé and job description to be kept), and says why.
export const ROUNDS_NEED_COOKIES_TEXT = "Practice rounds need cookies, and cookies are turned off in this browser, so your " +
  "résumé and job description aren't saved. " + UNTRACKED_TEXT + " Turn cookies on for this site to use practice rounds.";
export const CALIBRATION_NEEDS_COOKIES_TEXT = "The calibration needs cookies, and cookies are turned off in this browser. " +
  "Turn them on for this site, then start it again.";
// POST /sessions/{id}/calibration answers 409 "This calibration is still being measured…" while another upload of the
// same calibration runs on (an "Upload again" after a lost reply): sending the clip again later can help. Its other
// 409 (the session belongs to another browser) can't be fixed that way.
export const calibrationStillMeasured = (status, body) => status === 409 && /still being measured/i.test(errorDetail(body, status));
// Sending the same clip again can help: no answer, busy (429), a server error, or still being measured.
export const calibrationRetryable = (status, body) => !status || status === 429 || status >= 500 || calibrationStillMeasured(status, body);

// api-service's 429 when this instance already runs its share of analyses (main.py _room). Cloud Run may send the
// same request to another instance, or start one, so the page sends it again by itself (app.js busyRetry): up to
// BUSY_RETRIES times, Retry-After seconds apart. Not its other 429s: this browser's own 2 analyses, or a rate limit.
export const serverBusy = (status, body) => status === 429 && /^The server is busy analyzing other answers\b/.test(errorDetail(body, status));
export const BUSY_RETRIES = 3;
// The wait before the next try: the reply's Retry-After in seconds (10 without one, or for a date), from 2 to 30.
export function busyWaitSeconds(header) {
  const s = String(header ?? "").trim() ? Number(header) : NaN;
  return Number.isFinite(s) ? Math.min(30, Math.max(2, Math.round(s))) : 10;
}
export const busyWaitText = (s) => "Server busy, trying again in " + s + " s…";
// The Advanced Session ID: api-service refuses one from a browser without its cookie (403), and only after the whole
// video has arrived, so with cookies off it is refused here, before anything is uploaded.
export const SESSION_ID_NEEDS_COOKIES_TEXT = "A Session ID needs cookies, and cookies are turned off in this browser. " +
  "Clear the Session ID under Advanced to analyze this answer without one, or turn cookies on for this site.";
// A practice-round answer's own id (api-service main.PRACTICE_ID): /analyze refuses it as a typed Session ID (422),
// again only after the whole upload. Results shows it, so it is easy to copy.
export const PRACTICE_SESSION_ID = /^p[a-f0-9]{24}_[A-Za-z0-9_-]{1,32}$/;
export const SESSION_ID_RESERVED_TEXT = "That Session ID has the form of a practice-round answer's ID (p…_…), which is " +
  "reserved for rounds. Clear it under Advanced or choose another.";
// Why a typed Session ID can't be sent, or "" when it can (or none was typed).
export function sessionIdProblem(sid, cookieEnabled) {
  if (!sid) return "";
  if (cookieEnabled === false) return SESSION_ID_NEEDS_COOKIES_TEXT;
  if (PRACTICE_SESSION_ID.test(sid)) return SESSION_ID_RESERVED_TEXT;
  return /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(sid) ? ""
    : "Session ID must start with a letter or digit and use only letters, digits, - and _ (max 64).";
}

// A 403 from api-service's identity.require ("Cookies are off in this browser, so … can't be kept. …"): the request
// came without its cookie. With cookies on, the server never set one up for this tab (the start-up GET /me failed,
// or this site's cookies were cleared), so app.js asks GET /me again and repeats the request once.
export const noIdentity = (status, body) => status === 403 && /^Cookies are off in this browser\b/.test(errorDetail(body, status));
const RELOAD_TEXT = "Reload the page and try again. If this keeps happening, check that cookies aren't blocked for this site.";
// An error reply's message, but never "Cookies are off" when they're on: then the server couldn't set up this browser.
export function identityText(status, body, cookieEnabled) {
  const detail = errorDetail(body, status);
  if (cookieEnabled === false || !noIdentity(status, body)) return detail;
  const what = (detail.match(/^Cookies are off in this browser, so (.+?) can['’]t be kept/) || [])[1];
  return "The server couldn't set up this browser" + (what ? ", so " + what + " can't be kept" : "") + ". " + RELOAD_TEXT;
}

// Why an answer isn't in the history (the result's `history`), or "" when it is or there's nothing to say.
// "no_cookie": the request came without api-service's cookie, so nothing was kept. "graded_earlier": a round answer
// graded before whose full result wasn't stored (api-service saved_grade_result): only its grade came back.
// Saved with `result_stored: false`: its row is in the history, but its result.json couldn't be written.
export const GRADED_EARLIER_TEXT = "This answer was graded earlier; only its saved grade is shown (the full feedback wasn't kept).";
export const RESULT_NOT_STORED_TEXT = "This answer is in your history, but its full feedback couldn't be stored, so only " +
  "its scores will be there. Download the JSON to keep it.";
export function historyNote(h, cookieEnabled) {
  if (h && h.saved !== false && h.result_stored === false) return RESULT_NOT_STORED_TEXT;
  if (!h || h.saved !== false) return "";
  if (h.reason === "graded_earlier") return GRADED_EARLIER_TEXT;
  if (h.reason === "no_cookie" && cookieEnabled !== false) {
    return "This answer wasn't saved to your history: the server couldn't set up this browser, so no cookie came with it. " +
      "Download the JSON to keep this one, and reload the page so your next answers are kept. If this keeps happening, " +
      "check that cookies aren't blocked for this site.";
  }
  if (h.reason === "no_cookie") {
    return "This answer wasn't saved to your history: history needs cookies, and this browser didn't send one (cookies are " +
      "off or blocked for this site). Turn cookies on for this site to keep your answers. Download the JSON to keep this one.";
  }
  if (h.reason === "history_unavailable") return "This answer wasn't saved to your history (history storage is unavailable). Download the JSON to keep it.";
  // Its Session ID's folder was emptied by "Delete my history" while it ran, and another browser took the ID.
  // app.js onResult has already cleared the Session ID field.
  if (h.reason === "session_id_taken") {
    return "This answer wasn't saved to your history: its Session ID is now used by another browser. " +
      "Download the JSON to keep it. The page cleared that Session ID under Advanced, so your next answer gets a new one.";
  }
  return "";
}

// What "Delete my history" did. DELETE /sessions answers {deleted, not_deleted?}: not_deleted answers couldn't
// be deleted now (their stored results are still there, so they stay listed), and pressing the button again retries them.
export function forgetText(j) {
  const n = num(j && j.deleted) || 0, left = num(j && j.not_deleted) || 0;
  const answers = (k) => k + " saved answer" + (k === 1 ? "" : "s");
  if (left > 0) {
    return (n ? "Deleted " + answers(n) + ", but " + left : answers(left)) + " couldn't be deleted right now. " +
      "Press “Delete my history” again to delete " + (left === 1 ? "it" : "them") + ".";
  }
  return n ? "Deleted " + answers(n) + "." : "There was nothing to delete.";
}

// api-service limits the résumé and the job description to 18,000 characters each (Python counts code points).
export const PROFILE_MAX_CHARS = 18000;
export function profileTooLong(jd, cv) {
  const over = [["job description", jd], ["résumé", cv]]
    .map(([name, text]) => [name, [...String(text || "")].length]).filter(([, n]) => n > PROFILE_MAX_CHARS);
  if (!over.length) return "";
  return over.map(([name, n]) => "The " + name + " is " + n.toLocaleString("en-US") + " characters").join("; ") +
    ". The limit is " + PROFILE_MAX_CHARS.toLocaleString("en-US") + " each: cut what isn't about the role (benefits, legal text) and try again.";
}

// The header pill from GET /health. services: "ok" | "mock" | "busy" | "starting" | "down" | "HTTP nnn". "starting"
// is a scaled-to-zero service waking up, not an outage; "busy" means the server is analyzing an answer right now and
// doesn't interrupt the services to ask (it is working, so it counts as ok).
export function healthSummary(j) {
  const down = [], starting = [];
  Object.entries((j && j.services) || {}).forEach(([k, v]) => {
    if (v === "ok" || v === "mock" || v === "busy") return;
    (v === "starting" ? starting : down).push(k);
  });
  if (j && j.history === "down") down.push("history");
  const parts = [];
  if (down.length) parts.push(down.join(", ") + " down");
  if (starting.length) parts.push(starting.join(", ") + " starting");
  return { down: down.length > 0, starting: starting.length > 0,
    text: parts.length ? "API · " + parts.join(" · ") : "API · ok" + (j && j.mock ? " · mock" : "") };
}

/* ---------- sending a video: POST /uploads, PUT to storage, POST /analyze ---------- */
// Cloud Run refuses request bodies over 32 MiB, so a video goes straight to storage when the server offers it.
// Without that, only a file this small may be sent to /analyze itself (room left for the form fields).
export const MULTIPART_MAX_BYTES = 30 * 1024 * 1024;
const VIDEO_TYPES = { ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm", ".mkv": "video/x-matroska", ".avi": "video/x-msvideo" };
export function videoType(name, type) {
  if (type) return type;
  const ext = (String(name || "").match(/\.[^.]+$/) || [""])[0].toLowerCase();
  return VIDEO_TYPES[ext] || "application/octet-stream";
}
// What to do after POST /uploads (stage "ticket") or the PUT to storage (stage "put") answered `status`
// (0 = no answer): "direct" = go on with the direct upload, "multipart" = send the file to /analyze instead,
// "fail" = the server refused this file (show why; trying again won't help), "retry" = stop here and show why
// (uploadErrorText), with "Try the upload again" when that can help: a file too big for /analyze itself, or a busy
// server (429), whose /analyze would refuse the whole video the same way, only after receiving all of it.
// With cookies off (`cookieEnabled` false), a server that offers a direct upload (a ticket, or the 403 it gives
// without the cookie) means "needs_cookies": the next /analyze couldn't find the upload (uploadRoute).
export function uploadStep(stage, status, size, body, cookieEnabled) {
  const ok = status >= 200 && status < 300;
  const fallback = size <= MULTIPART_MAX_BYTES ? "multipart" : "retry";
  if (stage === "put") return ok ? "direct" : fallback;
  if (cookieEnabled === false && (ok || noIdentity(status, body))) return "needs_cookies";
  if (ok) return body && body.upload_id && body.url ? "direct" : fallback;
  if (status === 404) return "multipart";            // no direct upload here (local compose): as before
  if (status === 413 || status === 422) return "fail"; // too large, or not a video type the server takes
  if (status === 429) return "retry";                 // busy: wait, for any size
  return fallback;                                    // no answer, 5xx, anything else
}
// The message when POST /uploads (stage "ticket") or the PUT to storage (stage "put") didn't lead to an upload.
// "Check your connection" only when nothing came back (status 0); otherwise the server's own reason (a 429 says
// to wait, a 503 that direct upload is down).
export const TOO_LARGE_TEXT = "That video is too large for the server. Record a shorter answer, or trim or compress the video.";
export function uploadErrorText(stage, status, body) {
  const only = " (Videos over 30 MB can only be sent this way.)";
  if (!status) return (stage === "put" ? "The upload didn't finish." : "Couldn't start the upload.") + " Check your connection, then try again." + only;
  if (stage === "put") return "The upload didn't finish. " + errorDetail(body, status) + " Try the upload again." + only;
  if (status >= 200 && status < 300) return "The server didn't offer an upload address. Try the upload again." + only;
  if (status === 413 && !(body && body.detail)) return TOO_LARGE_TEXT;
  return errorDetail(body, status);
}

// Without cookies every request is a new browser to api-service, so /analyze can't find a direct upload made by
// the call before it. Then a small enough file goes to /analyze itself; a bigger one still asks POST /uploads,
// whose 404 says there is no direct upload here (local compose, where /analyze takes any size), and any sign of
// one is refused with NEEDS_COOKIES_TEXT (uploadStep): "ticket" = POST /uploads first, "multipart" = skip it.
export function uploadRoute(size, cookieEnabled) {
  return cookieEnabled === false && size <= MULTIPART_MAX_BYTES ? "multipart" : "ticket";
}
export const NEEDS_COOKIES_TEXT = "Videos over 30 MB need cookies, and cookies are turned off in this browser. " +
  "Turn them on for this site, or send a shorter or compressed video.";
// POST /analyze with an upload_id answered that the upload wasn't found (cookies blocked between the calls, or it
// expired): api-service says so with a 422, its only answer for a lost upload.
export const uploadNotFound = (status, body) => status === 422 && /upload wasn['’]t found/i.test(errorDetail(body, status));
// Then a file small enough for /analyze itself is sent once more, as multipart; a bigger one gets "Try the upload
// again" (analysisFailure), which uploads it anew, once: lost again, it gets this instead.
export const uploadLost = (status, body, size) => size <= MULTIPART_MAX_BYTES && uploadNotFound(status, body);
export const UPLOAD_LOST_AGAIN_TEXT = "The server lost this upload again, so sending it once more won't help. Reload the " +
  "page and try again, or send a shorter or compressed video (30 MB or less).";
// POST /analyze refuses an upload_id it has analyzed before (409 "That upload was already analyzed."). That is not
// a Session ID or attempt_id clash, and sending the same upload again can't help: its message, no retry.
export const uploadAlreadyAnalyzed = (status, body) => status === 409 && /upload was already analyzed/i.test(errorDetail(body, status));

// The answer couldn't be analyzed ({status, body, stage, direct, sent} from app.js runAnalysis): the message, and whether
// "Try the upload again" can help: no answer, busy (429), a server error, a round answer's 409, or a direct upload
// /analyze couldn't find (any size; `lostAgain`: it was lost on the try before too, so not again). Any other 4xx,
// such as the 422 for a video over 10 minutes or a 403 for no cookie, is the server refusing this video: its
// message, and no retry. Except: /analyze refused for want of the cookie with cookies on, and the GET /me asked after
// it answered (`identified`), so the same answer can go again with the cookie (IDENTITY_RETRY_TEXT).
// api-service's only 502 from /analyze (both services failed) carries a string detail; any other 502 is nginx or the
// platform not getting an answer from api-service.
// A 504 from /analyze (nginx stopped waiting), or no answer once the request was sent whole (`sent`): api-service
// keeps going and saves the answer, so sending it again at once would analyze it twice. ANALYSIS_MAY_FINISH_TEXT, no retry.
// analysisMayFinish is that test, also true for Cancel once /analyze was sent whole (an aborted request answers status
// 0): the answer may be saved under its typed Session ID, so app.js clears it (sidUsed).
export const analysisMayFinish = ({ status, stage, sent }) => stage === "analyze" && (status === 504 || (!status && !!sent));
export const IDENTITY_RETRY_TEXT = "The server couldn't set up this browser for this answer. Try again.";
export const ANALYSIS_MAY_FINISH_TEXT = "The page stopped waiting for the analysis, but it may still finish and be saved " +
  "to your history. Check Progress in a few minutes before you send this answer again.";
export function analysisFailure({ status, body, stage, direct, sent }, { practiceId = "", sid = "", cookieEnabled, lostAgain = false, identified = false } = {}) {
  const detail = identityText(status, body, cookieEnabled);
  const analyzed = stage === "analyze" && uploadAlreadyAnalyzed(status, body);
  const lost = stage === "analyze" && !!direct && uploadNotFound(status, body), again = lost && lostAgain;
  const bothFailed = status === 502 && !!body && typeof body.detail === "string" && !!body.detail.trim();
  const reidentified = stage === "analyze" && !!identified && cookieEnabled !== false && noIdentity(status, body);
  const mayFinish = analysisMayFinish({ status, stage, sent });
  const msg = stage === "cookies" ? NEEDS_COOKIES_TEXT
    : mayFinish ? ANALYSIS_MAY_FINISH_TEXT
    : again ? UPLOAD_LOST_AGAIN_TEXT
    : reidentified ? IDENTITY_RETRY_TEXT
    : noIdentity(status, body) ? detail
    : stage === "ticket" || stage === "put" ? uploadErrorText(stage, status, body)
    : !status ? "Couldn't reach the server. Check that the app is running, then try again."
    : bothFailed ? "Both speech and face analysis failed for this video (" + detail + "). Try again in a moment."
    : status === 502 ? "The analysis server couldn't be reached (502). Try again in a moment."
    : status === 413 && !(body && body.detail) ? TOO_LARGE_TEXT   // nginx's body limit; else the server's (memory too large)
    : status === 409 && sid && !practiceId && !analyzed ? detail + " Clear the Session ID under Advanced, or choose another."
    : detail;
  const canRetry = stage === "cookies" || analyzed || again || mayFinish ? false
    : reidentified ? true
    : stage === "ticket" ? !status || status === 429 || status >= 500 || (status >= 200 && status < 300)
    : stage === "put" || !status || status === 429 || status >= 500
      || (!!practiceId && status === 409) || lost;
  return { msg, canRetry };
}

// Speech and face analysis each give up after 900 s (api-service's call to them, and their own Cloud Run limit); nginx
// waits 1900 s for /analyze, room for grading after them. Measured on Cloud Run, speech and face analysis
// take about half to two thirds of the video's length (docs/evidence/ms3: a 130 s answer took 65 s and 82 s), so
// 10 minutes leaves room for grading and a cold start. A longer video is refused here before it is uploaded; when
// the browser can't read the length, the speech and face services measure it and POST /analyze answers 422.
export const MAX_VIDEO_S = 600;
export function videoTooLong(seconds) {
  const s = num(seconds);
  if (s === null || Math.floor(s) <= MAX_VIDEO_S) return "";
  return "This video is " + clock(s) + " long, and the limit is " + MAX_VIDEO_S / 60 + " minutes. Trim it or record a shorter answer.";
}
// In-page recording stops on its own at limitS (app.js MAX_REC_S, below MAX_VIDEO_S): say why.
export const recordingStoppedText = (limitS) =>
  "Recording stopped at the " + (limitS % 60 ? clock(limitS) : limitS / 60 + "-minute") + " limit. Your answer up to then is kept.";
// The live eye-contact share kept for the "Live estimate" when a recording stops, from one live-gaze.js update:
// only while recording, and none once the hints give up ("unavailable"): a share from the frames before that
// covers part of the answer only, and the notice that they stopped stays on screen instead.
export const recordingShare = (u, recording) => (recording && u && u.status !== "unavailable" ? num(u.share) : null);
// Why the live hints are off, from live-gaze.js's "unavailable" reason: "load" = the model couldn't be fetched
// (offline, blocked CDN), "frames" = it loaded (so the page is online) but every frame failed (no WebGL, lost GPU).
export function liveHintsOffText(reason) {
  return reason === "frames"
    ? "The live hints stopped: this browser couldn't keep running them (its graphics support may be off). Recording works as usual."
    : "The live hints couldn't run in this browser (they need an internet connection). Recording works as usual.";
}

/* ---------- withdrawal codes (localStorage grc_withdraw_codes, a JSON array, oldest first) ---------- */
// A consented calibration returns a withdrawal code: the 64-hex pseudonym its consent is filed under. Pages from
// before the cookie kept one code (localStorage grc_withdraw_code) and a new one overwrote it, so calibrations
// filed under an older pseudonym are reachable only by their code: keep every code this browser was given.
export function withdrawCode(x) {
  const c = typeof x === "string" ? x.trim().toLowerCase() : "";
  return /^[0-9a-f]{64}$/.test(c) ? c : "";
}
// The saved list: valid codes only, each once.
export function parseWithdrawCodes(saved) {
  let xs = [];
  try { xs = JSON.parse(saved || "[]"); } catch { /* not JSON: nothing usable */ }
  return [...new Set((Array.isArray(xs) ? xs : []).map(withdrawCode).filter(Boolean))];
}
// A new code goes last (the newest, shown in Settings), also when it was already there.
export function addWithdrawCode(codes, code) {
  const c = withdrawCode(code);
  return c ? [...codes.filter((x) => x !== c), c] : codes.slice();
}
// The list with the old single code (grc_withdraw_code) in front, as the oldest, unless it's already there.
export function withdrawCodesFrom(saved, legacy) {
  const codes = parseWithdrawCodes(saved), old = withdrawCode(legacy);
  return old && !codes.includes(old) ? [old, ...codes] : codes;
}
// The result of POST /consent/withdraw over all calls: n withdrawn so far, and the error that stopped it, if any.
export function withdrawnText(n, error = "") {
  const cals = n + " calibration" + (n === 1 ? "" : "s");
  if (error) return "Couldn't withdraw: " + error + (n ? " Consent was already withdrawn and measurements deleted for " + cals + "." : "");
  return n ? "Done: consent withdrawn and measurements deleted for " + cals + "." : "Nothing to withdraw: no calibrations with consent were found.";
}

// Which question an answer is for. A practice answer's attempt_id must change with the question (the server
// refuses one attempt_id for two different answers) but stay the same on "Try the upload again".
export const questionKey = (q) => (q ? [q.practice_id || "", q.question_id || "", q.question_text || ""].join("\u0001") : "");
// Whether exercise `b`, about to open, is `a`, the one open on the Follow-up page: the same kind (drill, round
// follow-up), answer it retries, exercise (its goal, not the "now" it started from) and question. Then Results'
// "Retry this question", Next steps card or "Try again" goes back to `a` with its take (app.js openExercise).
export function sameExercise(a, b) {
  const key = (r) => {
    const x = r.exercise || {}, g = x.goal;
    return JSON.stringify([r.drill || "", !!r.round, r.parent || "", x.kind || "", x.title || "",
      g ? [g.metric, g.op, g.target] : null, questionKey(r.question)]);
  };
  return key(a) === key(b);
}

// "Keep going" on an exercise: a new question each try, so the goal is practised rather than one answer memorised.
// Common behavioral questions, used when Home has no list left and there is no follow-up to ask.
export const QUESTION_BANK = [
  "Tell me about a time you worked with a difficult team member.",
  "Describe a project that fell short of expectations. What did you do?",
  "Tell me about a time you handled a tight deadline.",
  "How did you deliver difficult feedback to a coworker?",
  "Tell me about a time you disagreed with your manager.",
  "Describe a time you took the lead without being asked.",
  "Tell me about a mistake you made and what you learned from it.",
  "Describe a time you had to learn something new quickly.",
  "Tell me about a time you had to persuade someone to see things your way.",
  "Describe a decision you made with incomplete information.",
  "Tell me about a time you juggled several priorities at once.",
  "Describe a time you went beyond what your role asked for.",
].map((question_text) => ({ question_id: "", question_text }));
// One question from `pool` whose text isn't in `seen`, chosen at random (`rand` is Math.random's shape); null if none.
export function pickFresh(pool, seen, rand = Math.random) {
  const left = (pool || []).filter((q) => q && q.question_text && !seen.has(q.question_text));
  if (!left.length) return null;
  return left[Math.min(left.length - 1, Math.floor(rand() * left.length))];
}

// "Notes on your answer", the summary at the top of Results: one thing to keep, a short note per skill, and one
// line from the answer worth saying again. Every part may be missing (no grade, no speech, no face).
const FILLER_RE = /\b(um+|uh+|erm|like|you know|kind of|sort of|basically|actually)\b/gi;
const cap = (x) => x.charAt(0).toUpperCase() + x.slice(1);
export function answerNotes(r) {
  const g = graded(r), m = measures(r);
  const rubric = (r.evaluation && r.evaluation.rubric) || {};
  const evidence = (g && g.evidence) || [];
  const evFor = (k) => evidence.find((e) => e && e.dimension === k && (e.explanation || e.quote));
  const rows = [];
  let keep = null;
  if (g) {
    const entries = Object.entries(g.scores).filter(([, v]) => num(v) !== null);
    entries.forEach(([k, v]) => {
      const ev = evFor(k);
      rows.push({ key: k, name: cap(pretty(k)), note: (ev && ev.explanation) || rubric[k] || "", value: v + " / 5",
        weak: k === g.highest_priority_weakness });
    });
    const best = entries.slice().sort((a, b) => b[1] - a[1])[0];
    if (best && best[1] >= 3) keep = { title: cap(pretty(best[0])) + " was your strongest part.", text: (g.strengths || [])[0] || "" };
    else if ((g.strengths || []).length) keep = { title: "Something to keep.", text: g.strengths[0] };
  }
  const wpm = m.speaking_rate_wpm, fpm = m.fillers_per_min, eye = m.gaze_on_camera;
  if (wpm !== null) {
    const easy = wpm >= PACE.band[0] && wpm <= PACE.band[1];
    rows.push({ key: "pace", name: "Pace", note: easy ? "Easy to follow." : wpm < PACE.band[0] ? "A little slow: try fewer pauses mid-sentence." : "Quick: slow down at the key points.",
      value: fmt(wpm, 0) + " wpm", weak: false });
    if (!keep && easy) keep = { title: "Your pace was easy to follow.", text: fmt(wpm, 0) + " words per minute, inside the " + PACE.band[0] + "–" + PACE.band[1] + " range listeners find comfortable." };
  }
  if (m.filler_count !== null) {
    rows.push({ key: "fillers", name: "Filler words", note: fpm !== null && fpm > 4 ? "Pause instead of filling the silence." : "Few fillers. Nice.",
      value: String(m.filler_count) + (fpm !== null ? " · " + fmt(fpm, 1) + "/min" : ""), weak: false });
  }
  if (eye !== null) {
    rows.push({ key: "eye", name: "Eye contact", note: eye >= 0.7 ? "You kept coming back to the camera." : "Look at the camera when you make your main point.",
      value: pct(eye), weak: false });
    if (!keep && eye >= 0.7) keep = { title: "You held eye contact.", text: pct(eye) + " of the time your face was visible, you were looking at the camera." };
  }
  // In the margin: the grader's quote for the weakest skill, else the sentence with the most fillers
  let margin = null;
  const weakEv = g && evFor(g.highest_priority_weakness);
  if (weakEv && weakEv.quote) margin = { quote: weakEv.quote, tip: "Try the same thought in one sentence." };
  else {
    const text = String((r.audio && r.audio.transcript) || "");
    const best = text.split(/(?<=[.!?])\s+/).map((s) => ({ s: s.trim(), n: (s.match(FILLER_RE) || []).length }))
      .sort((a, b) => b.n - a.n)[0];
    if (best && best.n >= 2) margin = { quote: best.s, tip: "Try the same thought without the fillers." };
  }
  return { keep, rows, margin, score: m.score_mean };
}
