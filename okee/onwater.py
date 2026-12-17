"""On-the-water page for tournament day: one phone screen with the day's wind by the hour, sun and moon, the first rods,
and a tap-to-log button for each bite. The log stays in the phone's browser storage; "Copy the day" gives text to paste
into My Log, which turns it into a debrief. Nothing is sent anywhere except an optional forecast refresh from Open-Meteo."""
import json
import os
from datetime import date, datetime
from html import escape as h

from . import db, enrich, mine, solunar, units
from .offline import CSS, OUT, _day, _slug

LOG_MARK = "OKEE-DAY-LOG 1"


def _hourly(day, fetcher=enrich.fetch):
    """The forecast hours 6 am to 4 pm for the day, when the forecast reaches it. Modelled."""
    base = ("https://api.open-meteo.com/v1/forecast?latitude=26.95&longitude=-80.8&timezone=America%2FNew_York&forecast_days=16"
            "&wind_speed_unit=mph&temperature_unit=fahrenheit&hourly=wind_speed_10m,wind_direction_10m,wind_gusts_10m,cloud_cover,"
            "precipitation_probability,temperature_2m")
    try:
        d = json.loads(fetcher(base))["hourly"]
    except Exception:
        return None
    out = []
    for i, t in enumerate(d["time"]):
        if t[:10] == day and 6 <= int(t[11:13]) <= 16:
            out.append({"hour": int(t[11:13]), "wind": d["wind_speed_10m"][i], "gust": d["wind_gusts_10m"][i],
                        "from": enrich.compass(d["wind_direction_10m"][i]) if d["wind_direction_10m"][i] is not None else None,
                        "cloud": d["cloud_cover"][i], "rain": d["precipitation_probability"][i], "temp": d["temperature_2m"][i]})
    return out or None


