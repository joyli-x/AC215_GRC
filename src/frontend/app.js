// InterviewLens page: Practice → Results (with exercises) → Progress.
// Talks only to api-service, through nginx at /api (see nginx.conf and docs/DESIGN.md §6).
"use strict";

const $ = (id) => document.getElementById(id);
const API = (document.querySelector('meta[name="api-base"]')?.content ?? "/api").replace(/\/$/, "");
const api = (path) => API + path;
const EXT = [".mp4", ".mov", ".webm", ".mkv", ".avi"];
const MAX_MB = 500;
const MAX_REC_S = 180;
const LOOKAWAY_S = 6;          // only sustained look-aways become an exercise, never brief glances

let file = null, fileSource = "", xhr = null;
let question = null;           // {question_id, question_text, company_context?} or null
let retry = null;              // {parent, question, exercise, when} while preparing a retry
let lastResult = null, resultGoal = null;

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = text;
  return e;
}
const num = (x) => (typeof x === "number" && Number.isFinite(x) ? x : null);
const nums = (xs) => xs.filter((x) => num(x) !== null);
const mean = (xs) => { xs = nums(xs); return xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null; };
const median = (xs) => { xs = nums(xs).sort((a, b) => a - b); if (!xs.length) return null; const m = xs.length >> 1; return xs.length % 2 ? xs[m] : (xs[m - 1] + xs[m]) / 2; };
const fmt = (x, d) => (num(x) === null ? "—" : x.toFixed(d));
const pct = (x) => (num(x) === null ? "—" : Math.round(x * 100) + "%");
const pretty = (k) => String(k).replace(/_/g, " ");
const clock = (s) => Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");
const when = (iso) => { const d = iso ? new Date(iso) : new Date(); return isNaN(d) ? "" : d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }); };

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
  for (const s of document.querySelectorAll("main > section")) s.hidden = s.id !== "view-" + name;
  const tab = name === "processing" ? "practice" : name;
  for (const b of document.querySelectorAll("nav button")) {
    if (b.dataset.view === tab) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  }
  if (name !== "practice" && name !== "processing" && !isRecording()) cameraOff();
  if (name === "progress") loadProgress();
  if (name === "settings") showCode();
  window.scrollTo({ top: 0 });
}
document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => show(b.dataset.view)));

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

function pickQuestion(q, { keepRetry = false, skipped = false } = {}) {
  if (!keepRetry) setRetry(null);
  question = q;
  $("q-chosen").hidden = false;
  $("q-chosen-label").textContent = q ? (q.company_context ? q.company_context.name + " practice question" : "Your question") : "No question";
  $("q-chosen-text").textContent = q ? q.question_text : (skipped ? "You'll get speech and eye-contact feedback, but the content isn't graded without a question." : "");
  $("q-form").hidden = true;
  $("q-toggle").hidden = false;
  $("answer-card").scrollIntoView({ behavior: "smooth", block: "start" });
}
$("q-toggle").addEventListener("click", () => { $("q-form").hidden = false; $("q-toggle").hidden = true; });
$("q-skip").addEventListener("click", () => pickQuestion(null, { skipped: true }));
$("own-q-go").addEventListener("click", () => {
  const text = $("own-q").value.trim();
  if (!text) { $("own-q").focus(); return; }
  pickQuestion({ question_id: "", question_text: text });
});

$("q-go").addEventListener("click", async () => {
  const err = $("q-err"); err.hidden = true;
  const jd = $("jd").value.trim(), cv = $("cv").value.trim();
  if (!jd || !cv) { err.textContent = "Paste both the job description and the résumé, or type your own question below."; err.hidden = false; return; }
  $("q-go").disabled = true; $("q-status").hidden = false;
  const list = $("q-list"); list.replaceChildren();
  try {
    const j = await request("/questions", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ job_description: jd, resume_text: cv, num_questions: 4,
        company_specific: $("company-mode").checked, company: $("company").value }) });
    const qs = j.questions || [];
    if (!qs.length) list.append(el("div", "placeholder", "No questions matched this role. Try a longer job description, or type your own question below."));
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
    if (j.mock) list.prepend(el("div", "notice info", "Mock mode: the API returns a fixed example question."));
  } catch (e) {
    err.textContent = e.status === 502 ? "The question bank is unavailable right now. Type your own question below, or skip." : e.message;
    err.hidden = false;
  } finally { $("q-go").disabled = false; $("q-status").hidden = true; }
});

