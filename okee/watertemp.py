"""Lake surface water temperature from Landsat 8 and 9 thermal images, read through Microsoft's Planetary Computer
(free, no account). The same nine open-lake squares as the clarity readings; only pixels the image's own quality band
marks as clear water are used. Landsat reads the skin of the water from space, about every eight days when skies allow.
It is checked against the two USGS outlet gauges that measured water temperature from late 2020 to late 2024, and the
typical difference is shown wherever the value is used. An estimate from space, not a thermometer in the grass."""
import statistics as st
import time
import urllib.parse
from datetime import date, timedelta

from . import db, enrich, satellite, units

COLLECTION = "landsat-c2-l2"
ITEM_PAGE = "https://planetarycomputer.microsoft.com/api/stac/v1/collections/landsat-c2-l2/items/"
CLEAR_WATER = 21952          # Landsat 8/9 collection 2 QA_PIXEL value: water, no cloud, shadow, snow or cirrus flagged
SCALE, OFFSET = 0.00341802, 149.0
MAX_SPREAD = 6.0             # an image is left out when its squares differ by more than this (checked against the USGS gauges)
METHOD = ("Landsat 8/9 collection 2 surface temperature (thermal band) via Microsoft Planetary Computer; clear-water pixels only "
          "(QA_PIXEL 21952); mean over open-lake squares with at least half clear water, images whose squares differ by more than 6 F "
          "left out. Skin temperature from space. Against the USGS outlet gauges (late 2020 to late 2024, 152 days): "
          "typically within 2.3 F, 70% of days within 3 F; hot calm summer days can read several degrees high.")
SCHEMA = """CREATE TABLE IF NOT EXISTS lst_readings (
  item_id TEXT NOT NULL, date TEXT NOT NULL, region TEXT NOT NULL, water_share REAL, temp_f REAL, retrieved_date TEXT,
  PRIMARY KEY(item_id, region));"""


def search(start, end, max_cloud=70, post=satellite._post):
    w, so, e, n = satellite.LAKE_BOX
    d = post(satellite.STAC, {"collections": [COLLECTION], "limit": 100,
                              "intersects": {"type": "Polygon", "coordinates": [[[w, so], [e, so], [e, n], [w, n], [w, so]]]},
                              "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
                              "query": {"eo:cloud_cover": {"lt": max_cloud}, "platform": {"in": ["landsat-8", "landsat-9"]}}})
    passes = {}
    for f in d.get("features", []):
        passes.setdefault(f["properties"]["datetime"][:10], []).append({"id": f["id"], "cloud": f["properties"].get("eo:cloud_cover")})
    return sorted(({"date": k, "tiles": v} for k, v in passes.items()), key=lambda p: p["date"])


def read_image(item_id, post=satellite._post):
    expr = f"where(qa_pixel=={CLEAR_WATER},1,0);where(qa_pixel=={CLEAR_WATER},lwir11,0)"
    q = urllib.parse.urlencode({"collection": COLLECTION, "item": item_id, "expression": expr, "asset_as_band": "true"})
    d = post(satellite.STATS + "?" + q, {"type": "FeatureCollection", "features": satellite.regions()})
    out = []
    for f in d.get("features", []):
        s = list(f["properties"]["statistics"].values())
        share = s[0]["mean"]
        if share is None:
            continue
        r = {"region": f["properties"]["name"], "water_share": round(share, 2), "temp_f": None}
        if share >= satellite.MIN_WATER and s[1]["mean"] is not None:
            k = s[1]["mean"] / share * SCALE + OFFSET
            r["temp_f"] = round((k - 273.15) * 9 / 5 + 32, 1)
        out.append(r)
    return out


def read_pass(ps, post=satellite._post):
    """Each square from the tile where it has the most clear water. None when no tile could be read at all (retried later)."""
    best, failed = {}, 0
    for t in ps["tiles"]:
        try:
            rows = read_image(t["id"], post)
        except ConnectionError:
            failed += 1
            continue
        for r in rows:
            if r["region"] not in best or r["water_share"] > best[r["region"]][1]["water_share"]:
                best[r["region"]] = (t, r)
    return None if failed == len(ps["tiles"]) else list(best.values())


def store(con, date_, pairs, today):
    con.executescript(SCHEMA)
    for t, r in pairs:
        con.execute("INSERT OR REPLACE INTO lst_readings(item_id, date, region, water_share, temp_f, retrieved_date) VALUES (?,?,?,?,?,?)",
                    (t["id"], date_, r["region"], r["water_share"], r["temp_f"], today.isoformat()))
    con.commit()


def lake_value(rows):
    ok = [r for r in rows if r.get("temp_f") is not None and r["water_share"] >= satellite.MIN_WATER]
    if len(ok) < 3 or max(r["temp_f"] for r in ok) - min(r["temp_f"] for r in ok) > MAX_SPREAD:
        return None                     # squares disagreeing by more than 6 F is usually thin cloud the quality band missed
    w = sum(r["water_share"] for r in ok)
    return {"temp_f": round(sum(r["temp_f"] * r["water_share"] for r in ok) / w, 1), "squares": len(ok)}


