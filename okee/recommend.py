"""Evidence-ranked co-angler recommendations for a target date and expected conditions.

Every field of every rod names where it came from: tournament evidence (with event
IDs), a personal log, or the imported baseline suggestion. When none of them has a
value the field is None and is printed as "unknown". Nothing is filled in by guesswork.
"""
import re
import statistics

from . import analysis, units
from .db import rows

TECHNIQUE_KEYWORDS = analysis.TECHNIQUES
# Suggestions, not evidence: how a back-seat angler might fish each technique.
COANGLER_NOTES = {
    "Swim jig": "Covers water the boater has not touched; cast to pockets and edges behind the boat's line.",
    "Spinnerbait": "Works from the back deck when the boater is moving fast through reeds and grass.",
    "Swimming worm": "Easy to fish at the boater's pace; slow it down when bites are short.",
    "Stick worm": "A follow-up bait for cover the boater has already flipped.",
    "Worm (type not stated)": "A follow-up bait for cover the boater has already fished.",
    "Jig (flipped or cast)": "Fish it behind the boater's pitch, on the cover they skipped.",
    "Soft jerkbait": "Weightless and easy to skip to cover the boat has already passed.",
    "Flipping and pitching": "Only where the boater holds the boat close to cover; ask before making repeated pitches.",
    "Jerkbait": "Needs open water and room behind the boat.",
    "Bladed jig": "A second moving bait when the swim jig is not getting bit.",
    "Frog": "Needs shallow cover within casting range of the back deck.",
    "Swimbait": "A larger-profile alternative to the swim jig.",
    "Topwater": "Low light or calm water; keep it ready rather than tied on all day.",
    "Finesse": "For pressured or cold fish when the boat slows down.",
}
FRONTS = ("cold_front", "post_front", "warming", "stable")


def technique_of(text):
    t = (text or "").lower()
    for name, pat in TECHNIQUE_KEYWORDS:
        if re.search(pat, t):
            return name
    return None


def month_gap(a, b):
    d = abs(a - b) % 12
    return min(d, 12 - d)


# How much each kind of match counts, checked on the back-test (python -m okee backtest).
# What the back-test supports: time of year, and to a lesser degree lake level. Nothing else measurably improved the
# ranking on 97 tournaments, so the other matches are kept small: they shape which past events are shown as closest
# more than they move the order. Same trail made the ranking worse at larger values, so it is small too.
PARAMS = {
    "month": (1.0, 0.8, 0.45, 0.2),    # weight by months apart: 0, 1, 2, 3 or more
    "trail": 0.2, "ramp": 0.2, "front_reported": 1.0, "front_related": 0.6, "front_inferred": 0.3,
    "wind": 0.2, "trend": 0.2, "level": 0.5, "water": 0.4, "moon": 0.2,
    "half_life_years": None,           # newer tournaments count more when set
    "multiply": False,                 # False: bonuses add up; True: each match multiplies
    "alpha": 0.0, "k": 5.0,            # how far the ranking leans toward 'more common than usual in similar tournaments'
    "co": 0.0,                         # co-angler reports get their own ranking instead of a bonus here
    "match_power": 2,                  # weight = (conditions match) squared. Sharper than this scored worse on the back-test
    "format": 0.0,                     # same kind of event (team, or individual / pro-am)
    "gamma": 0.0,                      # 0: every technique a source lists counts fully; 1: a tournament's weight is shared among them
}


