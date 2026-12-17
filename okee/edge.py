"""Things that sharpen a plan beyond the ten-year record: the user's own tournament debriefs, what has won lately,
water moving through the lake's structures, plant-control notices, which shores the wind blows onto, and what it takes
to cash. Each part says what it is built from; none of it invents a value that is not on record."""
import json
import math
import os
import re
from datetime import date, timedelta

from . import analysis, db, enrich, recommend, timing, units

# ---------------------------------------------------------------- debriefs (personal evidence)

def debriefs(con):
    out = db.rows(con, "SELECT * FROM my_debriefs ORDER BY date DESC, id DESC")
    baits = db.rows(con, "SELECT * FROM my_debrief_baits ORDER BY id")
    for d in out:
        d["baits"] = [b for b in baits if b["debrief_id"] == d["id"]]
    return out


def _int(v):
    try:
        return int(float(v)) if v not in (None, "") else None
    except (TypeError, ValueError):
        raise ValueError(f"'{v}' is not a whole number")


def _num(v):
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        raise ValueError(f"'{v}' is not a number")


def save_debrief(con, body):
    """Save one debrief (new, or an update when body has an id). Each bait also becomes a personal log entry,
    labelled as a debrief, so it counts toward later plans the same way the user's own log does."""
    from . import mine
    if units.parse_date(body.get("date")) is None:
        raise ValueError("Date is required (YYYY-MM-DD)")
    name = str(body.get("name") or "").strip()
    if not name:
        raise ValueError("Name the tournament")
    style = body.get("boater_style") or None
    if style and style not in mine.STYLES:
        raise ValueError("Unknown boater style")
    baits = [b for b in (body.get("baits") or []) if str(b.get("bait") or "").strip()]
    rec = {"tournament_id": _int(body.get("tournament_id")), "date": body["date"], "name": name, "boater_style": style,
           "boater_did": (body.get("boater_did") or "").strip() or None, "place": _int(body.get("place")),
           "field_size": _int(body.get("field_size")), "fish": _int(body.get("fish")), "weight_lb": _num(body.get("weight_lb")),
           "bites": _int(body.get("bites")), "best_time": (body.get("best_time") or "").strip() or None,
           "areas": (body.get("areas") or "").strip() or None, "conditions": (body.get("conditions") or "").strip() or None,
           "change_next": (body.get("change_next") or "").strip() or None, "notes": (body.get("notes") or "").strip() or None}
    now = db.now_iso()
    if body.get("id"):
        did = int(body["id"])
        con.execute("UPDATE my_debriefs SET " + ", ".join(f"{k}=?" for k in rec) + ", updated_at=? WHERE id=?", (*rec.values(), now, did))
        con.execute("DELETE FROM my_debrief_baits WHERE debrief_id=?", (did,))
    else:
        did = con.execute("INSERT INTO my_debriefs(" + ", ".join(rec) + ", created_at, updated_at) VALUES (" + ",".join("?" * (len(rec) + 2)) + ")",
                          (*rec.values(), now, now)).lastrowid
    for b in baits:
        tech = b.get("technique") or recommend.technique_of(b["bait"])
        con.execute("INSERT INTO my_debrief_baits(debrief_id, bait, color, technique, bites, keepers, note) VALUES (?,?,?,?,?,?,?)",
                    (did, b["bait"].strip(), (b.get("color") or "").strip() or None, tech, _int(b.get("bites")), _int(b.get("keepers")),
                     (b.get("note") or "").strip() or None))
    _sync_logs(con, did)
    con.commit()
    return did


def delete_debrief(con, did):
    con.execute("DELETE FROM my_debrief_baits WHERE debrief_id=?", (did,))
    con.execute("DELETE FROM my_debriefs WHERE id=?", (did,))
    con.execute("DELETE FROM personal_logs WHERE row_hash LIKE ?", (f"debrief|{did}|%",))
    con.commit()