def page(c, hours, saved_at=None):
    saved_at = saved_at or datetime.now()
    d = units.parse_date(c["date"])
    sm = solunar.for_day(d)
    rods = [{"technique": r["technique"], "bait": r["bait"], "color": r.get("color"), "weight": r.get("weight")} for r in (c.get("back_seat") or c["rods"])[:5]]
    rods_note = "Back-seat order from co-angler reports, then the top tournament rods."
    for r in c["rods"][:3]:
        if r["technique"] not in {x["technique"] for x in rods}:
            rods.append({"technique": r["technique"], "bait": r["bait"], "color": r.get("color"), "weight": r.get("weight")})
    for i, r in enumerate(rods):
        r.update(no=i + 1, label=r["technique"])
    mine_rods = [r for r in c.get("my_lineup") or [] if r["technique"] or r["bait"]]
    if mine_rods:                   # the user's own seven setups replace the plan's rods on tournament day
        # The technique stays exactly what the user picked (or empty): the label is for display only and is never logged as one.
        rods = [{"no": r["slot"], "label": r["technique"] or r["bait"], "technique": r["technique"], "bait": r["bait"], "color": r["color"], "weight": r["weight"]} for r in mine_rods]
        rods_note = "Your seven setups. Your own lineup, not a ranking."
    data = {"date": c["date"], "name": c["name"] or "Tournament", "rods": rods, "hours": hours, "mark": LOG_MARK}
    hrs = "".join(f'<tr><td>{(x["hour"] - 1) % 12 + 1}{"a" if x["hour"] < 12 else "p"}</td><td><b>{round(x["wind"])}</b>'
                  f'{f" g{round(x["gust"])}" if x["gust"] else ""}</td><td>{h(x["from"] or "")}</td><td>{x["cloud"]}%</td><td>{x["rain"]}%</td><td>{round(x["temp"])}°</td></tr>'
                  for x in hours) if hours else ""
    per = " · ".join(f'{p["kind"]} {p["from"]}–{p["to"]}' for p in sm["periods"] if p["in_fishing_hours"]) or "none in fishing hours"
    rod_rows = "".join(f'<div class="row"><div class="k">{r["no"]}</div><div class="b"><div class="t">{h(r["label"])}</div>'
                       f'<div class="s">{h(" · ".join(x for x in (r["bait"] if r["technique"] else None, r["color"], r["weight"]) if x))}</div></div></div>' for r in rods)
    css = CSS + """
table.h{width:100%;border-collapse:collapse;font-size:15px}table.h td,table.h th{padding:6px 4px;text-align:left;border-top:1px solid var(--line)}
table.h th{font-size:12px;color:var(--sub);font-weight:600;border-top:0}
.btns{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px}
button{font:inherit;border:0;border-radius:14px;padding:14px 10px;background:var(--card);color:var(--text);font-weight:650;min-height:54px}
button.kept{background:var(--goodbg);color:var(--good)}button.miss{background:var(--needbg);color:var(--need)}
button.ghost{background:transparent;border:1px solid var(--line);font-weight:500;min-height:44px;padding:10px}
select,input{font:inherit;width:100%;padding:12px;border-radius:12px;border:1px solid var(--line);background:var(--card);color:var(--text)}
.big{font-size:34px;font-weight:750}.log .row{align-items:center}.err{color:var(--warn);font-size:14px}
"""
    js = r"""
const D = JSON.parse(document.getElementById("data").textContent), KEY = "okee-day-" + D.date;
let store = null; try { localStorage.setItem("okee-t", "1"); localStorage.removeItem("okee-t"); store = localStorage; } catch (e) {}
let log = store ? JSON.parse(store.getItem(KEY) || "[]") : [];
const $ = s => document.querySelector(s), esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
if (!store) $("#warn").textContent = "This browser will not keep the log if the page is closed. Copy the day before closing it.";
$("#rod").innerHTML = D.rods.map((r, i) => `<option value="${i}">${r.no}. ${esc(r.label)}${r.technique && r.bait ? " · " + esc(r.bait.replace(/\s*\(.*?\)/g, "")) : ""}${r.color ? " · " + esc(r.color) : ""}</option>`).join("") + '<option value="other">Something else</option>';
function save() { if (store) store.setItem(KEY, JSON.stringify(log)); draw(); }
function hm(t) { const d = new Date(t); let h = d.getHours(), m = d.getMinutes(); return `${(h + 11) % 12 + 1}:${String(m).padStart(2, "0")} ${h < 12 ? "am" : "pm"}`; }
function draw() {
  const kept = log.filter(x => x.outcome === "kept").length;
  $("#count").textContent = `${log.length} bite${log.length === 1 ? "" : "s"} · ${kept} kept`;
  $("#list").innerHTML = log.slice().reverse().map((x, j) => `<div class="row"><div class="b"><div class="t">${hm(x.t)} · ${esc({kept: "Kept", short: "Short or released", lost: "Lost", missed: "Missed bite"}[x.outcome])}</div><div class="s">${esc(x.bait)}${x.color ? " · " + esc(x.color) : ""}${x.note ? " · " + esc(x.note) : ""}</div></div><button class="ghost" data-del="${log.length - 1 - j}" aria-label="Remove">✕</button></div>`).join("") || '<div class="row"><div class="b s">No bites logged yet.</div></div>';
}
function add(outcome) {
  const v = $("#rod").value, r = v === "other" ? null : D.rods[+v];
  const clean = s => s.replace(/\s*\(.*?\)/g, "");
  const bait = r ? (r.technique && r.bait ? r.technique + ", " + clean(r.bait) : clean(r.bait || r.label)) : ($("#other").value.trim() || "Not named");
  log.push({t: Date.now(), outcome, bait, technique: r ? r.technique : null, color: r ? r.color : null, note: $("#note").value.trim() || null});
  $("#note").value = ""; save();
}
document.querySelectorAll("[data-out]").forEach(b => b.addEventListener("click", () => add(b.dataset.out)));
$("#rod").addEventListener("change", () => { $("#otherWrap").hidden = $("#rod").value !== "other"; });
$("#list").addEventListener("click", e => { const b = e.target.closest("[data-del]"); if (b && confirm("Remove this bite?")) { log.splice(+b.dataset.del, 1); save(); } });
$("#copy").addEventListener("click", async () => {
  const text = D.mark + "\n" + JSON.stringify({date: D.date, name: D.name, bites: log});
  try { await navigator.clipboard.writeText(text); $("#copied").textContent = "Copied. Paste it under My Log → Paste a day's log."; }
  catch (e) { $("#out").hidden = false; $("#out").value = text; $("#out").select(); $("#copied").textContent = "Select all and copy this text, then paste it under My Log."; }
});
$("#refresh").addEventListener("click", async () => {
  $("#fcErr").textContent = "Checking…";
  try {
    const r = await fetch("https://api.open-meteo.com/v1/forecast?latitude=26.95&longitude=-80.8&timezone=America%2FNew_York&forecast_days=16&wind_speed_unit=mph&temperature_unit=fahrenheit&hourly=wind_speed_10m,wind_direction_10m,wind_gusts_10m,cloud_cover,precipitation_probability,temperature_2m");
    const j = (await r.json()).hourly, C = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"], rows = [];
    j.time.forEach((t, i) => { const hr = +t.slice(11, 13); if (t.slice(0, 10) === D.date && hr >= 6 && hr <= 16) rows.push(`<tr><td>${(hr + 11) % 12 + 1}${hr < 12 ? "a" : "p"}</td><td><b>${Math.round(j.wind_speed_10m[i])}</b> g${Math.round(j.wind_gusts_10m[i])}</td><td>${C[Math.round(j.wind_direction_10m[i] / 45) % 8]}</td><td>${j.cloud_cover[i]}%</td><td>${j.precipitation_probability[i]}%</td><td>${Math.round(j.temperature_2m[i])}°</td></tr>`); });
    if (!rows.length) { $("#fcErr").textContent = "The forecast does not reach this date yet."; return; }
    $("#hrs").innerHTML = rows.join(""); $("#hwrap").hidden = false; $("#fcErr").textContent = "Updated " + hm(Date.now()) + ". Modelled; it reads wind a little low.";
  } catch (e) { $("#fcErr").textContent = "No signal, or the forecast could not be reached. The saved hours stay."; }
});
draw();
"""
    saved = saved_at.strftime("%a, %b ") + f"{saved_at.day} at " + saved_at.strftime("%I:%M %p").lstrip("0")
    body = f"""<div class="eyebrow">{h(_day(c["date"]))} · on the water</div><h1>{h(c["name"] or "Tournament")}</h1>
<p class="sub">Sunrise {h(sm["sunrise"])} · sunset {h(sm["sunset"])} · solunar {h(per)}</p>
<h2>Log a bite</h2><div class="card" style="padding:12px">
<label class="s" for="rod">Bait</label><select id="rod"></select>
<div id="otherWrap" hidden style="margin-top:8px"><input id="other" placeholder="What bait"></div>
<input id="note" placeholder="Note (optional): where, depth, size" style="margin-top:8px">
<div class="btns"><button class="kept" data-out="kept">Kept</button><button data-out="short">Short or released</button>
<button class="miss" data-out="lost">Lost</button><button class="miss" data-out="missed">Missed bite</button></div>
<p class="big" id="count" style="margin:12px 0 0"></p><p class="err" id="warn"></p></div>
<div class="card log" id="list" style="margin-top:10px"></div>
<div class="btns"><button class="ghost" id="copy">Copy the day</button><button class="ghost" id="refresh">Update the wind</button></div>
<p class="note" id="copied"></p><textarea id="out" hidden rows="5" style="width:100%"></textarea>
<h2>Wind by the hour</h2><p class="sub" id="fcErr">{h("From the forecast saved " + saved + ". Modelled.") if hours else "The forecast did not reach this date when the page was saved. Tap Update the wind on the day."}</p>
<div class="card" id="hwrap" style="padding:6px 12px"{"" if hours else " hidden"}><table class="h"><thead><tr><th>Hour</th><th>Wind, mph</th><th>From</th><th>Cloud</th><th>Rain</th><th>Air</th></tr></thead><tbody id="hrs">{hrs}</tbody></table></div>
<h2>Rods</h2><p class="sub">{h(rods_note)}</p><div class="card">{rod_rows}</div>
<p class="note" style="margin-top:30px">The log is kept only in this browser on this phone. Copy the day and paste it under My Log in the app to turn it into a debrief. Sun and moon are calculated; the hourly wind is modelled.</p>"""
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>On the water · {h(c["name"] or "Tournament")} · {h(c["date"])}</title><style>{css}</style></head><body><main>{body}</main>'
            f'<script type="application/json" id="data">{json.dumps(data).replace("</", "<\\/")}</script><script>{js}</script></body></html>')