def similarity(e, target, P=None):
    """Weight of one historical event for the target, with the reasons spelled out."""
    P = P or PARAMS
    if P.get("match_power"):
        # conditions mode: the weight is how alike the conditions are, sharpened so the closest tournaments lead
        m = condition_match(e, target, P.get("match_weights"))
        if not m["compared"]:
            return 0.0, ["no conditions to compare"]
        why = [f"{p['label'].lower()} {p['theirs']}" for p in sorted(m["parts"], key=lambda p: -p["closeness"]) if p["closeness"] >= 0.7]
        w = (m["score"] / 100) ** P["match_power"]
        if target.get("trail") and e["trail"] == target["trail"]:
            w *= 1 + P["trail"]
            why.append(f"same trail ({e['trail']})")
        if target.get("ramp") and analysis.ramp_group(e["launch_ramp"]) == target["ramp"]:
            w *= 1 + P["ramp"]
            why.append(f"launched from {target['ramp']}")
        return round(w, 4), [f"conditions {m['score']}% alike"] + why
    reasons, w, bonus = [], 1.0, []
    td = units.parse_date(target["date"])
    if e["start_date"]:
        gap = month_gap(int(e["month"]), td.month)
        w *= P["month"][min(gap, len(P["month"]) - 1)]
        reasons.append(f"same time of year ({e['start_date']})" if gap <= 1 else f"{gap} months off in the calendar ({e['start_date']})")
        if P["half_life_years"]:
            w *= 0.5 ** (max(0, td.year - int(e["start_date"][:4])) / P["half_life_years"])
    else:
        w *= P["month"][-1]
        reasons.append("date unknown")
    if target.get("trail") and e["trail"] == target["trail"]:
        bonus.append(P["trail"])
        reasons.append(f"same trail ({e['trail']})")
    if target.get("ramp") and analysis.ramp_group(e["launch_ramp"]) == target["ramp"]:
        bonus.append(P["ramp"])
        reasons.append(f"launched from {target['ramp']}")
    if P["format"] and target.get("format_class") and e["format_class"] and (e["format_class"] == "team") == (target["format_class"] == "team"):
        bonus.append(P["format"])
        reasons.append("same kind of event (" + ("team" if e["format_class"] == "team" else "individual or pro-am") + ")")
    front = target.get("front")
    if front:
        cold = ("cold_front", "post_front")
        if front in e["front_reported"]:
            bonus.append(P["front_reported"])
            reasons.append(f"source reported {front.replace('_', ' ')}")
        elif front in cold and any(t in cold for t in e["front_reported"]):
            bonus.append(P["front_related"])
            reasons.append("source reported a related cold-front condition")
        elif not e["front_reported"] and ((front in cold and e["front_inferred"] == "cooling") or front == e["front_inferred"]):
            bonus.append(P["front_inferred"])
            reasons.append(f"modelled air temperature trend was {e['front_inferred']} (inferred)")
    obs = e["obs"]
    if target.get("wind_mph") is not None and "wind_mph" in obs and abs(obs["wind_mph"]["value"] - target["wind_mph"]) <= 5:
        bonus.append(P["wind"])
        reasons.append(f"modelled wind {obs['wind_mph']['value']:.0f} mph")
    if target.get("lake_trend") and obs.get("lake_level_change_7d_ft", {}).get("value_text") == target["lake_trend"]:
        bonus.append(P["trend"])
        reasons.append(f"lake {target['lake_trend']} (measured)")
    if target.get("lake_ft") is not None and "lake_level_ft" in obs and abs(obs["lake_level_ft"]["value"] - target["lake_ft"]) <= 0.75:
        bonus.append(P["level"])
        reasons.append(f"lake at {obs['lake_level_ft']['value']:.2f} ft, within 0.75 ft (measured)")
    if target.get("water_f") is not None:
        temps = [c[k] for c in e["conditions"] for k in ("productive_water_f", "water_min_f", "water_max_f") if c[k] is not None]
        if "outlet_water_temp_f" in obs:
            temps.append(obs["outlet_water_temp_f"]["value"])
        if temps and min(abs(t - target["water_f"]) for t in temps) <= 4:
            bonus.append(P["water"])
            reasons.append("water temperature within 4 F")
    moon = units.moon_phase(td)
    if obs.get("moon_phase", {}).get("value_text") == moon["name"]:
        bonus.append(P["moon"])
        reasons.append(f"same moon phase ({moon['name']}, calculated)")
    if P["multiply"]:
        for b in bonus:
            w *= 1 + b
    else:
        w += sum(bonus) if e["start_date"] else 0
    return round(w, 3), reasons


SKIES = ("Sunny", "Partly cloudy", "Cloudy")
# How much each condition counts toward the match. Time of year leads because the back-test supports it most.
MATCH_WEIGHTS = {"time": 3.0, "lake_ft": 2.0, "water_f": 2.0, "sky": 1.0, "wind_mph": 1.0, "front": 1.5, "lake_trend": 1.0}
MATCH_LABELS = {"time": "Time of year", "lake_ft": "Lake level", "water_f": "Water temperature", "sky": "Sky", "wind_mph": "Wind",
                "front": "Front", "lake_trend": "Lake trend"}


