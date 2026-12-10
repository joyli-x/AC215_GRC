// InterviewLens page: Home → Record → Results (with next steps) → Follow-up (retry) → Progress.
// Talks only to api-service, through nginx at /api (see nginx.conf and docs/DESIGN.md §6).
import {
  num, mean, median, fmt, pct, pretty, qualityTips, prepPhase, thinkSeconds, reviewMoments,
  PACE, paceSeries, paceSummary, findHedges, hedgeCounts,
  clock, when, questionOf, NOT_GRADED, notGradedReason, graded,
  measures, localFollowups, goalCheck, goalText, STAR, fromFollowup,
  verdict, metricOf, skillOf,
} from "./logic.js";
import { TRACKS, drillById, nextDrill, drillExercise, drillForMetric } from "./drills.js";
import { STEPS, analysisProgress, WAIT_TIPS } from "./progress.js";
import { startLiveGaze } from "./live-gaze.js";

const $ = (id) => document.getElementById(id);
const API = (document.querySelector('meta[name="api-base"]')?.content ?? "/api").replace(/\/$/, "");
const api = (path) => API + path;
const EXT = [".mp4", ".mov", ".webm", ".mkv", ".avi"];
const MAX_MB = 500;
const MAX_REC_S = 180;
const REDUCED_MOTION = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

let file = null, fileSource = "", xhr = null, attemptId = "";
let prep = null;              // {t0, thinkS, timer} during think time / countdown before recording
let fileSeconds = null;        // the answer's length when known: sizes the progress estimates
let question = null;           // {question_id, question_text, company_context?} or null: what /analyze sends
let picked = null;             // the question chosen on the Practice page (a retry borrows `question`)
let retry = null;              // {parent, question, exercise, when} while preparing a retry
let lastResult = null, resultGoal = null, resultExercise = null;
const answeredTexts = new Set(); // questions answered in this tab: "Try a different question" skips them
let homeQs = [];                 // questions shown on Home or fetched for "Try a different question"
let current = "practice", previous = "practice";   // for the Back buttons on Progress and Settings
let resultsFrom = "practice";                       // where Results' Back button goes

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = text;
  return e;
}

/* ---------- browser id (no account; only its salted hash is stored) ---------- */
function clientId() {
  try {
    let id = localStorage.getItem("grc_client_id");
    if (!id) { id = crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2) + Date.now(); localStorage.setItem("grc_client_id", id); }
    return id;
  } catch { return "no-storage-" + Date.now(); }
}
const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode: keep it on screen only */ } },
};
$("client-id-short").textContent = clientId().slice(0, 8) + "…";

async function request(path, opts = {}) {
  const headers = { "X-Client-ID": clientId(), ...(opts.headers || {}) };
  let r;
  try { r = await fetch(api(path), { ...opts, headers }); }
  catch { throw new Error("Couldn't reach the server. Check that the app is running and try again."); }
  let body = null;
  try { body = await r.json(); } catch { /* empty or not JSON */ }
  if (!r.ok) {
    const e = new Error(detailText(body, r.status));
    e.status = r.status;
    throw e;
  }
  return body;
}
function detailText(body, status) {
  if (body && typeof body.detail === "string") return body.detail;
  if (body && typeof body.error === "string") return body.error;
  return "The server rejected the request (" + status + ").";
}

/* ---------- views ---------- */
function show(name) {
  if (["practice", "record", "drills"].includes(name) && retry) setRetry(null);   // a retry lives on its own page
  if (name === "record" || name === "retry") $(name + "-kit-slot").append($("answer-kit"));
  if (name === "practice") showContinue();
  if (name !== current && name !== "processing") { previous = current; current = name; }
  for (const s of document.querySelectorAll("main > section")) s.hidden = s.id !== "view-" + name;
  const retryTab = retry && retry.drill ? "drills" : "results";
  const tab = name === "processing" ? (retry ? retryTab : "practice") : name === "retry" ? retryTab
    : name === "record" ? "practice" : name;
  for (const b of document.querySelectorAll("nav button")) {
    if (b.dataset.view === tab) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  }
  if (!["record", "retry", "processing"].includes(name) && !isRecording()) cameraOff();
  if (name !== "results") $("rv-video").pause();
  if (name === "progress") loadProgress();
  if (name === "drills") renderDrills();
  if (name === "settings") showCode();
  window.scrollTo({ top: 0 });
}
document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => show(b.dataset.view)));
// Back on Progress and Settings: wherever you were before (never a half-finished upload).
const backTo = () => previous === "retry" ? (lastResult ? "results" : "practice")
  : ["processing", current].includes(previous) ? "practice" : previous;
$("progress-back").addEventListener("click", () => show(backTo()));
$("settings-back").addEventListener("click", () => show(backTo()));
$("drills-back").addEventListener("click", () => show(backTo()));

/* ---------- API health pill ---------- */
async function pollHealth() {
  const pill = $("pill");
  try {
    const r = await fetch(api("/health"));
    const j = await r.json();
    const down = Object.entries(j.services || {}).filter(([, v]) => v !== "ok" && v !== "mock").map(([k]) => k);
    if (j.history === "down") down.push("history");
    pill.classList.toggle("down", down.length > 0);
    $("pill-text").textContent = down.length ? "API · " + down.join(", ") + " down" : "API · ok" + (j.mock ? " · mock" : "");
  } catch {
    pill.classList.add("down");
    $("pill-text").textContent = "API · unreachable";
  }
}
pollHealth();
setInterval(pollHealth, 15000);

/* ================= Practice: step 1, the question ================= */
$("company-mode").addEventListener("change", () => { $("company").disabled = !$("company-mode").checked; });
(async () => {
  try {
    const catalog = await request("/companies");
    if (!catalog.companies || !catalog.companies.length) throw new Error("none");
    catalog.companies.forEach((c) => { const o = el("option", "", c.name); o.value = c.id; $("company").append(o); });
    $("company-mode").disabled = false;
    $("company-note").textContent = "When enabled, two of four questions focus on the company. Curated practice based on public guidance; not verified company interview questions.";
  } catch {
    $("company").hidden = true;
    $("company-note").textContent = "Company practice is unavailable right now. General practice still works.";
  }
})();

// The three ways to start: each card opens in place; opening one closes the other.
function openOption(id, open) {
  const t = $(id + "-toggle"), body = $(id + "-body");
  t.setAttribute("aria-expanded", String(open));
  body.hidden = !open;
  $(id).classList.toggle("open", open);
}
["opt-jd", "opt-own"].forEach((id) => $(id + "-toggle").addEventListener("click", () => {
  const open = $(id + "-toggle").getAttribute("aria-expanded") !== "true";
  ["opt-jd", "opt-own"].forEach((o) => openOption(o, o === id && open));
  if (open) $(id === "opt-jd" ? "jd" : "own-q").focus();
}));

let chosen = false;              // a question (or "no question") has been picked on Home
function pickQuestion(q, { keepRetry = false, skipped = false } = {}) {
  if (!keepRetry) setRetry(null);
  question = q; picked = q; chosen = true;
  $("q-chosen-label").textContent = !q ? "No question"
    : q.practice_id ? (q.round_index >= 0 ? "Practice round · question " + (q.round_index + 1) + " of " + roundTotal() : "Practice round · follow-up")
    : q.company_context ? q.company_context.name + " practice question" : "Your question";
  $("q-chosen-text").textContent = q ? q.question_text : (skipped ? "You'll get speech and eye-contact feedback, but the content isn't graded without a question." : "");
  if (file) $("go-hint").textContent = question ? "" : "No question chosen: content won't be graded.";
  show("record");
}
// Home shows a "continue" strip when a question is already chosen.
function showContinue() {
  $("q-continue").hidden = !chosen;
  $("q-continue-text").textContent = picked ? picked.question_text : "No question: speech and eye-contact feedback only.";
}
$("q-continue-go").addEventListener("click", () => show("record"));
$("q-skip").addEventListener("click", () => pickQuestion(null, { skipped: true }));
$("record-back").addEventListener("click", () => { if (!isRecording()) show("practice"); });
$("q-change").addEventListener("click", () => { if (!isRecording()) show("practice"); });
$("own-q-go").addEventListener("click", () => {
  const text = $("own-q").value.trim();
  if (!text) { $("own-q").focus(); return; }
  pickQuestion({ question_id: "", question_text: text });
});

// Draws the question list under the card (used when a round can't be started).
function drawQuestionList(qs, notice) {
  homeQs = qs.slice();
  const list = $("q-list"); list.replaceChildren();
  if (notice) list.append(el("div", "notice info", notice));
  if (!qs.length) list.append(el("div", "placeholder", "No questions matched this role. Try a longer job description, or type your own question instead."));
  qs.forEach((q) => {
    const item = el("div", "qitem");
    item.append(el("p", "", q.question_text));
    if (q.company_context) item.append(el("span", "small", q.company_context.name + " practice · " + q.company_context.competency));
    if (q.selection_reason) item.append(el("span", "small muted", q.selection_reason));
    if (q.source_url && /^https:\/\//.test(q.source_url)) {
      const a = el("a", "small muted", "Question source"); a.href = q.source_url; a.target = "_blank"; a.rel = "noopener noreferrer"; item.append(a);
    }
    const b = el("button", "btn", "Answer this"); b.type = "button";
    b.addEventListener("click", () => pickQuestion(q));
    item.append(b); list.append(item);
  });
}

$("q-go").addEventListener("click", async () => {
  const err = $("q-err"); err.hidden = true;
  const jd = $("jd").value.trim(), cv = $("cv").value.trim();
  if (!jd || !cv) { err.textContent = "Paste both the job description and the résumé, or type your own question instead."; err.hidden = false; return; }
  $("q-go").disabled = true; $("q-status").hidden = false;
  $("q-list").replaceChildren();
  const prefs = { company_specific: $("company-mode").checked, ...($("company-mode").checked ? { company: $("company").value } : {}) };
  try {
    // 1. a tracked practice round (learner memory, follow-up on the weakest answer)
    try {
      const j = await startRound({ job_description: jd, resume_text: cv, num_questions: 4, ...prefs });
      setRound({ practice_id: j.practice_id, questions: j.questions || [], answered: {}, progress: j.progress, followup: null });
      openOption("opt-jd", false);
      $("round-panel").scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    } catch (e) {
      if (e.status === 422) throw e;               // a problem with the inputs: say so, don't fall back
    }
    // 2. rounds unavailable (RAG down, mock mode, older api-service): untracked questions
    const j = await request("/questions", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ job_description: jd, resume_text: cv, num_questions: 4, company_specific: prefs.company_specific, company: $("company").value }) });
    drawQuestionList(j.questions || [], (j.mock ? "Mock mode: the API returns a fixed example question. " : "") +
      "Practice rounds are unavailable right now, so these answers won't count toward a round.");
  } catch (e) {
    err.textContent = e.status === 502 ? "The question bank is unavailable right now. Type your own question instead, or skip." : e.message;
    err.hidden = false;
  } finally { $("q-go").disabled = false; $("q-status").hidden = true; }
});

/* ---------- practice rounds (docs/LLM_RAG_MS4.md): POST /practice-rounds, tracked /analyze, follow-up ----------
   The server keeps the round and the learner's memory behind an HttpOnly cookie. This browser remembers
   which round is active and which of its questions were answered (localStorage grc_round). */
let round = null;                 // {practice_id, questions, answered: {question_id: {session_id, mean}}, progress, followup}
let memory = null;                // GET /learner/memory, or null when there is none

async function startRound(body) {
  const post = (extra) => request("/practice-rounds", { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ ...body, ...extra }) });
  try { return await post(memory ? { revision: memory.revision } : {}); }
  catch (e) {
    if (e.status !== 409) throw e;
    await loadMemory();            // stale revision: read the latest one and try once more
    return post(memory ? { revision: memory.revision } : {});
  }
}
function saveRound() {
  if (round) store.set("grc_round", JSON.stringify({ practice_id: round.practice_id, answered: round.answered }));
  else { try { localStorage.removeItem("grc_round"); } catch { /* no storage */ } }
}
function setRound(r) { round = r; saveRound(); renderRound(); }
const roundTotal = () => (round ? round.questions.length : 0);
const roundAnswered = () => (round ? round.questions.filter((q) => round.answered[q.question_id]).length : 0);
const roundQuestion = (q, i) => ({ ...q, practice_id: round.practice_id, round_index: i });
const nextRoundQuestion = () => {
  if (!round) return null;
  const i = round.questions.findIndex((q) => !round.answered[q.question_id]);
  return i < 0 ? null : roundQuestion(round.questions[i], i);
};

function renderRound() {
  const panel = $("round-panel");
  panel.hidden = !round;
  if (!round) { $("re-round").hidden = true; return; }
  const n = roundAnswered(), total = roundTotal();
  $("round-count").textContent = n + " of " + total + " answered";
  $("round-bar").style.width = (total ? 100 * n / total : 0) + "%";
  const list = $("round-list"); list.replaceChildren();
  round.questions.forEach((q, i) => {
    const done = round.answered[q.question_id];
    const li = el("li", done ? "done" : "");
    const text = el("div", "stack"); text.style.gap = "2px";
    text.append(el("span", "", q.question_text));
    if (q.company_context) text.append(el("span", "small muted", q.company_context.name + " practice · " + q.company_context.competency));
    li.append(el("span", "mark-dot", done ? "✓" : String(i + 1)), text);
    if (done) li.append(el("span", "chip soft small", done.mean !== null && done.mean !== undefined ? fmt(done.mean, 1) + " / 5" : "answered"));
    else {
      const b = el("button", "btn" + (nextRoundQuestion() && nextRoundQuestion().question_id === q.question_id ? " primary" : ""), "Answer"); b.type = "button";
      b.addEventListener("click", () => pickQuestion(roundQuestion(q, i)));
      li.append(b);
    }
    list.append(li);
  });
  renderRoundFollowup();
  $("round-note").hidden = n === total;
}