def _sync_logs(con, did):
    d = next(x for x in debriefs(con) if x["id"] == did)
    con.execute("DELETE FROM personal_logs WHERE row_hash LIKE ?", (f"debrief|{did}|%",))
    area = "Okeechobee" + (f" {d['areas']}" if d["areas"] else "")
    for i, b in enumerate(d["baits"]):
        if b["bites"] == 0:
            outcome = "No bites in the tournament"
        else:
            parts = [f"{b['bites']} bites" if b["bites"] is not None else None, f"{b['keepers']} keepers" if b["keepers"] is not None else None]
            outcome = "Tournament: " + (", ".join(p for p in parts if p) or "caught fish (count not entered)")
        con.execute("INSERT INTO personal_logs(date, lake_area, is_okeechobee, bait, color, weight_oz, presentation, outcome, conditions, evidence, row_hash)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (d["date"], area, 1, b["bait"], b["color"], None, b["technique"], outcome, d["conditions"],
                     f"Tournament debrief: {d['name']}", f"debrief|{did}|{i}"))


def own_days(con, style=None):
    """The user's debriefs for the plan: what got bit, with the same boater style first."""
    ds = debriefs(con)
    tally = {}
    for d in ds:
        for b in d["baits"]:
            t = tally.setdefault(b["technique"] or b["bait"], {"technique": b["technique"] or b["bait"], "tournaments": 0, "bites": 0,
                                                              "keepers": 0, "same_boater": 0, "blank": 0})
            t["tournaments"] += 1
            t["bites"] += b["bites"] or 0
            t["keepers"] += b["keepers"] or 0
            t["blank"] += 1 if b["bites"] == 0 else 0
            t["same_boater"] += 1 if style and d["boater_style"] == style else 0
    order = sorted(tally.values(), key=lambda t: (-t["same_boater"], -t["keepers"], -t["bites"], t["technique"]))
    return {"debriefs": ds, "baits": order, "same_boater": sum(1 for d in ds if style and d["boater_style"] == style),
            "basis": "Your own tournament debriefs. Personal evidence: kept apart from tournament reports and labelled wherever used."}


# ---------------------------------------------------------------- what has won lately

def recent(con, day, today=None):
    """Tournaments in the weeks before a date: what won, with what, and how the weights compare with the same time of
    year. The window widens from 30 to 60 days until at least three tournaments with a result are in it."""
    today = today or date.today()
    target = units.parse_date(day) if isinstance(day, str) else day
    end = min(target, today) if target else today
    events = [e for e in analysis.load_events(con) if e["evidence_class"] == "tournament" and e["start_date"]
              and e["occurrence_status"] not in ("canceled", "postponed", "scheduled")]
    for days in (30, 45, 60):
        start = end - timedelta(days=days)
        inside = [e for e in events if start.isoformat() < e["start_date"] <= end.isoformat()
                  and (e["winning_weight_lb"] is not None or e["baits"])]
        if len(inside) >= 3:
            break
    inside.sort(key=lambda e: e["start_date"], reverse=True)
    tally = {}
    for e in inside:
        for g in sorted({g for b in e["baits"] for g in b["technique_groups"]}):
            tally.setdefault(g, []).append(e["event_id"])
    season = units.season_of(end.isoformat())
    cmp = []
    for (fmt, nd), grp in _groups([e for e in inside if e["winning_weight_lb"] is not None]).items():
        base = [e["winning_weight_lb"] for e in events if e["season"] == season and (e["format_class"], e["days"]) == (fmt, nd)
                and e["winning_weight_lb"] is not None and e not in grp]
        if not base:
            continue
        lately = _median([e["winning_weight_lb"] for e in grp])
        usual = _median(base)
        cmp.append({"format_class": fmt, "days": nd, "lately_lb": round(lately, 2), "events": len(grp), "usual_lb": round(usual, 2),
                    "usual_events": len(base), "change_pct": round(100 * (lately - usual) / usual)})
    lv = db.rows(con, "SELECT date, elevation_ft FROM lake_levels WHERE basis='measured' AND date BETWEEN ? AND ? ORDER BY date",
                 ((end - timedelta(days=days)).isoformat(), end.isoformat()))
    return {"from": (end - timedelta(days=days)).isoformat(), "to": end.isoformat(), "days": days,
            "events": [{"event_id": e["event_id"], "tournament": e["tournament"], "start_date": e["start_date"], "days": e["days"],
                        "format_class": e["format_class"], "winner": e["winner"], "winning_weight_lb": e["winning_weight_lb"],
                        "techniques": sorted({g for b in e["baits"] for g in b["technique_groups"]}),
                        "areas": sorted({a for x in e["baits"] + e["locations"] for a in x["area_groups"]}),
                        "bait_reports": len(e["baits"])} for e in inside],
            "techniques": [{"technique": k, "events": v} for k, v in sorted(tally.items(), key=lambda kv: (-len(kv[1]), kv[0]))],
            "with_baits": sum(1 for e in inside if e["baits"]),
            "weights": cmp,
            "lake": {"first": lv[0], "last": lv[-1]} if len(lv) > 1 else None,
            "season": season}


