// Live eye contact while recording: a JavaScript port of the visual service's on-camera rule
// (src/visual/scripts/evaluate.py, thresholds from scripts/feature_config.py), so the hint on the
// camera preview uses the same definition as the eye-contact feedback after the analysis.
// Pure: no DOM, no camera. app.js feeds it MediaPipe Face Landmarker results; tests/gaze.test.js
// checks it against values computed by the Python code (tests/fixtures/gaze_frames.json).

export const GAZE = {
  min_face_w: 0.06,       // face narrower than this fraction of the frame width: unusable
  max_out_frac: 0.10,     // more landmarks than this outside the frame: unusable
  ear_min: 0.12,          // eye openness below this is a blink: no gaze for that frame
  eye_gain: 1.25,         // iris offset (fraction of half eye width) -> eyeball angle
  gaze_yaw_deg: 12.0,     // |horizontal gaze error| at most this counts as on camera
  gaze_pitch_deg: 15.0,   // |vertical gaze error| at most this counts as on camera
  camera_hfov_deg: 60.0,  // typical webcam horizontal field of view
};

const NOSE = 1;
const EYES = [
  { left: 33, right: 133, top: 159, bottom: 145, iris: 468 },    // subject's right eye (image left)
  { left: 362, right: 263, top: 386, bottom: 374, iris: 473 },   // subject's left eye (image right)
];
const deg = (r) => (r * 180) / Math.PI;
const rad = (d) => (d * Math.PI) / 180;
const clip = (x, lo, hi) => Math.min(hi, Math.max(lo, x));

// 3x3 helpers for the head pose (the rotation part of the 4x4 transform, with any scale removed).
function matMul(A, B) {
  return A.map((r, i) => B[0].map((_, j) => r[0] * B[0][j] + r[1] * B[1][j] + r[2] * B[2][j]));
}
const transpose = (A) => A[0].map((_, j) => A.map((r) => r[j]));
const det3 = (A) => A[0][0] * (A[1][1] * A[2][2] - A[1][2] * A[2][1])
  - A[0][1] * (A[1][0] * A[2][2] - A[1][2] * A[2][0]) + A[0][2] * (A[1][0] * A[2][1] - A[1][1] * A[2][0]);

// The nearest pure rotation to R (what numpy's SVD step does in head_pose), by polar iteration:
// R_{k+1} = (R_k + R_k^-T) / 2 converges to U V^T for a non-singular R.
function orthonormalize(R) {
  let X = R.map((r) => r.slice());
  for (let k = 0; k < 30; k++) {
    const d = det3(X);
    if (!Number.isFinite(d) || Math.abs(d) < 1e-12) break;
    // inverse transpose = cofactor matrix / det
    const C = [
      [X[1][1] * X[2][2] - X[1][2] * X[2][1], X[1][2] * X[2][0] - X[1][0] * X[2][2], X[1][0] * X[2][1] - X[1][1] * X[2][0]],
      [X[0][2] * X[2][1] - X[0][1] * X[2][2], X[0][0] * X[2][2] - X[0][2] * X[2][0], X[0][1] * X[2][0] - X[0][0] * X[2][1]],
      [X[0][1] * X[1][2] - X[0][2] * X[1][1], X[0][2] * X[1][0] - X[0][0] * X[1][2], X[0][0] * X[1][1] - X[0][1] * X[1][0]],
    ];
    const next = X.map((r, i) => r.map((v, j) => (v + C[i][j] / d) / 2));
    const delta = next.reduce((s, r, i) => s + r.reduce((t, v, j) => t + Math.abs(v - X[i][j]), 0), 0);
    X = next;
    if (delta < 1e-12) break;
  }
  if (det3(X) < 0) X = X.map((r) => [r[0], r[1], -r[2]]);   // a reflection: flip the third column
  return X;
}

// (yaw, pitch, roll) in degrees from a 4x4 transform given as rows: M[i][j].
export function headPose(M) {
  const R = orthonormalize([M[0].slice(0, 3), M[1].slice(0, 3), M[2].slice(0, 3)]);
  const pitch = deg(Math.asin(clip(R[1][2], -1, 1)));
  const yaw = deg(Math.atan2(R[0][2], R[2][2]));
  const roll = deg(Math.atan2(-R[0][1], R[0][0]));
  return { yaw, pitch, roll };
}

// MediaPipe's JavaScript Matrix is a flat array; `columnMajor` says how to read it into rows.
export function toRows(data, columnMajor = true) {
  const at = (i, j) => (columnMajor ? data[j * 4 + i] : data[i * 4 + j]);
  return [0, 1, 2, 3].map((i) => [0, 1, 2, 3].map((j) => at(i, j)));
}

