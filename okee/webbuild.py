"""Build a copy of the whole app that runs inside one web page (for a private claude.ai artifact).
The page is the normal UI. Instead of calling the local server it runs the same Python code in the
browser (Pyodide) against a copy of the database taken when the copy was built. Nothing is rewritten:
the rules, counts and rankings are the ones in this package.

What the copy cannot do: reach the forecast or the lake gauges, download files, or keep changes."""
import json
import os
from datetime import datetime

from . import db

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "web")
PYODIDE = "pyodide/"      # the engine ships beside the page (web/pyodide, Pyodide 0.26.4), so no outside host is needed
# Answers that take seconds to minutes in the browser and depend on nothing but the data, worked out once when the copy is built.
PRECOMPUTED = ("/api/study", "/api/holdup", "/api/backtest", "/api/biteclock")

BOOT = r"""
import json, os, sys, sqlite3, time, urllib.request
for name, src in APP["files"].items():
    os.makedirs(os.path.dirname("/app/okee/" + name), exist_ok=True)
    with open("/app/okee/" + name, "w", encoding="utf-8") as fh:
        fh.write(src)
sys.path.insert(0, "/app")
_c = sqlite3.connect("/app/okee.db")
_c.executescript(APP["sql"])
_c.commit(); _c.close()
os.environ["OKEE_DB"] = "/app/okee.db"

def _no_network(*a, **k):
    raise OSError("this copy cannot reach the internet")
urllib.request.urlopen = _no_network
time.sleep = lambda s: None

from urllib.parse import urlparse, parse_qs
from okee import db, server

CACHE = dict(APP.get("cache") or {})

def handle(url, body):
    u = urlparse(url)
    if body:
        CACHE.clear()        # a change made in this copy makes the stored answers out of date
    elif u.path in CACHE and not u.query:
        return json.dumps([200, CACHE[u.path]])
    con = db.connect()
    try:
        res = server.api(con, u.path, parse_qs(u.query), json.loads(body) if body else None)
        if res is KeyError:
            return json.dumps([404, {"error": "Not found"}])
        return json.dumps([200, res], default=str)
    except ValueError as err:
        return json.dumps([400, {"error": str(err)}])
    except Exception as err:
        return json.dumps([500, {"error": f"This copy could not do that ({type(err).__name__}: {err})"}])
    finally:
        con.close()
"""

ENGINE = r"""// Runs the app's Python in the background, so the page keeps responding while answers are worked out.
const realFetch = self.fetch.bind(self);
self.fetch = async (url, opts) => {
  const u = String(url);
  if (/\/pyodide\/[^?]*\.zip$/.test(u.split("?")[0])) {
    // The host serves no .zip files, so the engine's two archives ship as base64 text and are decoded here.
    const r = await realFetch(u.split("?")[0] + ".b64.txt");
    if (!r.ok) return r;
    const bin = atob((await r.text()).trim()), bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new Response(bytes, {status: 200, headers: {"Content-Type": "application/zip"}});
  }
  return realFetch(url, opts);
};
let handle = null;
onmessage = async e => {
  const m = e.data;
  if (m.start) {
    try {
      postMessage({stage: "Loading the engine\u2026 (about 14 MB the first time)"});
      importScripts(m.start + "__PYODIDE__pyodide.js");
      const py = await loadPyodide({indexURL: m.start + "__PYODIDE__"});
      postMessage({stage: "Loading the tournament data\u2026"});
      const [app] = await Promise.all([realFetch(m.start + "app.json").then(r => r.json()), py.loadPackage("sqlite3")]);
      py.globals.set("APP", py.toPy(app));
      postMessage({stage: "Starting the app\u2026"});
      await py.runPythonAsync(__BOOT__);
      handle = py.globals.get("handle");
      postMessage({ready: true});
    } catch (err) {
      postMessage({failed: String(err && err.message || err)});
    }
    return;
  }
  let out;
  try { out = handle(m.url, m.body); } catch (err) { out = JSON.stringify([500, {error: "This copy could not do that (" + err.message + ")"}]); }
  postMessage({id: m.id, out});
};
"""

