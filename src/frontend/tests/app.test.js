// app.js wiring, in a fake browser (tests/fake-dom.js): start-up order, the menu lock during an analysis, what is
// refused before an upload, think time and recording, rounds, and Settings' memory. Run: cd src/frontend && npm test
import { test } from "node:test";
import assert from "node:assert/strict";
import { loadApp, deferred, settle } from "./fake-dom.js";
import { SESSION_ID_NEEDS_COOKIES_TEXT, SESSION_ID_RESERVED_TEXT } from "../logic.js";

const NO_COOKIE = { status: 403, body: { detail: "Cookies are off in this browser, so this can't be kept. Turn cookies on for this site." } };
// A graded /analyze result in the shape api-service returns.
const RESULT = {
  session_id: "s1", status: "ok", question: { question_id: "", question_text: "Tell me about a project." },
  audio: { duration_s: 60, transcript: "I led the migration", words: [{ word: "I", start: 0, end: 0.2 }, { word: "led", start: 0.3, end: 0.6 }],
    metrics: { speaking_rate_wpm: 140, filler_count: 0, pause_count: 1, long_pause_count: 0, filler_words: [], pauses: [] } },
  visual: { windows: [0, 2, 4].map((t) => ({ start: t, end: t + 2, face_visible: true, gaze_on_camera_ratio: 0.9 })) },
  delivery_signals: {}, evaluation: { evaluation: { scores: { relevance: 4, structure: 4, specificity: 4 } } },
  grading: { status: "done", reason: null }, history: { saved: true, parent_session_id: null },
};

test("start-up: a practice round started before GET /me returns waits for it, and goes with its cookie", async () => {
  const me = deferred();
  const env = await loadApp({ route: (req) => {
    if (req.path === "/me") return me.promise;
    if (req.path === "/practice-rounds") {
      return req.cookie ? { status: 200, body: { practice_id: "p1", questions: [{ question_id: "q1", question_text: "Q1" }], progress: {} } } : NO_COOKIE;
    }
  } });
  try {
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    const clicked = env.$("q-go").click();
    await settle();
    assert.deepEqual(env.paths(), ["/me"]);                    // held back while /me is out
    me.resolve();
    await clicked;
    assert.equal(env.calls.find((c) => c.path === "/practice-rounds").cookie, true);
    assert.ok(env.calls.every((c) => c.path === "/me" || c.cookie), "every call after /me carries the cookie");
    assert.equal(env.$("q-err").hidden, true);
    assert.equal(env.$("q-list").children.length, 0);           // a round, not the "cookies are off" fallback list
    assert.equal(env.$("round-panel").hidden, false);
  } finally { env.cleanup(); }
});

test("start-up: a calibration started before GET /me returns sends its consent with the cookie", async () => {
  const me = deferred();
  const env = await loadApp({ route: (req) => {
    if (req.path === "/me") return me.promise;
    if (/^\/sessions\/cal\w+\/consent$/.test(req.path)) return req.cookie ? { status: 200, body: { training_consent: false } } : NO_COOKIE;
  } });
  try {
    const started = env.$("cal-start").click();
    await settle();
    assert.deepEqual(env.paths(), ["/me"]);
    me.resolve();
    await started;
    assert.equal(env.calls.find((c) => c.path.endsWith("/consent")).cookie, true);
    // past the consent: the fake browser has no camera
    assert.equal(env.$("cal-status").textContent, "Camera access is needed for the calibration.");
  } finally { env.cleanup(); }
});

test("start-up: Settings opened before GET /me returns asks again only with the cookie (never for a second one)", async () => {
  const me = deferred();
  let first = true;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/me" && first) { first = false; return me.promise; }
  } });
  try {
    await env.nav("settings").click();
    await settle();
    assert.deepEqual(env.paths(), ["/me"]);
    me.resolve();
    await settle();
    const mes = env.calls.filter((c) => c.path === "/me");
    assert.equal(mes.length, 2);
    assert.equal(mes[1].cookie, true);
    assert.equal(env.$("client-id-short").textContent, "abc123");
  } finally { env.cleanup(); }
});

