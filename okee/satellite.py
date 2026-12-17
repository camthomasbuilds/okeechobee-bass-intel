"""Water clarity and algae from Sentinel-2 satellite images, read through Microsoft's Planetary Computer (free, no account).

Nine squares of open lake (the middle, and one toward each shore) are read from an image: only pixels the image's own
scene classification calls water are used, so cloud, cloud shadow and land are left out. Two numbers come back:
  - turbidity, estimated from red reflectance with the Dogliotti et al. (2015) single-band formula (FNU; higher is muddier);
  - an algae index, the normalised difference chlorophyll index of Mishra and Mishra (2012) (higher is greener).
Both are estimates from space, labelled that way wherever they are shown. Neither is a water sample."""
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

from . import db, edge, enrich, units

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
STATS = "https://planetarycomputer.microsoft.com/api/data/v1/item/statistics"
ITEM_PAGE = "https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-2-l2a/items/"
HALF = 0.012                 # half the side of each square, in degrees (about 1.3 km)
MIN_WATER = 0.5              # share of a square that must be clear water (half keeps cloud-edge haze out)
DOGLIOTTI_A, DOGLIOTTI_C = 228.1, 0.1641
METHOD = ("Sentinel-2 L2A surface reflectance via Microsoft Planetary Computer; water pixels only (scene class 6); "
          "turbidity from red reflectance (Dogliotti et al. 2015), algae index NDCI (Mishra and Mishra 2012). Estimated from space.")
SCHEMA = """CREATE TABLE IF NOT EXISTS sat_readings (
  item_id TEXT NOT NULL, date TEXT NOT NULL, region TEXT NOT NULL, water_share REAL, red_refl REAL, ndci REAL, fnu REAL,
  tile_cloud_pct REAL, retrieved_date TEXT, PRIMARY KEY(item_id, region));"""


def _post(url, body, tries=3):
    data = json.dumps(body).encode()
    for a in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": enrich.USER_AGENT, "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode())
        except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
            if a == tries - 1:
                raise ConnectionError(str(err))
            time.sleep(2 * (a + 1))


LAKE = __import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__file__)), "ui", "lake.json")
ZONES = [("North", 0), ("North-east", 45), ("East", 90), ("South-east", 135), ("South", 180), ("South-west", 225), ("West", 270), ("North-west", 315)]
REACH = 0.6                  # how far out from the middle toward the shore each zone's square sits


def _shore_distance(bearing):
    """Distance in degrees of latitude from the lake's middle to its outline (OpenStreetMap) along a bearing."""
    with open(LAKE, encoding="utf-8") as f:
        ring = json.load(f)["rings"][0]
    k = math.cos(math.radians(edge.LAKE_CENTRE[0]))
    dx, dy = math.sin(math.radians(bearing)), math.cos(math.radians(bearing))
    best = None
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        ax, ay = (x1 - edge.LAKE_CENTRE[1]) * k, y1 - edge.LAKE_CENTRE[0]
        bx, by = (x2 - edge.LAKE_CENTRE[1]) * k, y2 - edge.LAKE_CENTRE[0]
        ex, ey = bx - ax, by - ay
        den = dx * ey - dy * ex
        if abs(den) < 1e-12:
            continue
        t = (ax * ey - ay * ex) / den
        u = (ax * dy - ay * dx) / den
        if t > 0 and 0 <= u <= 1 and (best is None or t < best):
            best = t
    return best


def zones():
    """Nine squares of open lake: the middle, and one in each of eight directions, 60% of the way from the middle to the shore.
    Placed by geometry on the lake outline, not at any fishing spot."""
    k = math.cos(math.radians(edge.LAKE_CENTRE[0]))
    out = [("Middle of the lake", edge.LAKE_CENTRE[0], edge.LAKE_CENTRE[1], None)]
    for name, b in ZONES:
        d = _shore_distance(b) * REACH
        out.append((name + " lake", edge.LAKE_CENTRE[0] + d * math.cos(math.radians(b)), edge.LAKE_CENTRE[1] + d * math.sin(math.radians(b)) / k, b))
    return out


def regions():
    return [{"type": "Feature", "properties": {"name": n},
             "geometry": {"type": "Polygon", "coordinates": [[[lon - HALF, lat - HALF], [lon + HALF, lat - HALF], [lon + HALF, lat + HALF],
                                                               [lon - HALF, lat + HALF], [lon - HALF, lat - HALF]]]}} for n, lat, lon, _ in zones()]


