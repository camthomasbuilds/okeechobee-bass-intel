"""Where past spots stand at today's lake level, which areas produced at which lake level, and what it takes to win big bass.

Depth now: a report gives a depth ("about 3 ft") on a day when the USGS lake gauge read, say, 13.5 ft. The bottom there
is then about 10.5 ft (same datum), so at 15.5 ft it would be about 5 ft deep. Calculated from a reported depth and a
measured level; only as good as the writer's depth, and a spot can silt in, wash out or grow over.
Areas by lake level: every named area, counted once per tournament, split by the lake level that day.
Big bass: the heaviest fish of each tournament on file, by month, and how often a fish of a given size would have won it."""
import re
import statistics as st

from . import analysis, db, units

LEVEL_BANDS = [("Under 13 ft", None, 13.0), ("13 to 14.5 ft", 13.0, 14.5), ("14.5 ft and up", 14.5, None)]
DEPTH = re.compile(r"(?<![\d./])(\d{1,2}(?:\.\d)?(?:\s+1/2)?)(?:\s*(?:to|-|–)\s*(\d{1,2}(?:\.\d)?(?:\s+1/2)?))?\s*(?:ft|feet|foot)\b(?!\s*\d+\s*in)", re.I)
NOT_DEPTH = re.compile(r"\b(off|from|within|of the (?:grass|bank|reeds|edge)|long|rod|tall|high|wide|across|away|cast|NGVD|NAVD|elevation)\b", re.I)
IS_DEPTH = re.compile(r"(\bin\s+(?:about\s+|roughly\s+|around\s+)?$)|(^\s*(?:of water|deep|of clean water|of clear water))", re.I)
TEXT_SOURCES = [("bait_patterns", "evidence"), ("bait_patterns", "retrieve"), ("bait_patterns", "fishing_area"),
                ("locations", "cover_or_depth_original"), ("locations", "limitation")]


def _num(s):
    s = s.strip()
    if " 1/2" in s:
        return float(s.split()[0]) + 0.5
    return float(s)


def depths_in(text):
    """Depth ranges a passage states, as (shallow, deep) in feet. A distance ("5 ft off the bank") is not a depth."""
    out = []
    for m in DEPTH.finditer(text or ""):
        before, after = text[max(0, m.start() - 24):m.start()], text[m.end():m.end() + 22]
        if NOT_DEPTH.search(after[:16]) or re.search(r"\b(off|within|from)\s*(about\s*)?$", before, re.I):
            continue
        cover_field = m.start() < 3 or re.match(r"^\s*(?:about|roughly)?\s*$", text[:m.start()], re.I)
        if not (IS_DEPTH.search(before) or IS_DEPTH.search(after) or cover_field or re.search(r"\b(about|roughly|around)\s*$", before, re.I)):
            continue
        a = _num(m.group(1))
        b = _num(m.group(2)) if m.group(2) else a
        if 0 < a <= b <= 25:
            out.append((a, b))
    return out


def _level(e):
    o = e["obs"].get("lake_level_ft")
    return o["value"] if o and o["basis"] == "measured" and o["value"] is not None else None


def latest_level(con):
    r = con.execute("SELECT date, elevation_ft FROM lake_levels WHERE basis='measured' ORDER BY date DESC LIMIT 1").fetchone()
    return (r[0], r[1]) if r else (None, None)


def spot_depths(con, level=None):
    """Every reported depth with the lake level that day, and what it would be at `level` (default: the latest gauge reading)."""
    events = {e["event_id"]: e for e in analysis.load_events(con) if e["evidence_class"] == "tournament"}
    when, now = latest_level(con)
    level = level if level is not None else now
    seen, out = set(), []
    rows = []
    for r in db.rows(con, "SELECT event_id, area, depth_min_ft, depth_max_ft, cover_or_depth_original AS text FROM locations"):
        if r["depth_min_ft"] is not None or r["depth_max_ft"] is not None:
            a = r["depth_min_ft"] if r["depth_min_ft"] is not None else r["depth_max_ft"]
            b = r["depth_max_ft"] if r["depth_max_ft"] is not None else a
            rows.append((r["event_id"], r["area"], (a, b), r["text"] or ""))
    for table, col in TEXT_SOURCES:
        area = "fishing_area" if table == "bait_patterns" else "area"
        tech = ", technique, model" if table == "bait_patterns" else ", technique"
        for r in db.rows(con, f"SELECT event_id, {area} AS area, {col} AS text{tech} FROM {table} WHERE {col} IS NOT NULL"):
            for d in depths_in(r["text"]):
                rows.append((r["event_id"], r["area"], d, r["text"]))
    for eid, area, (a, b), text in rows:
        e = events.get(eid)
        if not e or (eid, a, b) in seen or (b - a) > 8:          # "2-20 ft searched" is not a spot
            continue
        seen.add((eid, a, b))
        lv = _level(e)
        name = (area or "").strip() or None
        groups = analysis.area_groups(name or "") if name else []
        rec = {"event_id": eid, "tournament": e["tournament"], "date": e["start_date"], "area": name, "area_groups": groups,
               "words": text.strip()[:220], "then_ft": [a, b], "lake_then_ft": lv,
               "techniques": sorted({g for x in e["baits"] for g in x["technique_groups"]})[:4]}
        if lv is not None and level is not None:
            rec["bottom_ft"] = [round(lv - b, 2), round(lv - a, 2)]
            rec["now_ft"] = [round(a + level - lv, 1), round(b + level - lv, 1)]
            rec["change_ft"] = round(level - lv, 2)
        out.append(rec)
    out.sort(key=lambda r: (r.get("change_ft") is None, abs(r.get("change_ft") or 0), r["date"] or ""))
    return {"level_ft": level, "level_date": when if level == now else None, "spots": out,
            "basis": "Depth then is as reported; lake level then is the USGS lake gauge that day (NGVD29). Depth at this level = depth then "
                     "+ (this level - level then). Calculated. A reported depth is often rounded, and bottoms change."}


