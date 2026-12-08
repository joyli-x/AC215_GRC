// Lighting check for one camera frame: a JavaScript port of the main rules in the visual service's
// src/visual/scripts/video_quality.py (frame_metrics), so the live hint on the record page and the
// analysis judge lighting the same way. Measured on the face (from Face Landmarker points) and its
// surroundings; exposure is judged from the eye whites, which works across skin tones.
// tests/lighting.test.js checks it against the Python code on synthetic frames. The thresholds were
// calibrated on the team's clips (docs/lighting_calibration.md); keep them equal to video_quality.py.

export const LIGHT = {
  bright_mean: 175,     // face mean luma at/above this -> too bright
  clip_val: 245,        // pixel value counted as blown out
  clip_frac: 0.05,      // >= this fraction of face pixels blown out -> too bright
  dim_eye: 75,          // eye-white p90 at/below this ...
  dim_face: 100,        // ... and face mean below this -> too dim (shadowed eyes in a lit face aren't "dark")
  ear_min: 0.12,        // eye openness below this = blink; the eye-white level is skipped
  uneven: 0.22,         // |L-R| / (L+R) across the face -> side lighting
  backlit_ratio: 0.45,  // eye whites below this x background mean ...
  backlit_face: 0.6,    // ... and face mean below this x background mean (and a bright background) -> backlit
  backlit_bg_min: 120,
  near_radius: 1.5,     // "near the head" = within this many face widths of the face centre
  near_clip_frac: 0.10, // >= this fraction of nearby pixels blown out ...
  near_eye_ratio: 0.7,  // ... and eye whites below this x that bright level -> backlit
};

// MediaPipe face-mesh eye contours, then (top, bottom, corner, corner) for openness. Same as Python.
const RIGHT_EYE = [33, 7, 163, 144, 145, 153, 154, 155, 133, 173, 157, 158, 159, 160, 161, 246];
const LEFT_EYE = [362, 382, 381, 380, 374, 373, 390, 249, 263, 466, 388, 387, 386, 385, 384, 398];
const EYES = [[RIGHT_EYE, 159, 145, 33, 133], [LEFT_EYE, 386, 374, 362, 263]];

// Most important first. Overexposure goes before backlit: a blown-out frame also trips the backlit rule.
export const LIGHT_FLAGS = ["too_bright", "backlit", "too_dim", "uneven_light"];

// numpy.percentile's default (linear) on an unsorted array.
export function percentile(values, p) {
  if (!values.length) return NaN;
  const a = Float64Array.from(values).sort();
  const i = (a.length - 1) * p / 100, lo = Math.floor(i), hi = Math.ceil(i);
  return a[lo] + (a[hi] - a[lo]) * (i - lo);
}

function hull(points) {                        // monotone chain; counter-clockwise, no repeats
  const p = points.slice().sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lower = [], upper = [];
  for (const q of p) { while (lower.length >= 2 && cross(lower.at(-2), lower.at(-1), q) <= 0) lower.pop(); lower.push(q); }
  for (const q of p.reverse()) { while (upper.length >= 2 && cross(upper.at(-2), upper.at(-1), q) <= 0) upper.pop(); upper.push(q); }
  return lower.slice(0, -1).concat(upper.slice(0, -1));
}

function inConvex(H, x, y) {                   // edges count as inside, like cv2.fillConvexPoly
  for (let i = 0; i < H.length; i++) {
    const a = H[i], b = H[(i + 1) % H.length];
    if ((b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0]) < 0) return false;
  }
  return true;
}