// After every original question: POST /practice-rounds/{id}/followup picks a related question for the weakest answer.
function renderRoundFollowup() {
  const box = $("round-followup"); box.replaceChildren();
  const complete = round && roundAnswered() === roundTotal() && roundTotal() > 0;
  box.hidden = !complete;
  if (!complete) return;
  const f = round.followup;
  if (!f) {
    box.append(el("strong", "", "Round complete. Ready for your follow-up?"),
      el("span", "small muted", "We'll pick a new question that targets the weakest area of your weakest answer."));
    const b = el("button", "btn primary", "Get my follow-up question"); b.type = "button"; b.id = "round-get-followup";
    b.addEventListener("click", () => loadRoundFollowup(b));
    box.append(b);
    return;
  }
  const done = round.answered[f.question.question_id];
  box.append(el("span", "eyebrow", "Follow-up · " + pretty(f.exercise.area)));
  box.append(el("p", "drill-prompt", "“" + f.question.question_text + "”"));
  if (f.instruction) box.append(el("span", "small", f.instruction));
  box.append(el("span", "small muted mono", "Goal: " + goalText(f.exercise.goal, f.exercise.area) + " (was " + f.exercise.baseline + " / 5)"));
  if (done) box.append(el("span", "chip soft small", "✓ follow-up answered" + (done.mean !== null && done.mean !== undefined ? " · " + fmt(done.mean, 1) + " / 5" : "")));
  else {
    const b = el("button", "btn primary", "Answer the follow-up"); b.type = "button"; b.id = "round-answer-followup";
    b.addEventListener("click", startRoundFollowup);
    box.append(b);
  }
}
async function loadRoundFollowup(btn) {
  btn.disabled = true; btn.textContent = "Picking a question…";
  try {
    round.followup = await request("/practice-rounds/" + encodeURIComponent(round.practice_id) + "/followup", { method: "POST" });
    renderRound();
    showRoundStatus();
  } catch (e) {
    btn.disabled = false; btn.textContent = "Get my follow-up question";
    const msg = e.status === 409 ? "Some answers in this round weren't graded yet. Answer them again, then try this." : e.message;
    btn.after(el("div", "error small", msg));
  }
}
// The follow-up runs on the follow-up page: a new question, with the round's goal for the weakest area.
function startRoundFollowup() {
  const f = round && round.followup;
  if (!f) return;
  const q = { ...f.question, practice_id: round.practice_id, round_index: -1 };
  const x = fromFollowup({ ...f.exercise }, {});
  Object.assign(x, { kind: "Practice round follow-up", title: "Strengthen " + pretty(f.exercise.area) + " on a new question",
    text: f.instruction || f.exercise.instruction || "", question: q, followup: null, optional: false, round: true });
  resetAnswer();
  question = q;
  setRetry({ parent: "", exercise: x, result: null, question: q, attempt: 1, when: "", round: true });
  show("retry");
}
// Results: where the round stands, and the next step.
function showRoundStatus(r) {
  const box = $("re-round");
  const inRound = round && (!r || (r.practice && r.practice.practice_id === round.practice_id));
  box.hidden = !inRound;
  if (!inRound) return;
  const n = roundAnswered(), total = roundTotal(), next = nextRoundQuestion();
  $("re-round-count").textContent = n + " of " + total;
  $("re-round-bar").style.width = (total ? 100 * n / total : 0) + "%";
  const f = round.followup, fDone = f && round.answered[f.question.question_id];
  $("re-round-text").textContent = next ? "Next: “" + next.question_text + "”"
    : fDone ? "Round finished, follow-up included. Start a new round from Home whenever you like."
    : f ? "Your follow-up is ready: “" + f.question.question_text + "”" : "All questions answered. Get your follow-up question.";
  $("re-round-next").textContent = next ? "Next question →" : fDone ? "Back to home" : f ? "Answer the follow-up →" : "Get my follow-up question →";
}
$("re-round-next").addEventListener("click", () => {
  const next = nextRoundQuestion();
  if (next) return pickQuestion(next);
  if (round && round.followup && !round.answered[round.followup.question.question_id]) return startRoundFollowup();
  show("practice");
  if (round && !round.followup) $("round-panel").scrollIntoView({ block: "start" });
});
$("round-new").addEventListener("click", () => {
  setRound(null);
  ["opt-jd", "opt-own"].forEach((o) => openOption(o, o === "opt-jd"));
  $("q-list").replaceChildren();
});
// A tracked answer came back: mark it in the round.
function recordRoundAnswer(r) {
  const p = r.practice;
  if (!p || !round || p.practice_id !== round.practice_id || !p.memory_updated) return;
  const qid = r.question && r.question.question_id;
  const sc = (graded(r) || {}).scores || {};
  const vals = Object.values(sc).map(num).filter((x) => x !== null);
  if (qid) round.answered[qid] = { session_id: r.session_id, mean: vals.length ? mean(vals) : null };
  saveRound(); renderRound();
}

// Returning learners: their saved résumé/JD (GET /learner/memory, 401/404 = none) and active round.
async function loadMemory() {
  try { memory = await request("/learner/memory"); }
  catch { memory = null; }
  const p = (memory && memory.profile) || {};
  if (p.job_description && p.resume_text && !$("jd").value && !$("cv").value) {
    $("jd").value = p.job_description; $("cv").value = p.resume_text; $("q-saved").hidden = false;
  }
  renderMemory();
  return memory;
}
async function restoreRound() {
  let saved = null;
  try { saved = JSON.parse(store.get("grc_round") || "null"); } catch { saved = null; }
  if (!saved || !saved.practice_id) return;
  try {
    const j = await request("/practice-rounds/" + encodeURIComponent(saved.practice_id));
    round = { practice_id: saved.practice_id, questions: j.questions || [], answered: saved.answered || {},
      progress: j.progress, followup: j.followup || null };
    renderRound();
  } catch (e) { if (e.status === 401 || e.status === 404) setRound(null); }
}
function renderMemory() {
  const cm = memory && memory.coaching_memory;
  $("mem-delete").hidden = !memory;
  if (!memory) { $("mem-status").textContent = "Nothing saved. Memory starts when you start a practice round."; return; }
  const weak = ((cm && cm.recurring_weaknesses) || []).map((w) => pretty(w.dimension));
  $("mem-status").textContent = "Saved: your résumé and job description" +
    (cm ? ", " + cm.attempt_count + " graded round answer" + (cm.attempt_count === 1 ? "" : "s") : "") +
    (weak.length ? ". Recurring weak areas: " + weak.join(", ") + "." : ".");
}
$("mem-delete").addEventListener("click", async () => {
  if (!window.confirm("Delete your saved résumé, job description, practice rounds and coaching history? This can't be undone.")) return;
  const s = $("mem-delete-status"); s.textContent = "Deleting…";
  try {
    await request("/learner/memory", { method: "DELETE" });
    memory = null; setRound(null); renderMemory();
    drillPool = []; try { localStorage.removeItem("grc_drill_pool"); } catch { /* no storage */ }   // it came from the résumé
    s.textContent = "Deleted.";
  } catch (e) { s.textContent = "Couldn't delete: " + e.message; }
});

/* ---------- retries ---------- */
function setRetry(r) {
  if (!r && retry) question = picked;      // back to the Practice page's own question
  retry = r;
  $("rec-goal").hidden = true; $("rec-limit").textContent = "";
  $("retry-alt").open = false; $("retry-alt-status").textContent = ""; $("retry-own").value = "";
  if (!r) return;
  const x = r.exercise || {};
  $("retry-kind").textContent = x.kind ? x.kind + " exercise" : "Retry";
  $("retry-title").textContent = x.title || "Retry this question";
  $("retry-goal").textContent = x.goalText ? "Goal: " + x.goalText : "We'll compare this attempt with your first one.";
  $("retry-when").textContent = r.when ? "We'll compare it with your answer from " + r.when + "." : "";
  $("retry-attempt").textContent = "attempt " + (r.attempt || 2);
  $("retry-attempt").hidden = !!(r.drill || r.round);
  $("retry-back").textContent = r.drill ? "← Back to drills" : r.round ? "← Back to home" : "← Back to results";
  $("retry-alt").hidden = !!r.round;                    // the round's follow-up question is fixed
  $("retry-q-label").textContent = r.drill ? "Drill prompt" : r.round ? "Practice round · follow-up" : x.followup ? "The interviewer's follow-up" : r.question ? "Same question as last time" : "No question";
  $("retry-q").textContent = r.question ? r.question.question_text : "Content isn't graded without a question; speech and eye contact are.";
  renderLastTime(r.result, x);
  const tips = x.tips || [];
  $("retry-help").hidden = !tips.length;
  $("retry-star").hidden = !x.star;
  $("retry-star").replaceChildren(...(x.star ? STAR.map((s) => el("li", "", s)) : []));
  $("retry-tips").replaceChildren(...(x.star && tips === STAR ? [] : tips.map((t) => el("li", "", t))));
  $("retry-help-h").textContent = x.star ? "Tips: shape your answer" : "Tips";
  // a short reminder on the camera preview while recording
  if (x.goalText) { $("rec-goal").textContent = "Goal: " + x.goalText.replace(/ \(now .*\)$/, ""); }
}
// Seconds allowed while recording, when the exercise's goal is about length.
function recLimit() {
  const g = retry && retry.exercise && retry.exercise.goal;
  if (!g || !retry.exercise.metric || retry.exercise.metric.key !== "duration_s") return null;
  return Array.isArray(g.target) ? g.target[1] : num(g.target);
}
$("retry-back").addEventListener("click", () => {
  if (isRecording()) return;
  const drill = retry && retry.drill, inRound = retry && retry.round;
  resetAnswer(); setRetry(null);
  show(drill ? "drills" : inRound ? "practice" : lastResult ? "results" : "practice");
});

/* "Answer a different question": same exercise and goal, a new question (written or suggested). */
function useRetryQuestion(q, label) {
  if (!retry) return;
  retry.question = q; question = q;
  if (retry.exercise) retry.exercise = { ...retry.exercise, followup: null };
  $("retry-q-label").textContent = label;
  $("retry-q").textContent = q.question_text;
  $("retry-alt").open = false;
  $("retry-alt-status").textContent = "";
  if (file) $("go-hint").textContent = question ? "" : "No question chosen: content won't be graded.";
}
$("retry-own-go").addEventListener("click", () => {
  const text = $("retry-own").value.trim();
  if (!text) { $("retry-own").focus(); return; }
  useRetryQuestion({ question_id: "", question_text: text }, "Your question");
});
$("retry-regen").addEventListener("click", async () => {
  if (!retry) return;
  const status = $("retry-alt-status"), btn = $("retry-regen");
  const now = retry.question ? retry.question.question_text : "";
  const seen = new Set([now, ...(retry.suggested || [])]);
  if (retry.drill) {                     // a drill has its own prompts: take the next one
    const d = drillById(retry.drill);
    retry.promptIndex = (retry.promptIndex || 0) + 1;
    return useRetryQuestion(drillExercise(d, retry.promptIndex, null, drillPool).question, "Drill prompt");
  }
  const jd = $("jd").value.trim(), cv = $("cv").value.trim();
  btn.disabled = true;
  try {
    if (jd && cv) {                      // the role from Home: ask the bank again, skip what we've shown
      status.textContent = "Finding a question… about a minute";
      try {
        const j = await request("/questions", { method: "POST", headers: { "content-type": "application/json" },
          body: JSON.stringify({ job_description: jd, resume_text: cv, num_questions: 4,
            company_specific: $("company-mode").checked, company: $("company").value }) });
        const q = (j.questions || []).find((x) => x.question_text && !seen.has(x.question_text));
        if (q) { retry.suggested = [...seen, q.question_text]; return useRetryQuestion(q, "A new question for your role"); }
      } catch { /* fall through to the follow-up */ }
    }
    const g = retry.result ? graded(retry.result) : null;
    const follow = g && g.recommended_follow_up;
    if (follow && !seen.has(follow)) {   // what an interviewer would ask next about this answer
      retry.suggested = [...seen, follow];
      return useRetryQuestion({ question_id: "", question_text: follow }, "The interviewer's follow-up");
    }
    status.textContent = jd && cv ? "No other questions matched. Write your own above."
      : "To get suggestions, paste a job description and résumé on Home, or write your own above.";
  } finally { btn.disabled = false; if (status.textContent.startsWith("Finding")) status.textContent = ""; }
});

// "Last time": the evidence for this exercise, or a summary of the previous answer for a plain retry.
function renderLastTime(result, x) {
  const body = $("retry-last-body"); body.replaceChildren();
  const why = result && x.metric ? whyBlock(result, x) : null;
  if (why) { why.querySelector(".why-h")?.remove(); body.append(why); }
  const meter = x.goal ? goalMeter(x) : null;
  if (meter) body.append(meter);
  if (!why && !meter && result) {
    const m = measures(result), list = el("dl", "last-list");
    const row = (k, v) => { if (v !== "—" && !/^— /.test(v)) list.append(el("dt", "", k), el("dd", "mono", v)); };
    row("Content score", m.score_mean === null ? "—" : fmt(m.score_mean, 1) + " / 5");
    row("Length", m.duration_s === null ? "—" : clock(m.duration_s));
    row("Pace", m.speaking_rate_wpm === null ? "—" : fmt(m.speaking_rate_wpm, 0) + " wpm");
    row("Fillers", m.filler_count === null ? "—" : String(m.filler_count));
    row("Eye contact", pct(m.gaze_on_camera));
    body.append(list.childNodes.length ? list : el("p", "small muted", "No measurements from last time."));
  }
  $("retry-last").hidden = !body.childNodes.length;
}