def band_of(level):
    for label, lo, hi in LEVEL_BANDS:
        if (lo is None or level >= lo) and (hi is None or level < hi):
            return label
    return None


def areas_by_level(con, level=None):
    """Each named area: tournaments that named it, split by lake-level band, against how many tournaments fell in each band."""
    events = [e for e in analysis.load_events(con) if e["evidence_class"] == "tournament" and _level(e) is not None]
    _, now = latest_level(con)
    level = level if level is not None else now
    totals = {b: 0 for b, *_ in LEVEL_BANDS}
    areas = {}
    for e in events:
        b = band_of(_level(e))
        totals[b] += 1
        names = {a for x in e["baits"] + e["locations"] for a in x["area_groups"]}
        for a in names:
            areas.setdefault(a, {b2: 0 for b2, *_ in LEVEL_BANDS})[b] += 1
    here = band_of(level) if level is not None else None
    rows = []
    for a, c in areas.items():
        n = sum(c.values())
        if n < 3:
            continue
        share_here = c[here] / totals[here] if here and totals[here] else None
        share_all = n / len(events)
        rows.append({"area": a, "tournaments": n, "by_band": [{"band": b, "tournaments": c[b], "of": totals[b]} for b, *_ in LEVEL_BANDS],
                     "here": c.get(here, 0) if here else None, "share_here": None if share_here is None else round(share_here, 2),
                     "share_all": round(share_all, 2),
                     "lean": None if share_here is None or c[here] + (n - c[here]) < 5 else
                     "more at this level" if share_here >= 1.5 * share_all and c[here] >= 3 else
                     "less at this level" if share_here <= 0.5 * share_all and n - c[here] >= 3 else None})
    rows.sort(key=lambda r: (-(r["here"] or 0), -r["tournaments"]))
    return {"level_ft": level, "band": here, "bands": [{"band": b, "tournaments": totals[b]} for b, *_ in LEVEL_BANDS], "areas": rows,
            "basis": "Tournaments with a measured lake level. An area counts once per tournament if any report from it named the area "
                     "(bait or location), which can include practice or a co-angler's water. Leans need at least three tournaments."}


# ---------------------------------------------------------------- big bass

def big_bass(con, day=None):
    """Heaviest fish per tournament: by month and division, and the chance a fish of each size would have won it."""
    day = units.parse_date(day) if isinstance(day, str) else day
    events = {e["event_id"]: e for e in analysis.load_events(con) if e["evidence_class"] == "tournament" and e["start_date"]
              and e["occurrence_status"] not in ("canceled", "postponed", "scheduled")}
    overall = {eid: e["big_bass_lb"] for eid, e in events.items() if e["big_bass_lb"]}
    by_div = {}
    for r in db.rows(con, "SELECT event_id, division, max(big_bass_lb) bb, count(big_bass_lb) n FROM standings WHERE big_bass_lb IS NOT NULL "
                          "GROUP BY event_id, division"):
        if r["event_id"] in events:
            g = analysis.division_group(r["division"]) or "Other"
            by_div.setdefault(g, {})[r["event_id"]] = r["bb"]
    for eid, v in overall.items():
        e = events[eid]
        if not any(eid in d for d in by_div.values()):
            by_div.setdefault("Whole tournament", {})[eid] = v

    def summary(vals_by_event, months=None):
        xs = [(events[eid], v) for eid, v in vals_by_event.items() if months is None or int(events[eid]["month"]) in months]
        if len(xs) < 3:
            return None
        vals = sorted(v for _, v in xs)
        one = [v for e, v in xs if e["days"] == 1]
        return {"tournaments": len(vals), "median_lb": round(st.median(vals), 2), "low_lb": round(vals[0], 2), "high_lb": round(vals[-1], 2),
                "one_day": len(one), "one_day_median_lb": round(st.median(one), 2) if len(one) >= 3 else None,
                "would_win": [{"lb": w, "share": round(sum(1 for v in vals if v < w) / len(vals), 2)} for w in (5, 6, 7, 8, 9, 10)]}
    near = None
    if day:
        m = day.month
        near = {((m - 2) % 12) + 1, m, (m % 12) + 1}
    months = []
    for m in range(1, 13):
        vals = [v for eid, v in overall.items() if int(events[eid]["month"]) == m]
        if vals:
            months.append({"month": m, "tournaments": len(vals), "median_lb": round(st.median(vals), 2), "high_lb": round(max(vals), 2)})
    return {"all": summary(overall), "season": summary(overall, near) if near else None, "months": months,
            "divisions": [dict(summary(v) or {}, division=k) for k, v in sorted(by_div.items(), key=lambda kv: -len(kv[1])) if summary(v)],
            "window": [((day.month - 2) % 12) + 1, day.month, (day.month % 12) + 1] if day else None,
            "basis": "The heaviest fish listed for each tournament (the big-bass award where results name one; otherwise the heaviest "
                     "big-bass entry in the standings). A fish 'would have won' when it is heavier than that tournament's big bass. "
                     "Multi-day events give more chances at a big fish, so one-day figures are shown apart."}
