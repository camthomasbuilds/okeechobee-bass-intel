"""Bait color by water clarity and sky, the spawn calendar, co-angler bags, where floating mats may pile up, and how far
winners ran from the launch. All from the records on file; each part says how it was worked out."""
import json
import math
import random
import re
import statistics as st
from collections import Counter, defaultdict

from . import analysis, db, edge

# ---------------------------------------------------------------- color

FAMILIES = [("Bluegill and bream", r"gill|bream|red ?ear|perch|yellow belly"),
            ("Shiner and gold", r"shiner|gold|ayu"),
            ("White and shad", r"white|shad|bone|pearl|ghost|matte|gr[ae]y|backatya|pro blue|clear|smoke"),
            ("Bright (chartreuse, orange)", r"chartreuse|orange|fire|hot "),
            ("Black and blue, junebug (dark)", r"black|junebug|\bjb\b|blue|plum|purple|sapphire|dark|bug|tramp stamp|hematoma"),
            ("Green pumpkin, watermelon (natural)", r"pumpkin|watermelon|craw|brown|cocoa|camo|christmas|ice breaker|natural|bobby lane|st\.? ?john|money|penetration|crack|copper")]
FNU_BANDS = [("Clearer (under 9 FNU)", None, 9), ("Middle (9 to 12)", 9, 12), ("Muddier (12 and up)", 12, None)]


def families(color):
    out = []
    for c in analysis.color_names(color):
        for name, pat in FAMILIES:
            if re.search(pat, c, re.I):
                if name not in out:
                    out.append(name)
                break
    return out


def _band(v, bands):
    for label, lo, hi in bands:
        if (lo is None or v >= lo) and (hi is None or v < hi):
            return label


def _perm_p(groups, fam, shuffles=1000, seed=3):
    """How unusual the spread of one family over the groups is, if group labels were dealt out at random (chi-square)."""
    labels = [g for g, _ in groups]
    has = [fam in fs for _, fs in groups]
    def chi(lbls):
        tot = Counter(lbls)
        yes = Counter(l for l, h in zip(lbls, has) if h)
        p = sum(has) / len(has)
        return sum((yes[g] - tot[g] * p) ** 2 / max(tot[g] * p * (1 - p), 1e-9) for g in tot)
    real = chi(labels)
    rng = random.Random(seed)
    lab = labels[:]
    hit = 0
    for _ in range(shuffles):
        rng.shuffle(lab)
        hit += chi(lab) >= real - 1e-9
    return (hit + 1) / (shuffles + 1)


def color_by(con):
    """Share of tournaments reporting each color family, split by satellite water clarity and by sky. Tournament evidence."""
    events = [e for e in analysis.load_events(con) if e["evidence_class"] == "tournament"]
    rows = []
    for e in events:
        fams = sorted({f for b in e["baits"] for f in families(b["color"])})
        if not fams:
            continue
        c = analysis.conditions_of(e)
        rows.append({"event_id": e["event_id"], "fams": fams, "fnu": c["sat_fnu"][0] if c["sat_fnu"] else None,
                     "sky": c["sky"][0] if c["sky"] else None,
                     "techs": {t for b in e["baits"] if families(b["color"]) for t in b["technique_groups"]}})
    out = {"tournaments": len(rows), "overall": [], "splits": []}
    cnt = Counter(f for r in rows for f in r["fams"])
    out["overall"] = [{"family": f, "tournaments": cnt[f], "share": round(cnt[f] / len(rows), 2)} for f, _ in FAMILIES if cnt[f]]
    for key, label, make in (("fnu", "Water clarity (satellite)", lambda r: _band(r["fnu"], FNU_BANDS) if r["fnu"] is not None else None),
                             ("sky", "Sky", lambda r: r["sky"])):
        grp = [(make(r), r["fams"]) for r in rows if make(r)]
        if len(grp) < 12:
            continue
        names = [b[0] for b in FNU_BANDS] if key == "fnu" else sorted({g for g, _ in grp})
        tot = Counter(g for g, _ in grp)
        fams = []
        for f, _ in FAMILIES:
            n = sum(f in fs for _, fs in grp)
            if n < 6:
                continue
            p = _perm_p(grp, f)
            if p < 0.10:
                p = _perm_p(grp, f, shuffles=20000)
            fams.append({"family": f, "tournaments": n, "p": round(p, 5), "verdict": "holds" if p < 0.02 else "hint" if p < 0.10 else "none",
                         "groups": [{"group": g, "reported": sum(f in fs for gg, fs in grp if gg == g), "of": tot[g]} for g in names if tot[g]]})
        out["splits"].append({"key": key, "label": label, "tournaments": len(grp), "groups": [{"group": g, "tournaments": tot[g]} for g in names if tot[g]],
                              "families": fams})
    out["tests"] = sum(len(s["families"]) for s in out["splits"])
    out["basis"] = ("Colors as reported for any bait in the tournament, grouped into families; a tournament counts once per family. "
                    "Clarity is the Sentinel-2 turbidity in the week before (since late 2016, estimated); sky is from the weather record. "
                    "Chance is tested by dealing the clarity or sky labels out at random 1,000 times. With this many tests, "
                    "one 'hint' in ten is expected by luck. Color also depends on the bait: dark colors go with flipping baits.")
    return out