function inPolygon(P, x, y) {                  // even-odd, for the (not always convex) eye contour
  let inside = false;
  for (let i = 0, j = P.length - 1; i < P.length; j = i++) {
    const [xi, yi] = P[i], [xj, yj] = P[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

// One frame. img: {data (RGBA), width, height}, already small (the service works at <= 480 px wide);
// landmarks: [[x, y], ...] normalized, 468+ points. Returns metrics and flags, or null when the
// face region is too small to judge.
export function frameLighting(img, landmarks, T = LIGHT) {
  const { data, width: w, height: h } = img;
  const gray = new Float64Array(w * h);
  for (let i = 0, j = 0; i < gray.length; i++, j += 4) {
    gray[i] = Math.round(0.299 * data[j] + 0.587 * data[j + 1] + 0.114 * data[j + 2]);
  }
  const xy = landmarks.slice(0, 468).map((p) => [Math.trunc(p[0] * w), Math.trunc(p[1] * h)]);
  const H = hull(xy);
  const mask = new Uint8Array(w * h);
  let x0 = w, x1 = 0, y0 = h, y1 = 0, sx = 0, sy = 0;
  for (const [x, y] of xy) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); sx += x; sy += y; }
  const face = [];
  for (let y = Math.max(0, y0); y <= Math.min(h - 1, y1); y++) {
    for (let x = Math.max(0, x0); x <= Math.min(w - 1, x1); x++) {
      if (inConvex(H, x, y)) { mask[y * w + x] = 1; face.push(gray[y * w + x]); }
    }
  }
  if (face.length < 100) return null;

  const mean = face.reduce((s, v) => s + v, 0) / face.length;
  const clip = face.filter((v) => v >= T.clip_val).length / face.length;

  // left / right halves at the face's horizontal centre
  const cx = Math.trunc(sx / xy.length);
  let ls = 0, ln = 0, rs = 0, rn = 0;
  const near = [], bg = [];
  const mx = sx / xy.length, my = sy / xy.length, r2 = (T.near_radius * (x1 - x0)) ** 2;
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const k = y * w + x, v = gray[k];
      if (mask[k]) { if (x < cx) { ls += v; ln++; } else { rs += v; rn++; } }
      else {
        bg.push(v);
        if ((x - mx) ** 2 + (y - my) ** 2 <= r2) near.push(v);
      }
    }
  }
  const l = ln ? ls / ln : mean, r = rn ? rs / rn : mean;
  const asym = Math.abs(l - r) / (l + r + 1e-6);
  const nearClip = near.length ? near.filter((v) => v >= T.clip_val).length / near.length : 0;
  const nearP97 = percentile(near, 97);

  // eye whites (sclera): p90 over both eyes, skipped during a blink
  let eye = NaN;
  const whites = [];
  let blink = false;
  for (const [ids, top, bot, c1, c2] of EYES) {
    const width = Math.hypot(xy[c1][0] - xy[c2][0], xy[c1][1] - xy[c2][1]) + 1e-6;
    if (Math.hypot(xy[top][0] - xy[bot][0], xy[top][1] - xy[bot][1]) / width < T.ear_min) { blink = true; break; }
    const P = ids.map((i) => xy[i]);
    const ex0 = Math.min(...P.map((p) => p[0])), ex1 = Math.max(...P.map((p) => p[0]));
    const ey0 = Math.min(...P.map((p) => p[1])), ey1 = Math.max(...P.map((p) => p[1]));
    for (let y = Math.max(0, ey0); y <= Math.min(h - 1, ey1); y++) {
      for (let x = Math.max(0, ex0); x <= Math.min(w - 1, ex1); x++) {
        if (inPolygon(P, x, y)) whites.push(gray[y * w + x]);
      }
    }
  }
  if (!blink && whites.length >= 20) eye = percentile(whites, 90);

  const bgMean = bg.length ? bg.reduce((s, v) => s + v, 0) / bg.length : NaN;
  const flags = {
    too_bright: mean >= T.bright_mean || clip >= T.clip_frac,
    too_dim: eye <= T.dim_eye && mean < T.dim_face,              // NaN (blink) -> false
    uneven_light: asym >= T.uneven,
    backlit: (bg.length > 0 && eye < T.backlit_ratio * bgMean && mean < T.backlit_face * bgMean && bgMean > T.backlit_bg_min)
      || (near.length > 0 && nearClip >= T.near_clip_frac && eye < T.near_eye_ratio * nearP97),
  };
  return { face_mean: mean, clip_frac: clip, eye_p90: eye, lr_asymmetry: asym, bg_mean: bgMean,
    near_clip_frac: nearClip, near_p97: nearP97, flags };
}

// Smoothing for the live hint: a flag shows once it holds in at least half of the last few checks
// (like the service's flag_frac = 0.5 over a window), so one odd frame doesn't flash a warning.
export const LIGHT_KEEP = 4;
export function nextLight(history, result) {
  const h = history.concat([result ? result.flags : null]).slice(-LIGHT_KEEP);
  const judged = h.filter(Boolean);
  const enough = judged.length >= 3;          // ~3 s of face: no warning from the first frame or two
  const active = enough ? LIGHT_FLAGS.filter((f) => judged.filter((x) => x[f]).length / judged.length >= 0.5) : [];
  return { history: h, active, ready: enough };
}