function startRetry(result, exercise) {
  const q = exercise && exercise.question !== undefined ? exercise.question : questionOf(result);
  const shown = $("re-attempt").hidden ? 1 : parseInt($("re-attempt").textContent.replace(/\D/g, ""), 10) || 1;
  resetAnswer();
  question = q || null;
  setRetry({ parent: result.sample ? "" : result.session_id, exercise, result, question: q || null, attempt: shown + 1,
    when: result.sample ? "" : when(result._created_at) });
  show("retry");
}

/* ================= Practice: step 2, record or upload ================= */
let stream = null, recorder = null, chunks = [], recTimer = null, recT0 = 0, playbackUrl = null;
const isRecording = () => !!recorder && recorder.state === "recording";

function selectTab(which) {
  const rec = which === "record";
  $("tab-record").setAttribute("aria-selected", String(rec));
  $("tab-upload").setAttribute("aria-selected", String(!rec));
  $("pane-record").hidden = !rec; $("pane-upload").hidden = rec;
  if (!rec && !isRecording()) cameraOff();
}
$("tab-record").addEventListener("click", () => selectTab("record"));
$("tab-upload").addEventListener("click", () => selectTab("upload"));

async function cameraOn() {
  if (stream) return true;
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    $("cam-empty").querySelector("p").textContent = "This browser can't record video. Upload a video instead.";
    return false;
  }
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 } }, audio: true });
  } catch {
    $("cam-empty").querySelector("p").textContent = "Camera or microphone access was blocked. Allow it from the browser's address bar, or upload a video instead.";
    return false;
  }
  $("preview").srcObject = stream;
  $("preview").hidden = false; $("playback").hidden = true; $("cam-empty").hidden = true;
  $("rec-start").disabled = false;
  applyHide();
  liveGazeOn();
  return true;
}
function cameraOff() {
  cancelPrep();
  liveGazeOff();
  if (stream) stream.getTracks().forEach((t) => t.stop());
  stream = null;
  $("preview").srcObject = null;
  $("rec-start").disabled = true;
  if (!file || fileSource !== "recorded") $("cam-empty").hidden = false;
  applyHide();
}
$("cam-on").addEventListener("click", cameraOn);

// Live eye-contact hint (live-gaze.js): a ring and a short label on the preview while the camera is on.
let liveGaze = null, liveShareNow = null, recordingGaze = false;
const GAZE_TEXT = {
  loading: "Loading eye-contact hint…", starting: "Finding your face…", on: "Looking at the camera",
  away: "Look back at the lens", noface: "Can't see your face",
};
const gazeWanted = () => store.get("grc_live_gaze") !== "0";
$("gaze-live").checked = gazeWanted();
// One short fix per lighting problem (lighting.js flags), most important first.
const LIGHT_TEXT = {
  backlit: "Bright light behind you: face the light or close the blind",
  too_dim: "Too dark: add light in front of you",
  too_bright: "Too bright: move back from the light",
  uneven_light: "Light from one side: brighten the darker side",
};
function drawLight(light) {
  const issue = light && light.active && light.active[0];
  $("light-chip").hidden = !issue;
  $("light-chip").dataset.flag = issue || "";
  $("light-text").textContent = issue ? LIGHT_TEXT[issue] : "";
}
function drawLiveGaze(u) {
  drawLight(u && u.light);
  const show = !!u && u.status !== "unavailable";
  $("gaze-ring").hidden = !show; $("gaze-chip").hidden = !show;
  if (u && u.status === "unavailable") { $("gaze-summary").hidden = false; $("gaze-summary").textContent = "The live hints couldn't load here (it needs an internet connection). Recording works as usual."; }
  if (!show) return;
  $("gaze-ring").dataset.state = u.status; $("gaze-chip").dataset.state = u.status;
  $("gaze-text").textContent = GAZE_TEXT[u.status] || "";
  liveShareNow = recordingGaze ? u.share : null;
}
function liveGazeOn() {
  if (liveGaze || !stream || !gazeWanted()) return;
  $("gaze-summary").hidden = true;
  liveGaze = startLiveGaze($("preview"), drawLiveGaze);
}
function liveGazeOff() {
  if (liveGaze) liveGaze.stop();
  liveGaze = null;
  drawLiveGaze(null);
}
$("gaze-live").addEventListener("change", (e) => {
  store.set("grc_live_gaze", e.target.checked ? "1" : "0");
  if (e.target.checked) liveGazeOn(); else { liveGazeOff(); $("gaze-summary").hidden = true; }
});

// "Hide video": the camera keeps recording; only the live preview is covered (remembered per browser).
let hidePreview = store.get("grc_hide_video") === "1";
function applyHide() {
  const live = !!stream;
  $("cam-hide").hidden = !live;
  $("cam-hide").textContent = hidePreview ? "Show video" : "Hide video";
  $("cam-hide").setAttribute("aria-pressed", String(hidePreview));
  $("cam-hidden-note").hidden = !(live && hidePreview);
  $("preview").closest(".stage-wrap").classList.toggle("no-preview", live && hidePreview);
}
$("cam-hide").addEventListener("click", () => {
  hidePreview = !hidePreview;
  store.set("grc_hide_video", hidePreview ? "1" : "0");
  applyHide();
});

function startRec() {
  if (!stream) return;
  const mime = ["video/webm;codecs=vp9,opus", "video/webm;codecs=vp8,opus", "video/webm", "video/mp4"]
    .find((m) => MediaRecorder.isTypeSupported(m)) || "";
  chunks = [];
  recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
  recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
  recorder.onstop = finishRec;
  recorder.start(1000);
  recT0 = performance.now();
  if (liveGaze) liveGaze.reset();
  recordingGaze = true; liveShareNow = null; $("gaze-summary").hidden = true;
  $("rec-time").textContent = "0:00";
  $("rec-badge").hidden = false;
  $("rec-goal").hidden = !(retry && retry.exercise && retry.exercise.goalText);
  const limit = recLimit();
  $("rec-limit").textContent = limit ? " / " + clock(limit) : "";
  recTimer = setInterval(() => {
    const s = (performance.now() - recT0) / 1000;
    $("rec-time").textContent = clock(s);
    $("rec-badge").classList.toggle("over", !!limit && s > limit);
    if (s >= MAX_REC_S) stopRec();
  }, 250);
  $("rec-start").hidden = true; $("rec-stop").hidden = false; $("rec-redo").hidden = true;
  setFile(null);
  $("go-hint").textContent = "Recording…";
}
function stopRec() { if (isRecording()) recorder.stop(); }
function finishRec() {
  clearInterval(recTimer);
  recordingGaze = false;
  if (liveGaze && liveShareNow !== null) {
    $("gaze-summary").hidden = false;
    $("gaze-summary").textContent = "Live estimate: you looked at the camera about " + Math.round(liveShareNow * 100) +
      "% of the time your face was visible. The analysis measures it properly.";
  }
  const seconds = (performance.now() - recT0) / 1000;
  const type = (recorder.mimeType || "video/webm").split(";")[0];
  const ext = type.includes("mp4") ? ".mp4" : ".webm";
  const blob = new Blob(chunks, { type });
  recorder = null;
  cameraOff();
  $("rec-badge").hidden = true; $("rec-badge").classList.remove("over"); $("rec-goal").hidden = true;
  if (playbackUrl) URL.revokeObjectURL(playbackUrl);
  playbackUrl = URL.createObjectURL(blob);
  $("playback").src = playbackUrl;
  $("playback").hidden = false; $("preview").hidden = true; $("cam-empty").hidden = true;
  $("rec-start").hidden = false; $("rec-stop").hidden = true; $("rec-redo").hidden = false;
  const stamp = new Date().toISOString().replace(/[-:]/g, "").slice(0, 15);
  setFile(new File([blob], "answer-" + stamp + ext, { type }), "recorded", seconds);
}
// Think time and a 3-2-1 countdown before the recorder starts (logic.js prepPhase). The camera and the
// live hints are already on, so this is also the time to fix the light. The length is a choice kept for every
// question (localStorage `grc_think`); "No think time" still keeps the countdown.
$("think-opt").value = String(thinkSeconds(store.get("grc_think")));
$("think-opt").addEventListener("change", (e) => store.set("grc_think", String(thinkSeconds(e.target.value))));
function beginPrep() {
  if (!stream || prep || isRecording()) return;
  prep = { t0: performance.now(), thinkS: thinkSeconds(store.get("grc_think")), timer: null };
  $("prep-q").textContent = question && question.question_text
    ? "“" + question.question_text + "”" : "No question: answer whatever you'd like to practice.";
  $("prep").hidden = false;
  $("rec-start").hidden = true; $("rec-redo").hidden = true;
  tickPrep();
  if (prep) prep.timer = setInterval(tickPrep, 200);
  $("prep-skip").focus();
}
function tickPrep() {
  if (!prep) return;
  const p = prepPhase((performance.now() - prep.t0) / 1000, prep.thinkS);
  if (p.phase === "go") { endPrep(); startRec(); return; }
  const box = $("prep");
  if (box.dataset.phase !== p.phase || $("prep-num").dataset.left !== String(p.left)) {
    box.dataset.phase = p.phase;
    $("prep-num").dataset.left = String(p.left);
    $("prep-num").textContent = p.phase === "think" ? clock(p.left) : String(p.left);
    if (p.phase === "count") { const n = $("prep-num"); n.style.animation = "none"; void n.offsetWidth; n.style.animation = ""; }
    $("prep-label").textContent = p.phase === "think" ? "Think time" : "Recording in";
    $("prep-skip").hidden = p.phase !== "think";
    $("prep-q").hidden = p.phase !== "think";
  }
}
function endPrep() {
  if (!prep) return;
  clearInterval(prep.timer);
  prep = null;
  $("prep").hidden = true; delete $("prep").dataset.phase; delete $("prep-num").dataset.left;
}
function cancelPrep() {
  if (!prep) return;
  endPrep();
  $("rec-start").hidden = false;
  $("rec-redo").hidden = !(file && fileSource === "recorded");
}
$("prep-skip").addEventListener("click", () => { if (prep) { prep.t0 = performance.now() - prep.thinkS * 1000; tickPrep(); } });
$("prep-cancel").addEventListener("click", () => { cancelPrep(); $("rec-start").focus(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && prep) cancelPrep(); });
$("rec-start").addEventListener("click", beginPrep);
$("rec-stop").addEventListener("click", stopRec);
$("rec-redo").addEventListener("click", async () => { resetAnswer(); await cameraOn(); });

function resetAnswer() {
  stopRec();
  setFile(null);
  $("file").value = "";
  if (playbackUrl) { URL.revokeObjectURL(playbackUrl); playbackUrl = null; }
  $("playback").removeAttribute("src"); $("playback").hidden = true;
  $("preview").hidden = false; $("rec-redo").hidden = true;
  if (!stream) $("cam-empty").hidden = false;
  showError("");
}

function showError(msg, canRetry = false) {
  $("err-text").textContent = msg;
  $("err").hidden = !msg;
  $("err-actions").hidden = !(msg && canRetry && file);
}
$("err-retry").addEventListener("click", analyze);