test("start-up: a GET /me that fails doesn't hold the page's calls back", async () => {
  const env = await loadApp({ route: (req) => { if (req.path === "/me") return Promise.reject(new Error("unreachable")); } });
  try {
    await settle();
    assert.equal(env.$("client-id-short").textContent, "unavailable");
    assert.ok(env.paths().includes("/companies"), "the start-up calls went on");
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();
    assert.ok(env.paths().includes("/practice-rounds"));
  } finally { env.cleanup(); }
});

test("analysis: a menu click while the result is being shown waits, so the drill it was for is kept", async () => {
  const reply = deferred();
  const env = await loadApp({ reducedMotion: false, route: (req) => { if (req.path === "/analyze") return reply.promise; } });
  try {
    await settle();
    await env.nav("drills").click();
    await env.$("dr-start").click();
    assert.equal(env.$("view-retry").hidden, false);
    await env.chooseFile();
    await settle();
    await env.$("go").click();
    await settle();
    assert.ok(env.paths().includes("/analyze"));
    reply.resolve({ status: 200, body: { ...RESULT, question: { question_id: "", question_text: "A drill prompt" } } });
    await settle();                                             // the reply is in: the 450 ms "all done" beat
    await env.nav("practice").click();
    assert.equal(env.$("pc-nav").hidden, false, "the menu says to wait");
    assert.equal(env.$("view-practice").hidden, true);
    await settle(500);
    assert.equal(env.$("view-results").hidden, false);
    assert.equal(env.$("results-back").textContent, "← Back to drills");
    assert.ok(JSON.parse(env.storage.get("grc_drills")).setup, "the drill's result was kept");
    await env.nav("practice").click();                           // and the lock is gone afterwards
    assert.equal(env.$("view-practice").hidden, false);
  } finally { env.cleanup(); }
});

// A round answer that /analyze refuses with 404, while GET /practice-rounds/p1 (is the round still there?) is held back.
async function refusedRoundAnswer(check) {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/practice-rounds") return { status: 200, body: { practice_id: "p1", questions: [{ question_id: "q1", question_text: "Q1" }], progress: {} } };
    if (req.path === "/analyze") return { status: 404, body: { detail: "Not Found" } };
    if (req.path === "/practice-rounds/p1") return check.promise;
  } });
  env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
  await env.$("q-go").click();
  await env.$("re-round-next").click();                         // the round's first question, on Record
  await env.chooseFile();
  await settle();
  await env.$("go").click();
  await settle();
  assert.ok(env.paths().includes("/practice-rounds/p1"));
  return env;
}

test("analysis: the menu stays locked while a refused round answer checks whether its round still exists", async () => {
  const check = deferred();
  const env = await refusedRoundAnswer(check);
  try {
    await env.nav("drills").click();
    assert.equal(env.$("pc-nav").hidden, false);
    assert.equal(env.$("view-drills").hidden, true);
    check.resolve({ status: 200, body: { questions: [{ question_id: "q1", question_text: "Q1" }], progress: {} } });
    await settle();
    assert.equal(env.$("view-record").hidden, false);           // the failure is shown where the answer was
    assert.equal(env.$("err-text").textContent, "Not Found");
    await env.nav("drills").click();
    assert.equal(env.$("view-drills").hidden, false);
  } finally { env.cleanup(); }
});

test("analysis: Cancel during that check stops it, shows the failure and frees the menu", async () => {
  const env = await refusedRoundAnswer(deferred());              // never answers
  try {
    await env.$("cancel").click();
    await settle();
    assert.equal(env.$("view-record").hidden, false);
    assert.equal(env.$("err-text").textContent, "Not Found");
    await env.nav("drills").click();
    assert.equal(env.$("view-drills").hidden, false);
  } finally { env.cleanup(); }
});

test("cookies off: a typed Session ID is refused before anything is uploaded", async () => {
  const env = await loadApp({ cookieEnabled: false });
  try {
    await settle();
    assert.equal(env.$("sid-cookies").hidden, false);           // Advanced says so up front
    await env.$("q-skip").click();
    env.$("sid").value = "mysid1";
    await env.chooseFile();
    await settle();
    await env.$("go").click();
    await settle();
    assert.equal(env.$("err-text").textContent, SESSION_ID_NEEDS_COOKIES_TEXT);
    assert.equal(env.$("err").hidden, false);
    assert.deepEqual(env.calls.filter((c) => c.path === "/uploads" || c.path === "/analyze"), []);
    assert.equal(env.$("view-record").hidden, false);
    // cleared, the same answer goes (as multipart: no direct upload without cookies)
    env.$("sid").value = "";
    await env.$("go").click();
    await settle();
    assert.ok(env.calls.some((c) => c.path === "/analyze" && c.xhr && !c.body.has("session_id")));
  } finally { env.cleanup(); }
});