/* ---------- retries ---------- */
function setRetry(r) {
  retry = r;
  $("retry-banner").hidden = !r;
  if (!r) return;
  $("retry-title").textContent = (r.exercise && r.exercise.title ? r.exercise.title : "Retry") + (r.when ? " · retry of your answer from " + r.when : "");
  $("retry-goal").textContent = r.exercise && r.exercise.goalText ? "Goal: " + r.exercise.goalText : "We'll compare this attempt with your first one.";
}
$("retry-cancel").addEventListener("click", () => setRetry(null));

function startRetry(result, exercise) {
  const q = exercise && exercise.question !== undefined ? exercise.question : questionOf(result);
  setRetry({ parent: result.sample ? "" : result.session_id, exercise, when: result.sample ? "" : when(result._created_at) });
  resetAnswer();
  if (q) pickQuestion(q, { keepRetry: true }); else pickQuestion(null, { keepRetry: true, skipped: true });
  show("practice");
  $("answer-card").scrollIntoView({ block: "start" });
}
function questionOf(r) {
  const q = r.question || {};
  return q.question_text || q.question_id ? { question_id: q.question_id || "", question_text: q.question_text || "" } : null;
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
  return true;
}
function cameraOff() {
  if (stream) stream.getTracks().forEach((t) => t.stop());
  stream = null;
  $("preview").srcObject = null;
  $("rec-start").disabled = true;
  if (!file || fileSource !== "recorded") $("cam-empty").hidden = false;
}
$("cam-on").addEventListener("click", cameraOn);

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
  $("rec-time").textContent = "0:00";
  $("rec-badge").hidden = false;
  recTimer = setInterval(() => {
    const s = (performance.now() - recT0) / 1000;
    $("rec-time").textContent = clock(s);
    if (s >= MAX_REC_S) stopRec();
  }, 250);
  $("rec-start").hidden = true; $("rec-stop").hidden = false; $("rec-redo").hidden = true;
  setFile(null);
  $("go-hint").textContent = "Recording…";
}
function stopRec() { if (isRecording()) recorder.stop(); }
function finishRec() {
  clearInterval(recTimer);
  const seconds = (performance.now() - recT0) / 1000;
  const type = (recorder.mimeType || "video/webm").split(";")[0];
  const ext = type.includes("mp4") ? ".mp4" : ".webm";
  const blob = new Blob(chunks, { type });
  recorder = null;
  cameraOff();
  $("rec-badge").hidden = true;
  if (playbackUrl) URL.revokeObjectURL(playbackUrl);
  playbackUrl = URL.createObjectURL(blob);
  $("playback").src = playbackUrl;
  $("playback").hidden = false; $("preview").hidden = true; $("cam-empty").hidden = true;
  $("rec-start").hidden = false; $("rec-stop").hidden = true; $("rec-redo").hidden = false;
  const stamp = new Date().toISOString().replace(/[-:]/g, "").slice(0, 15);
  setFile(new File([blob], "answer-" + stamp + ext, { type }), "recorded", seconds);
}
$("rec-start").addEventListener("click", startRec);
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
  file = null; fileSource = "";
  $("go").disabled = true;
  $("file-hint").textContent = "No answer yet · .mp4 .mov .webm .mkv .avi · up to " + MAX_MB + " MB";
  $("go-hint").textContent = "Record or choose a video first.";
  if (!f) return;
  const ext = (f.name.match(/\.[^.]+$/) || [""])[0].toLowerCase();
  if (!EXT.includes(ext)) return showError("That file type (" + (ext || "none") + ") isn't supported. Use one of " + EXT.join(", ") + ".");
  if (f.size > MAX_MB * 1024 * 1024) return showError("That file is larger than " + MAX_MB + " MB.");
  if (!f.size) return showError("That recording is empty. Check your camera and try again.");
  file = f; fileSource = source;
  const mb = (f.size / 1048576).toFixed(1) + " MB";
  $("file-hint").textContent = source === "recorded" ? "Recorded answer · " + clock(seconds || 0) + " · " + mb : f.name + " · " + mb;
  $("go").disabled = false;
  $("go-hint").textContent = question ? "" : "No question chosen: content won't be graded.";
}
$("choose").addEventListener("click", () => $("file").click());
$("file").addEventListener("change", (e) => setFile(e.target.files[0]));
const drop = $("drop");
["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => setFile(e.dataTransfer.files[0]));

/* ---------- POST /analyze ---------- */
let stageTimer = null;
function setStep(active) {
  const order = ["upload", "speech", "face", "grade"];
  document.querySelectorAll("#pc-steps li").forEach((li) => {
    const i = order.indexOf(li.dataset.step);
    const parallel = active === "speech" && li.dataset.step === "face";
    li.className = li.dataset.step === active || parallel ? "active" : i < order.indexOf(active) ? "done" : "";
  });
}
function setBar(text, p) {
  $("stage").textContent = text;
  const bar = $("bar");
  if (p === null) { bar.classList.add("indeterminate"); bar.removeAttribute("aria-valuenow"); $("bar-i").style.width = ""; }
  else { bar.classList.remove("indeterminate"); $("bar-i").style.width = p + "%"; bar.setAttribute("aria-valuenow", Math.round(p)); }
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
  fd.append("client_id", clientId());                                  // saves the answer to this browser's history
  if (retry && retry.parent) fd.append("parent_session_id", retry.parent);

  showError("");
  $("pc-file").textContent = fileSource === "recorded" ? "Recorded answer" : file.name;
  setBar("Uploading… 0%", 0); setStep("upload");
  const t0 = performance.now();
  $("elapsed").textContent = "0 s";
  clearInterval(stageTimer);
  stageTimer = setInterval(() => {
    const s = Math.round((performance.now() - t0) / 1000);
    $("elapsed").textContent = s + " s";
  }, 1000);
  show("processing");

  xhr = new XMLHttpRequest();
  xhr.open("POST", api("/analyze"));
  xhr.responseType = "json";
  xhr.upload.onprogress = (e) => { if (e.lengthComputable) setBar("Uploading… " + Math.round((e.loaded / e.total) * 100) + "%", (e.loaded / e.total) * 100); };
  let gradeTimer = null;
  xhr.upload.onload = () => {
    setBar("Analyzing speech and eye contact…", null); setStep("speech");
    if (question) gradeTimer = setTimeout(() => { setBar("Grading the content…", null); setStep("grade"); }, 15000);
  };
  const done = () => { clearInterval(stageTimer); clearTimeout(gradeTimer); xhr = null; };
  xhr.onload = () => {
    const status = xhr.status, body = xhr.response;
    done();
    if (status === 200 && body) return onResult(body);
    const msg = status === 502 ? "Both speech and face analysis failed for this video (" + detailText(body, status) + "). Try again in a moment."
      : status === 413 ? "That video is too large for the server."
      : detailText(body, status);
    fail(msg, status >= 500 || status === 0);
  };
  xhr.onerror = () => { done(); fail("Couldn't reach the server. Check that the app is running, then try again.", true); };
  xhr.onabort = () => { done(); show("practice"); };
  xhr.send(fd);
}
function fail(msg, canRetry) { show("practice"); showError(msg, canRetry); $("answer-card").scrollIntoView({ block: "start" }); }
$("go").addEventListener("click", analyze);
$("cancel").addEventListener("click", () => { if (xhr) xhr.abort(); });

function onResult(r) {
  r._created_at = new Date().toISOString();
  resultGoal = retry && retry.exercise ? retry.exercise.goal || null : null;
  setRetry(null);
  resetAnswer();
  openResult(r, null);
}

$("sample").addEventListener("click", async () => {
  try { const r = await request("/sample"); resultGoal = null; openResult(r, null); }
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
$("cal-cancel").addEventListener("click", () => { if (cal) cal.cancelled = true; });

/* ================= Results ================= */
const NOT_GRADED = {
  no_question: "No question was chosen, so the content wasn't graded. Pick a question next time to get content scores.",
  no_speech: "We didn't hear an answer, so there was nothing to grade. Check your microphone and try again.",
  audio_unavailable: "Speech analysis was unavailable, so the content couldn't be graded. Please try again.",
  rag_unavailable: "Content grading is unavailable right now (it needs the grading service and its cloud credentials). Speech and eye contact are below.",
};
function notGradedReason(r) {
  const reason = r.grading && r.grading.reason;
  if (reason && NOT_GRADED[reason]) return reason;
  const missing = (r.unavailable || []).map((u) => u.service);
  if (!questionOf(r)) return "no_question";
  if (missing.includes("audio")) return "audio_unavailable";
  if (missing.includes("rag")) return "rag_unavailable";
  return "no_speech";
}
function graded(r) {
  const e = r.evaluation;
  if (!e) return null;
  const g = e.evaluation && typeof e.evaluation === "object" ? e.evaluation : e;
  return g && g.scores ? g : null;
}

// The numbers we track, from a full /analyze result (same definitions as sessions_db.summarize).
function measures(r) {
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
function longestLookaway(W) {
  let best = null, run = null;
  for (const w of W) {
    const away = w.face_visible && num(w.gaze_on_camera_ratio) !== null && w.gaze_on_camera_ratio < 0.5;
    if (away) { run = run ? { start: run.start, end: w.end } : { start: w.start, end: w.end }; }
    else run = null;
    if (run && (!best || run.end - run.start > best.end - best.start)) best = { ...run };
  }
  return best ? { ...best, seconds: best.end - best.start } : { start: null, end: null, seconds: 0 };
}

// The weakest one or two areas, each with a short exercise and a measurable goal.
function exercisesFor(r) {
  const out = [];
  const g = graded(r), m = measures(r), q = questionOf(r);
  if (g) {
    const dim = g.highest_priority_weakness || Object.entries(g.scores).sort((a, b) => a[1] - b[1])[0]?.[0];
    if (dim) {
      const before = num(g.scores[dim]);
      out.push({ kind: "Content", title: "Strengthen " + pretty(dim),
        text: g.retry_instruction || "Answer the same question again, focusing on " + pretty(dim) + ".",
        goalText: pretty(dim) + " above " + (before ?? "?") + " / 5",
        goal: { kind: "content", dimension: dim, before }, question: q, cta: "Re-answer this question" });
    }
  }
  const issues = [], goal = { kind: "delivery" };
  if (m.filler_count !== null && m.filler_count >= 3) { goal.max_fillers = 3; issues.push("fewer than 3 fillers"); }
  if (m.duration_s !== null && m.duration_s > 120) { goal.max_seconds = 90; issues.push("under 90 seconds"); }
  if (m.speaking_rate_wpm !== null && (m.speaking_rate_wpm < 110 || m.speaking_rate_wpm > 170)) { goal.wpm = [120, 160]; issues.push("a pace of 120–160 words per minute"); }
  if (m.long_pause_count !== null && m.long_pause_count >= 2) { goal.max_long_pauses = 1; issues.push("at most one long pause"); }
  if (issues.length) {
    const what = [];
    if (goal.max_fillers) what.push("you used " + m.filler_count + " fillers");
    if (goal.max_seconds) what.push("the answer ran " + Math.round(m.duration_s) + " s");
    if (goal.wpm) what.push("you spoke at " + Math.round(m.speaking_rate_wpm) + " wpm");
    if (goal.max_long_pauses) what.push("there were " + m.long_pause_count + " long pauses");
    out.push({ kind: "Delivery", title: "Tighten your delivery",
      text: "This time " + what.join(", ") + ". Pause silently instead of saying “um”, and lead with your main point.",
      goalText: "answer with " + issues.join(", "), goal, question: q, cta: "Try it" });
  }
  if (m.lookaway.seconds >= LOOKAWAY_S) {
    out.push({ kind: "Eye contact", title: "Come back to the camera",
      text: "From " + fmt(m.lookaway.start, 0) + " to " + fmt(m.lookaway.end, 0) + " s you looked away for about " + Math.round(m.lookaway.seconds) +
        " s. Glancing away to think is fine; return to the camera when you make your main point.",
      goalText: "no look-away longer than " + (LOOKAWAY_S - 2) + " s",
      goal: { kind: "eye", max_lookaway_s: LOOKAWAY_S - 2, before: m.lookaway.seconds }, question: q, cta: "Try it" });
  }
  const picked = out.slice(0, 2);
  if (g && g.recommended_follow_up) {
    picked.push({ kind: "Follow-up question", optional: true, title: "Answer the interviewer's follow-up",
      text: g.recommended_follow_up, goalText: "", goal: null,
      question: { question_id: "", question_text: g.recommended_follow_up }, cta: "Answer the follow-up" });
  }
  return picked;
}

function goalCheck(goal, r) {
  const m = measures(r), lines = [];
  if (!goal) return lines;
  if (goal.kind === "content") {
    const now = num(m.scores[goal.dimension]);
    lines.push({ text: pretty(goal.dimension) + ": " + (goal.before ?? "—") + " → " + (now ?? "—") + " / 5", met: now === null ? null : now > (goal.before ?? 0) });
  }
  if (goal.max_fillers !== undefined) lines.push({ text: "Fillers: " + (m.filler_count ?? "—") + " (goal: fewer than " + goal.max_fillers + ")", met: m.filler_count === null ? null : m.filler_count < goal.max_fillers });
  if (goal.max_seconds !== undefined) lines.push({ text: "Length: " + fmt(m.duration_s, 0) + " s (goal: under " + goal.max_seconds + " s)", met: m.duration_s === null ? null : m.duration_s < goal.max_seconds });
  if (goal.wpm) lines.push({ text: "Pace: " + fmt(m.speaking_rate_wpm, 0) + " wpm (goal: " + goal.wpm[0] + "–" + goal.wpm[1] + ")", met: m.speaking_rate_wpm === null ? null : m.speaking_rate_wpm >= goal.wpm[0] && m.speaking_rate_wpm <= goal.wpm[1] });
  if (goal.max_long_pauses !== undefined) lines.push({ text: "Long pauses: " + (m.long_pause_count ?? "—") + " (goal: at most " + goal.max_long_pauses + ")", met: m.long_pause_count === null ? null : m.long_pause_count <= goal.max_long_pauses });
  if (goal.kind === "eye") {
    const seen = r.visual && (r.visual.windows || []).some((w) => w.face_visible);
    lines.push({ text: "Longest look-away: " + (seen ? Math.round(m.lookaway.seconds) + " s" : "—") + " (goal: at most " + goal.max_lookaway_s + " s)", met: seen ? m.lookaway.seconds <= goal.max_lookaway_s : null });
  }
  return lines;
}

// Opens a result on the Results screen. `saved` is the GET /sessions/{id} body when reopening.
function openResult(r, saved) {
  if (saved && saved.session) r._created_at = saved.session.created_at;
  lastResult = r;
  $("nav-results").disabled = false;
  renderResults(r);
  show("results");
  loadComparison(r, saved);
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
  renderExercises(r);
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

function renderExercises(r) {
  const box = $("re-exercises"); box.replaceChildren();
  const xs = exercisesFor(r);
  if (!xs.length) {
    box.append(el("div", "placeholder", "Nothing stands out to fix in this answer. Retry it to check it holds up, or practice a new question."));
    return;
  }
  xs.forEach((x) => {
    const c = el("div", "exercise" + (x.optional ? " optional" : ""));
    c.append(el("span", "kind", x.kind + (x.optional ? " · optional" : "")), el("h3", "", x.title), el("p", "small", x.text));
    if (x.goalText) c.append(el("div", "goal", "Goal: " + x.goalText));
    const b = el("button", "btn", x.cta); b.type = "button";
    b.addEventListener("click", () => startRetry(r, x));
    c.append(b); box.append(c);
  });
}

function renderFace(v, W, visible) {
  const flags = $("re-flags"); flags.replaceChildren();
  const qf = v.quality_flags || [];
  if (!qf.length || qf.every((f) => f === "ok")) flags.append(el("span", "chip soft", "No video quality issues"));
  else {
    qf.filter((f) => f !== "ok").forEach((f) => flags.append(el("span", "chip", "⚠ " + pretty(f))));
    flags.append(el("span", "small muted", "Eye-contact measurements are less certain with these issues."));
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
  if (lines.length) box.hidden = false;
  $("cmp-rows").replaceChildren();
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
  box.hidden = false;
}
function verdict(better, a, b, key) {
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

$("re-retry").addEventListener("click", () => { if (lastResult) startRetry(lastResult, { title: "Retry this question", goal: null }); });
$("re-progress").addEventListener("click", () => show("progress"));
$("dl").addEventListener("click", () => {
  if (!lastResult) return;
  const { _created_at: _ignored, ...plain } = lastResult;
  const url = URL.createObjectURL(new Blob([JSON.stringify(plain, null, 2)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url; a.download = (lastResult.session_id || "result") + ".json";
  document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
});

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
  const card = el("div", "metric");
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
    resultGoal = null;
    openResult(j.result, j);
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
show("practice");
