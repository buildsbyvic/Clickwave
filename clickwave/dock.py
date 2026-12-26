"""OBS dock: Clickwave's controls as a panel inside OBS (Docks > Custom Browser Docks).

A small local web page with its own server, separate from the key overlay:

- It listens on 127.0.0.2. That's still only this PC, but OBS shares the zoom
  level between pages on one address, so zooming the dock would resize the
  overlay if both lived on 127.0.0.1.
- Its link holds its own secret, because unlike the overlay this page can
  change things. Commands need that secret, our own Host and Origin, and JSON.
- A service worker keeps a copy of the page in OBS. If OBS opens before
  Clickwave, the dock says so and connects by itself, instead of OBS's error page.
"""

import hmac
import json
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from .common import APP_VERSION, log

HOST = "127.0.0.2"
MAX_BODY = 4096
COMMANDS = {"running": bool, "volume": int, "release": int, "pack": str, "profile": str,
            "preview": bool, "test": bool, "show": bool}


def clean_command(data):
    """{"do": name, "value": v} -> (name, value), or None if it isn't one of ours."""
    if not isinstance(data, dict):
        return None
    name, value = data.get("do"), data.get("value")
    kind = COMMANDS.get(name) if isinstance(name, str) else None
    if kind is None or type(value) is not kind or (kind is str and len(value) > 200):
        return None
    return name, value