SHIM = r"""
<style>
a[href^="/offline"]{display:none!important}
#webBoot{position:fixed;inset:0;z-index:999;background:var(--bg);display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;padding:24px;text-align:center}
#webBoot b{font-size:22px}#webBoot span{color:var(--sub);font-size:15px;max-width:420px}
#webCopy{background:var(--card);color:var(--sub);font-size:13px;text-align:center;padding:8px 14px;border-bottom:1px solid var(--line)}
</style>
<script>
(() => {
  const real = window.fetch.bind(window);
  let handle = null;
  let stage = "starting";
  const blocked = [];
  const say = t => { stage = t; const e = document.querySelector("#webBootMsg"); if (e) e.textContent = t; };
  const detail = () => (blocked.length ? " Blocked by the page rules: " + [...new Set(blocked)].slice(0, 4).join("; ") + "." : "");
  document.addEventListener("securitypolicyviolation", e => blocked.push(e.violatedDirective + " " + (e.blockedURI || "").split("?")[0].slice(-60)));
  const watchdog = setTimeout(() => { if (document.querySelector("#webBoot")) { const e = document.querySelector("#webBootMsg"); if (e) e.textContent = "Still not started after a minute. Stuck at: " + stage + "." + detail() + " The app on your computer is not affected."; } }, 60000);
  const done = () => { clearTimeout(watchdog); const b = document.querySelector("#webBoot"); if (b) b.remove(); };
  // First choice: the engine runs in the background (engine.js), so the page never locks up while it works.
  let worker = null, nextId = 0;
  const waiting = new Map();
  const inBackground = new Promise(resolve => {
    try { worker = new Worker("engine.js"); } catch (err) { return resolve(false); }
    const quit = () => { if (worker) worker.terminate(); worker = null; resolve(false); };
    worker.onerror = e => { e.preventDefault && e.preventDefault(); quit(); };
    worker.onmessage = e => {
      const m = e.data;
      if (m.stage) say(m.stage);
      else if (m.ready) { done(); resolve(true); }
      else if (m.failed) quit();
      else if (waiting.has(m.id)) { waiting.get(m.id)(m.out); waiting.delete(m.id); }
    };
    worker.postMessage({start: new URL(".", document.baseURI).href});
  });
  // Fallback, if this host does not allow a background engine: run it in the page as before.
  const ready = inBackground.then(ok => ok || (async () => {
    try {
      say("Loading the engine\u2026 (about 14 MB the first time)");
      if (typeof loadPyodide !== "function") await new Promise((res, rej) => { const s = document.createElement("script"); s.src = "__PYODIDE__pyodide.js"; s.onload = res; s.onerror = () => rej(new Error("the engine script did not load")); document.head.appendChild(s); });
      const py = await loadPyodide({indexURL: new URL("__PYODIDE__", document.baseURI).href});
      say("Loading the tournament data…");
      const [app] = await Promise.all([real("app.json").then(r => r.json()), py.loadPackage("sqlite3")]);
      py.globals.set("APP", py.toPy(app));
      say("Starting the app…");
      await py.runPythonAsync(__BOOT__);
      handle = py.globals.get("handle");
      done();
    } catch (err) {
      clearTimeout(watchdog);
      say("This copy could not start (" + stage + "): " + err.message + "." + detail() + " The app on your computer is not affected.");
      throw err;
    }
  })());
  const answer = (status, obj) => new Response(typeof obj === "string" ? obj : JSON.stringify(obj), {status, headers: {"Content-Type": "application/json"}});
  window.fetch = async (url, opts) => {
    const u = String(url);
    if (/\/pyodide\/[^?]*\.zip$/.test(u.split("?")[0])) {
      // The host serves no .zip files, so the engine's two archives ship as base64 text and are decoded here.
      const r = await real(u.split("?")[0] + ".b64.txt");
      if (!r.ok) return r;
      const bin = atob((await r.text()).trim()), bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      return new Response(bytes, {status: 200, headers: {"Content-Type": "application/zip"}});
    }
    if (!u.startsWith("/api/")) return real(url, opts);
    if (u.startsWith("/api/refresh")) return answer(200, {refreshed: []});
    if (u.startsWith("/api/forecast")) return answer(200, {available: false, reason: "The forecast look-up only works in the app on your computer. Enter the conditions by hand here."});
    await ready;
    const body = opts && opts.body ? String(opts.body) : "";
    let out;
    if (worker) out = await new Promise(r => { const id = ++nextId; waiting.set(id, r); worker.postMessage({id, url: u, body}); });
    else { await new Promise(r => setTimeout(r, 0)); out = handle(u, body); }
    const [status, res] = JSON.parse(out);
    return answer(status, res);
  };
})();
</script>
"""