test("an upload analyzed before (409) shows the server's message, once, without 'Try the upload again'", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/uploads") return { status: 200, body: { upload_id: "u1.webm", url: "https://storage.example/put", method: "PUT", headers: {} } };
    if (req.path === "https://storage.example/put") return { status: 200 };
    if (req.path === "/analyze") return { status: 409, body: { detail: "That upload was already analyzed." } };
  } });
  try {
    await settle();
    await env.$("q-skip").click();
    env.$("sid").value = "mysid1";
    await env.chooseFile();
    await settle();
    await env.$("go").click();
    await settle(10);
    assert.equal(env.calls.filter((c) => c.path === "/analyze").length, 1);
    assert.equal(env.calls.find((c) => c.path === "/analyze").body.get("upload_id"), "u1.webm");
    assert.equal(env.$("err-text").textContent, "That upload was already analyzed.");
    assert.equal(env.$("err-actions").hidden, true);
  } finally { env.cleanup(); }
});

test("every API call says it comes from the page (X-GRC-Page: 1); the PUT to storage gets only its signed headers", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/uploads") return { status: 200, body: { upload_id: "u1.webm", url: "https://storage.example/put", method: "PUT", headers: { "content-type": "video/webm" } } };
    if (req.path === "https://storage.example/put") return { status: 200 };
    if (req.path === "/analyze") return { status: 200, body: RESULT };
  } });
  try {
    await settle();
    await env.$("q-skip").click();
    await env.chooseFile();
    await settle();
    await env.$("go").click();
    await settle(10);
    await env.nav("settings").click();                            // Settings' own GET /me too
    await settle();
    const ours = env.calls.filter((c) => !c.path.startsWith("https://"));
    for (const p of ["/me", "/health", "/companies", "/learner/memory", "/uploads", "/analyze"]) assert.ok(ours.some((c) => c.path === p), p);
    assert.equal(ours.filter((c) => c.path === "/me").length, 2);
    for (const c of ours) assert.equal(c.headers["X-GRC-Page"], "1", c.method + " " + c.path);
    assert.deepEqual(env.calls.find((c) => c.path === "https://storage.example/put").headers, { "content-type": "video/webm" });
    assert.ok(ours.slice(1).every((c) => c.cookie), "the start-up GET /me got the cookie, so every later call has it");
  } finally { env.cleanup(); }
});

test("a typed Session ID shaped like a round answer's own ID is refused before anything is uploaded", async () => {
  const env = await loadApp();
  try {
    await settle();
    await env.$("q-skip").click();
    env.$("sid").value = "p0123456789abcdef01234567_a1b2c3";
    await env.chooseFile();
    await settle();
    await env.$("go").click();
    await settle();
    assert.equal(env.$("err-text").textContent, SESSION_ID_RESERVED_TEXT);
    assert.deepEqual(env.calls.filter((c) => c.path === "/uploads" || c.path === "/analyze"), []);
  } finally { env.cleanup(); }
});