# ---------------------------------------------------------------- spawn

STAGES = [("Prespawn", r"pre-?spawn\w*|staging|before (?:the |they )?spawn"),
          ("Postspawn", r"post-?spawn\w*|(?:just )?off the (?:spawn|beds?)|spawned out|guarding fry|fry guard\w*"),
          ("Spawning", r"\bspawn(?:ing|ers?)?\b|\bbeds?\b|bedding|bed fish|sight[- ]?fish\w*")]
NEG = re.compile(r"\b(no|not|never|without|n't|before any)\b[^.;]{0,25}$", re.I)
SPAWN_SOURCES = [("bait_patterns", "evidence"), ("bait_patterns", "retrieve"), ("locations", "cover_or_depth_original"),
                 ("locations", "limitation"), ("conditions", "summary"), ("conditions", "context"), ("events", "notes")]


def spawn_mentions(con):
    events = {e["event_id"]: e for e in analysis.load_events(con) if e["evidence_class"] == "tournament" and e["start_date"]}
    out = defaultdict(lambda: {"stages": set(), "quotes": []})
    for table, col in SPAWN_SOURCES:
        for eid, txt in con.execute(f"SELECT event_id, {col} FROM {table} WHERE {col} IS NOT NULL"):
            if eid not in events:
                continue
            for clause in re.split(r"(?<=[.;])\s+", txt):
                for stage, pat in STAGES:
                    m = re.search(pat, clause, re.I)
                    if m and not NEG.search(clause[:m.start()]):
                        out[eid]["stages"].add(stage)
                        q = clause.strip()[:200]
                        if q not in out[eid]["quotes"]:
                            out[eid]["quotes"].append(q)
                        if stage != "Spawning":
                            break             # "prespawn" is not also "spawning"
    return events, out


