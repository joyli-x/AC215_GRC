// app.js wiring, in a fake browser (tests/fake-dom.js): start-up order, the menu lock during an analysis, what is
// refused before an upload, think time and recording, rounds, Results' next steps (the server's picks or the page's own),
// Settings' memory, the calibration, Ask Pavlos and the Back buttons. Run: cd src/frontend && npm test
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadApp, deferred, settle } from "./fake-dom.js";
import { SESSION_ID_NEEDS_COOKIES_TEXT, SESSION_ID_RESERVED_TEXT, MULTIPART_MAX_BYTES, UPLOAD_LOST_AGAIN_TEXT,
  FOLLOWUP_BANK_CHANGED_TEXT, IDENTITY_RETRY_TEXT, ANALYSIS_MAY_FINISH_TEXT, ROUND_MEMORY_DELETED_TEXT, NEEDS_COOKIES_TEXT, liveHintsOffText } from "../logic.js";

const NO_COOKIE = { status: 403, body: { detail: "Cookies are off in this browser, so this can't be kept. Turn cookies on for this site." } };
const UPLOAD_NO_COOKIE = { status: 403, body: { detail: "Cookies are off in this browser, so a direct upload can't be kept. Turn cookies on for this site and try again." } };
const ROUND = { status: 200, body: { practice_id: "p1", questions: [{ question_id: "q1", question_text: "Q1" }], progress: {} } };
const TICKET = { status: 200, body: { upload_id: "u1.webm", url: "https://storage.example/put", method: "PUT", headers: {} } };
const LOST = { status: 422, body: { detail: "That upload wasn't found (it may have expired). Upload the video again." } };
const NEW_QUESTION = { status: 200, body: { questions: [{ question_id: "n1", question_text: "A brand new question" }] } };
const BIG = MULTIPART_MAX_BYTES + 1;                 // too big for /analyze itself: only the direct upload takes it
// The identity calls in order, each with + when it carried the cookie.
const trail = (env, paths = ["/me", "/practice-rounds", "/uploads", "/analyze"]) =>
  env.calls.filter((c) => paths.includes(c.path)).map((c) => c.path + (c.cookie ? "+" : "-"));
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

test("start-up: a GET /me that fails (Cloud Run's own 503) is tried again, so a first visit still gets its cookie", async () => {
  let mes = 0;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/me" && ++mes === 1) return { status: 503, body: { detail: "Service Unavailable" }, noCookie: true };
    if (req.path === "/practice-rounds") return req.cookie ? ROUND : NO_COOKIE;
  } });
  try {
    await settle(1100);
    assert.equal(mes, 2);
    assert.equal(env.cookie, true);
    assert.equal(env.$("client-id-short").textContent, "abc123");
    assert.ok(env.calls.slice(2).every((c) => c.cookie), "the start-up calls waited for it");
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();
    assert.deepEqual(trail(env), ["/me-", "/me-", "/practice-rounds+"]);
    assert.equal(env.$("round-panel").hidden, false);
  } finally { env.cleanup(); }
});

test("start-up: a GET /me that keeps failing is tried three times, then the page goes on, and never says 'cookies are off'", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/me") return Promise.reject(new Error("unreachable"));
    if (req.path === "/practice-rounds") return req.cookie ? ROUND : NO_COOKIE;
    if (req.path === "/questions") return { status: 200, body: { questions: [{ question_id: "q1", question_text: "Q1" }] } };
  } });
  try {
    await settle(500);
    assert.deepEqual(env.paths(), ["/me"]);                     // the page's calls wait for the tries
    await settle(3700);
    assert.equal(env.paths().filter((p) => p === "/me").length, 3);
    assert.equal(env.$("client-id-short").textContent, "unavailable");
    assert.ok(env.paths().includes("/companies"), "the start-up calls went on");
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();
    // refused for want of the cookie: GET /me once more (it fails too), so the round isn't sent again
    assert.deepEqual(trail(env).slice(3), ["/practice-rounds-", "/me-"]);
    const note = env.$("q-list").children[0].textContent;
    assert.match(note, /^The server couldn't set up this browser, so this can't be kept\. Reload the page/);
    assert.doesNotMatch(note, /Cookies are off/);
  } finally { env.cleanup(); }
});

test("no cookie although cookies are on (cleared mid-tab): a refused round asks GET /me again, then goes once more", async () => {
  const env = await loadApp({ route: (req) => { if (req.path === "/practice-rounds") return req.cookie ? ROUND : NO_COOKIE; } });
  try {
    await settle();
    env.cookie = false;                                         // this site's cookies were cleared
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();
    assert.deepEqual(trail(env), ["/me-", "/practice-rounds-", "/me-", "/practice-rounds+"]);
    assert.equal(env.$("round-panel").hidden, false);
    assert.equal(env.$("q-list").children.length, 0);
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

// Skip the question, choose a video of `bytes`, press Analyze and let the replies come in.
async function analyzeVideo(env, bytes = 2048, name = "answer.webm") {
  await env.$("q-skip").click();
  await env.chooseFile(name, bytes);
  await settle();
  await env.$("go").click();
  await settle(20);
}

test("POST /uploads refused for want of the cookie: GET /me, the ticket once more, and the big video goes direct", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/uploads") return req.cookie ? TICKET : UPLOAD_NO_COOKIE;
    if (req.path === "https://storage.example/put") return { status: 200 };
    if (req.path === "/analyze") return req.cookie ? { status: 200, body: RESULT } : LOST;
  } });
  try {
    await settle();
    env.cookie = false;                                         // this site's cookies were cleared
    await analyzeVideo(env, BIG);
    assert.deepEqual(trail(env), ["/me-", "/uploads-", "/me-", "/uploads+", "/analyze+"]);
    assert.equal(env.calls.find((c) => c.path === "/analyze").body.get("upload_id"), "u1.webm");
    assert.equal(env.$("view-results").hidden, false);
  } finally { env.cleanup(); }
});

test("POST /uploads still refused after GET /me: a big video gets 'couldn't set up this browser', no retry; a small one goes multipart", async () => {
  let meWorks = true;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/me" && !meWorks) return Promise.reject(new Error("unreachable"));
    if (req.path === "/uploads") return req.cookie ? TICKET : UPLOAD_NO_COOKIE;
    if (req.path === "/analyze") return { status: 200, body: { ...RESULT, history: { saved: false, reason: "no_cookie" } } };
  } });
  try {
    await settle();
    env.cookie = false; meWorks = false;
    await analyzeVideo(env, BIG);
    assert.match(env.$("err-text").textContent, /^The server couldn't set up this browser, so a direct upload can't be kept\. Reload the page/);
    assert.equal(env.$("err-actions").hidden, true);
    assert.deepEqual(trail(env), ["/me-", "/uploads-", "/me-"]);
    await analyzeVideo(env, MULTIPART_MAX_BYTES);                 // 30 MB fits /analyze itself
    assert.equal(env.$("view-results").hidden, false);
    assert.ok(env.calls.find((c) => c.path === "/analyze").body.has("video"));
  } finally { env.cleanup(); }
});

test("an answer kept without a cookie although cookies are on: Results doesn't blame cookies; GET /me asks for one, the answer isn't sent again", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/analyze") return { status: 200, body: { ...RESULT, history: req.cookie ? RESULT.history : { saved: false, reason: "no_cookie" } } };
  } });
  try {
    await settle();
    env.cookie = false;
    await analyzeVideo(env);                                    // /uploads 404 (compose): multipart
    assert.equal(env.$("view-results").hidden, false);
    const notes = env.$("re-notices").children.map((n) => n.textContent).join(" ");
    assert.match(notes, /the server couldn't set up this browser/);
    assert.doesNotMatch(notes, /cookies are off|Turn cookies on/i);
    assert.deepEqual(trail(env), ["/me-", "/uploads-", "/analyze-", "/me-"]);
    assert.equal(env.cookie, true, "the next answers go with the cookie");
  } finally { env.cleanup(); }
});

test("a big direct upload /analyze can't find: 'Try the upload again' once, then a final message, not a loop", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/uploads") return TICKET;
    if (req.path === "https://storage.example/put") return { status: 200 };
    if (req.path === "/analyze") return LOST;
  } });
  try {
    await settle();
    await analyzeVideo(env, BIG);
    assert.equal(env.$("err-text").textContent, LOST.body.detail);
    assert.equal(env.$("err-actions").hidden, false);
    await env.$("err-retry").click();
    await settle(20);
    assert.equal(env.calls.filter((c) => c.path === "/analyze").length, 2);
    assert.equal(env.$("err-text").textContent, UPLOAD_LOST_AGAIN_TEXT);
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

// A finished round of one question, restored from localStorage, and its follow-up.
const DONE_ROUND = { grc_round: JSON.stringify({ practice_id: "p1", answered: { q1: { session_id: "s1", mean: 4 } } }) };
const ROUND_P1 = { status: 200, body: { questions: [{ question_id: "q1", question_text: "Q1" }], progress: {} } };
const FOLLOWUP = { status: 200, body: { question: { question_id: "f1", question_text: "F1 question" }, instruction: "Add one number.",
  exercise: { area: "specificity", goal: { metric: "scores.specificity", op: ">=", target: 4 }, baseline: 3 } } };
const getFollowup = (env) => env.$("round-followup").children.find((c) => c.id === "round-get-followup");

test("'Get my follow-up question' answered 404 by the question service keeps the round and says its questions changed", async () => {
  const env = await loadApp({ storage: DONE_ROUND, route: (req) => {
    if (req.path === "/practice-rounds/p1") return ROUND_P1;
    // the round's question left the question bank: api-service passes the question service's 404 on (practice.rag)
    if (req.path === "/practice-rounds/p1/followup") return { status: 404, body: { detail: { message: "Unknown question_id", rag: 404 } } };
  } });
  try {
    await settle();
    await getFollowup(env).click();
    assert.equal(env.$("round-panel").hidden, false);
    assert.doesNotMatch(env.$("round-gone").textContent, /no longer available/);
    assert.ok(env.storage.has("grc_round"), "the round is still this browser's");
    const btn = getFollowup(env);                                 // the button on Home now
    assert.equal(btn.disabled, false);
    assert.equal(btn.nextElementSibling.textContent, FOLLOWUP_BANK_CHANGED_TEXT);
  } finally { env.cleanup(); }
});

test("a follow-up that arrives after a sample result opened doesn't put the practice-round box on the sample", async () => {
  const followup = deferred();
  const env = await loadApp({ storage: DONE_ROUND, route: (req) => {
    if (req.path === "/practice-rounds/p1") return ROUND_P1;
    if (req.path === "/practice-rounds/p1/followup") return followup.promise;
    if (req.path === "/sample") return { status: 200, body: { ...RESULT, session_id: "sample", sample: true } };
  } });
  try {
    await settle();
    const asked = getFollowup(env).click();
    await env.$("sample").click();
    assert.equal(env.$("view-results").hidden, false);
    assert.equal(env.$("re-round").hidden, true);
    followup.resolve(FOLLOWUP);
    await asked;
    assert.equal(env.$("re-round").hidden, true, "the sample isn't part of the round");
    assert.ok(env.$("round-followup").children.some((c) => c.id === "round-answer-followup"), "Home has the follow-up");
  } finally { env.cleanup(); }
});

test("a follow-up that arrives while one of the round's own answers is open updates that answer's round box", async () => {
  const followup = deferred();
  const env = await loadApp({ storage: DONE_ROUND, route: (req) => {
    if (req.path === "/practice-rounds/p1") return ROUND_P1;
    if (req.path === "/practice-rounds/p1/followup") return followup.promise;
    if (req.path === "/progress") return { status: 200, body: { metrics: {} } };
    if (req.path === "/sessions") return { status: 200, body: { sessions: [{ session_id: "s1", created_at: "2026-12-01T10:00:00Z", question_text: "Q1" }] } };
    if (req.path === "/sessions/s1") {
      return { status: 200, body: { session: { created_at: "2026-12-01T10:00:00Z" },
        result: { ...RESULT, question: { question_id: "q1", question_text: "Q1" }, practice: { practice_id: "p1", memory_updated: true } } } };
    }
  } });
  try {
    await settle();
    const asked = getFollowup(env).click();
    await env.nav("progress").click();
    await settle();
    await env.$("hist-rows").children[0].children.at(-1).children[0].click();
    assert.equal(env.$("re-round").hidden, false);
    assert.match(env.$("re-round-text").textContent, /^All questions answered/);
    followup.resolve(FOLLOWUP);
    await asked;
    assert.equal(env.$("re-round").hidden, false);
    assert.equal(env.$("re-round-text").textContent, "Your follow-up is ready: “F1 question”");
  } finally { env.cleanup(); }
});

test("'Get my follow-up question' still out when Home is drawn again: that button stays busy and sends nothing; its error shows under the button on Home, also after a redraw", async () => {
  const first = deferred();
  let asks = 0;
  const env = await loadApp({ storage: DONE_ROUND, route: (req) => {
    if (req.path === "/practice-rounds/p1") return ROUND_P1;
    if (req.path === "/practice-rounds/p1/followup") return ++asks === 1 ? first.promise : FOLLOWUP;
  } });
  const errors = () => env.$("round-followup").children.filter((c) => c.className === "error small").map((c) => c.textContent);
  try {
    await settle();
    const asked = getFollowup(env).click();
    await env.nav("settings").click();
    await env.nav("practice").click(); await settle();            // back on Home: the round is read and drawn again
    assert.equal(getFollowup(env).disabled, true);
    assert.equal(getFollowup(env).textContent, "Picking a question…");
    await getFollowup(env).click();
    assert.equal(asks, 1, "no second request while the first is out");
    await env.nav("settings").click();
    first.resolve({ status: 502, body: { detail: "RAG service unavailable" } });   // answers while Settings is open
    await asked;
    await env.nav("practice").click(); await settle();            // drawn again
    const btn = getFollowup(env);
    assert.equal(btn.disabled, false);
    assert.equal(btn.textContent, "Get my follow-up question");
    assert.equal(btn.nextElementSibling && btn.nextElementSibling.textContent, "RAG service unavailable");
    assert.deepEqual(errors(), ["RAG service unavailable"]);
    await btn.click();                                             // asked again: the old message goes
    assert.equal(asks, 2);
    assert.deepEqual(errors(), []);
    assert.ok(env.$("round-followup").children.some((c) => c.id === "round-answer-followup"));
  } finally { env.cleanup(); }
});

test("'See a sample result' that fails says so on Home, under the button pressed, and never on the Record page", async () => {
  let up = false;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/sample") return up ? { status: 200, body: { ...RESULT, session_id: "sample", sample: true } } : Promise.reject(new Error("down"));
  } });
  try {
    await settle();
    await env.$("sample").click();
    assert.equal(env.$("view-practice").hidden, false);
    assert.equal(env.$("sample-err").hidden, false);
    assert.match(env.$("sample-err").textContent, /^Couldn't load the sample result: Couldn't reach the server/);
    assert.equal(env.$("err-text").textContent, "", "the answer kit's error box stays empty");
    await env.$("hero-sample").click();                          // the hero's button: the message moves up there
    assert.equal(env.$("sample-err").hidden, true);
    assert.equal(env.$("hero-sample-err").hidden, false);
    await env.$("q-skip").click();
    assert.equal(env.$("view-record").hidden, false);
    assert.equal(env.$("err-text").textContent, "");
    await env.nav("practice").click();
    up = true;
    await env.$("hero-sample").click();                          // the next click clears it
    assert.equal(env.$("hero-sample-err").hidden, true);
    assert.equal(env.$("view-results").hidden, false);
  } finally { env.cleanup(); }
});

test("a saved grade shown without its full result: one 'graded earlier' notice, and no 'unavailable, try again later'", async () => {
  const saved = { ...RESULT, status: "partial", audio: null, visual: null, delivery_signals: {},
    unavailable: [{ service: "storage", detail: "The full result wasn't stored; showing the saved grade." }],
    history: { saved: false, reason: "graded_earlier" } };               // api-service saved_grade_result
  const env = await loadApp({ route: (req) => { if (req.path === "/analyze") return { status: 200, body: saved }; } });
  try {
    await settle();
    await analyzeVideo(env);
    assert.equal(env.$("view-results").hidden, false);
    const notes = env.$("re-notices").children;
    assert.deepEqual(notes.map((n) => n.textContent),
      ["This answer was graded earlier; only its saved grade is shown (the full feedback wasn't kept)."]);
    assert.equal(notes[0].className, "notice info");
    assert.equal(env.$("re-speech-na").hidden, false);
    assert.match(env.$("re-speech-na").textContent, /graded earlier/);
    const face = env.$("re-face-na").children.map((c) => c.textContent).join(" ");
    assert.match(face, /graded earlier/);
    for (const text of [env.$("re-speech-na").textContent, face]) assert.doesNotMatch(text, /unavailable|try again/i);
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
  const env = await loadApp({ ...CAMERA, videoLength: () => null });
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("cam-on").click();
    await env.chooseFile("answer.mp4"); await settle();          // taken, its length unknown
    const analyzing = env.$("go").click();                        // so Analyze reads it first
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

test("think time: Ask Pavlos cancels the countdown, so the recorder never starts behind its dialog", async () => {
  const env = await loadApp(CAMERA);
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("cam-on").click();
    await env.$("rec-start").click();
    await env.pavlos.click();                                      // the header's "Ask Pavlos ↗" (pavlos.js)
    assert.equal(env.$("pavlos-dialog").open, true);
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

// Recording right away: no think time, past the 3-2-1.
const RECORDING = { ...CAMERA, storage: { ...CAMERA.storage, grc_think: "0" } };
async function startRecording(env) {
  await env.$("cam-on").click();
  await env.$("rec-start").click();
  env.advance(4000);
  await settle(250);
  assert.equal(env.recorders.at(-1).state, "recording");
}

test("recording: Ask Pavlos waits ('Stop your recording first'), so nothing records behind its dialog", async () => {
  const env = await loadApp(RECORDING);
  try {
    await settle();
    await env.$("q-skip").click();
    await startRecording(env);
    await env.pavlos.click();
    assert.equal(env.$("pavlos-dialog").open, false);              // Stop stays in reach
    assert.equal(env.$("go-hint").textContent, "Stop your recording first, then ask Pavlos.");
    assert.equal(env.recorders[0].state, "recording");
    await env.$("rec-stop").click(); await settle();
    await env.pavlos.click();                                      // the take is done: it opens
    assert.equal(env.$("pavlos-dialog").open, true);
    assert.equal(env.recorders.length, 1);
  } finally { env.cleanup(); }
});

test("'Try a different question': a late reply never stops or relabels a recording, and its question is kept for later", async () => {
  const reply = deferred();
  const env = await loadApp({ ...RECORDING, route: (req) => {
    if (req.path === "/questions") return reply.promise;
    if (req.path === "/analyze") return { status: 200, body: { ...RESULT, question: { question_id: "", question_text: "Why this company?" } } };
  } });
  try {
    await settle();
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    env.$("own-q").value = "Why this company?";
    await env.$("own-q-go").click();
    await env.chooseFile();
    await settle();
    await env.$("go").click();
    await settle(10);
    assert.equal(env.$("view-results").hidden, false);
    const asked = env.$("re-another").click();                  // Home's list is empty: POST /questions, held back
    await settle();
    // meanwhile: a question of their own, and a recording
    await env.nav("practice").click();
    env.$("own-q").value = "What's your biggest weakness?";
    await env.$("own-q-go").click();
    await startRecording(env);
    reply.resolve(NEW_QUESTION);
    await asked;
    assert.equal(env.recorders[0].state, "recording");
    assert.equal(env.$("q-chosen-text").textContent, "What's your biggest weakness?");
    assert.equal(env.$("view-record").hidden, false);
    // kept: the next "Try a different question" takes it without asking again
    await env.$("rec-stop").click();
    await settle();
    await env.nav("results").click();
    await env.$("re-another").click();
    assert.equal(env.paths().filter((p) => p === "/questions").length, 1);
    assert.equal(env.$("q-chosen-text").textContent, "A brand new question");
  } finally { env.cleanup(); }
});

// A graded answer with Home's JD and résumé filled in, then "Retry this question": the follow-up page.
async function onRetryPage(env) {
  await settle();
  env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
  await analyzeVideo(env);
  await env.$("re-retry").click();
  assert.equal(env.$("retry-q").textContent, "Tell me about a project.");
}

test("'Suggest a new question' on the follow-up page: a late reply, or a typed question, never relabels a recording", async () => {
  const reply = deferred();
  const env = await loadApp({ ...RECORDING, route: (req) => {
    if (req.path === "/questions") return reply.promise;
    if (req.path === "/analyze") return { status: 200, body: RESULT };
  } });
  try {
    await onRetryPage(env);
    const suggested = env.$("retry-regen").click();
    await settle();
    await startRecording(env);
    env.$("retry-own").value = "Typed while recording";
    await env.$("retry-own-go").click();
    assert.equal(env.$("retry-q").textContent, "Tell me about a project.");
    reply.resolve(NEW_QUESTION);
    await suggested;
    assert.equal(env.$("retry-q").textContent, "Tell me about a project.");
    assert.equal(env.recorders[0].state, "recording");
    await env.$("rec-stop").click();
    await settle();
    await env.$("go").click();
    await settle(10);
    assert.equal(env.calls.filter((c) => c.path === "/analyze").at(-1).body.get("question_text"), "Tell me about a project.");
  } finally { env.cleanup(); }
});

test("'Suggest a new question': a reply after leaving the follow-up page throws nothing and leaves a newer retry alone", async () => {
  const replies = [deferred(), deferred()];
  let n = 0;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/questions") return replies[n++].promise;
    if (req.path === "/analyze") return { status: 200, body: RESULT };
  } });
  try {
    await onRetryPage(env);
    const first = env.$("retry-regen").click();
    await settle();
    await env.$("retry-back").click();                          // back to Results: no retry now
    replies[0].resolve(NEW_QUESTION);
    await first;                                                // resolves: nothing reads the missing retry
    await env.$("re-retry").click();
    const second = env.$("retry-regen").click();
    await settle();
    await env.$("retry-back").click();
    await env.$("re-retry").click();                            // another retry, started before the reply
    replies[1].resolve(NEW_QUESTION);
    await second;
    assert.equal(env.$("retry-q").textContent, "Tell me about a project.");
  } finally { env.cleanup(); }
});

test("'Suggest a new question': a reply after a take was recorded or chosen leaves its question alone, and is kept for the next press", async () => {
  const replies = [deferred(), deferred()];
  let n = 0;
  const env = await loadApp({ ...RECORDING, route: (req) => {
    if (req.path === "/questions") return replies[n++].promise;
    if (req.path === "/analyze") return { status: 200, body: RESULT };
  } });
  try {
    await onRetryPage(env);
    const first = env.$("retry-regen").click();
    await settle();
    await startRecording(env);                                      // answers "Tell me about a project."
    await env.$("rec-stop").click();
    await settle();
    replies[0].resolve(NEW_QUESTION);                               // lands while the take waits for Analyze
    await first;
    assert.equal(env.$("retry-q").textContent, "Tell me about a project.");
    await env.$("go").click();
    await settle(10);
    assert.equal(env.calls.filter((c) => c.path === "/analyze").at(-1).body.get("question_text"), "Tell me about a project.");
    await env.$("re-retry").click();                                // a new retry: a video chosen while the reply is out
    const second = env.$("retry-regen").click();
    await settle();
    await env.chooseFile("other.mp4");
    await settle();
    replies[1].resolve(NEW_QUESTION);
    await second;
    assert.equal(env.$("retry-q").textContent, "Tell me about a project.");
    await env.$("retry-regen").click();                             // the next press takes it, without asking again
    assert.equal(env.paths().filter((p) => p === "/questions").length, 2);
    assert.equal(env.$("retry-q").textContent, "A brand new question");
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

const BUSY = { status: 429, body: { detail: "Too many requests from this browser right now. Wait a few minutes and try again." } };

test("POST /uploads busy (429): the server's message with 'Try the upload again', and the video isn't sent to /analyze", async () => {
  const env = await loadApp({ route: (req) => { if (req.path === "/uploads") return BUSY; } });
  try {
    await settle();
    await analyzeVideo(env);                                     // small enough for /analyze itself, still not sent
    assert.equal(env.calls.filter((c) => c.path === "/analyze").length, 0);
    assert.equal(env.$("err-text").textContent, BUSY.body.detail);
    assert.equal(env.$("err-actions").hidden, false);
    assert.equal(env.$("view-record").hidden, false);
  } finally { env.cleanup(); }
});

// The 403 api-service gives an answer under a typed Session ID that came without its cookie.
const SID_NO_COOKIE = { status: 403, body: { detail: "Cookies are off in this browser, so an answer under a Session ID can't be kept. Turn cookies on for this site and try again." } };

test("/analyze refused for want of the cookie: once GET /me sets one, 'Try again' keeps the recording and goes with it; reload only if /me fails too", async () => {
  let meWorks = false, mes = 0;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/me" && ++mes > 1 && !meWorks) return Promise.reject(new Error("unreachable"));
    if (req.path === "/analyze") return req.cookie ? { status: 200, body: { ...RESULT, session_id: "mysid1" } } : SID_NO_COOKIE;
  } });
  try {
    await settle();
    env.cookie = false;                                         // this site's cookies were cleared
    await env.$("q-skip").click();
    env.$("sid").value = "mysid1";
    await env.chooseFile();
    await settle();
    await env.$("go").click();                                  // /uploads 404 (compose): multipart, refused
    await settle(20);
    assert.match(env.$("err-text").textContent, /^The server couldn't set up this browser, so an answer under a Session ID can't be kept\. Reload the page/);
    assert.equal(env.$("err-actions").hidden, true);
    meWorks = true;
    await env.$("go").click();                                  // refused again; this time GET /me sets the cookie
    await settle(20);
    assert.equal(env.$("err-text").textContent, "The server couldn't set up this browser for this answer. Try again.");
    assert.equal(env.$("err-actions").hidden, false);
    assert.equal(env.cookie, true);
    await env.$("err-retry").click();
    await settle(20);
    assert.equal(env.$("view-results").hidden, false);
    assert.deepEqual(trail(env, ["/analyze"]), ["/analyze-", "/analyze-", "/analyze+"]);
  } finally { env.cleanup(); }
});

test("health pill: one GET /health at a time, and one that doesn't answer is given up after 10 s", async () => {
  const held = deferred();
  let n = 0;
  const env = await loadApp({ route: (req) => { if (req.path === "/health" && ++n === 1) return held.promise; } });
  const healths = () => env.paths().filter((p) => p === "/health").length;
  try {
    await settle();
    assert.equal(healths(), 1);
    env.every(60000);                                           // the next minute: the first is still out
    await settle();
    assert.equal(healths(), 1);
    env.fire(10000);                                            // 10 s without an answer
    await settle();
    assert.equal(env.$("pill-text").textContent, "API · unreachable");
    assert.ok(env.$("pill").classList.contains("down"));
    env.every(60000);
    await settle();
    assert.equal(healths(), 2);
    assert.equal(env.$("pill-text").textContent, "API · ok");
  } finally { held.resolve(); env.cleanup(); }
});

test("'See a sample result' answered late (behind the start-up GET /me) doesn't take over an analysis; the buttons wait meanwhile", async () => {
  const me = deferred(), reply = deferred();
  const env = await loadApp({ route: (req) => {
    if (req.path === "/me") return me.promise;
    if (req.path === "/sample") return { status: 200, body: { ...RESULT, session_id: "sample", sample: true } };
    if (req.path === "/analyze") return reply.promise;
  } });
  try {
    const sample = env.$("sample").click();
    assert.equal(env.$("sample").disabled, true);
    assert.equal(env.$("hero-sample").disabled, true);
    await env.$("q-skip").click();
    await env.chooseFile();
    await settle();
    await env.$("go").click();
    assert.equal(env.$("view-processing").hidden, false);
    me.resolve();
    await sample;
    await settle();
    assert.equal(env.$("view-processing").hidden, false, "the analysis stays on screen");
    assert.equal(env.$("view-results").hidden, true);
    assert.equal(env.$("sample").disabled, false);
    reply.resolve({ status: 200, body: RESULT });
    await settle(10);
    assert.equal(env.$("view-results").hidden, false);
    assert.equal(env.$("re-sample").hidden, true);              // the answer's result, not the sample
  } finally { env.cleanup(); }
});

test("Progress cards count every answer that measured a skill, not just the points plotted (the newest 500)", async () => {
  const point = (i, v) => ({ session_id: "s" + i, created_at: "2026-12-0" + (i + 1) + "T10:00:00Z", value: v });
  const fillers = { better: "lower", series: [point(1, 4), point(2, 2)], first: 10, latest: 2, change: -8 };
  for (const [count, says] of [[700, "over 700 sessions"], [undefined, "over 2 sessions"], [1, "One session so far"]]) {
    const env = await loadApp({ route: (req) => {
      if (req.path === "/progress") return { status: 200, body: { session_count: 700, metrics: { fillers_per_min: { ...fillers, count } } } };
      if (req.path === "/sessions") return { status: 200, body: { sessions: [{ session_id: "s2", created_at: "2026-12-03T10:00:00Z" }], total: 700 } };
    } });
    try {
      await settle();
      await env.nav("progress").click();
      await settle();
      const card = env.$("pg-metrics").children.find((c) => c.children[0].textContent === "Fillers per minute");
      const trend = card.children.find((c) => /trend/.test(c.className)).textContent;
      assert.ok(trend.includes(says), trend);                  // an older api-service sends no count: the points it sent
      if (count === 700) assert.ok(trend.startsWith("10.0 → 2.0"), trend);
    } finally { env.cleanup(); }
  }
});

test("Progress card for a skill measured only before the newest 500 answers: its values, not 'No measurements yet'", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/progress") return { status: 200, body: { session_count: 620, metrics: {
      score_mean: { better: "higher", series: [], first: 2.1, latest: 3.4, change: 1.3, count: 120 } } } };
    if (req.path === "/sessions") return { status: 200, body: { sessions: [{ session_id: "s2", created_at: "2026-12-03T10:00:00Z" }], total: 620 } };
  } });
  try {
    await settle();
    await env.nav("progress").click();
    await settle();
    const card = env.$("pg-metrics").children.find((c) => c.children[0].textContent === "Content score");
    const text = card.children.map((c) => c.textContent).join(" | ");
    assert.ok(!/No measurements yet/.test(text), text);
    assert.ok(text.includes("3.4 / 5"), text);                    // the latest value
    assert.ok(text.includes("2.1 / 5 → 3.4 / 5 over 120 sessions"), text);
    assert.ok(/none in your newest 500 answers/i.test(text), text); // in place of a chart with no points
    assert.ok(!card.children.some((c) => /^svg$/i.test(c.tagName)), text);
  } finally { env.cleanup(); }
});

