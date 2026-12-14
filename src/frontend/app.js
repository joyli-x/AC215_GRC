// InterviewLens page: Home → Record → Results (with next steps) → Follow-up (retry) → Progress.
// Talks only to api-service, through nginx at /api (see nginx.conf and docs/DESIGN.md §6).
import {
  num, mean, median, fmt, pct, pretty, qualityTips, prepPhase, thinkSeconds, reviewMoments,
  PACE, paceSeries, paceSummary, findHedges, hedgeCounts,
  clock, when, questionOf, NOT_GRADED, notGradedReason, graded,
  measures, localFollowups, serverFollowups, keptOnServer, goalCheck, goalText, STAR, fromFollowup,
  verdict, metricOf, skillOf, noExercisesText,
  fallsBackToQuestions, roundMemoryDeleted, ROUND_MEMORY_DELETED_TEXT, roundFallbackNote, ROUNDS_NEED_COOKIES_TEXT, CALIBRATION_NEEDS_COOKIES_TEXT, historyNote, forgetText,
  memoryTooLarge, notCountedText,
  calibrationStillMeasured, calibrationRetryable, serverBusy, BUSY_RETRIES, busyWaitSeconds, busyWaitText,
  noIdentity, identityText, fromRag, followupRoundGone, FOLLOWUP_BANK_CHANGED_TEXT, mergeAnswered,
  profileTooLong, healthSummary, uploadStep, videoType, questionKey, sameExercise,
  uploadRoute, uploadNotFound, uploadLost, uploadAlreadyAnalyzed, analysisFailure, analysisMayFinish, MAX_VIDEO_S, videoTooLong, recordingStoppedText,
  sessionIdProblem, recordingShare, liveHintsOffText, withdrawCode, addWithdrawCode, withdrawCodesFrom, withdrawnText,
  QUESTION_BANK, pickFresh, answerNotes,
} from "./logic.js";
import { TRACKS, drillById, nextDrill, drillExercise, drillForMetric } from "./drills.js";
import { STEPS, analysisProgress, WAIT_TIPS } from "./progress.js";
import { startLiveGaze } from "./live-gaze.js";

const $ = (id) => document.getElementById(id);
const API = (document.querySelector('meta[name="api-base"]')?.content ?? "/api").replace(/\/$/, "");
const api = (path) => API + path;
const EXT = [".mp4", ".mov", ".webm", ".mkv", ".avi"];
const MAX_MB = 500;
const MAX_REC_S = 180;          // in-page recording stops itself here (well under logic.js MAX_VIDEO_S, 10 min)
// Recorder bitrate caps: a 3-minute answer stays under 30 MB, small enough even without the direct upload.
const REC_BITS = { videoBitsPerSecond: 1_200_000, audioBitsPerSecond: 96_000 };
const REDUCED_MOTION = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

let file = null, fileSource = "", job = null, attemptId = "", attemptFor = null;
let prep = null;              // {t0, thinkS, timer} during think time / countdown before recording
let fileSeconds = null;        // the answer's length when known: sizes the progress estimates
let question = null;           // {question_id, question_text, company_context?} or null: what /analyze sends
let picked = null;             // the question chosen on the Practice page (a retry borrows `question`)
let retry = null;              // {parent, question, exercise, when} while preparing a retry
let lastResult = null, resultGoal = null, resultExercise = null;
let goalFresh = false, resultTry = null;   // the goal popup is still to show; which try this answer was
const answeredTexts = new Set(); // questions answered in this tab: "Try a different question" skips them
let homeQs = [];                 // questions shown on Home or fetched for "Try a different question"
let current = "practice", trail = [];   // the pages behind this one, oldest first: Back on Progress, Settings, Drills
let resultsFrom = "practice";                       // where Results' Back button goes

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = text;
  return e;
}

/* ---------- who this browser is: api-service's HttpOnly cookie (no account; only its hash is stored) ----------
   History, practice memory, rounds and consent all belong to that one cookie. Same-origin requests send it on
   their own; the page never sees it. GET /me gives a short pseudonym for Settings. */
const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode: keep it on screen only */ } },
};
try { localStorage.removeItem("grc_client_id"); } catch { /* no storage */ }   // the old id, replaced by the cookie
// Cookies off: each request is a new browser to api-service, so history and practice memory aren't kept, a direct
// upload can't be found by the /analyze after it (runAnalysis), and a round or a calibration can't be tied
// together: Home lists questions without a round, Calibrate refuses up front, and so does Analyze with a typed
// Session ID (analyze). Home, Settings, Progress and Advanced say so.
const cookiesOff = () => navigator.cookieEnabled === false;
const randomId = () => (crypto.randomUUID ? crypto.randomUUID().replace(/-/g, "")
  : Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join(""));
const ok = (status) => status >= 200 && status < 300;
const showMe = ({ status, body }) => { $("client-id-short").textContent = ok(status) ? (body && body.id) || "—" : "unavailable"; };
async function loadMe() { showMe(await call("/me")); }      // Settings: after the start-up one (call waits for it)
// Every API call waits for the start-up GET /me to settle, answered or not, Settings' own GET /me too: on a first
// visit a call sent before it returns goes without the cookie it sets (and is refused as "cookies are off"), and a
// second cookieless /me would be given a second cookie. A failed one (no answer, or Cloud Run's own 429/503, which
// sets no cookie) is tried again, three tries in about 4 s, so one blip at load doesn't leave the whole tab without it.
let meReady = null;
const ME_WAITS_MS = [1000, 3000];
async function startIdentity() {
  let r = await fetchApi("/me");
  for (const ms of ME_WAITS_MS) {
    if (ok(r.status)) break;
    await new Promise((resolve) => setTimeout(resolve, ms));
    r = await fetchApi("/me");
  }
  showMe(r);
}
// The safety net: a reply shows no cookie came although cookies are on (a 403 "Cookies are off…", or an answer kept
// as "no_cookie"): the start-up tries all failed, or this site's cookies were cleared. One GET /me asks for one again;
// calls made meanwhile wait for it (meReady), so they go with it. Resolves true when /me was answered.
let meAgain = null;
function identify() {
  if (!meAgain) {
    meAgain = fetchApi("/me").then((r) => { showMe(r); meAgain = null; return ok(r.status); });
    meReady = meAgain;
  }
  return meAgain;
}
// api-service gives a new cookie only to a GET /me with this header: a link or form from another site can't add
// one, so it can't make the browser swap its cookie. Sent on every API call (fetch and XHR to /api), never to storage.
const PAGE_HEADERS = { "X-GRC-Page": "1" };

// One API call: {status, body, retryAfter}; status 0 when the server can't be reached (or the call was aborted,
// `opts.signal`: call() then stops waiting for GET /me too). retryAfter: the Retry-After header, or null (busyRetry).
// A 204 or an empty reply has body null. fetchApi doesn't wait for meReady: only the GET /me calls above use it.
async function fetchApi(path, opts = {}) {
  let r;
  try { r = await fetch(api(path), { ...opts, headers: { ...opts.headers, ...PAGE_HEADERS } }); }
  catch { return { status: 0, body: null }; }
  let body = null;
  if (r.status !== 204) { try { body = await r.json(); } catch { /* empty or not JSON */ } }
  return { status: r.status, body, retryAfter: r.headers.get("Retry-After") };
}
// Waits for `p`, but no longer than until `signal` aborts (Cancel during a wait for GET /me); then resolves undefined.
function untilAborted(p, signal) {
  if (!signal) return p;
  if (signal.aborted) return Promise.resolve();
  return Promise.race([p, new Promise((resolve) => signal.addEventListener("abort", () => resolve(), { once: true }))]);
}
async function call(path, opts = {}) {
  const aborted = () => !!opts.signal && opts.signal.aborted;
  await untilAborted(meReady, opts.signal);
  if (aborted()) return { status: 0, body: null };
  const r = await fetchApi(path, opts);
  // Refused for want of the cookie although cookies are on: GET /me, then the same request once more. Safe: api-service
  // refuses these before doing anything (rounds, POST /uploads, consent, calibration). /analyze doesn't come here.
  // `afterMe`: sent again after a GET /me that answered (refused again, the cookie isn't being kept).
  if (cookiesOff() || !noIdentity(r.status, r.body)) return r;
  const fixed = await untilAborted(identify(), opts.signal);
  if (aborted()) return { status: 0, body: null };
  return fixed ? { ...(await fetchApi(path, opts)), afterMe: true } : r;
}
// The instance-busy 429 (logic.js serverBusy) on a call that starts an analysis or a calibration: the same call again
// after its Retry-After, up to BUSY_RETRIES times, so Cloud Run can send it to an instance with room. `say(s)` shows
// the wait (s seconds, then 0 once it is over). `signal` (Cancel, the popup closed) ends the wait at once: the 429
// is then the answer, as is the last one. It may be a function giving the signal, read as each wait starts (a reopened
// calibration popup replaces the one its close aborted). Any other answer comes back as it is, at once.
async function busyRetry(send, { say, signal = null }) {
  let r = await send();
  for (let n = 0; n < BUSY_RETRIES && serverBusy(r.status, r.body); n++) {
    const s = busyWaitSeconds(r.retryAfter);
    say(s);
    const waited = await pause(s * 1000, typeof signal === "function" ? signal() : signal);
    say(0);
    if (!waited) break;
    r = await send();
  }
  return r;
}
// Resolves true after `ms`, or false as soon as `signal` aborts.
function pause(ms, signal) {
  return new Promise((resolve) => {
    if (signal && signal.aborted) return resolve(false);
    const stop = () => { clearTimeout(timer); resolve(false); };
    const timer = setTimeout(() => { if (signal) signal.removeEventListener("abort", stop); resolve(true); }, ms);
    if (signal) signal.addEventListener("abort", stop, { once: true });
  });
}
// The same, throwing an Error with the server's message (and .status, .body) unless it's a 2xx. `busy`: busyRetry's
// {say, signal}, for a call the instance-busy 429 is tried again on.
async function request(path, { busy = null, ...opts } = {}) {
  const send = () => call(path, opts);
  const { status, body } = busy ? await busyRetry(send, busy) : await send();
  if (!status) throw new Error("Couldn't reach the server. Check that the app is running and try again.");
  if (status < 200 || status >= 300) {
    const e = new Error(identityText(status, body, navigator.cookieEnabled));   // never "cookies are off" when they're on
    e.status = status; e.body = body;
    throw e;
  }
  return body;
}

/* ---------- views ---------- */
// Next to "Try the upload again": how long the take is kept where the answer kit is. A Follow-up page's take goes when
// the page is left by Home, Drills or its own Back (leaveRetry), or another exercise or question starts from Results
// (openExercise, pickQuestion); Settings', Progress' and Results' Back come back to it, and so does that exercise again.
const KEPT_ON_RECORD_TEXT = "Your recording is kept until you record or choose another.";
const KEPT_ON_EXERCISE_TEXT = "Your recording is kept while you stay on this exercise (Back from Settings, Progress or Results " +
  "returns here); Home, Drills, this page's Back, or starting another exercise or question discards it.";
// Results' Back: the page Results was opened from (resultsFrom). Home and Drills would end a Follow-up page still
// open (the menu's Results tab leads there from it), so Back goes to that page instead, with its take; a past answer
// opened from Progress goes back to Progress, whose Back then returns to it.
const resultsBack = () => (retry && resultsFrom !== "progress" ? "retry" : resultsFrom);
function drawResultsBack() {
  const to = resultsBack();
  $("results-back").textContent = "← Back to " + (to === "retry" ? "the exercise" : { progress: "progress", drills: "drills" }[to] || "home");
}
// `back`: Results' Back, to a page (resultsBack) that may no longer be on the trail.
function show(name, back = false) {
  if (["practice", "record", "drills"].includes(name)) leaveRetry();   // a retry lives on its own page
  if (name === "record" || name === "retry") {
    $(name + "-kit-slot").append($("answer-kit"));
    $("err-kept").textContent = name === "retry" ? KEPT_ON_EXERCISE_TEXT : KEPT_ON_RECORD_TEXT;
  }
  if (name === "practice") { showContinue(); if (current !== "practice") rereadRound(); }   // back on Home
  // A page already on the trail cuts it back to there (Back retraces the way and never bounces between two pages);
  // any other puts the page being left on it, except on a Back. An open Follow-up or drill page (retry set) that the
  // cut would drop, or that is the page being left, goes back on the end: Back on Settings and Progress returns to it
  // with its take, however the way there went (Results' Back too: resultsBack). Their own Back never puts it back (it
  // would have picked that page), and its own Back ends the retry, so Back can't loop.
  if (name !== current && name !== "processing") {
    const i = trail.indexOf(name);
    const keepRetry = !!retry && name !== "retry" && i >= 0 && (current === "retry" || trail.indexOf("retry") > i);
    if (i >= 0) trail.length = i; else if (!back) trail.push(current);
    if (keepRetry) trail.push("retry");
    current = name;
  }
  // An exercise (and its analysis) is a popup: the page it came from stays drawn behind it, inert.
  const popup = name === "retry" || (name === "processing" && !!retry);
  const behind = popup ? "view-" + (retry && retry.drill ? "drills" : retry && retry.round ? "practice" : lastResult ? "results" : "practice") : "";
  for (const s of document.querySelectorAll("main > section")) {
    s.hidden = s.id !== "view-" + name;
    if (s.id === behind) { s.setAttribute("data-behind", ""); s.setAttribute("inert", ""); }
    else { s.removeAttribute("data-behind"); s.removeAttribute("inert"); }
  }
  document.body.classList.toggle("popup-open", popup);
  if (name !== "results") popGoal(false);
  const retryTab = retry && retry.drill ? "drills" : "results";
  const tab = name === "processing" ? (retry ? retryTab : "practice") : name === "retry" ? retryTab
    : name === "record" ? "practice" : name;
  for (const b of document.querySelectorAll("nav button")) {
    if (b.dataset.view === tab) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  }
  // Off for "processing" too (analyze() never starts during think time or a recording): left on, the camera would
  // run with nothing on screen showing it.
  if (!["record", "retry"].includes(name) && !isRecording()) cameraOff();
  if (name === "record") drawSidNote();
  if (name === "results") drawResultsBack(); else $("rv-video").pause();
  if (name === "progress") loadProgress();
  if (name === "drills") renderDrills();
  if (name === "settings") { showCode(); loadMemory(); loadMe(); }   // always what the server has now
  window.scrollTo({ top: 0 });
}
// The main menu waits while a recording or an analysis is running: leaving would keep the camera recording
// off-screen, or lose the exercise the answer belongs to.
document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => {
  if (job) { $("pc-nav").hidden = false; return; }          // first: the processing page is the one on screen
  if (isRecording()) { $("go-hint").textContent = "Stop your recording first, then switch pages."; return; }
  show(b.dataset.view);
}));
// A reply that comes late (a slow server, or held behind the start-up GET /me) may change the screen only while the
// user is still on the page they clicked from and nothing is recording, counting down or being analyzed.
const stillOn = (view) => current === view && !job && !prep && !isRecording();
// Back on Progress, Settings and Drills: the last page on the trail that still applies, else Home. A Follow-up page
// counts while its retry is set (it comes back with its take); never a half-finished upload. Record counts while a
// question (or "no question") is chosen or its own take waits: not once an answer cleared Home's pick (onResult).
const recordReady = () => chosen || (!!file && !retry);
const backTo = () => [...trail].reverse().find((v) => !["processing", current].includes(v) && (v !== "retry" || retry)
  && (v !== "record" || recordReady())) || "practice";
$("progress-back").addEventListener("click", () => show(backTo()));
$("settings-back").addEventListener("click", () => show(backTo()));
$("drills-back").addEventListener("click", () => show(backTo()));

/* ---------- API health pill ----------
   Once a minute, and not while the tab is hidden: each check can wake the scaled-to-zero services. One check at a
   time, given up after 10 s, so a server that stops answering doesn't collect a stuck request every minute. */
const HEALTH_MS = 60000, HEALTH_WAIT_MS = 10000;
let healthAt = 0, healthBusy = false;
async function pollHealth() {
  if (healthBusy) return;
  healthBusy = true;
  const pill = $("pill"), ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), HEALTH_WAIT_MS);
  healthAt = Date.now();
  try {
    const r = await fetch(api("/health"), { headers: PAGE_HEADERS, signal: ctl.signal });
    const h = healthSummary(await r.json());
    pill.classList.toggle("down", h.down);
    $("pill-text").textContent = h.text;
  } catch {
    pill.classList.add("down");
    $("pill-text").textContent = "API · unreachable";
  } finally { clearTimeout(timer); healthBusy = false; }
}
function startHealth() {
  pollHealth();
  setInterval(() => { if (!document.hidden) pollHealth(); }, HEALTH_MS);
  document.addEventListener("visibilitychange", () => { if (!document.hidden && Date.now() - healthAt >= HEALTH_MS) pollHealth(); });
}