def condition_match(e, target, W=None):
    """How alike a past tournament's conditions are to the target day, condition by condition.
    Only conditions known on both sides are compared; the score is the weighted average closeness, 0 to 100."""
    W = W or MATCH_WEIGHTS
    c, parts = e["cond"], []

    def add(key, theirs, yours, close, basis=None):
        parts.append({"key": key, "label": MATCH_LABELS[key], "theirs": theirs, "yours": yours, "closeness": round(max(0.0, min(1.0, close)), 2),
                      "basis": basis})
    td = units.parse_date(target["date"])
    if e["start_date"]:
        ed = units.parse_date(e["start_date"])
        gap = abs(td.timetuple().tm_yday - ed.timetuple().tm_yday)
        gap = min(gap, 365 - gap)
        add("time", ed.strftime("%b %d"), td.strftime("%b %d"), 1 - gap / 75)
    if target.get("lake_ft") is not None and c["lake_ft"]:
        add("lake_ft", f"{c['lake_ft'][0]:.2f} ft", f"{target['lake_ft']:.2f} ft", 1 - abs(c["lake_ft"][0] - target["lake_ft"]) / 2.0, c["lake_ft"][1])
    if target.get("water_f") is not None and c["water_f"]:
        add("water_f", f"{c['water_f'][0]:.0f} F", f"{target['water_f']:.0f} F", 1 - abs(c["water_f"][0] - target["water_f"]) / 10.0, c["water_f"][1])
    if target.get("sky") in SKIES and c["sky"]:
        add("sky", c["sky"][0], target["sky"], 1 - abs(SKIES.index(c["sky"][0]) - SKIES.index(target["sky"])) / 2.0, c["sky"][1])
    if target.get("wind_mph") is not None and c["wind_mph"]:
        add("wind_mph", f"{c['wind_mph'][0]:.0f} mph", f"{target['wind_mph']:.0f} mph", 1 - abs(c["wind_mph"][0] - target["wind_mph"]) / 10.0, c["wind_mph"][1])
    front = target.get("front")
    if front and (e["front_reported"] or e["front_inferred"]):
        cold = ("cold_front", "post_front")
        if e["front_reported"]:
            theirs, basis = ", ".join(t.replace("_", " ") for t in e["front_reported"]), "reported by a source"
            close = 1.0 if front in e["front_reported"] else 0.7 if front in cold and any(t in cold for t in e["front_reported"]) else 0.0
        else:
            theirs, basis = e["front_inferred"], "inferred"
            close = 1.0 if front == e["front_inferred"] else 0.7 if front in cold and e["front_inferred"] == "cooling" else 0.0
        add("front", theirs, front.replace("_", " "), close, basis)
    if target.get("lake_trend") and c["lake_trend"]:
        add("lake_trend", c["lake_trend"][0], target["lake_trend"], 1.0 if c["lake_trend"][0] == target["lake_trend"] else 0.0, c["lake_trend"][1])
    tw = sum(W[p["key"]] for p in parts)
    score = sum(W[p["key"]] * p["closeness"] for p in parts) / tw if tw else 0.0
    return {"score": round(100 * score), "compared": len(parts), "parts": parts}


def is_coangler_row(e, b, coanglers):
    """A co-angler's pattern: the angler is in that event's co-angler standings, or the source says so."""
    return (e["event_id"], analysis_norm(b["angler"])) in coanglers or bool(
        re.search(r"co-?angler|non-?boater|back[- ]seat", f"{b['angler'] or ''} {b['evidence'] or ''}", re.I))


def coangler_set(events):
    return {(s["event_id"], analysis_norm(s["angler_or_team"])) for e in events for s in e["standings"]
            if re.search(r"co-?angler|non-?boater", s["division"] or "", re.I)}