function setFile(f, source = "upload", seconds = null) {
  showError("");
  file = null; fileSource = ""; fileSeconds = null;
  $("go").disabled = true;
  $("file-hint").textContent = "No answer yet · .mp4 .mov .webm .mkv .avi · up to " + MAX_MB + " MB";
  $("go-hint").textContent = "Record or choose a video first.";
  if (!f) return;
  const ext = (f.name.match(/\.[^.]+$/) || [""])[0].toLowerCase();
  if (!EXT.includes(ext)) return showError("That file type (" + (ext || "none") + ") isn't supported. Use one of " + EXT.join(", ") + ".");
  if (f.size > MAX_MB * 1024 * 1024) return showError("That file is larger than " + MAX_MB + " MB.");
  if (!f.size) return showError("That recording is empty. Check your camera and try again.");
  file = f; fileSource = source; fileSeconds = seconds;
  if (seconds === null) readDuration(f);
  attemptId = (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2) + Date.now()).replace(/-/g, "").slice(0, 32);
  const mb = (f.size / 1048576).toFixed(1) + " MB";
  $("file-hint").textContent = source === "recorded" ? "Recorded answer · " + clock(seconds || 0) + " · " + mb : f.name + " · " + mb;
  $("go").disabled = false;
  $("go-hint").textContent = question ? "" : "No question chosen: content won't be graded.";
}
// An uploaded video's length, read from its metadata in the browser (nothing is sent).
function readDuration(f) {
  const v = document.createElement("video"), url = URL.createObjectURL(f);
  v.preload = "metadata";
  const end = () => URL.revokeObjectURL(url);
  v.onloadedmetadata = () => { if (file === f && Number.isFinite(v.duration)) fileSeconds = v.duration; end(); };
  v.onerror = end;
  v.src = url;
}
$("choose").addEventListener("click", () => $("file").click());
$("file").addEventListener("change", (e) => setFile(e.target.files[0]));
const drop = $("drop");
["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => setFile(e.dataTransfer.files[0]));

/* ---------- POST /analyze ---------- */
// The steps on the processing page. Upload is measured; the server steps are estimates (progress.js).
let stageTimer = null, tipTimer = null;
const STEP_SUB = {
  speech: "Transcript, pace, fillers, pauses", face: "Face, gaze and head pose", grade: "Against the interview rubric",
};
const SR_TEXT = { upload: "Uploading", speech: "Listening and watching eye contact", grade: "Grading your content" };
let lastSpoken = "";
function drawSteps(p, extra = {}) {
  STEPS.forEach((k) => {
    const li = document.querySelector('#pc-steps [data-step="' + k + '"]');
    const s = p.steps[k];
    li.dataset.state = s.state;
    li.querySelector(".pstep-bar i").style.width = Math.round(s.frac * 100) + "%";
    let sub = STEP_SUB[k] || "";
    if (k === "upload") sub = s.state === "done" ? "Done" : extra.uploadText || "Starting…";
    else if (s.state === "skipped") sub = "Skipped: no question, so content isn't graded";
    else if (k === "grade" && s.state === "waiting") sub = "Starts once the transcript is ready";
    else if (s.state === "done") sub = "Done";
    li.querySelector(".pstep-sub").textContent = sub;
  });
  const now = STEPS.find((k) => p.steps[k].state === "active");
  const text = now ? SR_TEXT[now] || SR_TEXT.speech : "Done";
  if (text !== lastSpoken) { $("stage").textContent = text + "…"; lastSpoken = text; }
  $("pc-slow").hidden = !p.slow;
}
function startTips() {
  let i = Math.floor(Math.random() * WAIT_TIPS.length);
  const next = () => { $("pc-tip").textContent = WAIT_TIPS[i % WAIT_TIPS.length]; i += 1; };
  next();
  clearInterval(tipTimer);
  tipTimer = setInterval(next, 7000);
}

function analyze() {
  if (!file) return;
  const sid = $("sid").value.trim();
  if (sid && !/^[A-Za-z0-9_-]{1,64}$/.test(sid)) return showError("Session ID can only use letters, digits, - and _ (max 64).");
  const fd = new FormData();
  fd.append("video", file);
  if (sid) fd.append("session_id", sid);
  if (question) { fd.append("question_id", question.question_id || ""); fd.append("question_text", question.question_text || ""); }
  if (question && question.company_context) { fd.append("company_specific", "true"); fd.append("company", question.company_context.company); }
  if (question && question.practice_id) {               // a practice-round answer: tracked in learner memory
    fd.append("practice_id", question.practice_id);
    fd.append("attempt_id", attemptId);                  // the same id on "try again", so the server doesn't count it twice
  }
  fd.append("client_id", clientId());                                  // saves the answer to this browser's history
  if (retry && retry.parent) fd.append("parent_session_id", retry.parent);

  showError("");
  $("pc-file").textContent = fileSource === "recorded" ? "Recorded answer" : file.name;
  const t0 = performance.now(), hasQuestion = !!question, durationS = fileSeconds;
  let uploadFrac = 0, uploadedAt = null, uploadText = "";
  const tick = () => {
    const now = performance.now();
    $("elapsed").textContent = Math.round((now - t0) / 1000) + " s";
    drawSteps(analysisProgress({ uploadFrac, hasQuestion, durationS,
      sinceUpload: uploadedAt === null ? null : (now - uploadedAt) / 1000 }), { uploadText });
  };
  tick();
  clearInterval(stageTimer);
  stageTimer = setInterval(tick, 250);
  startTips();
  show("processing");

  xhr = new XMLHttpRequest();
  xhr.open("POST", api("/analyze"));
  xhr.responseType = "json";
  xhr.upload.onprogress = (e) => {
    if (!e.lengthComputable) return;
    uploadFrac = e.loaded / e.total;
    uploadText = Math.round(uploadFrac * 100) + "% of " + (e.total / 1048576).toFixed(1) + " MB";
  };
  xhr.upload.onload = () => { uploadFrac = 1; uploadedAt = performance.now(); };
  const done = () => { clearInterval(stageTimer); clearInterval(tipTimer); xhr = null; };
  xhr.onload = () => {
    const status = xhr.status, body = xhr.response;
    done();
    if (status === 200 && body) {
      // a short beat with every step checked off, so the finish is visible
      drawSteps(analysisProgress({ finished: true, hasQuestion }));
      return setTimeout(() => onResult(body), REDUCED_MOTION ? 0 : 450);
    }
    const msg = status === 502 ? "Both speech and face analysis failed for this video (" + detailText(body, status) + "). Try again in a moment."
      : status === 413 ? "That video is too large for the server."
      : detailText(body, status);
    fail(msg, status >= 500 || status === 0);
  };
  xhr.onerror = () => { done(); fail("Couldn't reach the server. Check that the app is running, then try again.", true); };
  xhr.onabort = () => { done(); show(retry ? "retry" : "record"); };
  xhr.send(fd);
}
function fail(msg, canRetry) { show(retry ? "retry" : "record"); showError(msg, canRetry); $("answer-kit").scrollIntoView({ block: "start" }); }
$("go").addEventListener("click", analyze);
$("cancel").addEventListener("click", () => { if (xhr) xhr.abort(); });

function onResult(r) {
  r._created_at = new Date().toISOString();
  resultExercise = retry && retry.exercise && retry.exercise.goal ? retry.exercise : null;
  resultGoal = resultExercise ? resultExercise.goal : null;
  if (retry && retry.drill && resultGoal) {
    resultExercise = { ...resultExercise, promptIndex: retry.promptIndex || 0 };
    saveDrillResult(retry.drill, goalCheck(resultGoal, r)[0]);
  }
  recordRoundAnswer(r);
  setReviewVideo(r.session_id, file);     // keep the video for "Review your video" before the form resets
  const asked = questionOf(r) || question;
  if (asked && asked.question_text) answeredTexts.add(asked.question_text);
  const from = retry && retry.drill ? "drills" : "practice";
  setRetry(null);
  resetAnswer();
  openResult(r, null, from);
}

// Home's hero: start, or look at a sample first.
$("hero-start").addEventListener("click", () => {
  const smooth = { behavior: REDUCED_MOTION ? "auto" : "smooth", block: "start" };
  // A question already waiting, or a round in progress: go there instead of starting over.
  if (!$("q-continue").hidden) { $("q-continue").scrollIntoView(smooth); $("q-continue-go").focus({ preventScroll: true }); return; }
  if (!$("round-panel").hidden) { $("round-panel").scrollIntoView(smooth); return; }
  // Otherwise open the "match a question to a job" card and put the cursor in its first box.
  if ($("opt-jd-toggle").getAttribute("aria-expanded") !== "true") $("opt-jd-toggle").click();
  $("opt-jd").scrollIntoView(smooth);
  $("jd").focus({ preventScroll: true });
});
$("hero-sample").addEventListener("click", () => $("sample").click());

// Light / dark. index.html sets the theme before first paint; this keeps the toggle and the system
// setting in step. A saved choice wins over the system setting.
const darkQuery = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const dark = theme === "dark";
  $("theme-toggle").setAttribute("aria-pressed", String(dark));
  $("theme-toggle").title = dark ? "Light mode" : "Dark mode";
}
applyTheme(document.documentElement.dataset.theme === "dark" ? "dark" : "light");
$("theme-toggle").addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  store.set("grc_theme", next);
  applyTheme(next);
});
if (darkQuery && darkQuery.addEventListener) {
  darkQuery.addEventListener("change", (e) => { if (!store.get("grc_theme")) applyTheme(e.matches ? "dark" : "light"); });
}

$("sample").addEventListener("click", async () => {
  try { const r = await request("/sample"); resultGoal = null; resultExercise = null; openResult(r, null); }
  catch (e) { showError("Couldn't load the sample result: " + e.message); }
});

/* ================= eye-contact calibration (docs/gaze_training_data.md) ================= */
const CONSENT_VERSION = "2026-11-v1", APP_VERSION = "0.6.0";
const CAL_STEPS = [
  { target: "camera", s: 10, text: "Look into your camera" },
  { target: "screen_script", s: 15, text: "Read this silently" },
  { target: "top_left", s: 5, text: "" }, { target: "top_right", s: 5, text: "" },
  { target: "bottom_left", s: 5, text: "" }, { target: "bottom_right", s: 5, text: "" },
  { target: "camera", s: 10, text: "Look into your camera" },
];
const CAL_GAP_MS = 800;
const sleep = (ms) => new Promise((res) => setTimeout(res, ms));
let cal = null;

function calShow(step) {
  $("cal-arrow").hidden = step.target !== "camera";
  $("cal-script").hidden = step.target !== "screen_script";
  $("cal-text").textContent = step.text;
  const dot = $("cal-dot");
  dot.className = "cal-dot " + step.target;
  dot.hidden = !/_/.test(step.target) || step.target === "screen_script";
}
function calBlank() { $("cal-arrow").hidden = true; $("cal-script").hidden = true; $("cal-dot").hidden = true; $("cal-text").textContent = ""; }

function showCode(code) {
  if (code) store.set("grc_withdraw_code", code);
  const c = code || store.get("grc_withdraw_code");
  $("st-code").hidden = !c; $("st-code-text").textContent = c || "";
  if (code) { $("cal-code").hidden = false; $("cal-code-text").textContent = code; }
}
document.querySelectorAll("[data-copy]").forEach((b) => b.addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($(b.dataset.copy).textContent); b.textContent = "Copied"; }
  catch { b.textContent = "Select and copy"; }
  setTimeout(() => { b.textContent = "Copy"; }, 2000);
}));

async function runCalibration() {
  const status = $("cal-status"); status.textContent = "";
  if (isRecording()) { status.textContent = "Stop your recording first."; return; }
  cameraOff();
  const sid = $("sid").value.trim() || ("cal" + new Date().toISOString().replace(/[-:.TZ]/g, "").slice(0, 14) + "_" + Math.random().toString(16).slice(2, 8));
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(sid)) { status.textContent = "Session ID can only use letters, digits, - and _ (max 64)."; return; }
  // 1. consent (sent before the task; false is a valid answer)
  try {
    const j = await request("/sessions/" + sid + "/consent", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ training_consent: $("consent").checked, consent_version: CONSENT_VERSION, client_id: clientId() }) });
    if (j && j.training_consent && j.withdraw_code) showCode(j.withdraw_code);
  } catch (e) { status.textContent = e.message; return; }
  // 2. camera
  let camStream;
  try { camStream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false }); }
  catch { status.textContent = "Camera access is needed for the calibration."; return; }
  const mime = ["video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm"].find((m) => window.MediaRecorder && MediaRecorder.isTypeSupported(m)) || "";
  const rec = new MediaRecorder(camStream, mime ? { mimeType: mime } : undefined);
  const parts = []; rec.ondataavailable = (e) => { if (e.data.size) parts.push(e.data); };
  cal = { sid, steps: [], t0: null, cancelled: false };
  $("cal-dialog").close();                          // a modal dialog would sit above the task overlay
  const overlay = $("cal"); overlay.hidden = false; calBlank();
  try { await overlay.requestFullscreen(); } catch { /* fullscreen is optional */ }
  $("cal-start").disabled = true;

  const stopped = new Promise((resolve) => { rec.onstop = resolve; });
  rec.onstart = async () => {
    cal.t0 = performance.now();                       // all step times are relative to the recording start
    const t = () => Math.round((performance.now() - cal.t0) / 10) / 100;
    for (let i = 0; i < CAL_STEPS.length && !cal.cancelled; i++) {
      const step = CAL_STEPS[i];
      $("cal-step").textContent = "step " + (i + 1) + " of " + CAL_STEPS.length;
      calShow(step); cal.steps.push({ target: step.target, start_s: t() });
      await sleep(step.s * 1000);
      cal.steps[cal.steps.length - 1].end_s = t();
      calBlank();
      if (i < CAL_STEPS.length - 1) await sleep(CAL_GAP_MS);
    }
    rec.stop();
  };
  rec.start();
  await stopped;
  camStream.getTracks().forEach((tr) => tr.stop());
  if (document.fullscreenElement) { try { await document.exitFullscreen(); } catch { /* ignore */ } }
  overlay.hidden = true; $("cal-start").disabled = false;
  openCalibration();                                // back to the popup for the result and the code
  if (cal.cancelled) { status.textContent = "Calibration cancelled, nothing uploaded."; return; }
  // 3. upload the clip + the step times
  const task = { schema_version: 1, session_id: sid, completed: true, app_version: APP_VERSION,
    screen: { width_px: window.screen.width, height_px: window.screen.height }, steps: cal.steps };
  const fd = new FormData();
  fd.append("video", new Blob(parts, { type: "video/webm" }), "calibration.webm");
  fd.append("gaze_task", JSON.stringify(task));
  status.textContent = "Uploading calibration…";
  try {
    const j = await request("/sessions/" + sid + "/calibration", { method: "POST", body: fd });
    status.textContent = "Calibration saved" + (j.keep_features ? " · measurements kept for training (thank you)" : " · nothing kept for training") +
      (j.status === "partial" ? " · face analysis was unavailable, so no measurements were made" : "");
    if (!$("sid").value.trim()) $("sid").value = sid;   // the answer that follows joins the same session
  } catch (e) { status.textContent = "Upload failed: " + e.message; }
}
$("cal-start").addEventListener("click", runCalibration);
function openCalibration() {
  const d = $("cal-dialog");
  if (!d.open) { if (d.showModal) d.showModal(); else d.setAttribute("open", ""); }
}
$("cal-open").addEventListener("click", () => { if (!isRecording()) { $("cal-status").textContent = ""; openCalibration(); } });
$("st-recal").addEventListener("click", () => { $("cal-status").textContent = ""; openCalibration(); });
$("cal-dialog").addEventListener("close", () => {
  $("st-cal-status").textContent = $("cal-status").textContent;
});
$("cal-cancel").addEventListener("click", () => { if (cal) cal.cancelled = true; });

/* ================= Results ================= */
// Opens a result on the Results screen. `saved` is the GET /sessions/{id} body when reopening.
function openResult(r, saved, from = "practice") {
  if (saved && saved.session) r._created_at = saved.session.created_at;
  resultsFrom = from;
  $("results-back").textContent = "← Back to " + ({ progress: "progress", drills: "drills" }[from] || "home");
  lastResult = r;
  $("nav-results").disabled = false;
  renderResults(r);
  show("results");
  loadComparison(r, saved);
  showRoundStatus(r);
}