/* ================= Practice: step 1, the question ================= */
$("company-mode").addEventListener("change", () => { $("company").disabled = !$("company-mode").checked; });
async function loadCompanies() {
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
}

// The three ways to start: each card opens in place; opening one closes the other.
// Home's ways to start: one open at a time, so the page fits on one screen.
function openOption(id, open) {
  const t = $(id + "-toggle"), body = $(id + "-body");
  t.setAttribute("aria-expanded", String(open));
  body.hidden = !open;
  $(id).classList.toggle("open", open);
}
// An accordion: the résumé + job description card starts open (index.html); clicking another card's row opens it and
// closes the rest. Clicking the open card's row leaves it open.
const OPTIONS = ["opt-jd", "opt-own", "opt-skip"];
const OPTION_FOCUS = { "opt-jd": "jd", "opt-own": "own-q", "opt-skip": "q-random" };
function openOnly(id) { OPTIONS.forEach((o) => openOption(o, o === id)); }
OPTIONS.forEach((id) => $(id + "-toggle").addEventListener("click", () => {
  const was = $(id + "-toggle").getAttribute("aria-expanded") === "true";
  openOnly(id);
  if (!was) $(OPTION_FOCUS[id]).focus();
}));

let chosen = false;              // a question (or "no question") has been picked on Home
const NO_QUESTION_TEXT = "You'll get speech and eye-contact feedback, but the content isn't graded without a question.";
let randomPick = false;          // the chosen question came from "Try a random question": it can be re-rolled
function pickQuestion(q, { keepRetry = false, skipped = false, random = false } = {}) {
  if (isRecording()) return;                // never relabel a recording in progress
  if (!keepRetry) { leaveRetry(); setRetry(null); }
  question = q; picked = q; chosen = true; randomPick = random && !!q;
  $("round-gone").hidden = true;
  drawChosen(skipped ? NO_QUESTION_TEXT : "");
  if (current !== "record") show("record");   // already there (a re-roll): the page stays where it is scrolled
}
// The Record page's question box: Home's pick, which is what the Record page's answer is sent with.
function drawChosen(note = "") {
  const q = picked;
  $("q-chosen-label").textContent = !q ? "No question"
    : q.practice_id ? (q.round_index >= 0 ? "Practice round · question " + (q.round_index + 1) + " of " + roundTotal() : "Practice round · follow-up")
    : q.company_context ? q.company_context.name + " practice question" : randomPick ? "A random question" : "Your question";
  $("q-reroll").hidden = !(randomPick && q);
  $("q-chosen-text").textContent = q ? q.question_text : note;
  if (file && !isRecording()) $("go-hint").textContent = question ? "" : "No question chosen: content won't be graded.";
  drawSidNote();
}
// A round answer is filed under the round's own ID (api-service ignores a typed one), so analyze() doesn't send the
// Advanced Session ID with it and leaves it for the next other answer: say so next to the field.
const roundAnswer = () => !retry && !!(question && question.practice_id);
function drawSidNote() { $("sid-round").hidden = !(roundAnswer() && $("sid").value.trim()); }
$("sid").addEventListener("input", () => { $("sid-used").hidden = true; drawSidNote(); });
// The answer sent with this Session ID may still be saved under it (Cancel once it was sent, a 504, no answer): it is
// used, as after a result (onResult), so the next answer doesn't silently replace that one. The note says why it's empty.
function sidUsed(sent) {
  if (!sent || $("sid").value.trim() !== sent) return;
  $("sid").value = "";
  $("sid-used").textContent = "Session ID “" + sent + "” was cleared: the answer sent with it may still be saved under it. " +
    "Type it again only if your next answer should replace that one.";
  $("sid-used").hidden = false;
  drawSidNote();
}
// Home shows a "continue" strip when a question is already chosen.
function showContinue() {
  $("q-continue").hidden = !chosen;
  $("q-continue-text").textContent = picked ? picked.question_text : "No question: speech and eye-contact feedback only.";
}
$("q-continue-go").addEventListener("click", () => show("record"));
$("q-skip").addEventListener("click", () => pickQuestion(null, { skipped: true }));
// "Try a random question": one from the built-in list not answered in this tab (any, once all have been)
// The round arrow beside it on Record picks again, never the question already showing.
function randomQuestion() {
  const now = picked && randomPick ? picked.question_text : null;
  const seen = new Set(answeredTexts); if (now) seen.add(now);
  const q = pickFresh(QUESTION_BANK, seen) || pickFresh(QUESTION_BANK, new Set(now ? [now] : [])) || pickFresh(QUESTION_BANK, new Set());
  pickQuestion(q, { random: true });
}
$("q-random").addEventListener("click", randomQuestion);
$("q-reroll").addEventListener("click", () => {
  if (isRecording()) return;
  // Questions run one to three lines. The text takes exactly the room it needs, and glides from the old height to
  // the new one (with a short fade) so the camera below slides instead of hopping.
  const text = $("q-chosen-text");
  const from = text.offsetHeight;
  text.style.height = ""; text.classList.remove("swap");
  randomQuestion();
  const to = text.offsetHeight;
  if (!REDUCED_MOTION && from && to) {
    text.style.height = from + "px";
    void text.offsetWidth;                  // start the transition from the old height
    text.classList.add("swap");
    text.style.height = to + "px";
    clearTimeout(text._swap);
    text._swap = setTimeout(() => { text.style.height = ""; text.classList.remove("swap"); }, 320);
  }
  const b = $("q-reroll"); b.classList.remove("spin"); void b.offsetWidth; b.classList.add("spin");
});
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
  const tooLong = profileTooLong(jd, cv);
  if (tooLong) { err.textContent = tooLong; err.hidden = false; return; }
  $("q-go").disabled = true; $("q-status").hidden = false; $("round-gone").hidden = true;
  $("q-list").replaceChildren();
  const prefs = { company_specific: $("company-mode").checked, ...($("company-mode").checked ? { company: $("company").value } : {}) };
  try {
    // 1. a tracked practice round (learner memory, follow-up on the weakest answer). Not with cookies off: the
    //    round's answers would each come from a new browser and never count, so the résumé and JD aren't sent to it.
    let note = ROUNDS_NEED_COOKIES_TEXT;
    if (!cookiesOff()) {
      try {
        const j = await startRound({ job_description: jd, resume_text: cv, num_questions: 4, ...prefs });
        newRound({ practice_id: j.practice_id, questions: j.questions || [], answered: {}, progress: j.progress, followup: null });
        loadMemory();                              // Settings shows the saved résumé (and its delete button) right away
        openOption("opt-jd", false);
        $("round-panel").scrollIntoView({ behavior: "smooth", block: "start" });
        return;
      } catch (e) {
        // a problem with the inputs, the memory deleted meanwhile or too large to save: say so, don't fall back
        if (e.memoryDeleted || !fallsBackToQuestions(e.status, e.body)) throw e;
        note = roundFallbackNote(e.status, e.body, navigator.cookieEnabled);   // the server's reason (403: no cookie), if any
      }
    }
    // 2. no round (cookies off or refused, RAG down or out of questions, mock mode, older api-service): untracked questions
    const j = await request("/questions", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ job_description: jd, resume_text: cv, num_questions: 4, company_specific: prefs.company_specific, company: $("company").value }) });
    drawQuestionList(j.questions || [], (j.mock ? "Mock mode: the API returns a fixed example question. " : "") + note);
  } catch (e) {
    err.textContent = e.status === 502 ? "The question bank is unavailable right now. Type your own question instead, or skip." : sayTooBig(e);
    err.hidden = false;
  } finally { $("q-go").disabled = false; $("q-status").hidden = true; }
});

/* ---------- practice rounds (docs/LLM_RAG_MS4.md): POST /practice-rounds, tracked /analyze, follow-up ----------
   The server keeps the round and the learner's memory behind an HttpOnly cookie. This browser remembers
   which round is active and which of its questions were answered (localStorage grc_round). */
let round = null;                 // {practice_id, questions, answered: {question_id: {session_id, mean}}, progress, followup}
let roundUnread = false;          // the saved round's last read failed (no answer, 5xx, 429): Home offers to read it again
let roundUnreadWhy = "";          // that failure was the 413 for a memory too large to load: the server's text, no "Try again"
const ROUND_UNREAD_TEXT = $("round-unread-text").textContent;   // any other failure: index.html has its wording
let restoring = false;            // that read is out: one at a time
let memory = null;                // GET /learner/memory, or null when there is none
let memoryUnknown = false;        // the last GET /learner/memory failed: there may be a memory we couldn't read
let memoryTooBig = "";            // its failure was the 413 for a memory too large to load (the server's text), or ""
// The server's texts for a memory too large to load or save, as shown in Record's error, Home's and the follow-up's:
// they say to delete it in Settings, so a Delete that goes through clears them there, and no other error.
const tooBigSaid = new Set();
const sayTooBig = (e, text = e.message) => { if (memoryTooLarge(e.status, e.body)) tooBigSaid.add(text); return text; };