def write_all(con, today=None, out_dir=None, fetcher=enrich.fetch):
    today = today or date.today()
    out_dir = out_dir or OUT
    os.makedirs(out_dir, exist_ok=True)
    out = []
    for t in db.rows(con, "SELECT * FROM my_tournaments WHERE date>=? ORDER BY date", (today.isoformat(),)):
        c = mine.card(con, dict(t), today)
        path = os.path.join(out_dir, _slug(dict(t)) + "-on-the-water.html")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(page(c, _hourly(c["date"], fetcher)))
        out.append(path)
    return out


# ---------------------------------------------------------------- back in the app

def parse_day_log(text):
    text = (text or "").strip()
    if not text.startswith(LOG_MARK):
        raise ValueError("That is not a day log copied from the on-the-water page.")
    try:
        d = json.loads(text[len(LOG_MARK):].strip())
    except ValueError:
        raise ValueError("The day log is cut off or changed; copy it again.")
    if units.parse_date(d.get("date")) is None or not isinstance(d.get("bites"), list):
        raise ValueError("The day log has no date or no bites.")
    return d


def to_debrief(d):
    """A debrief body from a day log: each bait with its bites and keepers, the best hour, and the timeline as notes."""
    from collections import Counter, OrderedDict
    per = OrderedDict()
    hours = Counter()
    lines = []
    for b in sorted(d["bites"], key=lambda x: x["t"]):
        tm = datetime.fromtimestamp(b["t"] / 1000)
        hours[tm.hour] += 1
        key = (b["bait"], b.get("color"))
        x = per.setdefault(key, {"bait": b["bait"], "technique": b.get("technique"), "color": b.get("color"), "bites": 0, "keepers": 0})
        x["bites"] += 1
        x["keepers"] += b["outcome"] == "kept"
        lines.append(f'{tm.strftime("%I:%M %p").lstrip("0")} {b["outcome"]}: {b["bait"]}' + (f' ({b["note"]})' if b.get("note") else ""))
    best = None
    if hours:
        hr = max(hours, key=lambda k: (hours[k], -k))
        best = f'{(hr - 1) % 12 + 1} to {hr % 12 + 1} {"am" if hr < 11 else "pm"} ({hours[hr]} bites)'
    return {"date": d["date"], "name": d.get("name") or "Tournament", "bites": len(d["bites"]),
            "fish": sum(1 for b in d["bites"] if b["outcome"] == "kept"), "best_time": best,
            "baits": [dict(v, note=None) for v in per.values()], "notes": "Logged on the water:\n" + "\n".join(lines)}