test("a round answer doesn't send the typed Session ID, says so next to it, and keeps it for the next other answer", async () => {
  const qs = [{ question_id: "q1", question_text: "Q1" }, { question_id: "q2", question_text: "Q2" }];
  const env = await loadApp({ route: (req) => {
    if (req.path === "/practice-rounds") return { status: 200, body: { practice_id: "p1", questions: qs, progress: {} } };
    if (req.path === "/analyze") {
      const round = req.body.has("practice_id");
      return { status: 200, body: { ...RESULT, session_id: round ? "p" + "a".repeat(24) + "_x" : req.body.get("session_id") || "s2",
        question: round ? qs[0] : null, ...(round ? { practice: { practice_id: "p1", memory_updated: true } } : {}) } };
    }
  } });
  try {
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();
    await env.$("re-round-next").click();                         // the round's first question, on Record
    env.$("sid").value = "interview-1";
    await env.$("sid").dispatch("input");
    assert.equal(env.$("sid-round").hidden, false);
    await env.chooseFile();
    await settle();
    await env.$("go").click();
    await settle(10);
    const roundCall = env.calls.find((c) => c.path === "/analyze");
    assert.equal(roundCall.body.get("practice_id"), "p1");
    assert.equal(roundCall.body.has("session_id"), false);
    assert.equal(env.$("view-results").hidden, false);
    assert.equal(env.$("sid").value, "interview-1");
    // the next answer without a round question sends it, and uses it up
    await env.$("q-skip").click();
    assert.equal(env.$("sid-round").hidden, true);
    await env.chooseFile();
    await settle();
    await env.$("go").click();
    await settle(10);
    assert.equal(env.calls.filter((c) => c.path === "/analyze")[1].body.get("session_id"), "interview-1");
    assert.equal(env.$("sid").value, "");
  } finally { env.cleanup(); }
});

test("'Get my follow-up question' for a round that's gone (404) drops the round instead of failing on every click", async () => {
  const env = await loadApp({ storage: { grc_round: JSON.stringify({ practice_id: "p1", answered: { q1: { session_id: "s1", mean: 4 } } }) },
    route: (req) => {
      if (req.path === "/practice-rounds/p1") return { status: 200, body: { questions: [{ question_id: "q1", question_text: "Q1" }], progress: {} } };
      if (req.path === "/practice-rounds/p1/followup") return { status: 404, body: { detail: "Learner memory does not exist" } };
    } });
  try {
    await settle();
    assert.equal(env.$("round-panel").hidden, false);
    const btn = env.$("round-followup").children.find((c) => c.id === "round-get-followup");
    await btn.click();
    assert.equal(env.$("round-panel").hidden, true);
    assert.equal(env.$("round-gone").hidden, false);
    assert.match(env.$("round-gone").textContent, /no longer available.*no follow-up/);
    assert.equal(env.storage.has("grc_round"), false);
    assert.equal(env.$("view-practice").hidden, false);
  } finally { env.cleanup(); }
});

// With the camera on (fake) and the live hints off: their model can't load in Node.
const CAMERA = { camera: true, storage: { grc_live_gaze: "0" } };

test("think time: Analyze waits (nothing is sent, nothing records behind it); Cancel gives it back", async () => {
  const env = await loadApp({ ...CAMERA, route: (req) => { if (req.path === "/analyze") return { status: 200, body: RESULT }; } });
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("tab-upload").click();
    await env.chooseFile("answer.mp4");
    await settle();
    await env.$("tab-record").click();
    await env.$("cam-on").click();
    await env.$("rec-start").click();                             // think time
    assert.equal(env.$("prep").hidden, false);
    assert.equal(env.$("go").disabled, true);
    await env.$("go").click();                                    // even if a click gets through
    await settle();
    assert.deepEqual(env.calls.filter((c) => c.path === "/uploads" || c.path === "/analyze"), []);
    assert.equal(env.$("view-record").hidden, false);
    await env.$("prep-cancel").click();
    assert.equal(env.$("go").disabled, false);
    await env.$("go").click();
    assert.equal(env.tracks[0].live, false, "the camera is off on the processing page");
    await settle(10);
    assert.equal(env.$("view-results").hidden, false);
    assert.equal(env.recorders.length, 0);
  } finally { env.cleanup(); }
});

test("think time started while Analyze checks the video's length: the analysis doesn't start behind it", async () => {
  const env = await loadApp(CAMERA);
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("cam-on").click();
    await env.chooseFile("answer.mp4");
    const analyzing = env.$("go").click();                        // its length isn't known yet: Analyze reads it first
    assert.equal(env.$("go-hint").textContent, "Checking the video's length…");
    await env.$("rec-start").click();
    await analyzing;
    await settle();
    assert.deepEqual(env.calls.filter((c) => c.path === "/uploads" || c.path === "/analyze"), []);
    assert.equal(env.$("go").disabled, true);
    assert.equal(env.$("go-hint").textContent, "No question chosen: content won't be graded.");
    await env.$("prep-cancel").click();
    assert.equal(env.$("go").disabled, false);
  } finally { env.cleanup(); }
});