// A 409 for a stale revision re-reads the memory and goes once more. Not when the memory was deleted meanwhile (the
// server's 409 says so, or a Delete was sent from this page since: memDeletesSent): a retry would save the deleted
// résumé and JD again. That one stops with its own message (e.memoryDeleted), and Home doesn't fall back.
const memoryGone = (e) => Object.assign(e, { message: ROUND_MEMORY_DELETED_TEXT, memoryDeleted: true });
async function startRound(body) {
  const deletes = memDeletesSent;
  const deleted = (e) => roundMemoryDeleted(e.status, e.body) || memDeletesSent !== deletes;
  const post = () => request("/practice-rounds", { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ ...body, ...(memory ? { revision: memory.revision } : {}) }) });
  try { return await post(); }
  catch (e) {
    if (e.status !== 409) throw e;
    if (deleted(e)) throw memoryGone(e);
    await loadMemory();            // stale revision: read the latest one and try once more
    if (deleted(e)) throw memoryGone(e);
    return await post().catch((again) => { throw again.status === 409 && deleted(again) ? memoryGone(again) : again; });
  }
}
const savedRound = () => { try { return JSON.parse(store.get("grc_round") || "null"); } catch { return null; } };
function saveRound() {
  if (!round) { try { localStorage.removeItem("grc_round"); } catch { /* no storage */ } return; }
  // another tab may have answered questions of the same round: keep both, never the last writer only
  const other = savedRound();
  if (other && other.practice_id === round.practice_id) round.answered = { ...(other.answered || {}), ...round.answered };
  store.set("grc_round", JSON.stringify({ practice_id: round.practice_id, answered: round.answered }));
}
// Another tab answered a question of this round: don't offer it here again.
window.addEventListener("storage", (e) => {
  if (e.key !== "grc_round" || !round) return;
  let other = null;
  try { other = JSON.parse(e.newValue || "null"); } catch { return; }
  if (!other || other.practice_id !== round.practice_id) return;
  round.answered = { ...(other.answered || {}), ...round.answered };
  renderRound();
});
let roundSeq = 0;                 // bumped by setRound: a start-up restore answered after a change is dropped
function setRound(r) { round = r; roundSeq++; roundUnread = false; roundUnreadWhy = ""; saveRound(); renderRound(); }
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
  $("round-unread").hidden = !!round || !roundUnread;
  $("round-unread-text").textContent = roundUnreadWhy || ROUND_UNREAD_TEXT;
  $("round-unread-retry").hidden = !!roundUnreadWhy;     // reading it again can't help until the memory is deleted
  $("round-unread-retry").disabled = restoring;
  // Results' round box, for the result Results shows: shown only if that is one of this round's answers (never on a
  // sample, another answer opened meanwhile, or an answer of a round since replaced), and naming its real next question
  if (lastResult) showRoundStatus(lastResult); else $("re-round").hidden = true;
  if (!round) return;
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
// Its state is kept here, not on the button, since Home is drawn again while it is out (rereadRound): the round whose
// request is out (followupAsk: its button is drawn busy) and the last request's error ({practice_id, text}).
let followupAsk = "", followupError = null;
function renderRoundFollowup() {
  const box = $("round-followup"); box.replaceChildren();
  const complete = round && roundAnswered() === roundTotal() && roundTotal() > 0;
  box.hidden = !complete;
  if (!complete) return;
  const f = round.followup;
  if (!f) {
    const busy = followupAsk === round.practice_id;
    box.append(el("strong", "", "Round complete. Ready for your follow-up?"),
      el("span", "small muted", "We'll pick a new question that targets the weakest area of your weakest answer."));
    const b = el("button", "btn primary", busy ? "Picking a question…" : "Get my follow-up question"); b.type = "button"; b.id = "round-get-followup";
    b.disabled = busy;
    b.addEventListener("click", loadRoundFollowup);
    box.append(b);
    if (followupError && followupError.practice_id === round.practice_id) box.append(el("div", "error small", followupError.text));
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
// One request per round at a time: a click while it is out does nothing. Its reply counts only for the round it asked
// for (not a new round, or none, set meanwhile).
async function loadRoundFollowup() {
  if (!round || followupAsk === round.practice_id) return;
  const from = current, id = round.practice_id;
  followupAsk = id; followupError = null;                         // one message at a time, not a stack
  renderRoundFollowup();
  let f = null, e = null;
  try { f = await request("/practice-rounds/" + encodeURIComponent(id) + "/followup", { method: "POST" }); } catch (err) { e = err; }
  if (followupAsk === id) followupAsk = "";
  const same = !!round && round.practice_id === id;
  // the round is gone (memory deleted, maybe in another tab): every click would get the same 404. Dropped (back to
  // Home) only if Home is still on screen with nothing under way; otherwise the next click finds out again.
  // Not for the question service's 404 (logic.js followupRoundGone): that round is still there.
  if (e && same && followupRoundGone(e.status, e.body) && stillOn(from)) return roundLost(ROUND_GONE_FOLLOWUP_TEXT);
  if (same && f) round.followup = f;
  if (same && e) {
    // the 409 that carries the round's progress: some answers have no valid scores yet
    const ungraded = e.status === 409 && e.body && e.body.detail && typeof e.body.detail === "object" && !Array.isArray(e.body.detail);
    followupError = { practice_id: id, text: ungraded ? "Some answers in this round weren't graded yet. Answer them again, then try this."
      : e.status === 404 && fromRag(e.body) ? FOLLOWUP_BANK_CHANGED_TEXT : sayTooBig(e) };
  }
  renderRound();                                                  // the message goes under the button on Home now
}
// The follow-up runs on the follow-up page: a new question, with the round's goal for the weakest area.
function startRoundFollowup() {
  const f = round && round.followup;
  if (!f) return;
  const q = { ...f.question, practice_id: round.practice_id, round_index: -1 };
  const x = fromFollowup({ ...f.exercise }, {});
  Object.assign(x, { kind: "Practice round follow-up", title: "Strengthen " + pretty(f.exercise.area) + " on a new question",
    text: f.instruction || f.exercise.instruction || "", question: q, followup: null, optional: false, round: true });
  openExercise({ parent: "", exercise: x, result: null, question: q, attempt: 1, when: "", round: true });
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
// A new round, or none ("Start a new round"): a question picked from the old one goes with it (no continue strip, no
// "question i of N"). Not while an answer to it is under way (think time, a recording, a take or video waiting for
// Analyze, its analysis): that answer still counts for the old round, which the server keeps. Its result clears the
// pick (onResult), so the next answer starts the new round. A drill or retry's own answer is no answer to the pick;
// the Record take set aside while it runs (recordTake, made for the pick) is.
const answeringPick = () => !!picked && (retry ? !!recordTake : question === picked && !!(isRecording() || prep || job || file));
function newRound(r) {
  if (!answeringPick() && dropRoundPick(r && r.practice_id)) drawChosen();
  setRound(r);
  showContinue();
}
$("round-new").addEventListener("click", () => {
  newRound(null);
  openOnly("opt-jd");
  $("q-list").replaceChildren();
});
// A tracked answer came back: mark it in the round. A question already marked keeps its first answer, as the server
// does: another one is a retry, which can't change the round's baseline.
function recordRoundAnswer(r) {
  const p = r.practice;
  if (!p || !round || p.practice_id !== round.practice_id || !p.memory_updated) return;
  const qid = r.question && r.question.question_id;
  const sc = (graded(r) || {}).scores || {};
  const vals = Object.values(sc).map(num).filter((x) => x !== null);
  if (qid && !round.answered[qid]) round.answered[qid] = { session_id: r.session_id, mean: vals.length ? mean(vals) : null };
  saveRound(); renderRound();
  // The server counts more of the round than this page does (an answer the page stopped waiting for, then counted):
  // read the round again, so Home and Results' round box don't offer that question again.
  if ((num(p.progress && p.progress.answered) || 0) > roundAnswered()) rereadRound();
}

// Returning learners: their saved résumé/JD (GET /learner/memory; 204 = none) and active round.
// A failed read is not "nothing saved": Settings says it couldn't check, and keeps Delete (memoryUnknown). A memory
// too large to load (413) says so instead, with the server's advice to delete it (memoryTooBig).
// Only the newest read counts, and none sent before a Delete answered (memorySeq): a late one would bring it back.
// memDeleteEnd: memorySeq when the last Delete answered, so only a read sent after that clears its status.
let memorySeq = 0, memDeleteEnd = 0;
let prefilled = null;             // {jd, cv}: what the memory filled Home's fields with, so Delete clears only that
async function loadMemory() {
  const seq = ++memorySeq;
  let m = null, unknown = false, tooBig = "";
  try { m = (await request("/learner/memory")) || null; }
  catch (e) { unknown = true; tooBig = memoryTooLarge(e.status, e.body) ? e.message : ""; }
  if (seq !== memorySeq) return memory;
  memory = m; memoryUnknown = unknown; memoryTooBig = tooBig;
  const p = (memory && memory.profile) || {};
  if (p.job_description && p.resume_text && !$("jd").value && !$("cv").value) {
    $("jd").value = p.job_description; $("cv").value = p.resume_text; $("q-saved").hidden = false;
    prefilled = { jd: p.job_description, cv: p.resume_text };
  }
  renderMemory(seq > memDeleteEnd);
  return memory;
}
// Its reply counts only if the round is still the one it asked for: none set or dropped here meanwhile (roundSeq, a
// new round or a deleted memory), and still the saved one (another tab may have saved its own).
// Only a 401/404 means the round is gone. Any other failure (no answer, 5xx, 429) is "not read yet": grc_round is
// kept, and Home says so with "Try again"; it is also read again whenever Home is shown (rereadRound). A memory too
// large to load (413) shows the server's text instead, which says to delete it in Settings (that drops the round).
async function restoreRound() {
  const saved = savedRound(), seq = roundSeq;
  if (!saved || !saved.practice_id) { roundUnread = false; renderRound(); return; }   // dropped meanwhile, maybe in another tab
  if (restoring) return;
  const unchanged = () => seq === roundSeq && (savedRound() || {}).practice_id === saved.practice_id;
  restoring = true; renderRound();
  try {
    const j = await request("/practice-rounds/" + encodeURIComponent(saved.practice_id));
    if (!unchanged()) return;
    round = { practice_id: saved.practice_id, questions: j.questions || [], answered: savedRound().answered || {},
      progress: j.progress, followup: j.followup || null };
    roundUnread = false; roundUnreadWhy = "";
    takeServerAnswers(j);
  } catch (e) {
    if (!unchanged()) return;
    if (e.status === 401 || e.status === 404) setRound(null);
    else { roundUnread = true; roundUnreadWhy = memoryTooLarge(e.status, e.body) ? e.message : ""; }
  } finally { restoring = false; renderRound(); }
}
$("round-unread-retry").addEventListener("click", () => restoreRound());
// The active round read again, for an answer the page never saw come back that the server may have counted (Cancel
// once sent, a 504, another tab): when Home is shown, and right after such an answer (analyze). Its reply counts
// only for the same round, unchanged meanwhile (roundSeq: a new round or a deleted memory). A failure changes
// nothing: the next answer or follow-up request finds out if the round is gone. A saved round not read yet
// (restoreRound failed) is read now.
async function rereadRound() {
  if (!round) { if (roundUnread) restoreRound(); return; }
  const id = round.practice_id, seq = roundSeq;
  let j;
  try { j = await request("/practice-rounds/" + encodeURIComponent(id)); } catch { return; }
  if (seq === roundSeq && round && round.practice_id === id) takeServerAnswers(j);
}
// The server's record of the round's answers wins for a question it lists (mergeAnswered), and is kept for a reload,
// unless another tab has saved a round of its own since.
function takeServerAnswers(j) {
  round.answered = mergeAnswered(round.answered, j.answered);
  if ((savedRound() || {}).practice_id === round.practice_id) saveRound();
  renderRound();
}
function renderMemory(afterDelete = false) {
  const cm = memory && memory.coaching_memory;
  $("mem-delete").hidden = !memory && !memoryUnknown;      // hidden only when GET said 204 (none)
  if (memoryUnknown) {
    $("mem-status").textContent = memoryTooBig || "Couldn't check your practice memory right now, so it may still hold " +
      "your résumé and job description. Open Settings again to retry, or delete it below.";
    return;
  }
  if (!memory) { $("mem-status").textContent = "Nothing saved. Memory starts when you start a practice round."; return; }
  // found by a read sent after the last Delete (if any) answered: its "Deleted." or "Couldn't delete" no longer holds
  if (afterDelete && !memDeletes) $("mem-delete-status").textContent = "";
  const weak = ((cm && cm.recurring_weaknesses) || []).map((w) => pretty(w.dimension));
  $("mem-status").textContent = "Saved: your résumé and job description" +
    (cm ? ", " + cm.attempt_count + " graded round answer" + (cm.attempt_count === 1 ? "" : "s") : "") +
    (weak.length ? ". Recurring weak areas: " + weak.join(", ") + "." : ".");
}
// While a DELETE is out no take or analysis starts on a round question (beginPrep, analyze): the round may be gone
// when it ends. Delete is on Settings, which the menu doesn't open during an analysis, so an analysis running when
// it answers is never a round answer's, and dropRoundSelection leaves its retry and question alone.
// memDeletesSent counts every Delete sent: a round request that started before one is never sent again (startRound).
let memDeletes = 0, memDeletesSent = 0;
const MEM_DELETING_TEXT = "Wait a moment: your practice memory is being deleted, and this practice round with it.";
const ROUND_DELETED_TEXT = "Your practice memory was deleted, and its practice round with it. Start a new round or pick another question.";
$("mem-delete").addEventListener("click", async () => {
  const s = $("mem-delete-status");
  if (memDeletes) return;                                 // one at a time: a second one's 404 would hide "Deleted."
  // never under a take: its round question would be gone under it
  if (isRecording() || prep) { s.textContent = "Stop your recording first."; return; }
  if (!window.confirm("Delete your saved résumé, job description, practice rounds and coaching history? Your saved answers stay in your history. This can't be undone.")) return;
  s.textContent = "Deleting…";
  let text = "Deleted.";
  memDeletes++; memDeletesSent++; $("mem-delete").disabled = true;
  try { await request("/learner/memory", { method: "DELETE" }); }
  catch (e) {
    // 404: there was none (Delete stays offered when the read failed): the same clean-up, without "Deleted."
    if (e.status !== 404) { s.textContent = "Couldn't delete: " + e.message; return; }
    text = "There was no practice memory to delete.";
  } finally {
    memDeletes--; memDeleteEnd = memorySeq; $("mem-delete").disabled = false;
    if ($("go-hint").textContent === MEM_DELETING_TEXT) goHint();
  }
  // A round question picked on Home is gone too: the Record page falls back to "no question", as Skip does. One
  // on screen (Record or the follow-up page, opened while the DELETE was out) can't be sent any more: back to Home.
  memorySeq++;                                            // a read still out started before this answer: ignore it
  memory = null; memoryUnknown = false; memoryTooBig = "";
  const onScreen = ["record", "retry"].includes(current) && stillOn(current) && !!(question && question.practice_id);
  if (onScreen) roundLost(ROUND_DELETED_TEXT); else if (dropRoundSelection()) chosen = true;
  renderMemory();
  // Home's copy of the memory goes with it: a field only while it still holds the filled-in text, never what was typed since
  if (prefilled) for (const id of ["jd", "cv"]) { if ($(id).value === prefilled[id]) $(id).value = ""; }
  prefilled = null;
  $("q-saved").hidden = true;
  drillPool = []; try { localStorage.removeItem("grc_drill_pool"); } catch { /* no storage */ }   // it came from the résumé
  // The advice to delete it goes wherever it is still shown, also with a Record take set aside for an exercise
  if (tooBigSaid.has($("err-text").textContent)) showError("");
  if (tooBigSaid.has($("q-err").textContent)) $("q-err").hidden = true;
  if (followupError && tooBigSaid.has(followupError.text)) followupError = null;
  if (recordTake && tooBigSaid.has(recordTake.err)) recordTake.err = "";
  s.textContent = text;
});
// The round is gone (memory deleted, or the server no longer has it): forget it and any question picked from it.
// The Record page then shows "no question", which is what its next answer sends. True if a round question was picked.
function dropRoundSelection() {
  // The round's follow-up, on the follow-up page: its take goes too, as when the menu leaves that page. Kept, it
  // would become the answer to Home's own question (memory deleted in Settings, then Record).
  if (retry && retry.round) leaveRetry();
  const dropped = dropRoundPick();
  if (question && question.practice_id) question = null;   // a retry of a round answer
  setRound(null);
  if (dropped) drawChosen("Your practice round is gone, so this answer has no question. " + NO_QUESTION_TEXT);
  return dropped;
}
// Forgets Home's pick if it is a question of a round other than `keep` (of any round when null). True if it was.
function dropRoundPick(keep = null) {
  if (!picked || !picked.practice_id || picked.practice_id === keep) return false;
  picked = null; chosen = false;
  if (!retry) question = null;                       // without a retry, Home's pick is what /analyze sends
  return true;
}

/* ---------- retries ---------- */
// Ending one (null) puts the Record page's own take back (restoreRecordTake): callers drop the retry's take first.
function setRetry(r) {
  const ended = !r && !!retry;
  if (ended) question = picked;            // back to the Practice page's own question
  retry = r;
  drawResultsBack();                       // a Delete's answer can end a round follow-up under Results
  $("rec-goal").hidden = true; $("rec-limit").textContent = "";
  $("retry-alt").open = false; $("retry-alt-status").textContent = ""; $("retry-own").value = "";
  $("retry-regen").disabled = !!r && regenFor === r;     // busy only for the exercise still asking
  if (!r) { if (ended) restoreRecordTake(); return; }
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
// The Record page's own take, set aside while an exercise (retry, drill, round follow-up) has the answer kit, so it
// is never sent as the exercise's answer. It comes back when the exercise ends (its Back, the menu, its result), with
// its player and "Live estimate", attempt_id and error with "Try the upload again", as the Record page left it.
// One at a time.
let recordTake = null;
function keepRecordTake() {
  if (retry || !file || recordTake) return;          // a take while a retry is set is the retry's
  recordTake = { file, source: fileSource, seconds: fileSeconds, url: playbackUrl, attemptId, attemptFor, lostFile, identityFile,
    err: $("err").hidden ? "" : $("err-text").textContent, canRetry: !$("err-actions").hidden,
    gaze: $("gaze-summary").hidden ? "" : $("gaze-summary").textContent };
  playbackUrl = null;                                 // resetAnswer drops its player, not the video it plays
}
function restoreRecordTake() {
  const k = recordTake;
  recordTake = null;
  if (!k) return;
  setFile(k.file, k.source, k.seconds);
  if (k.url) {                                        // a recording: its player again, as finishRec left it
    playbackUrl = k.url; $("playback").src = k.url;
    $("playback").hidden = false; $("preview").hidden = true; $("cam-empty").hidden = true; $("rec-redo").hidden = false;
  }
  $("gaze-summary").textContent = k.gaze; $("gaze-summary").hidden = !k.gaze;   // never the exercise take's estimate
  attemptId = k.attemptId; attemptFor = k.attemptFor;  // "Try the upload again" keeps its attempt_id
  lostFile = k.lostFile; identityFile = k.identityFile;
  showError(k.err, k.canRetry);
}
// The Follow-up page for exercise `r` (startRetry, startRoundFollowup, startDrill). It starts with no take: the Record
// page's own is set aside first. The exercise already open with a take (Results' "Retry this question", Next steps
// card or "Try again" pressed once more) goes back to its page with the take instead, as Results' Back does.
function openExercise(r) {
  if (retry && file && sameExercise(retry, r)) return show("retry");
  keepRecordTake();
  resetAnswer();
  question = r.question;
  setRetry(r);
  show("retry");
}
// A retry left by the menu (or by Results' "Next question" after the menu went there): it goes with the take made
// for it, as with its Back, so that take isn't sent as another question's answer. Every retry starts with no take
// (openExercise), so any take while one is set is the retry's; the Record page's take comes back (setRetry).
function leaveRetry() {
  if (!retry) return;
  resetAnswer(); setRetry(null);
}
$("retry-back").addEventListener("click", () => {
  if (isRecording()) return;
  const drill = retry && retry.drill, inRound = retry && retry.round;
  resetAnswer(); setRetry(null);
  show(drill ? "drills" : inRound ? "practice" : lastResult ? "results" : "practice");
});

// "Hide tips" on the exercise popup: the tips fold away and stay folded for the next exercise too.
function drawTipsToggle() {
  const off = store.get("grc_tips") === "off";
  $("retry-help-body").hidden = off;
  $("retry-tips-toggle").textContent = off ? "Show tips" : "Hide tips";
  $("retry-tips-toggle").setAttribute("aria-expanded", String(!off));
  $("st-tips").value = off ? "off" : "on";           // Settings shows the same choice
}
$("st-tips").addEventListener("change", (e) => { store.set("grc_tips", e.target.value === "off" ? "off" : "on"); drawTipsToggle(); });
$("retry-tips-toggle").addEventListener("click", () => {
  store.set("grc_tips", store.get("grc_tips") === "off" ? "on" : "off");
  drawTipsToggle();
});
drawTipsToggle();

/* "Answer a different question": same exercise and goal, a new question (written or suggested). Not during a
   recording or think time: the recording, or the countdown showing the question, would be for the old one. */
const COUNTDOWN_BUSY_TEXT = "Cancel the countdown first, then change the question.";
function useRetryQuestion(q, label) {
  if (!retry || isRecording()) return;      // never relabel a recording in progress (as pickQuestion)
  if (prep) { $("retry-alt-status").textContent = COUNTDOWN_BUSY_TEXT; return; }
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
let regenFor = null;                       // the exercise whose "Suggest a new question" is still asking the server
$("retry-regen").addEventListener("click", async () => {
  const mine = retry, take = file;
  if (!mine || isRecording()) return;
  if (prep) { $("retry-alt-status").textContent = COUNTDOWN_BUSY_TEXT; return; }
  const status = $("retry-alt-status"), btn = $("retry-regen");
  const now = mine.question ? mine.question.question_text : "";
  const seen = new Set([now, ...(mine.suggested || [])]);
  if (mine.drill) {                      // a drill has its own prompts: take the next one
    const d = drillById(mine.drill);
    mine.promptIndex = (mine.promptIndex || 0) + 1;
    return useRetryQuestion(drillExercise(d, mine.promptIndex, null, drillPool).question, "Drill prompt");
  }
  const jd = $("jd").value.trim(), cv = $("cv").value.trim();
  btn.disabled = true; regenFor = mine;
  try {
    if (jd && cv) {                      // the role from Home: ask the bank again, skip what we've shown
      // one that came too late on the press before (below) goes first, without asking again
      let q = mine.kept && !seen.has(mine.kept.question_text) ? mine.kept : null;
      mine.kept = null;
      if (!q) {
        status.textContent = "Finding a question… about a minute";
        try {
          const j = await request("/questions", { method: "POST", headers: { "content-type": "application/json" },
            body: JSON.stringify({ job_description: jd, resume_text: cv, num_questions: 4,
              company_specific: $("company-mode").checked, company: $("company").value }) });
          q = (j.questions || []).find((x) => x.question_text && !seen.has(x.question_text));
        } catch { /* fall through to the follow-up */ }
        // That can take a minute: give up unless this retry is still open, nothing records, counts down or analyzes,
        // and no take was recorded or chosen since the click (it keeps the question it was recorded under). The
        // question is kept for the next press.
        if (retry !== mine) return;
        if (isRecording() || prep || job || file !== take) { mine.kept = q; return; }
      }
      if (q) { mine.suggested = [...seen, q.question_text]; return useRetryQuestion(q, "A new question for your role"); }
    }
    const g = mine.result ? graded(mine.result) : null;
    // trimmed, as Next steps shows it, so the follow-up being answered isn't offered again
    const follow = g && String(g.recommended_follow_up || "").trim();
    if (follow && !seen.has(follow)) {   // what an interviewer would ask next about this answer
      mine.suggested = [...seen, follow];
      return useRetryQuestion({ question_id: "", question_text: follow }, "The interviewer's follow-up");
    }
    status.textContent = jd && cv ? "No other questions matched. Write your own above."
      : "To get suggestions, paste a job description and résumé on Home, or write your own above.";
  } finally {
    if (regenFor === mine) regenFor = null;
    // another exercise opened meanwhile has its own button and status (setRetry)
    if (retry === mine) { btn.disabled = false; if (status.textContent.startsWith("Finding")) status.textContent = ""; }
  }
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
  openExercise({ parent: result.sample ? "" : result.session_id, exercise, result, question: q || null, attempt: shown + 1,
    when: result.sample ? "" : when(result._created_at) });
}

/* ================= Practice: step 2, record or upload ================= */
let stream = null, recorder = null, chunks = [], recTimer = null, recT0 = 0, playbackUrl = null, recCapped = false;
const isRecording = () => !!recorder && recorder.state === "recording";
// The answer on the page: a new one each time it is reset (resetAnswer, which leaving an exercise does too) or a
// video is chosen. The recorder's "stop" event comes a moment after Stop (longer in Firefox and Safari), so a take
// stopped just before the page moved on would land on an answer it wasn't made for: finishRec drops it then.
let answerGen = 0;

function selectTab(which) {
  const rec = which === "record";
  $("tab-record").setAttribute("aria-selected", String(rec));
  $("tab-upload").setAttribute("aria-selected", String(!rec));
  $("pane-record").hidden = !rec; $("pane-upload").hidden = rec;
  if (!rec && !isRecording()) cameraOff();
}
$("tab-record").addEventListener("click", () => selectTab("record"));
$("tab-upload").addEventListener("click", () => selectTab("upload"));

// One camera request at a time. cameraOff() while the permission prompt is open cancels it (camGen), so a
// stream granted after the user left is stopped at once instead of staying live.
let camPending = null, camGen = 0;
const camMessage = (text) => { $("cam-empty").querySelector("p").textContent = text; };
const CAM_EMPTY_TEXT = $("cam-empty").querySelector("p").textContent;   // index.html's; back once the camera works
// The camera can stop on its own (unplugged, or its permission taken back from the address bar): its tracks end. A
// stream with no live track is no camera; the recorder can't start on it.
const CAMERA_STOPPED_TEXT = "The camera stopped. Turn it on again.";
const hasPicture = (s) => !s.getVideoTracks || s.getVideoTracks().length > 0;   // false for an "Audio only" stream
const camLive = () => !!stream && stream.getTracks().some((t) => t.readyState !== "ended");
function cameraStopped() { cameraOff(); showError(CAMERA_STOPPED_TEXT); }
async function cameraOn() {
  if (camLive()) return true;
  if (stream) cameraOff();                 // ended: ask for it again
  if (camPending) return camPending;
  if (window.isSecureContext === false) {
    camMessage("Recording needs a secure page (https://) or localhost. Upload a video instead.");
    return false;
  }
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    camMessage("This browser can't record video. Upload a video instead.");
    return false;
  }
  const gen = camGen;
  const p = (async () => {
    let s;
    const wantAudioOnly = audioOnly();
    try {
      s = await navigator.mediaDevices.getUserMedia(wantAudioOnly ? { audio: true }
        : { video: { width: { ideal: 1280 }, height: { ideal: 720 } }, audio: true });
    } catch {
      if (gen === camGen) camMessage(wantAudioOnly ? "Microphone access was blocked. Allow it from the browser's address bar, or upload a recording instead."
        : "Camera or microphone access was blocked. Allow it from the browser's address bar, or upload a video instead.");
      return false;
    }
    if (gen !== camGen || stream) { s.getTracks().forEach((t) => t.stop()); return !!stream; }
    stream = s;
    if ($("err-text").textContent === CAMERA_STOPPED_TEXT) showError("");   // the camera is back: only that error goes
    // Ended by the browser, not by cameraOff (stop() fires no "ended"). During a recording the recorder stops on its
    // own and finishRec keeps what was recorded.
    s.getTracks().forEach((t) => t.addEventListener("ended", () => { if (stream === s && !isRecording()) cameraStopped(); }));
    $("preview").srcObject = stream;
    $("preview").hidden = false; $("playback").hidden = true; $("cam-empty").hidden = true;
    camMessage(CAM_EMPTY_TEXT);            // not "access was blocked" any more, for when the camera is off again
    $("rec-start").disabled = false;
    applyHide();
    liveGazeOn();
    return true;
  })();
  camPending = p;
  try { return await p; } finally { if (camPending === p) camPending = null; }
}
function cameraOff() {
  camGen++; camPending = null;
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
let liveStatus = null;            // the live hints' last status ("loading" until the model runs), null when they're off
let liveOff = null;               // why the running live hints gave up (live-gaze's "unavailable" reason), else null
const GAZE_TEXT = {
  loading: "Loading eye-contact hint…", starting: "Finding your face…", on: "Looking at the camera",
  away: "Look back at the lens", noface: "Can't see your face",
};
// The checkbox is the choice; storage only sets it at load, so with storage blocked (cookies off for the site) it
// still holds until the page is reloaded.
$("gaze-live").checked = store.get("grc_live_gaze") !== "0";
const gazeWanted = () => $("gaze-live").checked;
$("audio-only").checked = store.get("grc_audio_only") === "1";
const audioOnly = () => $("audio-only").checked;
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
  liveStatus = u ? u.status : null;
  drawLight(u && u.light);
  const show = !!u && u.status !== "unavailable";
  // cleared once the hints give up mid-recording, so finishRec doesn't cover the notice with a partial estimate
  liveShareNow = recordingShare(u, recordingGaze);
  $("gaze-ring").hidden = !show; $("gaze-chip").hidden = !show;
  if (u && u.status === "unavailable") { liveOff = u.reason || ""; drawLiveOff(); }
  if (!show) return;
  $("gaze-ring").dataset.state = u.status; $("gaze-chip").dataset.state = u.status;
  $("gaze-text").textContent = GAZE_TEXT[u.status] || "";
}
function liveGazeOn() {
  if (liveGaze || !stream || !gazeWanted() || !hasPicture(stream)) return;   // audio only: nothing to watch
  $("gaze-summary").hidden = true;
  recordingGaze = false;           // turned on during a take, they'd see only its end: no "Live estimate" for it
  liveGaze = startLiveGaze($("preview"), drawLiveGaze);
}
function liveGazeOff() {
  if (liveGaze) liveGaze.stop();
  liveGaze = null; liveOff = null;
  drawLiveGaze(null);
}
// The "live hints couldn't run" notice. Once they give up no update comes, so a take keeps it shown (startRec,
// finishRec) instead of waiting for one. False when the hints haven't given up.
function drawLiveOff() {
  if (liveOff === null) return false;
  $("gaze-summary").hidden = false; $("gaze-summary").textContent = liveHintsOffText(liveOff);
  return true;
}
// "Remember these for next time" (Record): unticked, think time and live hints change for this visit only.
$("prefs-save").checked = store.get("grc_keep_prefs") !== "0";
const keepPrefs = () => $("prefs-save").checked;
$("prefs-save").addEventListener("change", (e) => {
  store.set("grc_keep_prefs", e.target.checked ? "1" : "0");
  if (e.target.checked) {
    store.set("grc_think", $("think-opt").value); store.set("grc_live_gaze", $("gaze-live").checked ? "1" : "0");
    store.set("grc_hide_video", hidePreview ? "1" : "0"); store.set("grc_audio_only", audioOnly() ? "1" : "0");
  }
});
// One choice, two places: the checkbox under the camera and "Live hints" in Settings.
function setLiveHints(on) {
  $("gaze-live").checked = on; $("st-live").value = on ? "1" : "0";
  if (keepPrefs()) store.set("grc_live_gaze", on ? "1" : "0");
  if (on) liveGazeOn(); else { liveGazeOff(); $("gaze-summary").hidden = true; }
}
$("st-live").value = $("gaze-live").checked ? "1" : "0";
$("gaze-live").addEventListener("change", (e) => setLiveHints(e.target.checked));
$("st-live").addEventListener("change", (e) => setLiveHints(e.target.value === "1"));

// "Hide video": the camera keeps recording; only the live preview is covered (remembered per browser).
let hidePreview = store.get("grc_hide_video") === "1";
// The same choice is "Hide my video" beside the camera (Record), which can be set before the camera is on.
// "Audio only" (same panel, `grc_audio_only`): the microphone alone is asked for and recorded, so there is no
// preview, no live hints and no eye-contact feedback for that answer.
const HIDDEN_TEXT = $("cam-hidden-text").textContent;
const AUDIO_ONLY_TEXT = "Audio only. Your microphone is on; no video is recorded.";
function applyHide() {
  const live = !!stream, mic = live && !hasPicture(stream);   // a live take with no picture
  const off = audioOnly();
  $("hide-video").checked = $("retry-hide-video").checked = hidePreview;
  $("retry-audio-only").checked = off;
  $("hide-video").disabled = $("retry-hide-video").disabled = off; $("gaze-live").disabled = off;
  $("cam-hide").hidden = !live || mic;
  $("cam-hide").textContent = hidePreview ? "Show video" : "Hide video";
  $("cam-hide").setAttribute("aria-pressed", String(hidePreview));
  $("cam-hidden-note").hidden = !(mic || (live && hidePreview));
  $("cam-hidden-text").textContent = mic ? AUDIO_ONLY_TEXT : HIDDEN_TEXT;
  $("preview").closest(".stage-wrap").classList.toggle("no-preview", mic || (live && hidePreview));
  $("cam-on").textContent = off ? "Turn on microphone" : "Turn on camera";
}
function setHide(on) {
  hidePreview = on;
  if (keepPrefs()) store.set("grc_hide_video", on ? "1" : "0");
  applyHide();
}
$("cam-hide").addEventListener("click", () => setHide(!hidePreview));
$("hide-video").addEventListener("change", (e) => setHide(e.target.checked));
$("retry-hide-video").addEventListener("change", (e) => setHide(e.target.checked));
// "Audio only" in either place (Record's panel, the exercise popup); `#audio-only` holds the choice.
const setAudioOnly = async (e) => {
  if (isRecording()) { e.target.checked = !e.target.checked; return; }   // not in the middle of a take
  $("audio-only").checked = e.target.checked;
  if (keepPrefs()) store.set("grc_audio_only", e.target.checked ? "1" : "0");
  const wasOn = !!stream;
  if (wasOn) cameraOff();                  // the stream in use is the other kind
  applyHide();
  if (wasOn) await cameraOn();
};
$("audio-only").addEventListener("change", setAudioOnly);
$("retry-audio-only").addEventListener("change", setAudioOnly);
applyHide();

function startRec() {
  if (!stream) return;
  const mic = !hasPicture(stream);         // "Audio only"
  const mime = (mic ? ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"]
    : ["video/webm;codecs=vp9,opus", "video/webm;codecs=vp8,opus", "video/webm", "video/mp4"])
    .find((m) => MediaRecorder.isTypeSupported(m)) || "";
  const mine = (chunks = []);                          // this take's data, never a later take's
  const owner = { retry, gen: answerGen, stream };     // who this take is for (finishRec)
  try {
    recorder = owner.recorder = new MediaRecorder(stream, { ...(mime ? { mimeType: mime } : {}),
      ...(mic ? { audioBitsPerSecond: REC_BITS.audioBitsPerSecond } : REC_BITS) });
    recorder.ondataavailable = (e) => { if (e.data.size) mine.push(e.data); };
    recorder.onstop = () => finishRec(owner);
    recorder.start(1000);
  } catch {
    // The camera stopped during think time (its tracks ended without an "ended" event): no recording, the camera
    // off, and Start recording and Analyze back as before think time.
    recorder = null;
    cameraStopped();
    recControlsBack();
    return;
  }
  recT0 = performance.now(); recCapped = false;
  if (liveGaze) liveGaze.reset();
  // still loading, the model would measure only the end of the take: no "Live estimate" for it
  recordingGaze = liveStatus !== "loading"; liveShareNow = null;
  if (!drawLiveOff()) $("gaze-summary").hidden = true;        // the last take's "Live estimate" goes
  $("rec-time").textContent = "0:00";
  $("rec-badge").hidden = false;
  deskState("rec");
  $("rec-goal").hidden = !(retry && retry.exercise && retry.exercise.goalText);
  const limit = recLimit();
  $("rec-limit").textContent = limit ? " / " + clock(limit) : "";
  recTimer = setInterval(() => {
    const s = (performance.now() - recT0) / 1000;
    $("rec-time").textContent = clock(s);
    $("rec-badge").classList.toggle("over", !!limit && s > limit);
    if (s >= MAX_REC_S && isRecording()) { recCapped = true; stopRec(); }
  }, 250);
  $("rec-start").hidden = true; $("rec-stop").hidden = false; $("rec-redo").hidden = true;
  setFile(null);
  $("go-hint").textContent = "Recording…";
}
function stopRec() { if (isRecording()) recorder.stop(); }
function finishRec(owner) {
  if (recorder !== owner.recorder) return;             // a newer take started before this stop came: it's that one's page now
  clearInterval(recTimer);
  recordingGaze = false;
  if (owner.retry !== retry || owner.gen !== answerGen) return dropTake(owner);
  if (liveGaze && liveShareNow !== null) {
    $("gaze-summary").hidden = false;
    $("gaze-summary").textContent = "Live estimate: you looked at the camera about " + Math.round(liveShareNow * 100) +
      "% of the time your face was visible. The analysis measures it properly.";
  } else drawLiveOff();
  const seconds = (performance.now() - recT0) / 1000;
  const type = (recorder.mimeType || (hasPicture(owner.stream) ? "video/webm" : "audio/webm")).split(";")[0];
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
  deskState("done");
  if (recCapped && file) $("go-hint").textContent = recordingStoppedText(MAX_REC_S) + (question ? "" : " No question chosen: content won't be graded.");
}
// A take whose answer was reset or replaced after Stop (the menu or Back left its exercise, an exercise started, a
// video was chosen): its recording goes, and so does the camera it used if still on, as after any take. The answer
// now on the page keeps its player, "Live estimate" and Analyze.
function dropTake(owner) {
  recorder = null; chunks = [];
  if (stream === owner.stream) cameraOff();
  $("rec-badge").hidden = true; $("rec-badge").classList.remove("over"); $("rec-goal").hidden = true;
  $("rec-start").hidden = false; $("rec-stop").hidden = true;
  deskState("idle");
}
// The recording desk's labels (Record page): where the take is, and a calm word during the countdown.
function deskState(k) {
  const DESK = {
    idle: ["01 / Get ready", "Standby", "Want a moment to think?", "Pick how long you see the question before the 3-2-1. Kept for every question."],
    prep: ["02 / Your take", "Get ready", "A pause is okay.", "If you lose your place, take a breath and keep going."],
    rec: ["02 / Your take", "Recording", "A pause is okay.", "If you lose your place, take a breath and keep going."],
    done: ["03 / Send it", "Take ready", "Happy with it?", "Analyze it, or record again: nothing is sent until you press Analyze."],
  };
  const [step, state, h, p] = DESK[k];
  $("desk-step").textContent = step; $("desk-state").textContent = state;
  $("desk-state").dataset.state = k;
  $("think-h").textContent = h; $("think-p").textContent = p;
}
// Think time and a 3-2-1 countdown before the recorder starts (logic.js prepPhase). The camera and the
// live hints are already on, so this is also the time to fix the light. The length is a choice kept for every
// question (localStorage `grc_think`), read from the select itself, so it holds with storage blocked too; "No think
// time" still keeps the countdown.
$("think-opt").value = String(thinkSeconds(store.get("grc_think")));
// The same choice is in Settings ("Think time"); either select sets both.
function setThink(value) {
  const v = String(thinkSeconds(value));
  $("think-opt").value = v; $("st-think").value = v;
  if (keepPrefs()) store.set("grc_think", v);
}
$("st-think").value = $("think-opt").value;
$("think-opt").addEventListener("change", (e) => setThink(e.target.value));
$("st-think").addEventListener("change", (e) => setThink(e.target.value));
function beginPrep() {
  if (!stream || prep || isRecording()) return;
  if (!camLive()) return cameraStopped();
  if (memDeletes && question && question.practice_id) { $("go-hint").textContent = MEM_DELETING_TEXT; return; }
  prep = { t0: performance.now(), thinkS: thinkSeconds($("think-opt").value), timer: null };
  $("prep-q").textContent = question && question.question_text
    ? "“" + question.question_text + "”" : "No question: answer whatever you'd like to practice.";
  $("prep").hidden = false;
  deskState("prep");
  $("rec-start").hidden = true; $("rec-redo").hidden = true;
  $("go").disabled = true;               // no Analyze during think time: the recorder would start behind it
  tickPrep();
  if (prep) prep.timer = setInterval(tickPrep, 100);
  $("prep-skip").focus();
}
function tickPrep() {
  if (!prep) return;
  const t = (performance.now() - prep.t0) / 1000;
  const p = prepPhase(t, prep.thinkS);
  if (p.phase === "go") { endPrep(); startRec(); return; }
  // the ring empties as the phase runs out: think time, then each 3-2-1 on its own
  const left = p.phase === "think" ? 1 - t / prep.thinkS : 1 - ((t - prep.thinkS) % 1);
  $("prep-arc").setAttribute("stroke-dashoffset", String(Math.round((1 - Math.max(0, Math.min(1, left))) * 1000) / 10));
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
  deskState(file ? "done" : "idle");
  recControlsBack();
}
// Start recording and Analyze as before think time: the answer chosen before, if any, can be analyzed again.
function recControlsBack() {
  $("rec-start").hidden = false; $("rec-stop").hidden = true;
  $("rec-redo").hidden = !(file && fileSource === "recorded");
  $("go").disabled = !file || checkingLength || choosing;
}
$("prep-skip").addEventListener("click", () => { if (prep) { prep.t0 = performance.now() - prep.thinkS * 1000; tickPrep(); } });
$("prep-cancel").addEventListener("click", () => { cancelPrep(); $("rec-start").focus(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && prep) cancelPrep(); });
$("rec-start").addEventListener("click", beginPrep);
$("rec-stop").addEventListener("click", stopRec);
$("rec-redo").addEventListener("click", async () => { resetAnswer(); await cameraOn(); });

function resetAnswer() {
  stopRec();
  answerGen++;
  deskState("idle");
  setFile(null);
  clearTake();
  showError("");
}
// The last take's player, "Record again" and "Live estimate" go, and the camera's place shows again: the answer is no
// longer that take. A "live hints couldn't run" notice for the camera still on stays.
function clearTake() {
  if (playbackUrl) { URL.revokeObjectURL(playbackUrl); playbackUrl = null; }
  $("playback").removeAttribute("src"); $("playback").hidden = true;
  $("preview").hidden = false; $("rec-redo").hidden = true;
  if (!stream) $("cam-empty").hidden = false;
  if (!drawLiveOff()) $("gaze-summary").hidden = true;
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
  $("file-hint").dataset.empty = "1";             // shown only on the Upload tab (styles.css)
  $("file-hint").textContent = "No answer yet · .mp4 .mov .webm .mkv .avi · up to " + MAX_MB + " MB and " + MAX_VIDEO_S / 60 + " min";
  goHint();
  if (!f) return;
  // A chosen video replaces the last take, so the Record tab stops showing it: Analyze sends the video. A refused
  // one never gets here (chooseUpload reads its length first, so nothing here refuses it later); a take's answer
  // before it went when it started (startRec), so an empty take leaves none.
  if (source !== "recorded") clearTake();
  const problem = fileProblem(f);
  if (problem) return showError(problem);
  file = f; fileSource = source; fileSeconds = seconds;
  attemptFor = null;                       // a new answer: analyze() gives it a new attempt_id
  const mb = (f.size / 1048576).toFixed(1) + " MB";
  $("file-hint").dataset.empty = "0";
  $("file-hint").textContent = source === "recorded" ? "Recorded answer · " + clock(seconds || 0) + " · " + mb : f.name + " · " + mb;
  $("go").disabled = choosing;             // a take handed over while a video is being chosen waits for it too
  goHint();
}
// Why the page can't send this file, or "" (its type, over MAX_MB, empty).
function fileProblem(f) {
  const ext = (f.name.match(/\.[^.]+$/) || [""])[0].toLowerCase();
  if (!EXT.includes(ext)) return "That file type (" + (ext || "none") + ") isn't supported. Use one of " + EXT.join(", ") + ".";
  if (f.size > MAX_MB * 1024 * 1024) return "That file is larger than " + MAX_MB + " MB.";
  if (!f.size) return "That recording is empty. Check your camera and try again.";
  return "";
}
// Analyze's hint when nothing is under way: what it needs first, or what the answer is sent with; while a chosen
// video's length is read (chooseUpload), that it waits for it.
const CHECKING_LENGTH_TEXT = "Checking the video's length…";
function goHint() {
  $("go-hint").textContent = choosing ? CHECKING_LENGTH_TEXT : !file ? "Record or choose a video first."
    : question ? "" : "No question chosen: content won't be graded.";
}
// An uploaded video's length in seconds, read from its metadata by a detached <video> (nothing is sent). Resolves
// null when the browser can't tell (an unknown format, no duration in the file) within DURATION_WAIT_MS: then the
// video is taken and sent, and the speech and face services measure it: over 10 minutes, POST /analyze answers 422
// with a message that is shown as is (no "Try the upload again"). One read per file, so Analyze waits for the same one.
const DURATION_WAIT_MS = 5000;
let durationRead = { file: null, seconds: null };
function readDuration(f) {
  if (durationRead.file === f) return durationRead.seconds;
  const seconds = new Promise((resolve) => {
    const v = document.createElement("video"), url = URL.createObjectURL(f);
    let timer = null;
    const end = (secs) => {
      clearTimeout(timer);
      v.onloadedmetadata = v.onerror = null;
      v.removeAttribute("src"); URL.revokeObjectURL(url);
      resolve(secs);
    };
    timer = setTimeout(() => end(null), DURATION_WAIT_MS);
    v.preload = "metadata"; v.muted = true;
    v.onloadedmetadata = () => end(Number.isFinite(v.duration) && v.duration > 0 ? v.duration : null);
    v.onerror = () => end(null);
    v.src = url;
  });
  durationRead = { file: f, seconds };
  return seconds;
}
// Not while a recording runs (the Upload tab leaves it running): when it stops it would replace the chosen video.
const RECORDING_BUSY_TEXT = "You're still recording: go back to “Record here” and stop it first, then choose a video.";
// A file the page refuses only says why: the answer before it (a take with its player, another video) stays as it was.
// So its length is read before it replaces that answer (at most DURATION_WAIT_MS, Analyze waiting): over the limit it
// is refused too, and one the browser can't measure is taken. A later choice (also one refused), a take (recT0) or
// think time started, the answer reset or the page left meanwhile wins: the video is dropped. A take stopped before
// the choice and handed over meanwhile doesn't: the video replaces it, as it would right after Stop (finishRec).
let choice = 0, choosing = false;           // the last video chosen; true while its length is read
async function chooseUpload(f) {
  if (!f) return;
  if (isRecording()) return showError(RECORDING_BUSY_TEXT);
  const mine = ++choice, gen = answerGen, take = recT0, view = current;
  const problem = fileProblem(f);
  if (problem) { if (choosing) endChoosing(); return showError(problem); }
  choosing = true; $("go").disabled = true; goHint();
  const seconds = await readDuration(f);
  if (mine !== choice) return;              // a later choice decides
  const tooLong = videoTooLong(seconds);
  if (gen === answerGen && recT0 === take && stillOn(view)) {
    if (!tooLong) { choosing = false; answerGen++; return setFile(f, "upload", seconds); }
    showError(tooLong);
  }
  endChoosing();
}
// Analyze back for the answer on the page, unless a take or Analyze's own length check has it.
function endChoosing() {
  choosing = false;
  if (!isRecording() && !checkingLength) { $("go").disabled = !file || !!prep; goHint(); }
}
$("choose").addEventListener("click", () => { if (isRecording()) showError(RECORDING_BUSY_TEXT); else $("file").click(); });
// The input is cleared once its file is read: a browser fires "change" only for a selection that differs from what
// the input holds, so choosing the same video again (after a recording replaced it, or it was refused) still counts.
$("file").addEventListener("change", (e) => { const f = e.target.files[0]; e.target.value = ""; chooseUpload(f); });
const drop = $("drop");
["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => { const f = e.dataTransfer && e.dataTransfer.files[0]; if (f) chooseUpload(f); });
// A file dropped anywhere else would make the browser leave the app to show it (dropped text still works).
const hasFiles = (e) => !!e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");
["dragover", "drop"].forEach((t) => document.addEventListener(t, (e) => { if (hasFiles(e)) e.preventDefault(); }));

/* ---------- POST /analyze (with POST /uploads first; see runAnalysis) ---------- */
// The steps on the processing page. Upload is measured; the server steps are estimates (progress.js).
let stageTimer = null, tipTimer = null;
const STEP_SUB = {
  speech: "Transcript, pace, fillers, pauses", face: "Face, gaze and head pose", grade: "Against the interview rubric",
};
const SR_TEXT = { upload: "Uploading", speech: "Listening and watching eye contact", grade: "Grading your content" };
let lastSpoken = "";
// `extra.busy`: the page waits to try a busy server again (busyRetry): said for the upload step and read out.
function drawSteps(p, extra = {}) {
  STEPS.forEach((k) => {
    const li = document.querySelector('#pc-steps [data-step="' + k + '"]');
    const s = p.steps[k];
    li.dataset.state = s.state;
    li.querySelector(".pstep-bar i").style.width = Math.round(s.frac * 100) + "%";
    let sub = STEP_SUB[k] || "";
    if (k === "upload") sub = s.state === "done" ? "Done" : extra.busy || extra.uploadText || "Starting…";
    else if (s.state === "skipped") sub = "Skipped: no question, so content isn't graded";
    else if (k === "grade" && s.state === "waiting") sub = "Starts once the transcript is ready";
    else if (s.state === "done") sub = "Done";
    li.querySelector(".pstep-sub").textContent = sub;
  });
  const now = STEPS.find((k) => p.steps[k].state === "active");
  const text = extra.busy || (now ? SR_TEXT[now] || SR_TEXT.speech : "Done") + "…";
  if (text !== lastSpoken) { $("stage").textContent = text; lastSpoken = text; }
  $("pc-slow").hidden = !p.slow;
}
function startTips() {
  let i = Math.floor(Math.random() * WAIT_TIPS.length);
  const next = () => { $("pc-tip").textContent = WAIT_TIPS[i % WAIT_TIPS.length]; i += 1; };
  next();
  clearInterval(tipTimer);
  tipTimer = setInterval(next, 7000);
}

// One XMLHttpRequest (for its upload progress) as a promise: {status, body, sent, retryAfter}, status 0 when nothing
// came back; `sent`: the whole request went out (so a lost /analyze may still be running on the server); retryAfter:
// the Retry-After header (busyRetry). The job keeps it so Cancel can abort it.
function send(me, method, url, data, { headers = {}, onProgress = null, onSent = null } = {}) {
  return new Promise((resolve) => {
    const x = new XMLHttpRequest();
    let sent = false;
    me.xhr = x;
    x.open(method, url);
    x.responseType = "json";
    Object.entries(headers).forEach(([k, v]) => x.setRequestHeader(k, v));
    if (onProgress) x.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded, e.total); };
    x.upload.onload = () => { sent = true; if (onSent) onSent(); };
    x.onload = () => resolve({ status: x.status, body: x.response, sent, retryAfter: x.getResponseHeader("Retry-After") });
    x.onerror = x.onabort = () => resolve({ status: 0, body: null, sent });
    x.send(data);
  });
}

// Upload and analyze one answer. Cloud Run refuses request bodies over 32 MiB, so the video goes straight to
// storage when api-service offers it (POST /uploads, then a PUT to the URL it signed), and /analyze gets only
// its upload_id. Without a direct upload (404: local compose) or when it fails, a small enough file goes to
// /analyze itself (logic.js uploadStep). With cookies off, /analyze can't find a direct upload (each call is a new
// browser to the server), so a small file skips POST /uploads, and a big one goes as multipart only where there is
// no direct upload (404), else stops there (stage "cookies"). With cookies on, a POST /uploads refused for want of
// the cookie (403) is asked once more after a GET /me (call()). Refused again
// after a GET /me that answered, the cookie isn't being kept: an answer that needs it (a typed Session ID, a round)
// stops there, as /analyze would refuse it only after the whole upload, and `stuck` tells analysisFailed not to offer
// "Try again" for this video. An upload /analyze can't find is sent once more as multipart when it fits (else "Try the
// upload again" sends it anew, once: analysisFailed). Resolves {status, body, stage, direct, sent, stuck}; stage says
// which call answered. Cancel (me.ctl) also ends the waits for GET /me at once: the start-up one here, and the one
// call() asks after a refused POST /uploads.
// The call that starts the analysis, POST /uploads or a multipart /analyze, refused as the server busy is sent again
// by itself (busyRetry; Cancel ends its wait). Not an /analyze with an upload_id: the server drops that upload
// however it answers, so "Try the upload again" uploads it anew.
async function runAnalysis(me, f, fields, ui) {
  const route = uploadRoute(f.size, navigator.cookieEnabled);
  await untilAborted(meReady, me.ctl.signal);          // as call() does: the XHRs below don't go through it
  if (me.cancelled) return {};
  const busy = { say: ui.busy, signal: me.ctl.signal };
  let step = "multipart", stage = "ticket", uploadId = "", stuck = false;
  if (route === "ticket") {
    const ticket = await busyRetry(() => call("/uploads", { method: "POST", headers: { "content-type": "application/json" },
      signal: me.ctl.signal, body: JSON.stringify({ filename: f.name, content_type: videoType(f.name, f.type), size: f.size }) }), busy);
    if (me.cancelled) return {};
    step = uploadStep("ticket", ticket.status, f.size, ticket.body, navigator.cookieEnabled);
    if (step === "needs_cookies") return { status: 0, body: null, stage: "cookies" };
    stuck = !!ticket.afterMe && noIdentity(ticket.status, ticket.body);
    const needsCookie = fields.some(([k]) => k === "session_id" || k === "practice_id");
    if (step === "fail" || step === "retry" || (stuck && needsCookie)) return { ...ticket, stage };   // the server's answer, if it gave one
    if (step === "direct") {
      const t = ticket.body;
      stage = "put";
      // Not done (ui.sent) when the PUT's bytes are sent: Cancel before storage answers, or before the /analyze below
      // is sent, stops it with nothing analyzed, so the page must not show it uploaded yet (index.html's Cancel note).
      const put = await send(me, t.method || "PUT", t.url, f, { headers: t.headers || {}, onProgress: ui.progress });
      if (me.cancelled) return {};
      step = uploadStep("put", put.status, f.size);
      if (step === "retry") return { ...put, stage };
      if (step === "direct") uploadId = t.upload_id;
      else ui.restart();                                 // the progress bar starts over for the fallback
    }
  }
  // The upload is done once /analyze is sent whole, with the video or its upload_id: from then on the server has the
  // answer and finishes it even after Cancel (analysisMayFinish).
  const post = (id) => {
    const fd = new FormData();
    if (id) fd.append("upload_id", id); else fd.append("video", f);
    fields.forEach(([k, v]) => fd.append(k, v));
    return send(me, "POST", api("/analyze"), fd, { headers: PAGE_HEADERS, onSent: ui.sent, ...(id ? {} : { onProgress: ui.progress }) });
  };
  const start = (id) => (id ? post(id) : busyRetry(() => post(""), busy));
  let r = await start(uploadId);
  if (uploadId && !me.cancelled && uploadLost(r.status, r.body, f.size)) {
    uploadId = ""; ui.restart();
    r = await start("");
  }
  return { ...r, stage: "analyze", direct: !!uploadId, stuck };
}

let checkingLength = false;
let lostFile = null;              // the video whose direct upload /analyze couldn't find on the last try
let identityFile = null;          // the video /analyze refused for want of the cookie on the last try, after a GET /me
async function analyze() {
  // Not during think time or a recording: the recorder would start (or keep going) behind the processing page.
  if (!file || job || checkingLength || choosing || prep || isRecording()) return;
  // A chosen video whose length the browser didn't give when it was chosen (chooseUpload): read once more (at most
  // DURATION_WAIT_MS), since over the limit the server would refuse it, but only after the whole upload.
  if (fileSeconds === null && fileSource !== "recorded") {
    const f = file;
    checkingLength = true; $("go").disabled = true; $("go-hint").textContent = CHECKING_LENGTH_TEXT;
    try { const s = await readDuration(f); if (file === f && s !== null) fileSeconds = s; }
    finally { checkingLength = false; }
    if (file !== f || choosing) return;      // replaced, or another video being chosen, meanwhile
    $("go-hint").textContent = question ? "" : "No question chosen: content won't be graded.";
    if (prep || isRecording()) return;       // "Start recording" meanwhile: cancelPrep gives Analyze back
    $("go").disabled = false;
    if (!["record", "retry"].includes(current)) return;   // left the page meanwhile: don't start
  }
  // A round answer waits while "Delete practice memory" is out, as a take does (beginPrep): its round may be gone,
  // and the Delete's answer would drop the follow-up page under the analysis. The Delete's answer clears the hint.
  if (memDeletes && question && question.practice_id) { $("go-hint").textContent = MEM_DELETING_TEXT; return; }
  const tooLong = videoTooLong(fileSeconds);
  if (tooLong) return showError(tooLong);
  // The Advanced Session ID belongs to the Record page's non-round answer only, and is used once (onResult, sidUsed); a
  // round answer leaves it in place (drawSidNote says so). With cookies off, or shaped like a round answer's own ID,
  // it is refused here: the server would refuse it too, but only after the whole upload.
  const sid = retry || roundAnswer() ? "" : $("sid").value.trim();
  const sidProblem = sessionIdProblem(sid, navigator.cookieEnabled);
  if (sidProblem) return showError(sidProblem);
  // A practice answer keeps its attempt_id on "Try the upload again", and gets a new one for another question.
  if (attemptFor !== questionKey(question)) { attemptId = randomId().slice(0, 32); attemptFor = questionKey(question); }
  const f = file, q = question, fields = [];
  if (sid) fields.push(["session_id", sid]);
  if (q) fields.push(["question_id", q.question_id || ""], ["question_text", q.question_text || ""]);
  if (q && q.company_context) fields.push(["company_specific", "true"], ["company", q.company_context.company]);
  if (q && q.practice_id) fields.push(["practice_id", q.practice_id], ["attempt_id", attemptId]);   // tracked in learner memory
  if (retry && retry.parent) fields.push(["parent_session_id", retry.parent]);

  showError("");
  $("sid-used").hidden = true;             // about the answer before this one
  $("pc-file").textContent = fileSource === "recorded" ? "Recorded answer" : f.name;
  $("pc-nav").hidden = true;
  const t0 = performance.now(), hasQuestion = !!q, durationS = fileSeconds;
  let uploadFrac = 0, uploadedAt = null, uploadText = "", busyText = "";
  const tick = () => {
    const now = performance.now();
    $("elapsed").textContent = Math.round((now - t0) / 1000) + " s";
    drawSteps(analysisProgress({ uploadFrac, hasQuestion, durationS,
      sinceUpload: uploadedAt === null ? null : (now - uploadedAt) / 1000 }), { uploadText, busy: busyText });
  };
  const ui = {
    progress: (loaded, total) => { uploadFrac = loaded / total; uploadText = Math.round(uploadFrac * 100) + "% of " + (total / 1048576).toFixed(1) + " MB"; },
    sent: () => { uploadFrac = 1; if (uploadedAt === null) uploadedAt = performance.now(); },
    restart: () => { uploadFrac = 0; uploadedAt = null; uploadText = ""; },
    // waiting `s` seconds to try a busy server again (0: over): the upload step says so, and starts over after it
    busy: (s) => { busyText = s ? busyWaitText(s) : ""; ui.restart(); tick(); },
  };
  tick();
  clearInterval(stageTimer);
  stageTimer = setInterval(tick, 250);
  startTips();
  show("processing");

  // ctl: Cancel aborts it, which stops every wait of this job but the XHR (aborted on its own).
  const me = job = { cancelled: false, xhr: null, ctl: new AbortController() };
  // The menu stays locked (job) until the outcome is on screen, not just until the reply: a menu click in between
  // would clear the exercise or drill (show → setRetry) that onResult and fail still read.
  const release = () => { if (job === me) job = null; };
  runAnalysis(me, f, fields, ui).then((out) => {
    clearInterval(stageTimer); clearInterval(tipTimer);
    // Sent whole, so it may still be saved under its Session ID, and counted toward its round: read that again now
    // (and when Home is next shown), so a question the server counted isn't offered again.
    if (analysisMayFinish(out)) { sidUsed(sid); if (q && round && q.practice_id === round.practice_id) rereadRound(); }
    if (me.cancelled) { release(); return show(retry ? "retry" : "record"); }
    // No cookie came with the answer although cookies are on: ask for one now, so the next calls go with it.
    // The answer itself isn't sent again by itself (it was analyzed, or refused only after the whole upload).
    const noCookie = noIdentity(out.status, out.body) || (out.body && out.body.history && out.body.history.reason === "no_cookie");
    const asked = out.stage === "analyze" && noCookie && !cookiesOff() ? identify() : null;
    if (out.stage === "analyze" && out.status === 200 && out.body) {
      lostFile = null; identityFile = null;
      // a short beat with every step checked off, so the finish is visible
      drawSteps(analysisProgress({ finished: true, hasQuestion }));
      return setTimeout(() => { release(); onResult(out.body, sid, f); }, REDUCED_MOTION ? 0 : 450);
    }
    analysisFailed(me, out, q, sid, f, asked).finally(release);
  });
}
// `asked`: the GET /me analyze() asked after a refusal for want of the cookie (identify()), or null.
async function analysisFailed(me, out, q, sid, f, asked = null) {
  const { status, stage, body } = out, practiceId = (q && q.practice_id) || "";
  // A round answer refused as 401/404: is the round itself gone (memory deleted, another browser identity)?
  // The menu waits for this check, so Cancel can stop it: the failure is then shown as is.
  if (stage === "analyze" && practiceId && (status === 401 || status === 404)) {
    const r = await call("/practice-rounds/" + encodeURIComponent(practiceId), { signal: me.ctl.signal });
    // A follow-up's take goes with its page (dropRoundSelection), so its notice never says the recording is kept.
    if (r.status === 401 || r.status === 404) return roundLost(retry ? ROUND_GONE_FOLLOWUP_ANSWER_TEXT : ROUND_GONE_TEXT);
  }
  // Refused for want of the cookie: once that GET /me has answered, the same answer can go again with the cookie
  // ("Try again", keeping the recording); reloading is the advice only when it failed too. Cancel doesn't wait for
  // it, and offers the retry (which waits for it: runAnalysis waits for meReady). Once per video: refused again after
  // a GET /me that answered, the cookie isn't sticking (an answered /me doesn't say one was kept), so reload instead.
  // The same when POST /uploads already showed that for this video (out.stuck, runAnalysis).
  const answered = asked ? (await untilAborted(asked, me.ctl.signal)) !== false : false;
  const identified = answered && identityFile !== f && !out.stuck;
  identityFile = answered ? f : null;
  // "try again" sends a fresh attempt_id; not for an upload analyzed before, which is no attempt_id clash
  if (stage === "analyze" && practiceId && status === 409 && !uploadAlreadyAnalyzed(status, body)) attemptFor = null;
  // A direct upload /analyze couldn't find: "Try the upload again" once, after asking GET /me again in case the cookie
  // changed between the calls; lost again, a final message instead of sending the same video over and over.
  const lost = stage === "analyze" && !!out.direct && uploadNotFound(status, body), lostAgain = lost && lostFile === f;
  lostFile = lost ? f : null;
  if (lost && !lostAgain && !cookiesOff()) identify();
  // the message, with "Try the upload again" only where trying again can help (logic.js analysisFailure)
  const { msg, canRetry } = analysisFailure(out, { practiceId, sid, cookieEnabled: navigator.cookieEnabled, lostAgain, identified });
  fail(sayTooBig(out, msg), canRetry);
}
function fail(msg, canRetry) { show(retry ? "retry" : "record"); showError(msg, canRetry); $("answer-kit").scrollIntoView({ block: "start" }); }
// The practice round this answer (or the follow-up request) was for no longer exists: back to Home. A Record-page
// answer keeps its recording (index.html has its wording); a follow-up answer's take goes with the Follow-up page,
// and the follow-up request has its own wording.
const ROUND_GONE_TEXT = $("round-gone").textContent;
const ROUND_GONE_FOLLOWUP_ANSWER_TEXT = "Your practice round is no longer available, so that follow-up answer wasn't " +
  "analyzed and its recording was discarded. Start a new round or pick another question.";
const ROUND_GONE_FOLLOWUP_TEXT = "Your practice round is no longer available (its practice memory may have been " +
  "deleted), so there's no follow-up for it. Start a new round or pick another question.";
function roundLost(text = ROUND_GONE_TEXT) {
  dropRoundSelection();
  show("practice");
  $("round-gone").textContent = text;
  $("round-gone").hidden = false;
  $("round-gone").scrollIntoView({ block: "center" });
}
$("go").addEventListener("click", analyze);
// Cancel stops the upload, and any wait for GET /me or for the round check. Once the video is uploaded the server
// finishes the analysis anyway (and saves it).
$("cancel").addEventListener("click", () => {
  if (!job) return;
  job.cancelled = true;
  job.ctl.abort();
  if (job.xhr) job.xhr.abort();
});

// `f` is the video that was analyzed (the review plays it), not whatever `file` holds by now.
function onResult(r, sentSid = "", f = file) {
  r._created_at = new Date().toISOString();
  resultExercise = retry && retry.exercise && retry.exercise.goal ? retry.exercise : null;
  resultGoal = resultExercise ? resultExercise.goal : null;
  goalFresh = !!resultExercise;            // its goal shows in a popup first (goalHero)
  resultTry = resultExercise && !retry.drill && !retry.round ? retry.attempt || 2 : null;
  if (retry && retry.drill && resultGoal) {
    resultExercise = { ...resultExercise, promptIndex: retry.promptIndex || 0 };
    saveDrillResult(retry.drill, goalCheck(resultGoal, r)[0]);
  }
  recordRoundAnswer(r);
  setReviewVideo(r.session_id, f);        // keep the video for "Review your video" before the form resets
  const asked = questionOf(r) || question;
  if (asked && asked.question_text) answeredTexts.add(asked.question_text);
  const from = retry && retry.drill ? "drills" : "practice";
  const wasHomePick = !retry;             // the question picked on Home was just answered
  if (sentSid && $("sid").value.trim() === sentSid) $("sid").value = "";   // a typed Session ID names one answer
  resetAnswer();                          // first: an exercise's end then puts the Record page's own take back (setRetry)
  setRetry(null);
  // Home no longer offers it as "ready", and Record's box no longer names it: the next answer goes without it
  if (wasHomePick) { chosen = false; picked = null; question = null; drawChosen(); }
  openResult(r, null, from);
}

// Home's hero: start, or look at a sample first (loadSample, below).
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

// The sample (both "See a sample result" buttons wait while it loads; it can wait behind the start-up GET /me). It
// opens only if Home is still on screen and nothing has started meanwhile (stillOn). A failure is said on Home, under
// the button pressed (`errId`), until the next press: never in the answer kit's #err, which is on the Record page.
async function loadSample(errId) {
  if ($("sample").disabled) return;
  const from = current, busy = (on) => { $("sample").disabled = on; $("hero-sample").disabled = on; };
  $("sample-err").hidden = true; $("hero-sample-err").hidden = true;
  busy(true);
  try {
    const r = await request("/sample");
    if (stillOn(from)) { resultGoal = null; resultExercise = null; openResult(r, null); }
  } catch (e) {
    if (stillOn(from)) { $(errId).textContent = "Couldn't load the sample result: " + e.message; $(errId).hidden = false; }
  } finally { busy(false); }
}
$("sample").addEventListener("click", () => loadSample("sample-err"));
$("hero-sample").addEventListener("click", () => loadSample("hero-sample-err"));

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
// The task overlay, shown or hidden. While shown, the page behind it is inert: no key reaches a control there (the
// menu, Ask Pavlos), also out of fullscreen (Esc, or a fullscreen the browser refused).
function calOverlay(on) {
  $("cal").hidden = !on;
  for (const sel of ["header", "main"]) document.querySelector(sel).inert = on;
}

// Withdrawal codes this browser was given (logic.js), oldest first, in localStorage grc_withdraw_codes. Pages from
// before the cookie kept one code in grc_withdraw_code, overwritten by each new consent: it is read into the list
// and left in place. "Withdraw consent" sends every code, so calibrations under an older pseudonym are reached too.
const savedCodes = () => withdrawCodesFrom(store.get("grc_withdraw_codes"), store.get("grc_withdraw_code"));
function showCode(code) {
  const codes = code ? addWithdrawCode(savedCodes(), code) : savedCodes();
  if (codes.length) store.set("grc_withdraw_codes", JSON.stringify(codes));
  const c = withdrawCode(code) || codes.at(-1) || "";   // Settings shows the newest
  $("st-code").hidden = !c; $("st-code-text").textContent = c;
  if (code) { $("cal-code").hidden = false; $("cal-code-text").textContent = code; }
}
document.querySelectorAll("[data-copy]").forEach((b) => b.addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($(b.dataset.copy).textContent); b.textContent = "Copied"; }
  catch { b.textContent = "Select and copy"; }
  setTimeout(() => { b.textContent = "Copy"; }, 2000);
}));

// The calibration's status goes to the popup and to Settings, which shows it once the popup is closed.
function setCalStatus(text) { $("cal-status").textContent = text; $("st-cal-status").textContent = text; }
const CAL_CANCELLED_TEXT = "Calibration cancelled, nothing uploaded.";
const CAL_CAMERA_STOPPED_TEXT = "The camera stopped, so the calibration wasn't saved. Start it again.";
let calWait = null;               // {closed, ctl} while calibrate waits for consent and the camera, before the task starts
let calBusy = false;              // from Start until the run's outcome (consent, camera, task, upload)
// {sid, video, task, consent}: a recorded task whose upload was refused as busy (429), failed (5xx), got no answer or
// found an earlier upload still being measured (409). "Upload again" sends the same clip and step times (no new task),
// until the popup is closed or a new calibration starts. `consent`: the choice the server holds for this session.
let calKept = null;
function keepCal(k) { calKept = k; $("cal-retry").hidden = !k; }

async function runCalibration() {
  const start = $("cal-start");
  keepCal(null);
  setCalStatus("");
  // consent and the clip would come from two different browsers to the server: refuse before the minute is spent
  if (cookiesOff()) { setCalStatus(CALIBRATION_NEEDS_COOKIES_TEXT); return; }
  if (isRecording()) { setCalStatus("Stop your recording first."); return; }
  if (window.isSecureContext === false) { setCalStatus("The calibration needs a secure page (https://) or localhost."); return; }
  if (!navigator.mediaDevices || !window.MediaRecorder) { setCalStatus("This browser can't record video, so it can't run the calibration."); return; }
  start.disabled = true; calBusy = true;            // one calibration at a time (a double click sent two)
  try { await calibrate(); } finally { start.disabled = false; calBusy = false; }
}
async function calibrate() {
  cameraOff();
  // Its own new session id, never the Record page's Session ID: answers never share a calibration's id.
  const sid = "cal" + new Date().toISOString().replace(/[-:.TZ]/g, "").slice(0, 14) + "_" + randomId().slice(0, 12);
  const consent = $("consent").checked;            // the choice sent now; the box can still change before the upload
  // Until the task starts, closing the popup gives the calibration up, and so does a recording, think time or an
  // analysis started meanwhile: its overlay and second camera would cover them. Closing it also ends a wait to send
  // the consent again to a busy server (ctl, read when the wait starts: reopening the popup replaces an aborted one).
  const w = calWait = { closed: false, ctl: new AbortController() };
  const gaveUp = () => w.closed || isRecording() || !!prep || !!job;
  let camStream;
  try {
    // 1. consent (sent before the task; false is a valid answer)
    setCalStatus("Saving your consent…");
    try { await sendConsent(sid, consent, calSay("Saving your consent…", () => w.ctl.signal)); }
    catch (e) { setCalStatus(w.closed && serverBusy(e.status, e.body) ? CAL_CANCELLED_TEXT : e.message); return; }
    if (gaveUp()) { setCalStatus(CAL_CANCELLED_TEXT); return; }
    // 2. camera
    setCalStatus("Waiting for the camera…");
    try { camStream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false }); }
    catch { setCalStatus("Camera access is needed for the calibration."); return; }
    if (gaveUp()) { camStream.getTracks().forEach((tr) => tr.stop()); setCalStatus(CAL_CANCELLED_TEXT); return; }
  } finally { if (calWait === w) calWait = null; }
  setCalStatus("");
  const mime = ["video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm"].find((m) => MediaRecorder.isTypeSupported(m)) || "";
  const rec = new MediaRecorder(camStream, { ...(mime ? { mimeType: mime } : {}), ...REC_BITS });
  const parts = []; rec.ondataavailable = (e) => { if (e.data.size) parts.push(e.data); };
  // over: the task ends early (the camera stopped); finished: every step ran to its end
  const c = cal = { sid, steps: [], t0: null, cancelled: false, over: false, finished: false, wake: null };
  // a wait that Cancel cuts short, so the overlay and the camera stop at once
  const wait = (ms) => new Promise((res) => { const timer = setTimeout(res, ms); c.wake = () => { clearTimeout(timer); res(); }; });
  const endEarly = () => { c.over = true; if (c.wake) c.wake(); };
  // The camera can stop mid-task (unplugged, or its permission taken back): the browser then stops the recorder too.
  camStream.getTracks().forEach((tr) => tr.addEventListener("ended", endEarly));
  $("cal-dialog").close();                          // a modal dialog would sit above the task overlay
  const overlay = $("cal"); calOverlay(true); calBlank();
  $("cal-cancel").focus();                          // keys go to the overlay, not to the Calibrate button behind it
  try { await overlay.requestFullscreen(); } catch { /* fullscreen is optional */ }

  const stopped = new Promise((resolve) => { rec.onstop = resolve; });
  rec.onstart = async () => {
    c.t0 = performance.now();                         // all step times are relative to the recording start
    const t = () => Math.round((performance.now() - c.t0) / 10) / 100;
    for (let i = 0; i < CAL_STEPS.length && !c.cancelled && !c.over; i++) {
      const step = CAL_STEPS[i];
      $("cal-step").textContent = "step " + (i + 1) + " of " + CAL_STEPS.length;
      calShow(step); c.steps.push({ target: step.target, start_s: t() });
      await wait(step.s * 1000);
      c.steps[c.steps.length - 1].end_s = t();
      calBlank();
      if (!c.cancelled && !c.over && i < CAL_STEPS.length - 1) await wait(CAL_GAP_MS);
    }
    c.finished = !c.cancelled && !c.over && c.steps.length === CAL_STEPS.length;
    if (rec.state !== "inactive") rec.stop();
  };
  let started = true;
  try { rec.start(); } catch { started = false; }    // its camera already stopped
  if (started) await stopped;
  endEarly();                                       // stopped on its own: the task's steps end too
  camStream.getTracks().forEach((tr) => tr.stop());
  if (document.fullscreenElement) { try { await document.exitFullscreen(); } catch { /* ignore */ } }
  calOverlay(false);
  openCalibration();                                // back to the popup for the result and the code
  if (c.cancelled) { setCalStatus(CAL_CANCELLED_TEXT); return; }
  // cut short: a task with missing or unfinished steps isn't sent (the server would refuse it, or keep it as complete)
  if (!c.finished) { setCalStatus(CAL_CAMERA_STOPPED_TEXT); return; }
  // 3. upload the clip + the step times
  const task = { schema_version: 1, session_id: sid, completed: c.finished, app_version: APP_VERSION,
    screen: { width_px: window.screen.width, height_px: window.screen.height }, steps: c.steps };
  await uploadCal({ sid, video: new Blob(parts, { type: "video/webm" }), task, consent });
}
// The calibration's calls are sent again to a busy server (busyRetry): the wait is said in the popup and Settings,
// then `text` again. `signal`: what ends the wait early (the popup closed before the task), or a function giving it, or none.
const calSay = (text, signal = null) => ({ say: (s) => setCalStatus(s ? busyWaitText(s) : text), signal });
// POST /sessions/{sid}/consent with this choice; a yes shows its withdrawal code. The last one sent is what counts.
async function sendConsent(sid, agree, busy) {
  const j = await request("/sessions/" + sid + "/consent", { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ training_consent: agree, consent_version: CONSENT_VERSION }), busy });
  if (j && j.training_consent && j.withdraw_code) showCode(j.withdraw_code);
}
// The server keeps measurements by the consent it holds for the session, so a box changed since that was sent (while
// consent was saved or the camera awaited, or before "Upload again") is sent first. The box is held from then until
// the reply: the clip goes with the choice it shows. Refused as the server busy (places filled during the minute), both
// are sent again by itself (busyRetry), also with the popup closed: the upload goes on. Refused as busy after that
// (429), a server error, no answer or still being measured: sending the same clip again can help, so it is kept for
// "Upload again" while the popup is open. Not after the popup was closed during the upload.
async function uploadCal(k) {
  const box = $("consent");
  box.disabled = true;
  try {
    if (box.checked !== k.consent) {
      setCalStatus("Saving your consent…");
      await sendConsent(k.sid, box.checked, calSay("Saving your consent…"));
      k.consent = box.checked;
    }
    const fd = new FormData();
    fd.append("video", k.video, "calibration.webm");
    fd.append("gaze_task", JSON.stringify(k.task));
    setCalStatus("Uploading calibration…");
    // already_measured: an earlier upload of this session (its reply lost) kept the measurements; saved all the same
    const j = await request("/sessions/" + k.sid + "/calibration", { method: "POST", body: fd, busy: calSay("Uploading calibration…") });
    setCalStatus("Calibration saved" + (j.keep_features ? " · measurements kept for training (thank you)" : " · nothing kept for training") +
      (j.status === "partial" ? " · face analysis was unavailable, so no measurements were made" : ""));
  } catch (e) {
    // 403: needs cookies; 409 still being measured: the server's text says to wait and upload again
    const plain = e.status === 403 || calibrationStillMeasured(e.status, e.body);
    setCalStatus((plain ? "" : "Upload failed: ") + e.message);
    if (calibrationRetryable(e.status, e.body) && $("cal-dialog").open) keepCal(k);
  } finally { box.disabled = false; }
}
$("cal-start").addEventListener("click", runCalibration);
$("cal-retry").addEventListener("click", async () => {
  const k = calKept;
  if (!k || calBusy) return;
  keepCal(null);
  $("cal-start").disabled = true; calBusy = true;
  try { await uploadCal(k); } finally { $("cal-start").disabled = false; calBusy = false; }
});
function openCalibration() {
  const d = $("cal-dialog");
  if (!d.open) { if (d.showModal) d.showModal(); else d.setAttribute("open", ""); }
}
// With cookies off the popup says at once that the calibration can't run (runCalibration refuses it too).
const calNote = () => (cookiesOff() ? CALIBRATION_NEEDS_COOKIES_TEXT : "");
// During think time the popup replaces it (cancelPrep): left running, the recorder would start behind the popup.
$("cal-open").addEventListener("click", () => {
  if (isRecording()) return;
  cancelPrep();
  reopenCalibration();
});
// "Ask Pavlos" (pavlos.js) asks first: its modal dialog ends think time the same way, and waits while recording,
// which would go on behind it with Stop out of reach. During the calibration task it does nothing, as Calibrate: the
// dialog would cover the task's targets while it records (no hint either: the overlay hides it).
document.addEventListener("pavlos:open", (e) => {
  if (cal && !cal.over) { e.preventDefault(); return; }
  if (isRecording()) { e.preventDefault(); $("go-hint").textContent = "Stop your recording first, then ask Pavlos."; return; }
  cancelPrep();
});
$("st-recal").addEventListener("click", reopenCalibration);
// During the task it does nothing: the popup would cover the task's targets (only the overlay's Cancel stops it).
// Reopened while consent, the camera or the upload is awaited: that run goes on, and its status
// ("Waiting for the camera…", "Uploading calibration…") stays. Only once the run is over is the old outcome cleared.
// The close aborted its controller, so a new one: a busy consent answered after this is still sent again (busyRetry).
function reopenCalibration() {
  if (cal && !cal.over) return;
  if (calWait) { calWait.closed = false; if (calWait.ctl.signal.aborted) calWait.ctl = new AbortController(); }
  if (!calBusy) setCalStatus(calNote());
  openCalibration();
}
// Closed (✕ or Esc) while consent or the camera is awaited: calibrate gives up when they answer, and a wait to send the
// consent again to a busy server ends at once. Closed during the upload: the upload goes on (its waits for a busy
// server too), and its outcome still shows in Settings. Closed after a failed upload: its kept clip goes.
$("cal-dialog").addEventListener("close", () => { if (calWait) { calWait.closed = true; calWait.ctl.abort(); } keepCal(null); });
$("cal-cancel").addEventListener("click", () => { if (cal) { cal.cancelled = true; if (cal.wake) cal.wake(); } });