test("Progress 'Open' answered after an analysis started doesn't take over the screen", async () => {
  const opened = deferred(), reply = deferred();
  const env = await loadApp({ route: (req) => {
    if (req.path === "/progress") return { status: 200, body: { metrics: {} } };
    if (req.path === "/sessions") return { status: 200, body: { sessions: [{ session_id: "s9", created_at: "2026-12-01T10:00:00Z", question_text: "Old one" }] } };
    if (req.path === "/sessions/s9") return opened.promise;
    if (req.path === "/analyze") return reply.promise;
  } });
  try {
    await settle();
    await env.nav("progress").click();
    await settle();
    const open = env.$("hist-rows").children[0].children.at(-1).children[0];
    const clicked = open.click();
    await env.nav("practice").click();
    await analyzeVideo(env);
    assert.equal(env.$("view-processing").hidden, false);
    opened.resolve({ status: 200, body: { session: { created_at: "2026-12-01T10:00:00Z" }, result: { ...RESULT, session_id: "s9" } } });
    await clicked;
    assert.equal(env.$("view-processing").hidden, false);
    assert.equal(env.$("view-results").hidden, true);
    assert.equal(open.disabled, false);
    reply.resolve({ status: 200, body: RESULT });
    await settle(10);
    assert.equal(env.$("re-sid").textContent, "session s1");
  } finally { env.cleanup(); }
});

test("Progress: the header counts every saved answer, and 'Show older answers' lists the rest, each once", async () => {
  const row = (i) => ({ session_id: "s" + i, created_at: "2026-12-01T10:00:00Z", question_text: "Answer " + i });
  const listed = (env) => env.$("hist-rows").children.map((tr) => tr.children[1].title);
  const env = await loadApp({ route: (req) => {
    if (req.path === "/progress") return { status: 200, body: { metrics: {} } };
    if (req.path === "/sessions") return { status: 200, body: { sessions: [row(1), row(2)], total: 4 } };
    // an answer saved meanwhile moves every row down one: s2 comes again
    if (req.path === "/sessions?offset=2") return { status: 200, body: { sessions: [row(2), row(3)], total: 5 } };
    if (req.path === "/sessions?offset=3") return { status: 200, body: { sessions: [row(3), row(4)], total: 5 } };
    if (req.path === "/sessions?offset=4") return { status: 200, body: { sessions: [row(4)], total: 5 } };
  } });
  try {
    await settle();
    await env.nav("progress").click();
    await settle();
    assert.equal(env.$("pg-sub").textContent, "4 saved answers in this browser.");
    assert.deepEqual(listed(env), ["Answer 1", "Answer 2"]);
    assert.equal(env.$("pg-more").hidden, false);
    await env.$("pg-more").click();
    assert.deepEqual(listed(env), ["Answer 1", "Answer 2", "Answer 3"]);
    assert.equal(env.$("pg-sub").textContent, "5 saved answers in this browser.");
    await env.$("pg-more").click();
    assert.deepEqual(listed(env), ["Answer 1", "Answer 2", "Answer 3", "Answer 4"]);
    await env.$("pg-more").click();                                 // nothing older came back (only s4 again): no more button
    assert.deepEqual(listed(env), ["Answer 1", "Answer 2", "Answer 3", "Answer 4"]);
    assert.equal(env.$("pg-more").hidden, true);
  } finally { env.cleanup(); }
});

test("Progress from an api-service without `total`: the header counts the rows listed, and there is no 'Show older answers'", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/progress") return { status: 200, body: { metrics: {} } };
    if (req.path === "/sessions") return { status: 200, body: { sessions: [{ session_id: "s1", created_at: "2026-12-01T10:00:00Z", question_text: "Q1" }] } };
  } });
  try {
    await settle();
    await env.nav("progress").click();
    await settle();
    assert.equal(env.$("pg-sub").textContent, "1 saved answer in this browser.");
    assert.equal(env.$("hist-rows").children.length, 1);
    assert.equal(env.$("pg-more").hidden, true);
  } finally { env.cleanup(); }
});

test("'Get my follow-up question' answered 404 during think time: the countdown goes on, and the next click drops the round", async () => {
  const gone = deferred();
  let asked = 0;
  const env = await loadApp({ ...CAMERA, storage: { ...CAMERA.storage, grc_round: JSON.stringify({ practice_id: "p1", answered: { q1: { session_id: "s1", mean: 4 } } }) },
    route: (req) => {
      if (req.path === "/practice-rounds/p1") return { status: 200, body: { questions: [{ question_id: "q1", question_text: "Q1" }], progress: {} } };
      if (req.path === "/practice-rounds/p1/followup") return ++asked === 1 ? gone.promise : { status: 404, body: { detail: "Learner memory does not exist" } };
    } });
  try {
    await settle();
    const btn = () => env.$("round-followup").children.find((c) => c.id === "round-get-followup");
    const clicked = btn().click();
    await env.$("q-skip").click();
    await env.$("cam-on").click();
    await env.$("rec-start").click();                           // think time
    gone.resolve({ status: 404, body: { detail: "Learner memory does not exist" } });
    await clicked;
    assert.equal(env.$("view-record").hidden, false);
    assert.equal(env.$("prep").hidden, false, "think time goes on");
    assert.equal(btn().disabled, false);
    await env.$("prep-cancel").click();
    await env.nav("practice").click();
    await btn().click();                                         // asked again from Home: now the round is dropped
    assert.equal(env.$("round-panel").hidden, true);
    assert.equal(env.$("round-gone").hidden, false);
    assert.equal(env.storage.has("grc_round"), false);
  } finally { env.cleanup(); }
});

test("think time on the follow-up page: the question can't be changed, so the countdown never shows another one", async () => {
  const env = await loadApp({ ...CAMERA, route: (req) => { if (req.path === "/analyze") return { status: 200, body: RESULT }; } });
  try {
    await onRetryPage(env);
    await env.$("cam-on").click();
    await env.$("rec-start").click();                             // think time
    assert.equal(env.$("prep-q").textContent, "“Tell me about a project.”");
    env.$("retry-own").value = "Typed during think time";
    await env.$("retry-own-go").click();
    await env.$("retry-regen").click();
    assert.equal(env.$("retry-q").textContent, "Tell me about a project.");
    assert.equal(env.$("prep-q").textContent, "“Tell me about a project.”");
    assert.ok(!env.paths().includes("/questions"));
    await env.$("prep-cancel").click();
    await env.$("retry-own-go").click();                          // after the countdown it works as before
    assert.equal(env.$("retry-q").textContent, "Typed during think time");
  } finally { env.cleanup(); }
});

test("Cancel while the analysis waits for the start-up GET /me: back to Record at once, and nothing is sent", async () => {
  const me = deferred();
  const env = await loadApp({ route: (req) => { if (req.path === "/me") return me.promise; } });
  try {
    await env.$("q-skip").click();
    await env.chooseFile();
    await settle();
    await env.$("go").click();
    assert.equal(env.$("view-processing").hidden, false);
    await env.$("cancel").click();
    await settle();
    assert.equal(env.$("view-record").hidden, false);
    await env.nav("drills").click();                              // the menu is free again
    assert.equal(env.$("view-drills").hidden, false);
    me.resolve();
    await settle(20);
    assert.deepEqual(env.calls.filter((c) => c.path === "/uploads" || c.path === "/analyze"), []);
  } finally { env.cleanup(); }
});

test("Cancel while GET /me is asked again after POST /uploads was refused for want of the cookie: back to Record at once", async () => {
  const again = deferred();
  let mes = 0;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/me" && ++mes === 2) return again.promise;
    if (req.path === "/uploads") return req.cookie ? TICKET : UPLOAD_NO_COOKIE;
  } });
  try {
    await settle();
    env.cookie = false;
    await analyzeVideo(env);
    assert.equal(env.$("view-processing").hidden, false);       // waiting for the second GET /me
    await env.$("cancel").click();
    await settle();
    assert.equal(env.$("view-record").hidden, false);
    again.resolve();
    await settle(20);
    assert.deepEqual(trail(env), ["/me-", "/uploads-", "/me-"]);   // the ticket isn't asked for again
  } finally { env.cleanup(); }
});

const CAMERA_STOPPED = "The camera stopped. Turn it on again.";

test("the camera ends during think time without a word (the recorder can't start): Start recording and Analyze come back", async () => {
  const env = await loadApp(CAMERA);
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("tab-upload").click();
    await env.chooseFile("answer.mp4");                           // chosen before: Analyze should come back for it
    await settle();
    await env.$("tab-record").click();
    await env.$("cam-on").click();
    await env.$("rec-start").click();                             // think time
    env.tracks[0].readyState = "ended";                           // no "ended" event either
    env.advance(40000);
    await settle(250);
    assert.equal(env.$("prep").hidden, true);
    assert.equal(env.$("rec-start").hidden, false);
    assert.equal(env.$("rec-stop").hidden, true);
    assert.equal(env.$("go").disabled, false);
    assert.equal(env.$("err-text").textContent, CAMERA_STOPPED);
    await env.$("cam-on").click();                                // turned on again, it records
    assert.equal(env.tracks.length, 2);
    assert.equal(env.$("rec-start").disabled, false);
  } finally { env.cleanup(); }
});

test("the camera is unplugged during think time, or found dead at Start recording: it turns off, and nothing records", async () => {
  const env = await loadApp(CAMERA);
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("cam-on").click();
    await env.$("rec-start").click();
    env.endCamera();                                              // its tracks end: the browser says so
    assert.equal(env.$("prep").hidden, true);
    assert.equal(env.$("rec-start").hidden, false);
    assert.equal(env.$("rec-start").disabled, true);              // the camera is off
    assert.equal(env.$("err-text").textContent, CAMERA_STOPPED);
    env.advance(40000);
    await settle(250);
    assert.equal(env.recorders.length, 0);
    await env.$("cam-on").click();
    env.tracks[1].readyState = "ended";                           // ended without a word before Start recording
    await env.$("rec-start").click();
    assert.equal(env.$("prep").hidden, true);
    assert.equal(env.$("err-text").textContent, CAMERA_STOPPED);
    assert.equal(env.tracks[1].live, false);
    await env.$("cam-on").click();
    env.tracks[2].readyState = "ended";
    await env.$("cam-on").click();                                // a dead stream isn't "on": a new one is asked for
    assert.equal(env.tracks.length, 4);
    assert.equal(env.$("rec-start").disabled, false);
  } finally { env.cleanup(); }
});

test("the camera turned on again after it stopped: 'The camera stopped' goes away, but any other error stays", async () => {
  const env = await loadApp({ ...CAMERA, route: (req) => { if (req.path === "/analyze") return { status: 503, body: { detail: "Busy, try again." } }; } });
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("cam-on").click();
    env.endCamera();
    assert.equal(env.$("err-text").textContent, CAMERA_STOPPED);
    await env.$("cam-on").click();
    assert.equal(env.tracks.filter((t) => t.live).length, 1);
    assert.equal(env.$("err").hidden, true);
    assert.equal(env.$("err-text").textContent, "");
    await env.chooseFile();                                       // an upload that fails: its error isn't the camera's
    await settle();
    await env.$("go").click();
    await settle(20);
    const failed = env.$("err-text").textContent;
    assert.ok(failed && failed !== CAMERA_STOPPED);
    await env.$("cam-on").click();
    assert.equal(env.$("err").hidden, false);
    assert.equal(env.$("err-text").textContent, failed);
  } finally { env.cleanup(); }
});

/* ---------- the calibration (app.js calibrate) ---------- */
const CAL_STEP_MS = [10000, 15000, 5000, 5000, 5000, 5000, 10000];   // app.js CAL_STEPS, with an 800 ms gap after each but the last
// Runs the first `n` steps of the task (and the gap after each) without waiting for them.
async function calSteps(env, n = CAL_STEP_MS.length) {
  for (let i = 0; i < n; i++) {
    env.fire(CAL_STEP_MS[i]); await settle();
    if (i < CAL_STEP_MS.length - 1) { env.fire(800); await settle(); }
  }
}
const CAL_CONSENT = { status: 200, body: { training_consent: false } };
const CAL_CAMERA_STOPPED = "The camera stopped, so the calibration wasn't saved. Start it again.";
const CAL_CANCELLED = "Calibration cancelled, nothing uploaded.";
// The user closes the popup (its ✕ or Esc): the browser fires "close".
const closePopup = async (env) => { env.$("cal-dialog").close(); await env.$("cal-dialog").dispatch("close"); };

test("calibration: a task that runs to its end is uploaded as completed, with every step's start and end", async () => {
  let task = null;
  const env = await loadApp({ ...CAMERA, route: (req) => {
    if (/\/consent$/.test(req.path)) return CAL_CONSENT;
    if (/\/calibration$/.test(req.path)) { task = JSON.parse(req.body.get("gaze_task")); return { status: 200, body: { keep_features: false, status: "complete" } }; }
  } });
  try {
    await settle();
    await env.$("cal-open").click();
    const run = env.$("cal-start").click();
    await settle(20);
    assert.equal(env.recorders.length, 1);
    await calSteps(env);
    await run;
    assert.equal(task.completed, true);
    assert.equal(task.steps.length, CAL_STEP_MS.length);
    assert.ok(task.steps.every((st) => typeof st.start_s === "number" && typeof st.end_s === "number"));
    assert.match(env.$("cal-status").textContent, /^Calibration saved/);
    assert.equal(env.$("st-cal-status").textContent, env.$("cal-status").textContent);
  } finally { env.cleanup(); }
});

test("calibration: the camera ends partway (during a step or between two): nothing is uploaded, and the popup says to start again", async () => {
  for (const when of ["during step 2", "between steps 1 and 2"]) {
    let uploads = 0;
    const env = await loadApp({ ...CAMERA, route: (req) => {
      if (/\/consent$/.test(req.path)) return CAL_CONSENT;
      if (/\/calibration$/.test(req.path)) { uploads++; return { status: 200, body: { keep_features: false, status: "complete" } }; }
    } });
    try {
      await settle();
      await env.$("cal-open").click();
      const run = env.$("cal-start").click();
      await settle(20);
      env.fire(CAL_STEP_MS[0]); await settle();                     // step 1 done: now in the gap
      if (when === "during step 2") { env.fire(800); await settle(); }
      env.endCamera(); env.recorders[0].stop();                     // unplugged: the browser stops the recorder too
      await run;
      assert.equal(uploads, 0, when);
      assert.equal(env.$("cal-status").textContent, CAL_CAMERA_STOPPED, when);
      assert.equal(env.$("st-cal-status").textContent, CAL_CAMERA_STOPPED, when);
      assert.equal(env.$("cal-dialog").open, true, when);           // back to the popup, which says so
      assert.equal(env.tracks.filter((t) => t.live).length, 0, when);
    } finally { env.cleanup(); }
  }
});

test("calibration: closing the popup while consent is sent gives it up: no second camera or recorder over the user's recording", async () => {
  const consent = deferred();
  const env = await loadApp({ ...CAMERA, storage: { ...CAMERA.storage, grc_think: "0" }, route: (req) => {
    if (/\/consent$/.test(req.path)) return consent.promise;
  } });
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("cam-on").click();
    await env.$("cal-open").click();
    const run = env.$("cal-start").click();
    await settle();
    assert.equal(env.$("cal-status").textContent, "Saving your consent…");
    await closePopup(env);
    await env.$("cam-on").click();                                  // back to recording an answer
    await env.$("rec-start").click();
    env.advance(4000); await settle(250);
    const mine = env.recorders.at(-1);
    assert.equal(mine.state, "recording");
    const cams = env.tracks.length;
    consent.resolve(CAL_CONSENT);
    await settle(20);
    assert.equal(env.tracks.length, cams, "no camera asked for");
    assert.equal(env.recorders.length, 1);
    assert.equal(mine.state, "recording");
    assert.equal(env.$("cal-dialog").open, false);
    assert.equal(env.$("st-cal-status").textContent, CAL_CANCELLED);
    await env.$("cal-cancel").click();                              // (only for a calibration that did start)
    await run;
  } finally { env.cleanup(); }
});

test("calibration: closing the popup while the camera prompt is open stops the camera it then gets", async () => {
  const env = await loadApp({ ...CAMERA, route: (req) => { if (/\/consent$/.test(req.path)) return CAL_CONSENT; } });
  const real = navigator.mediaDevices.getUserMedia, prompt = deferred();
  navigator.mediaDevices.getUserMedia = (c) => prompt.promise.then(() => real(c));
  try {
    await settle();
    await env.$("cal-open").click();
    const run = env.$("cal-start").click();
    await settle();
    assert.equal(env.$("cal-status").textContent, "Waiting for the camera…");
    await closePopup(env);
    prompt.resolve();                                               // allowed after the popup was closed
    await settle(20);
    assert.equal(env.tracks.length, 1);
    assert.equal(env.tracks[0].live, false);
    assert.equal(env.recorders.length, 0);
    assert.equal(env.$("cal-status").textContent, CAL_CANCELLED);
    await env.$("cal-cancel").click();
    await run;
  } finally { env.cleanup(); }
});

test("calibration: Settings shows its outcome too, also one that comes after the popup was closed during the upload", async () => {
  const upload = deferred();
  const env = await loadApp({ ...CAMERA, route: (req) => {
    if (/\/consent$/.test(req.path)) return CAL_CONSENT;
    if (/\/calibration$/.test(req.path)) return upload.promise;
  } });
  try {
    await settle();
    await env.nav("settings").click();
    await env.$("st-recal").click();
    const run = env.$("cal-start").click();
    await settle(20);
    await calSteps(env);
    await settle(20);
    assert.equal(env.$("st-cal-status").textContent, "Uploading calibration…");
    await closePopup(env);
    upload.resolve({ status: 500, body: { detail: "Storage is down." } });
    await run;
    assert.equal(env.$("st-cal-status").textContent, "Upload failed: Storage is down.");
  } finally { env.cleanup(); }
});

test("calibration: a consent refused after Start shows in Settings too, without waiting for the popup to close", async () => {
  const env = await loadApp({ ...CAMERA, route: (req) => {
    if (/\/consent$/.test(req.path)) return { status: 429, body: { detail: "Too many requests from this browser right now." } };
  } });
  try {
    await settle();
    await env.$("cal-open").click();
    await env.$("cal-start").click();
    assert.equal(env.$("cal-status").textContent, "Too many requests from this browser right now.");
    assert.equal(env.$("st-cal-status").textContent, "Too many requests from this browser right now.");
  } finally { env.cleanup(); }
});

test("Drills: bank questions picked for the résumé, answered after 'Delete practice memory', are dropped, not saved again", async () => {
  const saved = { revision: 3, profile: { job_description: "JD text", resume_text: "CV text" }, coaching_memory: null };
  const bank = deferred();
  const env = await loadApp({ route: (req) => {
    if (req.path === "/learner/memory" && req.method === "GET") return { status: 200, body: saved };
    if (req.path === "/learner/memory" && req.method === "DELETE") return { status: 204 };
    if (req.path === "/questions") return bank.promise;
  } });
  try {
    await settle();
    assert.equal(env.$("jd").value, "JD text");
    await env.nav("drills").click();
    const asked = env.$("dr-bank").click();                         // picked from the résumé and JD...
    await settle();
    await env.nav("settings").click();
    await env.$("mem-delete").click();                              // ...which are deleted while it is out
    assert.equal(env.$("mem-delete-status").textContent, "Deleted.");
    bank.resolve({ status: 200, body: { questions: [{ question_id: "b1", question_text: "From the deleted résumé" }] } });
    await asked; await settle();
    assert.equal(env.storage.has("grc_drill_pool"), false);
    await env.nav("drills").click();
    assert.equal(env.$("dr-bank").textContent, "Get questions for your role from the bank");
  } finally { env.cleanup(); }
});

/* ---------- more late replies and retries ---------- */
test("Settings: a memory read answered after 'Delete practice memory' doesn't bring the deleted résumé back", async () => {
  const saved = { revision: 3, profile: { job_description: "JD text", resume_text: "CV text" }, coaching_memory: null };
  const late = deferred();
  let reads = 0;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/learner/memory" && req.method === "GET") return ++reads === 1 ? { status: 200, body: saved } : late.promise;
    if (req.path === "/learner/memory" && req.method === "DELETE") return { status: 204 };
  } });
  try {
    await settle();
    assert.equal(env.$("jd").value, "JD text");                     // the start-up read filled Home
    await env.nav("settings").click();                              // a second read, answered late
    await settle();
    await env.$("mem-delete").click();
    assert.equal(env.$("mem-delete-status").textContent, "Deleted.");
    late.resolve({ status: 200, body: saved });                     // read before the delete, answered after it
    await settle(20);
    assert.match(env.$("mem-status").textContent, /^Nothing saved/);
    assert.equal(env.$("mem-delete").hidden, true);
    assert.equal(env.$("jd").value, "");
    assert.equal(env.$("cv").value, "");
    assert.equal(env.$("q-saved").hidden, true);
  } finally { env.cleanup(); }
});

test("/analyze refused for want of the cookie while GET /me answers but the cookie never sticks: 'Try again' once per video, then reload", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/me") return { status: 200, body: { id: "abc123" }, noCookie: true };   // answered, but nothing kept
    if (req.path === "/analyze") return req.cookie ? { status: 200, body: RESULT } : SID_NO_COOKIE;
  } });
  const analyzes = () => env.calls.filter((c) => c.path === "/analyze").length;
  try {
    await settle();
    await env.$("q-skip").click();
    env.$("sid").value = "mysid1";
    await env.chooseFile();
    await settle();
    await env.$("go").click();
    await settle(20);
    assert.equal(env.$("err-text").textContent, IDENTITY_RETRY_TEXT);
    assert.equal(env.$("err-actions").hidden, false);
    await env.$("err-retry").click();                               // refused again: no endless "Try again"
    await settle(20);
    assert.match(env.$("err-text").textContent, /^The server couldn't set up this browser, so an answer under a Session ID can't be kept\. Reload the page/);
    assert.equal(env.$("err-actions").hidden, true);
    await env.$("go").click();                                      // Analyze again, the same video: still no retry offered
    await settle(20);
    assert.equal(env.$("err-actions").hidden, true);
    assert.equal(analyzes(), 3);
  } finally { env.cleanup(); }
});

// The cookie stops sticking after start-up: GET /me still answers, but sets nothing that is kept.
function cookieStopsSticking(route) {
  let sticks = true;
  const opts = { route: (req) => {
    if (req.path === "/me") return { status: 200, body: { id: "abc123" }, noCookie: !sticks };
    if (req.path === "/uploads") return req.cookie ? TICKET : UPLOAD_NO_COOKIE;
    return route(req);
  } };
  return { opts, stop: (env) => { sticks = false; env.cookie = false; } };
}

test("POST /uploads still refused after a GET /me that answered: an answer that needs the cookie (Session ID, round) isn't sent; reload, no retry", async () => {
  for (const kind of ["Session ID", "round"]) {
    const { opts, stop } = cookieStopsSticking((req) => {
      if (req.path === "/practice-rounds") return ROUND;
      if (req.path === "/analyze") return req.cookie ? { status: 200, body: RESULT } : SID_NO_COOKIE;
    });
    const env = await loadApp(opts);
    try {
      await settle();
      if (kind === "round") {
        env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
        await env.$("q-go").click();
        await env.$("re-round-next").click();
      } else { await env.$("q-skip").click(); env.$("sid").value = "mysid1"; }
      stop(env);
      await env.chooseFile();
      await settle();
      await env.$("go").click();
      await settle(20);
      assert.deepEqual(trail(env, ["/uploads", "/analyze"]), ["/uploads-", "/uploads-"], kind);
      assert.match(env.$("err-text").textContent, /^The server couldn't set up this browser\b.*\. Reload the page/, kind);
      assert.equal(env.$("err-actions").hidden, true, kind);
    } finally { env.cleanup(); }
  }
});

test("POST /uploads still refused after a GET /me that answered: an /analyze then refused for want of the cookie offers no 'Try again'", async () => {
  const { opts, stop } = cookieStopsSticking((req) => { if (req.path === "/analyze") return req.cookie ? { status: 200, body: RESULT } : SID_NO_COOKIE; });
  const env = await loadApp(opts);
  try {
    await settle();
    stop(env);
    await analyzeVideo(env);                                        // no Session ID: goes as multipart, refused anyway
    assert.deepEqual(trail(env, ["/uploads", "/analyze"]), ["/uploads-", "/uploads-", "/analyze-"]);
    assert.notEqual(env.$("err-text").textContent, IDENTITY_RETRY_TEXT);
    assert.match(env.$("err-text").textContent, /^The server couldn't set up this browser\b.*\. Reload the page/);
    assert.equal(env.$("err-actions").hidden, true);
  } finally { env.cleanup(); }
});

test("/analyze given up by the proxy (504), or no answer after the whole video was sent: it may still finish, so no 'Try the upload again'", async () => {
  for (const [how, reply, route] of [["multipart, no answer", { status: 0 }, {}], ["direct, 504", { status: 504 }, { "/uploads": TICKET }]]) {
    const env = await loadApp({ route: (req) => {
      if (route[req.path]) return route[req.path];
      if (req.path === "https://storage.example/put") return { status: 200 };
      if (req.path === "/analyze") return reply;
    } });
    try {
      await settle();
      await analyzeVideo(env);
      assert.equal(env.$("err-text").textContent, ANALYSIS_MAY_FINISH_TEXT, how);
      assert.equal(env.$("err-actions").hidden, true, how);
      assert.equal(env.$("view-record").hidden, false, how);
      assert.equal(env.$("go").disabled, false, how);                 // sending it again stays possible, after checking
    } finally { env.cleanup(); }
  }
});

test("a typed Session ID an answer may still be saved under (Cancel once sent, a 504, no answer) is cleared, so the next answer can't replace it", async () => {
  const firsts = [["Cancel once sent", (req) => { req.bodySent(); return deferred().promise; }], ["504", () => ({ status: 504 })],
    ["no answer once sent", () => ({ status: 0 })]];
  for (const [how, first] of firsts) {
    const sids = [];
    const env = await loadApp({ route: (req) => {
      if (req.path !== "/analyze") return undefined;
      sids.push(req.body.get("session_id"));
      return sids.length === 1 ? first(req) : { status: 200, body: { ...RESULT, session_id: "s2" } };
    } });
    try {
      await settle();
      await env.$("q-skip").click();
      env.$("sid").value = "interview-1";
      await env.chooseFile();
      await settle();
      await env.$("go").click();
      await settle(10);
      if (how.startsWith("Cancel")) { await env.$("cancel").click(); await settle(); }
      assert.equal(env.$("view-record").hidden, false, how);
      assert.equal(env.$("sid").value, "", how);
      assert.equal(env.$("sid-used").hidden, false, how);                // the note says why the field is empty
      assert.match(env.$("sid-used").textContent, /“interview-1”.*may still be saved/, how);
      await env.chooseFile("another.webm");
      await settle();
      await env.$("go").click();
      await settle(10);
      assert.deepEqual(sids, ["interview-1", null], how);                 // the next answer gets a new ID
      assert.equal(env.$("sid-used").hidden, true, how);                  // about the answer before, so gone with the next one
    } finally { env.cleanup(); }
  }
});

test("a typed Session ID stays when nothing can have been saved under it: Cancel during the upload, or a 502 with 'Try the upload again'", async () => {
  for (const [how, first] of [["Cancel during the upload", () => deferred().promise], ["502", () => ({ status: 502 })]]) {
    const env = await loadApp({ route: (req) => (req.path === "/analyze" ? first(req) : undefined) });
    try {
      await settle();
      await env.$("q-skip").click();
      env.$("sid").value = "interview-1";
      await env.chooseFile();
      await settle();
      await env.$("go").click();
      await settle(10);
      if (how.startsWith("Cancel")) { await env.$("cancel").click(); await settle(); }
      assert.equal(env.$("view-record").hidden, false, how);
      assert.equal(env.$("sid").value, "interview-1", how);
      assert.equal(env.$("sid-used").hidden, true, how);
    } finally { env.cleanup(); }
  }
});

test("the camera allowed after a refusal: 'access was blocked' goes, and the usual text is back whenever the camera is off", async () => {
  const env = await loadApp(CAMERA);
  const real = navigator.mediaDevices.getUserMedia;
  try {
    await settle();
    await env.$("q-skip").click();
    const p = env.$("cam-empty").querySelector("p"), usual = p.textContent;
    navigator.mediaDevices.getUserMedia = () => Promise.reject(new Error("NotAllowedError"));
    await env.$("cam-on").click();
    assert.match(p.textContent, /access was blocked/);
    navigator.mediaDevices.getUserMedia = real;                     // allowed from the address bar
    await env.$("cam-on").click();
    assert.equal(env.$("cam-empty").hidden, true);
    await env.$("record-back").click();                             // leaving turns the camera off
    assert.equal(env.$("cam-empty").hidden, false);
    assert.equal(p.textContent, usual);
  } finally { env.cleanup(); }
});

/* ---------- round-10 audit: a deleted memory under a round question, new rounds, calibration reopened, live hints ---------- */
const ROUND_P1_FOLLOWUP = { status: 200, body: { ...ROUND_P1.body, followup: FOLLOWUP.body } };
const answerFollowup = (env) => env.$("round-followup").children.find((c) => c.id === "round-answer-followup").click();

test("'Delete practice memory' answered while the round's follow-up page is open: Home says the round is gone, and the next answer goes as Record shows", async () => {
  const del = deferred();
  const env = await loadApp({ ...CAMERA, storage: { ...CAMERA.storage, ...DONE_ROUND }, route: (req) => {
    if (req.path === "/practice-rounds/p1") return ROUND_P1_FOLLOWUP;
    if (req.path === "/learner/memory" && req.method === "DELETE") return del.promise;
    if (req.path === "/analyze") return { status: 200, body: RESULT };
  } });
  try {
    await settle();
    env.$("own-q").value = "My own question";
    await env.$("own-q-go").click();                                // Home's own pick
    await env.nav("settings").click();
    const deleting = env.$("mem-delete").click();                   // the DELETE is still out...
    await settle();
    await env.nav("practice").click();
    await answerFollowup(env);                                      // ...while the round's follow-up opens
    assert.equal(env.$("retry-q").textContent, "F1 question");
    await env.$("cam-on").click();
    await env.$("rec-start").click();                               // no take on the round's question meanwhile
    assert.equal(env.$("prep").dataset.phase, undefined);           // no think time
    env.advance(40000); await settle(250);
    assert.equal(env.recorders.length, 0);
    assert.match(env.$("go-hint").textContent, /being deleted/);
    del.resolve({ status: 204 });
    await deleting;
    assert.equal(env.$("view-practice").hidden, false);
    assert.equal(env.$("round-gone").hidden, false);
    assert.match(env.$("round-gone").textContent, /practice memory was deleted/);
    assert.equal(env.$("round-panel").hidden, true);
    // the Record page shows what the next answer is sent with: Home's own question, in no round
    await env.$("q-continue-go").click();
    assert.equal(env.$("q-chosen-text").textContent, "My own question");
    assert.doesNotMatch(env.$("go-hint").textContent, /being deleted/);
    await env.chooseFile();
    await settle();
    await env.$("go").click();
    await settle(10);
    const sent = env.calls.find((c) => c.path === "/analyze").body;
    assert.equal(sent.get("question_text"), "My own question");
    assert.equal(sent.has("practice_id"), false);
  } finally { env.cleanup(); }
});

test("'Delete practice memory' answered while Record shows a round question: Home says the round is gone", async () => {
  const del = deferred();
  const env = await loadApp({ storage: { grc_round: JSON.stringify({ practice_id: "p1", answered: {} }) }, route: (req) => {
    if (req.path === "/practice-rounds/p1") return ROUND_P1;
    if (req.path === "/learner/memory" && req.method === "DELETE") return del.promise;
  } });
  try {
    await settle();
    await env.nav("settings").click();
    const deleting = env.$("mem-delete").click();
    await settle();
    await env.$("re-round-next").click();                           // the round's first question, on Record
    assert.equal(env.$("q-chosen-label").textContent, "Practice round · question 1 of 1");
    del.resolve({ status: 204 });
    await deleting;
    assert.equal(env.$("view-practice").hidden, false);
    assert.equal(env.$("round-gone").hidden, false);
    assert.equal(env.$("q-continue").hidden, true);                 // nothing picked any more
    assert.equal(env.$("q-chosen-label").textContent, "No question");
  } finally { env.cleanup(); }
});

test("'Delete practice memory' during think time or a recording is refused: 'Stop your recording first.'", async () => {
  const env = await loadApp(CAMERA);
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("cam-on").click();
    await env.$("rec-start").click();                               // think time
    await env.$("mem-delete").click();
    assert.equal(env.$("mem-delete-status").textContent, "Stop your recording first.");
    env.advance(40000); await settle(250);                          // recording
    assert.equal(env.recorders.at(-1).state, "recording");
    env.$("mem-delete-status").textContent = "";
    await env.$("mem-delete").click();
    assert.equal(env.$("mem-delete-status").textContent, "Stop your recording first.");
    assert.ok(!env.calls.some((c) => c.path === "/learner/memory" && c.method === "DELETE"));
  } finally { env.cleanup(); }
});

test("'Start a new round', or a new round, drops a question picked from the old one; a question of your own stays", async () => {
  let n = 0;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/practice-rounds") {
      const id = "p" + ++n;
      return { status: 200, body: { practice_id: id, questions: [{ question_id: id + "q1", question_text: "Round " + n + " Q1" },
        { question_id: id + "q2", question_text: "Round " + n + " Q2" }], progress: {} } };
    }
  } });
  try {
    await settle();
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();                                    // round p1
    await env.$("re-round-next").click();                           // its first question, on Record
    assert.equal(env.$("q-chosen-label").textContent, "Practice round · question 1 of 2");
    await env.nav("practice").click();
    assert.equal(env.$("q-continue").hidden, false);
    await env.$("q-go").click();                                    // a new round, p2: p1's question goes
    assert.equal(env.$("q-continue").hidden, true);
    assert.equal(env.$("q-chosen-label").textContent, "No question");
    await env.$("re-round-next").click();                           // p2's first question
    assert.equal(env.$("q-chosen-text").textContent, "Round 2 Q1");
    await env.nav("practice").click();
    await env.$("round-new").click();                               // "Start a new round": it goes too
    assert.equal(env.$("q-continue").hidden, true);
    assert.equal(env.$("q-chosen-label").textContent, "No question");
    env.$("own-q").value = "My own question";                       // a question of your own isn't any round's
    await env.$("own-q-go").click();
    await env.nav("practice").click();
    await env.$("q-go").click();
    assert.equal(env.$("q-continue").hidden, false);
    assert.equal(env.$("q-continue-text").textContent, "My own question");
  } finally { env.cleanup(); }
});

