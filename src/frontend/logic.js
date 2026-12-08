// Pure logic behind the page: no DOM, no network. app.js imports it; tests/logic.test.js tests it.
// What it covers: reading an /analyze result (measures, grading, look-aways), choosing exercises,
// turning POST /sessions/{id}/followups items into cards, and checking a goal against a new answer.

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

export function questionOf(r) {
  const q = r.question || {};
  return q.question_text || q.question_id ? { question_id: q.question_id || "", question_text: q.question_text || "" } : null;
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

// The page's own picks, in the same shape as POST /sessions/{id}/followups items, so one renderer
// serves both: one measurable goal per exercise, weakest area first, at most two (plus a follow-up question).
export function localFollowups(r) {
  const g = graded(r), m = measures(r), out = [];
  if (g) {
    const dim = g.highest_priority_weakness || Object.entries(g.scores).sort((a, b) => a[1] - b[1])[0]?.[0];
    const score = dim ? num(g.scores[dim]) : null;
    if (dim && score !== null && score < 5) {
      out.push({ kind: "content", area: dim, baseline: score, goal: { metric: dim, op: ">", target: score },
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

export function fromFollowup(item, r) {
  const goal = item.goal && item.goal.metric ? item.goal : null;
  const kind = String(item.kind || "");
  let q = questionOf(r);
  const fq = item.question || item.follow_up_question;
  if (typeof fq === "string" && fq.trim()) q = { question_id: "", question_text: fq.trim() };
  else if (fq && fq.question_text) q = { question_id: fq.question_id || "", question_text: fq.question_text };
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
    question: q, followup: fq ? q : null,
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
    const secs = Math.round(run.end - run.start);
    out.push({ kind: run.kind, start: run.start, end: run.end,
      label: (run.kind === "away" ? "Looked away" : "Face out of view") + " for about " + secs + " s" });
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