/* ================= Results ================= */
// Opens a result on the Results screen. `saved` is the GET /sessions/{id} body when reopening.
function openResult(r, saved, from = "practice") {
  if (saved && saved.session) r._created_at = saved.session.created_at;
  resultsFrom = from;                      // its Back's label: show (drawResultsBack)
  lastResult = r;
  $("nav-results").disabled = false;
  renderResults(r, saved);
  // Opened from another page (Progress' Open) it is a new visit to Results: an earlier one leaves the trail, so the
  // page it was opened from goes on it, and Back goes there and on, never round between the two. An answer's own
  // result (from Record or the Follow-up page) still cuts the trail back to an earlier Results.
  if (!["record", "retry"].includes(current) && trail.includes("results")) trail.splice(trail.indexOf("results"), 1);
  show("results");
  loadComparison(r, saved);
  showRoundStatus(r);
}

function renderResults(r, saved = null) {
  const v = r.visual || null, a = r.audio || null, mm = (a && a.metrics) || {};
  // A saved grade without its full result (api-service saved_grade_result: `storage` in `unavailable`, no speech or
  // face data): one notice says so (historyNote), and the cards don't say "unavailable, try again later".
  const earlier = (r.unavailable || []).some((u) => u.service === "storage") || (r.history || {}).reason === "graded_earlier";
  const missing = (r.unavailable || []).map((u) => u.service).filter((s) => s !== "storage");
  const m = measures(r);
  $("re-sid").textContent = "session " + r.session_id;
  $("re-date").hidden = !r._created_at; $("re-date").textContent = when(r._created_at);
  $("re-attempt").hidden = true;
  $("re-sample").hidden = !r.sample;
  const q = questionOf(r);
  $("re-q").hidden = !q; $("re-q").textContent = q ? q.question_text : "";
  $("re-retry").textContent = q ? "Retry this question" : "Record another";
  $("re-another").hidden = !!r.practice;            // a practice round has its own "Next question"
  $("re-another").disabled = anotherFor === r;       // busy only for the result still asking
  $("re-another-status").textContent = anotherFor === r ? $("re-another-status").textContent : "";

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
  const unsaved = historyNote(r.history, navigator.cookieEnabled);   // history down, or no cookie (nothing kept)
  if (unsaved) note(unsaved, true);
  const pr = r.practice;
  if (pr && pr.memory_updated === false) note(notCountedText(pr, r.grading));   // why, and "Record it again" where it can help
  if (pr && pr.comparison) {
    const c = pr.comparison;
    note(pretty(c.target_dimension) + ": " + c.baseline + " → " + c.current + " / 5 compared with your weakest round answer. " + (c.notice || ""), true);
  }
  const gazeModel = v && v.gaze_model;
  if (gazeModel && gazeModel.error) note("Eye-contact model feedback was unavailable; this answer uses the baseline camera rule.");
  else if (gazeModel && gazeModel.mode === "model") note("Eye contact was evaluated with the trained model. The live preview uses a simpler camera rule, so the two may differ.", true);

  renderContent(r);
  renderNotes(r);

  // speech
  const noAudio = !a;
  $("re-speech").hidden = noAudio;
  $("re-speech-na").hidden = !noAudio;
  $("re-speech-na").textContent = earlier ? "Speech feedback wasn't kept for this answer: it was graded earlier, and only its grade was saved."
    : "Speech feedback unavailable for this answer.";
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
  } else $("re-transcript").textContent = "No transcript for this answer.";   // never the previous answer's
  $("re-transcript-more").open = false;   // each result starts with it folded
  renderPace(noAudio ? [] : paceSeries(a.words, { pauses: mm.pauses, mode: mm.rate_mode }));
  $("pace-unit").textContent = "words per minute · 10-second stretches" + (mm.rate_mode === "articulation" ? " · pauses not counted" : "");
  renderHedges(noAudio ? null : a);

  // eye contact
  const W = (v && v.windows) || [];
  const visible = W.filter((w) => w.face_visible);
  const na = $("re-face-na");
  na.replaceChildren();
  if (!v && earlier) {
    na.append(el("strong", "", "Eye-contact feedback wasn't kept for this answer"), el("span", "small", "It was graded earlier, and only its grade was saved."));
  } else if (!v) {
    na.append(el("strong", "", "Eye-contact feedback unavailable for this answer"), el("span", "small", "Face analysis didn't run for this video. Try again later for eye-contact feedback."));
  } else if (!visible.length) {
    na.append(el("strong", "", "We couldn't see your face"), el("span", "small", "So there's no eye-contact feedback for this answer. Face the camera with light in front of you (not behind), and keep your whole face in the frame."));
  }
  na.hidden = !!(v && visible.length);
  $("re-face").hidden = !(v && visible.length);
  if (v && visible.length) renderFace(v, W, visible);
  renderReview(r);
  renderExercises(r, saved);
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

