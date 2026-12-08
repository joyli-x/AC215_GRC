// Unit tests for gaze.js. Run: cd src/frontend && npm test
// The fixture was scored by the visual service's own Python code (tests/fixtures/make_gaze_fixture.py),
// so these tests pin the live hint to the same rule as the eye-contact feedback.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { headPose, toRows, frameGaze, initialLive, nextLive, liveShare, AWAY_MS, NOFACE_MS } from "../gaze.js";

const fixture = JSON.parse(readFileSync(new URL("./fixtures/gaze_frames.json", import.meta.url)));
const close = (a, b, tol, msg) => assert.ok(Math.abs(a - b) <= tol, `${msg}: ${a} vs ${b}`);

test("every synthetic frame gets the same answer as the Python rule", () => {
  for (const f of fixture.frames) {
    const g = frameGaze(f.landmarks, f.matrix_rows, fixture.aspect);
    const e = f.expected;
    assert.equal(g.usable, e.usable, f.name + ": usable");
    assert.equal(g.onCamera, e.on_camera, f.name + ": on camera");
    if (e.yaw !== null) { close(g.yaw, e.yaw, 1e-4, f.name + " yaw"); close(g.pitch, e.pitch, 1e-4, f.name + " pitch"); }
    if (e.yaw_err !== null) { close(g.yawErr, e.yaw_err, 1e-3, f.name + " yaw error"); close(g.pitchErr, e.pitch_err, 1e-3, f.name + " pitch error"); }
  }
  const kinds = new Set(fixture.frames.map((f) => String(f.expected.on_camera)));
  assert.deepEqual([...kinds].sort(), ["false", "null", "true"]);    // the fixture covers all three
});

test("head pose removes scale and reads a flat matrix either way", () => {
  const f = fixture.frames.find((x) => x.name === "head turned right");
  const M = f.matrix_rows;
  const colMajor = [0, 1, 2, 3].flatMap((j) => [0, 1, 2, 3].map((i) => M[i][j]));
  const rowMajor = M.flat();
  const a = headPose(toRows(colMajor, true)), b = headPose(toRows(rowMajor, false));
  close(a.yaw, 25, 1e-6, "column-major yaw"); close(b.yaw, 25, 1e-6, "row-major yaw");
  close(a.pitch, 2, 1e-6, "pitch"); close(a.roll, b.roll, 1e-9, "roll");
});

test("no face, or too few landmarks, is 'can't tell', never 'looking away'", () => {
  assert.equal(frameGaze(null, null, 16 / 9).onCamera, null);
  assert.equal(frameGaze([[0.5, 0.5]], fixture.frames[0].matrix_rows, 16 / 9).usable, false);
});

const ON = { usable: true, onCamera: true }, AWAY = { usable: true, onCamera: false };
const BLINK = { usable: true, onCamera: null }, NOFACE = { usable: false, onCamera: null };
function run(frames) {
  let s = initialLive();
  for (const [f, t] of frames) s = nextLive(s, f, t);
  return s;
}

test("the ring settles on the first judgement, then ignores brief glances", () => {
  assert.equal(run([[ON, 0]]).status, "on");
  const glance = run([[ON, 0], [AWAY, 100], [AWAY, 100 + AWAY_MS - 50], [ON, 100 + AWAY_MS]]);
  assert.equal(glance.status, "on");
  const away = run([[ON, 0], [AWAY, 100], [AWAY, 100 + AWAY_MS]]);
  assert.equal(away.status, "away");
});

test("blinks don't change the ring; losing the face does, after a moment", () => {
  assert.equal(run([[ON, 0], [BLINK, 100], [BLINK, 5000]]).status, "on");
  assert.equal(run([[ON, 0], [NOFACE, 100], [NOFACE, 100 + NOFACE_MS - 10]]).status, "on");
  assert.equal(run([[ON, 0], [NOFACE, 100], [NOFACE, 100 + NOFACE_MS]]).status, "noface");
});

test("the running share counts only frames where gaze could be judged", () => {
  const s = run([[ON, 0], [ON, 100], [AWAY, 200], [BLINK, 300], [NOFACE, 400]]);
  assert.equal(liveShare(s), 2 / 3);
  assert.equal(liveShare(initialLive()), null);
});
