// Just enough of a browser to load app.js in Node and drive it through its event handlers (tests/app.test.js).
// Elements are plain objects; the ids are index.html's, so a lookup of an id the page doesn't have fails like it would
// in a browser. fetch and XMLHttpRequest go to a route function the test controls, with a one-cookie jar: a request
// carries the cookie only if an earlier reply set it, and only a reply to GET /me sent with "X-GRC-Page: 1" sets it
// (as api-service's middleware does), unless cookies are off or the reply says `noCookie` (Cloud Run's own 429/503,
// which never reached api-service). A test clears the jar with `env.cookie = false`. With `camera` there is a fake
// camera and MediaRecorder.
import { readFileSync } from "node:fs";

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
  // a detached <video> (app.js readDuration) reports a 30-second length as soon as it gets a source
  set src(v) {
    this._src = v;
    if (this.tagName === "VIDEO" && v) setTimeout(() => { this.duration = 30; if (this.onloadedmetadata) this.onloadedmetadata(); }, 0);
  }
  get src() { return this._src || ""; }
  get childNodes() { return this.children; }
  get nextElementSibling() { return null; }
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
  append(...xs) { this.children.push(...xs); }
  prepend(...xs) { this.children.unshift(...xs); }
  replaceChildren(...xs) { this.children = xs; }
  after() {} remove() {} focus() {} scrollIntoView() {} pause() {} load() {}
  play() { return Promise.resolve(); }
  showModal() { this.open = true; }
  close() { this.open = false; }
  requestFullscreen() { return Promise.resolve(); }
  closest() { return new FakeEl(); }
  querySelector() { return new FakeEl(); }
  querySelectorAll() { return []; }
}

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
export async function loadApp({ cookieEnabled = true, reducedMotion = true, route = () => undefined, storage: seed = {},
  camera = false } = {}) {
  const env = { cookie: false, calls: [], intervals: [], cookieEnabled, recorders: [], tracks: [], objectUrls: new Map() };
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
  const storage = new Map(Object.entries(seed));
  const set = (k, v) => Object.defineProperty(globalThis, k, { value: v, configurable: true, writable: true });

  set("document", {
    hidden: false, fullscreenElement: null, documentElement: { dataset: {} }, body: new FakeEl("body"),
    getElementById: byId,
    querySelector: (sel) => (sel.startsWith("meta") ? null : new FakeEl()),
    querySelectorAll: (sel) => (sel === "nav button" ? nav : sel === "main > section" ? VIEWS.map((v) => byId("view-" + v)) : []),
    createElement: (tag) => new FakeEl(tag), createElementNS: (_ns, tag) => new FakeEl(tag),
    createTextNode: (text) => ({ textContent: text }),
    addEventListener() {}, exitFullscreen: () => Promise.resolve(),
  });
  // a camera that always says yes, and a recorder that hands over one chunk when stopped
  class FakeRecorder {
    static isTypeSupported(m) { return m === "video/webm"; }
    constructor(stream, opts = {}) { this.mimeType = opts.mimeType || "video/webm"; this.state = "inactive"; env.recorders.push(this); }
    start() { this.state = "recording"; if (this.onstart) this.onstart(); }
    stop() {
      this.state = "inactive";
      if (this.ondataavailable) this.ondataavailable({ data: new Blob([new Uint8Array(1024)], { type: this.mimeType }) });
      setTimeout(() => { if (this.onstop) this.onstop(); }, 0);
    }
  }
  const getUserMedia = () => {
    if (!camera) return Promise.reject(new Error("no camera in tests"));
    const track = { live: true, stop() { this.live = false; } };
    env.tracks.push(track);
    return Promise.resolve({ getTracks: () => [track] });
  };
  if (camera) set("MediaRecorder", FakeRecorder);
  set("window", {
    isSecureContext: true, screen: { width: 1280, height: 800 }, MediaRecorder: camera ? FakeRecorder : function MediaRecorder() {},
    matchMedia: (q) => ({ matches: /reduced-motion/.test(q) ? reducedMotion : false, addEventListener() {} }),
    addEventListener() {}, scrollTo() {}, confirm: () => true,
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
      status: res.status,
      json: async () => { if (res.body === undefined) throw new SyntaxError("empty"); return res.body; },
    })), ...aborted]);
  });
  set("XMLHttpRequest", class {
    constructor() { this.upload = {}; this.headers = {}; }
    open(method, url) { this.method = method; this.url = url; }
    setRequestHeader(k, v) { this.headers[k] = v; }
    send(data) {
      const req = { path: String(this.url).replace(/^\/api/, ""), method: this.method, cookie: env.cookie,
        headers: this.headers, body: data, xhr: true };
      env.calls.push(req);
      reply(req).then((res) => {
        if (this.aborted) return;
        this.status = res.status; this.response = res.body === undefined ? null : res.body;
        if (this.upload.onload) this.upload.onload();
        if (this.onload) this.onload();
      });
    }
    abort() { this.aborted = true; if (this.onabort) this.onabort(); }
  });
  // app.js's intervals (health pill, progress steps) must not keep the test process alive
  const realSetInterval = globalThis.setInterval;
  set("setInterval", (...args) => { const t = realSetInterval(...args); t.unref(); env.intervals.push(t); return t; });
  // env.advance(ms) moves performance.now() on (think time, the 3-2-1) without waiting for it
  const realNow = performance.now.bind(performance);
  let skew = 0;
  performance.now = () => realNow() + skew;
  env.advance = (ms) => { skew += ms; };
  // object URLs remember their blob, so a test can see which video a player was given
  const realCreate = URL.createObjectURL;
  URL.createObjectURL = (blob) => { const u = realCreate(blob); env.objectUrls.set(u, blob); return u; };
  env.cleanup = () => {
    env.intervals.forEach((t) => clearInterval(t)); set("setInterval", realSetInterval);
    delete performance.now; URL.createObjectURL = realCreate;
  };

  env.$ = byId;
  env.nav = (view) => nav.find((b) => b.dataset.view === view);
  env.storage = storage;
  env.paths = () => env.calls.map((c) => c.path);
  // picks a video file the way the file input does
  env.chooseFile = (name = "answer.webm", bytes = 2048) => {
    const input = byId("file");
    input.files = [new File([new Uint8Array(bytes)], name, { type: "video/webm" })];
    return input.dispatch("change");
  };
  await import("../app.js?instance=" + ++instance);
  return env;
}