/* ----- Review your video (Results, folded until asked for): the answer's video with clickable moments ----- */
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
  $("rv-cta").textContent = open ? "Hide" : "▶ Watch";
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

// "Notes on your answer": the summary above the full notes (logic.js answerNotes).
function renderNotes(r) {
  const n = answerNotes(r);
  $("re-score").hidden = n.score === null;
  $("re-score-val").textContent = n.score === null ? "" : fmt(n.score, 1) + " / 5";
  $("re-keep").hidden = !n.keep;
  $("re-keep-title").textContent = n.keep ? n.keep.title : "";
  $("re-keep-text").textContent = n.keep ? n.keep.text : "";
  $("re-note-rows").replaceChildren(...n.rows.map((x) => {
    const tr = el("tr", x.weak ? "weak" : "");
    const th = el("th", "", x.name); th.setAttribute("scope", "row");
    tr.append(th, el("td", "", x.note), el("td", "mono val", x.value));
    return tr;
  }));
  $("re-notes").hidden = !n.keep && !n.rows.length;
  $("full-h").hidden = $("re-notes").hidden;
}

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
    const ul = el("ul", "plain comments"); xs.forEach((x) => ul.append(el("li", "", x)));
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

/* ---------- next steps: POST /sessions/{id}/followups (api-service followups.py), else the page's own picks ----------
   Items {kind, area, instruction, goal: {metric, op, target}, baseline}; kind is "content" (the rubric's weakest
   dimension) or a delivery kind (fillers, length, pace, long pauses; eye contact: look-aways of 6 s or more), plus
   an optional follow-up question {kind: "content", area: "follow-up", optional: true, question}. The page's own
   picks (logic.js localFollowups) show at once, as data-source "local". For an answer api-service keeps for this
   browser (keptOnServer; the cookie says whose it is) the server is asked too, and its picks replace them
   (data-source "api") if it answers with any. A 404 (another browser's answer, or its result is no longer stored),
   any other error, no answer or an empty list keeps the page's own. A reply for a result no longer on screen, or
   older than the last ask, is dropped, and so is one that comes while an exercise started from this answer is open:
   the card that opened it stays, so pressing it again goes back to it with its take (openExercise).
   `saved`: the GET /sessions/{id} body when reopened from History. */