test("a new round that arrives during a recording of the old round's question leaves that take alone", async () => {
  const second = deferred();
  let n = 0;
  const env = await loadApp({ ...RECORDING, route: (req) => {
    if (req.path === "/practice-rounds") return ++n === 1 ? ROUND : second.promise;
    if (req.path === "/analyze") return { status: 200, body: RESULT };
  } });
  try {
    await settle();
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();
    const asked = env.$("q-go").click();                            // a second round, answered late
    await settle();
    await env.$("re-round-next").click();                           // meanwhile: p1's question, recorded
    await startRecording(env);
    second.resolve({ status: 200, body: { practice_id: "p2", questions: [{ question_id: "b1", question_text: "B1" }], progress: {} } });
    await asked;
    assert.equal(env.$("q-chosen-text").textContent, "Q1");
    await env.$("rec-stop").click();
    await settle();
    await env.$("go").click();
    await settle(10);
    assert.equal(env.calls.find((c) => c.path === "/analyze").body.get("practice_id"), "p1");
  } finally { env.cleanup(); }
});

test("a new round that arrives after a take of the old round's question was recorded keeps that take's question; the next answer starts the new round", async () => {
  const second = deferred();
  let n = 0;
  const env = await loadApp({ ...RECORDING, route: (req) => {
    if (req.path === "/practice-rounds") return ++n === 1 ? ROUND : second.promise;
    if (req.path === "/analyze") return { status: 200, body: RESULT };
  } });
  try {
    await settle();
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();
    const asked = env.$("q-go").click();                            // a second round, answered late
    await settle();
    await env.$("re-round-next").click();                           // meanwhile: p1's question, recorded and stopped
    await startRecording(env);
    await env.$("rec-stop").click();
    await settle();
    second.resolve({ status: 200, body: { practice_id: "p2", questions: [{ question_id: "b1", question_text: "B1" }], progress: {} } });
    await asked;
    assert.equal(env.$("q-chosen-text").textContent, "Q1");
    await env.$("go").click();
    await settle(10);
    const sent = env.calls.find((c) => c.path === "/analyze").body;
    assert.equal(sent.get("practice_id"), "p1");
    assert.equal(sent.get("question_text"), "Q1");
    await env.nav("practice").click();
    assert.equal(env.$("q-continue").hidden, true);                  // p1's question went with its answer
    await env.$("re-round-next").click();
    assert.equal(env.$("q-chosen-text").textContent, "B1");
  } finally { env.cleanup(); }
});

test("start-up: the saved round's GET answered after the round changed (a new round, memory deleted, another tab's round) changes nothing", async () => {
  const OLD = { status: 200, body: { questions: [{ question_id: "o1", question_text: "OLD Q" }], progress: {}, followup: null } };
  const GONE = { status: 404, body: { detail: "Practice round not found" } };
  const titles = (env) => env.$("round-list").children.map((li) => li.children[1].children[0].textContent);
  for (const change of ["a new round", "memory deleted", "another tab's round"]) {
    for (const late of [OLD, GONE]) {
      const how = change + ", then " + late.status, old = deferred();
      const env = await loadApp({ storage: { grc_round: JSON.stringify({ practice_id: "rOLD", answered: {} }) }, route: (req) => {
        if (req.path === "/practice-rounds/rOLD") return old.promise;
        if (req.path === "/practice-rounds") return { status: 200, body: { practice_id: "rNEW", questions: [{ question_id: "n1", question_text: "NEW Q" }], progress: {} } };
        if (req.path === "/learner/memory" && req.method === "DELETE") return { status: 200, body: { deleted: true } };
      } });
      try {
        await settle();
        if (change === "a new round") {
          env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
          await env.$("q-go").click();
        } else if (change === "memory deleted") await env.$("mem-delete").click();
        else env.storage.set("grc_round", JSON.stringify({ practice_id: "rTAB", answered: {} }));
        old.resolve(late);
        await settle();
        const kept = { "a new round": "rNEW", "memory deleted": undefined, "another tab's round": "rTAB" }[change];
        assert.equal(env.storage.has("grc_round") ? JSON.parse(env.storage.get("grc_round")).practice_id : undefined, kept, how);
        assert.deepEqual(titles(env), change === "a new round" ? ["NEW Q"] : [], how);   // never the old round's
        if (change === "a new round") assert.equal(env.$("round-panel").hidden, false, how);
      } finally { env.cleanup(); }
    }
  }
});

test("calibration: reopened while consent or the camera is awaited, the popup keeps its status and the run goes on", async () => {
  const consent = deferred(), prompt = deferred();
  const env = await loadApp({ ...CAMERA, route: (req) => { if (/\/consent$/.test(req.path)) return consent.promise; } });
  const real = navigator.mediaDevices.getUserMedia;
  navigator.mediaDevices.getUserMedia = (c) => prompt.promise.then(() => real(c));
  try {
    await settle();
    await env.nav("settings").click();
    await env.$("st-recal").click();
    const run = env.$("cal-start").click();
    await settle();
    assert.equal(env.$("cal-status").textContent, "Saving your consent…");
    await closePopup(env);
    await env.$("st-recal").click();                                // reopened from Settings
    assert.equal(env.$("cal-status").textContent, "Saving your consent…");
    consent.resolve(CAL_CONSENT);
    await settle(10);
    assert.equal(env.$("cal-status").textContent, "Waiting for the camera…");
    await closePopup(env);
    await env.$("cal-open").click();                                // reopened with Calibrate
    assert.equal(env.$("cal-status").textContent, "Waiting for the camera…");
    assert.equal(env.$("cal-start").disabled, true);
    prompt.resolve();                                               // allowed: the task starts
    await settle(20);
    assert.equal(env.recorders.length, 1);
    assert.equal(env.$("cal").hidden, false);
    assert.notEqual(env.$("cal-status").textContent, CAL_CANCELLED);
    await env.$("cal-cancel").click();
    await run;
    assert.equal(env.$("cal-status").textContent, CAL_CANCELLED);
  } finally { env.cleanup(); }
});

test("calibration: Calibrate or Re-calibrate during the task opens no popup over it; the task goes on, and Cancel still ends it", async () => {
  for (const end of ["runs to its end", "cancelled"]) {
    let task = null;
    const env = await loadApp({ ...CAMERA, route: (req) => {
      if (/\/consent$/.test(req.path)) return CAL_CONSENT;
      if (/\/calibration$/.test(req.path)) { task = JSON.parse(req.body.get("gaze_task")); return { status: 200, body: { keep_features: false, status: "complete" } }; }
    } });
    try {
      await settle();
      await env.nav("settings").click();
      await env.$("st-recal").click();
      const run = env.$("cal-start").click();
      await settle(20);
      await calSteps(env, 2);
      await env.$("cal-open").click();                              // Space or Enter on a button behind the overlay
      await env.$("st-recal").click();
      assert.equal(env.$("cal-dialog").open, false, end);
      assert.equal(env.$("cal").hidden, false, end);
      assert.equal(env.recorders.length, 1, end);
      assert.equal(env.recorders[0].state, "recording", end);
      if (end === "cancelled") {
        await env.$("cal-cancel").click();
        await run;
        assert.equal(task, null, end);
        assert.equal(env.$("cal-status").textContent, CAL_CANCELLED, end);
      } else {
        for (let i = 2; i < CAL_STEP_MS.length; i++) {
          env.fire(CAL_STEP_MS[i]); await settle();
          if (i < CAL_STEP_MS.length - 1) { env.fire(800); await settle(); }
        }
        await run;
        assert.equal(task.completed, true, end);
        assert.equal(task.steps.length, CAL_STEP_MS.length, end);
        assert.match(env.$("cal-status").textContent, /^Calibration saved/, end);
      }
      assert.equal(env.$("cal-dialog").open, true, end);           // the popup comes back only after the task
      assert.equal(env.$("cal").hidden, true, end);
      assert.equal(document.querySelector("main").inert, false, end);   // the page behind it works again
    } finally { env.cleanup(); }
  }
});

test("calibration: Ask Pavlos during the task opens no dialog over it and the task goes on; the page behind the overlay is inert until it ends", async () => {
  let task = null;
  const env = await loadApp({ ...CAMERA, route: (req) => {
    if (/\/consent$/.test(req.path)) return CAL_CONSENT;
    if (/\/calibration$/.test(req.path)) { task = JSON.parse(req.body.get("gaze_task")); return { status: 200, body: { keep_features: false, status: "complete" } }; }
  } });
  const inert = () => ["header", "main"].map((sel) => !!document.querySelector(sel).inert);
  try {
    await settle();
    await env.$("cal-open").click();
    const run = env.$("cal-start").click();
    await settle(20);
    await calSteps(env, 2);
    assert.deepEqual(inert(), [true, true]);                       // no key reaches the menu or Ask Pavlos behind it
    const hint = env.$("go-hint").textContent;
    await env.pavlos.click();                                       // Space or Enter on the header's button behind the overlay
    assert.equal(env.$("pavlos-dialog").open, false);
    assert.equal(env.$("go-hint").textContent, hint);               // no hint: the overlay hides it
    assert.equal(env.$("cal").hidden, false);
    assert.equal(env.recorders.length, 1);
    assert.equal(env.recorders[0].state, "recording");
    for (let i = 2; i < CAL_STEP_MS.length; i++) {
      env.fire(CAL_STEP_MS[i]); await settle();
      if (i < CAL_STEP_MS.length - 1) { env.fire(800); await settle(); }
    }
    await run;
    assert.equal(task.completed, true);
    assert.equal(task.steps.length, CAL_STEP_MS.length);
    assert.deepEqual(inert(), [false, false]);
    await closePopup(env);
    await env.pavlos.click();                                       // after the task it opens
    assert.equal(env.$("pavlos-dialog").open, true);
  } finally { env.cleanup(); }
});

test("calibration: reopened during the upload, the popup and Settings keep 'Uploading calibration…', then show the outcome", async () => {
  const upload = deferred();
  const env = await loadApp({ ...CAMERA, route: (req) => {
    if (/\/consent$/.test(req.path)) return CAL_CONSENT;
    if (/\/calibration$/.test(req.path)) return upload.promise;
  } });
  const both = () => [env.$("cal-status").textContent, env.$("st-cal-status").textContent];
  try {
    await settle();
    await env.nav("settings").click();
    await env.$("st-recal").click();
    const run = env.$("cal-start").click();
    await settle(20);
    await calSteps(env);
    await settle(20);
    assert.deepEqual(both(), ["Uploading calibration…", "Uploading calibration…"]);
    for (const button of ["st-recal", "cal-open"]) {
      await closePopup(env);
      await env.$(button).click();
      assert.equal(env.$("cal-dialog").open, true, button);
      assert.deepEqual(both(), ["Uploading calibration…", "Uploading calibration…"], button);
      assert.equal(env.$("cal-start").disabled, true, button);
    }
    upload.resolve({ status: 200, body: { keep_features: false, status: "complete" } });
    await run;
    assert.match(env.$("cal-status").textContent, /^Calibration saved/);
    assert.equal(env.$("st-cal-status").textContent, env.$("cal-status").textContent);
    assert.equal(env.$("cal-start").disabled, false);
    await closePopup(env);
    await env.$("st-recal").click();                                // the run is over: a fresh popup, as before
    assert.deepEqual(both(), ["", ""]);
  } finally { env.cleanup(); }
});

test("Settings: a second press of either Delete while its DELETE is out sends nothing, and the first answer's status stays", async () => {
  const saved = { revision: 1, profile: { job_description: "JD", resume_text: "CV" }, coaching_memory: null };
  const sent = { sessions: 0, memory: 0 };
  const slowHistory = deferred(), slowMemory = deferred();
  const env = await loadApp({ route: (req) => {
    if (req.path === "/sessions" && req.method === "DELETE") { sent.sessions++; return sent.sessions === 1 ? slowHistory.promise : { status: 200, body: { deleted: 0 } }; }
    if (req.path === "/learner/memory" && req.method === "DELETE") { sent.memory++; return sent.memory === 1 ? slowMemory.promise : { status: 404, body: { detail: "none" } }; }
    if (req.path === "/learner/memory") return { status: 200, body: saved };
  } });
  try {
    await settle();
    await env.nav("settings").click(); await settle();
    const forgetting = env.$("forget").click();
    assert.equal(env.$("forget").disabled, true);
    await env.$("forget").click();                                  // the page ignores it even if it fires
    assert.equal(sent.sessions, 1);
    slowHistory.resolve({ status: 200, body: { deleted: 2 } });
    await forgetting; await settle();
    assert.equal(env.$("forget").disabled, false);
    assert.match(env.$("forget-status").textContent, /^Deleted 2/);

    const deleting = env.$("mem-delete").click();
    assert.equal(env.$("mem-delete").disabled, true);
    await env.$("mem-delete").click();
    assert.equal(sent.memory, 1);
    slowMemory.resolve({ status: 204 });
    await deleting; await settle();
    assert.equal(env.$("mem-delete").disabled, false);
    assert.equal(env.$("mem-delete-status").textContent, "Deleted.");
  } finally { env.cleanup(); }
});

test("Settings: a delete status ('Deleted.', 'Couldn't delete') goes once a later read finds a practice memory; 'Deleting…' stays until it answers", async () => {
  const saved = { revision: 1, profile: { job_description: "JD", resume_text: "CV" }, coaching_memory: null };
  let mem = { status: 200, body: saved }, del = () => { mem = { status: 204 }; return { status: 204 }; };
  const env = await loadApp({ route: (req) => {
    if (req.path === "/learner/memory" && req.method === "DELETE") return del();
    if (req.path === "/learner/memory") return mem;
    if (req.path === "/practice-rounds") { mem = { status: 200, body: { ...saved, revision: 2 } }; return ROUND; }
  } });
  const reopen = async () => { await env.nav("practice").click(); await env.nav("settings").click(); await settle(); };
  try {
    await settle();
    await env.nav("settings").click(); await settle();
    await env.$("mem-delete").click();
    assert.equal(env.$("mem-delete-status").textContent, "Deleted.");
    await env.nav("practice").click();
    env.$("jd").value = "JD"; env.$("cv").value = "CV";
    await env.$("q-go").click(); await settle();                    // a new round saves the résumé again
    await env.nav("settings").click(); await settle();
    assert.match(env.$("mem-status").textContent, /^Saved: your résumé/);
    assert.equal(env.$("mem-delete").hidden, false);
    assert.equal(env.$("mem-delete-status").textContent, "");
    del = () => ({ status: 500, body: { detail: "Storage is down." } });
    await env.$("mem-delete").click();
    assert.equal(env.$("mem-delete-status").textContent, "Couldn't delete: Storage is down.");
    await reopen();
    assert.equal(env.$("mem-delete-status").textContent, "");
    const slow = deferred();
    del = () => slow.promise;
    const deleting = env.$("mem-delete").click();
    assert.equal(env.$("mem-delete-status").textContent, "Deleting…");
    await reopen();                                                 // a read that finds it while the DELETE is out
    assert.equal(env.$("mem-delete-status").textContent, "Deleting…");
    slow.resolve({ status: 204 });
    await deleting;
    assert.equal(env.$("mem-delete-status").textContent, "Deleted.");
    assert.match(env.$("mem-status").textContent, /^Nothing saved/);
  } finally { env.cleanup(); }
});

test("live hints that couldn't run: their notice stays through the recording and after it", async () => {
  const env = await loadApp({ camera: true, storage: { grc_think: "0" } });
  const make = document.createElement;
  document.createElement = (tag) => { const e = make(tag); if (tag === "canvas") e.getContext = () => ({}); return e; };
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("cam-on").click();
    for (let i = 0; i < 100 && env.$("gaze-summary").hidden; i++) await settle(5);   // the model can't load in Node
    const off = liveHintsOffText("load");
    assert.equal(env.$("gaze-summary").textContent, off);
    await env.$("rec-start").click();
    env.advance(4000); await settle(250);
    assert.equal(env.recorders.at(-1).state, "recording");
    assert.equal(env.$("gaze-summary").hidden, false);
    assert.equal(env.$("gaze-summary").textContent, off);
    await env.$("rec-stop").click();
    await settle();
    assert.equal(env.$("gaze-summary").hidden, false);
    assert.equal(env.$("gaze-summary").textContent, off);
  } finally { document.createElement = make; env.cleanup(); }
});

/* ---------- round-12 audit: a failed Delete's reason, live hints turned back on during a take ---------- */

test("Settings: a failed Delete's reason stays when a memory read sent before the Delete answers after it", async () => {
  const saved = { revision: 1, profile: { job_description: "JD", resume_text: "CV" }, coaching_memory: null };
  const slow = deferred();
  let reads = 0;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/learner/memory" && req.method === "DELETE") return { status: 500, body: { detail: "Storage is down." } };
    if (req.path === "/learner/memory") return ++reads === 1 ? { status: 200, body: saved } : slow.promise;
  } });
  try {
    await settle();
    await env.nav("settings").click(); await settle();             // this read is slow; Delete shows from start-up's
    await env.$("mem-delete").click();
    assert.equal(env.$("mem-delete-status").textContent, "Couldn't delete: Storage is down.");
    slow.resolve({ status: 200, body: saved });                     // the read sent before the Delete answers now
    await settle();
    assert.match(env.$("mem-status").textContent, /^Saved: your résumé/);
    assert.equal(env.$("mem-delete-status").textContent, "Couldn't delete: Storage is down.");
    await env.nav("practice").click(); await env.nav("settings").click(); await settle();
    assert.equal(env.$("mem-delete-status").textContent, "");      // a read sent after it answered: the reason goes
  } finally { env.cleanup(); }
});

// A Face Landmarker result for a frame of tests/fixtures/gaze_frames.json (live-gaze.js reads the matrix column-major).
const GAZE = JSON.parse(readFileSync(new URL("./fixtures/gaze_frames.json", import.meta.url)));
const faceFrame = (name) => {
  const f = GAZE.frames.find((x) => x.name === name);
  return { faceLandmarks: [f.landmarks.map(([x, y]) => ({ x, y }))],
    facialTransformationMatrixes: [{ data: [0, 1, 2, 3].flatMap((j) => [0, 1, 2, 3].map((i) => f.matrix_rows[i][j])) }] };
};

test("live hints turned off and on during a take: no 'Live estimate', which would cover only the end of the take", async () => {
  const ON = faceFrame("straight at the camera"), AWAY = faceFrame("eyes look left");
  let look = ON;
  const env = await loadApp({ camera: true, storage: { grc_think: "0" }, face: () => look });
  const frames = async (n) => { for (let i = 0; i < n; i++) env.fire(100); await settle(); };
  const take = async () => {
    await env.$("cam-on").click(); await settle();
    await env.$("rec-start").click();
    env.advance(4000); await settle(250);
    assert.equal(env.recorders.at(-1).state, "recording");
  };
  const tick = (on) => { env.$("gaze-live").checked = on; return env.$("gaze-live").dispatch("change"); };
  try {
    await settle();
    await env.$("q-skip").click();
    await take();                                                   // hints on all through: the estimate shows
    await frames(5);
    await env.$("rec-stop").click(); await settle();
    assert.equal(env.$("gaze-summary").hidden, false);
    assert.match(env.$("gaze-summary").textContent, /^Live estimate: you looked at the camera about 100%/);
    await take();
    look = AWAY; await frames(5);
    await tick(false); await tick(true); await settle();            // back on: they see only the rest of the take
    look = ON; await frames(5);
    await env.$("rec-stop").click(); await settle();
    assert.equal(env.$("gaze-summary").hidden, true);
  } finally { env.cleanup(); }
});

/* ---------- round-14 audit: a round re-sent after Delete, company retries, storage blocked, a stale take ---------- */

const MEMORY_DELETED_409 = { status: 409, body: { detail: "Practice memory was deleted while this request was running; start again" } };
const STALE_409 = { status: 409, body: { detail: "Supply the latest memory revision before editing the profile" } };

test("'Start a practice round' answered 409 because Delete answered meanwhile: not sent again, nothing saved, no fallback", async () => {
  const saved = { revision: 3, profile: { job_description: "JD", resume_text: "CV" }, coaching_memory: null };
  const first = deferred(), posts = [];
  let deleted = false;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/learner/memory" && req.method === "GET") return deleted ? { status: 204 } : { status: 200, body: saved };
    if (req.path === "/learner/memory" && req.method === "DELETE") { deleted = true; return { status: 204 }; }
    if (req.path === "/practice-rounds") { posts.push(JSON.parse(req.body)); return posts.length === 1 ? first.promise : ROUND; }
  } });
  try {
    await settle();
    const started = env.$("q-go").click();                         // selection takes about a minute
    await settle();
    await env.nav("settings").click(); await settle();
    await env.$("mem-delete").click();
    assert.equal(env.$("mem-delete-status").textContent, "Deleted.");
    first.resolve(MEMORY_DELETED_409);                              // its save met the deleted memory
    await started; await settle();
    assert.equal(posts.length, 1, "the round isn't sent again after the user deleted the memory");
    assert.equal(env.paths().includes("/questions"), false, "nor do the résumé and JD go to /questions");
    assert.equal(env.$("q-err").hidden, false);
    assert.equal(env.$("q-err").textContent, ROUND_MEMORY_DELETED_TEXT);
    assert.equal(env.$("round-panel").hidden, true);
    assert.equal(env.$("mem-delete-status").textContent, "Deleted.");
  } finally { env.cleanup(); }
});

test("'Start a practice round' answered 409 'deleted while this request was running' (another tab deleted): not sent again", async () => {
  const posts = [];
  const env = await loadApp({ route: (req) => {
    if (req.path === "/practice-rounds") { posts.push(JSON.parse(req.body)); return posts.length === 1 ? MEMORY_DELETED_409 : ROUND; }
  } });
  try {
    await settle();
    env.$("jd").value = "JD"; env.$("cv").value = "CV";
    await env.$("q-go").click(); await settle();
    assert.equal(posts.length, 1);
    assert.equal(env.paths().includes("/questions"), false);
    assert.equal(env.$("q-err").textContent, ROUND_MEMORY_DELETED_TEXT);
    assert.equal(env.storage.has("grc_round"), false);                // no round was started
  } finally { env.cleanup(); }
});

test("'Start a practice round': a stale revision (409) re-reads the memory and goes once more, but not after a Delete sent meanwhile", async () => {
  const saved = { revision: 3, profile: { job_description: "JD", resume_text: "CV" }, coaching_memory: null };
  // 1. a plain stale revision: re-read, then the round goes again with the new revision
  let posts = [], reads = 0;
  let env = await loadApp({ route: (req) => {
    if (req.path === "/learner/memory" && req.method === "GET") return { status: 200, body: { ...saved, revision: 3 + reads++ } };
    if (req.path === "/practice-rounds") { posts.push(JSON.parse(req.body)); return posts.length === 1 ? STALE_409 : ROUND; }
  } });
  try {
    await settle();
    await env.$("q-go").click(); await settle();
    assert.deepEqual(posts.map((p) => p.revision), [3, 4]);
    assert.equal(env.$("round-panel").hidden, false);
  } finally { env.cleanup(); }
  // 2. Delete sent while that re-read is out: the retry would save the deleted résumé and JD again
  const reread = deferred();
  let deleted = false;
  posts = []; reads = 0;
  env = await loadApp({ route: (req) => {
    if (req.path === "/learner/memory" && req.method === "GET") {
      if (deleted) return { status: 204 };
      return ++reads === 1 ? { status: 200, body: saved } : reread.promise;
    }
    if (req.path === "/learner/memory" && req.method === "DELETE") { deleted = true; return { status: 204 }; }
    if (req.path === "/practice-rounds") { posts.push(JSON.parse(req.body)); return posts.length === 1 ? STALE_409 : ROUND; }
  } });
  try {
    await settle();
    const started = env.$("q-go").click();
    await settle();                                                 // 409, and the re-read is out
    await env.nav("settings").click(); await settle();
    await env.$("mem-delete").click();
    reread.resolve({ status: 200, body: saved });                   // sent before the Delete answered
    await started; await settle();
    assert.equal(posts.length, 1);
    assert.equal(env.$("q-err").textContent, ROUND_MEMORY_DELETED_TEXT);
    assert.equal(env.$("round-panel").hidden, true);
  } finally { env.cleanup(); }
});

test("'Retry this question' on a company practice answer is graded with the same company", async () => {
  const company = { ...RESULT, question: { question_id: "amz_1", question_text: "Tell me about a time you disagreed." },
    evaluation: { ...RESULT.evaluation, company_context: { company: "amazon", competency: "Have Backbone", guidance: "…" } } };
  const env = await loadApp({ route: (req) => { if (req.path === "/analyze") return { status: 200, body: company }; } });
  try {
    await settle();
    await analyzeVideo(env);
    await env.$("re-retry").click();
    assert.equal(env.$("retry-q").textContent, "Tell me about a time you disagreed.");
    await env.chooseFile(); await settle();
    await env.$("go").click(); await settle(20);
    const retried = env.calls.filter((c) => c.path === "/analyze").at(-1).body;
    assert.equal(retried.get("question_id"), "amz_1");
    assert.equal(retried.get("company_specific"), "true");
    assert.equal(retried.get("company"), "amazon");
    assert.ok(retried.get("parent_session_id"));
  } finally { env.cleanup(); }
});

// Cookies off for the site also makes localStorage throw.
const blockStorage = () => Object.defineProperty(globalThis, "localStorage", { configurable: true,
  get() { throw new DOMException("Access is denied for this document.", "SecurityError"); } });

test("storage blocked: 'Think time: None' gives no think time, only the 3-2-1", async () => {
  const env = await loadApp({ cookieEnabled: false, camera: true, face: () => null });
  try {
    blockStorage();
    await settle();
    await env.$("q-skip").click();
    env.$("think-opt").value = "0";
    await env.$("think-opt").dispatch("change");
    await env.$("cam-on").click();
    await env.$("rec-start").click();
    assert.equal(env.$("prep-label").textContent, "Recording in");
  } finally { await env.$("tab-upload").click(); env.cleanup(); }   // the camera off stops the hints' frame loop
});

test("storage blocked: live hints turned off stay off when the camera starts again", async () => {
  const env = await loadApp({ cookieEnabled: false, camera: true, face: () => null });
  try {
    blockStorage();
    await settle();
    await env.$("q-skip").click();
    await env.$("cam-on").click();
    assert.equal(env.$("gaze-chip").hidden, false);
    env.$("gaze-live").checked = false;
    await env.$("gaze-live").dispatch("change");
    assert.equal(env.$("gaze-chip").hidden, true);
    await env.$("tab-upload").click();                              // the camera goes off …
    await env.$("tab-record").click();
    await env.$("cam-on").click();                                  // … and on again
    await settle();
    assert.equal(env.$("gaze-chip").hidden, true);
    assert.equal(env.$("gaze-ring").hidden, true);
  } finally { await env.$("tab-upload").click(); env.cleanup(); }
});

