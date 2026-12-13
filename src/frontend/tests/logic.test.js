// Unit tests for logic.js (no browser, no server). Run: cd src/frontend && npm test
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  num, fmt, pct, clock, questionOf, notGradedReason, graded, measures, longestLookaway,
  localFollowups, goalCheck, metricOf, goalText, fromFollowup, serverFollowups, keptOnServer, verdict, STAR, TIPS, prepPhase, thinkSeconds, reviewMoments,
  paceSeries, paceSummary, findHedges, hedgeCounts, noExercisesText, QUESTION_BANK, pickFresh, answerNotes,
  errorDetail, sentence, fromRag, fallsBackToQuestions, roundFallbackNote, ROUNDS_NEED_COOKIES_TEXT, CALIBRATION_NEEDS_COOKIES_TEXT,
  historyNote, forgetText, profileTooLong, PROFILE_MAX_CHARS, healthSummary, noIdentity, identityText, UPLOAD_LOST_AGAIN_TEXT,
  uploadStep, MULTIPART_MAX_BYTES, videoType, questionKey, sameExercise,
  uploadErrorText, TOO_LARGE_TEXT, uploadRoute, NEEDS_COOKIES_TEXT, uploadNotFound, uploadLost, uploadAlreadyAnalyzed, analysisFailure, analysisMayFinish,
  MAX_VIDEO_S, videoTooLong, recordingStoppedText, recordingShare, liveHintsOffText, sessionIdProblem, SESSION_ID_NEEDS_COOKIES_TEXT,
  SESSION_ID_RESERVED_TEXT, followupRoundGone, ANALYSIS_MAY_FINISH_TEXT, RESULT_NOT_STORED_TEXT,
  withdrawCode, parseWithdrawCodes, addWithdrawCode, withdrawCodesFrom, withdrawnText, roundMemoryDeleted, mergeAnswered,
  calibrationStillMeasured, calibrationRetryable, serverBusy, busyWaitSeconds, busyWaitText, BUSY_RETRIES,
  memoryTooLarge, notCountedText,
} from "../logic.js";

// A small /analyze result in the shape api-service returns.
function result(over = {}) {
  return {
    session_id: "s1",
    question: { question_id: "q1", question_text: "Tell me about a project you led." },
    audio: {
      duration_s: 60, transcript: "Um so I led the migration",
      words: [{ word: "Um", start: 0, end: 0.3 }, { word: "so", start: 0.4, end: 0.6 }, { word: "I", start: 0.7, end: 0.8 }],
      metrics: { speaking_rate_wpm: 140, filler_count: 1, pause_count: 2, long_pause_count: 0,
        filler_words: [{ text: "Um", start: 0 }], pauses: [] },
    },
    visual: { windows: [0, 2, 4, 6].map((t) => ({ start: t, end: t + 2, face_visible: true, gaze_on_camera_ratio: 0.9 })) },
    delivery_signals: { gaze_on_camera_ratio_mean: 0.9 },
    evaluation: { evaluation: { scores: { relevance: 4, specificity: 2, structure: 3 }, highest_priority_weakness: "specificity",
      retry_instruction: "Name the numbers." } },
    grading: { status: "done", reason: null },
    ...over,
  };
}
const withAudio = (metrics, extra = {}) => {
  const r = result();
  r.audio = { ...r.audio, ...extra, metrics: { ...r.audio.metrics, ...metrics } };
  return r;
};

test("formatting never turns a missing value into zero", () => {
  assert.equal(num(null), null);
  assert.equal(num(NaN), null);
  assert.equal(fmt(null, 1), "—");
  assert.equal(pct(undefined), "—");
  assert.equal(pct(0.725), "73%");
  assert.equal(clock(95), "1:35");
});

test("questionOf reads the question, or null without one", () => {
  assert.deepEqual(questionOf(result()), { question_id: "q1", question_text: "Tell me about a project you led." });
  assert.equal(questionOf(result({ question: { question_id: null, question_text: null } })), null);
});

test("questionOf keeps a company practice answer's company, so a retry or an exercise is graded with the same guidance", () => {
  const amazon = { company: "amazon", competency: "Ownership", guidance: "Customer obsession…" };
  const r = result({ evaluation: { evaluation: { scores: { relevance: 3 } }, company_context: amazon } });
  const q = { question_id: "q1", question_text: "Tell me about a project you led." };
  assert.deepEqual(questionOf(r), { ...q, company_context: { company: "amazon" } });
  assert.deepEqual(questionOf(result({ evaluation: { evaluation: {}, company_context: {} } })), q);   // general practice
  assert.deepEqual(questionOf(result({ evaluation: null })), q);
  assert.equal(questionOf(result({ question: { question_id: null, question_text: null }, evaluation: { company_context: amazon } })), null);
  // an exercise on the same question keeps it; the interviewer's follow-up is a new question, outside the company bank
  assert.deepEqual(fromFollowup({ kind: "content", area: "relevance" }, r).question.company_context, { company: "amazon" });
  assert.equal(fromFollowup({ kind: "content", question: "What would you change?" }, r).question.company_context, undefined);
});

test("a round refused because the practice memory was deleted meanwhile is told apart from a stale revision", () => {
  assert.equal(roundMemoryDeleted(409, { detail: "Practice memory was deleted while this request was running; start again" }), true);
  assert.equal(roundMemoryDeleted(409, { detail: { reason: "memory_deleted" } }), true);
  assert.equal(roundMemoryDeleted(409, { detail: "Supply the latest memory revision before editing the profile" }), false);
  assert.equal(roundMemoryDeleted(409, { detail: "Learner state changed while selecting questions; retry selection" }), false);
  assert.equal(roundMemoryDeleted(409, null), false);
  assert.equal(roundMemoryDeleted(404, { detail: "Learner memory does not exist" }), false);
});

test("graded accepts nested and flat evaluations, and needs scores", () => {
  assert.equal(graded(result()).highest_priority_weakness, "specificity");
  assert.equal(graded(result({ evaluation: { scores: { relevance: 3 } } })).scores.relevance, 3);
  assert.equal(graded(result({ evaluation: null })), null);
  assert.equal(graded(result({ evaluation: { evaluation: { content_feedback: [] } } })), null);
});

test("notGradedReason tells no question, no speech and outages apart", () => {
  assert.equal(notGradedReason(result({ grading: { status: "skipped", reason: "no_speech" } })), "no_speech");
  assert.equal(notGradedReason(result({ grading: undefined, question: {} })), "no_question");
  assert.equal(notGradedReason(result({ grading: undefined, unavailable: [{ service: "audio" }] })), "audio_unavailable");
  assert.equal(notGradedReason(result({ grading: undefined, unavailable: [{ service: "rag" }] })), "rag_unavailable");
});

test("measures computes fillers per minute and the content mean", () => {
  const m = measures(withAudio({ filler_count: 6 }));
  assert.equal(m.duration_s, 60);
  assert.equal(m.fillers_per_min, 6);
  assert.equal(m.score_mean, 3);
  assert.equal(m.gaze_on_camera, 0.9);
});

test("measures falls back to the window mean when delivery_signals has no gaze", () => {
  const r = result({ delivery_signals: {} });
  r.visual.windows[0].gaze_on_camera_ratio = 0.5;
  assert.ok(Math.abs(measures(r).gaze_on_camera - 0.8) < 1e-9);
});

test("longestLookaway finds the longest run of looking away while visible", () => {
  const W = [
    { start: 0, end: 2, face_visible: true, gaze_on_camera_ratio: 0.2 },
    { start: 2, end: 4, face_visible: true, gaze_on_camera_ratio: 0.9 },
    { start: 4, end: 6, face_visible: true, gaze_on_camera_ratio: 0.1 },
    { start: 6, end: 8, face_visible: true, gaze_on_camera_ratio: 0.3 },
    { start: 8, end: 10, face_visible: true, gaze_on_camera_ratio: 0.4 },
  ];
  assert.deepEqual(longestLookaway(W), { start: 4, end: 10, seconds: 6 });
});

test("a missing face is not looking away", () => {
  const W = [
    { start: 0, end: 2, face_visible: false, gaze_on_camera_ratio: null },
    { start: 2, end: 4, face_visible: false, gaze_on_camera_ratio: null },
  ];
  assert.equal(longestLookaway(W).seconds, 0);
});

test("localFollowups: content first, at most two, one goal each", () => {
  const r = withAudio({ filler_count: 5, long_pause_count: 3 });
  const xs = localFollowups(r);
  assert.equal(xs.length, 2);
  assert.deepEqual(xs.map((x) => x.area), ["specificity", "fillers"]);
  assert.deepEqual(xs[0].goal, { metric: "content.scores.specificity", op: ">=", target: 3 });
  assert.deepEqual(xs[1].goal, { metric: "filler_count", op: "<", target: 3 });
  assert.equal(xs[1].baseline, 5);
});

test("localFollowups: nothing to fix gives nothing", () => {
  const r = result();
  r.evaluation.evaluation.scores = { relevance: 5 };
  r.evaluation.evaluation.highest_priority_weakness = "relevance";
  assert.deepEqual(localFollowups(r), []);
});

test("localFollowups: only sustained look-aways become an eye-contact exercise", () => {
  const r = result({ evaluation: null });
  r.visual.windows = [0, 2, 4, 6].map((t) => ({ start: t, end: t + 2, face_visible: true, gaze_on_camera_ratio: 0.1 }));
  const xs = localFollowups(r);
  assert.equal(xs[0].kind, "eye_contact");
  assert.equal(xs[0].goal.metric, "lookaway_s");
  r.visual.windows = r.visual.windows.slice(0, 2);                    // 4 s: a glance, not an exercise
  assert.deepEqual(localFollowups(r), []);
});

