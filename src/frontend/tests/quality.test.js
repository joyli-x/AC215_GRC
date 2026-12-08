import { test } from "node:test";
import assert from "node:assert/strict";
import { qualityTips } from "../logic.js";

test("quality tips: ordered by importance, with how much of the video was affected", () => {
  const W = [
    { quality_flags: ["underexposed"] }, { quality_flags: ["underexposed", "backlit"] },
    { quality_flags: ["ok"] }, { quality_flags: ["backlit", "partial_window"] },
  ];
  const t = qualityTips(["underexposed", "backlit", "partial_window"], W);
  assert.deepEqual(t.map((x) => x.flag), ["backlit", "underexposed"]);
  assert.equal(t[0].share, 0.5);
  assert.match(t[0].tip, /Face the light/);
});

test("quality tips: none for a clean video; unknown flags still show", () => {
  assert.deepEqual(qualityTips(["ok"], []), []);
  assert.deepEqual(qualityTips(undefined, undefined), []);
  const [x] = qualityTips(["new_flag"], []);
  assert.equal(x.label, "new flag");
  assert.equal(x.share, null);
});