let picksAsk = 0;
function renderExercises(r, saved = null) {
  const ask = ++picksAsk;
  $("re-exercises").dataset.source = "local";
  drawExercises(r, localFollowups(r).map((x) => fromFollowup(x, r)));
  if (!keptOnServer(r, saved)) return;
  request("/sessions/" + encodeURIComponent(r.session_id) + "/followups", { method: "POST" }).then((j) => {
    if (ask !== picksAsk || lastResult !== r || (retry && retry.parent === r.session_id)) return;
    const xs = serverFollowups(j).map((x) => fromFollowup(x, r));   // all cards made before the box changes
    if (!xs.length) return;
    $("re-exercises").dataset.source = "api";
    drawExercises(r, xs);
  }).catch(() => { /* the page's own picks stay */ });
}

// Compact cards for the "Next steps recommended" column. The evidence ("why this one", the meter,
// tips) is shown on the follow-up page itself, next to the recording.
function drawExercises(r, xs) {
  const box = $("re-exercises"); box.replaceChildren();
  if (!xs.length) {
    box.append(el("div", "placeholder", noExercisesText(r)));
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
function goalHero(line) {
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
  // not met: keep going on a new question until it is, or try the same one again
  $("goal-again").hidden = state === "met";
  $("goal-keep").hidden = state === "met";
  $("goal-keep").textContent = x.round ? "Try it again →" : "Keep going →";
  if (x.round) $("goal-again").hidden = true;          // a round's follow-up has one question
  $("goal-next").hidden = state !== "met";
  $("goal-try").hidden = !resultTry;
  $("goal-try").textContent = resultTry ? "· try " + resultTry : "";
  $("goal-pop-what").textContent = m ? m.label.toLowerCase() : "how it went";
  popGoal(goalFresh);
  goalFresh = false;
}
// The goal's headline as a popup over Results right after an exercise's answer; "View full results" (or Escape, or
// leaving Results) puts it back at the top of the comparison card.
function popGoal(on) {
  const hero = $("goal-hero"), pop = $("goal-pop");
  if (on && !hero.hidden) { $("goal-pop-slot").append(hero); pop.hidden = false; document.body.classList.add("goal-open"); return; }
  if (pop.hidden) return;
  pop.hidden = true; document.body.classList.remove("goal-open");
  $("re-compare").prepend(hero);
}
$("goal-close").addEventListener("click", () => popGoal(false));
document.addEventListener("keydown", (e) => { if (e.key === "Escape") popGoal(false); });
// "Keep going": the same exercise again, measured from where this answer got to, on a new question picked at random
// from Home's list, then the interviewer's follow-up, then a built-in bank. A drill moves to its next prompt; a
// practice round's follow-up keeps its one question.
function keepGoing() {
  if (!lastResult || !resultExercise) return;
  popGoal(false);
  const x = resultExercise;
  if (x.drill) return startDrill(drillById(x.drill), (x.promptIndex || 0) + 1);
  if (x.round && round && round.followup) return startRoundFollowup();
  const now = goalCheck(x.goal, lastResult)[0];
  const item = { ...x.item, baseline: now && now.now !== null ? now.now : x.goal.baseline };
  const ex = fromFollowup(item, lastResult);
  const seen = new Set(answeredTexts);
  const cur = questionOf(lastResult);
  if (cur) seen.add(cur.question_text);
  const g = graded(lastResult), follow = g && String(g.recommended_follow_up || "").trim();
  let q = pickFresh(homeQs, seen), label = "A new question · same goal";
  if (!q && follow && !seen.has(follow)) { q = { question_id: "", question_text: follow }; label = "The interviewer's follow-up"; }
  if (!q) q = pickFresh(QUESTION_BANK, seen);
  startRetry(lastResult, q ? { ...ex, question: q, followup: null } : ex);
  if (!retry) return;
  if (q) $("retry-q-label").textContent = label;
  // counted from the try just made, even before the server's attempt chain (loadComparison) has come back
  if (resultTry) { retry.attempt = Math.max(retry.attempt || 2, resultTry + 1); $("retry-attempt").textContent = "attempt " + retry.attempt; }
}
$("goal-keep").addEventListener("click", keepGoing);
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
  // The button also sits in the popup shown right after the answer: close that first, or the page only scrolls
  // behind it and nothing seems to happen. Then bring the next steps into view and mark them for a moment.
  popGoal(false);
  const next = $("re-exercises").closest(".next-steps") || $("re-exercises");
  // Beside the notes the next steps are a sticky column: already on screen once the notes have reached the top, so
  // only scroll when they are still below that (scrollIntoView on a sticky box taller than the window moves the page
  // down a bit more on every click). Stacked under the notes on a narrow screen, scroll to them as usual.
  const behavior = REDUCED_MOTION ? "auto" : "smooth";
  const side = next.closest(".results-side"), grid = next.closest(".results-grid");
  const sticky = !!(side && window.getComputedStyle && getComputedStyle(side).position === "sticky");
  if (!sticky) next.scrollIntoView({ behavior, block: "start" });
  else if (grid && grid.getBoundingClientRect) {
    const top = grid.getBoundingClientRect().top;
    if (top > 16 && window.scrollBy) window.scrollBy({ top: top - 16, behavior });
  }
  next.classList.remove("flash"); void next.offsetWidth; next.classList.add("flash");
  const first = $("re-exercises").querySelector("button");
  if (first) first.focus({ preventScroll: true });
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
  goalHero(lines[0]);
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
let anotherFor = null;                     // the result whose "Try a different question" is still asking the server
async function anotherQuestion() {
  const r = lastResult, btn = $("re-another"), status = $("re-another-status");
  // Only from this result's page with nothing under way: POST /questions can take a minute, and by then the user may
  // be recording, in think time or analyzing elsewhere. Then its questions stay in homeQs for the next press.
  const stillHere = () => lastResult === r && stillOn("results");
  const seen = new Set(answeredTexts);
  const cur = r && questionOf(r);
  if (cur) seen.add(cur.question_text);
  const fresh = (qs) => qs.find((x) => x && x.question_text && !seen.has(x.question_text));
  let q = fresh(homeQs), label = "";
  const jd = $("jd").value.trim(), cv = $("cv").value.trim();
  if (!q && jd && cv) {
    btn.disabled = true; anotherFor = r; status.textContent = "Finding a question for your role… this can take a minute";
    try {
      const j = await request("/questions", { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ job_description: jd, resume_text: cv, num_questions: 4,
          company_specific: $("company-mode").checked, company: $("company").value }) });
      homeQs = homeQs.concat(j.questions || []);
      q = fresh(j.questions || []);
      if (q) label = "A new question for your role";
    } catch { /* fall through */ }
    finally {
      if (anotherFor === r) anotherFor = null;
      if (lastResult === r) { btn.disabled = false; status.textContent = ""; }   // another result has its own
    }
  }
  if (!stillHere()) return;
  if (!q) {
    const g = r ? graded(r) : null, follow = g && String(g.recommended_follow_up || "").trim();   // as Next steps has it
    if (follow && !seen.has(follow)) { q = { question_id: "", question_text: follow }; label = "The interviewer's follow-up"; }
  }
  if (q) {
    pickQuestion(q);                         // a take waiting on Record stays, as with a question picked on Home
    if (label) $("q-chosen-label").textContent = label;
    return;
  }
  show("practice");
  openOnly("opt-own");
  $("own-q").value = "";
  $("opt-own").scrollIntoView({ behavior: REDUCED_MOTION ? "auto" : "smooth", block: "start" });
  $("own-q").focus({ preventScroll: true });
}
$("re-another").addEventListener("click", anotherQuestion);
$("re-progress").addEventListener("click", () => show("progress"));
// a Back: Results never goes on the trail here, so Progress' or Drills' own Back can't come back to it (show)
$("results-back").addEventListener("click", () => show(resultsBack(), true));
$("dl").addEventListener("click", () => {
  if (!lastResult) return;
  const plain = { ...lastResult };
  delete plain._created_at;                  // the page's own bookkeeping, not part of the result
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
  openExercise({ parent: "", exercise: x, result: null, question: x.question, attempt: 1, when: "", drill: drill.id, promptIndex });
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
  const deletes = memDeletesSent;          // picked for the résumé: a Delete sent meanwhile drops the reply (startRound)
  try {
    const exclude = [...(round ? round.questions.map((q) => q.question_id) : []), ...drillPool.map((q) => q.question_id)];
    const j = await request("/questions", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ job_description: role.jd, resume_text: role.cv, num_questions: 6, exclude_question_ids: exclude }) });
    const qs = (j.questions || []).filter((q) => q.question_text).map((q) => ({ question_id: q.question_id || "",
      question_text: q.question_text, competencies: q.competencies || [], question_type: q.question_type || "", source_url: q.source_url || "" }));
    if (memDeletesSent !== deletes || memDeletes) return;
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
  score_mean: { label: "Content score", f: (x) => fmt(x, 1) + " / 5", axis: [1, 5] },
  speaking_rate_wpm: { label: "Speaking rate", f: (x) => fmt(x, 0) + " wpm", band: [120, 160] },
  fillers_per_min: { label: "Fillers per minute", f: (x) => fmt(x, 1) },
  long_pause_count: { label: "Long pauses", f: (x) => fmt(x, 0) },
  gaze_on_camera: { label: "Eye contact", f: pct, max: 1, tick: (v) => Math.round(v * 100) + "%" },
};
let progressSeq = 0;
const historyError = (e) => (e.status === 503 ? "Your history is unavailable right now. Your answers still get feedback; try this page again later." : e.message);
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
    $("pg-err").textContent = historyError(e);
    $("pg-err").hidden = false;
    return;
  }
  if (seq !== progressSeq) return;
  $("pg-loading").hidden = true;
  const rows = list.sessions || [];
  $("hist-rows").replaceChildren(); listed = new Set();
  if (!rows.length) { $("pg-sub").textContent = "How your answers change across sessions in this browser."; $("pg-empty").hidden = false; return; }
  Object.entries(METRICS).forEach(([k, def]) => $("pg-metrics").append(metricCard(def, (prog.metrics || {})[k])));
  addHistory(rows, list.total);
  $("pg-history").hidden = false;
}
// GET /sessions gives at most 200 answers, newest first, from `offset`, and `total` counts them all: the header says the
// total, and "Show older answers" lists the next ones. An answer saved meanwhile moves every row down one, so one
// already listed comes again and is skipped. Without `total` (an older api-service) it counts the rows, with no button.
let listed = new Set();          // the session_ids in the table
function addHistory(rows, total) {
  const fresh = rows.filter((s) => !listed.has(s.session_id));
  fresh.forEach((s) => { listed.add(s.session_id); $("hist-rows").append(historyRow(s)); });
  const known = Number.isInteger(total) && total >= 0, n = known ? Math.max(total, listed.size) : listed.size;
  $("pg-sub").textContent = n + " saved answer" + (n === 1 ? "" : "s") + " in this browser.";
  $("pg-more").hidden = !(known && listed.size < total && fresh.length);   // nothing new came: nothing older is left
}
$("pg-more").addEventListener("click", async () => {
  const seq = progressSeq, btn = $("pg-more");
  btn.disabled = true; btn.textContent = "Loading…"; $("pg-err").hidden = true;
  try {
    const list = await request("/sessions?offset=" + listed.size);
    if (seq === progressSeq) addHistory(list.sessions || [], list.total);   // not after Progress was loaded again
  } catch (e) {
    if (seq === progressSeq) { $("pg-err").textContent = historyError(e); $("pg-err").hidden = false; }
  } finally { btn.disabled = false; btn.textContent = "Show older answers"; }
});