def _groups(events):
    out = {}
    for e in events:
        out.setdefault((e["format_class"], e["days"]), []).append(e)
    return out


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    return (xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2) if n else None


# ---------------------------------------------------------------- water moving through the structures

FLOW_SITES = [  # (USGS site, label, which way it moves water when positive)
    ("02292010", "S-77 at Moore Haven, west to the Caloosahatchee", "out"),
    ("02276877", "S-308 at Port Mayaca, east to the St. Lucie", "out"),
    ("02286400", "S-354 and S-3 at Lake Harbor, south (Miami Canal)", "out"),
    ("02280500", "S-351 at South Bay, south (Hillsboro Canal)", "out"),
    ("02283500", "S-351 at South Bay, south (North New River Canal)", "out"),
    ("02257000", "Fisheating Creek at Lakeport, into the lake", "in"),
    ("02257790", "Harney Pond Canal above S-71, into the lake at Harney Pond", "in"),
    ("02259100", "Indian Prairie Canal above S-72, into the lake at Indian Prairie", "in"),
    ("02274325", "Taylor Creek at Grassy Island, into the lake at Okeechobee", "in"),
]
FLOW_NOTE = ("USGS daily mean flow, provisional. A negative outlet value is water moving back into the lake. "
             "The inflow gauges sit a little upstream of the lake. "
             "The Kissimmee River, the lake's largest inflow, has no active USGS flow gauge at its mouth, so it is not shown.")


def refresh_flows(con, fetcher=None, today=None, days=21):
    """Fetch the last few weeks of daily flow at each structure. Once a day at most."""
    today = today or date.today()
    got = con.execute("SELECT max(retrieved_date) FROM flows").fetchone()[0]
    if got == today.isoformat():
        return 0
    added = 0
    for site, label, _ in FLOW_SITES:
        try:
            vals, url = enrich.usgs_daily(site, "00060", today - timedelta(days=days), today, fetcher or enrich.fetch)
        except Exception:
            continue
        for d, v in vals.items():
            con.execute("INSERT INTO flows(date, site, cfs, source_url, retrieved_date) VALUES (?,?,?,?,?)"
                        " ON CONFLICT(date, site) DO UPDATE SET cfs=excluded.cfs, retrieved_date=excluded.retrieved_date",
                        (d, site, v, url, today.isoformat()))
            added += 1
    con.commit()
    return added


