// Unit tests for drills.js. Run: cd src/frontend && npm test
import { test } from "node:test";
import assert from "node:assert/strict";
import { TRACKS, ALL_DRILLS, drillById, nextDrill, drillExercise, drillForMetric, drillPrompts } from "../drills.js";
import { metricOf, goalCheck } from "../logic.js";

test("every drill is complete and has a goal the pipeline can measure", () => {
  const ids = new Set();
  for (const d of ALL_DRILLS) {
    assert.ok(!ids.has(d.id), "duplicate id " + d.id); ids.add(d.id);
    for (const k of ["title", "short", "summary"]) assert.ok(d[k], d.id + " needs " + k);
    assert.ok(d.weak.text && d.weak.why && d.strong.text && d.strong.why, d.id + " needs a model contrast");
    assert.ok(d.prompts.length >= 2, d.id + " needs at least two prompts");
    assert.ok(d.tips.length, d.id + " needs tips");
    const key = metricOf(d.goal).key;
    const known = ["filler_count", "duration_s", "speaking_rate_wpm", "gaze_on_camera", "lookaway"];
    assert.ok(known.includes(key) || /^score:(structure|individual_contribution|specificity|reflection)$/.test(key), d.id + ": " + key);
  }
});

test("drillExercise has the shape the follow-up page and goal checks use", () => {
  const x = drillExercise(drillById("fillers"));
  assert.equal(x.drill, "fillers");
  assert.equal(x.goalText, "fillers under 3");
  assert.equal(x.goal.baseline, null);
  assert.equal(x.question.question_text, drillById("fillers").prompts[0]);
  assert.equal(x.star, false);
  const r = { audio: { duration_s: 60, metrics: { filler_count: 2 } } };
  assert.equal(goalCheck(x.goal, r)[0].met, true);
});

test("drillExercise cycles prompts and shows last time's value", () => {
  const d = drillById("setup");
  assert.equal(drillExercise(d, d.prompts.length).question.question_text, d.prompts[0]);
  assert.equal(drillExercise(d, -1).question.question_text, d.prompts.at(-1));
  const x = drillExercise(d, 0, 3);
  assert.equal(x.goalText, "structure at least 4 / 5 (last time 3 / 5)");
  assert.equal(x.goal.baseline, 3);
  assert.equal(x.star, true);
});

test("nextDrill stays in the track and stops at its end", () => {
  assert.equal(nextDrill("setup").id, "action");
  const last = TRACKS[0].drills.at(-1).id;
  assert.equal(nextDrill(last), null);
  assert.equal(nextDrill("nope"), null);
});

test("drillForMetric maps weak spots to drills", () => {
  assert.equal(drillForMetric("score:specificity").id, "outcome");
  assert.equal(drillForMetric("filler_count").id, "fillers");
  assert.equal(drillForMetric("lookaway").id, "lookaway");
  assert.equal(drillForMetric("score:relevance"), null);
  assert.equal(drillForMetric(null), null);
});

const POOL = [
  { question_id: "b1", question_text: "Tell me about a team conflict.", competencies: ["collaboration"], question_type: "behavioral" },
  { question_id: "b2", question_text: "Describe a time you learned a new skill fast.", competencies: ["continuous_learning"], question_type: "behavioral", source_url: "https://example.org/q" },
  { question_id: "b3", question_text: "How would you design a cache?", competencies: ["problem_solving"], question_type: "role_experience" },
];

test("drillPrompts puts bank questions that fit the drill first, written prompts last", () => {
  const reflection = drillById("reflection");
  const ps = drillPrompts(reflection, POOL);
  assert.equal(ps[0].question_id, "b2");                         // continuous_learning fits reflection
  assert.equal(ps.filter((p) => p.from_bank).length, 3);
  assert.deepEqual(ps.slice(3).map((p) => p.question_text), reflection.prompts);
  assert.equal(drillPrompts(reflection, []).every((p) => !p.from_bank && p.question_id === ""), true);
});

test("drillPrompts prefers behavioral questions when nothing fits", () => {
  const ps = drillPrompts(drillById("camera"), [POOL[2], POOL[1]]);    // neither tagged communication/collaboration
  assert.equal(ps[0].question_id, "b2");
});

test("drillExercise sends the bank question's id and source", () => {
  const x = drillExercise(drillById("reflection"), 0, null, POOL);
  assert.deepEqual(x.question, { question_id: "b2", question_text: POOL[1].question_text, source_url: "https://example.org/q" });
  assert.equal(x.fromBank, true);
  assert.equal(drillExercise(drillById("reflection")).fromBank, false);
});
