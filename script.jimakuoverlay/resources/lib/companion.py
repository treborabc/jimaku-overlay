"""Phone companion web page served by the overlay service.

The page shows Japanese cues synced to Kodi playback and can search
and download from Jimaku through the addon, so the phone view and the
TV overlay always share one file, one delay, and one playhead.

Security shape: the server only runs when the user enables it in
settings (default off). API requests must carry the random token
generated on the box, either in the URL (the QR-code path) or in a
cookie set after entering the short PIN shown on the TV. Anyone on
the LAN with the token or the PIN can use the page, so treat both
like a password; PIN attempts are rate-limited per address.
"""
import json
import os
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jimaku
import translate as translate_mod

PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Jimaku Companion</title>
<style>
  body { background:#111; color:#eee; font-family:sans-serif; margin:0; padding:12px; }
  #status { color:#9ab; font-size:14px; margin-bottom:8px; }
  .cue { font-size:26px; line-height:1.5; padding:10px 12px; margin:6px 0;
         background:#1c1c1c; border-radius:8px; text-align:left;
         -webkit-user-select:text; user-select:text; }
  .cue.current { background:#234; outline:2px solid #48c; }
  .cue .time { display:block; font-size:12px; color:#89a; }
  .cue a { color:#7bf; font-size:14px; text-decoration:none; margin-left:8px; }
  button { font-size:16px; padding:8px 14px; margin:4px 4px 4px 0;
           background:#333; color:#eee; border:1px solid #555; border-radius:8px; }
  button.on { background:#275; }
  input { font-size:16px; padding:8px; width:65%; background:#222; color:#eee;
          border:1px solid #555; border-radius:8px; }
  .result { display:block; width:100%; text-align:left; }
  #msg { color:#fc9; min-height:20px; }
  .cue .en { display:block; font-size:18px; color:#bcd; margin-top:4px; }
  .glosscols { display:flex; flex-wrap:wrap; gap:4px 14px; margin-top:8px; }
  .tok { display:inline-flex; flex-direction:column; align-items:center; }
  .tok ruby { font-size:24px; }
  .tok rt { font-size:12px; color:#9ab; }
  .tok .g { font-size:14px; color:#bcd; }
  #trmsg { color:#fc9; font-size:14px; min-height:18px; }
</style>
</head>
<body>
<div id="status">connecting...</div>
<div id="pinbox" style="display:none">
  <p>Enter the PIN shown on the TV:</p>
  <input id="pin" inputmode="numeric" autocomplete="one-time-code" maxlength="4" placeholder="PIN">
  <button id="pinok">Unlock</button>
</div>
<div>
  <button id="freeze">Freeze for lookup</button>
  <button id="pause">Pause TV</button>
  <button id="visible">TV overlay</button>
  <button id="translate">Translate</button>
</div>
<div>
  <button id="delayminus">Delay -0.25s</button>
  <span id="delay"></span>
  <button id="delayplus">Delay +0.25s</button>
</div>
<div id="trmsg"></div>
<div id="cues"></div>
<hr>
<div>
  <input id="query" placeholder="Jimaku search (show title)">
  <button id="search">Search</button>
</div>
<div id="msg"></div>
<div id="results"></div>
<script>
const token = new URLSearchParams(location.search).get("t") || "";
let cues = [], revision = "", frozenAt = null, state = null, lastCueHtml = null;
let glossData = null, glossRevision = "", glossFetchedAt = 0;
let translateOn = localStorage.getItem("jimakuTranslate") === "1";
const translations = new Map(), trPending = new Set(), trFailed = new Map();

function cueText(i) { return cues[i] ? cues[i][2].replace(/\n/g, " ") : ""; }

function glossHtml(i) {
  const tokens = glossData && glossData[i];
  if (!tokens || !tokens.length) return "";
  let html = "<span class='glosscols'>";
  for (const t of tokens) {
    const furi = t.reading && t.reading !== t.surface
      ? "<rt>" + esc(t.reading) + "</rt>" : "";
    html += "<span class='tok'><ruby>" + esc(t.surface || "") + furi +
      "</ruby><span class='g'>" + esc(t.gloss || "") + "</span></span>";
  }
  return html + "</span>";
}

async function prefetchTranslations(frozenCheck) {
  if (!translateOn || !cues.length || !state) return;
  // Quota is spent only near the playhead: the current cue and the
  // next two while following playback. Freezing is an explicit check,
  // so it translates the frozen cue and the visible window around it
  // (three before, two after) once, on the freeze action itself;
  // polling while frozen requests nothing further.
  if (frozenAt !== null && !frozenCheck) return;
  const center = frozenAt === null ? state.cue_index : frozenAt;
  const first = frozenAt === null ? center : center - 3;
  const want = [];
  for (let i = Math.max(0, first);
       i <= Math.min(cues.length - 1, center + 2); i++) {
    const t = cueText(i);
    if (t && !translations.has(t) && !trPending.has(t) &&
        Date.now() - (trFailed.get(t) || 0) > 60000) want.push(t);
  }
  if (!want.length) return;
  want.forEach(t => trPending.add(t));
  try {
    const data = await api("/api/translate", {texts: want});
    want.forEach((t, i) => {
      const en = data.translations && data.translations[i];
      if (en) translations.set(t, en); else trFailed.set(t, Date.now());
    });
    document.getElementById("trmsg").textContent = data.error || "";
  } catch (e) {
    want.forEach(t => trFailed.set(t, Date.now()));
    document.getElementById("trmsg").textContent = "translation failed: " + e.message;
  }
  want.forEach(t => trPending.delete(t));
  render();
}

async function api(path, body) {
  const opt = body ? {method:"POST", headers:{"Content-Type":"application/json"},
                      body: JSON.stringify(body)} : {};
  const r = await fetch(path + (token ? "?t=" + encodeURIComponent(token) : ""), opt);
  if (r.status === 403) document.getElementById("pinbox").style.display = "block";
  if (!r.ok) throw new Error((await r.json().catch(()=>({}))).error || r.status);
  document.getElementById("pinbox").style.display = "none";
  return r.json();
}
document.getElementById("pinok").onclick = async () => {
  const pin = document.getElementById("pin").value.trim();
  const r = await fetch("/api/pin", {method:"POST",
    headers:{"Content-Type":"application/json"}, body: JSON.stringify({pin})});
  if (r.ok) { document.getElementById("pinbox").style.display = "none"; poll(); }
  else document.getElementById("status").textContent =
    "wrong PIN" + (r.status === 429 ? " (too many tries, wait a minute)" : "");
};
function fmt(s){ s=Math.max(0,Math.floor(s));
  return Math.floor(s/60)+":"+String(s%60).padStart(2,"0"); }
function esc(t){ const d=document.createElement("div"); d.textContent=t; return d.innerHTML; }

function render() {
  if (!state) return;
  const st = document.getElementById("status");
  st.textContent = (state.show || state.title || "Nothing playing") +
    (state.episode ? " ep " + state.episode : "") +
    "  " + fmt(state.time) + " / " + fmt(state.total) +
    (state.paused ? "  (paused)" : "") +
    (state.file ? "  " + state.file : "  no JP file loaded");
  const qbox = document.getElementById("query");
  if (!qbox.value && document.activeElement !== qbox && (state.show || state.title))
    qbox.value = state.show || state.title;
  document.getElementById("delay").textContent =
    "delay " + (state.delay >= 0 ? "+" : "") + state.delay.toFixed(2) + "s";
  document.getElementById("visible").className = state.visible ? "on" : "";
  document.getElementById("translate").className = translateOn ? "on" : "";
  document.getElementById("freeze").textContent =
    frozenAt === null ? "Freeze for lookup" : "Follow playback";

  const center = frozenAt === null ? state.cue_index : frozenAt;
  const box = document.getElementById("cues");
  if (!cues.length) { box.innerHTML = "<div class='cue'>No Japanese cues loaded. Search Jimaku below.</div>"; return; }
  let html = "";
  for (let i = Math.max(0, center - 3); i <= Math.min(cues.length - 1, center + 2); i++) {
    const c = cues[i];
    html += "<div class='cue" + (i === state.cue_index && frozenAt === null ? " current" : "") +
      "' data-i='" + i + "'><span class='time'>" + fmt(c[0]) + "</span>" +
      "<span class='text'>" + esc(c[2]).replace(/\n/g, "<br>") + "</span>" +
      (i === center ? glossHtml(i) : "") +
      (translateOn && translations.has(cueText(i))
        ? "<span class='en'>" + esc(translations.get(cueText(i))) + "</span>" : "") +
      "<a href='https://jisho.org/search/" + encodeURIComponent(c[2].replace(/\n/g," ")) +
      "' target='_blank' rel='noopener'>Jisho</a></div>";
  }
  // Replacing the cue DOM on every poll wipes any text selection,
  // which kills long-press select-and-translate on phones. Only
  // re-render when the visible cues actually change, and never
  // while a selection inside the cue list is active.
  const sel = window.getSelection();
  if (sel && !sel.isCollapsed && box.contains(sel.anchorNode)) return;
  if (html === lastCueHtml) return;
  lastCueHtml = html;
  box.innerHTML = html;
  box.querySelectorAll(".cue").forEach(el => {
    let downAt = 0;
    el.addEventListener("pointerdown", () => { downAt = Date.now(); });
    el.addEventListener("click", ev => {
      if (ev.target.tagName === "A") return;
      if (!ev.target.closest(".text")) return;
      // A long press is a text selection, not a tap.
      if (Date.now() - downAt > 450) return;
      const s = window.getSelection();
      if (s && !s.isCollapsed) return;
      // Tap sends the full cue to Jisho; word fragments from a tap
      // point segment unreliably in Japanese.
      const text = cueText(Number(el.dataset.i));
      if (text) window.open("https://jisho.org/search/" + encodeURIComponent(text), "_blank");
    });
  });
}

let polling = false;
async function poll() {
  if (polling) return; polling = true;
  try {
    state = await api("/api/state");
    if (state.revision !== revision) {
      const data = await api("/api/cues");
      cues = data.cues; revision = data.revision; trFailed.clear();
      glossData = null; glossRevision = "";
    }
    // Gloss data lands after the cue list when the fetch finishes;
    // keep asking, throttled, until it matches the loaded file.
    if ((glossRevision !== revision || !glossData) &&
        Date.now() - glossFetchedAt > 2000) {
      glossFetchedAt = Date.now();
      try {
        const g = await api("/api/glossdata");
        if (g.revision === revision) {
          glossData = g.gloss; glossRevision = g.revision;
        }
      } catch (e) { /* plain cues stay; retry on a later poll */ }
    }
    render();
    prefetchTranslations();
  } catch (e) {
    document.getElementById("status").textContent = "connection lost: " + e.message;
  }
  setTimeout(() => { polling = false; poll(); }, 300);
}

document.getElementById("translate").onclick = () => {
  translateOn = !translateOn;
  localStorage.setItem("jimakuTranslate", translateOn ? "1" : "0");
  if (!translateOn) document.getElementById("trmsg").textContent = "";
  trFailed.clear();
  // Turning Translate on while frozen is also an explicit check of
  // the frozen window; while following, it starts at the playhead.
  render(); prefetchTranslations(frozenAt !== null);
};
document.getElementById("freeze").onclick = () => {
  frozenAt = frozenAt === null ? (state ? state.cue_index : 0) : null;
  render();
  prefetchTranslations(frozenAt !== null);
};
document.getElementById("pause").onclick = () => api("/api/pause", {}).catch(()=>{});
document.getElementById("visible").onclick = () =>
  api("/api/visible", {visible: !(state && state.visible)}).catch(()=>{});
document.getElementById("delayminus").onclick = () => api("/api/delay", {delta:-0.25}).catch(()=>{});
document.getElementById("delayplus").onclick = () => api("/api/delay", {delta:0.25}).catch(()=>{});

const msg = t => document.getElementById("msg").textContent = t;
document.getElementById("search").onclick = async () => {
  const q = document.getElementById("query").value.trim();
  if (!q) return;
  msg("searching Jimaku...");
  try {
    const detected = state && (state.show || state.title);
    const season = (detected && q === detected && state.season)
      ? parseInt(state.season) : null;
    const entries = await api("/api/search", {query:q, season:season});
    const box = document.getElementById("results"); box.innerHTML = "";
    msg(entries.length ? "" : "No Jimaku entries found.");
    entries.forEach(e => {
      const b = document.createElement("button"); b.className = "result";
      b.textContent = e.label;
      b.onclick = () => listFiles(e.id);
      box.appendChild(b);
    });
  } catch (e) { msg("search failed: " + e.message); }
};
async function listFiles(entryId) {
  msg("listing files...");
  try {
    const ep = state && state.episode ? parseInt(state.episode) : null;
    const files = await api("/api/files", {entry_id:entryId, episode:ep});
    const box = document.getElementById("results"); box.innerHTML = "";
    msg(files.length ? "" : "No subtitle files in that entry.");
    files.forEach(f => {
      const b = document.createElement("button"); b.className = "result";
      b.textContent = f.name;
      b.onclick = async () => {
        msg("downloading " + f.name + "...");
        try {
          await api("/api/download", {url:f.url, name:f.name});
          msg("loaded " + f.name); box.innerHTML = "";
        } catch (e) { msg("download failed: " + e.message); }
      };
      box.appendChild(b);
    });
  } catch (e) { msg("file list failed: " + e.message); }
}
poll();
</script>
</body>
</html>
"""


def load_or_create_token(profile_dir):
    path = os.path.join(profile_dir, "companion_token.txt")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            token = fh.read().strip()
        if len(token) >= 16:
            return token
    except OSError:
        pass
    token = secrets.token_urlsafe(18)
    os.makedirs(profile_dir, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(token)
    return token


def load_or_create_pin(profile_dir):
    path = os.path.join(profile_dir, "companion_pin.txt")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            pin = fh.read().strip()
        if len(pin) == 4 and pin.isdigit():
            return pin
    except OSError:
        pass
    pin = "%04d" % secrets.randbelow(10000)
    os.makedirs(profile_dir, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(pin)
    return pin


class Companion:
    """HTTP server thread. All Kodi state comes through callbacks so
    this module stays importable and testable outside Kodi.

    callbacks:
      get_state() -> dict for /api/state (must include revision)
      get_cues() -> (revision, [(start, end, text), ...])
      get_gloss() -> (revision, [[token, ...], ...] or None)
      adjust_delay(delta), set_visible(bool), toggle_pause()
      load_downloaded(name, data) -> path loaded into the overlay
      api_key() -> Jimaku API key string
      translate_config() -> {provider, email, deepl_key}
    """

    def __init__(self, port, token, callbacks, log, pin=None, profile_dir=None):
        self.port = port
        self.token = token
        self.pin = pin
        self._pin_fails = {}  # ip -> (fail count, locked-until epoch)
        self.cb = callbacks
        self.log = log
        self.server = None
        self.thread = None
        self._translate_lock = threading.Lock()
        self._translate_cache = translate_mod.TranslationCache(profile_dir)

    def translate(self, texts):
        # One upstream batch at a time: prefetch calls from the page
        # overlap playback polls, and quota is the scarce resource.
        config = self.cb.get("translate_config", lambda: {})() or {}
        with self._translate_lock:
            return translate_mod.translate_texts(
                texts, config.get("provider", "mymemory"),
                self._translate_cache,
                email=config.get("email", ""),
                deepl_key=config.get("deepl_key", ""))

    def start(self):
        companion = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, body, content_type="application/json",
                      set_cookie=False):
                if isinstance(body, (dict, list)):
                    body = json.dumps(body, ensure_ascii=False).encode("utf-8")
                elif isinstance(body, str):
                    body = body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                if set_cookie:
                    self.send_header(
                        "Set-Cookie",
                        "jimaku_auth=%s; Path=/; Max-Age=31536000; "
                        "HttpOnly; SameSite=Lax" % companion.token)
                self.end_headers()
                self.wfile.write(body)

            def _authed(self, query):
                given = (query.get("t") or [""])[0]
                if given and secrets.compare_digest(given, companion.token):
                    return True
                for part in (self.headers.get("Cookie") or "").split(";"):
                    name, _, value = part.strip().partition("=")
                    if name == "jimaku_auth" and secrets.compare_digest(
                            value, companion.token):
                        return True
                return False

            def _pin_ok(self, pin):
                """Rate-limited PIN check: 5 fails locks the address
                out for 60 seconds."""
                if not companion.pin:
                    return False, 403
                ip = self.client_address[0]
                fails, locked_until = companion._pin_fails.get(ip, (0, 0))
                if time.time() < locked_until:
                    return False, 429
                if secrets.compare_digest(str(pin), companion.pin):
                    companion._pin_fails.pop(ip, None)
                    return True, 200
                fails += 1
                if fails >= 5:
                    companion._pin_fails[ip] = (0, time.time() + 60)
                    return False, 429
                companion._pin_fails[ip] = (fails, 0)
                return False, 403

            def _body(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > 65536:
                    return {}
                try:
                    return json.loads(self.rfile.read(length).decode("utf-8"))
                except Exception:
                    return {}

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                query = urllib.parse.parse_qs(parsed.query)
                if parsed.path == "/":
                    # Page itself is public on the LAN; it shows a PIN
                    # prompt until an API call succeeds. A valid token
                    # in the URL (QR path) plants the auth cookie.
                    given = (query.get("t") or [""])[0]
                    plant = bool(given) and secrets.compare_digest(
                        given, companion.token)
                    return self._send(200, PAGE, "text/html; charset=utf-8",
                                      set_cookie=plant)
                if not self._authed(query):
                    return self._send(403, {"error": "bad token"})
                if parsed.path == "/api/state":
                    return self._send(200, companion.cb["get_state"]())
                if parsed.path == "/api/cues":
                    revision, cues = companion.cb["get_cues"]()
                    return self._send(200, {"revision": revision, "cues": cues})
                if parsed.path == "/api/glossdata":
                    revision, gloss = companion.cb.get(
                        "get_gloss", lambda: ("", None))()
                    return self._send(200, {"revision": revision,
                                            "gloss": gloss})
                return self._send(404, {"error": "not found"})

            def do_POST(self):
                parsed = urllib.parse.urlparse(self.path)
                query = urllib.parse.parse_qs(parsed.query)
                body = self._body()
                if parsed.path == "/api/pin":
                    ok, code = self._pin_ok(body.get("pin", ""))
                    if ok:
                        return self._send(200, {"ok": True}, set_cookie=True)
                    return self._send(code, {"error": "bad PIN"})
                if not self._authed(query):
                    return self._send(403, {"error": "bad token"})
                try:
                    if parsed.path == "/api/delay":
                        companion.cb["adjust_delay"](float(body.get("delta", 0)))
                    elif parsed.path == "/api/visible":
                        companion.cb["set_visible"](bool(body.get("visible")))
                    elif parsed.path == "/api/pause":
                        companion.cb["toggle_pause"]()
                    elif parsed.path == "/api/translate":
                        texts = body.get("texts")
                        if not isinstance(texts, list) or not texts \
                                or len(texts) > 50:
                            return self._send(400, {"error": "texts must be a list of 1-50 strings"})
                        texts = [str(t)[:2000] for t in texts]
                        return self._send(200, companion.translate(texts))
                    elif parsed.path == "/api/search":
                        key = companion.cb["api_key"]()
                        if not key:
                            return self._send(400, {"error": "Jimaku API key not set in addon settings"})
                        entries = jimaku.search(key, jimaku.with_season(str(body.get("query", "")), body.get("season")))[:25]
                        return self._send(200, [
                            {"id": e.get("id"), "label": jimaku.entry_label(e)}
                            for e in entries
                        ])
                    elif parsed.path == "/api/files":
                        key = companion.cb["api_key"]()
                        if not key:
                            return self._send(400, {"error": "Jimaku API key not set in addon settings"})
                        episode = body.get("episode")
                        file_list = jimaku.files(key, body.get("entry_id"), episode)
                        if not file_list and episode:
                            file_list = jimaku.files(key, body.get("entry_id"))
                        subs = [f for f in file_list
                                if f.get("name", "").lower().endswith((".srt", ".ass", ".ssa"))]
                        subs.sort(key=lambda f: (
                            0 if "jpn" in f["name"].lower() or "[ja" in f["name"].lower() else 1,
                            f["name"].lower()))
                        return self._send(200, [
                            {"name": f["name"], "url": f.get("url", "")}
                            for f in subs[:50]
                        ])
                    elif parsed.path == "/api/download":
                        url = str(body.get("url", ""))
                        name = os.path.basename(str(body.get("name", "subs.srt")))
                        # Only Jimaku download URLs, never arbitrary fetches.
                        full = jimaku.BASE + url if url.startswith("/") else url
                        host = urllib.parse.urlparse(full).hostname or ""
                        if host != "jimaku.cc" and not host.endswith(".jimaku.cc"):
                            return self._send(400, {"error": "download URL is not jimaku.cc"})
                        if not name.lower().endswith((".srt", ".ass", ".ssa")):
                            return self._send(400, {"error": "not a subtitle file"})
                        data = jimaku.download(url)
                        companion.cb["load_downloaded"](name, data)
                    else:
                        return self._send(404, {"error": "not found"})
                except Exception as exc:
                    companion.log("companion request failed: %s" % exc)
                    return self._send(500, {"error": str(exc)})
                return self._send(200, {"ok": True})

        self.server = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.log("phone companion listening on port %d" % self.port)

    def stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
            self.log("phone companion stopped")