def zone_of(bearing):
    """The zone on the same side of the lake as a bearing from the middle."""
    return min(ZONES, key=lambda z: abs((z[1] - bearing + 180) % 360 - 180))[0] + " lake"


LAKE_BOX = [-81.13, 26.68, -80.60, 27.22]      # a box around the lake, for finding images that cover any of it


def search(start, end, max_cloud=80, post=_post):
    """Image passes over the lake between two dates, least cloudy first. One pass can be split over several tiles."""
    w, so, e, n = LAKE_BOX
    d = post(STAC, {"collections": ["sentinel-2-l2a"],
                    "intersects": {"type": "Polygon", "coordinates": [[[w, so], [e, so], [e, n], [w, n], [w, so]]]},
                    "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z", "limit": 50,
                    "query": {"eo:cloud_cover": {"lt": max_cloud}}})
    tiles = [{"id": f["id"], "date": f["properties"]["datetime"][:10], "cloud": f["properties"].get("eo:cloud_cover"),
              "baseline": f["properties"].get("s2:processing_baseline") or "00.00"} for f in d.get("features", [])]
    passes = {}
    for t in tiles:
        passes.setdefault(t["date"], []).append(t)
    out = [{"date": k, "tiles": v, "cloud": sum(t["cloud"] or 0 for t in v) / len(v)} for k, v in passes.items()]
    return sorted(out, key=lambda x: (x["cloud"], x["date"]))


def read_image(item, post=_post):
    """Per-region readings from one image. From processing baseline 04.00 the bands carry a +1000 offset, removed here."""
    off = 1000 if item["baseline"] >= "04.00" else 0
    expr = f"(SCL==6)*1;where(SCL==6,B04,0);where(SCL==6,(B05-B04)/(B05+B04-{2 * off}),0)"
    q = urllib.parse.urlencode({"collection": "sentinel-2-l2a", "item": item["id"], "expression": expr, "asset_as_band": "true"})
    d = post(STATS + "?" + q, {"type": "FeatureCollection", "features": regions()})
    out = []
    for f in d.get("features", []):
        st = list(f["properties"]["statistics"].values())
        share = st[0]["mean"]
        if share is None:                       # the square is outside this tile
            continue
        if share < MIN_WATER or st[1]["mean"] is None or st[2]["mean"] is None:
            out.append({"region": f["properties"]["name"], "water_share": round(share, 2)})
            continue
        red = (st[1]["mean"] / share - off) / 10000
        ndci = st[2]["mean"] / share
        fnu = DOGLIOTTI_A * red / (1 - red / DOGLIOTTI_C) if 0 < red < DOGLIOTTI_C else None
        out.append({"region": f["properties"]["name"], "water_share": round(share, 2), "red_refl": round(red, 4),
                    "ndci": round(ndci, 3), "fnu": None if fnu is None else round(fnu, 1)})
    return out


def read_pass(ps, post=_post):
    """All tiles of one pass; each square keeps the tile where it has the most clear water."""
    best = {}
    for t in ps["tiles"]:
        try:
            rows = read_image(t, post)
        except ConnectionError:
            continue
        for r in rows:
            if r["region"] not in best or r["water_share"] > best[r["region"]][1]["water_share"]:
                best[r["region"]] = (t, r)
    return list(best.values())


def store(con, item, readings, today):
    con.executescript(SCHEMA)
    for r in readings:
        con.execute("INSERT OR REPLACE INTO sat_readings(item_id, date, region, water_share, red_refl, ndci, fnu, tile_cloud_pct, retrieved_date)"
                    " VALUES (?,?,?,?,?,?,?,?,?)", (item["id"], item["date"], r["region"], r["water_share"], r.get("red_refl"), r.get("ndci"),
                                                   r.get("fnu"), item["cloud"], today.isoformat()))
    con.commit()


def _have(con, item_id):
    con.executescript(SCHEMA)
    return con.execute("SELECT 1 FROM sat_readings WHERE item_id=? LIMIT 1", (item_id,)).fetchone() is not None


def refresh_current(con, today=None, post=_post, days=12, images=3):
    """The latest few usable images. Once a day at most."""
    today = today or date.today()
    con.executescript(SCHEMA)
    if con.execute("SELECT 1 FROM sat_readings WHERE retrieved_date=? AND date>=? LIMIT 1",
                   (today.isoformat(), (today - timedelta(days=days)).isoformat())).fetchone():
        return 0
    passes = sorted(search((today - timedelta(days=days)).isoformat(), today.isoformat(), post=post), key=lambda x: x["date"], reverse=True)
    n = 0
    for ps in passes[:images]:
        if all(_have(con, t["id"]) for t in ps["tiles"]):
            continue
        _store_pass(con, read_pass(ps, post), today)
        n += 1
    return n