function metricCard(def, m) {
  const skill = skillOf(Object.keys(METRICS).find((k) => METRICS[k] === def));
  const card = el("div", "metric" + (skill ? " skill-" + skill : ""));
  card.append(el("span", "muted", def.label));
  const series = (m && m.series) || [];
  // The series holds the newest answers only (500); `count` is every answer that measured this (an older
  // api-service sends none: then every answer is in the series)
  const n = m && Number.isInteger(m.count) && m.count > 0 && m.latest != null ? m.count : series.length;
  if (!n) {
    card.append(el("span", "v", "—"), el("span", "trend muted", "No measurements yet"));
    return card;
  }
  card.append(el("span", "v", def.f(m.latest)));
  if (series.length) card.append(sparkline(series, def));
  else card.append(el("span", "small muted", "None in your newest 500 answers"));   // measured only before them
  let text, cls = "muted";
  if (n === 1) text = "One session so far";
  else {
    const v = verdict(m.better, m.first, m.latest, Object.keys(METRICS).find((k) => METRICS[k] === def));
    text = def.f(m.first) + " → " + def.f(m.latest) + " over " + n + " sessions";
    if (v.cls) { cls = v.cls; text += " · " + (v.cls === "better" ? "improving" : "slipping"); }
  }
  card.append(el("span", "trend " + cls, text));
  if (def.band) {
    const key = el("span", "band-key small muted");
    key.append(el("i", "band-swatch"), el("span", "", "Ideal range: " + def.band[0] + "–" + def.band[1] + " wpm, the pace that is easiest to follow"));
    card.append(key);
  }
  return card;
}

