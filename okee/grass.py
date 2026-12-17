"""Where green vegetation on the water is spreading or dying back, from Sentinel-2 images.

For each named area on the map (positions from OpenStreetMap), a square about 2.6 km across is cut to the lake's outline,
so the shore and farmland are left out. In each clear image the share of that water area that is green (NDVI above 0.3:
emergent grass, lily pads, floating hyacinth or lettuce mats, thick topped-out hydrilla) is counted. A drop can mean
spraying, a storm, cold or high water drowning grass; a rise can mean new growth or mats blowing in. The image does not
say which. 10 m pixels: enough for mats and grass lines, not single clumps. Estimated from space; never a field report."""
import json
import math
import os
import statistics as st
import urllib.parse
from datetime import date, timedelta

from . import satellite

HALF = 0.012
GREEN = 0.3
MIN_SEEN = 0.5                # share of the area that must be cloud-free in an image
CHANGE = 0.15                 # a change of 15 points of green share is flagged
PLACES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "places.json")
SCHEMA = """CREATE TABLE IF NOT EXISTS grass_readings (
  item_id TEXT NOT NULL, date TEXT NOT NULL, area TEXT NOT NULL, seen_share REAL, green_share REAL, ndvi REAL,
  tile_cloud_pct REAL, retrieved_date TEXT, PRIMARY KEY(item_id, area));"""
METHOD = ("Sentinel-2 L2A via Microsoft Planetary Computer. Share of the lake part of a square around each mapped area "
          "with NDVI above 0.3, cloud and cloud shadow left out. Estimated from space.")


def _clip(poly, xmin, ymin, xmax, ymax):
    """Sutherland-Hodgman: the part of a polygon inside a box."""
    def cut(pts, inside, cross):
        out = []
        for i, p in enumerate(pts):
            q = pts[i - 1]
            if inside(p):
                if not inside(q):
                    out.append(cross(q, p))
                out.append(p)
            elif inside(q):
                out.append(cross(q, p))
        return out

    def at_x(x):
        return lambda a, b: (x, a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0]))

    def at_y(y):
        return lambda a, b: (a[0] + (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]), y)
    pts = [tuple(p) for p in poly]
    for inside, cross in ((lambda p: p[0] >= xmin, at_x(xmin)), (lambda p: p[0] <= xmax, at_x(xmax)),
                          (lambda p: p[1] >= ymin, at_y(ymin)), (lambda p: p[1] <= ymax, at_y(ymax))):
        if not pts:
            break
        pts = cut(pts, inside, cross)
    return pts


def areas():
    """Mapped fishing areas and ramps, each as the lake part of a square around it."""
    with open(satellite.LAKE, encoding="utf-8") as f:
        ring = json.load(f)["rings"][0]
    with open(PLACES, encoding="utf-8") as f:
        places = json.load(f)["places"]
    out = []
    for p in places:
        if p["kind"] not in ("area", "ramp"):
            continue
        k = math.cos(math.radians(p["lat"]))
        pts = _clip(ring, p["lon"] - HALF / k, p["lat"] - HALF, p["lon"] + HALF / k, p["lat"] + HALF)
        if len(pts) < 3:
            continue
        a = abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))) / 2
        if a < (HALF * HALF / k) * 0.5:          # under an eighth of the square is lake: too little to read
            continue
        out.append({"name": p["name"], "lat": p["lat"], "lon": p["lon"], "coords": [list(q) for q in pts + pts[:1]],
                    "source": p.get("source")})
    return out


def features():
    return [{"type": "Feature", "properties": {"name": a["name"]}, "geometry": {"type": "Polygon", "coordinates": [a["coords"]]}}
            for a in areas()]


def read_image(item, post=satellite._post):
    off = 1000 if item["baseline"] >= "04.00" else 0
    ok = "((SCL>=4)&(SCL<=7))"
    nd = f"((B08-B04)/(B08+B04-{2 * off}))"
    expr = f"where({ok},1,0);where({ok}&({nd}>{GREEN}),1,0);where({ok},{nd},0)"
    q = urllib.parse.urlencode({"collection": "sentinel-2-l2a", "item": item["id"], "expression": expr, "asset_as_band": "true"})
    d = post(satellite.STATS + "?" + q, {"type": "FeatureCollection", "features": features()})
    out = []
    for f in d.get("features", []):
        s = list(f["properties"]["statistics"].values())
        seen = s[0]["mean"]
        if seen is None:
            continue
        r = {"area": f["properties"]["name"], "seen_share": round(seen, 2)}
        if seen >= MIN_SEEN and s[1]["mean"] is not None and s[2]["mean"] is not None:
            r["green_share"] = round(s[1]["mean"] / seen, 3)
            r["ndvi"] = round(s[2]["mean"] / seen, 3)
        out.append(r)
    return out