def history(con, start, end, today=None, post=satellite._post, pause=0.2, log=None, workers=4):
    """Read every Landsat pass over the lake between two dates that is not stored yet."""
    today = today or date.today()
    con.executescript(SCHEMA)
    have = {r[0] for r in con.execute("SELECT DISTINCT date FROM lst_readings")}
    n = 0
    s = start
    while s <= end:
        e = min(end, s + timedelta(days=180))
        try:
            passes = search(s.isoformat(), e.isoformat(), post=post)
        except ConnectionError:
            passes = []
        todo = [ps for ps in passes if ps["date"] not in have]
        if workers > 1 and len(todo) > 1:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(workers) as ex:
                got = list(ex.map(lambda ps: read_pass(ps, post), todo))
        else:
            got = [read_pass(ps, post) for ps in todo]
        for ps, pairs in zip(todo, got):
            if pairs is None:
                if log:
                    log(f"{ps['date']}: could not be read; will try again next time")
                continue
            if not pairs:
                pairs = [({"id": ps["tiles"][0]["id"]}, {"region": "none", "water_share": 0, "temp_f": None})]
            store(con, ps["date"], pairs, today)
            n += 1
            if log:
                v = lake_value([r for _, r in pairs])
                log(f"{ps['date']}: " + (f"{v['temp_f']} F over {v['squares']} squares" if v else "no clear water"))
        s = e + timedelta(days=1)
        time.sleep(pause)
    return n


def lake_series(con):
    """One lake-wide temperature per image date."""
    con.executescript(SCHEMA)
    by = {}
    for r in db.rows(con, "SELECT date, region, water_share, temp_f FROM lst_readings WHERE region != 'none'"):
        by.setdefault(r["date"], []).append(r)
    out = {}
    for d, rs in by.items():
        v = lake_value(rs)
        if v:
            out[d] = v
    return out


def check(con, fetcher=enrich.fetch):
    """Landsat lake temperature against the USGS outlet gauges on the same day (late 2020 to late 2024)."""
    series = lake_series(con)
    if not series:
        return None
    lo, hi = min(series), max(series)
    gauges = {}
    for site in enrich.WATER_TEMP_GAUGES:
        try:
            vals, _ = enrich.usgs_daily(site, "00010", lo, hi, fetcher)
        except ConnectionError:
            continue
        for d, c in vals.items():
            gauges.setdefault(d, []).append(c * 9 / 5 + 32)
    pairs = [(v["temp_f"], st.fmean(gauges[d])) for d, v in series.items() if d in gauges]
    if len(pairs) < 10:
        return {"pairs": len(pairs)}
    diff = [a - b for a, b in pairs]
    return {"pairs": len(pairs), "bias_f": round(st.fmean(diff), 1), "typical_f": round(st.fmean(abs(x) for x in diff), 1),
            "rmse_f": round((st.fmean(x * x for x in diff)) ** 0.5, 1),
            "within_3f": round(sum(1 for x in diff if abs(x) <= 3) / len(diff), 2)}


def enrich_events(con, today=None, max_days=8):
    """For each tournament: the nearest lake-wide image in the eight days up to its first day, as an estimate."""
    today = today or date.today()
    series = lake_series(con)
    c = con.execute("SELECT value_text FROM condition_observations WHERE event_id='_check' AND variable='lst_check'").fetchone()
    n = 0
    for eid, s, e in enrich.dated_events(con):
        best = None
        for k in range(0, max_days + 1):
            v = series.get((s - timedelta(days=k)).isoformat())
            if v:
                best = (k, v)
                break
        if not best:
            continue
        k, v = best
        enrich.put(con, eid, "sat_water_temp_f", "estimated", value=round(v["temp_f"]), unit="F",
                   method=f"{METHOD} Image {k} days before the first day, {v['squares']} squares.", url=ITEM_PAGE)
        n += 1
    con.commit()
    return {"events": n}


def current(con, day=None):
    """The latest lake-wide image, and what the same weeks of the calendar read in past years."""
    series = lake_series(con)
    if not series:
        return None
    last = max(series)
    day = day or date.today()
    same = []
    for d, v in series.items():
        dd = units.parse_date(d)
        try:
            c = day.replace(year=dd.year)
        except ValueError:
            c = day.replace(year=dd.year, day=28)
        if abs((dd - c).days) <= 10 and dd.year < day.year:
            same.append(v["temp_f"])
    regions = db.rows(con, "SELECT region, temp_f, water_share FROM lst_readings WHERE date=? AND temp_f IS NOT NULL ORDER BY region", (last,))
    return {"date": last, "temp_f": series[last]["temp_f"], "squares": series[last]["squares"], "regions": regions,
            "same_weeks": {"images": len(same), "median_f": round(st.median(same), 1), "low_f": round(min(same), 1), "high_f": round(max(same), 1)}
            if len(same) >= 3 else None,
            "method": METHOD}


def refresh_current(con, today=None, post=satellite._post):
    today = today or date.today()
    con.executescript(SCHEMA)
    if con.execute("SELECT 1 FROM lst_readings WHERE retrieved_date=? LIMIT 1", (today.isoformat(),)).fetchone():
        return 0
    return history(con, today - timedelta(days=20), today, today, post)