function renderResults(r) {
  const v = r.visual || null, a = r.audio || null, mm = (a && a.metrics) || {};
  const missing = (r.unavailable || []).map((u) => u.service);
  const m = measures(r);
  $("re-sid").textContent = "session " + r.session_id;
  $("re-date").hidden = !r._created_at; $("re-date").textContent = when(r._created_at);
  $("re-attempt").hidden = true;
  $("re-sample").hidden = !r.sample;
  const q = questionOf(r);
  $("re-q").hidden = !q; $("re-q").textContent = q ? q.question_text : "";
  $("re-retry").textContent = q ? "Retry this question" : "Record another";
  $("re-another").hidden = !!r.practice;            // a practice round has its own "Next question"
  $("re-another-status").textContent = "";

  // notices: partial results, nothing heard, not saved
  const notices = $("re-notices"); notices.replaceChildren();
  const note = (text, info) => notices.append(el("div", "notice" + (info ? " info" : ""), text));
  if (r.mock) note("Mock mode: the API answered with a fixed example result.", true);
  const names = { audio: "speech", visual: "eye contact", rag: "content grading" };
  if (missing.length === 1 && missing[0] === "visual") note("Eye-contact feedback unavailable for this answer. Your speech and content results are below.");
  else if (missing.length) {
    note("Some feedback is unavailable for this answer: " + missing.map((s) => names[s] || s).join(", ") + ". The rest is below." +
      (missing.includes("audio") && questionOf(r) ? " Grading needs the transcript, so the content wasn't graded." : ""));
  }
  if (r.history && r.history.saved === false && r.history.reason === "history_unavailable") {
    note("This answer wasn't saved to your history (history storage is unavailable). Download the JSON to keep it.", true);
  }
  const pr = r.practice;
  if (pr && pr.memory_updated === false) {
    const why = typeof pr.error === "string" ? pr.error : pr.error && pr.error.reason ? pr.error.reason : "";
    note("This answer didn't count toward your practice round" + (why ? " (" + why + ")" : r.grading && r.grading.status !== "done" ? " because it wasn't graded" : "") +
      ". Record it again to count it.");
  }
  if (pr && pr.comparison) {
    const c = pr.comparison;
    note(pretty(c.target_dimension) + ": " + c.baseline + " → " + c.current + " / 5 compared with your weakest round answer. " + (c.notice || ""), true);
  }
  const gazeModel = v && v.gaze_model;
  if (gazeModel && gazeModel.error) note("Eye-contact model feedback was unavailable; this answer uses the baseline camera rule.");
  else if (gazeModel && gazeModel.mode === "model") note("Eye contact was evaluated with the trained model. The live preview uses a simpler camera rule, so the two may differ.", true);

  renderContent(r);

  // speech
  const noAudio = !a;
  $("re-speech").hidden = noAudio;
  $("re-speech-na").hidden = !noAudio;
  $("re-speech-na").textContent = "Speech feedback unavailable for this answer.";
  if (!noAudio) {
    $("t-dur").textContent = fmt(m.duration_s, 0);
    $("t-wpm").textContent = fmt(mm.speaking_rate_wpm, 0);
    $("t-fill").textContent = m.filler_count === null ? "—" : String(m.filler_count);
    $("t-fill-note").textContent = m.fillers_per_min === null ? "um, uh, like…" : fmt(m.fillers_per_min, 1) + " per minute · um, uh, like…";
    $("t-pause").textContent = fmt(mm.pause_count, 0) + (num(mm.long_pause_count) !== null ? " (" + mm.long_pause_count + ")" : "");
    const wpm = num(mm.speaking_rate_wpm);
    $("t-wpm").parentElement.classList.toggle("flagged", wpm !== null && (wpm < 110 || wpm > 170));
    $("t-fill").parentElement.classList.toggle("flagged", (m.filler_count ?? 0) >= 3);
    $("re-transcript").textContent = a.transcript && a.transcript.trim() ? "“" + a.transcript.trim() + "”" : "We didn't hear any words in this recording.";
  }
  renderPace(noAudio ? [] : paceSeries(a.words, { pauses: mm.pauses, mode: mm.rate_mode }));
  $("pace-unit").textContent = "words per minute · 10-second stretches" + (mm.rate_mode === "articulation" ? " · pauses not counted" : "");
  renderHedges(noAudio ? null : a);

  // eye contact
  const W = (v && v.windows) || [];
  const visible = W.filter((w) => w.face_visible);
  const na = $("re-face-na");
  na.replaceChildren();
  if (!v) {
    na.append(el("strong", "", "Eye-contact feedback unavailable for this answer"), el("span", "small", "Face analysis didn't run for this video. Try again later for eye-contact feedback."));
  } else if (!visible.length) {
    na.append(el("strong", "", "We couldn't see your face"), el("span", "small", "So there's no eye-contact feedback for this answer. Face the camera with light in front of you (not behind), and keep your whole face in the frame."));
  }
  na.hidden = !!(v && visible.length);
  $("re-face").hidden = !(v && visible.length);
  if (v && visible.length) renderFace(v, W, visible);
  renderReview(r);
  renderExercises(r);
}

/* ----- Pace over time and hedging words (Speech card) ----- */
function renderPace(series) {
  $("re-pace").hidden = !series.length;
  const box = $("pace-chart"); box.replaceChildren();
  $("pace-rows").replaceChildren();
  if (!series.length) return;
  $("pace-sum").textContent = paceSummary(series);
  const NS = "http://www.w3.org/2000/svg";
  const svg = (tag, attrs) => { const n = document.createElementNS(NS, tag); for (const k in attrs) n.setAttribute(k, attrs[k]); return n; };
  const Wd = 640, Ht = 190, L = 40, R = 12, T = 12, B = 26;
  const top = Math.max(200, Math.ceil(Math.max(...series.map((p) => p.wpm)) / 40) * 40);
  const x0 = series[0].start, x1 = series[series.length - 1].end;
  const X = (t) => L + ((t - x0) / Math.max(1e-6, x1 - x0)) * (Wd - L - R);
  const Y = (v) => T + (1 - v / top) * (Ht - T - B);
  const chart = svg("svg", { viewBox: `0 0 ${Wd} ${Ht}`, class: "pace-svg", role: "img",
    "aria-label": "Pace over time. " + paceSummary(series) + " Easy to follow: " + PACE.band[0] + " to " + PACE.band[1] + " words per minute." });
  // easy-to-follow band, then a recessive grid
  chart.append(svg("rect", { x: L, y: Y(PACE.band[1]), width: Wd - L - R, height: Y(PACE.band[0]) - Y(PACE.band[1]), class: "pace-band" }));
  const bandLabel = svg("text", { x: Wd - R - 6, y: Y(PACE.band[1]) + 14, "text-anchor": "end", class: "pace-band-label" });
  bandLabel.textContent = "easy to follow";
  chart.append(bandLabel);
  for (let v = 0; v <= top; v += 40) {
    chart.append(svg("line", { x1: L, x2: Wd - R, y1: Y(v), y2: Y(v), class: v === 0 ? "pace-axis" : "pace-grid" }));
    const lab = svg("text", { x: L - 6, y: Y(v) + 4, "text-anchor": "end", class: "pace-tick" }); lab.textContent = String(v); chart.append(lab);
  }
  [x0, (x0 + x1) / 2, x1].forEach((t, i) => {
    const lab = svg("text", { x: X(t), y: Ht - 6, "text-anchor": ["start", "middle", "end"][i], class: "pace-tick" });
    lab.textContent = clock(t); chart.append(lab);
  });
  chart.append(svg("path", { d: series.map((p, i) => (i ? "L" : "M") + X(p.t).toFixed(1) + " " + Y(p.wpm).toFixed(1)).join(" "), class: "pace-line" }));
  const tip = el("div", "pace-tip small mono"); tip.hidden = true;
  series.forEach((p) => {
    const label = clock(p.start) + "–" + clock(p.end) + " · " + Math.round(p.wpm) + " wpm";
    const dot = svg("circle", { cx: X(p.t), cy: Y(p.wpm), r: 4.5, class: "pace-dot" });
    const hit = svg("circle", { cx: X(p.t), cy: Y(p.wpm), r: 14, class: "pace-hit", tabindex: "0", "aria-label": label });
    const showTip = () => {
      tip.textContent = label; tip.hidden = false;
      tip.style.left = (100 * X(p.t) / Wd) + "%"; tip.style.top = (100 * Y(p.wpm) / Ht) + "%";
      dot.classList.add("on");
    };
    const hideTip = () => { tip.hidden = true; dot.classList.remove("on"); };
    hit.addEventListener("mouseenter", showTip); hit.addEventListener("focus", showTip);
    hit.addEventListener("mouseleave", hideTip); hit.addEventListener("blur", hideTip);
    chart.append(dot, hit);
    const tr = el("tr"); tr.append(el("td", "", clock(p.start) + "–" + clock(p.end)), el("td", "", String(Math.round(p.wpm))));
    $("pace-rows").append(tr);
  });
  box.append(chart, tip);
}

function renderHedges(a) {
  const words = (a && a.words) || [];
  const found = findHedges(words);
  $("re-hedges").hidden = !words.length;
  $("hedge-text").textContent = !found.length ? "None found. Your claims sound sure of themselves."
    : hedgeCounts(found).map((h) => "“" + h.phrase + "”" + (h.n > 1 ? " ×" + h.n : "")).join(", ") +
      ". These can make a point sound unsure; say it plainly when you mean it.";
  // the transcript with fillers and hedging words marked
  const fillerStarts = ((a && a.metrics) || {}).filler_words || [];
  const isFiller = (w) => fillerStarts.some((f) => Math.abs(f.start - w.start) < 0.05);
  const inHedge = new Set(found.flatMap((h) => Array.from({ length: h.n }, (_, k) => h.i + k)));
  $("tr-key").hidden = !words.length;
  if (!words.length) return;
  const p = $("re-transcript"); p.replaceChildren();
  words.forEach((w, i) => {
    p.append(isFiller(w) ? el("mark", "", w.word) : inHedge.has(i) ? el("mark", "hedge", w.word) : document.createTextNode(w.word));
    p.append(document.createTextNode(" "));
  });
}

/* ----- Review your video (optional, Results): the answer's video with clickable moments ----- */
let reviewVideo = null;   // {sid, url}: the video of the answer just analyzed (only in this tab)
let review = null;        // {moments, dur} for the result on screen
function setReviewVideo(sid, f) {
  if (reviewVideo) URL.revokeObjectURL(reviewVideo.url);
  reviewVideo = f ? { sid, url: URL.createObjectURL(f) } : null;
}
function resultSeconds(r) {
  const d = num(r.audio && r.audio.duration_s);
  if (d) return d;
  const W = (r.visual && r.visual.windows) || [];
  return W.length ? Math.max(...W.map((w) => num(w.end) || 0)) || null : null;
}
function renderReview(r) {
  const box = $("re-review"), video = $("rv-video");
  video.pause(); video.removeAttribute("src"); video.load();
  openReview(false);
  review = null;
  box.hidden = !!r.sample || !(reviewVideo && reviewVideo.sid === r.session_id);
  if (box.hidden) return;
  review = { moments: reviewMoments(r), dur: resultSeconds(r) };
  const n = review.moments.length;
  $("rv-sub").textContent = n ? n + " moment" + (n === 1 ? "" : "s") + " to watch: look-aways, filler words, long pauses. Click one to jump there."
    : "Nothing stood out: no long look-aways, fillers or long pauses. Watch it back anyway.";
  const list = $("rv-list"); list.replaceChildren();
  review.moments.forEach((m, i) => {
    const li = el("li");
    const b = el("button", "rv-item " + m.kind);
    b.type = "button"; b.dataset.i = String(i);
    b.append(el("span", "mono", clock(m.start)), el("span", "", m.label));
    b.addEventListener("click", () => seekReview(m.start));
    li.append(b); list.append(li);
  });
  drawReviewMarks();
}
function drawReviewMarks() {
  const marks = $("rv-marks"); marks.replaceChildren();
  if (!review || !review.dur) return;
  review.moments.forEach((m) => {
    const i = el("i", "rv-mark " + m.kind);
    i.style.left = Math.min(100, 100 * m.start / review.dur) + "%";
    if (m.kind === "away" || m.kind === "noface") i.style.width = Math.max(0.6, 100 * (m.end - m.start) / review.dur) + "%";
    i.title = clock(m.start) + " · " + m.label;
    marks.append(i);
  });
}
function openReview(open) {
  $("rv-toggle").setAttribute("aria-expanded", String(open));
  $("re-review").classList.toggle("open", open);
  $("rv-body").hidden = !open;
  if (open && reviewVideo && !$("rv-video").getAttribute("src")) $("rv-video").src = reviewVideo.url;
  if (!open) $("rv-video").pause();
}
function seekReview(t) {
  const video = $("rv-video");
  fixingLength = false;
  if (!video.getAttribute("src") && reviewVideo) video.src = reviewVideo.url;
  video.currentTime = Math.max(0, t - 1);           // a second of lead-in
  video.play().catch(() => {});
}
$("rv-toggle").addEventListener("click", () => openReview($("rv-toggle").getAttribute("aria-expanded") !== "true"));
// Chrome's MediaRecorder writes webm without a length, so the video reports Infinity and its own seek bar can't
// be dragged. Seeking far past the end once makes the browser find the real length; then go back to the start.
// (Our moments and strip use the result's length either way.)
let fixingLength = false;
$("rv-video").addEventListener("loadedmetadata", () => {
  const video = $("rv-video"), d = video.duration;
  if (d === Infinity) { fixingLength = true; video.currentTime = 1e7; return; }
  if (review && Number.isFinite(d) && d > 0 && !review.dur) { review.dur = d; drawReviewMarks(); }
});
$("rv-video").addEventListener("durationchange", () => {
  const video = $("rv-video");
  if (!fixingLength || !Number.isFinite(video.duration)) return;
  fixingLength = false;
  if (video.currentTime > video.duration - 0.05) video.currentTime = 0;
  if (review && !review.dur && video.duration > 0) { review.dur = video.duration; drawReviewMarks(); }
});
$("rv-video").addEventListener("timeupdate", () => {
  if (!review || !review.dur) return;
  const t = $("rv-video").currentTime, at = Math.min(100, 100 * t / review.dur);
  $("rv-head").style.left = at + "%";
  $("rv-track").setAttribute("aria-valuenow", String(Math.round(at)));
  $("rv-list").querySelectorAll(".rv-item").forEach((b) => {
    const m = review.moments[+b.dataset.i];
    b.classList.toggle("now", t >= m.start - 0.3 && t <= Math.max(m.end, m.start + 1) + 0.3);
  });
});
$("rv-track").addEventListener("click", (e) => {
  if (!review || !review.dur) return;
  const box = $("rv-track").getBoundingClientRect();
  const t = review.dur * Math.min(1, Math.max(0, (e.clientX - box.left) / box.width));
  const video = $("rv-video");
  if (!video.getAttribute("src") && reviewVideo) video.src = reviewVideo.url;
  fixingLength = false;
  video.currentTime = t;
});
$("rv-track").addEventListener("keydown", (e) => {
  if (!review || !["ArrowLeft", "ArrowRight"].includes(e.key)) return;
  e.preventDefault();
  const video = $("rv-video");
  video.currentTime = Math.max(0, video.currentTime + (e.key === "ArrowRight" ? 5 : -5));
});