test("a video chosen on the Upload tab after a recording: the Record tab no longer shows the old take, its 'Live estimate' or 'Record again'", async () => {
  const env = await loadApp({ camera: true, storage: { grc_think: "0" }, face: () => faceFrame("straight at the camera"),
    route: (req) => { if (req.path === "/analyze") return { status: 200, body: RESULT }; } });
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("cam-on").click(); await settle();                  // live hints on: the take gets a "Live estimate"
    await startRecording(env);
    for (let i = 0; i < 5; i++) { env.fire(100); await settle(); }
    await env.$("rec-stop").click(); await settle();
    assert.equal(env.$("playback").hidden, false);
    assert.equal(env.$("rec-redo").hidden, false);
    assert.equal(env.$("gaze-summary").hidden, false);
    assert.match(env.$("gaze-summary").textContent, /^Live estimate/);
    await env.$("tab-upload").click();
    await env.chooseFile("interview.mp4"); await settle();
    await env.$("tab-record").click();
    assert.equal(env.$("playback").hidden, true);
    assert.equal(env.$("playback").src, "");
    assert.equal(env.$("rec-redo").hidden, true);
    assert.equal(env.$("gaze-summary").hidden, true);              // it measured the take, not the video
    assert.equal(env.$("cam-empty").hidden, false);
    assert.match(env.$("file-hint").textContent, /^interview\.mp4/);
    await env.$("go").click(); await settle(20);
    assert.equal(env.calls.find((c) => c.path === "/analyze").body.get("video").name, "interview.mp4");
  } finally { env.cleanup(); }
});

test("the same video chosen again after a recording replaced it is the answer again (the file input is cleared after each pick)", async () => {
  const env = await loadApp({ ...RECORDING, route: (req) => { if (req.path === "/analyze") return { status: 200, body: RESULT }; } });
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("tab-upload").click();
    await env.chooseFile("interview.mp4"); await settle();
    assert.match(env.$("file-hint").textContent, /^interview\.mp4/);
    await env.$("tab-record").click();
    await startRecording(env);
    await env.$("rec-stop").click(); await settle();
    assert.match(env.$("file-hint").textContent, /^Recorded answer/);
    await env.$("tab-upload").click();
    await env.chooseFile("interview.mp4"); await settle();             // the same file as before the take
    assert.match(env.$("file-hint").textContent, /^interview\.mp4/);
    assert.equal(env.$("playback").hidden, true);
    await env.$("go").click(); await settle(20);
    assert.equal(env.calls.find((c) => c.path === "/analyze").body.get("video").name, "interview.mp4");
  } finally { env.cleanup(); }
});

test("a new round that arrives while a drill answer is analyzed drops the old round's pick: the next answer isn't filed under the old round", async () => {
  const second = deferred(), drill = deferred();
  let n = 0;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/practice-rounds") {
      return ++n === 1 ? { status: 200, body: { practice_id: "p1", questions: [{ question_id: "q1", question_text: "Q1" },
        { question_id: "q2", question_text: "Q2" }], progress: {} } } : second.promise;
    }
    if (req.path === "/analyze") return req.body.has("practice_id") ? { status: 200, body: RESULT } : drill.promise;
  } });
  try {
    await settle();
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();                                    // round p1
    await env.$("re-round-next").click();                           // its first question, on Record
    await env.$("record-back").click();                             // back Home, nothing recorded
    const asked = env.$("q-go").click();                            // a second round, answered late
    await env.nav("drills").click();                                // meanwhile, a drill answer is analyzed
    await env.$("dr-start").click();
    await env.chooseFile(); await settle();
    await env.$("go").click(); await settle();
    second.resolve({ status: 200, body: { practice_id: "p2", questions: [{ question_id: "b1", question_text: "B1" }], progress: {} } });
    await asked;
    drill.resolve({ status: 200, body: RESULT });
    await settle(10);
    assert.equal(env.$("view-results").hidden, false);
    await env.nav("practice").click();
    assert.equal(env.$("q-continue").hidden, true);                 // p1's question went with the new round
    await env.$("re-round-next").click();
    assert.equal(env.$("q-chosen-label").textContent, "Practice round · question 1 of 1");
    assert.equal(env.$("q-chosen-text").textContent, "B1");
  } finally { env.cleanup(); }
});

// A round of two (or three) questions restored from localStorage; GET /practice-rounds/p1 may list `answered`.
const TWO_QS = [{ question_id: "q1", question_text: "Q1" }, { question_id: "q2", question_text: "Q2" }];
const roundGet = (questions, answered) => ({ status: 200, body: { practice_id: "p1", questions, progress: {}, followup: null,
  ...(answered ? { answered } : {}) } });
const roundChips = (env) => env.$("round-list").children.map((li) => li.children.at(-1).textContent);

test("start-up: the saved round takes the server's record of its answers (its score wins); an older api-service's reply keeps this browser's", async () => {
  const qs = [...TWO_QS, { question_id: "q3", question_text: "Q3" }];
  const local = { q1: { session_id: "pA_2", mean: 4 }, q2: { session_id: "pA_3", mean: 3 } };
  const server = { q1: { session_id: "pA_1", mean: 2 }, q3: { session_id: "pA_4", mean: null } };
  for (const [how, answered, count, chips] of [["server lists q1 and q3", server, "3 of 3 answered", ["2.0 / 5", "3.0 / 5", "answered"]],
    ["older api-service, no `answered`", undefined, "2 of 3 answered", ["4.0 / 5", "3.0 / 5", "Answer"]]]) {
    const env = await loadApp({ storage: { grc_round: JSON.stringify({ practice_id: "p1", answered: local }) },
      route: (req) => { if (req.path === "/practice-rounds/p1") return roundGet(qs, answered); } });
    try {
      await settle();
      assert.equal(env.$("round-count").textContent, count, how);
      assert.deepEqual(roundChips(env), chips, how);
      assert.deepEqual(JSON.parse(env.storage.get("grc_round")).answered, { ...local, ...answered }, how);   // kept for a reload
    } finally { env.cleanup(); }
  }
});

test("a round answer the page stopped waiting for (Cancel once sent, a 504): the round is read again at once and when Home is shown, and the server's score stays", async () => {
  const firsts = [["Cancel once sent", (req) => { req.bodySent(); return deferred().promise; }], ["504", () => ({ status: 504 })]];
  for (const [how, first] of firsts) {
    let answered = {}, reads = 0, answers = 0;
    const env = await loadApp({ storage: { grc_round: JSON.stringify({ practice_id: "p1", answered: {} }) }, route: (req) => {
      if (req.path === "/practice-rounds/p1") { reads++; return roundGet(TWO_QS, answered); }
      if (req.path === "/analyze") {
        return ++answers === 1 ? first(req) : { status: 200, body: { ...RESULT, session_id: "pA_2",
          question: { question_id: "q1", question_text: "Q1" }, practice: { practice_id: "p1", memory_updated: true } } };
      }
    } });
    try {
      await settle();
      assert.equal(env.$("round-count").textContent, "0 of 2 answered", how);
      await env.$("round-list").children[0].children.at(-1).click();   // Q1, on Record
      await env.chooseFile(); await settle();
      await env.$("go").click(); await settle(10);
      if (how.startsWith("Cancel")) { await env.$("cancel").click(); await settle(); }
      assert.equal(env.$("view-record").hidden, false, how);
      assert.equal(reads, 2, how);                                     // at start-up, and once right away
      answered = { q1: { session_id: "pA_1", mean: 2 } };             // the server finished it later: q1's baseline
      await env.nav("practice").click(); await settle();
      assert.equal(reads, 3, how);                                     // read again on Home
      assert.equal(env.$("round-count").textContent, "1 of 2 answered", how);
      assert.deepEqual(roundChips(env), ["2.0 / 5", "Answer"], how);
      assert.deepEqual(JSON.parse(env.storage.get("grc_round")).answered, answered, how);
      // another take of Q1 (still picked) is only a retry to the server: the round keeps the first answer's score
      await env.$("q-continue-go").click();
      await env.chooseFile("again.webm"); await settle();
      await env.$("go").click(); await settle(20);
      assert.equal(env.$("view-results").hidden, false, how);
      assert.deepEqual(roundChips(env), ["2.0 / 5", "Answer"], how);
    } finally { env.cleanup(); }
  }
});

test("a round read when Home is shown, answered after the round changed (a new round, memory deleted), changes nothing", async () => {
  for (const change of ["a new round", "memory deleted"]) {
    const late = deferred();
    let reads = 0;
    const env = await loadApp({ storage: { grc_round: JSON.stringify({ practice_id: "p1", answered: {} }) }, route: (req) => {
      if (req.path === "/practice-rounds/p1") return ++reads === 1 ? roundGet(TWO_QS) : late.promise;
      if (req.path === "/practice-rounds") return { status: 200, body: { practice_id: "p2", questions: [{ question_id: "n1", question_text: "NEW Q" }], progress: {} } };
      if (req.path === "/learner/memory" && req.method === "DELETE") return { status: 200, body: { deleted: true } };
    } });
    try {
      await settle();
      await env.nav("settings").click();
      await env.nav("practice").click();                            // back on Home: the round is read again
      assert.equal(reads, 2, change);
      if (change === "a new round") {
        env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
        await env.$("q-go").click();
      } else { await env.nav("settings").click(); await env.$("mem-delete").click(); await env.nav("practice").click(); }
      late.resolve(roundGet(TWO_QS, { q1: { session_id: "pA_1", mean: 2 }, n1: { session_id: "pB_1", mean: 2 } }));
      await settle();
      const saved = env.storage.has("grc_round") ? JSON.parse(env.storage.get("grc_round")) : null;
      if (change === "a new round") {
        assert.equal(env.$("round-count").textContent, "0 of 1 answered", change);
        assert.deepEqual(saved, { practice_id: "p2", answered: {} }, change);
      } else {
        assert.equal(env.$("round-panel").hidden, true, change);
        assert.equal(saved, null, change);
      }
    } finally { env.cleanup(); }
  }
});

test("a round answer whose result counts more of the round than the page does (an earlier answer sent, then Cancel): the round is read again, so Results doesn't offer that question", async () => {
  let answered = {}, reads = 0, answers = 0;
  const env = await loadApp({ storage: { grc_round: JSON.stringify({ practice_id: "p1", answered: {} }) }, route: (req) => {
    if (req.path === "/practice-rounds/p1") { reads++; return roundGet(TWO_QS, answered); }
    if (req.path === "/analyze") {
      if (++answers === 1) { req.bodySent(); return deferred().promise; }    // Q1: sent whole, then Cancel
      answered = { q1: { session_id: "pA_1", mean: 2 }, q2: { session_id: "pA_2", mean: 4 } };   // the server finished Q1 meanwhile
      return { status: 200, body: { ...RESULT, session_id: "pA_2", question: { question_id: "q2", question_text: "Q2" },
        practice: { practice_id: "p1", memory_updated: true, progress: { answered: 2, total: 2 } } } };
    }
  } });
  try {
    await settle();
    await env.$("round-list").children[0].children.at(-1).click();   // Q1
    await env.chooseFile(); await settle();
    await env.$("go").click(); await settle(10);
    await env.$("cancel").click(); await settle();
    await env.nav("practice").click(); await settle();               // read again: the server hasn't counted Q1 yet
    assert.equal(env.$("round-count").textContent, "0 of 2 answered");
    const before = reads;
    await env.$("round-list").children[1].children.at(-1).click();   // Q2
    await env.chooseFile("q2.webm"); await settle();
    await env.$("go").click(); await settle(30);
    assert.equal(env.$("view-results").hidden, false);
    assert.equal(reads, before + 1, "read again once, for Q2's result");
    assert.equal(env.$("re-round-count").textContent, "2 of 2");
    assert.equal(env.$("re-round-text").textContent, "All questions answered. Get your follow-up question.");
    assert.equal(env.$("round-count").textContent, "2 of 2 answered");
    assert.deepEqual(roundChips(env), ["2.0 / 5", "4.0 / 5"]);
  } finally { env.cleanup(); }
});

// api-service's 429s for analyses already running (main.py `running`): per browser, or the whole instance. The page
// tries the instance-busy one again by itself where it starts an analysis or a calibration (round-23 tests below).
const RUNNING = { status: 429, body: { detail: "This browser already has 2 answers being analyzed. Wait for one to finish, then try again." } };
const SERVER_BUSY = { status: 429, body: { detail: "The server is busy analyzing other answers. Try again in a few minutes." } };

test("/analyze busy (429, analyses already running): the server's message with 'Try the upload again', which sends the video anew", async () => {
  for (const [how, size, busy] of [["multipart", 2048, RUNNING], ["direct upload", BIG, SERVER_BUSY]]) {
    let refuse = true;
    const env = await loadApp({ route: (req) => {
      if (req.path === "/uploads" && size === BIG) return TICKET;
      if (req.path === "https://storage.example/put") return { status: 200 };
      if (req.path === "/analyze") return refuse ? busy : { status: 200, body: RESULT };
    } });
    try {
      await settle();
      await analyzeVideo(env, size);
      assert.equal(env.$("err-text").textContent, busy.body.detail, how);
      assert.equal(env.$("err-actions").hidden, false, how);
      refuse = false;
      await env.$("err-retry").click(); await settle(20);
      assert.equal(env.$("view-results").hidden, false, how);
      assert.equal(env.paths().filter((p) => p === "/analyze").length, 2, how);
      if (size === BIG) assert.equal(env.paths().filter((p) => p === "/uploads").length, 2, how);   // a new upload
    } finally { env.cleanup(); }
  }
});

test("calibration busy (429, analyses already running): the server's message in the popup and Settings, and Start runs it again", async () => {
  let refuse = true;
  const env = await loadApp({ ...CAMERA, route: (req) => {
    if (/\/consent$/.test(req.path)) return CAL_CONSENT;
    if (/\/calibration$/.test(req.path)) return refuse ? RUNNING : { status: 200, body: { keep_features: false, status: "complete" } };
  } });
  try {
    await settle();
    await env.$("cal-open").click();
    const run = env.$("cal-start").click();
    await settle(20);
    await calSteps(env);
    await run;
    assert.equal(env.$("cal-status").textContent, "Upload failed: " + RUNNING.body.detail);
    assert.equal(env.$("st-cal-status").textContent, env.$("cal-status").textContent);
    assert.equal(env.$("cal-start").disabled, false);
    refuse = false;
    const again = env.$("cal-start").click();
    await settle(20);
    await calSteps(env);
    await again;
    assert.match(env.$("cal-status").textContent, /^Calibration saved/);
  } finally { env.cleanup(); }
});

/* ---------- a saved round that couldn't be read, Home's edited fields, a calibration clip kept for "Upload again" ---------- */
test("start-up: a saved round whose read fails (no answer, 5xx, 429) is kept, and read again from Home's 'Try again' or when Home is shown", async () => {
  const fails = [["no answer", () => Promise.reject(new Error("unreachable"))], ["503", () => ({ status: 503 })],
    ["500", () => ({ status: 500, body: { detail: "Internal Server Error" } })], ["429", () => ({ status: 429, body: { detail: "Rate exceeded." } })]];
  for (const [how, fail] of fails) {
    for (const via of ["Try again", "Home shown"]) {
      const what = how + ", " + via;
      let reads = 0;
      const env = await loadApp({ storage: { grc_round: JSON.stringify({ practice_id: "p1", answered: {} }) }, route: (req) => {
        if (req.path === "/practice-rounds/p1") return ++reads === 1 ? fail() : roundGet(TWO_QS, { q1: { session_id: "pA_1", mean: 2 } });
      } });
      try {
        await settle();
        assert.equal(reads, 1, what);
        assert.equal(env.$("round-panel").hidden, true, what);
        assert.equal(env.$("round-unread").hidden, false, what);                       // Home says so
        assert.equal(JSON.parse(env.storage.get("grc_round")).practice_id, "p1", what);  // and keeps it
        if (via === "Try again") await env.$("round-unread-retry").click();
        else { await env.nav("settings").click(); await env.nav("practice").click(); }
        await settle();
        assert.equal(reads, 2, what);
        assert.equal(env.$("round-panel").hidden, false, what);
        assert.equal(env.$("round-count").textContent, "1 of 2 answered", what);
        assert.equal(env.$("round-unread").hidden, true, what);
      } finally { env.cleanup(); }
    }
  }
});

test("start-up: a saved round answered 401/404 (gone) is dropped at once, with no 'Try again', and not read again on Home", async () => {
  for (const status of [401, 404]) {
    let reads = 0;
    const env = await loadApp({ storage: { grc_round: JSON.stringify({ practice_id: "p1", answered: {} }) }, route: (req) => {
      if (req.path === "/practice-rounds/p1") { reads++; return { status, body: { detail: "Practice round not found" } }; }
    } });
    try {
      await settle();
      assert.equal(env.storage.has("grc_round"), false, String(status));
      assert.equal(env.$("round-unread").hidden, true, String(status));
      await env.nav("settings").click(); await env.nav("practice").click(); await settle();
      assert.equal(reads, 1, String(status));
    } finally { env.cleanup(); }
  }
});

test("a saved round that couldn't be read: one read again at a time; a new round replaces it as it would a shown one, and a late read of the old one changes nothing", async () => {
  const late = deferred();
  let reads = 0;
  const env = await loadApp({ storage: { grc_round: JSON.stringify({ practice_id: "p1", answered: {} }) }, route: (req) => {
    if (req.path === "/practice-rounds/p1") return ++reads === 1 ? { status: 503 } : late.promise;
    if (req.path === "/practice-rounds") return { status: 200, body: { practice_id: "p2", questions: [{ question_id: "n1", question_text: "NEW Q" }], progress: {} } };
  } });
  try {
    await settle();
    const again = env.$("round-unread-retry").click();               // answered late
    await settle();
    assert.equal(env.$("round-unread-retry").disabled, true);
    await env.$("round-unread-retry").click();
    await env.nav("settings").click(); await env.nav("practice").click(); await settle();
    assert.equal(reads, 2);
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();
    assert.equal(env.$("round-unread").hidden, true);
    assert.deepEqual(JSON.parse(env.storage.get("grc_round")), { practice_id: "p2", answered: {} });
    late.resolve(roundGet(TWO_QS));
    await again; await settle();
    assert.equal(env.$("round-count").textContent, "0 of 1 answered");
    assert.deepEqual(JSON.parse(env.storage.get("grc_round")), { practice_id: "p2", answered: {} });
    assert.equal(env.$("round-unread").hidden, true);
  } finally { env.cleanup(); }
});

test("'Delete practice memory' clears Home's job description and résumé only while they still hold the text filled in from the memory", async () => {
  const saved = { revision: 3, profile: { job_description: "OLD JD", resume_text: "OLD CV" }, coaching_memory: null };
  for (const edited of ["jd", "cv", "both"]) {
    const env = await loadApp({ route: (req) => {
      if (req.path === "/learner/memory" && req.method === "GET") return { status: 200, body: saved };
      if (req.path === "/learner/memory" && req.method === "DELETE") return { status: 204 };
    } });
    try {
      await settle();
      assert.equal(env.$("jd").value, "OLD JD", edited);
      assert.equal(env.$("q-saved").hidden, false, edited);
      if (edited !== "cv") env.$("jd").value = "NEW JD pasted";           // typed on Home, never sent
      if (edited !== "jd") env.$("cv").value = "NEW CV pasted";
      await env.nav("settings").click(); await settle();
      await env.$("mem-delete").click();
      assert.equal(env.$("mem-delete-status").textContent, "Deleted.", edited);
      assert.equal(env.$("jd").value, edited === "cv" ? "" : "NEW JD pasted", edited);
      assert.equal(env.$("cv").value, edited === "jd" ? "" : "NEW CV pasted", edited);
      assert.equal(env.$("q-saved").hidden, true, edited);
    } finally { env.cleanup(); }
  }
});

test("calibration: an upload refused as busy (429), failed (5xx) or not answered keeps the clip: 'Upload again' sends the same clip and step times, with no new task", async () => {
  const firsts = [["429", () => RUNNING], ["503", () => ({ status: 503 })], ["no answer", () => Promise.reject(new Error("unreachable"))]];
  for (const [how, first] of firsts) {
    const sent = [];
    const env = await loadApp({ ...CAMERA, route: (req) => {
      if (/\/consent$/.test(req.path)) return CAL_CONSENT;
      if (/\/calibration$/.test(req.path)) {
        sent.push({ path: req.path, task: req.body.get("gaze_task"), video: req.body.get("video") });
        return sent.length === 1 ? first() : { status: 200, body: { keep_features: false, status: "complete" } };
      }
    } });
    try {
      await settle();
      await env.$("cal-open").click();
      const run = env.$("cal-start").click();
      await settle(20);
      await calSteps(env);
      await run;
      assert.match(env.$("cal-status").textContent, /^Upload failed: /, how);
      assert.equal(env.$("cal-retry").hidden, false, how);
      await env.$("cal-retry").click();
      assert.equal(sent.length, 2, how);
      assert.equal(sent[1].path, sent[0].path, how);                    // the same session
      assert.equal(sent[1].task, sent[0].task, how);                    // the same step times
      assert.deepEqual(new Uint8Array(await sent[1].video.arrayBuffer()), new Uint8Array(await sent[0].video.arrayBuffer()), how);
      assert.equal(env.recorders.length, 1, how);                       // no new task
      assert.equal(env.paths().filter((p) => /\/consent$/.test(p)).length, 1, how);
      assert.match(env.$("cal-status").textContent, /^Calibration saved/, how);
      assert.equal(env.$("st-cal-status").textContent, env.$("cal-status").textContent, how);
      assert.equal(env.$("cal-retry").hidden, true, how);
    } finally { env.cleanup(); }
  }
});

test("calibration: a clip kept for 'Upload again' goes when the popup is closed or a new calibration starts; a refusal sending it again can't fix (403, 422) keeps none", async () => {
  for (const how of ["popup closed", "new calibration", "422", "403", "closed during the upload"]) {
    let uploads = 0;
    const held = deferred();
    const refusal = how === "422" ? { status: 422, body: { detail: "gaze_task must be JSON" } }
      : how === "403" ? { status: 403, body: { detail: "Calibration needs cookies." } } : RUNNING;
    const env = await loadApp({ ...CAMERA, route: (req) => {
      if (/\/consent$/.test(req.path)) return CAL_CONSENT;
      if (/\/calibration$/.test(req.path)) {
        if (++uploads > 1) return { status: 200, body: { keep_features: false, status: "complete" } };
        return how === "closed during the upload" ? held.promise.then(() => refusal) : refusal;
      }
    } });
    try {
      await settle();
      await env.$("cal-open").click();
      const run = env.$("cal-start").click();
      await settle(20);
      await calSteps(env);
      if (how === "closed during the upload") { await settle(20); await closePopup(env); held.resolve(); }
      await run;
      assert.match(env.$("st-cal-status").textContent, /^(Upload failed: )?\S/, how);
      if (how === "popup closed") {
        assert.equal(env.$("cal-retry").hidden, false, how);
        await closePopup(env);
        assert.equal(env.$("cal-retry").hidden, true, how);
        await env.$("cal-open").click();
        assert.equal(env.$("cal-retry").hidden, true, how);
      } else if (how === "new calibration") {
        const again = env.$("cal-start").click();
        assert.equal(env.$("cal-retry").hidden, true, how);
        await settle(20);
        assert.equal(env.recorders.length, 2, how);                     // a new task
        await calSteps(env);
        await again;
        assert.match(env.$("cal-status").textContent, /^Calibration saved/, how);
      } else assert.equal(env.$("cal-retry").hidden, true, how);
      if (how !== "new calibration") assert.equal(uploads, 1, how);
    } finally { env.cleanup(); }
  }
});

test("mock mode: 'Start a practice round' answered 503 (rounds aren't available in this demo) falls back to POST /questions", async () => {
  const MOCK_NO_ROUNDS = { status: 503, body: { detail: "Practice rounds aren't available in this demo (mock mode). Choose or type a question instead." } };
  const env = await loadApp({ route: (req) => {
    if (req.path === "/practice-rounds") return MOCK_NO_ROUNDS;
    if (req.path === "/questions") return { status: 200, body: { mock: true, questions: [{ question_id: "s1", question_text: "Sample Q" }] } };
  } });
  try {
    await settle();
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();
    assert.deepEqual(env.paths().filter((p) => ["/practice-rounds", "/questions"].includes(p)), ["/practice-rounds", "/questions"]);
    assert.equal(env.$("q-err").hidden, true);
    assert.equal(env.storage.has("grc_round"), false);              // no round
    const [note, item] = env.$("q-list").children;
    assert.match(note.textContent, /^Mock mode: .*Practice rounds are unavailable right now/);
    assert.equal(item.children[0].textContent, "Sample Q");
  } finally { env.cleanup(); }
});

/* ---------- round-19 audit: the consent box at upload time, a still-measured calibration, a retry's take left behind ---------- */
// A fake api-service for the calibration: consent.json per session (the last POST wins), and an upload that keeps the
// measurements only under the consent held then (main.py may_keep). `uploads` gives each upload's reply in turn.
function calServer(uploads = []) {
  const s = { consents: [], order: [], held: null, keptBy: [] };
  s.route = (req) => {
    if (/\/consent$/.test(req.path)) {
      const b = JSON.parse(req.body);
      s.order.push("consent:" + b.training_consent); s.consents.push(b.training_consent);
      const reply = s.consentReply ? s.consentReply(b) : null;
      if (reply) return reply;
      s.held = b.training_consent;
      return { status: 200, body: { training_consent: b.training_consent, withdraw_code: "c".repeat(64) } };
    }
    if (/\/calibration$/.test(req.path)) {
      s.order.push("calibration"); s.keptBy.push(s.held);
      const next = uploads[s.keptBy.length - 1];
      if (next) return next();
      return { status: 200, body: { keep_features: s.held === true, status: "complete" } };
    }
  };
  return s;
}
const CAL_KEPT = "Calibration saved · measurements kept for training (thank you)";
const CAL_NOT_KEPT = "Calibration saved · nothing kept for training";

test("calibration: the consent box changed after Start (while consent is saved, or the camera awaited) is sent before the clip, and the server keeps by it", async () => {
  const cases = [["unticked while consent is saved", "consent"], ["unticked while the camera is awaited", "camera"],
    ["ticked while the camera is awaited", "camera"], ["unchanged", ""]];
  for (const [how, wait] of cases) {
    const first = !how.startsWith("ticked"), last = how === "unchanged" ? first : !first;
    const s = calServer(), consent = deferred(), prompt = deferred();
    const env = await loadApp({ ...CAMERA, route: (req) => (wait === "consent" && /\/consent$/.test(req.path) && !s.consents.length
      ? consent.promise.then(() => s.route(req)) : s.route(req)) });
    const real = navigator.mediaDevices.getUserMedia;
    if (wait === "camera") navigator.mediaDevices.getUserMedia = (c) => prompt.promise.then(() => real(c));
    try {
      await settle();
      await env.$("cal-open").click();
      env.$("consent").checked = first;
      const run = env.$("cal-start").click();
      await settle();
      if (wait) assert.equal(env.$("cal-status").textContent, wait === "camera" ? "Waiting for the camera…" : "Saving your consent…", how);
      env.$("consent").checked = last;                               // the popup is still open: the user changes their mind
      consent.resolve(); prompt.resolve();
      await settle(20);
      await calSteps(env);
      await run;
      assert.deepEqual(s.order, last === first ? ["consent:" + first, "calibration"]
        : ["consent:" + first, "consent:" + last, "calibration"], how);
      assert.deepEqual(s.keptBy, [last], how);                       // the clip went under the box's choice
      assert.equal(env.$("cal-status").textContent, last ? CAL_KEPT : CAL_NOT_KEPT, how);
      if (last) assert.equal(env.$("cal-code-text").textContent, "c".repeat(64), how);   // a yes shows its withdrawal code
      assert.equal(env.$("consent").disabled, false, how);
    } finally { env.cleanup(); }
  }
});

test("calibration: the consent box changed before 'Upload again' is sent before the clip; held while the clip is out; a refused consent keeps the clip", async () => {
  for (const how of ["unticked", "ticked", "unticked, consent refused as busy"]) {
    const first = how !== "ticked", held = deferred();
    const s = calServer([() => RUNNING, () => held.promise]);
    if (how.includes("refused")) s.consentReply = () => (s.consents.length === 2 ? RUNNING : null);
    const env = await loadApp({ ...CAMERA, route: s.route });
    try {
      await settle();
      await env.$("cal-open").click();
      env.$("consent").checked = first;
      const run = env.$("cal-start").click();
      await settle(20);
      await calSteps(env);
      await run;
      assert.equal(env.$("cal-retry").hidden, false, how);
      assert.equal(env.$("consent").disabled, false, how);           // the choice can still change before "Upload again"
      env.$("consent").checked = !first;
      if (how.includes("refused")) {
        await env.$("cal-retry").click();
        assert.deepEqual(s.order, ["consent:true", "calibration", "consent:false"], how);   // no clip under the old consent
        assert.equal(env.$("cal-status").textContent, "Upload failed: " + RUNNING.body.detail, how);
        assert.equal(env.$("cal-retry").hidden, false, how);         // kept: the next try sends the choice again
      }
      const again = env.$("cal-retry").click();
      await settle(20);
      assert.equal(env.$("cal-status").textContent, "Uploading calibration…", how);
      assert.equal(env.$("consent").disabled, true, how);            // the choice the clip went with, until the reply
      held.resolve({ status: 200, body: { keep_features: s.held === true, status: "complete" } });
      await again;
      const resent = how.includes("refused") ? ["consent:false", "consent:false"] : ["consent:" + !first];
      assert.deepEqual(s.order, ["consent:" + first, "calibration", ...resent, "calibration"], how);
      assert.deepEqual(s.keptBy, [first, !first], how);
      assert.equal(env.$("cal-status").textContent, first ? CAL_NOT_KEPT : CAL_KEPT, how);
      assert.equal(env.$("consent").disabled, false, how);
      assert.equal(env.$("cal-retry").hidden, true, how);
    } finally { env.cleanup(); }
  }
});

test("calibration: 'Upload again' while the first upload is still measured (409) keeps the clip with the server's text; then 'already_measured' shows it saved", async () => {
  const STILL = { status: 409, body: { detail: "This calibration is still being measured. Wait a minute, then upload it again." } };
  const DONE = { status: 200, body: { keep_features: true, completed: true, status: "complete", unavailable: [], already_measured: true } };
  const s = calServer([() => Promise.reject(new Error("unreachable")), () => STILL, () => DONE]);
  const env = await loadApp({ ...CAMERA, route: s.route });
  try {
    await settle();
    await env.$("cal-open").click();
    env.$("consent").checked = true;
    const run = env.$("cal-start").click();
    await settle(20);
    await calSteps(env);
    await run;
    assert.equal(env.$("cal-retry").hidden, false);                 // no answer: the first upload may still be running
    await env.$("cal-retry").click();
    assert.equal(env.$("cal-status").textContent, STILL.body.detail);
    assert.equal(env.$("st-cal-status").textContent, STILL.body.detail);
    assert.equal(env.$("cal-retry").hidden, false);
    await env.$("cal-retry").click();
    assert.equal(env.$("cal-status").textContent, CAL_KEPT);
    assert.equal(env.$("cal-retry").hidden, true);
    assert.deepEqual(s.order, ["consent:true", "calibration", "calibration", "calibration"]);
  } finally { env.cleanup(); }
  // the other 409 (the session belongs to another browser) can't be fixed by sending the clip again
  const t = calServer([() => ({ status: 409, body: { detail: "That session ID is already used by another browser." } })]);
  const env2 = await loadApp({ ...CAMERA, route: t.route });
  try {
    await settle();
    await env2.$("cal-open").click();
    const run = env2.$("cal-start").click();
    await settle(20);
    await calSteps(env2);
    await run;
    assert.equal(env2.$("cal-status").textContent, "Upload failed: That session ID is already used by another browser.");
    assert.equal(env2.$("cal-retry").hidden, true);
  } finally { env2.cleanup(); }
});

