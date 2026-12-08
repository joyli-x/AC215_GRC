// lighting.js against the visual service's Python lighting rule (video_quality.frame_metrics), on the
// synthetic frames in fixtures/lighting_frames.json (made by fixtures/make_lighting_fixture.py).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { inflateSync } from "node:zlib";
import { Buffer } from "node:buffer";
import { frameLighting, nextLight, percentile, LIGHT_FLAGS } from "../lighting.js";

const cases = JSON.parse(readFileSync(new URL("./fixtures/lighting_frames.json", import.meta.url)));

function rgba(c) {
  const rgb = inflateSync(Buffer.from(c.rgb_zlib_b64, "base64"));
  const data = new Uint8ClampedArray(c.width * c.height * 4);
  for (let i = 0, j = 0; i < rgb.length; i += 3, j += 4) {
    data[j] = rgb[i]; data[j + 1] = rgb[i + 1]; data[j + 2] = rgb[i + 2]; data[j + 3] = 255;
  }
  return { data, width: c.width, height: c.height };
}

test("same lighting flags as the Python rule on every synthetic frame", () => {
  for (const c of cases) {
    const js = frameLighting(rgba(c), c.landmarks);
    if (c.python === null) { assert.equal(js, null, c.name); continue; }
    assert.ok(js, c.name);
    assert.deepEqual(js.flags, c.python.flags, c.name);
  }
});

test("metrics are close to Python's (masks differ only at edge pixels)", () => {
  for (const c of cases) {
    if (!c.python) continue;
    const js = frameLighting(rgba(c), c.landmarks);
    for (const k of ["face_mean", "bg_mean", "eye_p90", "near_p97"]) {
      const want = c.python[k];
      if (want === null) { assert.ok(Number.isNaN(js[k]), c.name + " " + k); continue; }
      assert.ok(Math.abs(js[k] - want) <= Math.max(2, 0.03 * want), `${c.name} ${k}: ${js[k]} vs ${want}`);
    }
    for (const k of ["clip_frac", "lr_asymmetry", "near_clip_frac"]) {
      assert.ok(Math.abs(js[k] - c.python[k]) <= 0.03, `${c.name} ${k}: ${js[k]} vs ${c.python[k]}`);
    }
  }
});

test("percentile matches numpy's linear default", () => {
  assert.equal(percentile([1, 2, 3, 4], 50), 2.5);
  assert.equal(percentile([10, 0, 5], 90), 9);
  assert.ok(Number.isNaN(percentile([], 50)));
});

test("live smoothing: a flag needs half of the recent checks, one odd frame doesn't flash", () => {
  const dim = { flags: { too_dim: true } }, ok = { flags: {} };
  let s = { history: [] };
  s = nextLight(s.history, dim); s = nextLight(s.history, dim);
  assert.deepEqual(s.active, []);                  // two checks aren't enough
  s = nextLight(s.history, ok); s = nextLight(s.history, ok); s = nextLight(s.history, ok);
  assert.deepEqual(s.active, []);                  // 0 of the last 4
  s = nextLight(s.history, dim); s = nextLight(s.history, dim);
  assert.deepEqual(s.active, ["too_dim"]);         // 2 of the last 4
  s = nextLight(s.history, null);                  // no face: not counted either way
  assert.deepEqual(s.active, ["too_dim"]);
  assert.deepEqual(LIGHT_FLAGS.slice(0, 2), ["too_bright", "backlit"]);   // overexposure also trips backlit
});