def spawn_calendar(con, day=None):
    events, ments = spawn_mentions(con)
    reported = {eid for eid, e in events.items() if e["baits"] or e["conditions"] or e["locations"]}
    months = []
    for m in range(1, 13):
        evs = [eid for eid in reported if int(events[eid]["month"]) == m]
        if not evs:
            continue
        row = {"month": m, "tournaments": len(evs)}
        for stage, _ in STAGES:
            row[stage] = sum(stage in ments[eid]["stages"] for eid in evs if eid in ments)
        months.append(row)
    by_stage = []
    for stage, _ in STAGES:
        ids = [eid for eid in ments if stage in ments[eid]["stages"]]
        temps = []
        techs = Counter()
        for eid in ids:
            c = analysis.conditions_of(events[eid])
            if c["water_f"]:
                temps.append(c["water_f"][0])
            techs.update({t for b in events[eid]["baits"] for t in b["technique_groups"]})
        by_stage.append({"stage": stage, "tournaments": len(ids),
                         "water_f": None if len(temps) < 3 else {"median": round(st.median(temps)), "low": round(min(temps)), "high": round(max(temps)), "n": len(temps)},
                         "techniques": [{"technique": t, "tournaments": n} for t, n in techs.most_common(5)]})
    near = None
    if day:
        mm = [((day.month - 2) % 12) + 1, day.month, (day.month % 12) + 1]
        near = [dict(q=q, event_id=eid, date=events[eid]["start_date"], stages=sorted(ments[eid]["stages"]))
                for eid in sorted(ments, key=lambda x: events[x]["start_date"], reverse=True) if int(events[eid]["month"]) in mm
                for q in ments[eid]["quotes"][:1]][:8]
    return {"months": months, "stages": by_stage, "near": near, "with_mentions": len(ments),
            "basis": "Tournaments whose reports use spawn words (prespawn, spawning, beds, postspawn), against all tournaments with a "
                     "pattern or conditions report that month. 'No beds' and similar are not counted. Water temperature is the one used "
                     "elsewhere: reported, else the outlet gauge, else the estimate from air. Reports mention the spawn when it mattered, "
                     "so a month without mentions does not mean no fish were spawning."}


# ---------------------------------------------------------------- co-angler bags

def coangler(con, day=None):
    """Listed co-angler finishers: fish weighed, average fish, and the weight at 1st, 3rd and 5th, by month."""
    events = {e["event_id"]: e for e in analysis.load_events(con) if e["start_date"]}
    per = defaultdict(list)
    for r in db.rows(con, "SELECT * FROM standings WHERE weight_lb IS NOT NULL"):
        if analysis.division_group(r["division"]) == "Co-angler" and r["event_id"] in events and not re.search(r"after day|cut", r["division"], re.I):
            per[r["event_id"]].append(r)
    rows = []
    for eid, rs in per.items():
        e = events[eid]
        rs.sort(key=lambda r: r["rank"] or 999)
        days = e["days"] or 1
        fc = [r["fish_count"] for r in rs if r["fish_count"] is not None]
        full = max(fc) if fc else None
        rows.append({"event_id": eid, "month": int(e["month"]), "days": days, "listed": len(rs),
                     "w": {k: rs[k - 1]["weight_lb"] / days for k in (1, 3, 5) if len(rs) >= k},
                     "avg_fish": [r["weight_lb"] / r["fish_count"] for r in rs if r["fish_count"]],
                     "full_share": None if not fc or full is None else sum(1 for x in fc if x == full) / len(fc), "full": full})
    def summ(xs):
        if len(xs) < 3:
            return None
        af = [a for r in xs for a in r["avg_fish"]]
        fs = [r["full"] / r["days"] for r in xs if r["full"]]
        return {"tournaments": len(xs),
                "per_day": {k: round(st.median([r["w"][k] for r in xs if k in r["w"]]), 2) for k in (1, 3, 5) if sum(k in r["w"] for r in xs) >= 3},
                "avg_fish_lb": round(st.median(af), 2) if len(af) >= 5 else None,
                "bag_fish_per_day": round(st.median(fs)) if len(fs) >= 3 else None}
    near = None
    if day:
        mm = {((day.month - 2) % 12) + 1, day.month, (day.month % 12) + 1}
        near = summ([r for r in rows if r["month"] in mm])
    months = [dict(summ([r for r in rows if r["month"] == m]) or {}, month=m) for m in range(1, 13) if summ([r for r in rows if r["month"] == m])]
    return {"all": summ(rows), "near": near, "window": None if not day else [((day.month - 2) % 12) + 1, day.month, (day.month % 12) + 1],
            "months": months,
            "basis": "Co-angler divisions in results on file. Results usually list only the top finishers, so this is what it took to "
                     "finish near the top, not what the field caught. The bag is the most fish any listed co-angler weighed, per day "
                     "(the limit where every leader filled it). Multi-day weights are divided by days."}


# ---------------------------------------------------------------- mats

