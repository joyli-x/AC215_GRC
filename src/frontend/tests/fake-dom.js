// Just enough of a browser to load app.js in Node and drive it through its event handlers (tests/app.test.js).
// Elements are plain objects; the ids are index.html's, so a lookup of an id the page doesn't have fails like it would
// in a browser. fetch and XMLHttpRequest go to a route function the test controls, with a one-cookie jar: a request
// carries the cookie only if an earlier reply set it, and only a reply to GET /me sent with "X-GRC-Page: 1" sets it
// (as api-service's middleware does), unless cookies are off or the reply says `noCookie` (Cloud Run's own 429/503,
// which never reached api-service). A test clears the jar with `env.cookie = false`. With `camera` there is a fake
// camera and MediaRecorder (`env.endCamera()` ends its tracks, as unplugging it would). A stopped recorder's "stop"
// event comes a moment later (a 0-ms timer); with `env.holdStops = true` it waits for `env.releaseStops()`, as a slow
// encoder (Firefox, Safari) makes it wait while the user clicks on. `env.every(ms)` runs the
// page's setInterval callbacks of that period once; `env.fire(ms)` runs its pending setTimeout callbacks of that delay now.
// With `face` the live hints' model loads (tests/fake-mediapipe.js) and each frame it reads is face() (a Face
// Landmarker result); without it the model fails to load, as it does offline. `env.fire(100)` runs the next frame.
// With `modelGate` (a promise) the model finishes loading, or fails, only once it resolves (a first visit, a slow network).
// An XHR's upload ends when its reply comes, unless the route calls `req.bodySent()`: the whole body is sent, and a
// reply it holds back is still to come (Cancel then aborts an upload that has finished). As in a browser, a body with a
// size (a file, not a form) reports its last progress event, all bytes sent, just before. A reply's `headers` (e.g.
// {"Retry-After": "5"}) are what fetch's `headers.get` and the XHR's getResponseHeader read.
// pavlos.js runs first, as the classic script it is in index.html; `env.pavlos` is the header's "Ask Pavlos ↗" button.
// Events sent to `document` (pavlos.js's "pavlos:open") reach the page's document listeners. `env.otherTab(key, value)`
// writes localStorage as another tab would: the value changes, and the page gets the "storage" event (null removes it).
import { readFileSync } from "node:fs";
import { register } from "node:module";
import { runInThisContext } from "node:vm";

register("./fake-mediapipe.js", import.meta.url);     // live-gaze.js's CDN import goes to the fake model

const IDS = new Set([...readFileSync(new URL("../index.html", import.meta.url), "utf8").matchAll(/\bid="([^"]+)"/g)].map((m) => m[1]));
const VIEWS = ["practice", "record", "retry", "drills", "processing", "results", "progress", "settings"];
const NAV = ["practice", "results", "drills", "progress", "settings"];

export class FakeEl {
  constructor(tag = "div", id = "") {
    this.tagName = tag.toUpperCase(); this.id = id;
    this.hidden = false; this.disabled = false; this.checked = false; this.open = false;
    this.value = ""; this.textContent = ""; this.className = ""; this.files = [];
    this.dataset = {}; this.style = { setProperty() {} }; this.attrs = {}; this.listeners = {}; this.children = [];
    const cls = new Set();
    this.classList = {
      add: (c) => cls.add(c), remove: (c) => cls.delete(c), contains: (c) => cls.has(c),
      toggle: (c, on = !cls.has(c)) => { if (on) cls.add(c); else cls.delete(c); return on; },
    };
  }
  // a detached <video> (app.js readDuration) reports the chosen file's length (loadApp's `videoLength`, 30 s by
  // default) a moment after it gets a source; null is a file it can't read (an "error" event)
  set src(v) {
    this._src = v;
    if (this.tagName === "VIDEO" && v) setTimeout(() => Promise.resolve(lengthOf(v)).then((d) => {
      if (d === null) { if (this.onerror) this.onerror(); return; }
      this.duration = d; if (this.onloadedmetadata) this.onloadedmetadata();
    }), 0);
  }
  get src() { return this._src || ""; }
  get childNodes() { return this.children; }
  // siblings are known only inside a parent the page appended to (el.after() puts a message next to a button)
  get nextElementSibling() { const p = this._parent; return (p && p.children[p.children.indexOf(this) + 1]) || null; }
  get parentElement() { return (this._parent ||= new FakeEl()); }
  addEventListener(type, f) { (this.listeners[type] ||= []).push(f); }
  // runs the listeners like a user action would; resolves when async listeners finish
  dispatch(type, extra = {}) {
    return Promise.all((this.listeners[type] || []).map((f) => f({ type, target: this, preventDefault() {}, ...extra })));
  }
  click() { return this.dispatch("click"); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; if (k === "src") this._src = ""; }
  append(...xs) { adopt(this, xs); this.children.push(...xs); }
  prepend(...xs) { adopt(this, xs); this.children.unshift(...xs); }
  // children taken out leave their parent, as in a browser: after() on one of them then puts nothing in the page
  replaceChildren(...xs) { for (const c of this.children) if (!xs.includes(c)) c._parent = null; adopt(this, xs); this.children = xs; }
  after(...xs) {
    const p = this._parent; if (!p) return;
    adopt(p, xs); p.children.splice(p.children.indexOf(this) + 1, 0, ...xs);
  }
  remove() { const p = this._parent, i = p ? p.children.indexOf(this) : -1; if (i >= 0) p.children.splice(i, 1); this._parent = null; }
  focus() {} scrollIntoView() {} pause() {} load() {}
  play() { return Promise.resolve(); }
  showModal() { this.open = true; }
  close() { this.open = false; }
  requestFullscreen() { return Promise.resolve(); }
  closest() { return new FakeEl(); }
  // the same child each time for a selector, as a browser finds the same element (#cam-empty's <p> keeps its text)
  querySelector(sel) { return ((this._found ||= {})[sel] ||= new FakeEl()); }
  querySelectorAll() { return []; }
}

const adopt = (parent, xs) => { for (const x of xs) if (x instanceof FakeEl) x._parent = parent; };
// A reply's header (a route gives them as `headers: {"Retry-After": "5"}`), found whatever its case; null when absent.
const header = (res, k) => {
  const hit = Object.entries(res.headers || {}).find(([name]) => name.toLowerCase() === k.toLowerCase());
  return hit ? String(hit[1]) : null;
};

let lengthOf = () => 30;                               // the running app's (loadApp's videoLength)

export const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r; }); return { promise, resolve }; };
// Lets pending promise callbacks and 0-ms timers run.
export const settle = (ms = 0) => new Promise((r) => setTimeout(r, ms));