def read_pass(ps, post=satellite._post):
    best, failed = {}, 0
    for t in ps["tiles"]:
        try:
            rows = read_image(t, post)
        except ConnectionError:
            failed += 1
            continue
        for r in rows:
            if r["area"] not in best or r["seen_share"] > best[r["area"]][1]["seen_share"]:
                best[r["area"]] = (t, r)
    return None if failed == len(ps["tiles"]) else list(best.values())


def store(con, pairs, today):
    con.executescript(SCHEMA)
    for t, r in pairs:
        con.execute("INSERT OR REPLACE INTO grass_readings VALUES (?,?,?,?,?,?,?,?)",
                    (t["id"], t["date"], r["area"], r["seen_share"], r.get("green_share"), r.get("ndvi"), t["cloud"], today.isoformat()))
    con.commit()


def history(con, start=date(2017, 1, 1), today=None, post=satellite._post, per_month=2, workers=4, log=print):
    """The clearest one or two passes each month since 2017. Passes already read are skipped."""
    today = today or date.today()
    con.execute("PRAGMA busy_timeout=120000")         # wait for other writers instead of failing
    con.executescript(SCHEMA)
    have = {r[0] for r in con.execute("SELECT DISTINCT date FROM grass_readings")}
    todo, m = [], date(start.year, start.month, 1)
    while m <= today:
        nxt = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
        if not any(m.isoformat() <= d < nxt.isoformat() for d in have):
            try:
                passes = satellite.search(m.isoformat(), min(nxt - timedelta(days=1), today).isoformat(), max_cloud=30, post=post)
            except ConnectionError:
                passes = []
            todo += passes[:per_month]
        m = nxt
    if log:
        log(f"{len(todo)} passes to read")
    from concurrent.futures import ThreadPoolExecutor
    def safe(ps):
        try:
            return read_pass(ps, post)
        except Exception:                      # an odd image never stops the run; it is retried next time
            return None
    with ThreadPoolExecutor(workers) as ex:
        for ps, pairs in zip(todo, ex.map(safe, todo)):
            if pairs is None:
                continue
            store(con, pairs, today)
            if log:
                n = sum(1 for _, r in pairs if r.get("green_share") is not None)
                log(f"{ps['date']}: {n} areas read")
    return len(todo)


def refresh_current(con, today=None, post=satellite._post, days=20):
    """The latest clear pass, once a day at most."""
    today = today or date.today()
    con.executescript(SCHEMA)
    if con.execute("SELECT 1 FROM grass_readings WHERE retrieved_date=? LIMIT 1", (today.isoformat(),)).fetchone():
        return 0
    passes = sorted(satellite.search((today - timedelta(days=days)).isoformat(), today.isoformat(), max_cloud=40, post=post),
                    key=lambda p: p["date"], reverse=True)
    have = {r[0] for r in con.execute("SELECT DISTINCT date FROM grass_readings")}
    for ps in passes[:2]:
        if ps["date"] in have:
            continue
        pairs = read_pass(ps, post)
        if pairs:
            store(con, pairs, today)
    return len(passes[:2])


def series(con):
    con.executescript(SCHEMA)
    out = {}
    for d, a, g, n in con.execute("SELECT date, area, green_share, ndvi FROM grass_readings WHERE green_share IS NOT NULL ORDER BY date"):
        out.setdefault(a, []).append({"date": d, "green": g, "ndvi": n})
    return out


def report(con, day=None):
    """Per area: the latest reading, the one before, what is usual for the time of year, and any flagged change."""
    day = day or date.today()
    out = []
    for a, xs in series(con).items():
        past = [x for x in xs if x["date"] <= day.isoformat()]
        if not past:
            continue
        last = past[-1]
        ld = date.fromisoformat(last["date"])
        prev = next((x for x in reversed(past[:-1]) if (ld - date.fromisoformat(x["date"])).days >= 20), None)
        same = [x["green"] for x in xs if abs(((date.fromisoformat(x["date"]).timetuple().tm_yday - ld.timetuple().tm_yday) + 182) % 365 - 182) <= 30
                and date.fromisoformat(x["date"]).year != ld.year]
        usual = round(st.median(same), 3) if len(same) >= 3 else None
        flags = []
        if prev and last["green"] - prev["green"] >= CHANGE:
            flags.append("Greener than on " + prev["date"])
        if prev and prev["green"] - last["green"] >= CHANGE:
            flags.append("Less green than on " + prev["date"])
        if usual is not None and last["green"] - usual >= CHANGE:
            flags.append("Greener than usual for the time of year")
        if usual is not None and usual - last["green"] >= CHANGE:
            flags.append("Less green than usual for the time of year")
        out.append({"area": a, "latest": last, "previous": prev, "usual_green": usual,
                    "same_time_readings": len(same), "flags": flags, "age_days": (day - ld).days,
                    "trend": [x for x in xs if (ld - date.fromisoformat(x["date"])).days <= 400]})
    out.sort(key=lambda r: (-len(r["flags"]), r["area"]))
    return {"areas": out, "method": METHOD, "change": CHANGE,
            "basis": __doc__.split("\n\n")[1].replace("\n", " ") if "\n\n" in __doc__ else __doc__}