def score_techniques(events, target, P=None, coanglers=None, only_coangler=False):
    """Every technique scored for the target from the given events. Returns (techniques, weights)."""
    P = P or PARAMS
    coanglers = coangler_set(events) if coanglers is None else coanglers
    weights = {e["event_id"]: similarity(e, target, P) for e in events}
    tech, total_w, n_rep = {}, 0.0, 0
    for e in events:
        w = weights[e["event_id"]][0]
        per = {}
        for b in e["baits"]:
            if not b["technique_groups"]:
                continue
            co = is_coangler_row(e, b, coanglers)
            if only_coangler and not co:
                continue
            maker = b["evidence_class"] == "manufacturer_report"
            # a row never checked against the full page (search excerpt only) counts like a manufacturer report: 0.6
            cls = 0.6 if maker or "snippet" in (b["evidence_status"] or "").lower() else 1.0
            for g in b["technique_groups"]:
                cur = per.setdefault(g, {"cls": 0, "co": False, "maker": True, "rows": []})
                cur["cls"], cur["co"], cur["maker"] = max(cur["cls"], cls), cur["co"] or co, cur["maker"] and maker
                cur["rows"].append(b)
        if per:
            total_w += w
            n_rep += 1
        depth = len(per) ** -P["gamma"] if per else 1.0      # long write-ups list many techniques; share the weight among them
        for name, p in per.items():
            t = tech.setdefault(name, {"technique": name, "tournament_score": 0.0, "personal_score": 0.0, "events": [],
                                       "coangler_events": [], "manufacturer_only": True, "rows": [], "logs": [], "raw": 0.0, "n": 0})
            t["raw"] += depth * (w * p["cls"] + (P["co"] * w if p["co"] and not only_coangler else 0))
            t["depth"] = t.get("depth", 0.0) + depth
            t["n"] += 1
            t["events"].append(e["event_id"])
            if p["co"]:
                t["coangler_events"].append(e["event_id"])
            if not p["maker"]:
                t["manufacturer_only"] = False
            t["rows"].extend((b, w, e) for b in p["rows"])
    for t in tech.values():
        # usual: share of all reporting tournaments with this technique. here: the same share among similar ones,
        # pulled toward the usual share when there is little similar evidence (k).
        usual = t["depth"] / n_rep
        here = (t["raw"] + P["k"] * usual) / (total_w + P["k"]) if total_w + P["k"] else 0
        t["usual_share"], t["similar_share"] = round(usual, 3), round(here, 3)
        t["lift"] = round(here / usual, 2) if usual else None
        t["tournament_score"] = t["raw"] * (here / usual) ** P["alpha"] if usual and P["alpha"] else t["raw"]
    return tech, weights


def log_outcome(outcome):
    o = (outcome or "").lower()
    if o.startswith("no bites"):
        return -0.2
    if re.search(r"caught|bass|strike|activity|hookset|bite", o):
        return 0.4
    return 0.0


def field(value, basis, refs=None):
    return {"value": value, "basis": basis if value is not None else "unknown", "refs": refs or []}


