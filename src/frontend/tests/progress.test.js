// Unit tests for progress.js. Run: cd src/frontend && npm test
import { test } from "node:test";
import assert from "node:assert/strict";
import { analysisProgress, estimate, STEPS, WAIT_TIPS } from "../progress.js";

test("while uploading, only the upload step moves and it shows the real fraction", () => {
  const p = analysisProgress({ uploadFrac: 0.4 });
  assert.deepEqual(p.steps.upload, { state: "active", frac: 0.4 });
  for (const k of ["speech", "face", "grade"]) assert.equal(p.steps[k].state, "waiting");
  assert.equal(analysisProgress({ uploadFrac: NaN }).steps.upload.frac, 0);
  assert.equal(analysisProgress({ uploadFrac: 3 }).steps.upload.frac, 1);
});

test("speech and eye contact run together after the upload", () => {
  const p = analysisProgress({ sinceUpload: 5, durationS: 60 });
  assert.equal(p.steps.upload.state, "done");
  assert.equal(p.steps.speech.state, "active");
  assert.deepEqual(p.steps.speech, p.steps.face);
  assert.equal(p.steps.grade.state, "waiting");                 // grading needs the transcript first
});

test("grading starts after the estimated speech time, and never without a question", () => {
  const est = estimate(60);
  assert.equal(analysisProgress({ sinceUpload: est.media + 1, durationS: 60 }).steps.grade.state, "active");
  const noQ = analysisProgress({ sinceUpload: est.media + 1, durationS: 60, hasQuestion: false });
  assert.equal(noQ.steps.grade.state, "skipped");
});

test("estimates never claim to be finished before the answer arrives", () => {
  const p = analysisProgress({ sinceUpload: 10_000, durationS: 30 });
  assert.ok(p.steps.speech.frac < 1 && p.steps.grade.frac < 1);
  assert.equal(p.slow, true);
  const done = analysisProgress({ finished: true });
  for (const k of STEPS) assert.equal(done.steps[k].state, "done");
  assert.equal(analysisProgress({ finished: true, hasQuestion: false }).steps.grade.state, "skipped");
});

test("longer answers get longer estimates, within bounds", () => {
  assert.ok(estimate(150).media > estimate(30).media);
  assert.equal(estimate(null).media, estimate(60).media);
  assert.equal(estimate(10_000).media, 120);
  assert.equal(estimate(1).media, 10);
});

test("'slow' only after the estimate plus a margin", () => {
  const est = estimate(60);
  assert.equal(analysisProgress({ sinceUpload: est.media + est.grade + 5, durationS: 60 }).slow, false);
  assert.equal(analysisProgress({ sinceUpload: est.media + est.grade + 25, durationS: 60 }).slow, true);
  assert.ok(WAIT_TIPS.length >= 3);
});