// (h, v, openness) for one eye; P = points with x scaled by the frame's aspect ratio.
function eyeFeatures(P, e) {
  const cl = P[e.left], cr = P[e.right];
  const ax = [cr[0] - cl[0], cr[1] - cl[1]];
  const width = Math.hypot(ax[0], ax[1]);
  if (width < 1e-9) return [NaN, NaN, NaN];
  const u = [ax[0] / width, ax[1] / width], n = [u[1], -u[0]];
  const mid = [(cl[0] + cr[0]) / 2, (cl[1] + cr[1]) / 2];
  const lid = [(P[e.top][0] + P[e.bottom][0]) / 2, (P[e.top][1] + P[e.bottom][1]) / 2];
  const iris = P[e.iris];
  const h = ((iris[0] - mid[0]) * u[0] + (iris[1] - mid[1]) * u[1]) / (width / 2);
  const v = ((iris[0] - lid[0]) * n[0] + (iris[1] - lid[1]) * n[1]) / (width / 2);
  const open = Math.hypot(P[e.top][0] - P[e.bottom][0], P[e.top][1] - P[e.bottom][1]) / width;
  return [h, v, open];
}

// One frame. landmarks: [[x, y, z?], ...] normalized (478 points, iris included); M: 4x4 rows;
// aspect: frame width / height. Returns usable (a face we can judge) and onCamera (true / false,
// or null when we can't tell: no face, or a blink).
export function frameGaze(landmarks, M, aspect, cfg = GAZE) {
  const out = { detected: !!landmarks, usable: false, onCamera: null, yaw: NaN, pitch: NaN, yawErr: NaN, pitchErr: NaN };
  if (!landmarks || landmarks.length < 474 || !M) return out;
  let xmin = Infinity, ymin = Infinity, xmax = -Infinity, ymax = -Infinity, outside = 0;
  for (let i = 0; i < 468; i++) {
    const [x, y] = landmarks[i];
    if (x < xmin) xmin = x; if (x > xmax) xmax = x; if (y < ymin) ymin = y; if (y > ymax) ymax = y;
    if (x < 0 || x > 1 || y < 0 || y > 1) outside++;
  }
  const fw = xmax - xmin, cx = (xmin + xmax) / 2, cy = (ymin + ymax) / 2;
  out.usable = outside / 468 <= cfg.max_out_frac && fw >= cfg.min_face_w;
  if (!out.usable) return out;

  const { yaw, pitch } = headPose(M);
  out.yaw = yaw; out.pitch = pitch;
  const P = landmarks.map((p) => [p[0] * aspect, p[1]]);
  const eyes = EYES.map((e) => eyeFeatures(P, e));
  if (!eyes.every((e) => e[2] >= cfg.ear_min)) return out;          // a blink: no gaze this frame
  const h = (eyes[0][0] + eyes[1][0]) / 2, v = (eyes[0][1] + eyes[1][1]) / 2;
  const tanH = Math.tan(rad(cfg.camera_hfov_deg) / 2), tanV = tanH / aspect;
  const eyeYaw = deg(Math.asin(clip(cfg.eye_gain * h, -1, 1)));
  const eyePitch = deg(Math.asin(clip(cfg.eye_gain * v, -1, 1)));
  const bx = deg(Math.atan((cx - 0.5) * 2 * tanH)), by = deg(Math.atan((0.5 - cy) * 2 * tanV));
  out.yawErr = yaw + eyeYaw + bx;
  out.pitchErr = pitch + eyePitch + by;
  out.onCamera = Math.abs(out.yawErr) <= cfg.gaze_yaw_deg && Math.abs(out.pitchErr) <= cfg.gaze_pitch_deg;
  return out;
}

// Smoothing for the ring: brief glances are fine (the feedback only flags sustained look-aways), so
// the ring turns to "away" only after AWAY_MS of looking away, and to "noface" after NOFACE_MS
// without a usable face. Blinks (onCamera null with a face) keep the current state.
export const AWAY_MS = 1200, BACK_MS = 300, NOFACE_MS = 1000;
export function initialLive() { return { status: "starting", since: null, candidate: null, candSince: null, on: 0, seen: 0 }; }

// state: from initialLive() or the last call; f: frameGaze(...); t: milliseconds. Returns a new state.
// on / seen count frames with a judgeable gaze, for a running "looking at the camera" share.
export function nextLive(state, f, t) {
  const s = { ...state };
  const raw = !f.usable ? "noface" : f.onCamera === null ? null : f.onCamera ? "on" : "away";
  if (f.usable && f.onCamera !== null) { s.seen += 1; if (f.onCamera) s.on += 1; }
  if (raw === null || raw === s.status) { s.candidate = null; s.candSince = null; return s; }
  if (raw !== s.candidate) { s.candidate = raw; s.candSince = t; }
  const wait = s.status === "starting" ? 0 : raw === "away" ? AWAY_MS : raw === "noface" ? NOFACE_MS : BACK_MS;
  if (t - s.candSince >= wait) { s.status = raw; s.since = t; s.candidate = null; s.candSince = null; }
  return s;
}

export function liveShare(state) { return state.seen ? state.on / state.seen : null; }