BANNER = ('<div id="webBoot"><b>Okeechobee</b><span id="webBootMsg">Loading… the first time takes a little while.</span></div>'
          '<div id="webCopy">Copy of your app from __SAVED__. Changes made here are not kept, and the forecast look-up is off. '
          'Make changes in the app on your computer, then ask for this copy to be republished.</div>')

SEARCH = ('<meta name="claude:search" content="A bass fishing tournament planner for one lake. It shows a ranked game plan of rods, '
          'upcoming tournaments, a lake map, past tournament results, pattern charts you can filter, a tackle list and a personal log. '
          'A multi-tab app with pill navigation in light or dark.">')


def event_days(con):
    """Dates of every tournament day: the only hourly weather the web copy carries (for the day-by-day replay).
    The rest of the hourly record stays on the PC; its daily summaries ship in full."""
    from . import enrich, units
    out = set()
    for _, s, e in enrich.dated_events(con):
        out.update(d.isoformat() for d in units.daterange(s, e))
    return out


def build(con=None, out_dir=None, saved_at=None):
    out_dir = out_dir or OUT
    os.makedirs(out_dir, exist_ok=True)
    saved_at = saved_at or datetime.now()
    saved = saved_at.strftime("%b ") + f"{saved_at.day}, {saved_at.year} at " + saved_at.strftime("%I:%M %p").lstrip("0")
    own = con is None
    con = con or db.connect()
    try:
        keep = event_days(con)
        sql = "\n".join(line for line in con.iterdump()
                        if not line.startswith('INSERT INTO "weather_hourly"') or line[37:47] in keep)
        from . import server
        cache = {p: json.loads(json.dumps(server.api(con, p, {}, None), default=str)) for p in PRECOMPUTED}
    finally:
        if own:
            con.close()
    files = {}
    for folder, dirs, names in os.walk(PKG):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(names):
            if name.endswith((".py", ".json", ".txt", ".md", ".csv")):
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    files[os.path.relpath(os.path.join(folder, name), PKG).replace(os.sep, "/")] = fh.read()
    with open(os.path.join(out_dir, "app.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"saved": saved, "files": files, "sql": sql, "cache": cache}, fh)
    with open(os.path.join(out_dir, "engine.js"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(ENGINE.replace("__PYODIDE__", PYODIDE).replace("__BOOT__", json.dumps(BOOT)))
    eng = os.path.join(out_dir, "pyodide")
    if os.path.isdir(eng):
        import base64
        for name in os.listdir(eng):
            if name.endswith(".zip"):
                with open(os.path.join(eng, name), "rb") as fh, open(os.path.join(eng, name + ".b64.txt"), "w", encoding="ascii", newline="\n") as out:
                    out.write(base64.b64encode(fh.read()).decode("ascii"))
    with open(os.path.join(PKG, "ui", "index.html"), encoding="utf-8") as fh:
        page = fh.read()
    shim = SHIM.replace("__PYODIDE__", PYODIDE).replace("__BOOT__", json.dumps(BOOT))
    for a, b in (("<title>Okeechobee</title>", "<title>Okeechobee</title>\n" + SEARCH), ("</head>", shim + "</head>"),
                 ("<body>", "<body>" + BANNER.replace("__SAVED__", saved))):
        if a not in page:
            raise ValueError(f"The page no longer contains {a!r}; the web copy cannot be built")
        page = page.replace(a, b, 1)
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(page)
    return {"dir": out_dir, "saved": saved, "page_bytes": len(page.encode("utf-8")), "data_bytes": os.path.getsize(os.path.join(out_dir, "app.json"))}
