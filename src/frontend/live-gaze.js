// Live eye-contact and lighting hints on the camera preview. Runs entirely in this browser: frames go to MediaPipe's
// Face Landmarker (the same model file the visual service uses) and to gaze.js (the same on-camera
// rule); about once a second a small copy of the frame goes to lighting.js (the visual service's
// lighting rule). Nothing is uploaded. Loaded only when the camera turns on and the hint is enabled; if the
// model can't load (offline, old browser), the hint quietly stays off and recording is unaffected.

import { frameGaze, toRows, initialLive, nextLive, liveShare } from "./gaze.js";
import { frameLighting, nextLight } from "./lighting.js";

const MP_VERSION = "1.3.0";
const MP_BASE = "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@" + MP_VERSION;
const MODEL_URL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task";
// MediaPipe's JavaScript Matrix.data is column-major (checked against the Python pipeline on a real clip).
const COLUMN_MAJOR = true;
const FRAME_MS = 100;                // about 10 frames a second, like the visual service's fps=10
const LIGHT_MS = 1000;               // lighting changes slowly: check it once a second
const LIGHT_W = 480;                 // ... on a small copy, the same width the service uses
const MAX_FAILS = 20;                // this many failed frames in a row (no WebGL, a broken model): give up

let landmarkerPromise = null;
function loadLandmarker() {
  if (!landmarkerPromise) {
    landmarkerPromise = (async () => {
      const { FilesetResolver, FaceLandmarker } = await import(MP_BASE + "/vision_bundle.mjs");
      const files = await FilesetResolver.forVisionTasks(MP_BASE + "/wasm");
      const opts = (delegate) => ({
        baseOptions: { modelAssetPath: MODEL_URL, delegate },
        runningMode: "VIDEO", numFaces: 1,
        outputFacialTransformationMatrixes: true, outputFaceBlendshapes: false,
      });
      try { return await FaceLandmarker.createFromOptions(files, opts("GPU")); }
      catch { return await FaceLandmarker.createFromOptions(files, opts("CPU")); }
    })();
    landmarkerPromise.catch(() => { landmarkerPromise = null; });   // allow a later retry
  }
  return landmarkerPromise;
}

// Score one result from MediaPipe: what gaze.js needs.
export function scoreResult(res, aspect) {
  const lm = res && res.faceLandmarks && res.faceLandmarks[0];
  const mat = res && res.facialTransformationMatrixes && res.facialTransformationMatrixes[0];
  if (!lm || !mat) return frameGaze(null, null, aspect);
  return frameGaze(lm.map((p) => [p.x, p.y]), toRows(mat.data, COLUMN_MAJOR), aspect);
}

// startLiveGaze(video, onUpdate) → { stop(), reset() }; reset() starts the running share from zero
// (a new recording) without reloading the model. onUpdate({status, share, light}) with status "loading" |
// "starting" | "on" | "away" | "noface" | "unavailable"; share = fraction of judged frames on camera so far
// (or null); light = {active: [lighting flags, most important first], ready}. "unavailable" also has a reason:
// "load" (the model couldn't be fetched: offline, blocked CDN) or "frames" (it loaded, then every frame failed).
export function startLiveGaze(video, onUpdate) {
  let stopped = false, timer = null, state = initialLive(), lastT = -1, lastLight = -Infinity, fails = 0;
  let light = { history: [], active: [], ready: false };
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  const checkLight = (res, t) => {
    if (t - lastLight < LIGHT_MS) return;
    lastLight = t;
    const lm = res && res.faceLandmarks && res.faceLandmarks[0];
    let result = null;
    if (lm) {
      canvas.width = LIGHT_W; canvas.height = Math.round(LIGHT_W * video.videoHeight / video.videoWidth);
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      result = frameLighting(ctx.getImageData(0, 0, canvas.width, canvas.height), lm.map((p) => [p.x, p.y]));
    }
    light = nextLight(light.history, result);
  };
  onUpdate({ status: "loading", share: null, light: null });
  loadLandmarker().then((lm) => {
    if (stopped) return;
    const step = () => {
      if (stopped) return;
      if (video.readyState >= 2 && video.videoWidth) {
        const t = performance.now();
        if (t > lastT) {
          lastT = t;
          try {
            const res = lm.detectForVideo(video, t);
            state = nextLive(state, scoreResult(res, video.videoWidth / video.videoHeight), t);
            checkLight(res, t);
            onUpdate({ status: state.status, share: liveShare(state), light: { active: light.active, ready: light.ready } });
            fails = 0;
          } catch {                    // a dropped frame: try the next one, unless every frame fails
            if (++fails >= MAX_FAILS) { stopped = true; onUpdate({ status: "unavailable", reason: "frames", share: null, light: null }); return; }
          }
        }
      }
      timer = setTimeout(step, FRAME_MS);
    };
    step();
  }).catch(() => { if (!stopped) onUpdate({ status: "unavailable", reason: "load", share: null, light: null }); });
  return {
    stop() { stopped = true; clearTimeout(timer); },
    reset() { state = { ...initialLive(), status: state.status, since: state.since }; },
  };
}
