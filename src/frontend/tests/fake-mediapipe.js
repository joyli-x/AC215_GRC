// Stands in for MediaPipe's tasks-vision bundle, which live-gaze.js imports from a CDN. tests/fake-dom.js registers
// `resolve` below as a module hook (it runs in Node's hooks thread): the CDN import comes to this file, and each copy
// of app.js gets its own live-gaze.js, so a model loaded in one test isn't kept for the next.
export async function resolve(specifier, context, next) {
  if (specifier.startsWith("https://cdn.jsdelivr.net/npm/@mediapipe/")) return { url: import.meta.url, shortCircuit: true };
  const r = await next(specifier, context);
  const copy = context.parentURL ? new URL(context.parentURL).search : "";
  return copy.startsWith("?instance=") && r.url.endsWith("/live-gaze.js") ? { ...r, url: r.url + copy } : r;
}

// The model loads only when the test gave loadApp a `face`; otherwise it fails, as it does offline. Either happens
// only once the test's `modelGate` resolves, if it gave one.
export const FilesetResolver = { forVisionTasks: async () => ({}) };
export const FaceLandmarker = {
  async createFromOptions() {
    await globalThis.fakeModelGate;
    const face = globalThis.fakeFace;
    if (!face) throw new Error("no face model in tests");
    return { detectForVideo: () => face() };
  },
};