// The replies every test needs; a test's own route answers first (return undefined to fall through).
function defaultRoute(req) {
  if (req.path === "/me") return { status: 200, body: { id: "abc123" } };
  if (req.path === "/health") return { status: 200, body: { services: {} } };
  if (req.path === "/companies") return { status: 200, body: { companies: [] } };
  if (req.path === "/learner/memory") return { status: 204 };
  if (req.path === "/uploads") return { status: 404, body: { detail: "Not Found" } };    // local compose: multipart
  return { status: 404, body: { detail: "Not Found" } };
}

let instance = 0;
// Installs the fake browser and loads a fresh copy of app.js. `route(req)` answers fetch and XHR requests
// ({path, method, cookie, headers, body}); it may return a promise to hold a reply back. `storage` seeds localStorage.
// `videoLength(name)`: the length in seconds a detached <video> reads for a chosen file of that name; null if it can't
// tell, a promise to hold it back (never resolved: app.js gives up after its own 5-second wait, `env.fire(5000)`).
export async function loadApp({ cookieEnabled = true, reducedMotion = true, route = () => undefined, storage: seed = {},
  camera = false, face = null, modelGate = null, videoLength = () => 30 } = {}) {
  const env = { cookie: false, calls: [], intervals: [], cookieEnabled, recorders: [], tracks: [], objectUrls: new Map() };
  lengthOf = (url) => { const f = env.objectUrls.get(url); return f && f.name ? videoLength(f.name) : 30; };
  const asksForIdentity = (req) => req.method === "GET" && req.path === "/me" && req.headers["X-GRC-Page"] === "1";
  const reply = (req) => Promise.resolve(route(req)).then((res) => res || defaultRoute(req)).then((res) => {
    if (cookieEnabled && asksForIdentity(req) && !res.noCookie) env.cookie = true;   // only the page's own GET /me gets a cookie
    return res;
  });
  const els = new Map();
  const byId = (id) => {
    if (!IDS.has(id)) return null;
    if (!els.has(id)) els.set(id, new FakeEl(id === "rv-video" || id === "preview" || id === "playback" ? "video" : "div", id));
    return els.get(id);
  };
  const nav = NAV.map((v) => { const b = new FakeEl("button"); b.dataset.view = v; return b; });
  const pavlos = [new FakeEl("button"), new FakeEl("button")];       // index.html's [data-pavlos]: the header, Results
  const docEvents = new EventTarget();
  const storage = new Map(Object.entries(seed));
  const set = (k, v) => Object.defineProperty(globalThis, k, { value: v, configurable: true, writable: true });
  // the live hints' model and what it sees: a 16:9 camera frame, and a plain grey picture for the lighting check
  set("fakeFace", face); set("fakeModelGate", modelGate);
  if (face) Object.assign(byId("preview"), { readyState: 4, videoWidth: 1280, videoHeight: 720 });
  const ctx2d = { drawImage() {}, getImageData: (_x, _y, w, h) => ({ width: w, height: h, data: new Uint8ClampedArray(w * h * 4).fill(128) }) };
  const createElement = (tag) => { const e = new FakeEl(tag); if (face && tag === "canvas") e.getContext = () => ctx2d; return e; };

  const found = {};                                    // document.querySelector's: the same element each time, as in a browser
  set("document", {
    hidden: false, fullscreenElement: null, documentElement: { dataset: {} }, body: new FakeEl("body"),
    getElementById: byId,
    querySelector: (sel) => (sel.startsWith("meta") ? null : (found[sel] ||= new FakeEl())),
    querySelectorAll: (sel) => (sel === "nav button" ? nav : sel === "main > section" ? VIEWS.map((v) => byId("view-" + v))
      : sel === "[data-pavlos]" ? pavlos : []),
    createElement, createElementNS: (_ns, tag) => new FakeEl(tag),
    createTextNode: (text) => ({ textContent: text }),
    addEventListener: (...a) => docEvents.addEventListener(...a), dispatchEvent: (e) => docEvents.dispatchEvent(e),
    exitFullscreen: () => Promise.resolve(),
  });
  // a camera that always says yes, and a recorder that hands over one chunk when stopped. Like a browser's, the
  // recorder won't start on a stream whose tracks have all ended.
  class FakeRecorder {
    static isTypeSupported(m) { return m === "video/webm"; }
    constructor(stream, opts = {}) { this.stream = stream; this.mimeType = opts.mimeType || "video/webm"; this.state = "inactive"; env.recorders.push(this); }
    start() {
      if (!this.stream.getTracks().some((t) => t.readyState === "live")) throw new DOMException("No live tracks", "NotSupportedError");
      this.state = "recording"; if (this.onstart) this.onstart();
    }
    stop() {
      this.state = "inactive";
      if (this.ondataavailable) this.ondataavailable({ data: new Blob([new Uint8Array(1024)], { type: this.mimeType }) });
      const fire = () => { if (this.onstop) this.onstop(); };
      if (env.holdStops) env.heldStops.push(fire); else setTimeout(fire, 0);
    }
  }
  env.heldStops = [];
  env.releaseStops = () => { env.holdStops = false; env.heldStops.splice(0).forEach((fire) => fire()); };
  const getUserMedia = () => {
    if (!camera) return Promise.reject(new Error("no camera in tests"));
    // stop() by the page fires no "ended" (as in a browser); env.endCamera() does
    const track = { readyState: "live", listeners: [], get live() { return this.readyState === "live"; },
      stop() { this.readyState = "ended"; }, addEventListener(type, f) { if (type === "ended") this.listeners.push(f); } };
    env.tracks.push(track);
    return Promise.resolve({ getTracks: () => [track] });
  };
  if (camera) set("MediaRecorder", FakeRecorder);
  const winEvents = {};                                // the page's window listeners ("storage")
  set("window", {
    isSecureContext: true, screen: { width: 1280, height: 800 }, MediaRecorder: camera ? FakeRecorder : function MediaRecorder() {},
    matchMedia: (q) => ({ matches: /reduced-motion/.test(q) ? reducedMotion : false, addEventListener() {} }),
    addEventListener: (type, f) => { (winEvents[type] ||= []).push(f); }, scrollTo() {}, confirm: () => true,
  });
  set("navigator", {
    cookieEnabled,
    mediaDevices: { getUserMedia },
    clipboard: { writeText: () => Promise.resolve() },
  });
  set("localStorage", {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null), setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
  });
  set("fetch", (url, opts = {}) => {
    const req = { path: String(url).replace(/^\/api/, ""), method: opts.method || "GET", cookie: env.cookie,
      headers: opts.headers || {}, body: opts.body };
    env.calls.push(req);
    const signal = opts.signal;
    if (signal && signal.aborted) return Promise.reject(new Error("aborted"));
    const aborted = signal ? [new Promise((_, no) => signal.addEventListener("abort", () => no(new Error("aborted"))))] : [];
    return Promise.race([reply(req).then((res) => ({
      status: res.status, headers: { get: (k) => header(res, k) },
      json: async () => { if (res.body === undefined) throw new SyntaxError("empty"); return res.body; },
    })), ...aborted]);
  });
  set("XMLHttpRequest", class {
    constructor() { this.upload = {}; this.headers = {}; }
    open(method, url) { this.method = method; this.url = url; }
    setRequestHeader(k, v) { this.headers[k] = v; }
    send(data) {
      let uploaded = false;
      const bodySent = () => {
        if (uploaded || this.aborted) return;
        uploaded = true;
        const size = data && typeof data.size === "number" ? data.size : null;
        if (size !== null && this.upload.onprogress) this.upload.onprogress({ lengthComputable: true, loaded: size, total: size });
        if (this.upload.onload) this.upload.onload();
      };
      const req = { path: String(this.url).replace(/^\/api/, ""), method: this.method, cookie: env.cookie,
        headers: this.headers, body: data, xhr: true, bodySent: () => { Promise.resolve().then(bodySent); } };
      env.calls.push(req);
      reply(req).then((res) => {
        if (this.aborted) return;
        this.status = res.status; this.response = res.body === undefined ? null : res.body; this.res = res;
        bodySent();
        if (this.onload) this.onload();
      });
    }
    abort() { this.aborted = true; if (this.onabort) this.onabort(); }
    getResponseHeader(k) { return this.res ? header(this.res, k) : null; }
  });
  // app.js's intervals (health pill, progress steps) must not keep the test process alive
  const realSetInterval = globalThis.setInterval, realClearInterval = globalThis.clearInterval;
  const every = [];
  set("setInterval", (f, ms, ...args) => {
    const t = realSetInterval(f, ms, ...args); t.unref(); env.intervals.push(t); every.push({ t, ms, run: () => f(...args) }); return t;
  });
  set("clearInterval", (t) => { const i = every.findIndex((e) => e.t === t); if (i >= 0) every.splice(i, 1); realClearInterval(t); });
  env.every = (ms) => every.filter((e) => e.ms === ms).forEach((e) => e.run());
  const realSetTimeout = globalThis.setTimeout, realClearTimeout = globalThis.clearTimeout;
  const later = new Set();
  set("setTimeout", (f, ms, ...args) => {
    const e = { ms, run: () => { later.delete(e); f(...args); } };
    e.t = realSetTimeout(e.run, ms);
    later.add(e);
    return e.t;
  });
  set("clearTimeout", (t) => { for (const e of later) if (e.t === t) later.delete(e); realClearTimeout(t); });
  env.fire = (ms) => [...later].filter((e) => e.ms === ms).forEach((e) => { realClearTimeout(e.t); e.run(); });
  env.endCamera = () => env.tracks.filter((t) => t.live).forEach((t) => { t.readyState = "ended"; t.listeners.forEach((f) => f({ type: "ended" })); });
  // env.advance(ms) moves performance.now() on (think time, the 3-2-1) without waiting for it
  const realNow = performance.now.bind(performance);
  let skew = 0;
  performance.now = () => realNow() + skew;
  env.advance = (ms) => { skew += ms; };
  // object URLs remember their blob, so a test can see which video a player was given
  const realCreate = URL.createObjectURL;
  URL.createObjectURL = (blob) => { const u = realCreate(blob); env.objectUrls.set(u, blob); return u; };
  env.cleanup = () => {
    env.intervals.forEach((t) => realClearInterval(t)); set("setInterval", realSetInterval); set("clearInterval", realClearInterval);
    set("setTimeout", realSetTimeout); set("clearTimeout", realClearTimeout);
    delete performance.now; URL.createObjectURL = realCreate;
  };

  env.$ = byId;
  env.nav = (view) => nav.find((b) => b.dataset.view === view);
  env.pavlos = pavlos[0];
  env.storage = storage;
  env.otherTab = (key, value) => {
    const oldValue = storage.has(key) ? storage.get(key) : null;
    if (value === null) storage.delete(key); else storage.set(key, value);
    (winEvents.storage || []).forEach((f) => f({ type: "storage", key, oldValue, newValue: value }));
  };
  env.paths = () => env.calls.map((c) => c.path);
  // picks a video file the way the file input does. Like Chromium, picking the file the input already holds fires
  // no "change" (only "cancel"): the page sees the same file again only if it cleared the input's value.
  env.chooseFile = (name = "answer.webm", bytes = 2048) => {
    const input = byId("file"), path = "C:\\fakepath\\" + name;
    if (input.value === path) return input.dispatch("cancel");
    input.value = path;
    input.files = [new File([new Uint8Array(bytes)], name, { type: "video/webm" })];
    return input.dispatch("change");
  };
  runInThisContext(readFileSync(new URL("../pavlos.js", import.meta.url), "utf8"), { filename: "pavlos.js" });
  await import("../app.js?instance=" + ++instance);
  return env;
}