function renderContent(r) {
  const box = $("re-content"); box.replaceChildren();
  const g = graded(r);
  if (!g) { box.append(el("div", "placeholder", NOT_GRADED[notGradedReason(r)])); return; }
  const rubric = (r.evaluation && r.evaluation.rubric) || {};
  const grid = el("div", "scores-grid");
  Object.entries(g.scores).forEach(([k, val]) => {
    const s = el("div", "score" + (k === g.highest_priority_weakness ? " weakest" : ""));
    s.title = rubric[k] || "";
    const pips = el("div", "pips");
    for (let i = 1; i <= 5; i++) pips.append(el("i", i <= val ? "on" : ""));
    s.append(el("span", "name", pretty(k)), pips, el("span", "val", val + " / 5" + (k === g.highest_priority_weakness ? " · focus here" : "")));
    grid.append(s);
  });
  box.append(grid);
  const list = (title, xs) => {
    if (!xs || !xs.length) return;
    const h = el("h3", "", title); h.style.marginTop = "18px"; h.style.marginBottom = "6px";
    const ul = el("ul", "plain"); xs.forEach((x) => ul.append(el("li", "", x)));
    box.append(h, ul);
  };
  list("What went well", g.strengths);
  list("What to improve", g.content_feedback);
  list("Delivery", g.delivery_feedback);
  list("Company practice feedback", g.company_feedback);
  if (g.evidence && g.evidence.length) {
    const d = el("details", "more"); d.style.marginTop = "16px";
    d.append(el("summary", "", "Evidence from your answer"));
    const ul = el("ul", "plain"); ul.style.marginTop = "8px";
    g.evidence.forEach((e) => ul.append(el("li", "", pretty(e.dimension) + ": “" + e.quote + "”" + (e.explanation ? " — " + e.explanation : ""))));
    d.append(ul); box.append(d);
  }
  list("How sure the grader is", g.uncertainty);
}

/* ---------- follow-ups from the API: POST /sessions/{id}/followups ----------
   Each item: {kind, area, instruction, goal: {metric, op, target}, baseline}. kind is "content"
   (interview-rag's rubric) or a delivery kind (audio's measurements). If the endpoint is missing,
   fails or returns nothing, the page falls back to localFollowups() above. */
let followupSeq = 0;
async function loadFollowups(r) {
  const seq = ++followupSeq;
  const box = $("re-exercises"); box.replaceChildren();
  if (r.sample) { box.dataset.source = "local"; return drawExercises(r, localFollowups(r).map((x) => fromFollowup(x, r))); }
  const wait = el("div", "loading small muted");
  wait.append(el("span", "spinner"), el("span", "", "Picking your exercises…"));
  box.append(wait);
  let items = null;
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 10000);
  try {
    const j = await request("/sessions/" + encodeURIComponent(r.session_id) + "/followups", {
      method: "POST", headers: { "content-type": "application/json" }, body: "{}", signal: ctl.signal });
    const list = Array.isArray(j) ? j : (j && (j.followups || j.items)) || (j && j.kind ? [j] : []);
    items = list.filter((x) => x && (x.instruction || x.goal));
  } catch { /* endpoint missing or down: use the page's own picks */ }
  finally { clearTimeout(timer); }
  if (seq !== followupSeq || lastResult !== r) return;
  box.dataset.source = items && items.length ? "api" : "local";
  drawExercises(r, (items && items.length ? items : localFollowups(r)).map((x) => fromFollowup(x, r)));
}

function renderExercises(r) { loadFollowups(r); }

// Compact cards for the "Next steps recommended" column. The evidence ("why this one", the meter,
// tips) is shown on the follow-up page itself, next to the recording.
function drawExercises(r, xs) {
  const box = $("re-exercises"); box.replaceChildren();
  if (!xs.length) {
    box.append(el("div", "placeholder", "Nothing stands out to fix in this answer. Retry it to check it holds up, or practice a new question."));
    return;
  }
  let n = 0;
  xs.forEach((x, i) => {
    const featured = i === 0 && !x.optional;
    if (!x.optional) n++;
    const skill = skillOf(x.item && x.item.kind);
    const c = el("article", "exercise compact" + (featured ? " featured" : "") + (x.optional ? " optional" : "") + (skill ? " skill-" + skill : ""));
    const head = el("div", "ex-head");
    if (!x.optional) head.append(el("span", "ex-num", String(n)));
    head.append(el("span", "kind", x.kind + (x.optional ? " · optional" : "") + (featured ? " · start here" : "")));
    c.append(head, el("h3", "", x.title));
    if (x.followup) c.append(el("blockquote", "ask", "“" + x.followup.question_text + "”"));
    if (x.text) c.append(el("p", "small muted", x.text));
    if (x.goalText) c.append(el("div", "goal", "Goal: " + x.goalText));
    const b = el("button", "btn" + (featured ? " primary" : ""), "✓ " + x.cta); b.type = "button";
    b.addEventListener("click", () => startRetry(r, x));
    c.append(b);
    const d = !x.optional && x.metric ? drillForMetric(x.metric.key) : null;
    if (d) {
      const link = el("button", "btn link ex-drill", "Or practice it as a drill: " + d.short + " →"); link.type = "button";
      link.addEventListener("click", () => { drillSel = { track: d.track, id: d.id, prompt: 0 }; show("drills"); });
      c.append(link);
    }
    box.append(c);
  });
}

// "Why this one": the evidence from this answer, so the exercise is about what the user actually did.
function whyBlock(r, x) {
  const box = el("div", "why");
  box.append(el("span", "why-h", "Why this one"));
  const a = r.audio || {}, mt = a.metrics || {}, m = measures(r);
  const key = x.metric && x.metric.key;
  if (key === "filler_count" || key === "fillers_per_min") {
    const t = fillerTranscript(a);
    if (t) box.append(t);
    box.append(el("span", "small muted", (m.filler_count ?? "—") + " fillers in " + fmt(m.duration_s, 0) + " s" +
      (m.fillers_per_min !== null ? " · " + fmt(m.fillers_per_min, 1) + " per minute" : "")));
  } else if (key === "long_pause_count" || key === "pause_count") {
    const spans = (mt.pauses || []).filter((p) => key === "pause_count" || p.long).map((p) => [p.start, p.end]);
    box.append(clipStrip(m.duration_s, spans, "pause"));
    box.append(el("span", "small muted", spans.length + " long pause" + (spans.length === 1 ? "" : "s") + ": " +
      spans.map((s) => fmt(s[0], 0) + "–" + fmt(s[1], 0) + " s").join(", ")));
  } else if (key === "lookaway" || key === "gaze_on_camera") {
    const W = (r.visual && r.visual.windows) || [];
    const spans = W.filter((w) => w.face_visible && num(w.gaze_on_camera_ratio) !== null && w.gaze_on_camera_ratio < 0.5).map((w) => [w.start, w.end]);
    const dur = W.length ? W[W.length - 1].end : m.duration_s;
    box.append(clipStrip(dur, spans, "away"));
    box.append(el("span", "small muted", "Shaded: stretches where you were mostly looking away. Longest: about " + Math.round(m.lookaway.seconds) + " s."));
  } else if (key === "duration_s") {
    box.append(el("span", "small", "Your answer ran " + clock(m.duration_s || 0) + ". Interviewers usually want the short version first; they'll ask for more."));
  } else if (key === "speaking_rate_wpm") {
    box.append(el("span", "small", "You spoke at " + fmt(m.speaking_rate_wpm, 0) + " words per minute; 120–160 is easiest to follow."));
  } else if (x.dim) {
    const ev = r.evaluation || {}, g = graded(r) || {};
    const rubric = (ev.rubric || {})[x.dim];
    if (rubric) box.append(el("p", "small", "What the grader looks for: " + rubric));
    (g.evidence || []).filter((e) => e.dimension === x.dim).slice(0, 2).forEach((e) => {
      const q = el("blockquote", "quote");
      q.append(el("span", "", "“" + e.quote + "”"));
      if (e.explanation) q.append(el("span", "small muted", e.explanation));
      box.append(q);
    });
    if (box.childNodes.length === 1) return null;
  } else return null;
  return box;
}

// The transcript with fillers highlighted; long answers keep only the stretches around them.
function fillerTranscript(a) {
  const words = a.words || [];
  if (!words.length) return null;
  const starts = ((a.metrics || {}).filler_words || []).map((f) => f.start);
  const isFiller = (w) => starts.some((s) => Math.abs(s - w.start) < 0.05) || /^(um+|uh+|erm|uhm)[,.…!?]*$/i.test(w.word.trim());
  const flags = words.map(isFiller);
  const keep = words.map((_, i) => words.length <= 60 || flags.slice(Math.max(0, i - 6), i + 7).some(Boolean));
  const p = el("p", "transcript small");
  let gap = false;
  words.forEach((w, i) => {
    if (!keep[i]) { if (!gap) p.append(document.createTextNode(" … ")); gap = true; return; }
    gap = false;
    p.append(flags[i] ? el("mark", "", w.word) : document.createTextNode(w.word));
    p.append(document.createTextNode(" "));
  });
  return p;
}

// A bar the length of the clip with the given [start, end] spans shaded.
function clipStrip(duration, spans, cls) {
  const total = num(duration) || Math.max(1, ...spans.map((s) => s[1]));
  const strip = el("div", "clip");
  spans.forEach(([s, e]) => {
    const b = el("i", cls);
    b.style.left = (100 * s / total) + "%"; b.style.width = Math.max(1, 100 * (e - s) / total) + "%";
    strip.append(b);
  });
  const axis = el("div", "clip-axis mono small muted");
  axis.append(el("span", "", "0:00"), el("span", "", clock(total)));
  const wrap = el("div", "clip-wrap"); wrap.append(strip, axis);
  return wrap;
}

// Where you are now against the goal zone, on one horizontal scale.
function goalMeter(x) {
  const g = x.goal, metric = x.metric, base = num(g.baseline);
  const lo = Array.isArray(g.target) ? g.target[0] : num(g.target), hi = Array.isArray(g.target) ? g.target[1] : lo;
  if (lo === null || base === null) return null;
  let min = 0, max = Math.max(base, hi) * 1.3 || 1;
  if (metric.key.startsWith("score:") || metric.key === "score_mean") { min = 1; max = 5; }
  if (metric.key === "gaze_on_camera") max = 1;
  if (g.op === "between") { min = Math.min(base, lo) * 0.8; max = Math.max(base, hi) * 1.15; }
  const at = (v) => Math.min(100, Math.max(0, 100 * (v - min) / (max - min)));
  const op = String(g.op);
  const zone = op === "between" ? [lo, hi] : /^(<|lt|<=|le|lte)$/.test(op) ? [min, lo] : /^(>|gt|>=|ge|gte)$/.test(op) ? [lo, max] : [lo, lo];
  const m = el("div", "meter");
  m.setAttribute("role", "img");
  m.setAttribute("aria-label", "Now " + metric.f(base) + "; goal " + goalText(g, g.area));
  const track = el("div", "meter-track");
  const z = el("i", "meter-zone"); z.style.left = at(zone[0]) + "%"; z.style.width = Math.max(1.5, at(zone[1]) - at(zone[0])) + "%";
  const dot = el("i", "meter-now"); dot.style.left = at(base) + "%";
  track.append(z, dot);
  const labels = el("div", "meter-labels small");
  const place = (span, p) => { span.style.left = Math.min(88, Math.max(12, p)) + "%"; return span; };
  const nowAt = at(base), zoneAt = (at(zone[0]) + at(zone[1])) / 2;
  const goalAt = Math.abs(zoneAt - nowAt) < 22 ? (zoneAt < nowAt ? nowAt - 24 : nowAt + 24) : zoneAt;
  labels.append(place(el("span", "now", "now " + metric.f(base)), nowAt), place(el("span", "target", "goal"), goalAt));
  m.append(track, labels);
  return m;
}