def flow_summary(con, day=None):
    """The latest week against the week before, per structure, and total releases. Measured, not forecast."""
    rows = db.rows(con, "SELECT * FROM flows ORDER BY date")
    if not rows:
        return None
    last = max(r["date"] for r in rows)
    end = units.parse_date(last)
    def mean_between(site, lo, hi):
        xs = [r["cfs"] for r in rows if r["site"] == site and lo < r["date"] <= hi and r["cfs"] is not None]
        return sum(xs) / len(xs) if len(xs) >= 3 else None
    a, b, c = (end - timedelta(days=14)).isoformat(), (end - timedelta(days=7)).isoformat(), end.isoformat()
    sites, out_now, out_before, in_now, in_before = [], 0.0, 0.0, 0.0, 0.0
    for site, label, way in FLOW_SITES:
        now, before = mean_between(site, b, c), mean_between(site, a, b)
        if now is None:
            continue
        sites.append({"site": site, "label": label, "way": way, "cfs": round(now), "week_before_cfs": None if before is None else round(before),
                      "trend": _trend(now, before)})
        if way == "out":
            out_now += max(now, 0)
            out_before += max(before or 0, 0)
        else:
            in_now += max(now, 0)
            in_before += max(before or 0, 0)
    released = {"cfs": round(out_now), "week_before_cfs": round(out_before), "trend": _trend(out_now, out_before)}
    inflow = {"cfs": round(in_now), "week_before_cfs": round(in_before), "trend": _trend(in_now, in_before)}
    return {"through": last, "sites": sites, "released": released, "inflow": inflow, "note": FLOW_NOTE,
            "reading": _flow_reading(released), "basis": "measured"}


def _trend(now, before):
    if before is None:
        return None
    gap = now - before
    return "up" if gap > max(150, 0.25 * abs(before)) else "down" if gap < -max(150, 0.25 * abs(before)) else "steady"


def _flow_reading(r):
    """Plain words on what the releases mean. Labelled as general lake knowledge, not as a finding from this record."""
    if r["cfs"] < 300:
        return "Little water is being let out of the lake, so outlet current is minimal."
    words = {"up": ", clearly more than the week before", "down": ", clearly less than the week before",
             "steady": ", about the same as the week before", None: ""}[r["trend"]]
    return (f"About {r['cfs']:,} cfs is being released{words}. Releases pull current through the rim canal and past the outlet structures; "
            "anglers often look for bass on the current breaks near them. That is general lake knowledge, not something this record has tested.")


# ---------------------------------------------------------------- plant-control notices

FWC_NOTICES = "https://myfwc.com/news/all-news/tag/invasive-plant-treatment/"


def sprays(con):
    return db.rows(con, "SELECT * FROM spray_notices ORDER BY start_date DESC, id DESC")


def save_spray(con, body):
    if units.parse_date(body.get("start_date")) is None:
        raise ValueError("Start date is required (YYYY-MM-DD)")
    if body.get("end_date") and units.parse_date(body["end_date"]) is None:
        raise ValueError("End date must be YYYY-MM-DD")
    area = str(body.get("area") or "").strip()
    if not area:
        raise ValueError("Say where the treatment is (as the notice names it)")
    url = (body.get("source_url") or "").strip() or None
    if url and not re.match(r"https?://", url):
        raise ValueError("The source link must start with http:// or https://")
    con.execute("INSERT INTO spray_notices(start_date, end_date, area, acres, plants, method, source_url, note, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (body["start_date"], body.get("end_date") or None, area, _num(body.get("acres")), (body.get("plants") or "").strip() or None,
                 (body.get("method") or "").strip() or None, url, (body.get("note") or "").strip() or None, db.now_iso()))
    con.commit()


def sprays_near(con, day, before=90, after=14):
    """Notices that started up to three months before the date or up to two weeks after it, with the named areas they touch."""
    d = units.parse_date(day) if isinstance(day, str) else day
    out = []
    for s in sprays(con):
        sd = units.parse_date(s["start_date"])
        gap = (d - sd).days
        if -after <= gap <= before:
            out.append(dict(s, days_before=gap, area_groups=_spray_areas(s["area"])))
    return out


def _spray_areas(text):
    """Named areas a notice touches: the app's own area names, and the mapped places whose name appears in it."""
    found = analysis.area_groups(text, named_only=True)
    low = (text or "").lower()
    for p in _places():
        if p["kind"] == "area" and any(m in low for m in p["match"]) and p["name"] not in found:
            found.append(p["name"])
    return found


# ---------------------------------------------------------------- wind by area

LAKE_CENTRE = (26.95, -80.83)
PLACES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "places.json")


def _places():
    with open(PLACES, encoding="utf-8") as f:
        return json.load(f)["places"]