test("think time: Calibrate cancels the countdown, so the recorder never starts behind the popup", async () => {
  const env = await loadApp(CAMERA);
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("cam-on").click();
    await env.$("rec-start").click();
    await env.$("cal-open").click();
    assert.equal(env.$("cal-dialog").open, true);
    assert.equal(env.$("prep").hidden, true);
    assert.equal(env.$("rec-start").hidden, false);
    env.advance(40000);                                            // past any think time and the 3-2-1
    await settle(250);
    assert.equal(env.recorders.length, 0);
  } finally { env.cleanup(); }
});

test("recording: a video chosen on the Upload tab is refused, so the recording can't replace it later", async () => {
  const env = await loadApp({ ...CAMERA, storage: { ...CAMERA.storage, grc_think: "0" } });
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("cam-on").click();
    await env.$("rec-start").click();
    env.advance(4000);                                             // past the 3-2-1
    await settle(250);
    assert.equal(env.recorders[0].state, "recording");
    await env.$("tab-upload").click();                             // the recording keeps going
    await env.chooseFile("answer.mp4");
    assert.match(env.$("err-text").textContent, /still recording/);
    assert.equal(env.$("go").disabled, true);
    await env.$("go").click();
    await settle();
    assert.deepEqual(env.calls.filter((c) => c.path === "/uploads" || c.path === "/analyze"), []);
    await env.$("tab-record").click();
    await env.$("rec-stop").click();
    await settle();
    assert.match(env.$("file-hint").textContent, /^Recorded answer/);
    assert.equal(env.$("go").disabled, false);
  } finally { env.cleanup(); }
});

test("Results' review plays the video that was analyzed, not whatever the form holds when the reply comes", async () => {
  const reply = deferred();
  const env = await loadApp({ route: (req) => { if (req.path === "/analyze") return reply.promise; } });
  try {
    await settle();
    await env.$("q-skip").click();
    await env.chooseFile("answer.mp4");
    await settle();
    await env.$("go").click();
    await settle();
    await env.chooseFile("other.webm");                            // hidden on the processing page; the fake DOM lets it through
    reply.resolve({ status: 200, body: RESULT });
    await settle(10);
    assert.equal(env.$("re-review").hidden, false);
    await env.$("rv-toggle").click();
    assert.equal(env.objectUrls.get(env.$("rv-video").src).name, "answer.mp4");
  } finally { env.cleanup(); }
});

test("Settings: a failed memory read says it couldn't check and keeps Delete; only a 204 says nothing is saved", async () => {
  let read = () => ({ status: 500, body: { detail: "Internal Server Error" } });
  const saved = { revision: 3, profile: { job_description: "JD", resume_text: "CV" }, coaching_memory: null };
  const env = await loadApp({ route: (req) => {
    if (req.path === "/learner/memory" && req.method === "GET") return read();
    if (req.path === "/learner/memory" && req.method === "DELETE") return { status: 404, body: { detail: "Learner memory does not exist" } };
  } });
  const reopen = async () => { await env.nav("practice").click(); await env.nav("settings").click(); await settle(); };
  try {
    await env.nav("settings").click();
    await settle();
    assert.match(env.$("mem-status").textContent, /^Couldn't check your practice memory right now/);
    assert.equal(env.$("mem-delete").hidden, false);
    await env.$("mem-delete").click();                             // there was none after all: 404
    assert.equal(env.$("mem-delete-status").textContent, "There was no practice memory to delete.");
    assert.match(env.$("mem-status").textContent, /^Nothing saved/);
    assert.equal(env.$("mem-delete").hidden, true);
    read = () => ({ status: 200, body: saved });
    await reopen();
    assert.match(env.$("mem-status").textContent, /^Saved: your résumé/);
    read = () => Promise.reject(new Error("offline"));            // a read that fails after a good one
    await reopen();
    assert.match(env.$("mem-status").textContent, /^Couldn't check/);
    assert.equal(env.$("mem-delete").hidden, false);
    read = () => ({ status: 204 });
    await reopen();
    assert.match(env.$("mem-status").textContent, /^Nothing saved/);
    assert.equal(env.$("mem-delete").hidden, true);
  } finally { env.cleanup(); }
});