def _store_pass(con, pairs, today):
    for t, r in pairs:
        store(con, t, [r], today)


def lake_value(rows):
    """One number for the lake from one image: the water-weighted mean over squares with enough clear water."""
    ok = [r for r in rows if r.get("fnu") is not None and r["water_share"] >= MIN_WATER]
    if len(ok) < 3:
        return None
    w = sum(r["water_share"] for r in ok)
    return {"fnu": round(sum(r["fnu"] * r["water_share"] for r in ok) / w, 1),
            "ndci": round(sum(r["ndci"] * r["water_share"] for r in ok) / w, 3), "squares": len(ok)}


def enrich_events(con, today=None, post=_post, pause=0.3, log=None):
    """For each past tournament since 2016: the clearest image in the week up to its first day, stored per square, and one
    lake-wide value per tournament as a condition (estimated)."""
    today = today or date.today()
    con.executescript(SCHEMA)
    done = skipped = 0
    for eid, s, e in enrich.dated_events(con):
        if s < date(2016, 11, 1) or s > today:
            continue
        if con.execute("SELECT 1 FROM condition_observations WHERE event_id=? AND variable='sat_turbidity_fnu'", (eid,)).fetchone():
            continue
        try:
            items = search((s - timedelta(days=7)).isoformat(), s.isoformat(), max_cloud=60, post=post)
        except ConnectionError:
            skipped += 1
            continue
        best = None
        for ps in items[:3]:
            pairs = read_pass(ps, post)
            _store_pass(con, pairs, today)
            v = lake_value([r for _, r in pairs])
            if v and (best is None or v["squares"] > best[1]["squares"]):
                best = (ps, v, pairs)
            if v and v["squares"] >= 8:
                break
            time.sleep(pause)
        if not best:
            skipped += 1
            continue
        ps, v, pairs = best
        how = f"{METHOD} Image of {ps['date']} ({(s - units.parse_date(ps['date'])).days} days before), {v['squares']} squares of clear water."
        url = ITEM_PAGE + pairs[0][0]["id"]
        enrich.put(con, eid, "sat_turbidity_fnu", "estimated", value=v["fnu"], unit="FNU", method=how, url=url)
        enrich.put(con, eid, "sat_algae_ndci", "estimated", value=v["ndci"], unit="NDCI", method=how, url=url)
        con.commit()
        done += 1
        if log:
            log(f"{eid}: {ps['date']} turbidity {v['fnu']} FNU, algae index {v['ndci']} ({v['squares']} squares)")
        time.sleep(pause)
    return {"events": done, "without_clear_image": skipped}


def current(con, day=None):
    """The latest reading for each square, set against that square's own past readings."""
    con.executescript(SCHEMA)
    rows = db.rows(con, "SELECT date, region, max(water_share) water_share, fnu, ndci FROM sat_readings WHERE fnu IS NOT NULL"
                        " GROUP BY date, region ORDER BY date")
    if not rows:
        return None
    by = {}
    for r in rows:
        by.setdefault(r["region"], []).append(r)
    out = []
    for name, rs in by.items():
        last = rs[-1]
        past = [x for x in rs if x["date"] < last["date"]]
        rank = lambda key: None if len(past) < 8 else round(sum(1 for x in past if x[key] < last[key]) / len(past) * 100)
        out.append({"region": name, "date": last["date"], "fnu": last["fnu"], "ndci": last["ndci"], "water_share": last["water_share"],
                    "past_images": len(past), "fnu_pct": rank("fnu"), "ndci_pct": rank("ndci"),
                    "clarity": _label(last["fnu"], rank("fnu"), "fnu"), "algae": _label(last["ndci"], rank("ndci"), "ndci")})
    newest = max(r["date"] for r in out)
    out.sort(key=lambda r: (r["date"] != newest, r["region"]))
    return {"newest": newest, "regions": out, "method": METHOD,
            "note": "A square counts only when at least half of it is clear water in the image. "
                    "'Usual' compares with the same square's own past images (eight or more needed). Estimates from space, not water samples."}


def _label(v, pct, key):
    if pct is None:
        return None
    if key == "fnu":
        return "clearer than usual" if pct <= 25 else "muddier than usual" if pct >= 75 else "about usual"
    return "less algae than usual" if pct <= 25 else "more algae than usual" if pct >= 75 else "about usual"