test("a take made on the Follow-up page goes when the menu leaves it (Home, Drills, Results' 'Next question'), as its Back does; a Record page take stays", async () => {
  const analyzed = [];
  const graded = (qid) => ({ ...RESULT, session_id: "s-" + qid, question: { question_id: qid, question_text: qid.toUpperCase() },
    practice: { practice_id: "p1", memory_updated: true, progress: {} } });
  for (const via of ["Home", "Drills, then Home's Continue", "Results, then 'Next question'"]) {
    const env = await loadApp({ route: (req) => {
      if (req.path === "/practice-rounds") return { status: 200, body: { practice_id: "p1", questions: TWO_QS, progress: {} } };
      if (req.path === "/practice-rounds/p1") return roundGet(TWO_QS);
      if (req.path === "/analyze") { analyzed.push([via, req.body.get("question_id"), req.body.get("video").name]); return { status: 200, body: graded(req.body.get("question_id")) }; }
    } });
    try {
      await settle();
      env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
      await env.$("q-go").click();
      await env.$("round-list").children[0].children[2].click();        // Q1 of the round, on Record
      await env.chooseFile("q1.webm"); await settle();
      await env.$("go").click(); await settle(20);
      assert.equal(env.$("view-results").hidden, false, via);
      await env.$("re-retry").click();                                  // the Follow-up page, with a take for the retry
      await env.chooseFile("retry-take.webm"); await settle();
      assert.equal(env.$("go").disabled, false, via);
      if (via === "Home") {
        await env.nav("practice").click();
        await env.$("round-list").children[1].children[2].click();      // Q2, on Record
      } else if (via.startsWith("Drills")) {
        await env.nav("drills").click();
        await env.nav("practice").click();
        await env.$("round-list").children[1].children[2].click();
      } else {
        await env.nav("results").click();
        await env.$("re-round-next").click();
      }
      assert.equal(env.$("view-record").hidden, false, via);
      assert.equal(env.$("q-chosen-text").textContent, "Q2", via);
      assert.equal(env.$("go").disabled, true, via);                    // no answer for Q2 yet
      assert.match(env.$("file-hint").textContent, /^No answer yet/, via);
      await env.$("go").click(); await settle(20);
      assert.deepEqual(analyzed.filter((a) => a[0] === via), [[via, "q1", "q1.webm"]], via);
      // a take made on the Record page itself stays through Home and back
      await env.chooseFile("q2.webm"); await settle();
      await env.nav("practice").click();
      await env.$("q-continue-go").click();
      assert.match(env.$("file-hint").textContent, /^q2\.webm/, via);
      assert.equal(env.$("go").disabled, false, via);
    } finally { env.cleanup(); }
  }
});

// The page on screen, and its own "← Back" pressed (Settings, Progress or Drills): the page it goes to.
const onScreen = (env) => ["practice", "record", "retry", "drills", "processing", "results", "progress", "settings"]
  .find((v) => !env.$("view-" + v).hidden);
async function pressBack(env) {
  await env.$(onScreen(env) + "-back").click();
  await settle();
  return onScreen(env);
}

test("Back on Settings or Progress returns to a drill page still open, with its take, prompt and goal; the take goes as the drill's answer", async () => {
  for (const via of ["settings", "progress"]) {
    const env = await loadApp({ route: (req) => {
      if (req.path === "/analyze") return { status: 200, body: { ...RESULT, question: { question_id: "", question_text: "A drill prompt" } } };
    } });
    try {
      await settle();
      await env.nav("drills").click();
      await env.$("dr-start").click();                                  // no result yet
      const prompt = env.$("retry-q").textContent, goal = env.$("retry-goal").textContent;
      await env.chooseFile("drill-take.webm"); await settle();
      await env.nav(via).click(); await settle();
      assert.equal(await pressBack(env), "retry", via);
      assert.equal(env.$("retry-q").textContent, prompt, via);
      assert.equal(env.$("retry-goal").textContent, goal, via);
      assert.equal(env.$("retry-back").textContent, "← Back to drills", via);
      assert.ok(env.$("retry-kit-slot").children.includes(env.$("answer-kit")), via);
      assert.match(env.$("file-hint").textContent, /^drill-take\.webm/, via);
      assert.equal(env.$("go").disabled, false, via);
      await env.$("go").click(); await settle(20);
      assert.equal(env.calls.find((c) => c.path === "/analyze").body.get("video").name, "drill-take.webm", via);
      assert.equal(env.$("results-back").textContent, "← Back to drills", via);   // filed as the drill's answer
    } finally { env.cleanup(); }
  }
});

test("Back on Progress or Settings returns to a Follow-up page still open (not Results or Home), with its take, also through both pages", async () => {
  for (const via of ["progress", "settings"]) {
    const env = await loadApp({ route: (req) => { if (req.path === "/analyze") return { status: 200, body: RESULT }; } });
    try {
      await settle();
      await analyzeVideo(env);
      await env.$("re-retry").click();
      await env.chooseFile("retry-take.webm"); await settle();
      await env.nav(via).click(); await settle();
      assert.equal(await pressBack(env), "retry", via);
      assert.equal(env.$("retry-q").textContent, "Tell me about a project.", via);
      assert.match(env.$("file-hint").textContent, /^retry-take\.webm/, via);
      await env.nav("settings").click(); await env.nav("progress").click(); await settle();
      assert.deepEqual([await pressBack(env), await pressBack(env)], ["settings", "retry"], via);
      assert.match(env.$("file-hint").textContent, /^retry-take\.webm/, via);
      await env.$("go").click(); await settle(20);
      const sent = env.calls.filter((c) => c.path === "/analyze")[1].body;
      assert.equal(sent.get("video").name, "retry-take.webm", via);
      assert.equal(sent.get("parent_session_id"), "s1", via);            // sent as the retry
    } finally { env.cleanup(); }
  }
});

test("Back on Settings returns to the round's follow-up page with its take; once the round is deleted there, Back skips that page", async () => {
  const env = await loadApp({ storage: DONE_ROUND, route: (req) => { if (req.path === "/practice-rounds/p1") return ROUND_P1_FOLLOWUP; } });
  try {
    await settle();
    await answerFollowup(env);
    assert.equal(env.$("retry-q").textContent, "F1 question");
    await env.chooseFile("followup-take.webm"); await settle();
    await env.nav("settings").click(); await settle();
    assert.equal(await pressBack(env), "retry");
    assert.equal(env.$("retry-q").textContent, "F1 question");
    assert.match(env.$("file-hint").textContent, /^followup-take\.webm/);
    await env.nav("settings").click(); await settle();
    await env.$("mem-delete").click();                                  // the round, and its follow-up page, are gone
    assert.equal(await pressBack(env), "practice");
  } finally { env.cleanup(); }
});

test("Back on Settings, Progress and Drills retraces the way to the page you started from, and never bounces between two of them", async () => {
  const env = await loadApp({});
  try {
    await settle();
    await env.$("q-skip").click();                                     // Record, with a take
    await env.chooseFile("take.webm"); await settle();
    await env.nav("settings").click(); await env.nav("progress").click(); await settle();
    assert.deepEqual([await pressBack(env), await pressBack(env)], ["settings", "record"]);
    await env.nav("drills").click(); await env.nav("settings").click(); await env.nav("progress").click(); await settle();
    assert.deepEqual([await pressBack(env), await pressBack(env), await pressBack(env)], ["settings", "drills", "record"]);
    // a page opened again from the menu goes back where it went the first time
    await env.nav("settings").click(); await env.nav("progress").click(); await env.nav("settings").click(); await settle();
    assert.equal(await pressBack(env), "record");
    assert.match(env.$("file-hint").textContent, /^take\.webm/);
    // from Home: back to Home, never round in a loop
    await env.nav("practice").click();
    await env.nav("progress").click(); await env.nav("drills").click(); await env.nav("settings").click(); await settle();
    assert.deepEqual([await pressBack(env), await pressBack(env), await pressBack(env)], ["drills", "progress", "practice"]);
  } finally { env.cleanup(); }
});

test("Back on Settings and Progress never lands on the processing screen, or on a drill page that has been answered", async () => {
  let broken = true;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/analyze") return broken ? { status: 500, body: { detail: "Something broke." } } : { status: 200, body: RESULT };
  } });
  try {
    await settle();
    await analyzeVideo(env);                                           // Record, the processing screen, then Record's error
    assert.equal(onScreen(env), "record");
    await env.nav("settings").click(); await env.nav("progress").click(); await settle();
    assert.deepEqual([await pressBack(env), await pressBack(env)], ["settings", "record"]);
    broken = false;
    await env.chooseFile("again.webm"); await settle();
    await env.$("go").click(); await settle(20);
    assert.equal(onScreen(env), "results");
    await env.nav("progress").click(); await settle();
    assert.equal(await pressBack(env), "results");
    await env.nav("drills").click();
    await env.$("dr-start").click();
    await env.chooseFile("drill.webm"); await settle();
    await env.$("go").click(); await settle(20);                        // the drill's page ends with its result
    assert.equal(onScreen(env), "results");
    await env.nav("settings").click(); await env.nav("progress").click(); await settle();
    assert.deepEqual([await pressBack(env), await pressBack(env)], ["settings", "results"]);
  } finally { env.cleanup(); }
});

test("a round follow-up take is dropped with the round, never sent as the answer to Home's own question", async () => {
  const storage = { grc_round: JSON.stringify({ practice_id: "p1", answered: { q1: { session_id: "s1", mean: 4 } } }) };
  const round = { status: 200, body: { questions: [{ question_id: "q1", question_text: "Q1" }], progress: {},
    followup: { question: { question_id: "f1", question_text: "F1 question" }, instruction: "Add one number.",
      exercise: { area: "specificity", goal: { metric: "scores.specificity", op: ">=", target: 4 }, baseline: 3 } } } };
  const env = await loadApp({ storage, route: (req) => { if (req.path === "/practice-rounds/p1") return round; } });
  try {
    await settle();
    env.$("own-q").value = "My own question";
    await env.$("own-q-go").click();
    await env.nav("practice").click();
    await env.$("round-followup").children.find((c) => c.id === "round-answer-followup").click();
    await env.chooseFile("followup-take.webm"); await settle();
    await env.nav("settings").click(); await settle();
    await env.$("mem-delete").click(); await settle();
    await env.$("settings-back").click(); await settle();
    await env.$("q-continue-go").click(); await settle();
    assert.equal(env.$("q-chosen-text").textContent, "My own question");
    assert.doesNotMatch(env.$("file-hint").textContent, /followup-take/);
    assert.equal(env.$("go").disabled, true);
  } finally { env.cleanup(); }
});

/* ---------- round-21 audit: Back to an open Follow-up page however the way went, a dropped follow-up take ---------- */
// A past answer that Progress lists and opens, with a weak area, so Results offers an exercise.
const PAST = { ...RESULT, evaluation: { evaluation: { scores: { relevance: 4, structure: 4, specificity: 2 } } } };
const pastRoute = (req) => {
  if (req.path === "/progress") return { status: 200, body: { metrics: {} } };
  if (req.path === "/sessions") return { status: 200, body: { sessions: [{ session_id: "s1", created_at: "2026-12-01T10:00:00Z", question_text: "Tell me about a project." }] } };
  if (req.path === "/sessions/s1") return { status: 200, body: { session: { created_at: "2026-12-01T10:00:00Z" }, result: PAST } };
  if (req.path === "/analyze") return { status: 200, body: { ...RESULT, session_id: "s2" } };
};

test("Back on Progress or Settings returns to a Follow-up page opened after that page (Progress → Open → exercise), with its take", async () => {
  for (const via of ["progress", "settings"]) {
    const env = await loadApp({ route: pastRoute });
    try {
      await settle();
      if (via === "settings") await env.nav("settings").click();       // Settings, then Progress, both behind the page
      await env.nav("progress").click(); await settle();
      await env.$("hist-rows").children[0].children.at(-1).children[0].click(); await settle();
      assert.equal(onScreen(env), "results", via);
      await env.$("re-exercises").children[0].children.find((c) => c.tagName === "BUTTON").click();
      assert.equal(onScreen(env), "retry", via);
      const goal = env.$("retry-goal").textContent;
      await env.chooseFile("retry-take.webm"); await settle();
      await env.nav(via).click(); await settle();                       // a page already on the trail
      assert.equal(await pressBack(env), "retry", via);
      assert.equal(env.$("retry-goal").textContent, goal, via);
      assert.match(env.$("file-hint").textContent, /^retry-take\.webm/, via);
      // the same again from the Follow-up page, through both pages: Back retraces them, then the page
      await env.nav("settings").click(); await env.nav("progress").click(); await env.nav("settings").click(); await settle();
      assert.equal(await pressBack(env), "retry", via);
      await env.$("go").click(); await settle(20);
      const sent = env.calls.find((c) => c.path === "/analyze").body;
      assert.equal(sent.get("video").name, "retry-take.webm", via);
      assert.equal(sent.get("parent_session_id"), "s1", via);             // sent as the retry of the past answer
    } finally { env.cleanup(); }
  }
});

test("Back on Settings returns to a drill page opened from Drills that Settings opened, also through Progress, with its take", async () => {
  for (const via of [["settings"], ["progress", "settings"]]) {
    const how = via.join(" → ");
    const env = await loadApp({ route: (req) => {
      if (req.path === "/analyze") return { status: 200, body: { ...RESULT, question: { question_id: "", question_text: "A drill prompt" } } };
    } });
    try {
      await settle();
      await env.nav("settings").click(); await env.nav("drills").click();
      await env.$("dr-start").click();
      const prompt = env.$("retry-q").textContent;
      await env.chooseFile("drill-take.webm"); await settle();
      for (const v of via) await env.nav(v).click();
      await settle();
      assert.equal(await pressBack(env), "retry", how);
      assert.equal(env.$("retry-q").textContent, prompt, how);
      assert.equal(env.$("retry-back").textContent, "← Back to drills", how);
      assert.match(env.$("file-hint").textContent, /^drill-take\.webm/, how);
      await env.$("go").click(); await settle(20);
      assert.equal(env.calls.find((c) => c.path === "/analyze").body.get("video").name, "drill-take.webm", how);
      assert.equal(env.$("results-back").textContent, "← Back to drills", how);   // filed as the drill's answer
    } finally { env.cleanup(); }
  }
});

test("Back never loops with a Follow-up page kept on the trail: once that page is left by its own Back, Settings and Drills go back to Home", async () => {
  const env = await loadApp({});
  try {
    await settle();
    await env.nav("settings").click(); await env.nav("drills").click();
    await env.$("dr-start").click();
    await env.chooseFile("drill-take.webm"); await settle();
    await env.nav("progress").click(); await env.nav("settings").click(); await settle();
    assert.equal(await pressBack(env), "retry");
    await env.$("retry-back").click(); await settle();                   // the drill page and its take are gone
    assert.equal(onScreen(env), "drills");
    await env.nav("settings").click(); await settle();
    assert.deepEqual([await pressBack(env), await pressBack(env)], ["drills", "practice"]);
    assert.doesNotMatch(env.$("file-hint").textContent, /drill-take/);
  } finally { env.cleanup(); }
});

test("a round follow-up answer refused because the round is gone: Home says its recording was discarded, never that it was kept", async () => {
  let gone = false;
  const MEMORY_GONE = { status: 404, body: { detail: "Learner memory does not exist" } };
  const env = await loadApp({ storage: DONE_ROUND, route: (req) => {
    if (req.path === "/practice-rounds/p1") return gone ? MEMORY_GONE : ROUND_P1_FOLLOWUP;
    if (req.path === "/analyze") { gone = true; return MEMORY_GONE; }        // the memory was deleted in another tab
  } });
  try {
    await settle();
    await answerFollowup(env);
    await env.chooseFile("followup-take.webm"); await settle();
    await env.$("go").click(); await settle(20);
    assert.equal(onScreen(env), "practice");
    assert.equal(env.$("round-gone").hidden, false);
    assert.match(env.$("round-gone").textContent, /no longer available, so that follow-up answer wasn't analyzed and its recording was discarded/);
    assert.doesNotMatch(env.$("round-gone").textContent, /kept/);
    assert.doesNotMatch(env.$("file-hint").textContent, /followup-take/);  // it really is gone
  } finally { env.cleanup(); }
});

test("a round answer from the Record page refused because the round is gone keeps its recording, and Home says so", async () => {
  let gone = false;
  const MEMORY_GONE = { status: 404, body: { detail: "Learner memory does not exist" } };
  const env = await loadApp({ storage: { grc_round: JSON.stringify({ practice_id: "p1", answered: {} }) }, route: (req) => {
    if (req.path === "/practice-rounds/p1") return gone ? MEMORY_GONE : ROUND_P1;
    if (req.path === "/analyze") { gone = true; return MEMORY_GONE; }
  } });
  try {
    await settle();
    await env.$("re-round-next").click();                               // the round's first question, on Record
    await env.chooseFile("round-take.webm"); await settle();
    await env.$("go").click(); await settle(20);
    assert.equal(onScreen(env), "practice");
    assert.equal(env.$("round-gone").hidden, false);
    assert.doesNotMatch(env.$("round-gone").textContent, /discarded/);     // index.html's notice: the recording is kept
    assert.match(readFileSync(new URL("../index.html", import.meta.url), "utf8"), /id="round-gone"[^>]*>[^<]*your recording is kept\./);
    assert.match(env.$("file-hint").textContent, /^round-take\.webm/);
  } finally { env.cleanup(); }
});

/* ---------- round-22 audit: big videos with cookies off, Analyze while a Delete is out, Back after Open, a refused file ---------- */
test("cookies off: a video over 30 MB asks POST /uploads first: a 404 (local compose) sends it as multipart; a direct upload (403, or a ticket) needs cookies", async () => {
  for (const reply of [{ status: 404, body: { detail: "Not Found" } }, UPLOAD_NO_COOKIE, TICKET]) {
    const env = await loadApp({ cookieEnabled: false, route: (req) => {
      if (req.path === "/uploads") return reply;
      if (req.path === "/analyze") return { status: 200, body: { ...RESULT, history: { saved: false, reason: "no_cookie" } } };
    } });
    try {
      await settle();
      await analyzeVideo(env, BIG);
      const sent = env.calls.filter((c) => c.method !== "GET").map((c) => c.path);
      if (reply.status === 404) {
        assert.deepEqual(sent, ["/uploads", "/analyze"]);
        assert.ok(env.calls.find((c) => c.path === "/analyze").body.has("video"));
        assert.equal(onScreen(env), "results");
      } else {
        assert.deepEqual(sent, ["/uploads"], String(reply.status));          // no PUT, no /analyze
        assert.equal(onScreen(env), "record");
        assert.equal(env.$("err-text").textContent, NEEDS_COOKIES_TEXT);
        assert.equal(env.$("err-actions").hidden, true);
        assert.equal(env.$("go").disabled, false);                          // the video is still the answer
      }
    } finally { env.cleanup(); }
  }
});

test("'Delete practice memory' still out: Analyze on the round's follow-up page waits and sends nothing; the Delete's answer then goes Home, keeping Home's own question", async () => {
  const del = deferred();
  const env = await loadApp({ storage: DONE_ROUND, route: (req) => {
    if (req.path === "/practice-rounds/p1") return ROUND_P1_FOLLOWUP;
    if (req.path === "/learner/memory" && req.method === "DELETE") return del.promise;
    if (req.path === "/analyze") return { status: 200, body: RESULT };
  } });
  try {
    await settle();
    env.$("own-q").value = "My own question";
    await env.$("own-q-go").click();                                    // Home's own pick
    await env.nav("practice").click();
    await answerFollowup(env);
    await env.chooseFile("followup-take.webm"); await settle();
    await env.nav("settings").click(); await settle();
    const deleting = env.$("mem-delete").click(); await settle();        // the DELETE is still out...
    assert.equal(await pressBack(env), "retry");                         // ...back on the follow-up page, with its take
    await env.$("go").click(); await settle(20);
    assert.equal(onScreen(env), "retry");
    assert.match(env.$("go-hint").textContent, /being deleted/);
    assert.ok(!env.paths().includes("/analyze"));
    del.resolve({ status: 204 });
    await deleting; await settle();
    assert.equal(onScreen(env), "practice");
    assert.match(env.$("round-gone").textContent, /practice memory was deleted/);
    await env.$("q-continue-go").click();
    assert.equal(env.$("q-chosen-text").textContent, "My own question");
    assert.doesNotMatch(env.$("file-hint").textContent, /followup-take/);
    assert.doesNotMatch(env.$("go-hint").textContent, /being deleted/);
  } finally { env.cleanup(); }
});

test("'Delete practice memory' still out: an answer to a question of your own is analyzed, and the Delete answering meanwhile leaves it alone", async () => {
  const del = deferred(), analysis = deferred();
  const env = await loadApp({ storage: DONE_ROUND, route: (req) => {
    if (req.path === "/practice-rounds/p1") return ROUND_P1_FOLLOWUP;
    if (req.path === "/learner/memory" && req.method === "DELETE") return del.promise;
    if (req.path === "/analyze") return analysis.promise;
  } });
  try {
    await settle();
    env.$("own-q").value = "My own question";
    await env.$("own-q-go").click();
    await env.chooseFile("own-take.webm"); await settle();
    await env.nav("settings").click(); await settle();
    const deleting = env.$("mem-delete").click(); await settle();
    assert.equal(await pressBack(env), "record");
    await env.$("go").click(); await settle();
    assert.equal(onScreen(env), "processing");
    del.resolve({ status: 204 });
    await deleting; await settle();
    analysis.resolve({ status: 200, body: { ...RESULT, question: { question_id: "", question_text: "My own question" } } });
    await settle(20);
    assert.equal(onScreen(env), "results");
    assert.equal(env.$("re-q").textContent, "My own question");
    assert.equal(env.calls.find((c) => c.path === "/analyze").body.get("video").name, "own-take.webm");
  } finally { env.cleanup(); }
});

const openPast = (env) => env.$("hist-rows").children[0].children.at(-1).children[0].click();

test("Back after Progress → Open never loops between Results and Progress: it goes on to the page before, an open Follow-up page with its take", async () => {
  let env = await loadApp({ route: pastRoute });
  try {
    await settle();
    await analyzeVideo(env);                                            // Record, then Results
    await env.$("re-retry").click();                                    // the Follow-up page, with a take
    await env.chooseFile("retry-take.webm"); await settle();
    await env.nav("progress").click(); await settle();
    await openPast(env); await settle();
    assert.equal(onScreen(env), "results");
    assert.deepEqual([await pressBack(env), await pressBack(env)], ["progress", "retry"]);
    assert.match(env.$("file-hint").textContent, /^retry-take\.webm/);
  } finally { env.cleanup(); }
  // without a Follow-up page: Results → See progress (or Settings, then Progress) → Open, then Back retraces to Home,
  // past Record: the answer cleared Home's pick, so Record has nothing to send it with (round-23 tests below)
  for (const via of [["re-progress"], ["settings", "progress"]]) {
    env = await loadApp({ route: pastRoute });
    try {
      await settle();
      await analyzeVideo(env);
      for (const v of via) await (v === "re-progress" ? env.$(v) : env.nav(v)).click();
      await settle();
      await openPast(env); await settle();
      const backs = [];
      while (onScreen(env) !== "practice" && backs.length < 6) backs.push(await pressBack(env));
      assert.deepEqual(backs, ["progress", ...via.slice(0, -1), "practice"], via.join(" → "));
    } finally { env.cleanup(); }
  }
  // a past answer opened again from the menu after Progress left the trail: Back goes to Progress, then Home
  env = await loadApp({ route: pastRoute });
  try {
    await settle();
    await env.nav("progress").click(); await settle();
    await openPast(env); await settle();
    await env.nav("practice").click(); await env.nav("results").click();
    assert.deepEqual([await pressBack(env), await pressBack(env)], ["progress", "practice"]);
  } finally { env.cleanup(); }
});

// Picks (or drops on the drop zone) a file known only by its name and size, as the page sees it.
const offerFile = (env, name, size, how) => {
  const f = { name, size, type: "" };
  if (how === "drop") return env.$("drop").dispatch("drop", { dataTransfer: { files: [f] } });
  env.$("file").files = [f];
  return env.$("file").dispatch("change");
};

test("a video the page refuses (its type, over 500 MB, empty, not a video) only says why: the take before it stays the answer, with its player", async () => {
  const env = await loadApp({ ...RECORDING, route: (req) => { if (req.path === "/analyze") return { status: 200, body: RESULT }; } });
  try {
    await settle();
    await env.$("q-skip").click();
    await startRecording(env);
    await env.$("rec-stop").click(); await settle();
    const hint = env.$("file-hint").textContent, src = env.$("playback").src;
    assert.match(hint, /^Recorded answer/);
    await env.$("tab-upload").click();
    for (const [name, size, how, why] of [["clip.m4v", 2048, "pick", /\(\.m4v\) isn't supported/], ["big.mp4", 501 * 1024 * 1024, "pick", /larger than 500 MB/],
      ["empty.mov", 0, "pick", /empty/], ["notes.txt", 100, "drop", /\(\.txt\) isn't supported/]]) {
      await offerFile(env, name, size, how); await settle();
      assert.match(env.$("err-text").textContent, why, name);
      assert.equal(env.$("file-hint").textContent, hint, name);
      assert.equal(env.$("go").disabled, false, name);
      assert.equal(env.$("playback").hidden, false, name);
      assert.equal(env.$("playback").src, src, name);
    }
    await env.$("tab-record").click();
    assert.equal(env.$("rec-redo").hidden, false);
    await env.$("go").click(); await settle(20);
    assert.match(env.calls.find((c) => c.path === "/analyze").body.get("video").name, /^answer-.*\.webm$/);
    assert.equal(onScreen(env), "results");
  } finally { env.cleanup(); }
});

/* ---------- round-23 audit: Record after an answer, a busy server tried again ---------- */
// A practice round of two questions whose first answer is counted, for Back after a round answer.
const ROUND_AB = { status: 200, body: { practice_id: "pab", questions: [{ question_id: "q1", question_text: "Q1 text" }, { question_id: "q2", question_text: "Q2 text" }], progress: {} } };
const roundAbRoute = (req) => {
  if (req.path === "/practice-rounds") return ROUND_AB;
  if (req.path === "/practice-rounds/pab") return { status: 200, body: { ...ROUND_AB.body, answered: { q1: { session_id: "pab_x", mean: 4 } } } };
  if (req.path === "/analyze") {
    return { status: 200, body: { ...RESULT, session_id: "pab_x", question: { question_id: "q1", question_text: "Q1 text" },
      practice: { practice_id: "pab", memory_updated: true, progress: { answered: 1 } } } };
  }
  return pastRoute(req);
};

test("after an answer, Record's question box no longer names the answered question, and Back after Progress → Open goes on to Home, not Record", async () => {
  const picks = {
    "a typed question": async (env) => { env.$("own-q").value = "Tell me about a conflict."; await env.$("own-q-go").click(); },
    "a round question": async (env) => {
      env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
      await env.$("q-go").click(); await settle();
      await env.$("round-list").children[0].children.at(-1).click();
    },
  };
  for (const [what, pick] of Object.entries(picks)) {
    for (const via of [["re-progress"], ["settings", "progress"]]) {
      const how = what + ", " + via.join(" → ");
      const env = await loadApp({ route: roundAbRoute });
      try {
        await settle();
        await pick(env);
        assert.equal(onScreen(env), "record", how);
        const asked = env.$("q-chosen-text").textContent;
        assert.ok(asked, how);
        await env.chooseFile("a.webm"); await settle();
        await env.$("go").click(); await settle(20);
        assert.equal(onScreen(env), "results", how);
        assert.equal(env.$("q-chosen-label").textContent, "No question", how);   // what the next answer would go with
        assert.notEqual(env.$("q-chosen-text").textContent, asked, how);
        for (const v of via) await (v === "re-progress" ? env.$(v) : env.nav(v)).click();
        await settle();
        await openPast(env); await settle();
        const backs = [];
        while (onScreen(env) !== "practice" && backs.length < 6) backs.push(await pressBack(env));
        assert.deepEqual(backs, ["progress", ...via.slice(0, -1), "practice"], how);
        assert.equal(env.$("q-continue").hidden, true, how);                // nothing chosen: Home offers no "continue"
      } finally { env.cleanup(); }
    }
  }
});

test("Back still returns to Record while a question is chosen there, also once an answer was analyzed and a new one picked", async () => {
  const env = await loadApp({ route: pastRoute });
  try {
    await settle();
    await analyzeVideo(env);                                            // "no question" picked, answered: Results
    env.$("own-q").value = "A second question";
    await env.nav("practice").click();
    await env.$("own-q-go").click();
    assert.equal(env.$("q-chosen-text").textContent, "A second question");
    await env.nav("settings").click(); await env.nav("progress").click(); await settle();
    assert.deepEqual([await pressBack(env), await pressBack(env)], ["settings", "record"]);
    assert.equal(env.$("q-chosen-text").textContent, "A second question");
  } finally { env.cleanup(); }
});

// The instance-busy 429 with its Retry-After (seconds), or without one.
const busyFor = (s) => ({ ...SERVER_BUSY, headers: s === undefined ? {} : { "Retry-After": String(s) } });
const count = (env, path) => env.paths().filter((p) => p === path).length;

test("POST /uploads refused as the server busy: tried again by itself after Retry-After, saying so on the processing page", async () => {
  let busy = 2;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/uploads") return busy-- > 0 ? busyFor(4) : TICKET;
    if (req.path === "https://storage.example/put") return { status: 200 };
    if (req.path === "/analyze") return { status: 200, body: RESULT };
  } });
  try {
    await settle();
    await analyzeVideo(env, BIG);
    assert.equal(count(env, "/uploads"), 1);
    assert.equal(onScreen(env), "processing");
    assert.equal(env.$("stage").textContent, "Server busy, trying again in 4 s…");
    env.fire(4000); await settle(20);
    assert.equal(count(env, "/uploads"), 2);
    assert.equal(env.$("stage").textContent, "Server busy, trying again in 4 s…");
    env.fire(4000); await settle(20);
    assert.equal(count(env, "/uploads"), 3);
    assert.equal(onScreen(env), "results");
    assert.equal(env.calls.find((c) => c.path === "/analyze").body.get("upload_id"), "u1.webm");
  } finally { env.cleanup(); }
});

test("POST /uploads still busy after 3 more tries (10 s apart without Retry-After): the server's message with 'Try the upload again'", async () => {
  const env = await loadApp({ route: (req) => { if (req.path === "/uploads") return busyFor(); } });
  try {
    await settle();
    await analyzeVideo(env);
    for (let n = 1; n <= 3; n++) {
      assert.equal(count(env, "/uploads"), n);
      assert.equal(env.$("stage").textContent, "Server busy, trying again in 10 s…", String(n));
      env.fire(10000); await settle(20);
    }
    assert.equal(count(env, "/uploads"), 4);
    assert.equal(count(env, "/analyze"), 0);
    assert.equal(onScreen(env), "record");
    assert.equal(env.$("err-text").textContent, SERVER_BUSY.body.detail);
    assert.equal(env.$("err-actions").hidden, false);
  } finally { env.cleanup(); }
});

test("Cancel while the page waits to try a busy server again: back to Record at once, and nothing more is sent", async () => {
  const env = await loadApp({ route: (req) => { if (req.path === "/uploads") return busyFor(); } });
  try {
    await settle();
    await analyzeVideo(env);
    assert.equal(onScreen(env), "processing");
    await env.$("cancel").click(); await settle(20);
    assert.equal(onScreen(env), "record");
    env.fire(10000); await settle(20);
    assert.equal(count(env, "/uploads"), 1);
    assert.equal(env.$("err").hidden, true);
    assert.equal(onScreen(env), "record");
  } finally { env.cleanup(); }
});

test("other 429s from POST /uploads (this browser's 2 analyses, a rate limit) are not tried again by themselves", async () => {
  for (const busy of [RUNNING, BUSY, { ...RUNNING, headers: { "Retry-After": "5" } }]) {
    const env = await loadApp({ route: (req) => { if (req.path === "/uploads") return busy; } });
    try {
      await settle();
      await analyzeVideo(env);
      assert.equal(onScreen(env), "record", busy.body.detail);
      assert.equal(env.$("err-text").textContent, busy.body.detail);
      assert.equal(count(env, "/uploads"), 1, busy.body.detail);
    } finally { env.cleanup(); }
  }
});

test("a multipart /analyze (no direct upload here) refused as the server busy is sent again by itself; one with an upload_id isn't (its upload is gone)", async () => {
  let busy = 1;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/analyze") return busy-- > 0 ? busyFor(3) : { status: 200, body: RESULT };
  } });
  try {
    await settle();
    await analyzeVideo(env);                                            // /uploads 404: the video goes to /analyze itself
    assert.equal(count(env, "/analyze"), 1);
    assert.equal(env.$("stage").textContent, "Server busy, trying again in 3 s…");
    env.fire(3000); await settle(20);
    const sent = env.calls.filter((c) => c.path === "/analyze");
    assert.equal(sent.length, 2);
    assert.ok(sent.every((c) => c.body.get("video")), "the video both times");
    assert.equal(onScreen(env), "results");
  } finally { env.cleanup(); }
});