function renderFace(v, W, visible) {
  const flags = $("re-flags"); flags.replaceChildren();
  const qf = v.quality_flags || [];
  const tips = qualityTips(qf, W);
  if (!tips.length) flags.append(el("span", "chip soft", "No video quality issues"));
  else {
    const list = el("ul", "quality-tips");
    tips.forEach((t) => {
      const li = el("li");
      li.append(el("strong", "", "⚠ " + t.label + (t.share ? " · " + pct(t.share) + " of the video" : "")));
      if (t.tip) li.append(el("span", "small", t.tip));
      list.append(li);
    });
    flags.append(list, el("span", "small muted", "Eye-contact numbers are less certain with these issues. The live hints on the record page warn you about lighting before you start."));
  }
  $("t-gaze").textContent = pct(mean(visible.map((w) => w.gaze_on_camera_ratio)));
  $("t-face").textContent = visible.length + " of " + W.length;
  const pose = (k) => median(W.map((w) => (w.head_pose ? w.head_pose[k] : null)));
  const yaw = pose("yaw");
  $("t-pose").textContent = yaw === null ? "—" : "yaw " + fmt(yaw, 1) + "° · pitch " + fmt(pose("pitch"), 1) + "° · roll " + fmt(pose("roll"), 1) + "°";

  const tl = $("timeline"); tl.replaceChildren();
  const rows = $("rows"); rows.replaceChildren();
  W.forEach((w) => {
    const label = fmt(w.start, 1) + "–" + fmt(w.end, 1) + " s";
    const wf = w.quality_flags || [];
    const flagged = wf.some((f) => f !== "ok");
    const g = num(w.gaze_on_camera_ratio);
    const cell = el("div", "cell" + (g === null ? " null" : g < 0.5 ? " low" : ""));
    cell.title = label + (g === null ? " · face not visible" : " · " + pct(g) + " on camera") + (flagged ? " · " + wf.join(", ") : "");
    if (g === null) cell.textContent = "—";
    else { const b = el("div", "b"); b.style.height = Math.max(3, Math.round(g * 100)) + "%"; cell.append(b); }
    if (flagged) cell.append(el("span", "f"));
    tl.append(cell);

    const p = w.head_pose, tr = el("tr");
    const add = (text, isNa) => tr.append(el("td", isNa ? "na" : "", text));
    add(label);
    add(w.face_visible ? "yes" : "no", !w.face_visible);
    add(fmt(g, 2), g === null);
    add(p ? fmt(p.yaw, 1) + " / " + fmt(p.pitch, 1) + " / " + fmt(p.roll, 1) : "—", !p);
    add(fmt(w.expression_variation, 2), num(w.expression_variation) === null);
    add(wf.join(", "));
    rows.append(tr);
  });
}

// Before/after for a retry: GET /sessions/{id} returns the chain first → … → this one.
const COMPARE = [
  ["score_mean", "Content score", (x) => fmt(x, 1) + " / 5", "higher"],
  ["duration_s", "Length", (x) => fmt(x, 0) + " s", null],
  ["speaking_rate_wpm", "Pace", (x) => fmt(x, 0) + " wpm", "target"],
  ["fillers_per_min", "Fillers per minute", (x) => fmt(x, 1), "lower"],
  ["long_pause_count", "Long pauses", (x) => fmt(x, 0), "lower"],
  ["gaze_on_camera", "Eye contact", pct, "higher"],
];
// The headline after an exercise: did the new answer meet the goal?
function goalHero(line, r) {
  const hero = $("goal-hero");
  hero.hidden = !line || !resultExercise;
  if (hero.hidden) return;
  const x = resultExercise, state = line.met === true ? "met" : line.met === false ? "missed" : "na";
  hero.className = "goal-hero " + state;
  $("goal-badge").textContent = state === "met" ? "✓" : state === "missed" ? "↻" : "?";
  $("goal-kind").textContent = x.drill ? x.kind + " · " + x.title : x.kind + " exercise · " + x.title;
  const after = x.drill ? nextDrill(x.drill) : null;
  $("goal-next").textContent = x.drill ? (after ? "Next drill: " + after.short + " →" : "Back to drills") : "See your next exercise";
  $("goal-head").textContent = state === "met" ? "Goal met. Nice work." : state === "missed" ? "Not yet." : "We couldn't measure this one.";
  const before = num(x.goal.baseline), now = line.now;
  let sub = state === "met" ? "Lock it in: do it once more on a new question, or move to your next exercise." : "";
  if (state === "missed" && before !== null && now !== null) {
    const towards = Math.abs(now - (Array.isArray(x.goal.target) ? (x.goal.target[0] + x.goal.target[1]) / 2 : x.goal.target)) <
      Math.abs(before - (Array.isArray(x.goal.target) ? (x.goal.target[0] + x.goal.target[1]) / 2 : x.goal.target));
    if (towards) $("goal-head").textContent = "Not yet, but closer.";
    sub = towards ? "You moved in the right direction. One more try?" : "Read the tips once more and give it another go.";
  } else if (state === "na") sub = "This answer didn't include what the goal measures (for example, no face or no speech was found).";
  $("goal-sub").textContent = sub;
  // the change, big: "4.2 → 1.1 fillers per minute"
  const m = line.metric;
  const showDelta = before !== null && now !== null && m;
  $("goal-delta").hidden = !showDelta;
  if (showDelta) {
    $("goal-from").textContent = m.f(before); $("goal-to").textContent = m.f(now);
    $("goal-what").textContent = m.label;
  }
  celebrate(state === "met");
  $("goal-again").hidden = state === "met";
  $("goal-next").hidden = state !== "met";
}
// A short burst of confetti around the badge when a goal is met (none with reduced motion).
const BURST_COLORS = ["var(--c-content)", "var(--c-speech)", "var(--c-eye)", "var(--good)", "#FFD27A"];
function celebrate(on) {
  const burst = $("goal-burst"); burst.replaceChildren();
  $("goal-hero").classList.toggle("celebrate", on);
  if (!on || REDUCED_MOTION) return;
  for (let i = 0; i < 18; i++) {
    const p = el("i");
    const a = (i / 18) * 2 * Math.PI, d = 46 + (i % 3) * 18;
    p.style.setProperty("--dx", Math.round(Math.cos(a) * d) + "px");
    p.style.setProperty("--dy", Math.round(Math.sin(a) * d) + "px");
    p.style.setProperty("--rot", (i * 47) % 360 + "deg");
    p.style.background = BURST_COLORS[i % BURST_COLORS.length];
    p.style.animationDelay = (i % 4) * 40 + "ms";
    burst.append(p);
  }
}
$("goal-again").addEventListener("click", () => {
  if (!lastResult || !resultExercise) return;
  if (resultExercise.drill) return startDrill(drillById(resultExercise.drill), resultExercise.promptIndex || 0);
  if (resultExercise.round && round && round.followup) return startRoundFollowup();
  const now = goalCheck(resultExercise.goal, lastResult)[0];
  const item = { ...resultExercise.item, baseline: now && now.now !== null ? now.now : resultExercise.goal.baseline };
  startRetry(lastResult, fromFollowup(item, lastResult));
});
$("goal-next").addEventListener("click", () => {
  if (resultExercise && resultExercise.drill) {
    const after = nextDrill(resultExercise.drill);
    if (after) drillSel = { track: after.track, id: after.id, prompt: 0 };
    return show("drills");
  }
  $("re-exercises").scrollIntoView({ behavior: "smooth", block: "center" });
});

async function loadComparison(r, saved) {
  const box = $("re-compare");
  box.hidden = true;
  const goalBox = $("re-goal-check"); goalBox.replaceChildren();
  const lines = goalCheck(resultGoal, r);
  lines.forEach((l) => {
    const d = el("div", "goal-line " + (l.met === true ? "met" : l.met === false ? "missed" : ""));
    d.append(el("span", "mark", l.met === true ? "✓ met" : l.met === false ? "○ not yet" : "– n/a"), el("span", "", l.text));
    goalBox.append(d);
  });
  goalHero(lines[0], r);
  if (lines.length) box.hidden = false;
  $("cmp-rows").replaceChildren();
  $("cmp-h").hidden = true; $("cmp-table").hidden = true;      // only for retries with a first attempt
  const isRetry = (r.history && r.history.parent_session_id) || (saved && saved.session && saved.session.parent_session_id);
  if (!isRetry || r.sample) return;
  let attempts = saved && saved.attempts;
  if (!attempts) {
    try { attempts = (await request("/sessions/" + encodeURIComponent(r.session_id))).attempts; }
    catch { return; }
  }
  if (lastResult !== r || !attempts || attempts.length < 2) return;
  const first = attempts[0], now = attempts[attempts.length - 1];
  $("re-attempt").hidden = false; $("re-attempt").textContent = "attempt " + attempts.length;
  COMPARE.forEach(([k, label, f, better]) => {
    const a = num(first[k]), b = num(now[k]);
    if (a === null && b === null) return;
    const tr = el("tr");
    tr.append(el("td", "text", label), el("td", a === null ? "na" : "", a === null ? "—" : f(a)), el("td", b === null ? "na" : "", b === null ? "—" : f(b)));
    const v = verdict(better, a, b, k);
    tr.append(el("td", v.cls, v.text));
    $("cmp-rows").append(tr);
  });
  $("cmp-h").hidden = false; $("cmp-table").hidden = false;
  box.hidden = false;
}

$("re-retry").addEventListener("click", () => { if (lastResult) startRetry(lastResult, { title: "Retry this question", goal: null }); });

