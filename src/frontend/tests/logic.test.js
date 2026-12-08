// Unit tests for logic.js (no browser, no server). Run: cd src/frontend && npm test
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  num, fmt, pct, clock, questionOf, notGradedReason, graded, measures, longestLookaway,
  localFollowups, goalCheck, metricOf, goalText, fromFollowup, verdict, STAR, TIPS, prepPhase, thinkSeconds, reviewMoments,
  paceSeries, paceSummary, findHedges, hedgeCounts,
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
  assert.deepEqual(xs[0].goal, { metric: "specificity", op: ">", target: 2 });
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