test("localFollowups adds the interviewer's follow-up as an optional extra", () => {
  const r = result();
  r.evaluation.evaluation.recommended_follow_up = "What would you do differently?";
  const xs = localFollowups(r);
  assert.equal(xs.at(-1).optional, true);
  assert.equal(xs.at(-1).question, "What would you do differently?");
});

test("localFollowups writes each goal as api-service's followups.py does, so its card and the server's are the same exercise", () => {
  // followups.py exercises(): one point up on the weakest dimension (at most 5), then the delivery and eye-contact goals
  const SERVER = {
    specificity: { metric: "content.scores.specificity", op: ">=", target: 3 },
    fillers: { metric: "filler_count", op: "<", target: 3 },
    length: { metric: "duration_s", op: "<", target: 90 },
    pace: { metric: "speaking_rate_wpm", op: "between", target: [120, 160] },
    pauses: { metric: "long_pause_count", op: "<=", target: 1 },
    "eye contact": { metric: "lookaway_s", op: "<=", target: 4 },
  };
  const first = (r, noGrade = true) => { if (noGrade) r.evaluation = null; return localFollowups(r)[0]; };
  const away = result();
  away.visual.windows = [0, 2, 4, 6].map((t) => ({ start: t, end: t + 2, face_visible: true, gaze_on_camera_ratio: 0.1 }));
  const picks = [first(result(), false), first(withAudio({ filler_count: 5 })), first(withAudio({}, { duration_s: 150 })),
    first(withAudio({ speaking_rate_wpm: 190 })), first(withAudio({ long_pause_count: 3 })), first(away)];
  for (const x of picks) assert.deepEqual(x.goal, SERVER[x.area], x.area);
  assert.deepEqual(picks.map((x) => x.area), Object.keys(SERVER));
  const half = result();
  half.evaluation.evaluation.scores.specificity = 4.5;                // never above the rubric's 5
  assert.equal(first(half, false).goal.target, 5);
  // its card opens the same exercise as the server's card for that weakness: the same kind, title, goal and goal text
  const r = result();
  const server = fromFollowup({ kind: "content", area: "specificity", instruction: "Answer again, focusing on specificity.",
    baseline: 2, goal: SERVER.specificity }, r);
  const local = fromFollowup(localFollowups(r)[0], r);
  const open = (x) => ({ parent: "s1", exercise: x, result: r, question: x.question });
  assert.equal(sameExercise(open(local), open(server)), true);
  assert.equal(local.goalText, "specificity at least 3 / 5 (now 2 / 5)");
  assert.equal(local.goalText, server.goalText);
});

test("metricOf resolves aliases, measures and rubric dimensions", () => {
  assert.equal(metricOf({ metric: "wpm" }).key, "speaking_rate_wpm");
  assert.equal(metricOf({ metric: "lookaway_s" }).key, "lookaway");
  assert.equal(metricOf({ metric: "specificity" }).key, "score:specificity");
  assert.equal(metricOf({ metric: "scores.structure" }).key, "score:structure");
  assert.equal(metricOf({ metric: "score" }, "relevance").key, "score:relevance");
  assert.equal(metricOf({ metric: "content.scores.reflection" }).key, "score:reflection");   // practice-round follow-ups
});

test("goalText reads like a sentence", () => {
  assert.equal(goalText({ metric: "filler_count", op: "<", target: 3 }), "fillers under 3");
  assert.equal(goalText({ metric: "duration_s", op: "lt", target: 90 }), "length under 90 s");
  assert.equal(goalText({ metric: "speaking_rate_wpm", op: "between", target: [120, 160] }), "pace between 120 wpm–160 wpm");
  assert.equal(goalText({ metric: "specificity", op: ">", target: 2 }), "specificity above 2 / 5");
});

test("goalCheck: met, not met, and not measurable", () => {
  const goal = { metric: "filler_count", op: "<", target: 3, baseline: 5 };
  assert.equal(goalCheck(goal, withAudio({ filler_count: 2 }))[0].met, true);
  assert.equal(goalCheck(goal, withAudio({ filler_count: 4 }))[0].met, false);
  assert.match(goalCheck(goal, withAudio({ filler_count: 4 }))[0].text, /^Fillers: 5 → 4 \(goal: fillers under 3\)$/);
  assert.equal(goalCheck(goal, result({ audio: null }))[0].met, null);
  assert.deepEqual(goalCheck(null, result()), []);
});

test("goalCheck: pace ranges and content dimensions", () => {
  const pace = { metric: "speaking_rate_wpm", op: "between", target: [120, 160] };
  assert.equal(goalCheck(pace, withAudio({ speaking_rate_wpm: 150 }))[0].met, true);
  assert.equal(goalCheck(pace, withAudio({ speaking_rate_wpm: 190 }))[0].met, false);
  assert.equal(goalCheck({ metric: "specificity", op: ">", target: 2 }, result())[0].met, false);   // still 2
  assert.equal(goalCheck({ metric: "relevance", op: ">", target: 3 }, result())[0].met, true);
});

test("goalCheck on look-aways needs a visible face", () => {
  const goal = { metric: "lookaway_s", op: "<=", target: 4 };
  assert.equal(goalCheck(goal, result())[0].met, true);
  const hidden = result();
  hidden.visual.windows.forEach((w) => { w.face_visible = false; w.gaze_on_camera_ratio = null; });
  assert.equal(goalCheck(goal, hidden)[0].met, null);
});

test("fromFollowup turns an API item into a card", () => {
  const x = fromFollowup({ kind: "delivery", area: "fillers", instruction: "Pause instead.",
    goal: { metric: "filler_count", op: "<", target: 3 }, baseline: 4 }, result());
  assert.equal(x.title, "Cut the filler words");
  assert.equal(x.kind, "Delivery");
  assert.equal(x.goalText, "fillers under 3 (now 4)");
  assert.equal(x.tips, TIPS.filler_count);
  assert.equal(x.cta, "Re-answer this question");
  assert.equal(x.optional, false);
});

test("fromFollowup: content items get STAR, follow-up questions replace the question", () => {
  const c = fromFollowup({ kind: "content", area: "structure", instruction: "Use STAR.", goal: { metric: "structure", op: ">", target: 3 }, baseline: 3 }, result());
  assert.equal(c.title, "Strengthen structure");
  assert.equal(c.star, true);
  assert.equal(c.tips, STAR);
  assert.equal(c.goalText, "structure above 3 / 5");                  // baseline equals target: no "(now …)"
  const f = fromFollowup({ kind: "content", area: "follow-up", optional: true, question: "Why that tool?", instruction: "Answer it." }, result());
  assert.equal(f.optional, true);
  assert.equal(f.question.question_text, "Why that tool?");
  assert.equal(f.cta, "Answer the follow-up");
  assert.equal(f.goal, null);
});

test("fromFollowup: the server's follow-up question object (no question_id), trimmed; one without text is no question", () => {
  const f = fromFollowup({ kind: "content", area: "follow-up", optional: true, question: { question_id: "", question_text: " Why that tool? " },
    instruction: "Answer it." }, result());
  assert.deepEqual(f.question, { question_id: "", question_text: "Why that tool?" });
  assert.deepEqual(f.followup, f.question);
  assert.equal(f.kind, "Follow-up question");
  assert.equal(f.optional, true);
  const empty = fromFollowup({ kind: "content", area: "relevance", question: { question_id: "" }, instruction: "Answer again." }, result());
  assert.equal(empty.followup, null);
  assert.equal(empty.question.question_text, result().question.question_text);   // the answer's own question
  assert.equal(empty.cta, "Re-answer this question");
});

test("serverFollowups: {followups: [...]}, a list or one item; items with nothing to do are dropped", () => {
  const goal = { kind: "delivery", area: "fillers", instruction: "Pause.", goal: { metric: "filler_count", op: "<", target: 3 } };
  const ask = { kind: "content", area: "follow-up", optional: true, question: { question_id: "", question_text: "Why?" } };
  assert.deepEqual(serverFollowups({ followups: [goal, ask] }), [goal, ask]);
  assert.deepEqual(serverFollowups([goal]), [goal]);
  assert.deepEqual(serverFollowups(goal), [goal]);
  assert.deepEqual(serverFollowups({ followups: [] }), []);
  assert.deepEqual(serverFollowups({ followups: [null, {}, { kind: "content", question: { question_id: "" } }, "x"] }), []);
  assert.deepEqual(serverFollowups({ followups: "nope" }), []);
  for (const j of [null, undefined, "", 3, {}]) assert.deepEqual(serverFollowups(j), [], String(j));
});

test("keptOnServer: only a saved answer of this browser's whose result is stored (or one reopened from History)", () => {
  const r = (history, more = {}) => ({ session_id: "s1", history, ...more });
  assert.equal(keptOnServer(r({ saved: true, parent_session_id: null })), true);
  assert.equal(keptOnServer(r({ saved: true, result_stored: false })), false);
  assert.equal(keptOnServer(r({ saved: false, reason: "no_cookie" })), false);
  assert.equal(keptOnServer(r({ saved: false, reason: "graded_earlier" })), false);
  assert.equal(keptOnServer(r(undefined)), false);
  assert.equal(keptOnServer(r({ saved: true }, { sample: true })), false);
  assert.equal(keptOnServer(r({ saved: true }, { session_id: "" })), false);
  // reopened: GET /sessions/{id} gave its stored result, which has no `history` of its own
  assert.equal(keptOnServer(r(undefined), { session: {}, result: {} }), true);
  assert.equal(keptOnServer(r(undefined), { session: {}, result: null }), false);
  assert.equal(keptOnServer(r(undefined, { sample: true }), { session: {}, result: {} }), false);
});