class _Quiet(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def handle_error(self, request, client_address):
        pass                    # a closed tab mid-request isn't worth a log entry


class DockServer:
    def __init__(self, on_command, get_state):
        self.on_command = on_command      # (name, value), called from a server thread
        self.token = ""
        self.port = None
        self._state = None
        self._get_state = get_state       # called on the UI thread only, through refresh()
        self._httpd = None
        self._clients = set()
        self._lock = threading.Lock()
        self._last_stats = None
        self._stats = ""

    @property
    def running(self):
        return self._httpd is not None

    @property
    def url(self):
        return f"http://{HOST}:{self.port}/{self.token}/" if self.port else ""

    @property
    def connected(self):
        return bool(self._clients)

    # ---------------- server ----------------
    def start(self, port):
        if self._httpd:
            return True
        self.refresh()
        server = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 30

            def log_message(self, *args):
                pass

            def _name(self):
                """'/<token>/<name>' -> '<name>', None when the host or token is wrong."""
                if (self.headers.get("Host") or "").strip().lower() != f"{HOST}:{server.port}":
                    return None              # blocks DNS rebinding
                parts = urlparse(self.path).path.split("/")
                if len(parts) != 3 or not server.token or not hmac.compare_digest(
                        parts[1].encode("utf-8", "replace"), server.token.encode("utf-8")):
                    return None
                return parts[2]

            def do_GET(self):
                name = self._name()
                if name == "":
                    self._send(200, "text/html; charset=utf-8", PAGE.replace("%VERSION%", APP_VERSION).encode())
                elif name == "sw.js":
                    self._send(200, "text/javascript; charset=utf-8", WORKER.encode())
                elif name == "events":
                    self._events()
                else:
                    self._send(404, "text/plain", b"not found")

            def do_POST(self):
                origin = self.headers.get("Origin")
                kind = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                try:
                    size = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    size = -1
                if (self._name() != "do" or origin != f"http://{HOST}:{server.port}" or kind != "application/json"
                        or not 0 < size <= MAX_BODY):
                    self._send(403, "text/plain", b"no")
                    return
                try:
                    command = clean_command(json.loads(self.rfile.read(size)))
                except ValueError:
                    command = None
                if command is None:
                    self._send(400, "text/plain", b"bad command")
                    return
                server.on_command(*command)
                self._send(204, "text/plain", b"")

            def _events(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                q = queue.Queue(maxsize=800)
                with server._lock:
                    server._clients.add(q)
                    first = [server._state] + ([server._stats] if server._stats else [])
                try:
                    for msg in first:            # the counters move all the time, so they come separately
                        self.wfile.write(f"data: {msg}\n\n".encode())
                    while server._httpd is not None:
                        try:
                            msg = q.get(timeout=10)
                        except queue.Empty:
                            msg = None
                        self.wfile.write(b": still here\n\n" if msg is None else f"data: {msg}\n\n".encode())
                except OSError:
                    pass
                finally:
                    with server._lock:
                        server._clients.discard(q)

            def _send(self, code, ctype, body):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy",
                                 "default-src 'none'; style-src 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                                 "connect-src 'self'; worker-src 'self'; base-uri 'none'; form-action 'none'; "
                                 "frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(body)

        for candidate in range(port, port + 10):
            try:
                self._httpd = _Quiet((HOST, candidate), Handler)
                break
            except OSError:
                continue
        else:
            log.warning("Dock: no free port near %d", port)
            return False
        self.port = candidate
        threading.Thread(target=self._httpd.serve_forever, name="ClickwaveDock", daemon=True).start()
        log.info("OBS dock running on port %d", candidate)
        return True

    def stop(self):
        httpd, self._httpd = self._httpd, None
        if httpd:
            with self._lock:
                for q in self._clients:
                    try:
                        q.put_nowait(None)
                    except queue.Full:
                        pass
            httpd.shutdown()
            httpd.server_close()
        self.port = None

    # ---------------- what the page shows (UI thread) ----------------
    def refresh(self):
        """Send everything again. Cheap, but call it once per change, not per frame."""
        state = json.dumps({"type": "state", "version": APP_VERSION, **self._get_state()})
        with self._lock:
            same, self._state = state == self._state, state
        if not same:
            self._broadcast(state)

    def stats(self, stats, message, testing=False):
        now = {"type": "stats", "stats": stats, "message": message, "testing": testing}
        if now != self._last_stats:
            text = json.dumps(now)
            with self._lock:
                self._last_stats, self._stats = now, text
            if self._clients:
                self._broadcast(text)

    def send(self, msg):
        if self._clients:
            self._broadcast(json.dumps(msg))

    def _broadcast(self, text):
        with self._lock:
            for q in self._clients:
                try:
                    q.put_nowait(text)
                except queue.Full:
                    pass


WORKER = r"""// Keeps the page available while Clickwave is closed. Nothing else is stored.
const NAME = "clickwave-dock";
self.addEventListener("install", e => { self.skipWaiting(); e.waitUntil(caches.open(NAME).then(c => c.add("./"))); });
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", e => {
  if (e.request.mode !== "navigate") return;
  e.respondWith((async () => {
    const cache = await caches.open(NAME);
    try {
      const fresh = await fetch(e.request);
      if (fresh.ok) { await cache.put("./", fresh.clone()); return fresh; }
    } catch (err) {}
    return (await cache.match("./")) || Response.error();
  })());
});
"""

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Clickwave</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root { --bg:#17171c; --card:#1f1f26; --well:#0f0f13; --raised:#2a2a34; --hover:#343440; --line:#30303b; --text:#ececf2;
  --muted:#a6a5b7; --faint:#85849a; --track:#34343f; --accent:#a59dff; --on:#121217; --cap:#33333f; --side:#0c0c10; }
* { box-sizing: border-box; min-width: 0; }
html, body { height: 100%; margin: 0; }
body { background: var(--bg); color: var(--text); font: 13px/1.35 "Segoe UI Variable Text", "Segoe UI", "Open Sans", system-ui, sans-serif;
  display: flex; flex-direction: column; gap: 10px; padding: 10px; overflow: hidden; user-select: none; }
button { font: inherit; font-weight: 600; color: var(--text); background: var(--raised); border: 0; border-radius: 8px;
  height: 34px; padding: 0 12px; cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 7px; }
button:hover { background: var(--hover); }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
svg { width: 16px; height: 16px; flex: none; fill: none; stroke: currentColor; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
.row { display: flex; gap: 8px; flex: none; }
#go { min-width: 86px; } #go.off { background: var(--accent); color: var(--on); }
#who { max-width: 34%; justify-content: space-between; } #who span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
#sound { flex: 1; justify-content: space-between; } #sound span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.icon { width: 34px; padding: 0; flex: none; }
#stage { position: relative; flex: 1 1 0; min-height: 44px; background: var(--well); border-radius: 10px; overflow: hidden; }
canvas { position: absolute; inset: 0; width: 100%; height: 100%; }
#say { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center;
  text-align: center; padding: 0 12px; background: color-mix(in srgb, var(--well) 80%, transparent); }
#say b { font-size: 18px; font-weight: 600; } #say span { color: var(--muted); }
#nums { display: grid; grid-template-columns: repeat(4, 1fr) auto; gap: 4px; flex: none; align-items: center; }
#nums b { display: block; font-size: 20px; line-height: 1.15; font-weight: 600; font-variant-numeric: tabular-nums; }
#nums span { color: var(--muted); }
#keys { display: flex; flex-wrap: wrap; gap: 8px; flex: none; }
.cap { min-width: 40px; height: 40px; border-radius: 10px; background: var(--side); padding-bottom: 4px; }
.cap b { display: grid; place-items: center; height: 100%; padding: 0 12px; border-radius: 9px; background: var(--cap); font-weight: 600; font-size: 14px; }
.cap.down { padding: 3px 0 1px; } .cap.down b { background: var(--accent); color: var(--on); }
#mix { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 6px 20px; flex: none; }
#mix div { display: flex; justify-content: space-between; } #mix output { color: var(--muted); font-weight: 600; }
input[type=range] { appearance: none; width: 100%; height: 20px; margin: 0; background: none; cursor: pointer; display: block; }
input::-webkit-slider-runnable-track { height: 6px; border-radius: 3px;
  background: linear-gradient(to right, var(--accent) var(--at, 0%), var(--track) var(--at, 0%)); }
input::-webkit-slider-thumb { appearance: none; width: 16px; height: 16px; margin-top: -5px; border-radius: 50%;
  background: var(--card); border: 3px solid var(--accent); }
#sheet { position: fixed; inset: 0; background: var(--bg); padding: 10px; display: flex; flex-direction: column; gap: 8px; z-index: 2; }
#sheet header { display: flex; align-items: center; justify-content: space-between; font-size: 15px; font-weight: 600; }
#list { overflow-y: auto; display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 6px; align-content: start; }
#list button { height: auto; min-height: 44px; padding: 6px 12px; flex-direction: column; align-items: flex-start; justify-content: center;
  gap: 0; background: var(--card); text-align: left; }
#list button:hover { background: var(--raised); } #list button.on { box-shadow: inset 0 0 0 2px var(--accent); }
#list span { color: var(--muted); font-weight: 400; } #list h2 { grid-column: 1 / -1; font-size: 13px; font-weight: 600; margin: 4px 0 0; color: var(--muted); }
[hidden] { display: none !important; }
body.closed > *:not(#stage) { display: none; }
::-webkit-scrollbar { width: 10px; } ::-webkit-scrollbar-thumb { background: var(--hover); border-radius: 5px; }
/* a short dock keeps what matters: Start, the sound, the waveform */
@media (max-height: 330px) { #keys { display: none; } }
@media (max-height: 270px) { #mix { display: none; } }
@media (max-height: 170px) { #nums { display: none; } }
@media (max-width: 250px) { #hear { display: none; } #go { min-width: 0; } #nums b { font-size: 17px; } #nums { grid-template-columns: repeat(2, 1fr); } }
@media (max-width: 360px) { #who { display: none; } #test { display: none; } #nums { grid-template-columns: repeat(4, 1fr); } }
@media (max-width: 250px) { #nums { grid-template-columns: repeat(2, 1fr); } }
</style></head>
<body class="closed">
<div class="row">
  <button id="go" class="off"><svg viewBox="0 0 24 24"><path id="goicon" d="M6 4l14 8-14 8z"/></svg><span id="gotext">Start</span></button>
  <button id="who" title="Change the profile" hidden><span id="profile"></span><svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg></button>
  <button id="sound" title="Change the sound"><span id="pack"></span><svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg></button>
  <button id="hear" class="icon" title="Hear it" aria-label="Hear it"><svg viewBox="0 0 24 24"><path d="M11 5 6 9H3v6h3l5 4zM15.5 9a4 4 0 0 1 0 6M18.5 6a8 8 0 0 1 0 12"/></svg></button>
  <button id="show" class="icon" title="Open Clickwave" aria-label="Open Clickwave"><svg viewBox="0 0 24 24"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/></svg></button>
</div>
<div id="stage"><canvas id="wave"></canvas><div id="say"><b id="big">Clickwave is closed</b><span id="small">Open it and this connects by itself</span></div></div>
<div id="nums"><div><b id="cps">0</b><span>CPS</span></div><div><b id="peak">0</b><span>Peak</span></div><div><b id="session">0</b><span>Session</span></div><div><b id="lifetime">0</b><span>All time</span></div><button id="test" title="Ten seconds, as fast as you can">CPS test</button></div>
<div id="keys"></div>
<div id="mix">
  <label><div><span>Volume</span><output id="vout"></output></div><input id="volume" type="range" min="0" max="200"></label>
  <label><div><span>Key-up click</span><output id="rout"></output></div><input id="release" type="range" min="0" max="100"></label>
</div>
<div id="sheet" hidden><header><span id="heading">Sounds</span><button id="done" class="icon" title="Close" aria-label="Close"><svg viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg></button></header><div id="list"></div></div>
<script>
const VERSION = "%VERSION%", $ = id => document.getElementById(id), caps = {};
let S = null, es = null, trace = [], raf = 0, held = null, sendAt = {}, waiting = {}, view = "pack";
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});

const run = (name, value) => fetch("do", { method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ do: name, value }) }).catch(() => {});
// sliders: the first move at once, then at most every 80 ms, always ending on the last value
const runSoon = (name, value) => {
  clearTimeout(waiting[name]);
  const wait = (sendAt[name] || 0) + 80 - performance.now();
  if (wait <= 0) { sendAt[name] = performance.now(); run(name, value); }
  else waiting[name] = setTimeout(() => { sendAt[name] = performance.now(); run(name, value); }, wait);
};
const compact = n => n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e4 ? (n / 1e3).toFixed(1) + "k" : n.toLocaleString();
const slide = (id, out, v) => { const el = $(id); if (held !== id) el.value = v; paint(id, out); };
const paint = (id, out) => { const el = $(id); el.style.setProperty("--at", el.value / el.max * 100 + "%");
  $(out).textContent = id === "release" && +el.value === 0 ? "Off" : el.value + "%"; };

function state(m) {
  if (m.version !== VERSION) { location.reload(); return; }
  S = m;
  for (const k in m.theme) document.documentElement.style.setProperty("--" + k, m.theme[k]);
  document.body.classList.remove("closed");
  $("go").className = m.running ? "" : "off"; $("gotext").textContent = m.running ? "Stop" : "Start";
  $("goicon").setAttribute("d", m.running ? "M6 5h12v14H6z" : "M6 4l14 8-14 8z");
  $("go").title = m.hotkey ? "Hotkey: " + m.hotkey : "";
  const now = m.packs.find(p => p.name === m.pack); $("pack").textContent = now ? now.title : m.pack;
  $("who").hidden = m.profiles.length < 2; $("profile").textContent = m.profile;
  slide("volume", "vout", m.volume); slide("release", "rout", m.release);
  $("keys").replaceChildren(...m.keys.map(k => { const d = document.createElement("div"), b = document.createElement("b");
    b.textContent = k.label; d.className = "cap" + (k.down ? " down" : ""); d.append(b); caps[k.id] = d; return d; }));
  if (!$("sheet").hidden) sheet();
  stats(m);
}
function stats(m) {
  for (const k of ["cps", "peak", "session", "lifetime"]) $(k).textContent = compact(m.stats[k]);
  const [big, small] = m.message; $("say").hidden = !big; $("big").textContent = big || ""; $("small").textContent = small;
  $("test").textContent = m.testing ? "Cancel" : "CPS test";
}
function sheet() {
  const group = (title, items) => { if (!items.length) return []; const h = document.createElement("h2"); h.textContent = title;
    return [h, ...items.map(p => { const b = document.createElement("button"), s = document.createElement("span");
      b.append(p.title, s); s.textContent = p.blurb; b.className = p.name === S.pack ? "on" : ""; b.onclick = () => run("pack", p.name); return b; })]; };
  const y = $("list").scrollTop;
  $("heading").textContent = view === "pack" ? "Sounds" : "Profiles";
  if (view === "profile") {
    $("list").replaceChildren(...S.profiles.map(n => { const b = document.createElement("button"); b.textContent = n;
      b.className = n === S.profile ? "on" : ""; b.onclick = () => { run("profile", n); $("sheet").hidden = true; }; return b; }));
    return;
  }
  $("list").replaceChildren(...group("Built in", S.packs.filter(p => p.builtin)), ...group("Yours", S.packs.filter(p => !p.builtin)));
  $("list").scrollTop = y;
}
function connect() {
  es = new EventSource("events");
  es.onmessage = e => { const m = JSON.parse(e.data);
    if (m.type === "state") state(m);
    else if (m.type === "stats") stats(m);
    else if (m.type === "hit") { if (caps[m.id]) caps[m.id].classList.toggle("down", m.down); }
    else if (m.type === "wave") { trace.push({ t: performance.now(), o: m.outline, g: m.gain }); if (!raf) raf = requestAnimationFrame(draw); } };
  es.onerror = () => { es.close(); S = null; document.body.classList.add("closed"); $("sheet").hidden = true; $("say").hidden = false;
    $("big").textContent = "Clickwave is closed"; $("small").textContent = "Open it and this connects by itself"; setTimeout(connect, 2000); };
}
function draw() {
  const c = $("wave"), x = c.getContext("2d"), r = devicePixelRatio || 1, w = c.clientWidth, h = c.clientHeight, css = getComputedStyle(document.documentElement);
  if (c.width !== Math.round(w * r) || c.height !== Math.round(h * r)) { c.width = Math.round(w * r); c.height = Math.round(h * r); }
  x.setTransform(r, 0, 0, r, 0, 0); x.clearRect(0, 0, w, h);
  const now = performance.now(), span = 2400, n = Math.max(1, Math.floor((w - 20) / 5)), lv = new Float32Array(n);
  trace = trace.filter(q => now - q.t < span + 200);
  for (const q of trace) { const first = n - 1 - Math.floor((now - q.t) / span * n), k = Math.max(1, q.o.length);
    for (let j = 0; j < 4; j++) { const i = first + j; if (i < 0 || i >= n) continue;
      const a = Math.floor(k * j / 4); lv[i] = Math.max(lv[i], Math.max(...q.o.slice(a, Math.max(a + 1, Math.floor(k * (j + 1) / 4)))) * q.g); } }
  const loud = css.getPropertyValue("--accent"), quiet = css.getPropertyValue("--track");
  for (let i = 0; i < n; i++) { const v = lv[i], y = v <= .002 ? 1.5 : Math.max(3, Math.min(1, Math.pow(v, .6) * 1.05) * (h / 2 - 6));
    x.fillStyle = v <= .002 ? quiet : loud; x.beginPath(); x.roundRect(10 + i * 5, h / 2 - y, 3, 2 * y, 1.5); x.fill(); }
  raf = trace.length ? requestAnimationFrame(draw) : 0;
}
// Clicking a button must not leave focus on it, or the keys you play with would press it again.
addEventListener("mousedown", e => { if (e.target.closest("button")) e.preventDefault(); });
$("go").onclick = () => S && run("running", !S.running);
$("hear").onclick = () => run("preview", true);
$("show").onclick = () => run("show", true);
$("test").onclick = () => run("test", true);
$("who").onclick = () => { view = "profile"; $("sheet").hidden = false; sheet(); };
$("sound").onclick = () => { view = "pack"; $("sheet").hidden = false; sheet(); const on = document.querySelector("#list .on"); if (on) on.scrollIntoView({ block: "center" }); };
$("done").onclick = () => $("sheet").hidden = true;
addEventListener("keydown", e => { if (e.key === "Escape") $("sheet").hidden = true; });
for (const [id, out, first] of [["volume", "vout", 100], ["release", "rout", 60]]) {
  const el = $(id);
  el.oninput = () => { paint(id, out); runSoon(id, +el.value); };
  el.onpointerdown = () => held = id;
  el.onpointerup = el.onpointercancel = () => { held = null; el.blur(); };
  el.ondblclick = () => { el.value = first; el.oninput(); };
}
new ResizeObserver(() => { if (!raf) raf = requestAnimationFrame(draw); }).observe($("stage"));
connect();
</script></body></html>"""