def _bearing(lat, lon):
    dy = lat - LAKE_CENTRE[0]
    dx = (lon - LAKE_CENTRE[1]) * math.cos(math.radians(LAKE_CENTRE[0]))
    return math.degrees(math.atan2(dx, dy)) % 360, math.hypot(dx, dy) * 111


NAMED_SIDES = {"North end": 0, "North Shore": 0, "South end": 180, "West side": 270, "West Wall": 270, "East Wall": 90}


def area_bearings():
    """Which side of the lake each named area is on, as a bearing from the middle of the lake. From a mapped place
    (OpenStreetMap) where the area has one, otherwise from the area's own name ("North end"). Areas with neither are left out."""
    places = _places()
    out = {}
    for name, _ in analysis.AREAS:
        p = next((p for p in places if p["name"].lower().startswith(name.lower())), None)
        if p:
            out[name] = {"bearing": _bearing(p["lat"], p["lon"])[0], "from": "mapped place: " + p["name"]}
        elif name in NAMED_SIDES:
            out[name] = {"bearing": NAMED_SIDES[name], "from": "the area's name"}
    return out


def wind_by_area(wind_from, mph=None):
    """Which named places sit on the shore the wind blows onto, and which are in its lee. Inferred from each place's
    side of the lake only: it knows nothing of grass lines, marsh or the rim canal, which knock waves down."""
    if not wind_from:
        return None
    if wind_from not in enrich.COMPASS:
        raise ValueError("wind direction must be one of " + ", ".join(enrich.COMPASS))
    deg = enrich.COMPASS.index(wind_from) * 45
    downwind = (deg + 180) % 360
    places = _places()
    groups = {"onto": [], "along": [], "lee": [], "open": []}
    for p in places:
        b, km = _bearing(p["lat"], p["lon"])
        gap = abs((b - downwind + 180) % 360 - 180)
        key = "open" if km < 8 else "onto" if gap <= 60 else "lee" if gap >= 120 else "along"
        groups[key].append({"name": p["name"], "kind": p["kind"], "km_from_middle": round(km)})
    strength = None if mph is None else "light" if mph < 8 else "moderate" if mph < 14 else "strong"
    return {"from": wind_from, "mph": mph, "strength": strength, "groups": groups,
            "reading": {"onto": "The wind blows across the lake onto these shores: rougher water, and in a stiff wind often muddier outside the grass.",
                        "lee": "In the lee: calmer water, and the wind is behind you on the way out.",
                        "along": "The wind runs along these shores.",
                        "open": "Near the middle of the lake, open to wind from any side."},
            "basis": "inferred",
            "caveat": "From each place's side of the lake only. The west and south shores have wide grass and marsh that knock waves down, "
                      "which this does not know about."}


# ---------------------------------------------------------------- what it takes to cash

def _money(text):
    m = re.search(r"\$\s*([\d,]+)", text or "")
    return float(m.group(1).replace(",", "")) if m else None