test("fromFollowup accepts a baseline object and unknown kinds", () => {
  const x = fromFollowup({ kind: "posture", area: "posture", instruction: "Sit up.", goal: { metric: "duration_s", op: "<", target: 90 }, baseline: { value: 120 } }, result());
  assert.equal(x.goalText, "length under 90 s (now 120 s)");
  assert.equal(x.kind, "posture");
});

test("verdict: direction depends on what counts as better", () => {
  assert.deepEqual(verdict("lower", 6.1, 3.4, "fillers_per_min"), { cls: "better", text: "↓ 2.7 better" });
  assert.deepEqual(verdict("higher", 0.7, 0.6, "gaze_on_camera"), { cls: "worse", text: "↓ 10 pts worse" });
  assert.equal(verdict("target", 180, 150, "speaking_rate_wpm").cls, "better");
  assert.equal(verdict("lower", 2, 2, "long_pause_count").text, "same");
  assert.equal(verdict("lower", null, 2, "long_pause_count").text, "—");
});

test("think time counts down, then 3-2-1, then go; no think time goes straight to the countdown", () => {
  assert.deepEqual(prepPhase(0), { phase: "think", left: 30 });
  assert.deepEqual(prepPhase(29.2), { phase: "think", left: 1 });
  assert.deepEqual(prepPhase(30), { phase: "count", left: 3 });
  assert.deepEqual(prepPhase(32.5), { phase: "count", left: 1 });
  assert.deepEqual(prepPhase(33), { phase: "go", left: 0 });
  assert.deepEqual(prepPhase(0, 0), { phase: "count", left: 3 });
  assert.deepEqual(prepPhase(-1), { phase: "think", left: 30 });
  assert.deepEqual(prepPhase(null, 0), { phase: "count", left: 3 });
});

test("review moments: merged look-aways, face out of view, fillers and long pauses, in time order", () => {
  const r = {
    visual: { windows: [
      { start: 0, end: 2, face_visible: true, gaze_on_camera_ratio: 0.9 },
      { start: 2, end: 4, face_visible: true, gaze_on_camera_ratio: 0.3 },
      { start: 4, end: 6, face_visible: true, gaze_on_camera_ratio: 0.1 },
      { start: 6, end: 8, face_visible: false, gaze_on_camera_ratio: null },
      { start: 8, end: 10, face_visible: true, gaze_on_camera_ratio: 0.8 },
    ] },
    audio: { metrics: {
      filler_words: [{ text: "Um,", start: 1.2, end: 1.4 }],
      pauses: [{ start: 9, end: 11.5, duration: 2.5, long: true }, { start: 3, end: 3.4, duration: 0.4, long: false }],
    } },
  };
  const m = reviewMoments(r);
  assert.deepEqual(m.map((x) => [x.kind, x.start, x.end]), [
    ["filler", 1.2, 1.4], ["away", 2, 6], ["noface", 6, 8], ["pause", 9, 11.5]]);
  assert.equal(m[0].label, "Filler: “um”");
  assert.equal(m[1].label, "Looked away for about 4 s");
  assert.equal(m[3].label, "Long pause (2.5 s)");
  // a short last window is "under 1 s", never "about 0 s"
  const short = reviewMoments({ visual: { windows: [{ start: 10, end: 10.4, face_visible: true, gaze_on_camera_ratio: 0.1 }] } });
  assert.equal(short[0].label, "Looked away for under 1 s");
  assert.deepEqual(reviewMoments({}), []);
  assert.deepEqual(reviewMoments({ visual: null, audio: null }), []);
});

test("think time: a saved choice is kept, anything else means 30 s, the old checkbox values still work", () => {
  assert.equal(thinkSeconds("60"), 60);
  assert.equal(thinkSeconds("120"), 120);
  assert.equal(thinkSeconds("0"), 0);          // none, and the old "off"
  assert.equal(thinkSeconds("1"), 30);         // the old "on"
  assert.equal(thinkSeconds(null), 30);
  assert.equal(thinkSeconds(""), 30);
  assert.equal(thinkSeconds("45"), 30);
  assert.deepEqual(prepPhase(0, 120), { phase: "think", left: 120 });
});

// n words evenly spread from t to t + secs
const spread = (t, secs, n) => Array.from({ length: n }, (_, i) => ({ word: "w", start: t + (i * secs) / n, end: t + ((i + 0.8) * secs) / n }));

test("pace over time: 10-second stretches every 5 s, measured from the first word", () => {
  const words = [...spread(2, 10, 20), ...spread(12, 10, 30)];    // 120 wpm, then 180 wpm
  const s = paceSeries(words);
  assert.equal(s[0].start, 2);
  assert.equal(Math.round(s[0].wpm), 120);
  assert.ok(Math.abs(s[s.length - 1].wpm - 180) < 6);      // the last stretch ends at the last word
  assert.ok(s.every((p) => p.end - p.start >= 6));
  assert.match(paceSummary(s), /^You sped up: about 1[2-5]\d words per minute at the start, 1[6-8]\d by the end\.$/);
  assert.match(paceSummary(paceSeries(spread(0, 30, 70))), /^Steady pace/);
  assert.deepEqual(paceSeries(spread(0, 8, 20)), []);              // too short for two stretches
  assert.deepEqual(paceSeries([]), []);
  assert.equal(paceSummary([]), "");
  // articulation rate (the audio service's default): a 4 s pause inside a stretch isn't speaking time
  const gap = [...spread(0, 3, 6), ...spread(7, 6, 12)];
  const pauses = [{ start: 3, end: 7, duration: 4, long: true }];
  const speech = paceSeries(gap, { pauses, mode: "speech" })[0], art = paceSeries(gap, { pauses, mode: "articulation" })[0];
  assert.ok(Math.abs(art.wpm - speech.wpm * speech.end / (speech.end - 4)) < 1e-9);
});

test("hedging words: phrases found once, longest first; 'what kind of' isn't a hedge", () => {
  const words = "I think we kind of shipped it, maybe. What kind of test? I'm not sure. I think so."
    .split(" ").map((w, i) => ({ word: w, start: i, end: i + 0.5 }));
  const found = findHedges(words);
  assert.deepEqual(found.map((h) => h.phrase), ["i think", "kind of", "maybe", "i'm not sure", "i think"]);
  assert.equal(found[1].start, 3);
  assert.equal(found[1].end, 4.5);
  assert.deepEqual(hedgeCounts(found)[0], { phrase: "i think", n: 2 });
  assert.deepEqual(findHedges([]), []);
  assert.deepEqual(findHedges([{ word: "I’m", start: 0 }, { word: "not", start: 1 }, { word: "sure", start: 2 }]).map((h) => h.phrase), ["i'm not sure"]);
});