def mats(grass_report, wind):
    """Mapped areas on the shore the wind blows onto that read green: where floating plants may stack up. Inferred."""
    if not grass_report or not wind:
        return None
    onto = {p["name"] for p in wind["groups"]["onto"]}
    along = {p["name"] for p in wind["groups"]["along"]}
    out = []
    for a in grass_report["areas"]:
        side = "onto" if a["area"] in onto else "along" if a["area"] in along else None
        if not side or a.get("age_days", 0) > 30:          # an old image says little about where mats are now
            continue
        g = a["latest"]["green"]
        rising = a["previous"] and g - a["previous"]["green"] >= 0.1
        out.append({"area": a["area"], "side": side, "green": g, "rising": bool(rising), "date": a["latest"]["date"]})
    out.sort(key=lambda x: (x["side"] != "onto", -x["green"]))
    return {"from": wind["from"], "mph": wind["mph"], "areas": out,
            "basis": "Inferred: the wind pushes loose hyacinth and lettuce toward the shore it blows onto, and the satellite shows how "
                     "green the water is there. It cannot tell rooted grass from floating mats, and a calm day or a rim canal "
                     "lock can hold mats elsewhere. Areas whose latest clear image is over 30 days old are left out."}


# ---------------------------------------------------------------- runs from the launch

RAMPS = [("Scott Driver (Okeechobee)", r"scott driver|okeechobee\b(?!.*clewiston)", "Okeechobee"),
         ("Roland Martin Marina (Clewiston)", r"roland|clewiston", "Roland Martin Marina"),
         ("Lakeport", r"lakeport", "Lakeport"),
         ("Harney Pond", r"harney", "Harney Pond")]


def _miles(a, b):
    k = math.cos(math.radians((a["lat"] + b["lat"]) / 2))
    return math.hypot((a["lat"] - b["lat"]) * 69.0, (a["lon"] - b["lon"]) * 69.0 * k)


def runs(con):
    with open(edge.PLACES, encoding="utf-8") as f:
        places = {p["name"]: p for p in json.load(f)["places"]}
    area_pos = {a: places[a] for a in places if places[a]["kind"] in ("area", "ramp", "town")}
    alias = {"Observation Shoal": "Observation Island", "Indian Prairie": "Indian Prairie Canal mouth", "South Bay": "South Bay",
             "Clewiston": "Clewiston", "Harney Pond": "Harney Pond", "Ritta Island": "Ritta Island"}
    events = [e for e in analysis.load_events(con) if e["evidence_class"] == "tournament" and e["launch_ramp"]]
    by_ramp = defaultdict(lambda: {"events": set(), "areas": Counter()})
    for e in events:
        ramp = next((r for r in RAMPS if re.search(r[1], e["launch_ramp"], re.I)), None)
        if not ramp:
            continue
        b = by_ramp[ramp[0]]
        b["events"].add(e["event_id"])
        for a in {g for x in e["baits"] + e["locations"] for g in x["area_groups"]}:
            b["areas"][a] += 1
    out = []
    for name, rx, pname in RAMPS:
        if name not in by_ramp:
            continue
        b, rp = by_ramp[name], places.get(pname)
        areas = []
        for a, n in b["areas"].most_common():
            p = area_pos.get(alias.get(a, a))
            areas.append({"area": a, "tournaments": n, "miles": None if not (p and rp) else round(_miles(rp, p), 1)})
        known = [x["miles"] for x in areas for _ in range(x["tournaments"]) if x["miles"] is not None]
        out.append({"ramp": name, "tournaments": len(b["events"]), "areas": areas[:12],
                    "median_miles": round(st.median(known), 1) if len(known) >= 3 else None,
                    "measured_from": pname, "point_source": rp.get("source") if rp else None})
    return {"ramps": out,
            "basis": "Areas named in each tournament's reports, by the launch ramp on file. Miles are straight-line from the ramp's town or "
                     "marina point on OpenStreetMap to the area's point, so the run by boat (around the shoals, through the rim canal) "
                     "is longer. Only areas with a mapped point get a distance. Neither ramp at Okeechobee nor Lakeport is named on "
                     "OpenStreetMap, so the town point is used."}