def cash(con, trail=None, day=None):
    """What it took to finish 3rd, 5th and 10th in each division, one-day and multi-day apart, and how far down the
    published prize lists go. An empty payout in a source is not taken to mean unpaid: most sources stop listing early."""
    events = {e["event_id"]: e for e in analysis.load_events(con) if e["evidence_class"] == "tournament"}
    by = {}
    for s in db.rows(con, "SELECT * FROM standings WHERE rank IS NOT NULL ORDER BY event_id, division, rank"):
        e = events.get(s["event_id"])
        if not e or "cut" in (s["division"] or "").lower():
            continue
        by.setdefault((s["event_id"], s["division"]), []).append(s)
    season = units.season_of(day) if day else None
    groups = {}
    for (eid, div), rows in by.items():
        e = events[eid]
        dg = analysis.division_group(div)
        if dg not in ("Co-angler", "Boater", "Team", "Club"):
            continue
        g = groups.setdefault((dg, e["days"] or 1), {"places": {3: [], 5: [], 10: []}, "paid_through": []})
        paid = [r["rank"] for r in rows if (_money(r["payout"]) or 0) > 0 or "boat" in (r["payout"] or "").lower()]
        if paid:
            g["paid_through"].append(max(paid))
        for n in (3, 5, 10):
            r = next((r for r in rows if r["rank"] == n and r["weight_lb"] is not None), None)
            if r:
                g["places"][n].append({"event_id": eid, "weight_lb": r["weight_lb"], "fish": r["fish_count"],
                                       "same_trail": bool(trail and e["trail"] == trail), "same_season": bool(season and e["season"] == season)})
    order = {"Co-angler": 0, "Team": 1, "Club": 2, "Boater": 3}
    out = []
    for (dg, nd), g in sorted(groups.items(), key=lambda kv: (order[kv[0][0]], kv[0][1])):
        places = {}
        for n, xs in g["places"].items():
            if not xs:
                continue
            places[n] = {**_stat(xs), "this_trail": _stat([x for x in xs if x["same_trail"]]),
                         "this_season": _stat([x for x in xs if x["same_season"]])}
        if places:
            out.append({"division": dg, "days": nd, "places": places,
                        "prize_listed_to": {"median_place": _tidy(_median(g["paid_through"])), "events": len(g["paid_through"])} if g["paid_through"] else None})
    return {"groups": out,
            "note": "Weights as published at each place; fish counts as published, and the average fish is weight divided by fish. "
                    "Most sources list only the top places and the money for them, so how deep a field pays is usually not on record."}


def _tidy(x):
    return int(x) if x is not None and float(x).is_integer() else x


def _stat(items):
    ws = [i["weight_lb"] for i in items if i["weight_lb"] is not None]
    if not ws:
        return None
    fish = [i for i in items if i.get("fish")]
    avg_fish = _median([i["weight_lb"] / i["fish"] for i in fish]) if fish else None
    out = {"median_lb": round(_median(ws), 2), "min_lb": round(min(ws), 2), "max_lb": round(max(ws), 2), "events": len(ws),
           "median_fish": _tidy(_median([i["fish"] for i in fish])) if fish else None,
           "avg_fish_lb": None if avg_fish is None else round(avg_fish, 2)}
    return out


# ---------------------------------------------------------------- all of it for one plan

def for_plan(con, target, style=None, today=None):
    day = target["date"]
    from . import satellite
    out = {"own": own_days(con, style), "recent": recent(con, day, today), "flows": flow_summary(con), "satellite": satellite.current(con),
           "sprays": sprays_near(con, day), "fwc_notices": FWC_NOTICES,
           "wind": wind_by_area(target.get("wind_dir"), target.get("wind_mph")),
           "cash": cash(con, target.get("trail"), day),
           "timing": timing.report(con, units.season_of(day))}
    from . import backseat, grass, history, solunar, spots, watertemp
    from datetime import date as _date
    d = units.parse_date(day) if isinstance(day, str) else day
    lvl = target.get("lake_ft")
    for k, fn in (("usual", lambda: history.climatology(con, d)), ("runup", lambda: history.runup(con, d, today)),
                  ("fronts", lambda: history.report(con) if history.daily(con) else None), ("water_temp", lambda: watertemp.current(con, d)),
                  ("depths", lambda: spots.spot_depths(con, lvl)), ("areas_level", lambda: spots.areas_by_level(con, lvl)),
                  ("big_bass", lambda: spots.big_bass(con, d)), ("sun_moon", lambda: solunar.for_day(d)),
                  ("grass", lambda: grass.report(con, min(d, today or _date.today()))),
                  ("colors", lambda: backseat.color_by(con)), ("spawn", lambda: backseat.spawn_calendar(con, d)),
                  ("coangler", lambda: backseat.coangler(con, d)), ("runs", lambda: backseat.runs(con))):
        try:
            out[k] = fn()
        except Exception as err:                    # one missing piece never stops the plan
            out[k] = None
            out.setdefault("errors", []).append(f"{k}: {err}")
    try:
        out["mats"] = backseat.mats(out.get("grass"), out.get("wind"))
    except Exception as err:
        out["mats"] = None
        out.setdefault("errors", []).append(f"mats: {err}")
    return out