test("next steps with no exercise: 'nothing to fix' only when speech and face were measured", () => {
  assert.match(noExercisesText(result()), /^Nothing stands out to fix/);
  assert.match(noExercisesText(result({ audio: null })), /^We didn't hear any words/);
  assert.match(noExercisesText(result({ audio: { transcript: " ", words: [], metrics: {} } })), /^We didn't hear any words/);
  assert.match(noExercisesText(result({ visual: { windows: [{ start: 0, end: 2, face_visible: false }] } })), /couldn't see your face/);
  assert.match(noExercisesText(result({ audio: null, visual: null })), /^We couldn't measure this answer/);
});

test("next steps with no exercise: a failed service is named, never blamed on the microphone or the framing", () => {
  const down = (...services) => services.map((service) => ({ service, detail: "timeout" }));
  const noAudio = noExercisesText(result({ status: "partial", audio: null, unavailable: down("audio") }));
  assert.match(noAudio, /^Speech feedback was unavailable for this answer/);
  assert.match(noAudio, /Nothing stands out in your eye contact\. Try again later/);
  assert.doesNotMatch(noAudio, /microphone/);
  const noAudioNoFace = noExercisesText(result({ audio: null, unavailable: down("audio"), visual: { windows: [{ start: 0, end: 2, face_visible: false }] } }));
  assert.match(noAudioNoFace, /^Speech feedback was unavailable.*couldn't see your face/);
  const noVisual = noExercisesText(result({ status: "partial", visual: null, unavailable: down("visual") }));
  assert.match(noVisual, /^Nothing stands out in what you said.*Eye-contact feedback was unavailable for this answer; try again later/);
  assert.doesNotMatch(noVisual, /face the camera|light in front/);
  assert.match(noExercisesText(result({ audio: null, visual: null, unavailable: down("visual") })), /^We didn't hear any words.*Eye-contact feedback was unavailable/);
  assert.match(noExercisesText(result({ audio: null, visual: null, unavailable: down("audio", "visual") })), /^Speech and eye-contact feedback were unavailable.*try again later/);
});

test("next steps with no exercise: grading down says only delivery was checked, never 'nothing to fix'", () => {
  const down = (...services) => services.map((service) => ({ service, detail: "timeout" }));
  const notGraded = { evaluation: null, grading: { status: "unavailable", reason: "rag_unavailable" } };
  const rag = noExercisesText(result({ ...notGraded, unavailable: down("rag") }));
  assert.equal(rag, "Content grading was unavailable for this answer, so only delivery was checked. " +
    "Nothing stands out in how you said it or in your eye contact. Try again later for content feedback.");
  assert.doesNotMatch(rag, /Nothing stands out to fix/);
  // the grading reason alone is enough, and the delivery part still says what wasn't measured
  assert.match(noExercisesText(result({ ...notGraded })), /^Content grading was unavailable/);
  assert.match(noExercisesText(result({ ...notGraded, unavailable: down("rag", "visual"), visual: null })),
    /only delivery was checked\. Nothing stands out in how you said it; eye-contact feedback was unavailable too\. Try again later for content/);
  assert.match(noExercisesText(result({ ...notGraded, unavailable: down("rag"), visual: { windows: [{ start: 0, end: 2, face_visible: false }] } })),
    /couldn't see your face.*Try again later for content feedback\.$/);
  // speech down: content can't be graded anyway, and the speech outage is what's named
  assert.match(noExercisesText(result({ ...notGraded, audio: null, unavailable: down("audio", "rag") })), /^Speech feedback was unavailable/);
});

test("next steps with no exercise: a saved grade without its full result isn't blamed on the microphone or camera", () => {
  const saved = result({ status: "partial", audio: null, visual: null, delivery_signals: {},
    unavailable: [{ service: "storage", detail: "The full result wasn't stored; showing the saved grade." }] });
  const text = noExercisesText(saved);
  assert.match(text, /^This answer was graded earlier/);
  assert.doesNotMatch(text, /microphone|camera/);
});

test("errorDetail reads a string, an object or a validation list, and never shows [object Object]", () => {
  assert.equal(errorDetail({ detail: "Bad session." }, 422), "Bad session.");
  assert.equal(errorDetail({ detail: "Not enough matching questions", rag: { reason: "bank_exhausted" } }, 422), "Not enough matching questions");
  assert.equal(errorDetail({ detail: { reason: "Complete all original questions first", progress: {} } }, 409), "Complete all original questions first");
  assert.equal(errorDetail({ detail: { error: "No question", reason: "no_related_question" } }, 422), "No question");
  assert.equal(errorDetail({ detail: { message: "Try later" } }, 400), "Try later");
  assert.equal(errorDetail({ detail: [{ loc: ["body", "job_description"], msg: "String should have at most 18000 characters" },
    { loc: ["body"], msg: "Field required" }] }, 422), "job description: String should have at most 18000 characters; Field required");
  assert.equal(errorDetail({ error: "boom" }, 500), "boom");
  assert.equal(errorDetail(null, 503), "The server rejected the request (503).");
  assert.equal(errorDetail({ detail: { progress: {} } }, 409), "The server rejected the request (409).");
});

test("a failed practice round falls back to untracked questions, except for api-service's own input errors", () => {
  assert.equal(fallsBackToQuestions(502, { detail: "RAG service unavailable" }), true);
  assert.equal(fallsBackToQuestions(0, null), true);
  assert.equal(fallsBackToQuestions(422, { detail: "Not enough matching questions", rag: {} }), true);
  assert.equal(fallsBackToQuestions(422, { detail: "job_description cannot be blank" }), false);
  // what api-service sends for a question-service 4xx (practice.rag): the marker sits inside detail
  assert.equal(fallsBackToQuestions(422, { detail: { message: "Not enough matching questions", rag: 422 } }), true);
  assert.equal(errorDetail({ detail: { message: "Not enough matching questions", rag: 422 } }, 422), "Not enough matching questions");
  assert.equal(fallsBackToQuestions(422, { detail: [{ loc: ["body", "company"], msg: "bad" }] }), false);
  assert.equal(fallsBackToQuestions(403, { detail: "Practice rounds need cookies. Turn them on for this site." }), true);
  // mock mode: api-service has no rounds (503), so the page asks POST /questions instead; a round answer's mock
  // /analyze is refused with the same text (422), which sending again can't change
  const mock = { detail: "Practice rounds aren't available in this demo (mock mode). Choose or type a question instead." };
  assert.equal(fallsBackToQuestions(503, mock), true);
  assert.deepEqual(analysisFailure({ status: 422, body: mock, stage: "analyze" }, { practiceId: "p1", cookieEnabled: true }),
    { msg: mock.detail, canRetry: false });
});

test("the fallback note gives the server's own reason: the question service's (in detail) or the 403 for no cookie", () => {
  const nested = { detail: { message: "Not enough matching questions", rag: 422 } };     // practice.rag's shape
  assert.equal(fromRag(nested), true);
  assert.equal(fromRag({ detail: "x", rag: {} }), true);
  assert.equal(fromRag({ detail: { message: "x" } }), false);
  assert.equal(fromRag({ detail: [{ msg: "bad", rag: 1 }] }), false);
  assert.equal(fromRag(null), false);
  assert.equal(roundFallbackNote(422, nested),
    "Not enough matching questions. These questions aren't part of a round, and some may repeat ones you've answered.");
  assert.match(roundFallbackNote(404, { detail: { message: "No questions for this role.", rag: 404 } }), /^No questions for this role\. These/);
  const noCookie = { detail: "Practice rounds need cookies. Turn them on for this site." };
  assert.equal(roundFallbackNote(403, noCookie),
    "Practice rounds need cookies. Turn them on for this site. These questions aren't part of a round: your answers get feedback but don't count toward one.");
  assert.equal(roundFallbackNote(502, { detail: "RAG service unavailable" }),
    "Practice rounds are unavailable right now, so these answers won't count toward a round.");
  assert.equal(roundFallbackNote(0, null), "Practice rounds are unavailable right now, so these answers won't count toward a round.");
  assert.equal(sentence("Done."), "Done.");
  assert.equal(sentence(" Not enough matching questions "), "Not enough matching questions.");
  assert.equal(sentence(""), "");
});

test("a practice memory too large to load or save (413): the server's text, never 'video too large', no fallback, no 'Record it again'", () => {
  const text = "Your practice memory has grown too large to load or save. Delete it in Settings (Delete practice memory) to start fresh.";
  const full = { detail: text, reason: "memory_too_large" }, older = { detail: text };   // older: before api-service sent `reason`
  assert.equal(memoryTooLarge(413, full), true);
  assert.equal(memoryTooLarge(413, older), true);
  assert.equal(memoryTooLarge(413, { detail: "Too big.", reason: "memory_too_large" }), true);
  assert.equal(memoryTooLarge(413, null), false);                                    // nginx's own 413: its body limit
  assert.equal(memoryTooLarge(413, { detail: "That video is larger than 500 MB." }), false);
  assert.equal(memoryTooLarge(500, full), false);
  // a round answer's /analyze: that text, without "Try the upload again" (a shorter video gets the same 413)
  for (const direct of [true, false]) {
    assert.deepEqual(analysisFailure({ status: 413, body: full, stage: "analyze", direct, sent: true }, { practiceId: "r1", cookieEnabled: true }),
      { msg: text, canRetry: false });
  }
  assert.deepEqual(analysisFailure({ status: 413, body: { detail: "That video is larger than 500 MB." }, stage: "analyze" }),
    { msg: "That video is larger than 500 MB.", canRetry: false });
  assert.deepEqual(analysisFailure({ status: 413, body: null, stage: "analyze", direct: true }), { msg: TOO_LARGE_TEXT, canRetry: false });
  // "Start a practice round": shown on Home, not swapped for untracked questions
  assert.equal(fallsBackToQuestions(413, full), false);
  assert.equal(fallsBackToQuestions(413, older), false);
  // a graded round answer the server couldn't save to the round (200, practice.memory_updated false)
  assert.equal(notCountedText({ memory_updated: false, error: text }, { status: "done" }),
    "This answer didn't count toward your practice round. " + text);
  assert.equal(notCountedText({ memory_updated: false, error: "Memory storage unavailable; retry with the same attempt_id" }, { status: "done" }),
    "This answer didn't count toward your practice round (Memory storage unavailable; retry with the same attempt_id). Record it again to count it.");
  assert.equal(notCountedText({ memory_updated: false, error: { reason: "Round is full" } }, { status: "done" }),
    "This answer didn't count toward your practice round (Round is full). Record it again to count it.");
  assert.equal(notCountedText({ memory_updated: false }, { status: "failed" }),
    "This answer didn't count toward your practice round because it wasn't graded. Record it again to count it.");
  assert.equal(notCountedText({ memory_updated: false }, null), "This answer didn't count toward your practice round. Record it again to count it.");
});

test("cookies off: rounds and calibration say they need cookies; an answer sent without the cookie says it wasn't kept", () => {
  assert.match(ROUNDS_NEED_COOKIES_TEXT, /^Practice rounds need cookies/);
  assert.match(ROUNDS_NEED_COOKIES_TEXT, /résumé and job description aren't saved/);
  assert.match(CALIBRATION_NEEDS_COOKIES_TEXT, /^The calibration needs cookies/);
  const noCookie = historyNote({ saved: false, reason: "no_cookie" }, false);
  assert.match(noCookie, /^This answer wasn't saved to your history: history needs cookies/);
  assert.match(noCookie, /Turn cookies on for this site/);
  assert.equal(historyNote({ saved: false, reason: "history_unavailable" }),
    "This answer wasn't saved to your history (history storage is unavailable). Download the JSON to keep it.");
  // the page has already cleared the Session ID (onResult), so the note doesn't ask the user to
  const taken = historyNote({ saved: false, reason: "session_id_taken" });
  assert.match(taken, /used by another browser\. Download the JSON to keep it\./);
  assert.match(taken, /The page cleared that Session ID under Advanced, so your next answer gets a new one\.$/);
  assert.doesNotMatch(taken, /clear the Session ID/);
  assert.equal(historyNote({ saved: true, parent_session_id: null }), "");
  assert.equal(historyNote(undefined), "");
});

test("an answer saved to history whose full result couldn't be stored says only its scores will be there", () => {
  assert.equal(RESULT_NOT_STORED_TEXT, "This answer is in your history, but its full feedback couldn't be stored, so only " +
    "its scores will be there. Download the JSON to keep it.");
  assert.equal(historyNote({ saved: true, parent_session_id: null, result_stored: false }, true), RESULT_NOT_STORED_TEXT);
  assert.equal(historyNote({ saved: true, parent_session_id: null, result_stored: true }, true), "");
  assert.equal(historyNote({ saved: false, reason: "history_unavailable", result_stored: false }, true),
    "This answer wasn't saved to your history (history storage is unavailable). Download the JSON to keep it.");
});

test("a saved grade shown without its full result says it was graded earlier, and nothing about cookies or outages", () => {
  const note = historyNote({ saved: false, reason: "graded_earlier" }, true);
  assert.equal(note, "This answer was graded earlier; only its saved grade is shown (the full feedback wasn't kept).");
  assert.equal(historyNote({ saved: false, reason: "graded_earlier" }, false), note);
});

test("'Get my follow-up question': only api-service's own 401/404 means the round is gone, not the question service's 404", () => {
  assert.equal(followupRoundGone(404, { detail: "Learner memory does not exist" }), true);
  assert.equal(followupRoundGone(401, { detail: "Not your round." }), true);
  assert.equal(followupRoundGone(404, null), true);
  // practice.rag passes the question service's 4xx on with `rag`: the round still exists
  assert.equal(followupRoundGone(404, { detail: { message: "Unknown question_id", rag: 404 } }), false);
  assert.equal(followupRoundGone(422, { detail: { message: "No unused related question is available", rag: 422 } }), false);
  assert.equal(followupRoundGone(409, { detail: { reason: "Complete all original questions first", progress: {} } }), false);
  assert.equal(followupRoundGone(502, { detail: "RAG service unavailable" }), false);
});

test("no cookie came although cookies are on: never 'cookies are off', but the server couldn't set up this browser", () => {
  const rounds = { detail: "Cookies are off in this browser, so practice rounds can't be kept. Turn cookies on for this site and try again." };
  const upload = { detail: "Cookies are off in this browser, so a direct upload can't be kept. Turn cookies on for this site and try again." };
  assert.equal(noIdentity(403, rounds), true);
  assert.equal(noIdentity(403, { detail: "Not your session." }), false);
  assert.equal(noIdentity(401, rounds), false);
  assert.equal(identityText(403, rounds, false), rounds.detail);                     // cookies off: the server's words
  for (const on of [true, undefined]) {
    const t = identityText(403, rounds, on);
    assert.match(t, /^The server couldn't set up this browser, so practice rounds can't be kept\. Reload the page/);
    assert.doesNotMatch(t, /Cookies are off/);
  }
  assert.equal(identityText(404, { detail: "Not Found" }, true), "Not Found");       // anything else as before
  assert.match(roundFallbackNote(403, rounds, true), /^The server couldn't set up this browser, .* These questions aren't part of a round/);
  assert.match(roundFallbackNote(403, rounds, false), /^Cookies are off in this browser/);
  const note = historyNote({ saved: false, reason: "no_cookie" }, true);
  assert.match(note, /^This answer wasn't saved to your history: the server couldn't set up this browser/);
  assert.match(note, /reload the page/);
  assert.doesNotMatch(note, /cookies are off|Turn cookies on/i);
  // POST /uploads refused for want of the cookie (after the page asked GET /me again): said so, no retry
  const ticket = analysisFailure({ status: 403, body: upload, stage: "ticket" }, { cookieEnabled: true });
  assert.match(ticket.msg, /^The server couldn't set up this browser, so a direct upload can't be kept\. Reload the page/);
  assert.equal(ticket.canRetry, false);
  assert.equal(analysisFailure({ status: 403, body: upload, stage: "ticket" }, { cookieEnabled: false }).msg, upload.detail);
  assert.match(analysisFailure({ status: 403, body: rounds, stage: "analyze" }, { practiceId: "p1", cookieEnabled: true }).msg,
    /^The server couldn't set up this browser, so practice rounds/);
});

test("Delete my history: answers that couldn't be deleted are counted, never 'nothing to delete'", () => {
  assert.equal(forgetText({ deleted: 3 }), "Deleted 3 saved answers.");
  assert.equal(forgetText({ deleted: 1, not_deleted: 0 }), "Deleted 1 saved answer.");
  assert.equal(forgetText({ deleted: 0 }), "There was nothing to delete.");
  assert.equal(forgetText(null), "There was nothing to delete.");
  assert.equal(forgetText({ deleted: 0, not_deleted: 5 }),
    "5 saved answers couldn't be deleted right now. Press “Delete my history” again to delete them.");
  assert.equal(forgetText({ deleted: 3, not_deleted: 2 }),
    "Deleted 3 saved answers, but 2 couldn't be deleted right now. Press “Delete my history” again to delete them.");
  assert.match(forgetText({ deleted: 0, not_deleted: 1 }), /^1 saved answer couldn't be deleted right now\. .* to delete it\.$/);
  for (const j of [{ deleted: 0, not_deleted: 1 }, { deleted: 2, not_deleted: 1 }]) {
    assert.doesNotMatch(forgetText(j), /nothing to delete/);
    assert.doesNotMatch(forgetText(j), /^Deleted \d+ saved answers?\.$/);
  }
});

test("résumé and job description: over 18,000 characters (counted like Python) is caught before sending", () => {
  assert.equal(profileTooLong("jd", "cv"), "");
  assert.equal(profileTooLong("x".repeat(PROFILE_MAX_CHARS), ""), "");
  assert.match(profileTooLong("x".repeat(PROFILE_MAX_CHARS + 1), "cv"), /^The job description is 18,001 characters\. The limit is 18,000 each/);
  assert.match(profileTooLong("jd", "y".repeat(20000)), /^The résumé is 20,000 characters/);
  assert.equal(profileTooLong("😀".repeat(PROFILE_MAX_CHARS), ""), "");     // 36,000 UTF-16 units, 18,000 characters
});

test("health pill: 'starting' is not an outage; 'down' and 'HTTP nnn' are", () => {
  assert.deepEqual(healthSummary({ services: { audio: "ok", visual: "ok", rag: "ok" } }), { down: false, starting: false, text: "API · ok" });
  assert.equal(healthSummary({ services: { audio: "mock" }, mock: true }).text, "API · ok · mock");
  // analyzing right now: the server doesn't probe, and that isn't an outage
  assert.deepEqual(healthSummary({ services: { audio: "busy", visual: "busy", rag: "busy" } }), { down: false, starting: false, text: "API · ok" });
  const s = healthSummary({ services: { audio: "starting", visual: "ok", rag: "ok" } });
  assert.equal(s.down, false); assert.equal(s.text, "API · audio starting");
  const d = healthSummary({ services: { audio: "down", visual: "starting", rag: "HTTP 500" }, history: "down" });
  assert.equal(d.down, true); assert.equal(d.text, "API · audio, rag, history down · visual starting");
  assert.equal(healthSummary(null).text, "API · ok");
});

test("upload route: direct when offered, multipart for 404 or a small file, a clear error otherwise", () => {
  const small = 5 * 1024 * 1024, big = MULTIPART_MAX_BYTES + 1, ticket = { upload_id: "u1", url: "https://storage.example/x", method: "PUT" };
  assert.equal(uploadStep("ticket", 200, big, ticket), "direct");
  assert.equal(uploadStep("ticket", 404, big, { detail: "Not Found" }), "multipart");       // local compose
  assert.equal(uploadStep("ticket", 413, big, { detail: "too large" }), "fail");
  assert.equal(uploadStep("ticket", 422, small, { detail: "bad type" }), "fail");
  assert.equal(uploadStep("ticket", 0, small, null), "multipart");                          // no answer: fall back
  assert.equal(uploadStep("ticket", 503, small, null), "multipart");
  assert.equal(uploadStep("ticket", 503, big, null), "retry");                              // too big for /analyze itself
  assert.equal(uploadStep("ticket", 200, small, {}), "multipart");                          // a reply without a URL
  assert.equal(uploadStep("put", 200, big), "direct");
  assert.equal(uploadStep("put", 204, big), "direct");
  assert.equal(uploadStep("put", 0, small), "multipart");
  assert.equal(uploadStep("put", 403, big), "retry");
  assert.equal(uploadStep("put", 0, MULTIPART_MAX_BYTES), "multipart");                     // exactly 30 MiB still fits
});

test("POST /uploads busy (429): final for every size, never the whole video to /analyze, which would refuse it the same way", () => {
  const busy = { detail: "Too many requests from this browser right now. Wait a few minutes and try again." };
  for (const size of [1024, 5 * 1024 * 1024, MULTIPART_MAX_BYTES, MULTIPART_MAX_BYTES + 1]) {
    assert.equal(uploadStep("ticket", 429, size, busy), "retry", String(size));
  }
  assert.deepEqual(analysisFailure({ status: 429, body: busy, stage: "ticket" }, { cookieEnabled: true }), { msg: busy.detail, canRetry: true });
  // the fallback stays for no answer, a server error, no direct upload here (404) and a reply without a URL
  assert.equal(uploadStep("ticket", 0, 1024, null), "multipart");
  assert.equal(uploadStep("ticket", 500, 1024, null), "multipart");
  assert.equal(uploadStep("ticket", 404, 1024, { detail: "Not Found" }), "multipart");
  assert.equal(uploadStep("ticket", 200, 1024, {}), "multipart");
});

test("/analyze refused for want of the cookie: 'Try again' once GET /me has set one, reload only when that failed too", () => {
  const sid = { detail: "Cookies are off in this browser, so an answer under a Session ID can't be kept. Turn cookies on for this site and try again." };
  const out = { status: 403, body: sid, stage: "analyze", direct: false };
  assert.deepEqual(analysisFailure(out, { sid: "mine", cookieEnabled: true, identified: true }),
    { msg: "The server couldn't set up this browser for this answer. Try again.", canRetry: true });
  const failed = analysisFailure(out, { sid: "mine", cookieEnabled: true, identified: false });
  assert.match(failed.msg, /^The server couldn't set up this browser, so an answer under a Session ID can't be kept\. Reload the page/);
  assert.equal(failed.canRetry, false);
  assert.deepEqual(analysisFailure(out, { sid: "mine", cookieEnabled: false, identified: true }), { msg: sid.detail, canRetry: false });
  // POST /uploads refused that way after call()'s own GET /me and second try: as before, no retry
  const upload = { detail: "Cookies are off in this browser, so a direct upload can't be kept. Turn cookies on for this site and try again." };
  assert.equal(analysisFailure({ status: 403, body: upload, stage: "ticket" }, { cookieEnabled: true, identified: true }).canRetry, false);
  // any other 403 is the server refusing this answer
  assert.equal(analysisFailure({ status: 403, body: { detail: "Not your session." }, stage: "analyze" }, { cookieEnabled: true, identified: true }).canRetry, false);
});

test("/analyze given up by the proxy (504), or the connection lost after the whole video was sent: it may still finish, so no re-upload", () => {
  const giveUp = { msg: ANALYSIS_MAY_FINISH_TEXT, canRetry: false };
  assert.match(ANALYSIS_MAY_FINISH_TEXT, /may still finish/);
  assert.match(ANALYSIS_MAY_FINISH_TEXT, /check Progress/i);
  // nginx's own 504 page arrives as a null body; any upload route
  for (const direct of [true, false]) {
    assert.deepEqual(analysisFailure({ status: 504, body: null, stage: "analyze", direct }), giveUp);
    assert.deepEqual(analysisFailure({ status: 0, body: null, stage: "analyze", direct, sent: true }), giveUp);
  }
  assert.deepEqual(analysisFailure({ status: 504, body: null, stage: "analyze" }, { practiceId: "p1", sid: "" }), giveUp);
  // nothing came back before the video was sent whole: the server never got it, so try again as before
  assert.deepEqual(analysisFailure({ status: 0, body: null, stage: "analyze", sent: false }),
    { msg: "Couldn't reach the server. Check that the app is running, then try again.", canRetry: true });
  // a 504 before /analyze (POST /uploads, the PUT) is no analysis: as before
  assert.equal(analysisFailure({ status: 504, body: null, stage: "ticket" }).canRetry, true);
  assert.equal(analysisFailure({ status: 504, body: null, stage: "put" }).canRetry, true);
});

test("an answer may still be saved (so its typed Session ID is used): a 504, or no answer (Cancel too) once /analyze was sent whole", () => {
  assert.equal(analysisMayFinish({ status: 504, stage: "analyze" }), true);
  assert.equal(analysisMayFinish({ status: 0, stage: "analyze", sent: true }), true);       // Cancel or a dropped connection
  assert.equal(analysisMayFinish({ status: 0, stage: "analyze", sent: false }), false);     // cut off during the upload
  assert.equal(analysisMayFinish({ status: 0, stage: "put", sent: true }), false);          // the PUT only: /analyze never went
  assert.equal(analysisMayFinish({ status: 502, stage: "analyze", sent: true }), false);
  assert.equal(analysisMayFinish({}), false);                                               // cancelled before anything was sent
});

test("upload errors: the server's reason whenever it answered, 'check your connection' only when nothing came back", () => {
  assert.match(uploadErrorText("ticket", 0, null), /^Couldn't start the upload\. Check your connection/);
  assert.match(uploadErrorText("put", 0, null), /^The upload didn't finish\. Check your connection/);
  const busy = { detail: "Too many requests from this browser right now. Wait a few minutes and try again." };
  assert.equal(uploadErrorText("ticket", 429, busy), busy.detail);
  assert.equal(uploadErrorText("ticket", 503, { detail: "Direct upload is unavailable right now." }), "Direct upload is unavailable right now.");
  assert.equal(uploadErrorText("ticket", 413, { detail: "That video is larger than 500 MB." }), "That video is larger than 500 MB.");
  assert.equal(uploadErrorText("ticket", 413, null), TOO_LARGE_TEXT);
  assert.equal(uploadErrorText("ticket", 500, null), "The server rejected the request (500).");
  assert.match(uploadErrorText("ticket", 200, {}), /didn't offer an upload address/);          // a reply without a URL
  assert.match(uploadErrorText("put", 403, null), /^The upload didn't finish\. The server rejected the request \(403\)\./);
  for (const [stage, status] of [["ticket", 429], ["ticket", 503], ["put", 403]]) {
    assert.doesNotMatch(uploadErrorText(stage, status, busy), /connection/);
  }
});

test("cookies off: a small file goes to /analyze itself; a big one asks POST /uploads, and needs cookies only where it offers a direct upload", () => {
  const big = MULTIPART_MAX_BYTES + 1, ticket = { upload_id: "u1", url: "https://storage.example/x", method: "PUT" };
  const noCookie = { detail: "Cookies are off in this browser, so a direct upload can't be kept. Turn cookies on for this site and try again." };
  assert.equal(uploadRoute(big, true), "ticket");
  assert.equal(uploadRoute(5, undefined), "ticket");                                          // unknown: as usual
  assert.equal(uploadRoute(MULTIPART_MAX_BYTES, false), "multipart");
  assert.equal(uploadRoute(big, false), "ticket");
  assert.equal(uploadStep("ticket", 404, big, { detail: "Not Found" }, false), "multipart");   // no direct upload here (local compose)
  assert.equal(uploadStep("ticket", 403, big, noCookie, false), "needs_cookies");             // offered: the next /analyze couldn't find it
  assert.equal(uploadStep("ticket", 200, big, ticket, false), "needs_cookies");
  assert.equal(uploadStep("ticket", 200, big, {}, false), "needs_cookies");
  assert.equal(uploadStep("ticket", 429, big, { detail: "busy" }, false), "retry");           // any other answer as with cookies on
  assert.equal(uploadStep("ticket", 413, big, { detail: "too large" }, false), "fail");
  assert.equal(uploadStep("ticket", 0, big, null, false), "retry");
  assert.equal(uploadStep("ticket", 200, big, ticket, true), "direct");                       // cookies on (or unknown): as before
  assert.equal(uploadStep("ticket", 403, big, noCookie), "retry");
  assert.match(NEEDS_COOKIES_TEXT, /over 30 MB need cookies/);
});

test("a lost direct upload is sent again as multipart, once, only when it fits", () => {
  const lost = { detail: "That upload wasn't found (it may have expired). Upload the video again." };
  assert.equal(uploadLost(422, lost, MULTIPART_MAX_BYTES), true);
  assert.equal(uploadLost(422, { detail: "That upload wasn’t found." }, 1), true);            // curly apostrophe
  assert.equal(uploadLost(422, lost, MULTIPART_MAX_BYTES + 1), false);                        // too big for /analyze
  assert.equal(uploadLost(422, { detail: "Unknown upload_id." }, 1), false);
  assert.equal(uploadLost(404, lost, 1), false);
  assert.equal(uploadLost(0, null, 1), false);
  assert.equal(uploadNotFound(422, lost), true);                                              // any size
  assert.equal(uploadNotFound(404, lost), false);
});

test("a failed answer: the message, and 'Try the upload again' only where it can help", () => {
  const lost = { detail: "That upload wasn't found (it may have expired). Upload the video again." };
  // a lost direct upload too big to resend as multipart: retryable (the retry uploads it anew)
  assert.deepEqual(analysisFailure({ status: 422, body: lost, stage: "analyze", direct: true }), { msg: lost.detail, canRetry: true });
  assert.equal(analysisFailure({ status: 422, body: lost, stage: "analyze", direct: false }).canRetry, false);
  // lost again on "Try the upload again": a final message, no endless loop
  assert.deepEqual(analysisFailure({ status: 422, body: lost, stage: "analyze", direct: true }, { lostAgain: true }),
    { msg: UPLOAD_LOST_AGAIN_TEXT, canRetry: false });
  assert.deepEqual(analysisFailure({ status: 0, body: null, stage: "analyze", direct: true }, { lostAgain: true }),
    { msg: "Couldn't reach the server. Check that the app is running, then try again.", canRetry: true });   // only for a lost upload
  // the gateway never answers 404/410 for a lost upload: no retry for those
  assert.equal(analysisFailure({ status: 404, body: { detail: "Not Found" }, stage: "analyze", direct: true }).canRetry, false);
  assert.equal(analysisFailure({ status: 410, body: null, stage: "analyze", direct: true }).canRetry, false);
  // a video the services measured at over 10 minutes: shown as is, and trying again won't help
  const tooLong = { detail: "This video is longer than 10 minutes. Trim it or record a shorter answer." };
  for (const direct of [true, false]) {
    assert.deepEqual(analysisFailure({ status: 422, body: tooLong, stage: "analyze", direct }), { msg: tooLong.detail, canRetry: false });
  }
  assert.equal(uploadLost(422, tooLong, 1), false);                                           // never resent as multipart
  assert.deepEqual(analysisFailure({ status: 422, body: tooLong, stage: "analyze", direct: false }, { practiceId: "p1" }),
    { msg: tooLong.detail, canRetry: false });
  // the rest as before
  assert.deepEqual(analysisFailure({ status: 0, body: null, stage: "cookies" }), { msg: NEEDS_COOKIES_TEXT, canRetry: false });
  assert.deepEqual(analysisFailure({ status: 0, body: null, stage: "analyze" }),
    { msg: "Couldn't reach the server. Check that the app is running, then try again.", canRetry: true });
  assert.deepEqual(analysisFailure({ status: 502, body: { detail: "audio down" }, stage: "analyze" }),
    { msg: "Both speech and face analysis failed for this video (audio down). Try again in a moment.", canRetry: true });
  assert.equal(analysisFailure({ status: 429, body: { detail: "Wait." }, stage: "analyze" }).canRetry, true);
  assert.deepEqual(analysisFailure({ status: 413, body: null, stage: "analyze" }), { msg: TOO_LARGE_TEXT, canRetry: false });
  assert.deepEqual(analysisFailure({ status: 409, body: { detail: "Taken." }, stage: "analyze" }, { sid: "mine" }),
    { msg: "Taken. Clear the Session ID under Advanced, or choose another.", canRetry: false });
  assert.deepEqual(analysisFailure({ status: 409, body: { detail: "Busy." }, stage: "analyze" }, { practiceId: "p1", sid: "" }),
    { msg: "Busy.", canRetry: true });
  assert.equal(analysisFailure({ status: 503, body: { detail: "Direct upload is unavailable right now." }, stage: "ticket" }).canRetry, true);
  assert.deepEqual(analysisFailure({ status: 422, body: { detail: "Not a video." }, stage: "ticket" }), { msg: "Not a video.", canRetry: false });
  assert.equal(analysisFailure({ status: 403, body: null, stage: "put" }).canRetry, true);
});

test("a 502 blames both analysis services only when api-service said so (its string detail)", () => {
  const gateway = { msg: "The analysis server couldn't be reached (502). Try again in a moment.", canRetry: true };
  // nginx's own HTML 502 (api-service down or restarting) arrives as a null body
  assert.deepEqual(analysisFailure({ status: 502, body: null, stage: "analyze" }), gateway);
  assert.deepEqual(analysisFailure({ status: 502, body: { detail: "" }, stage: "analyze" }), gateway);
  assert.deepEqual(analysisFailure({ status: 502, body: { detail: { message: "x" } }, stage: "analyze" }), gateway);
  assert.deepEqual(analysisFailure({ status: 502, body: { detail: "audio: timed out; visual: HTTP 500" }, stage: "analyze" }),
    { msg: "Both speech and face analysis failed for this video (audio: timed out; visual: HTTP 500). Try again in a moment.", canRetry: true });
});

test("an upload analyzed before (409): its own message, never 'Try the upload again' or the Session ID hint", () => {
  const taken = { detail: "That upload was already analyzed." };
  assert.equal(uploadAlreadyAnalyzed(409, taken), true);
  assert.equal(uploadAlreadyAnalyzed(409, { detail: "That session ID is already used by another browser." }), false);
  assert.equal(uploadAlreadyAnalyzed(422, taken), false);
  assert.equal(uploadLost(409, taken, 1), false);                                             // never resent on its own
  for (const ctx of [{}, { sid: "mine" }, { practiceId: "p1" }, { practiceId: "p1", sid: "" }]) {
    assert.deepEqual(analysisFailure({ status: 409, body: taken, stage: "analyze", direct: true }, ctx),
      { msg: "That upload was already analyzed.", canRetry: false });
  }
});

test("a typed Session ID: refused before the upload when cookies are off, checked for its form otherwise", () => {
  assert.equal(sessionIdProblem("", false), "");                       // none typed: nothing to refuse
  assert.equal(sessionIdProblem("mysid1", true), "");
  assert.equal(sessionIdProblem("mysid1", undefined), "");             // unknown: as if on (the server decides)
  assert.equal(sessionIdProblem("mysid1", false), SESSION_ID_NEEDS_COOKIES_TEXT);
  assert.equal(sessionIdProblem("bad id!", false), SESSION_ID_NEEDS_COOKIES_TEXT);   // clearing it is the fix either way
  assert.match(SESSION_ID_NEEDS_COOKIES_TEXT, /^A Session ID needs cookies.*Clear the Session ID under Advanced/);
  assert.match(sessionIdProblem("-x", true), /^Session ID must start with a letter or digit/);
  assert.match(sessionIdProblem("a".repeat(65), true), /max 64/);
  assert.equal(sessionIdProblem("a".repeat(64), true), "");
});

test("a typed Session ID shaped like a practice-round answer's own ID is refused before the upload", () => {
  const roundId = "p0123456789abcdef01234567_a1b2c3";                  // what Results shows for a round answer
  assert.equal(sessionIdProblem(roundId, true), SESSION_ID_RESERVED_TEXT);
  assert.equal(sessionIdProblem("p0123456789abcdef01234567_" + "a".repeat(32), true), SESSION_ID_RESERVED_TEXT);
  assert.equal(sessionIdProblem(roundId, false), SESSION_ID_NEEDS_COOKIES_TEXT);   // cookies off says that first
  // not the reserved form (api-service's PRACTICE_ID): allowed as before
  assert.equal(sessionIdProblem("p0123456789ABCDEF01234567_a1", true), "");          // upper-case hex
  assert.equal(sessionIdProblem("p0123456789abcdef0123456_a1", true), "");           // 23 hex digits
  assert.equal(sessionIdProblem("p0123456789abcdef01234567_" + "a".repeat(33), true), "");
  assert.equal(sessionIdProblem("p0123456789abcdef01234567", true), "");
  assert.match(SESSION_ID_RESERVED_TEXT, /Clear it under Advanced/);
});

test("live estimate: only from updates while recording, and none once the live hints give up", () => {
  assert.equal(recordingShare({ status: "on", share: 0.9 }, true), 0.9);
  assert.equal(recordingShare({ status: "on", share: 0.9 }, false), null);       // not recording
  assert.equal(recordingShare({ status: "starting", share: null }, true), null);
  assert.equal(recordingShare({ status: "unavailable", share: 0.9 }, true), null);
  assert.equal(recordingShare(null, true), null);                                  // hints turned off
});

test("live hints off: a model that couldn't load blames the connection, failing frames don't", () => {
  assert.match(liveHintsOffText("load"), /couldn't run in this browser \(they need an internet connection\)/);
  assert.equal(liveHintsOffText(undefined), liveHintsOffText("load"));            // an older update with no reason
  const frames = liveHintsOffText("frames");
  assert.doesNotMatch(frames, /internet|connection/);
  assert.match(frames, /stopped.*graphics.*Recording works as usual\.$/);
});

test("video length: over 10 minutes is refused before uploading, with its length and the limit", () => {
  assert.equal(MAX_VIDEO_S, 600);
  assert.equal(videoTooLong(null), "");                       // unknown length: sent; over 10 min the services refuse it (422)
  assert.equal(videoTooLong(Infinity), "");
  assert.equal(videoTooLong(180), "");
  assert.equal(videoTooLong(600.9), "");                      // 10:00 is still within the limit
  assert.equal(videoTooLong(754), "This video is 12:34 long, and the limit is 10 minutes. Trim it or record a shorter answer.");
  assert.match(videoTooLong(601), /^This video is 10:01 long/);
  assert.equal(recordingStoppedText(180), "Recording stopped at the 3-minute limit. Your answer up to then is kept.");
  assert.match(recordingStoppedText(90), /at the 1:30 limit/);
});

test("withdrawal codes: valid 64-hex codes only, each once, the newest last; the old single code is kept", () => {
  const a = "a".repeat(64), b = "0123456789abcdef".repeat(4), c = "C".repeat(64);
  assert.equal(withdrawCode(" " + a.toUpperCase() + " "), a);
  assert.equal(withdrawCode("a".repeat(63)), "");
  assert.equal(withdrawCode("g".repeat(64)), "");
  assert.equal(withdrawCode(null), "");
  assert.deepEqual(parseWithdrawCodes(JSON.stringify([a, "junk", b, a.toUpperCase(), 7, null])), [a, b]);
  assert.deepEqual(parseWithdrawCodes(null), []);
  assert.deepEqual(parseWithdrawCodes("{not json"), []);
  assert.deepEqual(parseWithdrawCodes('{"a": 1}'), []);
  // a new consent appends; the same code again moves to the end; junk changes nothing
  assert.deepEqual(addWithdrawCode([a], b), [a, b]);
  assert.deepEqual(addWithdrawCode([a, b], a), [b, a]);
  const kept = [a];
  assert.deepEqual(addWithdrawCode(kept, "nope"), [a]);
  assert.deepEqual(kept, [a]);                                 // never changes the list it was given
  // migration: the old grc_withdraw_code goes in front (it's older than any listed code), once
  assert.deepEqual(withdrawCodesFrom(null, a), [a]);
  assert.deepEqual(withdrawCodesFrom(JSON.stringify([b]), a), [a, b]);
  assert.deepEqual(withdrawCodesFrom(JSON.stringify([b, a]), a), [b, a]);
  assert.deepEqual(withdrawCodesFrom(JSON.stringify([b]), "not a code"), [b]);
  assert.deepEqual(withdrawCodesFrom(JSON.stringify([b]), c), [c.toLowerCase(), b]);
});

test("withdrawal result: the total over all calls, and a refusal is shown, not swallowed", () => {
  assert.equal(withdrawnText(0), "Nothing to withdraw: no calibrations with consent were found.");
  assert.equal(withdrawnText(1), "Done: consent withdrawn and measurements deleted for 1 calibration.");
  assert.equal(withdrawnText(3), "Done: consent withdrawn and measurements deleted for 3 calibrations.");
  const busy = "Too many requests from this browser right now. Wait a few minutes and try again.";
  assert.equal(withdrawnText(0, busy), "Couldn't withdraw: " + busy);
  assert.equal(withdrawnText(2, busy), "Couldn't withdraw: " + busy + " Consent was already withdrawn and measurements deleted for 2 calibrations.");
});

test("video type for POST /uploads: the browser's, else from the extension", () => {
  assert.equal(videoType("a.webm", "video/webm"), "video/webm");
  assert.equal(videoType("clip.MOV", ""), "video/quicktime");
  assert.equal(videoType("clip.mkv", undefined), "video/x-matroska");
  assert.equal(videoType("clip", ""), "application/octet-stream");
});

test("questionKey changes with the question, so an attempt_id is never reused for another one", () => {
  const a = { question_id: "q1", question_text: "T", practice_id: "p1" };
  assert.equal(questionKey(a), questionKey({ ...a }));
  assert.notEqual(questionKey(a), questionKey({ ...a, question_id: "q2" }));
  assert.notEqual(questionKey(a), questionKey({ ...a, practice_id: "" }));
  assert.notEqual(questionKey({ question_id: "", question_text: "A" }), questionKey({ question_id: "", question_text: "B" }));
  assert.equal(questionKey(null), "");
});

test("sameExercise: the open exercise again (same kind, answer, exercise and question), never another", () => {
  const q = { question_id: "", question_text: "Tell me about a project." };
  const goal = { metric: "content.scores.specificity", op: ">=", target: 3, area: "specificity", baseline: 2 };
  const x = { kind: "Content", title: "Strengthen Specificity", goal };
  const open = { parent: "s1", exercise: x, result: { session_id: "s1" }, question: q, attempt: 2, when: "Dec 1" };
  // new objects for the same exercise, a newer "now" and another copy of the answer (Progress' Open) are the same
  assert.equal(sameExercise(open, { ...open, exercise: { ...x, goal: { ...goal, baseline: 3 }, goalText: "new" },
    result: { session_id: "s1" }, question: { ...q }, attempt: 3, when: "" }), true);
  const retry = { parent: "s1", exercise: { title: "Retry this question", goal: null }, question: q };
  assert.equal(sameExercise(retry, { ...retry, exercise: { title: "Retry this question", goal: null } }), true);
  const drill = { parent: "", drill: "setup", promptIndex: 0, exercise: { kind: "Drill · STAR", title: "The 10-second setup",
    goal: { metric: "structure", op: ">=", target: 4 } }, question: { question_id: "d1", question_text: "A prompt" } };
  assert.equal(sameExercise(drill, { ...drill }), true);
  for (const [what, a, b] of [
    ["a drill", open, { ...open, drill: "setup" }],
    ["another drill", drill, { ...drill, drill: "action" }],
    ["a round's follow-up", open, { ...open, round: true }],
    ["another answer's", open, { ...open, parent: "s2" }],
    ["another kind", open, { ...open, exercise: { ...x, kind: "Delivery" } }],
    ["another title", open, { ...open, exercise: { ...x, title: "Retry this question" } }],
    ["another goal metric", open, { ...open, exercise: { ...x, goal: { ...goal, metric: "content.scores.relevance" } } }],
    ["another goal op", open, { ...open, exercise: { ...x, goal: { ...goal, op: ">" } } }],
    ["another goal target", open, { ...open, exercise: { ...x, goal: { ...goal, target: 4 } } }],
    ["no goal", open, { ...open, exercise: { ...x, goal: null } }],
    ["another question", open, { ...open, question: { ...q, question_text: "Another question." } }],
    ["no question", open, { ...open, question: null }],
  ]) {
    assert.equal(sameExercise(a, b), false, what);
    assert.equal(sameExercise(b, a), false, what);
  }
});

test("a round's answers: the server's record wins for a question it lists; the rest of this browser's stays", () => {
  const local = { q1: { session_id: "s-retry", mean: 4 }, q2: { session_id: "s2", mean: 3 } };
  const server = { q1: { session_id: "s-first", mean: 2 }, q3: { session_id: "s3", mean: null } };
  assert.deepEqual(mergeAnswered(local, server), { q1: { session_id: "s-first", mean: 2 }, q2: { session_id: "s2", mean: 3 },
    q3: { session_id: "s3", mean: null } });
  assert.deepEqual(local.q1, { session_id: "s-retry", mean: 4 }, "the local record isn't changed in place");
  // an older api-service sends no `answered`; odd values change nothing
  for (const none of [undefined, null, [], "q1", 3]) assert.deepEqual(mergeAnswered(local, none), local);
  assert.deepEqual(mergeAnswered(undefined, server), { q1: { session_id: "s-first", mean: 2 }, q3: { session_id: "s3", mean: null } });
  // an entry that isn't an object is skipped; a mean that isn't a number is "answered" without a score
  assert.deepEqual(mergeAnswered({}, { q1: null, q2: "yes", q3: { mean: "4" }, q4: { session_id: "s4", mean: 3.5 } }),
    { q3: { session_id: "", mean: null }, q4: { session_id: "s4", mean: 3.5 } });
});

test("a calibration upload: kept for 'Upload again' after no answer, 429, a 5xx or the 409 'still being measured'; not after another 409 or a 4xx", () => {
  const still = { detail: "This calibration is still being measured. Wait a minute, then upload it again." };
  const taken = { detail: "That session ID is already used by another browser." };
  assert.equal(calibrationStillMeasured(409, still), true);
  assert.equal(calibrationStillMeasured(409, taken), false);
  assert.equal(calibrationStillMeasured(500, still), false);
  for (const [status, body] of [[0, null], [429, { detail: "busy" }], [500, null], [503, null], [409, still]]) {
    assert.equal(calibrationRetryable(status, body), true, String(status));
  }
  for (const [status, body] of [[409, taken], [403, { detail: "needs cookies" }], [422, { detail: "gaze_task must be JSON" }]]) {
    assert.equal(calibrationRetryable(status, body), false, String(status));
  }
});

test("the instance-busy 429 is tried again by itself; the per-browser cap, rate limits and other errors are not", () => {
  const busy = { detail: "The server is busy analyzing other answers. Try again in a few minutes." };
  assert.equal(serverBusy(429, busy), true);
  assert.equal(BUSY_RETRIES, 3);
  for (const [status, body] of [
    [429, { detail: "This browser already has 2 answers being analyzed. Wait for one to finish, then try again." }],
    [429, { detail: "Too many requests from this browser right now. Wait a few minutes and try again." }],
    [429, { detail: "Rate exceeded." }], [429, null], [503, busy], [0, null],
  ]) assert.equal(serverBusy(status, body), false, status + " " + JSON.stringify(body));
});

test("the wait before trying a busy server again: its Retry-After seconds, 10 s without one, kept between 2 and 30 s", () => {
  for (const [header, s] of [["5", 5], [" 7 ", 7], ["2", 2], ["30", 30], ["1", 2], ["0", 2], ["-4", 2], ["120", 30], ["4.6", 5],
    [null, 10], [undefined, 10], ["", 10], ["soon", 10], ["Wed, 09 Dec 2026 10:00:00 GMT", 10]]) {
    assert.equal(busyWaitSeconds(header), s, String(header));
  }
  assert.equal(busyWaitText(5), "Server busy, trying again in 5 s…");
});

test("keep going: a random question not yet seen, from the pool given; none when all are seen", () => {
  const pool = [{ question_text: "A" }, { question_text: "B" }, { question_text: "C" }, null, { question_text: "" }];
  assert.equal(pickFresh(pool, new Set(), () => 0).question_text, "A");
  assert.equal(pickFresh(pool, new Set(), () => 0.99).question_text, "C");
  assert.equal(pickFresh(pool, new Set(["A", "C"]), () => 0.5).question_text, "B");
  assert.equal(pickFresh(pool, new Set(["A", "B", "C"])), null);
  assert.equal(pickFresh(undefined, new Set()), null);
  assert.ok(QUESTION_BANK.length >= 10 && QUESTION_BANK.every((q) => q.question_text.length > 10 && q.question_id === ""));
});

test("notes on your answer: the strongest skill to keep, a row per skill with the weakest marked, a quote for the margin", () => {
  const r = {
    evaluation: { evaluation: { scores: { structure: 4, specificity: 2 }, highest_priority_weakness: "specificity",
      strengths: ["Clear order."], evidence: [{ dimension: "specificity", quote: "we did some stuff", explanation: "No numbers." }] },
      rubric: { structure: "Uses STAR." } },
    audio: { duration_s: 60, transcript: "Um, so, like, we did it.", metrics: { speaking_rate_wpm: 140, filler_count: 3 } },
    visual: { windows: [{ gaze_on_camera_ratio: 0.8 }] },
  };
  const n = answerNotes(r);
  assert.deepEqual(n.keep, { title: "Structure was your strongest part.", text: "Clear order." });
  assert.deepEqual(n.rows.map((x) => x.key), ["structure", "specificity", "pace", "fillers", "eye"]);
  assert.equal(n.rows[0].note, "Uses STAR.");                       // the rubric, when the grader quoted nothing
  assert.equal(n.rows[1].note, "No numbers.");
  assert.equal(n.rows.find((x) => x.weak).key, "specificity");
  assert.deepEqual(n.margin, { quote: "we did some stuff", tip: "Try the same thought in one sentence." });
  assert.equal(n.score, 3);
  // no grade: the keep note and the margin come from the speech
  const s = answerNotes({ audio: r.audio, visual: r.visual });
  assert.equal(s.keep.title, "Your pace was easy to follow.");
  assert.equal(s.margin.quote, "Um, so, like, we did it.");
  assert.equal(s.score, null);
  assert.deepEqual(answerNotes({}), { keep: null, rows: [], margin: null, score: null });
});