test("calibration: consent refused as the server busy is sent again by itself after Retry-After; closing the popup during the wait gives it up", async () => {
  for (const how of ["waited", "popup closed"]) {
    let busy = 1;
    const env = await loadApp({ route: (req) => {
      if (/\/consent$/.test(req.path)) return how === "popup closed" || busy-- > 0 ? busyFor(2) : CAL_CONSENT;
    } });
    try {
      await settle();
      await env.$("cal-open").click();
      env.$("consent").checked = true;
      const run = env.$("cal-start").click();
      await settle();
      assert.equal(env.$("cal-status").textContent, "Server busy, trying again in 2 s…", how);
      assert.equal(env.$("st-cal-status").textContent, env.$("cal-status").textContent, how);
      if (how === "popup closed") {
        await closePopup(env);
        await run;
        assert.equal(env.$("st-cal-status").textContent, CAL_CANCELLED, how);
        env.fire(2000); await settle(20);
        assert.equal(env.paths().filter((p) => /\/consent$/.test(p)).length, 1, how);
      } else {
        env.fire(2000);
        await run;
        assert.equal(env.paths().filter((p) => /\/consent$/.test(p)).length, 2, how);
        assert.equal(env.$("cal-status").textContent, "Camera access is needed for the calibration.", how);   // past the consent
      }
    } finally { env.cleanup(); }
  }
});

test("calibration: an upload refused as the server busy is sent again by itself (same clip and step times), also with the popup closed; after 3 more, 'Upload again'", async () => {
  for (const how of ["saved", "still busy"]) {
    const sent = [];
    const env = await loadApp({ ...CAMERA, route: (req) => {
      if (/\/consent$/.test(req.path)) return CAL_CONSENT;
      if (/\/calibration$/.test(req.path)) {
        sent.push({ task: req.body.get("gaze_task"), video: req.body.get("video") });
        return how === "still busy" || sent.length <= 2 ? busyFor(how === "saved" ? 3 : undefined) : { status: 200, body: { keep_features: false, status: "complete" } };
      }
    } });
    try {
      await settle();
      await env.$("cal-open").click();
      const run = env.$("cal-start").click();
      await settle(20);
      await calSteps(env);
      await settle(20);
      assert.equal(sent.length, 1, how);
      const wait = how === "saved" ? 3 : 10;
      assert.equal(env.$("cal-status").textContent, "Server busy, trying again in " + wait + " s…", how);
      if (how === "saved") {
        await closePopup(env);                                          // the upload goes on, as one under way does
        env.fire(3000); await settle(20);
        assert.equal(sent.length, 2, how);
        env.fire(3000);
        await run;
        assert.equal(sent.length, 3, how);
        assert.ok(sent.every((x) => x.task === sent[0].task && x.video === sent[0].video), how);
        assert.match(env.$("st-cal-status").textContent, /^Calibration saved/, how);
      } else {
        for (let n = 0; n < 3; n++) { env.fire(10000); await settle(20); }
        await run;
        assert.equal(sent.length, 4, how);
        assert.equal(env.$("cal-status").textContent, "Upload failed: " + SERVER_BUSY.body.detail, how);
        assert.equal(env.$("cal-retry").hidden, false, how);             // kept for "Upload again"
      }
      assert.equal(env.recorders.length, 1, how);                       // no new task
    } finally { env.cleanup(); }
  }
});

/* ---------- round-24 audit: a practice memory too large to load or save (413), a busy consent after a reopen ---------- */
// api-service's 413 when the learner's practice memory is too large (main.py memory_too_large): only deleting it helps.
const MEMORY_FULL = { status: 413, body: { detail: "Your practice memory has grown too large to load or save. Delete it in " +
  "Settings (Delete practice memory) to start fresh.", reason: "memory_too_large" } };

test("practice memory too large (413): 'Start a practice round' shows the server's text on Home, never untracked questions instead", async () => {
  for (const body of [MEMORY_FULL.body, { detail: MEMORY_FULL.body.detail }]) {     // with `reason`, and without (older api-service)
    const env = await loadApp({ route: (req) => {
      if (req.path === "/practice-rounds") return { status: 413, body };
      if (req.path === "/questions") return NEW_QUESTION;
    } });
    try {
      await settle();
      env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
      await env.$("q-go").click();
      assert.equal(env.$("q-err").hidden, false);
      assert.equal(env.$("q-err").textContent, MEMORY_FULL.body.detail);
      assert.equal(count(env, "/questions"), 0);
      assert.equal(env.$("q-list").children.length, 0);
    } finally { env.cleanup(); }
  }
});

test("practice memory too large (413): a round answer's /analyze shows the server's text, never 'video too large', without 'Try the upload again'", async () => {
  for (const size of [2048, BIG]) {                                // multipart, and a direct upload
    const env = await loadApp({ route: (req) => {
      if (req.path === "/practice-rounds") return ROUND;
      if (req.path === "/uploads" && size === BIG) return TICKET;
      if (req.path === "https://storage.example/put") return { status: 200 };
      if (req.path === "/analyze") return MEMORY_FULL;
    } });
    try {
      await settle();
      env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
      await env.$("q-go").click();
      await env.$("re-round-next").click();                       // the round's first question, on Record
      await env.chooseFile("answer.webm", size);
      await settle();
      await env.$("go").click();
      await settle(20);
      assert.equal(env.$("err-text").textContent, MEMORY_FULL.body.detail, String(size));
      assert.equal(env.$("err-actions").hidden, true, String(size));
      assert.equal(count(env, "/analyze"), 1, String(size));
    } finally { env.cleanup(); }
  }
});

test("practice memory too large: a graded round answer the server couldn't save to its round says to delete it, never 'Record it again'", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/practice-rounds") return ROUND;
    if (req.path === "/analyze") return { status: 200, body: { ...RESULT, question: { question_id: "q1", question_text: "Q1" },
      practice: { practice_id: "p1", memory_updated: false, error: MEMORY_FULL.body.detail } } };
  } });
  try {
    await settle();
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();
    await env.$("re-round-next").click();
    await env.chooseFile();
    await settle();
    await env.$("go").click();
    await settle(20);
    assert.equal(env.$("view-results").hidden, false);
    const notes = env.$("re-notices").children.map((n) => n.textContent);
    assert.ok(notes.includes("This answer didn't count toward your practice round. " + MEMORY_FULL.body.detail), notes.join(" | "));
    assert.doesNotMatch(notes.join(" "), /Record it again/);
  } finally { env.cleanup(); }
});

test("practice memory too large (413): Settings and Home's saved round say to delete it; Delete practice memory clears both", async () => {
  let reads = 0;
  const env = await loadApp({ storage: { grc_round: JSON.stringify({ practice_id: "p1", answered: {} }) }, route: (req) => {
    if (req.path === "/learner/memory" && req.method === "GET") return MEMORY_FULL;
    if (req.path === "/learner/memory" && req.method === "DELETE") return { status: 200, body: { deleted: true } };
    if (req.path === "/practice-rounds/p1") return ++reads === 1 ? MEMORY_FULL : { status: 503 };
  } });
  try {
    await settle();
    assert.equal(env.$("round-unread").hidden, false);
    assert.equal(env.$("round-unread-text").textContent, MEMORY_FULL.body.detail);
    assert.equal(env.$("round-unread-retry").hidden, true);         // reading it again can't help
    await env.nav("settings").click(); await settle();
    assert.equal(env.$("mem-status").textContent, MEMORY_FULL.body.detail);
    assert.equal(env.$("mem-delete").hidden, false);
    // Home shown again: read again; a failure of another kind says only that it couldn't be read, with "Try again"
    await env.nav("practice").click(); await settle();
    assert.equal(reads, 2);
    assert.notEqual(env.$("round-unread-text").textContent, MEMORY_FULL.body.detail);
    assert.equal(env.$("round-unread-retry").hidden, false);
    await env.nav("settings").click(); await settle();
    await env.$("mem-delete").click(); await settle();
    assert.equal(env.$("mem-delete-status").textContent, "Deleted.");
    assert.match(env.$("mem-status").textContent, /^Nothing saved/);
    assert.equal(env.storage.has("grc_round"), false);
    await env.nav("practice").click(); await settle();
    assert.equal(env.$("round-unread").hidden, true);
  } finally { env.cleanup(); }
});

test("calibration: closed and reopened while consent is being saved, a consent refused as the server busy is still sent again by itself", async () => {
  for (const how of ["reopened", "reopened, closed in the wait", "closed"]) {
    const first = deferred();
    let sent = 0;
    const env = await loadApp({ route: (req) => {
      if (/\/consent$/.test(req.path)) return ++sent === 1 ? first.promise : CAL_CONSENT;
    } });
    try {
      await settle();
      await env.$("cal-open").click();
      env.$("consent").checked = true;
      const run = env.$("cal-start").click();
      await settle();
      assert.equal(env.$("cal-status").textContent, "Saving your consent…", how);
      await closePopup(env);
      if (how !== "closed") await env.$("cal-open").click();         // reopened: the run goes on
      first.resolve(busyFor(2));
      await settle(20);
      if (how === "closed") {                                         // given up: no wait, nothing sent again
        await run;
        assert.equal(env.$("cal-status").textContent, CAL_CANCELLED, how);
      } else {
        assert.equal(env.$("cal-status").textContent, "Server busy, trying again in 2 s…", how);
        if (how === "reopened") {
          env.fire(2000);
          await run;
          assert.equal(sent, 2, how);
          assert.equal(env.$("cal-status").textContent, "Camera access is needed for the calibration.", how);   // past the consent
          continue;
        }
        await closePopup(env);                                        // closed again during the wait: given up at once
        await run;
        assert.equal(env.$("cal-status").textContent, CAL_CANCELLED, how);
      }
      env.fire(2000); await settle(20);
      assert.equal(sent, 1, how);
    } finally { env.cleanup(); }
  }
});

const SERVICE_DOWN = { status: 503, body: { detail: "The speech service is down." } };   // an upload "Try again" can fix

// "Delete practice memory" that went through clears the server's advice to delete it, wherever it is still shown.
test("practice memory too large: after Delete practice memory, its advice goes from Record and Home (a take set aside for a drill too)", async () => {
  for (const where of ["Record", "Home", "Record, set aside for a drill"]) {
    let deleted = false;
    const env = await loadApp({ route: (req) => {
      if (req.path === "/practice-rounds") return where === "Home" ? MEMORY_FULL : ROUND;
      if (req.path === "/analyze") return MEMORY_FULL;
      if (req.path === "/learner/memory" && req.method === "GET") return deleted ? { status: 204 } : MEMORY_FULL;
      if (req.path === "/learner/memory" && req.method === "DELETE") { deleted = true; return { status: 200, body: { deleted: true } }; }
    } });
    try {
      await settle();
      env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
      await env.$("q-go").click();
      if (where === "Home") assert.equal(env.$("q-err").textContent, MEMORY_FULL.body.detail, where);
      else {
        await env.$("re-round-next").click();                       // the round's first question, on Record
        await env.chooseFile("answer.webm"); await settle();
        await env.$("go").click(); await settle(20);
        assert.equal(env.$("err-text").textContent, MEMORY_FULL.body.detail, where);
        if (where !== "Record") { await env.nav("drills").click(); await env.$("dr-start").click(); }
      }
      await env.nav("settings").click(); await settle();
      await env.$("mem-delete").click(); await settle();
      assert.equal(env.$("mem-delete-status").textContent, "Deleted.", where);
      await env.$("settings-back").click(); await settle();
      if (where === "Home") {
        assert.equal(onScreen(env), "practice", where);
        assert.equal(env.$("q-err").hidden, true, where);
        continue;
      }
      if (where !== "Record") {                                     // the drill page, then Home's Continue
        assert.equal(onScreen(env), "retry", where);
        await env.$("retry-back").click();
        await env.nav("practice").click();
        await env.$("q-continue-go").click();
      }
      assert.equal(onScreen(env), "record", where);
      assert.match(env.$("q-chosen-text").textContent, /^Your practice round is gone/, where);
      assert.match(env.$("file-hint").textContent, /^answer\.webm/, where);   // the take stays
      assert.equal(env.$("err").hidden, true, where);
      assert.equal(env.$("err-text").textContent, "", where);
    } finally { env.cleanup(); }
  }
});

test("Delete practice memory leaves other errors alone: Home's own, and Record's failed upload with 'Try the upload again'", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/analyze") return SERVICE_DOWN;
    if (req.path === "/learner/memory" && req.method === "GET") return MEMORY_FULL;
    if (req.path === "/learner/memory" && req.method === "DELETE") return { status: 404, body: { detail: "Not Found" } };
  } });
  try {
    await settle();
    await env.$("q-go").click();                                    // no job description or résumé
    const homeErr = env.$("q-err").textContent;
    assert.match(homeErr, /^Paste both/);
    env.$("own-q").value = "My own question";
    await env.$("own-q-go").click();
    await env.chooseFile("mine.webm"); await settle();
    await env.$("go").click(); await settle(20);
    assert.equal(env.$("err-text").textContent, SERVICE_DOWN.body.detail);
    await env.nav("settings").click(); await settle();
    await env.$("mem-delete").click(); await settle();
    assert.equal(env.$("mem-delete-status").textContent, "There was no practice memory to delete.");
    assert.equal(await pressBack(env), "record");
    assert.equal(env.$("err-text").textContent, SERVICE_DOWN.body.detail);
    assert.equal(env.$("err-actions").hidden, false);
    await env.$("record-back").click();
    assert.equal(env.$("q-err").hidden, false);
    assert.equal(env.$("q-err").textContent, homeErr);
  } finally { env.cleanup(); }
});

// A take waiting on the Record page is set aside while an exercise (drill, retry, round follow-up) runs: the exercise
// starts with no take and never sends it, and it is back on Record, with its error and retry, once the exercise ends.

test("a take whose upload failed on Record is set aside for a drill: back on Record (by the drill's Back or the menu) with 'Try the upload again'", async () => {
  for (const via of ["the drill's Back", "the menu"]) {
    const videos = [];
    const env = await loadApp({ route: (req) => {
      if (req.path === "/analyze") { videos.push(req.body.get("video").name); return videos.length === 1 ? SERVICE_DOWN : { status: 200, body: RESULT }; }
    } });
    try {
      await settle();
      env.$("own-q").value = "My own question";
      await env.$("own-q-go").click();
      await env.chooseFile("mine.webm"); await settle();
      await env.$("go").click(); await settle(20);
      assert.equal(env.$("err-text").textContent, SERVICE_DOWN.body.detail, via);
      assert.equal(env.$("err-actions").hidden, false, via);
      await env.nav("drills").click();
      await env.$("dr-start").click();                              // the drill starts with no take
      assert.match(env.$("file-hint").textContent, /^No answer yet/, via);
      assert.equal(env.$("go").disabled, true, via);
      assert.equal(env.$("err").hidden, true, via);
      await env.$("go").click(); await settle(20);
      assert.deepEqual(videos, ["mine.webm"], via);                 // nothing sent for the drill
      if (via === "the menu") await env.nav("practice").click();
      else { await env.$("retry-back").click(); await env.nav("practice").click(); }
      assert.equal(env.$("q-continue").hidden, false, via);
      await env.$("q-continue-go").click();
      assert.equal(onScreen(env), "record", via);
      assert.equal(env.$("q-chosen-text").textContent, "My own question", via);
      assert.match(env.$("file-hint").textContent, /^mine\.webm/, via);
      assert.equal(env.$("go").disabled, false, via);
      assert.equal(env.$("err-text").textContent, SERVICE_DOWN.body.detail, via);
      assert.equal(env.$("err-actions").hidden, false, via);
      await env.$("err-retry").click(); await settle(20);
      assert.deepEqual(videos, ["mine.webm", "mine.webm"], via);
      assert.equal(env.calls.filter((c) => c.path === "/analyze")[1].body.get("question_text"), "My own question", via);
      assert.equal(onScreen(env), "results", via);
    } finally { env.cleanup(); }
  }
});

// Next to "Try the upload again" on a Follow-up page (app.js KEPT_ON_EXERCISE_TEXT).
const ON_EXERCISE = "Your recording is kept while you stay on this exercise (Back from Settings, Progress or Results returns " +
  "here); Home, Drills, this page's Back, or starting another exercise or question discards it.";

test("a failed upload says how long the take is kept: on Record until another take; on the Follow-up page only there and back from Settings, Progress or Results", async () => {
  const ON_RECORD = "Your recording is kept until you record or choose another.";
  let n = 0;
  const env = await loadApp({ route: (req) => { if (req.path === "/analyze") return ++n === 2 ? { status: 200, body: RESULT } : SERVICE_DOWN; } });
  try {
    await settle();
    await analyzeVideo(env);                                        // fails on Record
    assert.equal(onScreen(env), "record");
    assert.equal(env.$("err-actions").hidden, false);
    assert.equal(env.$("err-kept").textContent, ON_RECORD);
    await env.$("err-retry").click(); await settle(20);            // its result
    await env.$("re-retry").click();
    await env.chooseFile("retry-take.webm"); await settle();
    await env.$("go").click(); await settle(20);                   // fails on the Follow-up page
    assert.equal(onScreen(env), "retry");
    assert.equal(env.$("err-actions").hidden, false);
    assert.equal(env.$("err-kept").textContent, ON_EXERCISE);
    // what it says holds: Settings' Back returns with the take, Home drops it
    await env.nav("settings").click();
    assert.equal(await pressBack(env), "retry");
    assert.match(env.$("file-hint").textContent, /^retry-take\.webm/);
    assert.equal(env.$("err-kept").textContent, ON_EXERCISE);
    await env.nav("practice").click();
    await env.$("q-skip").click();
    assert.equal(onScreen(env), "record");
    assert.match(env.$("file-hint").textContent, /^No answer yet/);
    assert.equal(env.$("err-kept").textContent, ON_RECORD);
  } finally { env.cleanup(); }
});

test("'Retry this question' with a newer take waiting on Record: the retry starts with no take, its analysis never sends that take, and the take is back after", async () => {
  const env = await loadApp({ route: (req) => { if (req.path === "/analyze") return { status: 200, body: RESULT }; } });
  const sent = () => env.calls.filter((c) => c.path === "/analyze").map((c) => c.body);
  try {
    await settle();
    env.$("own-q").value = "First question";
    await env.$("own-q-go").click();
    await env.chooseFile("first.webm"); await settle();
    await env.$("go").click(); await settle(20);
    assert.equal(onScreen(env), "results");
    await env.nav("practice").click();
    env.$("own-q").value = "Second question";
    await env.$("own-q-go").click();
    await env.chooseFile("second.webm"); await settle();            // a newer take, waiting on Record
    await env.nav("results").click();
    await env.$("re-retry").click();
    assert.equal(onScreen(env), "retry");
    assert.match(env.$("file-hint").textContent, /^No answer yet/);
    assert.equal(env.$("go").disabled, true);
    await env.$("go").click(); await settle(20);
    assert.equal(sent().length, 1);
    await env.chooseFile("retry.webm"); await settle();
    await env.$("go").click(); await settle(20);
    assert.equal(onScreen(env), "results");
    assert.deepEqual(sent().map((b) => b.get("video").name), ["first.webm", "retry.webm"]);
    assert.equal(sent()[1].get("parent_session_id"), "s1");          // the retry's own answer
    await env.nav("practice").click();
    await env.$("q-continue-go").click();
    assert.equal(env.$("q-chosen-text").textContent, "Second question");
    assert.match(env.$("file-hint").textContent, /^second\.webm/);
    assert.equal(env.$("err").hidden, true);
    // a take recorded or chosen on Record replaces it: the next exercise sets that one aside, never the old one
    await env.chooseFile("third.webm"); await settle();
    await env.nav("drills").click();
    await env.$("dr-start").click();
    await env.$("retry-back").click();
    await env.nav("practice").click();
    await env.$("q-continue-go").click();
    assert.match(env.$("file-hint").textContent, /^third\.webm/);
    await env.$("go").click(); await settle(20);
    assert.deepEqual(sent().map((b) => b.get("video").name), ["first.webm", "retry.webm", "third.webm"]);
    assert.equal(sent()[2].get("question_text"), "Second question");
    assert.equal(sent()[2].has("parent_session_id"), false);
  } finally { env.cleanup(); }
});

test("a recorded round answer whose upload failed keeps its player and attempt_id through a drill and the drill's own result", async () => {
  let n = 0;
  const env = await loadApp({ ...RECORDING, route: (req) => {
    if (req.path === "/practice-rounds") return ROUND;
    if (req.path === "/analyze") return ++n === 1 ? SERVICE_DOWN : { status: 200, body: RESULT };
  } });
  const sent = () => env.calls.filter((c) => c.path === "/analyze").map((c) => c.body);
  try {
    await settle();
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();
    await env.$("re-round-next").click();                           // Q1 of the round, on Record
    await startRecording(env);
    await env.$("rec-stop").click(); await settle();
    const url = env.$("playback").src;
    assert.ok(env.objectUrls.get(url));
    await env.$("go").click(); await settle(20);
    assert.equal(env.$("err-actions").hidden, false);
    const attempt = sent()[0].get("attempt_id");
    assert.ok(attempt);
    await env.nav("drills").click();
    await env.$("dr-start").click();
    assert.equal(env.$("playback").hidden, true);                   // the drill page shows no take
    await env.chooseFile("drill.webm"); await settle();
    await env.$("go").click(); await settle(20);
    assert.equal(onScreen(env), "results");
    assert.equal(sent()[1].get("video").name, "drill.webm");
    assert.equal(sent()[1].has("practice_id"), false);
    await env.nav("practice").click();
    await env.$("q-continue-go").click();
    assert.equal(env.$("q-chosen-text").textContent, "Q1");
    assert.match(env.$("file-hint").textContent, /^Recorded answer/);
    assert.equal(env.$("playback").src, url);                        // its player, with the same video
    assert.equal(env.$("playback").hidden, false);
    assert.equal(env.$("rec-redo").hidden, false);
    assert.equal(env.$("err-actions").hidden, false);
    await env.$("err-retry").click(); await settle(20);
    assert.equal(sent()[2].get("practice_id"), "p1");
    assert.equal(sent()[2].get("attempt_id"), attempt);              // the same attempt, so the round counts it once
    assert.match(sent()[2].get("video").name, /^answer-/);
  } finally { env.cleanup(); }
});

test("a new round that arrives while a drill runs keeps the old round's pick for the take set aside on Record", async () => {
  const second = deferred();
  let n = 0;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/practice-rounds") return ++n === 1 ? ROUND : second.promise;
    if (req.path === "/analyze") return { status: 200, body: RESULT };
  } });
  try {
    await settle();
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();                                    // round p1
    await env.$("re-round-next").click();
    await env.chooseFile("q1.webm"); await settle();                // a take for p1's Q1, waiting on Record
    await env.$("record-back").click();
    const asked = env.$("q-go").click();                            // a second round, answered late
    await env.nav("drills").click();
    await env.$("dr-start").click();
    second.resolve({ status: 200, body: { practice_id: "p2", questions: [{ question_id: "b1", question_text: "B1" }], progress: {} } });
    await asked;
    await env.$("retry-back").click();
    await env.nav("practice").click();
    assert.equal(env.$("q-continue").hidden, false);
    await env.$("q-continue-go").click();
    assert.equal(env.$("q-chosen-text").textContent, "Q1");
    assert.match(env.$("file-hint").textContent, /^q1\.webm/);
    await env.$("go").click(); await settle(20);
    const sent = env.calls.find((c) => c.path === "/analyze").body;
    assert.equal(sent.get("practice_id"), "p1");
    assert.equal(sent.get("question_id"), "q1");
    await env.nav("practice").click();
    await env.$("re-round-next").click();                           // the next answer starts the new round
    assert.equal(env.$("q-chosen-text").textContent, "B1");
  } finally { env.cleanup(); }
});

test("'Try a different question' with a take waiting on Record keeps that take, as a question picked on Home does", async () => {
  const followUp = "What would you change next time?";
  const result = { ...RESULT, evaluation: { evaluation: { ...RESULT.evaluation.evaluation, recommended_follow_up: followUp } } };
  const env = await loadApp({ route: (req) => { if (req.path === "/analyze") return { status: 200, body: result }; } });
  try {
    await settle();
    env.$("own-q").value = "First question";
    await env.$("own-q-go").click();
    await env.chooseFile("first.webm"); await settle();
    await env.$("go").click(); await settle(20);
    await env.nav("practice").click();
    env.$("own-q").value = "Second question";
    await env.$("own-q-go").click();
    await env.chooseFile("second.webm"); await settle();
    await env.nav("results").click();
    await env.$("re-another").click(); await settle();
    assert.equal(onScreen(env), "record");
    assert.equal(env.$("q-chosen-text").textContent, followUp);
    assert.match(env.$("file-hint").textContent, /^second\.webm/);
    assert.equal(env.$("go").disabled, false);
  } finally { env.cleanup(); }
});

test("a recording set aside for a drill comes back with its own 'Live estimate', never the drill take's; a video chosen after it keeps none", async () => {
  const ON = faceFrame("straight at the camera"), AWAY = faceFrame("eyes look left");
  let look = ON;
  const env = await loadApp({ camera: true, storage: { grc_think: "0" }, face: () => look });
  const frames = async (n) => { for (let i = 0; i < n; i++) env.fire(100); await settle(); };
  const take = async () => {
    await env.$("cam-on").click(); await settle();
    await env.$("rec-start").click();
    env.advance(4000); await settle(250);
    await frames(5);
    await env.$("rec-stop").click(); await settle();
  };
  try {
    await settle();
    await env.$("q-skip").click();
    await take();                                                   // Record's take, looking at the camera
    const mine = env.$("gaze-summary").textContent;
    assert.match(mine, /^Live estimate: you looked at the camera about 100%/);
    await env.nav("drills").click();
    await env.$("dr-start").click();
    assert.equal(env.$("gaze-summary").hidden, true);              // the drill page starts with no take, and no estimate
    look = AWAY;
    await take();                                                   // the drill's take, looking away
    assert.ok(env.$("gaze-summary").hidden || env.$("gaze-summary").textContent !== mine);
    await env.$("retry-back").click();
    await env.nav("practice").click();
    await env.$("q-continue-go").click();
    assert.match(env.$("file-hint").textContent, /^Recorded answer/);
    assert.equal(env.$("gaze-summary").hidden, false);
    assert.equal(env.$("gaze-summary").textContent, mine);
    await env.$("tab-upload").click();                              // a video replaces the take, and its estimate
    await env.chooseFile("interview.mp4"); await settle();
    await env.$("tab-record").click();
    assert.equal(env.$("gaze-summary").hidden, true);
    await env.nav("drills").click();                                // set aside and back: still none
    await env.$("dr-start").click();
    await env.$("retry-back").click();
    await env.nav("practice").click();
    await env.$("q-continue-go").click();
    assert.match(env.$("file-hint").textContent, /^interview\.mp4/);
    assert.equal(env.$("gaze-summary").hidden, true);
  } finally { env.cleanup(); }
});