def build(con, target, rods=7):
    target = dict(target)
    if target.get("front") and target["front"] not in FRONTS:
        raise ValueError(f"front must be one of {', '.join(FRONTS)}")
    events = [e for e in analysis.load_events(con) if e["evidence_class"] == "tournament"]
    coanglers = coangler_set(events)
    only_co = target.get("who") == "coangler"
    tech, weights = score_techniques(events, target, coanglers=coanglers, only_coangler=only_co)
    # What is different about this date: techniques reported clearly more or less often in the most similar
    # tournaments than across all of them. Shown beside the ranking; it does not reorder it.
    lean = lambda t: {"technique": t["technique"], "similar_pct": round(100 * t["similar_share"]), "usual_pct": round(100 * t["usual_share"]),
                      "events": t["n"]}
    # at least five tournaments behind it and a gap of four points or more; smaller gaps are noise
    solid = [t for t in tech.values() if t["n"] >= analysis.SMALL_SAMPLE and t["lift"]
             and abs(t["similar_share"] - t["usual_share"]) >= 0.04]
    leans = {"up": [lean(t) for t in sorted(solid, key=lambda t: -t["lift"]) if t["lift"] >= 1.2][:4],
             "down": [lean(t) for t in sorted(solid, key=lambda t: t["lift"]) if t["lift"] <= 0.8][:4]}

    logs = rows(con, "SELECT * FROM personal_logs ORDER BY date")
    for lg in logs:
        name = technique_of(lg["bait"]) or (technique_of(lg["presentation"]) if lg["presentation"] else None)
        if not name:
            continue
        t = tech.setdefault(name, {"technique": name, "tournament_score": 0.0, "personal_score": 0.0, "events": [],
                                   "coangler_events": [], "manufacturer_only": False, "rows": [], "logs": []})
        t["logs"].append(lg)
        if lg["is_okeechobee"]:
            t["personal_score"] += log_outcome(lg["outcome"])
    baseline = rows(con, "SELECT * FROM recommendations WHERE origin='imported_baseline' ORDER BY rank")
    base_by_tech = {}
    for b in baseline:
        base_by_tech.setdefault(technique_of(b["bait"]) or b["bait"], b)

    ranked = sorted(tech.values(), key=lambda t: (-(t["tournament_score"] + t["personal_score"]), -len(t["events"]), t["technique"]))
    ranked = [t for t in ranked if t["tournament_score"] + t["personal_score"] > 0]
    if only_co:      # nothing but co-angler reports and the user's own log
        base_by_tech = {}
    for name, b in base_by_tech.items():
        if name not in tech:
            ranked.append({"technique": name, "tournament_score": 0.0, "personal_score": 0.0, "events": [], "coangler_events": [],
                           "manufacturer_only": False, "rows": [], "logs": []})

    def rod(t, rank):
        name = t["technique"]
        b = base_by_tech.get(name)
        ok_logs = [l for l in t["logs"] if l["is_okeechobee"] and log_outcome(l["outcome"]) > 0]

        def choose(col, log_col, base_col, fmt=lambda v: v):
            """Up to three distinct reported values, each with the events that reported it."""
            tally = {}
            for r, w, e in t["rows"]:
                if r[col] is None:
                    continue
                # baits and colors are counted under one spelling each, the same way the Patterns summaries count them
                names = (analysis.bait_names(r[col]) if col == "model" else analysis.color_names(r[col]) if col == "color"
                         else [str(fmt(r[col])).strip()])
                for shown in names:
                    key = re.sub(r"\s+", " ", re.sub(r"\s*(/|&|\band\b)\s*", "/", shown.lower()))
                    c = tally.setdefault(key, {"shown": shown, "w": 0.0, "events": set(), "maker_only": True})
                    if e["event_id"] not in c["events"]:
                        c["w"] += w
                    c["events"].add(e["event_id"])
                    c["maker_only"] = c["maker_only"] and r["evidence_class"] == "manufacturer_report"
            if tally:
                top = sorted(tally.items(), key=lambda kv: (-kv[1]["w"], kv[0]))[:3]

                def cite(c):
                    ids = sorted(c["events"])
                    return ", ".join(ids[:3]) + (f" +{len(ids) - 3} more" if len(ids) > 3 else "")
                text = "; ".join(f"{c['shown']} ({cite(c)}{', manufacturer report' if c['maker_only'] else ''})" for _, c in top)
                f = field(text, "tournament evidence", sorted({x for _, c in top for x in c["events"]}))
                # Same picks without the citations, for screens that show the event count instead.
                f["options"] = [{"text": c["shown"], "events": sorted(c["events"]), "maker_only": c["maker_only"]} for _, c in top]
                return f
            for l in reversed(ok_logs):
                if log_col and l[log_col] is not None:
                    return field(fmt(l[log_col]), "personal log", [l["date"]])
            if b and base_col and b[base_col] is not None:
                v = b[base_col]
                if base_col == "weight_original" and units.parse_oz_range(v)[0] is not None:
                    v = f"{v} oz"
                return field(v, "baseline suggestion", [])
            return field(None, "unknown")

        if t["rows"]:
            m = choose("model", None, None)
            bait = m if m["value"] is not None else None
        else:
            bait = None
        if bait is None:
            if ok_logs:
                bait = field(ok_logs[-1]["bait"], "personal log", [ok_logs[-1]["date"]])
            elif b:
                bait = field(b["bait"], "baseline suggestion")
            else:
                bait = field(None, "unknown")
        weight = choose("weight_oz", "weight_oz", "weight_original", lambda v: units.format_oz(float(v)))
        n = len(set(t["events"]))
        if n:
            tier = f"Tournament evidence: {n} event{'s' if n != 1 else ''}"
            if t["manufacturer_only"]:
                tier += " (manufacturer report only)"
        elif t["personal_score"] > 0:
            tier = "Personal log only"
        else:
            tier = "Baseline suggestion only (no tournament evidence in the database)"
        return {
            "rank": rank, "technique": name, "evidence_tier": tier,
            "score": round(t["tournament_score"] + t["personal_score"], 2),
            "tournament_score": round(t["tournament_score"], 2), "personal_score": round(t["personal_score"], 2),
            "events": sorted(set(t["events"])), "coangler_events": sorted(set(t["coangler_events"])),
            "bait": bait, "color": choose("color", "color", "color"), "weight": weight,
            "trailer": choose("trailer", None, None), "line": choose("line", None, None),
            "retrieve": choose("retrieve", "presentation", "use_note"),
            "area_or_cover": choose("fishing_area", None, None),
            "personal_logs": [{"date": l["date"], "area": l["lake_area"], "bait": l["bait"], "color": l["color"],
                               "outcome": l["outcome"], "conditions": l["conditions"],
                               "counted": bool(l["is_okeechobee"])} for l in t["logs"]],
            "sources": sorted({r["source_url"] for r, _, _ in t["rows"] if r["source_url"]}),
            "coangler_suggestion": COANGLER_NOTES.get(name),
            "caveat": ("small sample; association only" if n < analysis.SMALL_SAMPLE else "association only, not a cause") if n else
                      "no tournament evidence; treat as a suggestion to test",
        }

    lineup = [rod(t, i + 1) for i, t in enumerate(ranked[:rods])]
    backups = [rod(t, rods + i + 1) for i, t in enumerate(ranked[rods:rods + 3])]

    alt_front = "stable" if target.get("front") in ("cold_front", "post_front") else "cold_front"
    alternate = None
    if target.get("front"):
        alt = (build(con, dict(target, front=None if alt_front == "stable" else alt_front, _nested=True), rods)
               if not target.get("_nested") else None)
        if alt:
            mine = [r["technique"] for r in lineup]
            alternate = {"if": "no front arrives (season-only ranking)" if alt_front == "stable" else "a cold front arrives",
                         "order": [r["technique"] for r in alt["lineup"]],
                         "moves_up": [r["technique"] for r in alt["lineup"] if r["technique"] not in mine
                                      or alt["lineup"].index(r) < mine.index(r["technique"])]}

    areas = {}
    for e in events:
        w = weights[e["event_id"]][0]
        def area(name):
            a = areas.setdefault(name, {"area": name, "score": 0.0, "events": set(), "cover": set(), "techniques": set(),
                                        "depth": set(), "limitations": set(), "sources": set(), "as_reported": set()})
            if e["event_id"] not in a["events"]:
                a["score"] += w
            a["events"].add(e["event_id"])
            return a
        for l in e["locations"]:
            for name in l["area_groups"]:
                a = area(name)
                a["as_reported"].add(l["area"])
                if l["cover_or_depth_original"] and l["cover_or_depth_original"].lower() != "not disclosed":
                    a["cover"].add(l["cover_or_depth_original"])
                if l["depth_min_ft"] is not None:
                    a["depth"].add(f"{l['depth_min_ft']:g}-{l['depth_max_ft']:g} ft stated")
                for k, col in (("techniques", "technique"), ("limitations", "limitation"), ("sources", "source_url")):
                    if l[col]:
                        a[k].add(l[col])
        for b in e["baits"]:
            for name in b["area_groups"]:
                a = area(name)
                a["as_reported"].add(b["fishing_area"])
                a["techniques"].update(b["technique_groups"])
                if b["source_url"]:
                    a["sources"].add(b["source_url"])
    locs = sorted(({k: (sorted(v) if isinstance(v, set) else round(v, 2) if isinstance(v, float) else v) for k, v in a.items()}
                   for a in areas.values()), key=lambda a: -a["score"])
    personal_areas = {}
    for lg in logs:
        if lg["is_okeechobee"]:
            personal_areas.setdefault(lg["lake_area"], []).append(f"{lg['date']}: {lg['bait']} - {lg['outcome']} ({lg['conditions']})")

    comparable = sorted(events, key=lambda e: -weights[e["event_id"]][0])[:8]
    matches = {e["event_id"]: condition_match(e, target) for e in events}
    # When conditions were most like this: what the closest tournaments with a bait report actually reported.
    near = sorted((e for e in events if e["start_date"] and any(b["technique_groups"] for b in e["baits"])),
                  key=lambda e: -matches[e["event_id"]]["score"])[:15]
    tally = {}
    for e in near:
        for g in {g for b in e["baits"] for g in b["technique_groups"]}:
            tally.setdefault(g, []).append(e["event_id"])
    like_this = {"tournaments": len(near), "lowest_match": min((matches[e["event_id"]]["score"] for e in near), default=None),
                 "techniques": [{"technique": k, "events": v} for k, v in sorted(tally.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:8]],
                 "event_ids": [e["event_id"] for e in near]}
    show = lambda v, unit="", nd=0: None if not v else {"value": f"{v[0]:.{nd}f}{unit}" if isinstance(v[0], (int, float)) else v[0], "basis": v[1]}
    season = units.season_of(target["date"])
    return {
        "target": {**{k: v for k, v in target.items() if not k.startswith("_")}, "season": season,
                   "moon": units.moon_phase(target["date"])},
        "lineup": lineup, "backups": backups, "alternate": alternate, "leans": leans,
        "who": "coangler" if only_co else "all",
        "coangler_evidence": {"events": len({i for t in tech.values() for i in t["coangler_events"]})},
        "locations": locs, "personal_areas": personal_areas,
        "launch_ramps": sorted({e["launch_ramp"] for e in events if e["launch_ramp"]}),
        "comparable_events": [{"event_id": e["event_id"], "tournament": e["tournament"], "start_date": e["start_date"],
                               "format": e["format"], "days": e["days"], "winner": e["winner"],
                               "winning_weight_lb": e["winning_weight_lb"], "weight": weights[e["event_id"]][0],
                               "why": weights[e["event_id"]][1], "source_url": e["source_url"],
                               "match": matches[e["event_id"]], "bait_reports": len(e["baits"]),
                               "conditions": {"Lake": show(e["cond"]["lake_ft"], " ft", 2), "Water": show(e["cond"]["water_f"], " F"),
                                              "Sky": show(e["cond"]["sky"]), "Wind": show(e["cond"]["wind_mph"], " mph")}} for e in comparable],
        "like_this": like_this,
        "matched_on": [MATCH_LABELS[k] for k, ok in (("time", True), ("lake_ft", target.get("lake_ft") is not None),
                                                     ("water_f", target.get("water_f") is not None), ("sky", target.get("sky") in SKIES),
                                                     ("wind_mph", target.get("wind_mph") is not None), ("front", bool(target.get("front"))),
                                                     ("lake_trend", bool(target.get("lake_trend")))) if ok],
        "weight_benchmarks": analysis.weight_stats([e for e in events if e["season"] == season]),
        "coangler_results": [dict(s, start_date=e["start_date"], tournament=e["tournament"], days=e["days"])
                             for e in events for s in e["standings"] if "co" in (s["division"] or "").lower()],
        "baseline_lineup": baseline,
        "unknowns": unknowns(target, events),
    }