// A small chart per skill: the answers left to right (oldest first), a value axis with two or three labelled
// lines, the dates of the first and latest answer underneath, and, where the app has one, the ideal range as a
// labelled band (speaking rate: 120-160 wpm).
function sparkline(series, def) {
  const NS = "http://www.w3.org/2000/svg", w = 320, h = 132, L = 40, R = 10, T = 10, B = 22;
  const values = series.map((p) => p.value);
  const mk = (tag, cls, attrs) => {
    const n = document.createElementNS(NS, tag);
    if (cls) n.setAttribute("class", cls);
    Object.entries(attrs || {}).forEach(([k, v]) => n.setAttribute(k, v));
    return n;
  };
  const svg = mk("svg", "", { viewBox: "0 0 " + w + " " + h, role: "img",
    "aria-label": def.label + ": " + values.map((x) => def.f(x)).join(", ") + (def.band ? ". Ideal range " + def.band[0] + " to " + def.band[1] : "") });
  let lo = Math.min(...values), hi = Math.max(...values);
  if (def.band) { lo = Math.min(lo, def.band[0] - 20); hi = Math.max(hi, def.band[1] + 20); }
  if (def.max) { lo = 0; hi = Math.max(hi, def.max); }
  else if (def.axis) { lo = Math.min(lo, def.axis[0]); hi = Math.max(hi, def.axis[1]); }
  else if (!def.band) {                      // from 0 up to a round number, so the three labels are round too
    lo = 0;
    const top = Math.max(hi, 1), mag = Math.pow(10, Math.floor(Math.log10(top)));
    hi = [1, 2, 4, 6, 8, 10].map((k) => k * mag).find((k) => k >= top - 1e-9);
  }
  if (hi - lo < 1e-9) { hi += 1; lo -= 1; }
  const y = (v) => h - B - ((v - lo) / (hi - lo)) * (h - T - B);
  const x = (i) => (values.length === 1 ? (L + w - R) / 2 : L + 6 + (i * (w - R - L - 12)) / (values.length - 1));
  const tick = def.tick || ((v) => String(Math.round(v * 10) / 10));
  if (def.band) {
    svg.append(mk("rect", "band", { x: L, width: w - R - L, y: y(def.band[1]), height: Math.max(1, y(def.band[0]) - y(def.band[1])) }));
  }
  // value axis: the ideal range's two ends when there is one, else bottom, middle and top
  const ticks = def.band ? [def.band[0], def.band[1]] : [lo, (lo + hi) / 2, hi];
  ticks.forEach((v) => {
    svg.append(mk("line", def.band ? "grid band-edge" : "grid", { x1: L, x2: w - R, y1: y(v), y2: y(v) }));
    const t = mk("text", "axis-label", { x: L - 6, y: y(v) + 3.5, "text-anchor": "end" });
    t.textContent = tick(v);
    svg.append(t);
  });
  svg.append(mk("line", "axis", { x1: L, x2: L, y1: T, y2: h - B }), mk("line", "axis", { x1: L, x2: w - R, y1: h - B, y2: h - B }));
  // time axis: when the first and the latest answer were given
  const day = (p) => {
    const d = p && p.created_at ? new Date(p.created_at) : null;
    return d && !isNaN(d) ? d.toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "";
  };
  const first = day(series[0]), last = day(series[series.length - 1]);
  const xl = (text, at, anchor) => { const t = mk("text", "axis-label", { x: at, y: h - 6, "text-anchor": anchor }); t.textContent = text; svg.append(t); };
  if (values.length === 1) xl(first || "1 answer", x(0), "middle");
  else { xl(first || "first", L, "start"); xl(last && (last !== first) ? last : "latest", w - R, "end"); }
  if (values.length > 1) svg.append(mk("polyline", "spark", { points: values.map((v, i) => x(i) + "," + y(v)).join(" ") }));
  if (values.length <= 40) values.slice(0, -1).forEach((v, i) => svg.append(mk("circle", "spark-pt", { r: 2.2, cx: x(i), cy: y(v) })));
  svg.append(mk("circle", "spark-dot", { r: 4, cx: x(values.length - 1), cy: y(values[values.length - 1]) }));
  return svg;
}

// One row of Past answers.
function historyRow(s) {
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
  return tr;
}

// Opens only if Progress is still on screen and nothing has started meanwhile (stillOn).
async function reopen(sid, btn) {
  const from = current;
  btn.disabled = true; btn.textContent = "Opening…";
  try {
    const j = await request("/sessions/" + encodeURIComponent(sid));
    if (!stillOn(from)) return;
    if (!j.result) throw new Error("The full result for this answer is no longer stored; only its scores are in your history.");
    resultGoal = null; resultExercise = null;
    openResult(j.result, j, "progress");
  } catch (e) {
    if (stillOn(from)) { $("pg-err").textContent = e.message; $("pg-err").hidden = false; }
  } finally { btn.disabled = false; btn.textContent = "Open"; }
}
$("pg-practice").addEventListener("click", () => show("practice"));

/* ================= Settings ================= */
$("forget").addEventListener("click", async () => {
  const btn = $("forget");
  if (btn.disabled) return;                               // one at a time: a second one would say "nothing to delete"
  if (!window.confirm("Delete every saved answer from this browser's history, with its stored results (scores, transcript, feedback)? Practice memory stays. This can't be undone.")) return;
  const s = $("forget-status"); s.textContent = "Deleting…"; btn.disabled = true;
  try {
    s.textContent = forgetText(await request("/sessions", { method: "DELETE" }));   // says what couldn't be deleted
  } catch (e) { s.textContent = "Couldn't delete: " + e.message; }
  finally { btn.disabled = false; }
});
// POST /consent/withdraw once per body, adding up withdrawn_sessions. The first refusal (a 429 says to wait) stops it
// and is shown with the server's message, plus what was already withdrawn.
async function withdraw(bodies, btn, statusEl) {
  btn.disabled = true; statusEl.textContent = "Withdrawing…";
  let n = 0;
  try {
    for (const body of bodies) {
      const j = await request("/consent/withdraw", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
      n += num(j && j.withdrawn_sessions) || 0;
    }
    statusEl.textContent = withdrawnText(n);
  } catch (e) { statusEl.textContent = withdrawnText(n, e.message); }
  finally { btn.disabled = false; }
}
// This browser: its cookie ({}), then every withdrawal code saved here.
$("withdraw").addEventListener("click", () =>
  withdraw([{}, ...savedCodes().map((c) => ({ withdraw_code: c }))], $("withdraw"), $("withdraw-status")));
$("withdraw-code").addEventListener("click", () => {
  const code = withdrawCode($("code-in").value);
  if (!code) { $("withdraw-code-status").textContent = "A withdrawal code is 64 characters, 0–9 and a–f."; return; }
  withdraw([{ withdraw_code: code }], $("withdraw-code"), $("withdraw-code-status"));
});

/* ---------- start ---------- */
selectTab("record");
showCode();                     // also copies an old page's grc_withdraw_code into grc_withdraw_codes
["st-cookies", "pg-cookies", "q-cookies", "sid-cookies"].forEach((id) => { $(id).hidden = !cookiesOff(); });
if (cookiesOff()) $("q-go").textContent = "✓ Find questions";   // no round without cookies (the q-go handler)
show("practice");
// GET /me first: on a first visit it sets the browser's cookie, so the calls after it all share that one identity.
// That includes the user's own (Start a round, Calibrate, Analyze, Settings): call() waits for meReady.
meReady = startIdentity();
meReady.then(() => { startHealth(); loadCompanies(); loadMemory(); restoreRound(); });