// Stop, then at once something else: the recorder's "stop" event (finishRec) comes after it (held here, as a slow
// encoder holds it). The take goes only to the answer it was recorded for.
test("Stop on a drill or Follow-up page, then at once the menu or its Back: the late take goes with that page, and the Record take set aside comes back as it was", async () => {
  for (const [page, leave] of [["drill", "Home"], ["drill", "Drills"], ["drill", "Back"], ["follow-up", "Back"], ["follow-up", "Home"], ["drill", "Settings"]]) {
    const how = page + ", then " + leave;
    const env = await loadApp({ ...RECORDING, route: (req) => { if (req.path === "/analyze") return { status: 200, body: RESULT }; } });
    try {
      await settle();
      if (page === "follow-up") { await analyzeVideo(env); await env.nav("practice").click(); }   // a result to retry
      env.$("own-q").value = "My own question";
      await env.$("own-q-go").click();
      await startRecording(env);                                    // Record's own take: 5 s
      env.advance(5000);
      await env.$("rec-stop").click(); await settle();
      const url = env.$("playback").src;
      assert.match(env.$("file-hint").textContent, /^Recorded answer · 0:05/, how);
      if (page === "drill") { await env.nav("drills").click(); await env.$("dr-start").click(); }
      else { await env.nav("results").click(); await env.$("re-retry").click(); }
      assert.equal(onScreen(env), "retry", how);
      await startRecording(env);                                    // the page's own take: 20 s
      env.advance(20000);
      env.holdStops = true;
      await env.$("rec-stop").click();
      if (leave === "Back") await env.$("retry-back").click();
      else await env.nav({ Home: "practice", Drills: "drills", Settings: "settings" }[leave]).click();
      env.releaseStops(); await settle();
      assert.equal(env.$("rec-stop").hidden, true, how);
      assert.equal(env.$("rec-start").hidden, false, how);
      assert.equal(env.$("rec-badge").hidden, true, how);
      if (leave === "Settings") {                                   // the page is still open: Back returns to it, with its take
        assert.equal(await pressBack(env), "retry", how);
        assert.match(env.$("file-hint").textContent, /^Recorded answer · 0:20/, how);
        await env.$("retry-back").click();
      }
      await env.nav("practice").click();
      await env.$("q-continue-go").click();
      assert.equal(onScreen(env), "record", how);
      assert.equal(env.$("q-chosen-text").textContent, "My own question", how);
      assert.match(env.$("file-hint").textContent, /^Recorded answer · 0:05/, how);
      assert.equal(env.$("playback").src, url, how);                 // its own player, not the late take's
      assert.equal(env.$("playback").hidden, false, how);
      assert.equal(env.$("go").disabled, false, how);
    } finally { env.cleanup(); }
  }
});

test("Stop, then at once a video chosen on the Upload tab: the video is the answer, and the late take never replaces it", async () => {
  // the take handed over while the video's length is read, or only once the video was taken
  for (const handedOver of ["during", "after"]) {
    const env = await loadApp({ ...RECORDING, route: (req) => { if (req.path === "/analyze") return { status: 200, body: RESULT }; } });
    try {
      await settle();
      await env.$("q-skip").click();
      await startRecording(env);
      env.holdStops = true;
      await env.$("rec-stop").click();
      await env.$("tab-upload").click();
      await env.chooseFile("chosen.webm");
      if (handedOver === "after") { await settle(); assert.match(env.$("file-hint").textContent, /^chosen\.webm/); }
      env.releaseStops(); await settle();
      assert.match(env.$("file-hint").textContent, /^chosen\.webm/, handedOver);
      assert.equal(env.$("playback").hidden, true, handedOver);    // no player or "Record again" for a take Analyze won't send
      assert.equal(env.$("rec-redo").hidden, true, handedOver);
      assert.equal(env.$("rec-stop").hidden, true, handedOver);
      assert.equal(env.$("rec-start").hidden, false, handedOver);
      assert.ok(env.tracks.every((t) => !t.live), handedOver);     // the camera is off, as after any take
      await env.$("go").click(); await settle(20);
      assert.equal(env.calls.find((c) => c.path === "/analyze").body.get("video").name, "chosen.webm", handedOver);
    } finally { env.cleanup(); }
  }
});

test("Stop on Record, then at once a drill: the late take never becomes the drill's answer", async () => {
  const env = await loadApp(RECORDING);
  try {
    await settle();
    await env.$("q-skip").click();
    await startRecording(env);
    env.holdStops = true;
    await env.$("rec-stop").click();
    await env.nav("drills").click();
    await env.$("dr-start").click();
    env.releaseStops(); await settle();
    assert.equal(onScreen(env), "retry");
    assert.match(env.$("file-hint").textContent, /^No answer yet/);
    assert.equal(env.$("go").disabled, true);
    assert.equal(env.$("playback").hidden, true);
    assert.equal(env.$("rec-stop").hidden, true);
    assert.equal(env.$("rec-start").hidden, false);
  } finally { env.cleanup(); }
});

test("a take started before the last one's late stop event: that event leaves the new recording running and its data its own", async () => {
  const env = await loadApp(RECORDING);
  try {
    await settle();
    await env.$("q-skip").click();
    await startRecording(env);
    env.advance(5000);
    env.holdStops = true;
    await env.$("rec-stop").click();
    await env.nav("drills").click();                              // leave: the take is the old answer's now
    await env.$("dr-start").click();
    await startRecording(env);                                    // the drill's take starts before that stop arrives
    const fresh = env.recorders.at(-1);
    env.releaseStops(); await settle();
    assert.equal(fresh.state, "recording");
    assert.equal(env.$("rec-stop").hidden, false);                // still recording, as shown
    assert.equal(env.$("rec-badge").hidden, false);
    env.advance(7000);
    await env.$("rec-stop").click(); await settle();
    assert.match(env.$("file-hint").textContent, /^Recorded answer · 0:0[67]/);   // the drill's own take, timed from its start
  } finally { env.cleanup(); }
});

/* ---------- Next steps:POST /sessions/{id}/followups (api-service followups.py), else the page's own picks ---------- */
const ASK = "What would you measure next time?";
// A graded answer with a weak area and the grader's follow-up question (with a stray space, as text can come).
const WEAK = { ...RESULT, evaluation: { evaluation: { scores: { relevance: 4, structure: 4, specificity: 2 },
  highest_priority_weakness: "specificity", recommended_follow_up: ASK + " " } } };
// The server's picks, in followups.py's shape: a content goal, then the optional follow-up question.
const API_GOAL = { kind: "content", area: "specificity", instruction: "Name the tool, the number and the people involved.",
  baseline: 2, goal: { metric: "content.scores.specificity", op: ">=", target: 3 } };
const API_ASK = { kind: "content", area: "follow-up", optional: true, question: { question_id: "", question_text: ASK },
  instruction: "Answer the interviewer's follow-up as you would in the room." };
const PICKS = { status: 200, body: { followups: [API_GOAL, API_ASK] } };
// The page's own content goal is written as followups.py writes it, so both cards read the same; their texts differ.
const API_GOAL_TEXT = "Goal: specificity at least 3 / 5 (now 2 / 5)", LOCAL_TEXT = "Answer the same question again, focusing on specificity.";
const picksAsked = (env) => env.calls.filter((c) => /^\/sessions\/[^/]+\/followups$/.test(c.path));
const source = (env) => env.$("re-exercises").dataset.source;
const cards = (env) => env.$("re-exercises").children;
const part = (card, tag) => card.children.find((c) => c.tagName === tag);
const goalOf = (card) => card.children.find((c) => c.className === "goal")?.textContent;
// A retry's answer comes back as its own saved session, s2.
const retryAware = (req) => (req.body.get("parent_session_id")
  ? { status: 200, body: { ...WEAK, session_id: "s2", question: { question_id: req.body.get("question_id"), question_text: req.body.get("question_text") },
    history: { saved: true, parent_session_id: req.body.get("parent_session_id") } } }
  : { status: 200, body: WEAK });

test("Next steps: a saved answer's picks come from POST /sessions/{id}/followups (cookie, page header), and its goal opens a retry of it", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/analyze") return retryAware(req);
    if (req.path === "/sessions/s1/followups") return PICKS;
  } });
  try {
    await settle();
    await analyzeVideo(env); await settle();
    const asked = picksAsked(env);
    assert.equal(asked.length, 1);
    assert.equal(asked[0].path, "/sessions/s1/followups");
    assert.equal(asked[0].method, "POST");
    assert.equal(asked[0].cookie, true);
    assert.equal(asked[0].headers["X-GRC-Page"], "1");
    assert.equal(source(env), "api");
    assert.equal(cards(env).length, 2);
    assert.equal(part(cards(env)[0], "P").textContent, API_GOAL.instruction);
    assert.equal(goalOf(cards(env)[0]), API_GOAL_TEXT);
    await part(cards(env)[0], "BUTTON").click();
    assert.equal(onScreen(env), "retry");
    assert.equal(env.$("retry-goal").textContent, API_GOAL_TEXT);
    await env.chooseFile("retry-take.webm"); await settle();
    await env.$("go").click(); await settle(20);
    const sent = env.calls.filter((c) => c.path === "/analyze").at(-1).body;
    assert.equal(sent.get("parent_session_id"), "s1");
    assert.equal(sent.get("question_text"), "Tell me about a project.");
    assert.equal(onScreen(env), "results");
    assert.equal(env.$("goal-hero").hidden, false);               // the server's goal, checked on the new answer
    assert.match(env.$("re-goal-check").children[0].children[1].textContent, /^Specificity: 2 \/ 5 → 2 \/ 5 \(goal: specificity at least 3 \/ 5\)$/);
  } finally { env.cleanup(); }
});

test("Next steps: the server's picks may come as {followups: [...]}, a list, or a single item", async () => {
  for (const body of [{ followups: [API_GOAL] }, [API_GOAL, API_ASK], API_GOAL]) {
    const how = JSON.stringify(body).slice(0, 20);
    const env = await loadApp({ route: (req) => {
      if (req.path === "/analyze") return { status: 200, body: WEAK };
      if (req.path === "/sessions/s1/followups") return { status: 200, body };
    } });
    try {
      await settle();
      await analyzeVideo(env); await settle();
      assert.equal(source(env), "api", how);
      assert.equal(goalOf(cards(env)[0]), API_GOAL_TEXT, how);
    } finally { env.cleanup(); }
  }
});

test("Next steps: a 404, a 500, no answer, an empty list or items with nothing in them keep the page's own picks (data-source local)", async () => {
  const replies = {
    404: () => ({ status: 404, body: { detail: "No saved session with that id for this browser." } }),
    500: () => ({ status: 500, body: { detail: "Internal Server Error" } }),
    network: () => Promise.reject(new Error("unreachable")),
    empty: () => ({ status: 200, body: { followups: [] } }),
    junk: () => ({ status: 200, body: { followups: [null, {}, { kind: "content", question: { question_id: "" } }] } }),
  };
  for (const [how, reply] of Object.entries(replies)) {
    const env = await loadApp({ route: (req) => {
      if (req.path === "/analyze") return { status: 200, body: WEAK };
      if (req.path === "/sessions/s1/followups") return reply();
    } });
    try {
      await settle();
      await analyzeVideo(env); await settle();
      assert.equal(picksAsked(env).length, 1, how);
      assert.equal(source(env), "local", how);
      assert.equal(cards(env).length, 2, how);                       // never left empty
      assert.equal(part(cards(env)[0], "P").textContent, LOCAL_TEXT, how);
      assert.equal(part(cards(env)[1], "BLOCKQUOTE").textContent, "“" + ASK + "”", how);
      assert.equal(onScreen(env), "results", how);
      assert.equal(env.$("re-notices").children.length, 0, how);    // nothing said about it
    } finally { env.cleanup(); }
  }
});

test("Next steps: the sample, and an answer whose result isn't kept here (not saved, not stored, a saved grade), never ask the server", async () => {
  const kept = { saved: true, parent_session_id: null };
  const results = {
    sample: { ...WEAK, session_id: "sample", sample: true, history: kept },
    "not saved": { ...WEAK, history: { saved: false, reason: "history_unavailable" } },
    "ID taken": { ...WEAK, history: { saved: false, reason: "session_id_taken" } },
    "not stored": { ...WEAK, history: { ...kept, result_stored: false } },
    "saved grade": { ...WEAK, audio: null, visual: null, unavailable: [{ service: "storage" }], history: { saved: false, reason: "graded_earlier" } },
    "no history": { ...WEAK, history: undefined },
  };
  for (const [how, result] of Object.entries(results)) {
    const env = await loadApp({ route: (req) => {
      if (req.path === "/sample" || req.path === "/analyze") return { status: 200, body: result };
      if (/\/followups$/.test(req.path)) return PICKS;
    } });
    try {
      await settle();
      if (result.sample) { await env.$("sample").click(); await settle(); } else { await analyzeVideo(env); await settle(); }
      assert.equal(onScreen(env), "results", how);
      assert.equal(picksAsked(env).length, 0, how);
      assert.equal(source(env), "local", how);
      assert.equal(part(cards(env)[0], "P").textContent, LOCAL_TEXT, how);
    } finally { env.cleanup(); }
  }
});

test("Next steps: the page's own picks show at once while the server is asked; its picks replace them when they come", async () => {
  const reply = deferred();
  const env = await loadApp({ route: (req) => {
    if (req.path === "/analyze") return { status: 200, body: WEAK };
    if (req.path === "/sessions/s1/followups") return reply.promise;
  } });
  try {
    await settle();
    await analyzeVideo(env); await settle();
    assert.equal(picksAsked(env).length, 1);
    assert.equal(source(env), "local");
    assert.equal(part(cards(env)[0], "P").textContent, LOCAL_TEXT);
    assert.equal(goalOf(cards(env)[0]), API_GOAL_TEXT);              // the same goal as the server's, written the same way
    reply.resolve(PICKS); await settle();
    assert.equal(source(env), "api");
    assert.equal(part(cards(env)[0], "P").textContent, API_GOAL.instruction);
    assert.equal(goalOf(cards(env)[0]), API_GOAL_TEXT);
  } finally { env.cleanup(); }
});

test("Next steps: a reply for a result no longer on screen is dropped, and a slow reply never replaces a newer one", async () => {
  // Analyze (s1), then the sample: s1's late picks stay off the sample's page.
  let reply = deferred();
  let env = await loadApp({ route: (req) => {
    if (req.path === "/analyze") return { status: 200, body: WEAK };
    if (req.path === "/sample") return { status: 200, body: { ...WEAK, session_id: "sample", sample: true } };
    if (req.path === "/sessions/s1/followups") return reply.promise;
  } });
  try {
    await settle();
    await analyzeVideo(env); await settle();
    await env.nav("practice").click();
    await env.$("sample").click(); await settle();
    assert.equal(env.$("re-sample").hidden, false);
    reply.resolve(PICKS); await settle();
    assert.equal(source(env), "local");
    assert.equal(part(cards(env)[0], "P").textContent, LOCAL_TEXT);
  } finally { env.cleanup(); }
  // Analyze (s1, its reply held), then Progress → Open s1, whose reply comes first: the held one arrives last.
  const replies = [];
  const newer = { status: 200, body: { followups: [{ ...API_GOAL, instruction: "The newer pick." }] } };
  env = await loadApp({ route: (req) => {
    if (req.path === "/sessions/s1/followups") { reply = deferred(); replies.push(reply); return reply.promise; }
    if (req.path === "/analyze") return { status: 200, body: WEAK };
    if (req.path === "/sessions/s1") return { status: 200, body: { session: { created_at: "2026-12-01T10:00:00Z" }, result: WEAK } };
    return pastRoute(req);
  } });
  try {
    await settle();
    await analyzeVideo(env); await settle();
    await env.nav("progress").click(); await settle();
    await openPast(env); await settle();
    assert.equal(replies.length, 2);
    replies[1].resolve(newer); await settle();
    assert.equal(part(cards(env)[0], "P").textContent, "The newer pick.");
    replies[0].resolve(PICKS); await settle();
    assert.equal(source(env), "api");
    assert.equal(cards(env).length, 1);
    assert.equal(part(cards(env)[0], "P").textContent, "The newer pick.");
  } finally { env.cleanup(); }
});

test("Next steps: the server's optional follow-up question is offered once, and opens a retry of this answer with that question", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/analyze") return retryAware(req);
    if (/^\/sessions\/s\d\/followups$/.test(req.path)) return PICKS;
  } });
  try {
    await settle();
    await analyzeVideo(env); await settle();
    const asks = cards(env).filter((c) => part(c, "BLOCKQUOTE"));
    assert.equal(asks.length, 1);
    assert.equal(part(asks[0], "BLOCKQUOTE").textContent, "“" + ASK + "”");
    assert.match(asks[0].className, /\boptional\b/);
    assert.equal(part(asks[0], "H3").textContent, "Answer the interviewer's follow-up");
    await part(asks[0], "BUTTON").click();
    assert.equal(onScreen(env), "retry");
    assert.equal(env.$("retry-q-label").textContent, "The interviewer's follow-up");
    assert.equal(env.$("retry-q").textContent, ASK);
    assert.equal(env.$("retry-goal").textContent, "We'll compare this attempt with your first one.");
    // "Suggest a question" doesn't offer the same follow-up again (the grader's text has a stray space)
    await env.$("retry-regen").click();
    assert.equal(env.$("retry-q").textContent, ASK);
    assert.match(env.$("retry-alt-status").textContent, /^To get suggestions/);
    await env.chooseFile("followup-take.webm"); await settle();
    await env.$("go").click(); await settle(20);
    const sent = env.calls.filter((c) => c.path === "/analyze").at(-1).body;
    assert.equal(sent.get("question_text"), ASK);
    assert.equal(sent.get("question_id"), "");                     // free text: never the bank question's id
    assert.equal(sent.get("parent_session_id"), "s1");
    assert.equal(env.$("re-q").textContent, ASK);
  } finally { env.cleanup(); }
});

test("Next steps: 'Try a different question' doesn't offer the interviewer's follow-up once it was answered", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/analyze") return retryAware(req);
    if (/^\/sessions\/s\d\/followups$/.test(req.path)) return PICKS;
  } });
  try {
    await settle();
    await analyzeVideo(env); await settle();
    await part(cards(env).find((c) => part(c, "BLOCKQUOTE")), "BUTTON").click();
    await env.chooseFile("followup-take.webm"); await settle();
    await env.$("go").click(); await settle(20);
    assert.equal(env.$("re-q").textContent, ASK);
    await env.$("re-another").click(); await settle();
    assert.equal(onScreen(env), "practice");                        // Home's "Type a question", not the same follow-up
  } finally { env.cleanup(); }
});

test("Next steps: an answer opened from History asks for the server's picks too (its stored result has no `history`)", async () => {
  const stored = { ...WEAK };
  delete stored.history;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/sessions/s1") return { status: 200, body: { session: { created_at: "2026-12-01T10:00:00Z" }, result: stored } };
    if (req.path === "/sessions/s1/followups") return PICKS;
    if (req.path === "/analyze") return retryAware(req);
    return pastRoute(req);
  } });
  try {
    await settle();
    await env.nav("progress").click(); await settle();
    await openPast(env); await settle();
    assert.equal(onScreen(env), "results");
    assert.equal(picksAsked(env).length, 1);
    assert.equal(source(env), "api");
    assert.equal(goalOf(cards(env)[0]), API_GOAL_TEXT);
    await part(cards(env)[0], "BUTTON").click();
    assert.equal(env.$("retry-goal").textContent, API_GOAL_TEXT);
    await env.chooseFile("retry-take.webm"); await settle();
    await env.$("go").click(); await settle(20);
    assert.equal(env.calls.filter((c) => c.path === "/analyze").at(-1).body.get("parent_session_id"), "s1");
  } finally { env.cleanup(); }
});

/* ---------- round-29 audit: Results' round box follows the round ---------- */
const roundOf = (id, texts) => ({ practice_id: id, progress: {},
  questions: texts.map((t, i) => ({ question_id: id + "q" + (i + 1), question_text: t })) });
// /analyze's result for the round question sent, counted in its round
const roundAnswer = (req) => ({ status: 200, body: { ...RESULT,
  question: { question_id: req.body.get("question_id"), question_text: req.body.get("question_text") },
  practice: { practice_id: req.body.get("practice_id"), memory_updated: true } } });
// Results' "Next question →" opens the round's next question on Record; its answer goes, and Results shows it
async function answerRoundQuestion(env) {
  await env.$("re-round-next").click();
  await env.chooseFile();
  await settle();
  await env.$("go").click();
  await settle(20);
}

test("Results' round box: a new round (or none) hides it on an answer of the old round, and Home stays on screen meanwhile", async () => {
  const titles = (env) => env.$("round-list").children.map((li) => li.children[1].children[0].textContent);
  for (const change of ["a new round", "Start a new round"]) {
    let n = 0;
    const env = await loadApp({ route: (req) => {
      if (req.path === "/practice-rounds") { n++; return { status: 200, body: roundOf("p" + n, ["P" + n + " first", "P" + n + " second"]) }; }
      if (req.path === "/practice-rounds/p1") return { status: 200, body: roundOf("p1", ["P1 first", "P1 second"]) };
      if (req.path === "/analyze") return roundAnswer(req);
    } });
    try {
      await settle();
      env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
      await env.$("q-go").click();                                  // round p1
      await answerRoundQuestion(env);                               // its first question
      assert.equal(onScreen(env), "results", change);
      assert.equal(env.$("re-round").hidden, false, change);
      assert.equal(env.$("re-round-text").textContent, "Next: “P1 second”", change);
      await env.nav("practice").click(); await settle();
      if (change === "a new round") await env.$("q-go").click(); else await env.$("round-new").click();
      assert.equal(onScreen(env), "practice", change);
      assert.equal(env.$("round-panel").hidden, change !== "a new round", change);
      if (change === "a new round") assert.deepEqual(titles(env), ["P2 first", "P2 second"]);
      await env.nav("results").click();
      assert.equal(env.$("re-round").hidden, true, change + ": p1's answer isn't part of the round now");
      if (change === "a new round") {                               // p2's own answer has the box, for p2
        await env.nav("practice").click(); await settle();
        await answerRoundQuestion(env);
        assert.equal(env.calls.filter((c) => c.path === "/analyze").at(-1).body.get("question_text"), "P2 first");
        assert.equal(env.$("re-round").hidden, false);
        assert.equal(env.$("re-round-count").textContent, "1 of 2");
        assert.equal(env.$("re-round-text").textContent, "Next: “P2 second”");
      }
    } finally { env.cleanup(); }
  }
});

test("Results' round box: another tab answering the question it names moves it on, to the next one or to the follow-up", async () => {
  const env = await loadApp({ route: (req) => {
    if (req.path === "/practice-rounds") return { status: 200, body: roundOf("p1", ["P1 first", "P1 second", "P1 third"]) };
    if (req.path === "/analyze") return roundAnswer(req);
  } });
  const mine = () => JSON.parse(env.storage.get("grc_round")).answered;
  const otherTab = (answered) => env.otherTab("grc_round", JSON.stringify({ practice_id: "p1", answered }));
  try {
    await settle();
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await env.$("q-go").click();
    await answerRoundQuestion(env);                                 // "P1 first"
    assert.equal(env.$("re-round-count").textContent, "1 of 3");
    assert.equal(env.$("re-round-text").textContent, "Next: “P1 second”");
    otherTab({ ...mine(), p1q2: { session_id: "t2", mean: 3 } });   // another tab answers "P1 second"
    assert.equal(env.$("re-round").hidden, false);
    assert.equal(env.$("re-round-count").textContent, "2 of 3");
    assert.equal(env.$("re-round-text").textContent, "Next: “P1 third”");
    assert.equal(env.$("round-count").textContent, "2 of 3 answered");      // Home's card too
    await env.$("re-round-next").click();                           // the question it names, on Record
    assert.equal(env.$("q-chosen-text").textContent, "P1 third");
    assert.equal(env.$("q-chosen-label").textContent, "Practice round · question 3 of 3");
    otherTab({ ...mine(), p1q3: { session_id: "t3", mean: 4 } });   // and "P1 third", while Record is on screen
    assert.equal(onScreen(env), "record");
    await env.nav("results").click();
    assert.equal(env.$("re-round-count").textContent, "3 of 3");
    assert.equal(env.$("re-round-text").textContent, "All questions answered. Get your follow-up question.");
    assert.equal(env.$("re-round-next").textContent, "Get my follow-up question →");
  } finally { env.cleanup(); }
});

/* ---------- round-32 audit: a take started while the live hints' model is still loading ---------- */

test("a take started while the live hints' model is still loading: no 'Live estimate' if it loads (it would cover only the end of the take), its notice if it fails", async () => {
  for (const loads of [true, false]) {
    const gate = deferred();                                        // a first visit or a slow network: the model takes a while
    const env = await loadApp({ camera: true, storage: { grc_think: "0" }, modelGate: gate.promise,
      face: loads ? () => faceFrame("straight at the camera") : null });
    const frames = async (n) => { for (let i = 0; i < n; i++) env.fire(100); await settle(); };
    const take = async () => {
      await env.$("cam-on").click(); await settle();
      await env.$("rec-start").click();                             // Think time None: the 3-2-1, then the take
      env.advance(4000); await settle(250);
      assert.equal(env.recorders.at(-1).state, "recording", String(loads));
    };
    const make = document.createElement;                            // with no face, a canvas the failed model never reads
    if (!loads) document.createElement = (tag) => { const e = make(tag); if (tag === "canvas") e.getContext = () => ({}); return e; };
    try {
      await settle();
      await env.$("q-skip").click();
      await take();
      assert.equal(env.$("gaze-text").textContent, "Loading eye-contact hint…", String(loads));
      gate.resolve(); await settle(); await settle();               // it loads, or fails, partway through the take
      await frames(5);
      if (loads) assert.equal(env.$("gaze-text").textContent, "Looking at the camera");
      await env.$("rec-stop").click(); await settle();
      if (!loads) {
        assert.equal(env.$("gaze-summary").hidden, false);
        assert.equal(env.$("gaze-summary").textContent, liveHintsOffText("load"));
        continue;
      }
      assert.equal(env.$("gaze-summary").hidden, true, env.$("gaze-summary").textContent);
      await take();                                                 // the next take starts with the hints running: it gets one
      await frames(5);
      await env.$("rec-stop").click(); await settle();
      assert.equal(env.$("gaze-summary").hidden, false);
      assert.match(env.$("gaze-summary").textContent, /^Live estimate: you looked at the camera about 100%/);
    } finally { document.createElement = make; env.cleanup(); }
  }
});

/* ---------- round-35 audit: a video over 10 minutes refused before it replaces the take, Results' Back to an open Follow-up page ---------- */

const TOO_LONG = "This video is 12:00 long, and the limit is 10 minutes. Trim it or record a shorter answer.";
const CHECKING = "Checking the video's length…";
const NO_QUESTION_HINT = "No question chosen: content won't be graded.";
const video = (name) => new File([new Uint8Array(2048)], name, { type: "video/webm" });

test("a video over 10 minutes, picked or dropped, is refused before it replaces the answer: the take with its player, or the video before it, stays", async () => {
  let n = 0;
  const env = await loadApp({ ...RECORDING, videoLength: (name) => (name.startsWith("long") ? 720 : 30),
    route: (req) => { if (req.path === "/analyze") return ++n === 1 ? SERVICE_DOWN : { status: 200, body: RESULT }; } });
  try {
    await settle();
    await env.$("q-skip").click();
    await startRecording(env);
    env.advance(20000);
    await env.$("rec-stop").click(); await settle();
    await env.$("go").click(); await settle(20);                    // the upload fails: the take waits
    assert.equal(env.$("err-actions").hidden, false);
    const hint = env.$("file-hint").textContent, src = env.$("playback").src;
    assert.match(hint, /^Recorded answer · 0:20/);
    await env.$("tab-upload").click();
    for (const how of ["pick", "drop"]) {
      const f = video("long-" + how + ".webm");
      if (how === "drop") await env.$("drop").dispatch("drop", { dataTransfer: { files: [f] } });
      else { env.$("file").files = [f]; await env.$("file").dispatch("change"); }
      await settle();
      assert.equal(env.$("err-text").textContent, TOO_LONG, how);
      assert.equal(env.$("file-hint").textContent, hint, how);
      assert.equal(env.$("go").disabled, false, how);
      assert.equal(env.$("go-hint").textContent, NO_QUESTION_HINT, how);
      assert.equal(env.$("playback").hidden, false, how);
      assert.equal(env.$("playback").src, src, how);
    }
    await env.$("tab-record").click();
    assert.equal(env.$("rec-redo").hidden, false);
    await env.$("go").click(); await settle(20);
    const sent = env.calls.filter((c) => c.path === "/analyze").map((c) => c.body.get("video"));
    assert.equal(sent.length, 2);
    assert.equal(sent[1], sent[0]);                                  // the same recorded take
    assert.equal(onScreen(env), "results");
    // another video before it stays the same way
    await env.nav("practice").click();
    await env.$("q-skip").click();
    await env.chooseFile("short.webm"); await settle();
    await env.chooseFile("long-again.webm"); await settle();
    assert.equal(env.$("err-text").textContent, TOO_LONG);
    assert.match(env.$("file-hint").textContent, /^short\.webm/);
    await env.$("go").click(); await settle(20);
    assert.equal(env.calls.filter((c) => c.path === "/analyze").at(-1).body.get("video").name, "short.webm");
  } finally { env.cleanup(); }
});