def _top(f):
    if f["value"] is None:
        return None
    return f["options"][0]["text"] if f.get("options") else f["value"]


def for_upcoming(con, t, today, conditions=None):
    """A short plan for one of the user's own tournaments, drawn only from past tournaments.
    Past events of the same trail, the same launch area and the same time of year weigh more."""
    td = units.parse_date(t["date"])
    known = {k: v for k, v in (conditions or {}).items() if k in ("front", "water_f", "wind_mph", "sky", "lake_ft", "lake_trend") and v is not None}
    rec = build(con, {"date": t["date"], "trail": t.get("trail"), "ramp": t.get("ramp"), **known})
    events = [e for e in analysis.load_events(con) if e["evidence_class"] == "tournament" and e["start_date"] and e["start_date"] < t["date"]]

    def first(e, pat):
        w = [s["weight_lb"] for s in e["standings"] if s["rank"] == 1 and s["weight_lb"] is not None and re.search(pat, s["division"] or "", re.I)]
        return w[0] if w else None

    def brief(e):
        return {"event_id": e["event_id"], "tournament": e["tournament"], "start_date": e["start_date"], "days": e["days"],
                "winner": e["winner"], "winning_weight_lb": e["winning_weight_lb"],
                "coangler_winning_lb": first(e, r"co-?angler|non-?boater"),
                "near_date": month_gap(int(e["month"]), td.month) <= 1, "bait_reports": len(e["baits"])}
    same_trail = [brief(e) for e in sorted(events, key=lambda e: e["start_date"], reverse=True) if t.get("trail") and e["trail"] == t["trail"]]
    days = t.get("days")
    # weights are only compared within the same day count; one-day and multi-day totals are never pooled
    pool = [h for h in same_trail if h["near_date"] and (not days or h["days"] == days)]
    stat = lambda xs: {"events": len(xs), "median_lb": round(statistics.median(xs), 2), "min_lb": round(min(xs), 2), "max_lb": round(max(xs), 2)} if xs else None
    return {
        **t, "_rec": rec, "matched_on": rec["matched_on"], "days_until": (td - today).days, "season": rec["target"]["season"], "moon": rec["target"]["moon"]["name"],
        "rods": [{"rank": r["rank"], "technique": r["technique"], "bait": _top(r["bait"]), "color": _top(r["color"]), "weight": _top(r["weight"]),
                  "events": len(r["events"]), "coangler_events": len(r["coangler_events"]), "tier": r["evidence_tier"],
                  "tip": r.get("coangler_suggestion")} for r in rec["lineup"]],
        "back_seat": [{"technique": r["technique"], "bait": _top(r["bait"]), "color": _top(r["color"]), "weight": _top(r["weight"]),
                       "events": len(r["events"])} for r in build(con, {"date": t["date"], "trail": t.get("trail"), "ramp": t.get("ramp"),
                                                                        "who": "coangler", "_nested": True})["lineup"] if r["events"]][:5],
        "areas": [{"area": a["area"], "events": len(a["events"]), "techniques": a["techniques"][:3]} for a in rec["locations"][:4]],
        "closest": [dict(c, why=[w for w in c["why"]]) for c in rec["comparable_events"][:5]],
        "same_trail": same_trail,
        "benchmark": {"basis": f"same trail, within a month of this date{', ' + str(days) + '-day events' if days else ''}",
                      "winning": stat([h["winning_weight_lb"] for h in pool if h["winning_weight_lb"] is not None]),
                      "coangler": stat([h["coangler_winning_lb"] for h in pool if h["coangler_winning_lb"] is not None])},
    }