// "Try a different question": a new question you haven't answered in this tab, straight to Record. In order:
// the rest of Home's list, a new one for the role (JD + résumé on Home), the interviewer's follow-up to this
// answer; otherwise Home's "Type a question" card.
async function anotherQuestion() {
  const r = lastResult, btn = $("re-another"), status = $("re-another-status");
  const seen = new Set(answeredTexts);
  const cur = r && questionOf(r);
  if (cur) seen.add(cur.question_text);
  const fresh = (qs) => qs.find((x) => x && x.question_text && !seen.has(x.question_text));
  let q = fresh(homeQs), label = "";
  const jd = $("jd").value.trim(), cv = $("cv").value.trim();
  if (!q && jd && cv) {
    btn.disabled = true; status.textContent = "Finding a question for your role… this can take a minute";
    try {
      const j = await request("/questions", { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ job_description: jd, resume_text: cv, num_questions: 4,
          company_specific: $("company-mode").checked, company: $("company").value }) });
      homeQs = homeQs.concat(j.questions || []);
      q = fresh(j.questions || []);
      if (q) label = "A new question for your role";
    } catch { /* fall through */ }
    finally { btn.disabled = false; status.textContent = ""; }
    if (lastResult !== r) return;
  }
  if (!q) {
    const g = r ? graded(r) : null, follow = g && g.recommended_follow_up;
    if (follow && !seen.has(follow)) { q = { question_id: "", question_text: follow }; label = "The interviewer's follow-up"; }
  }
  if (q) {
    resetAnswer();
    pickQuestion(q);
    if (label) $("q-chosen-label").textContent = label;
    return;
  }
  show("practice");
  openOption("opt-own", true); openOption("opt-jd", false);
  $("own-q").value = "";
  $("opt-own").scrollIntoView({ behavior: REDUCED_MOTION ? "auto" : "smooth", block: "start" });
  $("own-q").focus({ preventScroll: true });
}
$("re-another").addEventListener("click", anotherQuestion);
$("re-progress").addEventListener("click", () => show("progress"));
$("results-back").addEventListener("click", () => show(resultsFrom));
$("dl").addEventListener("click", () => {
  if (!lastResult) return;
  const { _created_at: _ignored, ...plain } = lastResult;
  const url = URL.createObjectURL(new Blob([JSON.stringify(plain, null, 2)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url; a.download = (lastResult.session_id || "result") + ".json";
  document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
});

/* ================= Targeted drills (drills.js) ================= */
// Progress per drill lives in this browser only: {id: {met, last, at}}. The answers themselves are
// saved to the history like any other answer.
let drillSel = null;               // {track, id, prompt}
function drillProgress() {
  try { return JSON.parse(store.get("grc_drills") || "{}") || {}; } catch { return {}; }
}
function saveDrillResult(id, line) {
  if (!line) return;
  const all = drillProgress(), prev = all[id] || {};
  all[id] = { met: prev.met === true || line.met === true, tried: true, last: line.now ?? prev.last ?? null, at: new Date().toISOString() };
  store.set("grc_drills", JSON.stringify(all));
}
// Drills that fit the latest answer's weak spots.
function suggestedDrills() {
  if (!lastResult) return [];
  const ids = new Set();
  localFollowups(lastResult).forEach((x) => {
    const d = x.goal ? drillForMetric(metricOf(x.goal, x.area).key) : null;
    if (d) ids.add(d.id);
  });
  return [...ids].map(drillById);
}
function startDrill(drill, promptIndex = 0) {
  if (!drill) return;
  const last = (drillProgress()[drill.id] || {}).last;
  const x = drillExercise(drill, promptIndex, last, drillPool);
  resetAnswer();
  question = x.question;
  setRetry({ parent: "", exercise: x, result: null, question: x.question, attempt: 1, when: "", drill: drill.id, promptIndex });
  show("retry");
}
function renderDrills() {
  const progress = drillProgress(), sugg = suggestedDrills();
  if (!drillSel) {
    const d = sugg[0] || TRACKS[0].drills[0];
    drillSel = { track: d.track || TRACKS.find((t) => t.drills.includes(d)).id, id: d.id, prompt: 0 };
  }
  const track = TRACKS.find((t) => t.id === drillSel.track) || TRACKS[0];
  const d = drillById(drillSel.id) || drillById(track.drills[0].id);
  const x = drillExercise(d, drillSel.prompt, (progress[d.id] || {}).last, drillPool);
  const p = progress[d.id];

  $("dr-crumb").textContent = d.trackName;
  const hero = document.querySelector("#view-drills .drill-hero");
  if (hero) hero.dataset.skill = { star: "content", delivery: "speech", presence: "eye" }[track.id] || "";
  $("dr-badge").textContent = "Drill " + d.n + " of " + d.of;
  $("dr-status").hidden = !p;
  $("dr-status").textContent = p ? (p.met ? "✓ goal met" : "tried, goal not met yet") : "";
  $("dr-title").textContent = d.title;
  $("dr-summary").textContent = d.summary;
  $("dr-weak").textContent = d.weak.text.startsWith("“") ? d.weak.text : "“" + d.weak.text + "”";
  $("dr-weak-why").textContent = "Why: " + d.weak.why;
  $("dr-strong").textContent = "“" + d.strong.text + "”";
  $("dr-strong-why").textContent = "Why: " + d.strong.why;
  $("dr-prompt").textContent = "“" + x.question.question_text + "”";
  $("dr-goal").textContent = "Goal: " + x.goalText;
  renderBankRow(x);

  const tabs = $("dr-tracks"); tabs.replaceChildren();
  TRACKS.forEach((t) => {
    const b = el("button", "", t.name); b.type = "button";
    b.setAttribute("role", "tab"); b.setAttribute("aria-selected", String(t.id === track.id));
    b.addEventListener("click", () => { drillSel = { track: t.id, id: t.drills[0].id, prompt: 0 }; renderDrills(); });
    tabs.append(b);
  });
  $("dr-track-blurb").textContent = track.blurb;
  const list = $("dr-list"); list.replaceChildren();
  track.drills.forEach((t, i) => {
    const st = progress[t.id], li = el("li", st ? (st.met ? "met" : "tried") : "");
    const b = el("button"); b.type = "button";
    if (t.id === d.id) b.setAttribute("aria-current", "true");
    b.append(el("span", "mark-dot", st ? (st.met ? "✓" : "○") : ""), el("span", "", (i + 1) + ". " + t.short));
    if (sugg.some((s) => s.id === t.id)) b.append(el("span", "sugg", "suggested"));
    b.addEventListener("click", () => { drillSel = { track: track.id, id: t.id, prompt: 0 }; renderDrills(); });
    li.append(b); list.append(li);
  });
  const others = sugg.filter((s) => s.track !== track.id);
  $("dr-suggest").hidden = !others.length;
  $("dr-suggest-list").replaceChildren(...others.map((s) => {
    const b = el("button", "btn link small", s.trackName + ": " + s.short + " →"); b.type = "button";
    b.style.alignSelf = "flex-start";
    b.addEventListener("click", () => { drillSel = { track: s.track, id: s.id, prompt: 0 }; renderDrills(); });
    return b;
  }));
}
/* Drill prompts from the question bank. POST /questions needs a job description and résumé (the ones on
   Home, or saved in learner memory); its questions become a pool that every drill picks from by competency.
   The pool is kept in localStorage grc_drill_pool so it isn't fetched again on every visit. */
let drillPool = (() => { try { return (JSON.parse(store.get("grc_drill_pool") || "null") || {}).questions || []; } catch { return []; } })();
function roleInputs() {
  const p = (memory && memory.profile) || {};
  const jd = $("jd").value.trim() || p.job_description || "", cv = $("cv").value.trim() || p.resume_text || "";
  return jd && cv ? { jd, cv } : null;
}
function renderBankRow(x) {
  const src = $("dr-source"), link = $("dr-source-link");
  src.className = "small" + (x.fromBank ? " from-bank" : "");
  src.textContent = x.fromBank ? "✓ From the question bank, picked for your role" : drillPool.length
    ? "A practice prompt we wrote (the bank questions are earlier in ↻ Another prompt)"
    : "A practice prompt we wrote. Get real interview questions for your role from the bank instead:";
  link.hidden = !(x.fromBank && x.question.source_url && /^https:\/\//.test(x.question.source_url));
  if (!link.hidden) link.href = x.question.source_url;
  $("dr-bank").hidden = false;
  $("dr-bank").textContent = drillPool.length ? "↻ New questions from the bank" : "Get questions for your role from the bank";
}
$("dr-bank").addEventListener("click", async () => {
  const err = $("dr-bank-err"); err.hidden = true;
  const role = roleInputs();
  if (!role) {
    err.textContent = "The bank picks questions from your job description and résumé. Paste them on Home (Match a question to a job) first.";
    err.hidden = false; return;
  }
  $("dr-bank").disabled = true; $("dr-bank-status").hidden = false;
  try {
    const exclude = [...(round ? round.questions.map((q) => q.question_id) : []), ...drillPool.map((q) => q.question_id)];
    const j = await request("/questions", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ job_description: role.jd, resume_text: role.cv, num_questions: 6, exclude_question_ids: exclude }) });
    const qs = (j.questions || []).filter((q) => q.question_text).map((q) => ({ question_id: q.question_id || "",
      question_text: q.question_text, competencies: q.competencies || [], question_type: q.question_type || "", source_url: q.source_url || "" }));
    if (!qs.length) throw new Error("The bank didn't return any questions for this role.");
    drillPool = qs;
    store.set("grc_drill_pool", JSON.stringify({ questions: qs, at: new Date().toISOString() }));
    if (drillSel) drillSel.prompt = 0;
    renderDrills();
  } catch (e) {
    err.textContent = e.status === 502 ? "The question bank is unavailable right now; the written prompts still work." : e.message;
    err.hidden = false;
  } finally { $("dr-bank").disabled = false; $("dr-bank-status").hidden = true; }
});
$("dr-shuffle").addEventListener("click", () => { if (drillSel) { drillSel.prompt += 1; renderDrills(); } });
$("dr-start").addEventListener("click", () => { if (drillSel) startDrill(drillById(drillSel.id), drillSel.prompt); });

/* ================= Progress: GET /progress + GET /sessions ================= */
const METRICS = {
  score_mean: { label: "Content score", f: (x) => fmt(x, 1) + " / 5" },
  speaking_rate_wpm: { label: "Speaking rate", f: (x) => fmt(x, 0) + " wpm", band: [120, 160] },
  fillers_per_min: { label: "Fillers per minute", f: (x) => fmt(x, 1) },
  long_pause_count: { label: "Long pauses", f: (x) => fmt(x, 0) },
  gaze_on_camera: { label: "Eye contact", f: pct, max: 1 },
};
let progressSeq = 0;
async function loadProgress() {
  const seq = ++progressSeq;
  $("pg-loading").hidden = false; $("pg-err").hidden = true; $("pg-empty").hidden = true;
  $("pg-metrics").replaceChildren(); $("pg-history").hidden = true;
  let prog, list;
  try {
    [prog, list] = await Promise.all([request("/progress"), request("/sessions")]);
  } catch (e) {
    if (seq !== progressSeq) return;
    $("pg-loading").hidden = true;
    $("pg-err").textContent = e.status === 503 ? "Your history is unavailable right now. Your answers still get feedback; try this page again later." : e.message;
    $("pg-err").hidden = false;
    return;
  }
  if (seq !== progressSeq) return;
  $("pg-loading").hidden = true;
  const rows = list.sessions || [];
  $("pg-sub").textContent = rows.length ? rows.length + " saved answer" + (rows.length === 1 ? "" : "s") + " in this browser." : "How your answers change across sessions in this browser.";
  if (!rows.length) { $("pg-empty").hidden = false; return; }
  Object.entries(METRICS).forEach(([k, def]) => $("pg-metrics").append(metricCard(def, (prog.metrics || {})[k])));
  renderHistory(rows);
}

function metricCard(def, m) {
  const skill = skillOf(Object.keys(METRICS).find((k) => METRICS[k] === def));
  const card = el("div", "metric" + (skill ? " skill-" + skill : ""));
  card.append(el("span", "muted", def.label));
  const series = (m && m.series) || [];
  if (!series.length) {
    card.append(el("span", "v", "—"), el("span", "trend muted", "No measurements yet"));
    return card;
  }
  card.append(el("span", "v", def.f(m.latest)));
  card.append(sparkline(series.map((p) => p.value), def));
  let text, cls = "muted";
  if (series.length === 1) text = "One session so far";
  else {
    const v = verdict(m.better, m.first, m.latest, Object.keys(METRICS).find((k) => METRICS[k] === def));
    text = def.f(m.first) + " → " + def.f(m.latest) + " over " + series.length + " sessions";
    if (v.cls) { cls = v.cls; text += " · " + (v.cls === "better" ? "improving" : "slipping"); }
  }
  card.append(el("span", "trend " + cls, text));
  if (def.band) card.append(el("span", "small muted", "Shaded: easy-to-follow range " + def.band[0] + "–" + def.band[1]));
  return card;
}

function sparkline(values, def) {
  const NS = "http://www.w3.org/2000/svg", w = 200, h = 48, pad = 5;
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 " + w + " " + h); svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("role", "img"); svg.setAttribute("aria-label", def.label + ": " + values.map((x) => def.f(x)).join(", "));
  let lo = Math.min(...values), hi = Math.max(...values);
  if (def.band) { lo = Math.min(lo, def.band[0]); hi = Math.max(hi, def.band[1]); }
  if (def.max) { lo = 0; hi = Math.max(hi, def.max); }
  if (hi - lo < 1e-9) { hi += 1; lo -= 1; }
  const y = (v) => h - pad - ((v - lo) / (hi - lo)) * (h - 2 * pad);
  const x = (i) => (values.length === 1 ? w / 2 : pad + (i * (w - 2 * pad)) / (values.length - 1));
  if (def.band) {
    const band = document.createElementNS(NS, "rect");
    band.setAttribute("class", "band"); band.setAttribute("x", 0); band.setAttribute("width", w);
    band.setAttribute("y", y(def.band[1])); band.setAttribute("height", Math.max(1, y(def.band[0]) - y(def.band[1])));
    svg.append(band);
  }
  const line = document.createElementNS(NS, "polyline");
  line.setAttribute("class", "spark"); line.setAttribute("vector-effect", "non-scaling-stroke");
  line.setAttribute("points", values.map((v, i) => x(i) + "," + y(v)).join(" "));
  svg.append(line);
  const dot = document.createElementNS(NS, "circle");
  dot.setAttribute("class", "spark-dot"); dot.setAttribute("r", 3.5);
  dot.setAttribute("cx", x(values.length - 1)); dot.setAttribute("cy", y(values[values.length - 1]));
  svg.append(dot);
  return svg;
}

function renderHistory(rows) {
  const tb = $("hist-rows"); tb.replaceChildren();
  rows.forEach((s) => {
    const tr = el("tr", s.parent_session_id ? "retry" : "");
    const qcell = el("td", "text");
    const qt = s.question_text || (s.question_id ? s.question_id : "No question");
    qcell.textContent = qt.length > 80 ? qt.slice(0, 77) + "…" : qt;
    qcell.title = qt;
    if (s.parent_session_id) qcell.prepend(el("span", "tag", "retry"), document.createTextNode(" "));
    const cell = (v, f) => el("td", num(v) === null ? "na" : "", num(v) === null ? "—" : f(v));
    tr.append(el("td", "", when(s.created_at)), qcell, cell(s.score_mean, (x) => fmt(x, 1)), cell(s.speaking_rate_wpm, (x) => fmt(x, 0)),
      cell(s.fillers_per_min, (x) => fmt(x, 1)), cell(s.gaze_on_camera, pct));
    const open = el("button", "btn small-btn", "Open"); open.type = "button";
    open.setAttribute("aria-label", "Open answer from " + when(s.created_at));
    open.addEventListener("click", () => reopen(s.session_id, open));
    const td = el("td"); td.append(open); tr.append(td);
    tb.append(tr);
  });
  $("pg-history").hidden = false;
}

async function reopen(sid, btn) {
  btn.disabled = true; btn.textContent = "Opening…";
  try {
    const j = await request("/sessions/" + encodeURIComponent(sid));
    if (!j.result) throw new Error("The full result for this answer is no longer stored; only its scores are in your history.");
    resultGoal = null; resultExercise = null;
    openResult(j.result, j, "progress");
  } catch (e) {
    $("pg-err").textContent = e.message; $("pg-err").hidden = false;
  } finally { btn.disabled = false; btn.textContent = "Open"; }
}
$("pg-practice").addEventListener("click", () => show("practice"));

/* ================= Settings ================= */
$("forget").addEventListener("click", async () => {
  if (!window.confirm("Delete every saved answer from this browser's history? This can't be undone.")) return;
  const s = $("forget-status"); s.textContent = "Deleting…";
  try {
    const j = await request("/sessions", { method: "DELETE" });
    s.textContent = j.deleted ? "Deleted " + j.deleted + " saved answer" + (j.deleted === 1 ? "" : "s") + "." : "There was nothing to delete.";
  } catch (e) { s.textContent = "Couldn't delete: " + e.message; }
});
async function withdraw(body, statusEl) {
  statusEl.textContent = "Withdrawing…";
  try {
    const j = await request("/consent/withdraw", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    statusEl.textContent = j.withdrawn_sessions
      ? "Done: consent withdrawn and measurements deleted for " + j.withdrawn_sessions + " calibration" + (j.withdrawn_sessions === 1 ? "" : "s") + "."
      : "Nothing to withdraw: no calibrations with consent were found.";
  } catch (e) { statusEl.textContent = "Couldn't withdraw: " + e.message; }
}
$("withdraw").addEventListener("click", () => withdraw({ client_id: clientId() }, $("withdraw-status")));
$("withdraw-code").addEventListener("click", () => {
  const code = $("code-in").value.trim().toLowerCase();
  if (!/^[0-9a-f]{64}$/.test(code)) { $("withdraw-code-status").textContent = "A withdrawal code is 64 characters, 0–9 and a–f."; return; }
  withdraw({ withdraw_code: code }, $("withdraw-code-status"));
});

/* ---------- start ---------- */
selectTab("record");
showCode();
loadMemory();
restoreRound();
show("practice");