test("a file refused at once (its type) only says why: a take stopped at the time limit keeps its note under Analyze", async () => {
  const env = await loadApp(RECORDING);
  try {
    await settle();
    await env.$("q-skip").click();
    await startRecording(env);
    env.advance(181000); env.every(250); await settle();             // stops itself at 3 minutes
    const note = env.$("go-hint").textContent;
    assert.match(note, /^Recording stopped at the 3-minute limit/);
    await env.$("tab-upload").click();
    await env.chooseFile("clip.m4v"); await settle();
    assert.match(env.$("err-text").textContent, /^That file type \(\.m4v\) isn't supported/);
    assert.match(env.$("file-hint").textContent, /^Recorded answer · 3:0/);
    assert.equal(env.$("go").disabled, false);
    assert.equal(env.$("go-hint").textContent, note);
  } finally { env.cleanup(); }
});

test("while a chosen video's length is read, the take stays and Analyze and 'Try the upload again' wait; one whose length can't be read is taken after the wait", async () => {
  let n = 0;
  const env = await loadApp({ ...RECORDING, videoLength: () => new Promise(() => {}),   // the browser never tells
    route: (req) => { if (req.path === "/analyze") return ++n === 1 ? SERVICE_DOWN : { status: 200, body: RESULT }; } });
  try {
    await settle();
    await env.$("q-skip").click();
    await startRecording(env);
    await env.$("rec-stop").click(); await settle();
    await env.$("go").click(); await settle(20);
    assert.equal(env.$("err-actions").hidden, false);
    const hint = env.$("file-hint").textContent;
    await env.$("tab-upload").click();
    await env.chooseFile("unreadable.webm"); await settle();
    assert.equal(env.$("file-hint").textContent, hint);
    assert.equal(env.$("go").disabled, true);
    assert.equal(env.$("go-hint").textContent, CHECKING);
    await env.$("go").click(); await env.$("err-retry").click(); await settle(20);
    assert.equal(count(env, "/analyze"), 1);                         // the take isn't sent in the video's place
    env.fire(5000); await settle();                                  // readDuration gives up: the video is taken
    assert.match(env.$("file-hint").textContent, /^unreadable\.webm/);
    assert.equal(env.$("playback").hidden, true);
    assert.equal(env.$("go").disabled, false);
    assert.equal(env.$("go-hint").textContent, NO_QUESTION_HINT);
    await env.$("go").click(); await settle(20);
    assert.equal(env.calls.filter((c) => c.path === "/analyze")[1].body.get("video").name, "unreadable.webm");
  } finally { env.cleanup(); }
});

test("Stop, then at once a video over 10 minutes: refused, and the take handed over before or after that is the answer", async () => {
  for (const handedOver of ["before", "after"]) {
    let held;
    const env = await loadApp({ ...RECORDING, videoLength: () => (held = deferred()).promise });
    try {
      await settle();
      await env.$("q-skip").click();
      await startRecording(env);
      env.holdStops = true;
      await env.$("rec-stop").click();
      await env.$("tab-upload").click();
      await env.chooseFile("long.webm"); await settle();
      if (handedOver === "before") {
        env.releaseStops(); await settle();
        assert.match(env.$("file-hint").textContent, /^Recorded answer/);
        assert.equal(env.$("go").disabled, true);                    // Analyze still waits for the video's length
        assert.equal(env.$("go-hint").textContent, CHECKING);
      }
      held.resolve(720); await settle();
      assert.equal(env.$("err-text").textContent, TOO_LONG, handedOver);
      if (handedOver === "after") { env.releaseStops(); await settle(); }      // a new answer: the message goes
      assert.match(env.$("file-hint").textContent, /^Recorded answer/, handedOver);
      assert.equal(env.$("playback").hidden, false, handedOver);
      assert.equal(env.$("rec-redo").hidden, false, handedOver);
      assert.equal(env.$("go").disabled, false, handedOver);
    } finally { env.cleanup(); }
  }
});

test("a later choice wins over a video whose length is still being read, also when it is refused at once", async () => {
  const held = {};
  const env = await loadApp({ videoLength: (name) => (name.startsWith("long") ? 720 : (held[name] = deferred()).promise) });
  try {
    await settle();
    await env.$("q-skip").click();
    await env.chooseFile("a.webm"); await env.chooseFile("b.webm"); await settle();
    held["a.webm"].resolve(30); await settle();
    assert.doesNotMatch(env.$("file-hint").textContent, /webm/);     // b.webm came after it
    assert.equal(env.$("go-hint").textContent, CHECKING);
    held["b.webm"].resolve(30); await settle();
    assert.match(env.$("file-hint").textContent, /^b\.webm/);
    assert.equal(env.$("go").disabled, false);
    // one too long after it: refused, and the earlier one still being read doesn't come in after it
    await env.chooseFile("c.webm"); await env.chooseFile("long.webm"); await settle();
    assert.equal(env.$("err-text").textContent, TOO_LONG);
    assert.match(env.$("file-hint").textContent, /^b\.webm/);
    assert.equal(env.$("go").disabled, false);
    held["c.webm"].resolve(30); await settle();
    assert.match(env.$("file-hint").textContent, /^b\.webm/);
    assert.equal(env.$("err-text").textContent, TOO_LONG);
    // the same for one refused for its type at once: Analyze is back for b.webm, and d.webm never comes in
    await env.chooseFile("d.webm"); await env.chooseFile("e.m4v"); await settle();
    assert.match(env.$("err-text").textContent, /^That file type \(\.m4v\) isn't supported/);
    assert.equal(env.$("go").disabled, false);
    assert.equal(env.$("go-hint").textContent, NO_QUESTION_HINT);
    held["d.webm"].resolve(30); await settle();
    assert.match(env.$("file-hint").textContent, /^b\.webm/);
    assert.match(env.$("err-text").textContent, /^That file type/);
  } finally { env.cleanup(); }
});

test("a chosen video set aside for an exercise comes back as it was, even if its length reads as too long only then", async () => {
  let reads = 0;
  const env = await loadApp({ videoLength: (name) => (name !== "kept.webm" ? 30 : reads++ ? 720 : null),
    route: (req) => { if (req.path === "/analyze") return { status: 200, body: RESULT }; } });
  try {
    await settle();
    await analyzeVideo(env);
    await env.nav("practice").click();
    await env.$("q-skip").click();
    await env.chooseFile("kept.webm"); await settle();             // its length can't be read: taken
    assert.match(env.$("file-hint").textContent, /^kept\.webm/);
    await env.nav("results").click();
    await env.$("re-retry").click();                                 // set aside for the retry
    await env.chooseFile("retry-take.webm"); await settle();
    await env.$("retry-back").click(); await settle();               // back: the Record page's video again
    await env.nav("practice").click();
    await env.$("q-continue-go").click();
    assert.equal(onScreen(env), "record");
    assert.match(env.$("file-hint").textContent, /^kept\.webm/);
    assert.equal(env.$("err").hidden, true);
    await env.$("go").click(); await settle();                       // Analyze reads it again, and refuses it
    assert.equal(env.$("err-text").textContent, TOO_LONG);
    assert.match(env.$("file-hint").textContent, /^kept\.webm/);
    assert.equal(count(env, "/analyze"), 1);
  } finally { env.cleanup(); }
});

test("a take or think time started while a chosen video's length is read wins: the video is dropped", async () => {
  // a take recorded meanwhile (no answer before it), and one still recording when the length comes
  for (const stopped of [true, false]) {
    let held;
    const env = await loadApp({ ...RECORDING, videoLength: () => (held = deferred()).promise,
      route: (req) => { if (req.path === "/analyze") return { status: 200, body: RESULT }; } });
    try {
      await settle();
      await env.$("q-skip").click();
      await env.$("tab-upload").click();
      await env.chooseFile("slow.webm"); await settle();
      assert.doesNotMatch(env.$("file-hint").textContent, /webm/);
      await env.$("tab-record").click();
      await startRecording(env);
      if (stopped) { await env.$("rec-stop").click(); await settle(); }
      held.resolve(30); await settle();
      if (!stopped) {
        assert.equal(env.recorders[0].state, "recording");
        assert.equal(env.$("go-hint").textContent, "Recording…");
        await env.$("rec-stop").click(); await settle();
      }
      assert.match(env.$("file-hint").textContent, /^Recorded answer/, String(stopped));
      assert.equal(env.$("playback").hidden, false, String(stopped));
      await env.$("go").click(); await settle(20);
      assert.match(env.calls.find((c) => c.path === "/analyze").body.get("video").name, /^answer-/, String(stopped));
    } finally { env.cleanup(); }
  }
  // think time: Analyze stays off through it (also once it is cancelled before the length is in)
  let held;
  const env = await loadApp({ ...CAMERA, videoLength: () => (held = deferred()).promise });
  try {
    await settle();
    await env.$("q-skip").click();
    await env.$("cam-on").click();
    await env.chooseFile("first.webm"); await settle(); held.resolve(30); await settle();
    await env.chooseFile("slow.webm"); await settle();
    await env.$("rec-start").click();
    await env.$("prep-cancel").click();
    assert.equal(env.$("go").disabled, true);                        // its length isn't in yet
    await env.$("rec-start").click();
    held.resolve(30); await settle();
    assert.equal(env.$("prep").hidden, false);
    assert.equal(env.$("go").disabled, true);                        // never Analyze during think time
    assert.match(env.$("file-hint").textContent, /^first\.webm/);
    await env.$("prep-cancel").click();
    assert.equal(env.$("go").disabled, false);
    assert.equal(env.$("go-hint").textContent, NO_QUESTION_HINT);
  } finally { env.cleanup(); }
});

test("leaving the page while a chosen video's length is read drops the video; Analyze comes back for the answer there", async () => {
  let held;
  const env = await loadApp({ videoLength: () => (held = deferred()).promise });
  try {
    await settle();
    await env.$("q-skip").click();
    await env.chooseFile("first.webm"); await settle(); held.resolve(30); await settle();
    await env.chooseFile("slow.webm"); await settle();
    assert.match(env.$("file-hint").textContent, /^first\.webm/);
    await env.nav("settings").click();
    held.resolve(30); await settle();
    assert.equal(await pressBack(env), "record");
    assert.match(env.$("file-hint").textContent, /^first\.webm/);
    assert.equal(env.$("go").disabled, false);
    assert.equal(env.$("go-hint").textContent, NO_QUESTION_HINT);
    // a drill page left by the menu, and another drill opened before the length came: it starts with no take
    await env.nav("drills").click();
    await env.$("dr-start").click();
    await env.chooseFile("drill.webm"); await settle();
    await env.nav("drills").click();
    await env.$("dr-start").click();
    assert.equal(onScreen(env), "retry");
    held.resolve(30); await settle();
    assert.match(env.$("file-hint").textContent, /^No answer yet/);
    assert.equal(env.$("go").disabled, true);
    assert.equal(env.$("go-hint").textContent, "Record or choose a video first.");
  } finally { env.cleanup(); }
});

test("a video chosen while Analyze reads the length of the one before: refused, that analysis goes on; taken, it doesn't start", async () => {
  for (const later of ["long-later.webm", "c.webm"]) {
    let reads = 0, held;
    const env = await loadApp({ videoLength: (name) => (name.startsWith("long") ? 720 : name === "a.webm" && !reads++ ? null
      : (held = deferred()).promise), route: (req) => { if (req.path === "/analyze") return { status: 200, body: RESULT }; } });
    const sent = () => env.calls.filter((c) => c.path === "/analyze").map((c) => c.body.get("video").name);
    try {
      await settle();
      await env.$("q-skip").click();
      await env.chooseFile("a.webm"); await settle();                // its length can't be read: taken
      await env.chooseFile("long.webm"); await settle();             // refused; Analyze then reads a.webm's again
      assert.match(env.$("file-hint").textContent, /^a\.webm/);
      const analyzing = env.$("go").click(); await settle();
      const first = held;
      assert.equal(env.$("go-hint").textContent, CHECKING);
      await env.chooseFile(later); await settle();
      if (later !== "c.webm") {
        assert.equal(env.$("err-text").textContent, TOO_LONG);
        assert.equal(env.$("go").disabled, true);                    // Analyze is still reading a.webm's length
        assert.equal(env.$("go-hint").textContent, CHECKING);
        first.resolve(null); await analyzing; await settle(20);
        assert.deepEqual(sent(), ["a.webm"]);
        continue;
      }
      first.resolve(null); await analyzing; await settle();
      assert.deepEqual(sent(), []);
      assert.match(env.$("file-hint").textContent, /^a\.webm/);
      held.resolve(30); await settle();
      assert.match(env.$("file-hint").textContent, /^c\.webm/);
      await env.$("go").click(); await settle(20);
      assert.deepEqual(sent(), ["c.webm"]);
    } finally { env.cleanup(); }
  }
});

test("Results opened by the menu from a Follow-up page: its Back ('← Back to the exercise') returns there with the take, also after Settings or Progress", async () => {
  let n = 0;
  const env = await loadApp({ route: (req) => (req.path === "/analyze" ? (++n === 2 ? SERVICE_DOWN : { status: 200, body: RESULT }) : pastRoute(req)) });
  try {
    await settle();
    await analyzeVideo(env);                                         // Record, then Results
    assert.equal(env.$("results-back").textContent, "← Back to home");
    await env.$("re-retry").click();
    await env.chooseFile("retry-take.webm"); await settle();
    await env.$("go").click(); await settle(20);                    // fails: the take waits with "Try the upload again"
    assert.equal(onScreen(env), "retry");
    assert.equal(env.$("err-actions").hidden, false);
    await env.nav("results").click();                                // the menu's tab for this page
    assert.equal(env.$("results-back").textContent, "← Back to the exercise");
    assert.equal(await pressBack(env), "retry");
    assert.match(env.$("file-hint").textContent, /^retry-take\.webm/);
    assert.equal(env.$("err-actions").hidden, false);
    for (const via of ["settings", "progress"]) {
      await env.nav("results").click();
      await env.nav(via).click(); await settle();
      assert.deepEqual([await pressBack(env), await pressBack(env)], ["results", "retry"], via);
      assert.match(env.$("file-hint").textContent, /^retry-take\.webm/, via);
    }
    await env.$("err-retry").click(); await settle(20);             // its result: the exercise is over
    assert.equal(onScreen(env), "results");
    assert.equal(env.calls.filter((c) => c.path === "/analyze")[2].body.get("parent_session_id"), "s1");
    assert.equal(env.$("results-back").textContent, "← Back to home");
    assert.equal(await pressBack(env), "practice");
  } finally { env.cleanup(); }
});

test("once the Follow-up page is left (Home, Drills, its own Back, a round deleted), Results' Back goes where it usually does", async () => {
  const env = await loadApp({ route: (req) => { if (req.path === "/analyze") return { status: 200, body: RESULT }; } });
  try {
    await settle();
    await analyzeVideo(env);
    for (const leave of ["practice", "drills", "retry-back"]) {
      await env.$("re-retry").click();
      await env.chooseFile("retry-take.webm"); await settle();
      await env.nav("results").click();
      assert.equal(env.$("results-back").textContent, "← Back to the exercise", leave);
      if (leave === "retry-back") { await pressBack(env); await env.$("retry-back").click(); }
      else { await env.nav(leave).click(); await env.nav("results").click(); }
      assert.equal(onScreen(env), "results", leave);
      assert.equal(env.$("results-back").textContent, "← Back to home", leave);
    }
    assert.equal(await pressBack(env), "practice");
    // a drill page: the same, and its own Back ends it
    await env.nav("drills").click();
    await env.$("dr-start").click();
    await env.chooseFile("drill-take.webm"); await settle();
    await env.nav("results").click();
    assert.equal(env.$("results-back").textContent, "← Back to the exercise");
    assert.equal(await pressBack(env), "retry");
    assert.match(env.$("file-hint").textContent, /^drill-take\.webm/);
    assert.equal(await pressBack(env), "drills");
    await env.nav("results").click();
    assert.equal(env.$("results-back").textContent, "← Back to home");
  } finally { env.cleanup(); }
  // the round's follow-up page, ended by a Delete that answers while Results is on screen
  const del = deferred();
  const env2 = await loadApp({ storage: DONE_ROUND, route: (req) => {
    if (req.path === "/practice-rounds/p1") return ROUND_P1_FOLLOWUP;
    if (req.path === "/learner/memory" && req.method === "DELETE") return del.promise;
    if (req.path === "/analyze") return { status: 200, body: RESULT };
  } });
  try {
    await settle();
    await analyzeVideo(env2);
    await env2.nav("practice").click();
    await answerFollowup(env2);
    assert.equal(env2.$("retry-q").textContent, "F1 question");
    await env2.nav("settings").click();
    const deleting = env2.$("mem-delete").click(); await settle();
    await env2.nav("results").click();
    assert.equal(env2.$("results-back").textContent, "← Back to the exercise");
    del.resolve({ status: 204 }); await deleting;
    assert.equal(env2.$("results-back").textContent, "← Back to home");
    assert.equal(await pressBack(env2), "practice");
  } finally { env2.cleanup(); }
});

/* ---------- round-36 audit: Results' buttons with a take on the Follow-up page still open ---------- */

// Results' button for an exercise: "Retry this question", the first Next steps card, or the goal's "Try again".
const pressOn = (env, how) => (how === "card" ? part(cards(env)[0], "BUTTON") : env.$(how)).click();
// Choose a take on the open Follow-up page and press Analyze; the upload fails, so the take waits with "Try the upload again".
async function takeFails(env, name) {
  await env.chooseFile(name); await settle();
  await env.$("go").click(); await settle(20);
  assert.equal(onScreen(env), "retry", name);
  assert.equal(env.$("err-actions").hidden, false, name);
  assert.equal(env.$("err-kept").textContent, ON_EXERCISE, name);
}

test("Results' 'Retry this question', Next steps card or 'Try again' for the exercise still open goes back to it with its take, as Results' Back does", async () => {
  for (const how of ["re-retry", "card", "goal-again"]) {
    let n = 0;
    const failing = how === "goal-again" ? 3 : 2;                    // the open exercise's take
    const env = await loadApp({ route: (req) => { if (req.path === "/analyze") return ++n === failing ? SERVICE_DOWN : retryAware(req); } });
    const sent = () => env.calls.filter((c) => c.path === "/analyze").at(-1).body;
    try {
      await settle();
      await analyzeVideo(env);                                       // s1, with a weak area
      if (how === "goal-again") {                                    // an exercise's answer (s2) that misses its goal
        await part(cards(env)[0], "BUTTON").click();
        await env.chooseFile("first-try.webm"); await settle();
        await env.$("go").click(); await settle(20);
        assert.equal(env.$("goal-again").hidden, false);
      }
      await pressOn(env, how);
      const title = env.$("retry-title").textContent, goal = env.$("retry-goal").textContent;
      await takeFails(env, "my-take.webm");
      await env.nav("results").click();
      assert.equal(env.$("results-back").textContent, "← Back to the exercise", how);
      await pressOn(env, how);                                       // the same button again
      assert.equal(onScreen(env), "retry", how);
      assert.equal(env.$("retry-title").textContent, title, how);
      assert.equal(env.$("retry-goal").textContent, goal, how);
      assert.match(env.$("file-hint").textContent, /^my-take\.webm/, how);
      assert.equal(env.$("err-text").textContent, SERVICE_DOWN.body.detail, how);
      assert.equal(env.$("err-actions").hidden, false, how);
      assert.equal(env.$("err-kept").textContent, ON_EXERCISE, how);
      await env.$("err-retry").click(); await settle(20);            // sent as that exercise's answer
      assert.equal(onScreen(env), "results", how);
      assert.equal(sent().get("video").name, "my-take.webm", how);
      assert.equal(sent().get("parent_session_id"), how === "goal-again" ? "s2" : "s1", how);
      assert.equal(env.$("results-back").textContent, "← Back to home", how);
    } finally { env.cleanup(); }
  }
});

test("a drill's 'Try again' on Results, with that drill still open with a take, goes back to it with its take too", async () => {
  // a drill answer that misses the first drill's goal (structure at least 4)
  const LOOSE = { ...RESULT, question: { question_id: "", question_text: "A drill prompt" },
    evaluation: { evaluation: { scores: { relevance: 4, structure: 2, specificity: 4 } } } };
  let n = 0;
  const env = await loadApp({ route: (req) => { if (req.path === "/analyze") return ++n === 2 ? SERVICE_DOWN : { status: 200, body: LOOSE }; } });
  try {
    await settle();
    await env.nav("drills").click();
    await env.$("dr-start").click();
    await env.chooseFile("drill-1.webm"); await settle();
    await env.$("go").click(); await settle(20);
    assert.equal(env.$("goal-again").hidden, false);
    await env.$("goal-again").click();
    const prompt = env.$("retry-q").textContent;
    await takeFails(env, "drill-2.webm");
    await env.nav("results").click();
    await env.$("goal-again").click();
    assert.equal(onScreen(env), "retry");
    assert.equal(env.$("retry-q").textContent, prompt);
    assert.match(env.$("file-hint").textContent, /^drill-2\.webm/);
    assert.equal(env.$("err-actions").hidden, false);
    await env.$("err-retry").click(); await settle(20);
    assert.equal(env.calls.filter((c) => c.path === "/analyze").at(-1).body.get("video").name, "drill-2.webm");
  } finally { env.cleanup(); }
});

test("Results' buttons for another exercise or question discard the open exercise's take, as the line next to 'Try the upload again' says", async () => {
  let n = 0;
  const env = await loadApp({ route: (req) => { if (req.path === "/analyze") return ++n === 1 ? retryAware(req) : SERVICE_DOWN; } });
  const fresh = (what) => {
    assert.equal(onScreen(env), "retry", what);
    assert.match(env.$("file-hint").textContent, /^No answer yet/, what);
    assert.equal(env.$("err").hidden, true, what);
  };
  try {
    await settle();
    await analyzeVideo(env);                                         // s1, with a weak area
    await env.$("re-retry").click();
    await takeFails(env, "retry-take.webm");
    await env.nav("results").click();
    await pressOn(env, "card");                                      // a goal for this answer: another exercise
    fresh("a Next steps card");
    assert.equal(env.$("retry-goal").textContent, goalOf(cards(env)[0]));
    await takeFails(env, "card-take.webm");
    await env.nav("results").click();
    await env.$("re-retry").click();                                 // the plain retry: another exercise again
    fresh("'Retry this question'");
    // its question changed on the page: the retry of this answer's own question is another one
    env.$("retry-own").value = "My own question";
    await env.$("retry-own-go").click();
    await takeFails(env, "own-take.webm");
    await env.nav("results").click();
    await env.$("re-retry").click();
    fresh("another question");
    assert.equal(env.$("retry-q").textContent, "Tell me about a project.");
    // "Try a different question" (here the interviewer's follow-up): Record, without the exercise's take
    await takeFails(env, "last-take.webm");
    await env.nav("results").click();
    await env.$("re-another").click(); await settle();
    assert.equal(onScreen(env), "record");
    assert.equal(env.$("q-chosen-text").textContent, ASK);
    assert.match(env.$("file-hint").textContent, /^No answer yet/);
  } finally { env.cleanup(); }
});

test("with no take on it, the same exercise opens afresh from the answer Results shows now (here reopened from Progress)", async () => {
  const env = await loadApp({ route: (req) => (req.path === "/analyze" ? { status: 200, body: RESULT } : pastRoute(req)) });
  // "Last time" on the Follow-up page: the content score of the answer it retries
  const lastScore = () => env.$("retry-last-body").children[0].children[1].textContent;
  try {
    await settle();
    await analyzeVideo(env);                                         // s1 just answered: 4.0
    await env.$("re-retry").click();
    assert.equal(lastScore(), "4.0 / 5");
    await env.nav("progress").click(); await settle();
    await env.$("hist-rows").children[0].children.at(-1).children[0].click(); await settle();
    assert.equal(onScreen(env), "results");                         // s1 as saved: 3.3
    await env.$("re-retry").click();
    assert.equal(onScreen(env), "retry");
    assert.equal(lastScore(), "3.3 / 5");
  } finally { env.cleanup(); }
});

/* ---------- round-37 audit: Next steps cards while an exercise is open; a direct upload is done once storage has it ---------- */

test("Next steps: the server's picks that come after a card opened an exercise don't replace the cards, so that card goes back to it with its take", async () => {
  // the same exercise as the page's own first card, or another one (the server picks from its own summary of the answer)
  const OTHER = { kind: "content", area: "structure", instruction: "Use STAR.", baseline: 4,
    goal: { metric: "content.scores.structure", op: ">=", target: 5 } };
  for (const [how, picks] of [["the same exercise", PICKS], ["another exercise", { status: 200, body: { followups: [OTHER, API_ASK] } }]]) {
    const reply = deferred();
    let n = 0;
    const env = await loadApp({ route: (req) => {
      if (req.path === "/analyze") return ++n === 1 ? retryAware(req) : SERVICE_DOWN;
      if (req.path === "/sessions/s1/followups") return reply.promise;
    } });
    try {
      await settle();
      await analyzeVideo(env);                                       // s1, with the page's own picks
      assert.equal(source(env), "local", how);
      await pressOn(env, "card");                                    // before the server's picks come
      const title = env.$("retry-title").textContent, goal = env.$("retry-goal").textContent;
      reply.resolve(picks); await settle();
      await takeFails(env, "my-take.webm");
      await env.nav("results").click();
      assert.equal(source(env), "local", how);                       // the cards that opened it stay
      assert.equal(part(cards(env)[0], "P").textContent, LOCAL_TEXT, how);
      await pressOn(env, "card");                                    // the same card again
      assert.equal(onScreen(env), "retry", how);
      assert.equal(env.$("retry-title").textContent, title, how);
      assert.equal(env.$("retry-goal").textContent, goal, how);
      assert.match(env.$("file-hint").textContent, /^my-take\.webm/, how);
      assert.equal(env.$("err-actions").hidden, false, how);
    } finally { env.cleanup(); }
  }
});

test("Next steps: the page's own card is the server's exercise too, so on the answer reopened from Progress it goes back to the exercise with its take", async () => {
  const stored = { ...WEAK };
  delete stored.history;
  let n = 0, asks = 0;
  const env = await loadApp({ route: (req) => {
    if (req.path === "/analyze") return ++n === 1 ? retryAware(req) : SERVICE_DOWN;
    if (req.path === "/sessions/s1/followups") return ++asks === 1 ? PICKS : { status: 500, body: { detail: "Internal Server Error" } };
    if (req.path === "/sessions/s1") return { status: 200, body: { session: { created_at: "2026-12-01T10:00:00Z" }, result: stored } };
    return pastRoute(req);
  } });
  try {
    await settle();
    await analyzeVideo(env);
    assert.equal(source(env), "api");
    await pressOn(env, "card");                                      // the server's card
    const title = env.$("retry-title").textContent, goal = env.$("retry-goal").textContent;
    await takeFails(env, "my-take.webm");
    await env.nav("progress").click(); await settle();
    await openPast(env); await settle();                             // s1 again: this time only the page's own picks
    assert.equal(source(env), "local");
    await pressOn(env, "card");
    assert.equal(onScreen(env), "retry");
    assert.equal(env.$("retry-title").textContent, title);
    assert.equal(env.$("retry-goal").textContent, goal);
    assert.match(env.$("file-hint").textContent, /^my-take\.webm/);
  } finally { env.cleanup(); }
});

test("upload step: 'Done' only once /analyze has the whole answer (a direct upload's PUT answered, then /analyze sent), which is when Cancel lets the server finish it", async () => {
  const step = () => document.querySelector('#pc-steps [data-step="upload"]');
  const held = (req, sent) => { if (sent) req.bodySent(); return deferred().promise; };
  // [case, PUT, /analyze, Done before Cancel]: each reply held, or answered; `true`: its body sent whole
  const cases = [
    ["PUT sent, storage not answered", true, null, false],
    ["PUT answered, /analyze not sent whole", { status: 200 }, false, false],
    ["PUT answered, /analyze sent whole", { status: 200 }, true, true],
    ["multipart /analyze sent whole", null, true, true],
  ];
  for (const [how, put, analyze, done] of cases) {
    const env = await loadApp({ route: (req) => {
      if (req.path === "/uploads") return put ? TICKET : undefined;   // none: local compose, multipart
      if (req.path === "https://storage.example/put") return put === true ? held(req, true) : put;
      if (req.path === "/analyze") return held(req, analyze);
    } });
    try {
      await settle();
      await env.$("q-skip").click();
      env.$("sid").value = "interview-1";
      await env.chooseFile("answer.webm", put ? BIG : 2048); await settle();
      env.$("go").click(); await settle(20);
      env.every(250);
      assert.equal(step().dataset.state, done ? "done" : "active", how);
      assert.equal(step().querySelector(".pstep-sub").textContent, done ? "Done" : "100% of 30.0 MB", how);
      assert.equal(step().querySelector(".pstep-bar i").style.width, "100%", how);
      assert.equal(env.$("stage").textContent, done ? "Listening and watching eye contact…" : "Uploading…", how);
      await env.$("cancel").click(); await settle(20);
      assert.equal(onScreen(env), "record", how);
      // Done: the server may still save it under the typed Session ID, so it is cleared; else nothing was analyzed
      assert.equal(env.$("sid").value, done ? "" : "interview-1", how);
      assert.equal(env.$("sid-used").hidden, !done, how);
    } finally { env.cleanup(); }
  }
});

// Round 38: a suggestion still being asked for one exercise or result doesn't grey out the next one's button.
test("'Suggest a new question' still asking for an exercise that was left: the next exercise's button works", async () => {
  const reply = deferred(), next = deferred();
  let asks = 0;
  const env = await loadApp({ ...RECORDING, route: (req) => {
    if (req.path === "/questions") return (asks++ ? next : reply).promise;
    if (req.path === "/analyze") return { status: 200, body: RESULT };
  } });
  try {
    await onRetryPage(env);
    const suggested = env.$("retry-regen").click();
    await settle();
    assert.equal(env.$("retry-regen").disabled, true);
    await env.$("retry-back").click(); await settle();
    await env.$("re-retry").click();                             // another exercise, opened afresh
    assert.equal(env.$("retry-regen").disabled, false);
    const own = env.$("retry-regen").click();                    // this exercise's own ask, still out when the old one ends
    await settle();
    reply.resolve(NEW_QUESTION);
    await suggested;
    assert.equal(env.$("retry-regen").disabled, true);
    assert.equal(env.$("retry-q").textContent, "Tell me about a project.");   // the old ask changes nothing here
    next.resolve({ questions: [] });
    await own;
    assert.equal(env.$("retry-regen").disabled, false);
  } finally { env.cleanup(); }
});

test("'Try a different question' still asking for one result: the next result's button works", async () => {
  const reply = deferred(), next = deferred();
  let asks = 0;
  const env = await loadApp({ ...RECORDING, route: (req) => {
    if (req.path === "/questions") return (asks++ ? next : reply).promise;
    if (req.path === "/analyze") return { status: 200, body: { ...RESULT } };   // each reply its own, as a real one
  } });
  try {
    await settle();
    env.$("jd").value = "A job description"; env.$("cv").value = "A résumé";
    await analyzeVideo(env);
    const asked = env.$("re-another").click();
    await settle();
    assert.equal(env.$("re-another").disabled, true);
    await env.nav("practice").click();
    await analyzeVideo(env);                                     // a new result on Results
    assert.equal(env.$("re-another").disabled, false);
    assert.equal(env.$("re-another-status").textContent, "");
    const own = env.$("re-another").click();                     // this result's own ask, still out when the old one ends
    await settle();
    reply.resolve(NEW_QUESTION);
    await asked;
    assert.equal(env.$("re-another").disabled, true);
    assert.match(env.$("re-another-status").textContent, /^Finding/);
    next.resolve({ questions: [] });
    await own;
    assert.equal(env.$("re-another").disabled, false);
  } finally { env.cleanup(); }
});

test("an exercise opens as a popup over Results; its answer's goal pops up first, and Keep going retries it on a new question", async () => {
  const env = await loadApp({ route: (req) => { if (req.path === "/analyze") return retryAware(req); } });
  try {
    await settle();
    await analyzeVideo(env);                                         // s1, with a weak area
    await part(cards(env)[0], "BUTTON").click();
    assert.equal(onScreen(env), "retry");
    assert.equal(env.$("view-results").getAttribute("data-behind"), "");   // drawn behind, and inert
    assert.equal(env.$("view-results").getAttribute("inert"), "");
    assert.equal(globalThis.document.body.classList.contains("popup-open"), true);
    const goal = env.$("retry-goal").textContent;
    await env.chooseFile("first-try.webm"); await settle();
    await env.$("go").click(); await settle(20);                     // s2: misses its goal
    assert.equal(onScreen(env), "results");
    assert.equal(env.$("view-results").getAttribute("data-behind"), null);
    assert.equal(globalThis.document.body.classList.contains("popup-open"), false);
    assert.equal(env.$("goal-pop").hidden, false);                   // the goal first, in its popup
    assert.equal(env.$("goal-keep").hidden, false);
    assert.equal(env.$("goal-try").textContent, "· try 2");
    await env.$("goal-keep").click();
    assert.equal(env.$("goal-pop").hidden, true);
    assert.equal(onScreen(env), "retry");
    assert.equal(env.$("retry-attempt").textContent, "attempt 3");
    assert.equal(env.$("retry-goal").textContent.split(" (now")[0], goal.split(" (now")[0]);   // same goal, from where s2 got to
    assert.notEqual(env.$("retry-q").textContent, "");
    assert.match(env.$("retry-q-label").textContent, /new question|follow-up/);
  } finally { env.cleanup(); }
});