def analysis_norm(s):
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def unknowns(target, events):
    out = []
    for key, label in (("front", "front / temperature trend"), ("wind_mph", "wind speed"), ("wind_dir", "wind direction"),
                       ("water_f", "water temperature"), ("sky", "sky"), ("lake_ft", "lake level"), ("lake_trend", "lake level trend")):
        if target.get(key) is None:
            out.append(f"Target {label} not supplied, so it was not used.")
    if target.get("wind_dir"):
        out.append("Wind direction does not change the ranking (no past report ties an area to wind). It is used under Wind by area to mark which shores take the waves.")
    if target.get("clarity"):
        out.append("Water clarity is recorded but not scored: only one event has a clarity report.")
    if not any("wind_mph" in e["obs"] for e in events):
        out.append("No historical wind, pressure or lake-level observations are stored yet (run: enrich --online).")
    return out


def save_generated(con, result):
    """Keep the generated lineup in the recommendations table, apart from tournament evidence."""
    t = result["target"]
    label = "generated " + t["date"] + (" " + t["front"] if t.get("front") else "")
    con.execute("DELETE FROM recommendations WHERE origin='generated' AND set_label=?", (label,))
    for r in result["lineup"]:
        con.execute("INSERT INTO recommendations(origin, set_label, rank, bait, color, weight_original, use_note, evidence_type, row_hash)"
                    " VALUES ('generated',?,?,?,?,?,?,?,?)",
                    (label, r["rank"], f"{r['technique']}: {r['bait']['value'] or 'model unknown'}", r["color"]["value"],
                     r["weight"]["value"], r["retrieve"]["value"], r["evidence_tier"], f"{label}|{r['rank']}"))
    con.commit()
    return label
