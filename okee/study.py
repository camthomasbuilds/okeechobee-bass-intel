"""Do conditions go with what won, or with how much it took? A plain test of the record.

Every comparison is checked against shuffled data, so a pattern is only reported when chance rarely
produces one as strong. Because season drives both the conditions and the reports (winter events come
from longer write-ups naming more anglers), each pattern is tested a second time with the shuffling
done only inside the same season and the same depth of report. A pattern that survives that is not
just the time of year. Nothing here shows cause, and one-day and multi-day, team and individual
weights are never pooled."""
import random
import statistics as st
from collections import defaultdict

from . import analysis

PERMS = 600
FINE = 20000                 # shuffles for any candidate under 0.10, so a correction for many tests can be applied
MIN_TECH_EVENTS = 15
NUMERIC = [("water_f", "Water temperature", "F", [68, 76]), ("lake_ft", "Lake level", "ft", [13, 14.5]),
           ("wind_mph", "Wind", "mph", [8, 12]), ("cloud_pct", "Cloud cover", "%", [30, 70]), ("air_high_f", "Air high", "F", [72, 82]),
           ("release_cfs", "Water released", "cfs", [1000, 2500]),
           ("inflow_cfs", "Water flowing in (north and west creeks and canals)", "cfs", [125, 350]),
           ("sat_fnu", "Water clarity (satellite turbidity)", "FNU", [9, 12]), ("sat_ndci", "Algae index (satellite)", "NDCI", [0.055, 0.067])]
CATEGORY = [("sky", "Sky"), ("lake_trend", "Lake trend"), ("air_trend", "Air trend"), ("release_trend", "Releases"), ("wind_quarter", "Wind from"),
            ("front_cycle", "Front cycle"), ("runup", "Week before vs normal")]
_cache = {}


def _cv(e, k):
    v = e["cond"].get(k)
    return v[0] if isinstance(v, tuple) else None


def _rank(xs):
    o = sorted(range(len(xs)), key=lambda i: xs[i])
    r, i = [0.0] * len(xs), 0
    while i < len(o):
        j = i
        while j + 1 < len(o) and xs[o[j + 1]] == xs[o[i]]:
            j += 1
        for k in range(i, j + 1):
            r[o[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def _pearson(a, b):
    ma, mb = st.mean(a), st.mean(b)
    da, dbb = [x - ma for x in a], [y - mb for y in b]
    den = (sum(x * x for x in da) * sum(y * y for y in dbb)) ** 0.5
    return sum(x * y for x, y in zip(da, dbb)) / den if den else 0.0


def _shuffled(values, strata, rng):
    """A copy of values shuffled, inside each stratum when strata are given."""
    if strata is None:
        out = values[:]
        rng.shuffle(out)
        return out
    groups = defaultdict(list)
    for i, s in enumerate(strata):
        groups[s].append(i)
    out = values[:]
    for idx in groups.values():
        vals = [values[i] for i in idx]
        rng.shuffle(vals)
        for i, v in zip(idx, vals):
            out[i] = v
    return out


def _p(stat, values, strata, rng, n=PERMS):
    """Share of shuffles giving a statistic at least as large as the real one."""
    real = stat(values)
    hits = sum(1 for _ in range(n) if stat(_shuffled(values, strata, rng)) >= real - 1e-12)
    return (hits + 1) / (n + 1)


def _bin(v, edges, unit):
    if v < edges[0]:
        return 0, f"under {edges[0]:g} {unit}"
    if v < edges[1]:
        return 1, f"{edges[0]:g} to {edges[1]:g} {unit}"
    return 2, f"{edges[1]:g} {unit} and up"


def _verdict(p_raw, p_ctl):
    if p_ctl is not None and p_ctl < 0.02:
        return "holds", "Holds up within a season"
    if p_ctl is not None and p_ctl < 0.10:
        return "hint", "Hint"
    if p_raw < 0.05:
        return "season", "Mostly time of year"
    return "none", "No link found"


def weights(events, rng):
    out = []
    groups = defaultdict(list)
    for e in events:
        if e["winning_weight_lb"] and e["days"] == 1 and e["format_class"] in ("team", "individual"):
            groups[e["format_class"]].append(e)
    for fmt in ("individual", "team"):
        es = groups.get(fmt, [])
        if len(es) < 20:
            continue
        g = {"format": fmt, "events": len(es), "median_lb": round(st.median(e["winning_weight_lb"] for e in es), 2), "numeric": [], "category": []}
        for k, label, unit, edges in NUMERIC:
            rows = [(e, _cv(e, k)) for e in es if _cv(e, k) is not None]
            if len(rows) < 20:
                continue
            x, w = _rank([v for _, v in rows]), _rank([e["winning_weight_lb"] for e, _ in rows])
            season = [e["season"] for e, _ in rows]
            rho = _pearson(x, w)
            stat = lambda ws: abs(_pearson(x, ws))
            p_raw = _p(stat, w, None, rng)
            p_ctl = _p(stat, w, season, rng) if p_raw < 0.15 else None
            if p_ctl is not None and p_ctl < 0.10:
                p_ctl = _p(stat, w, season, rng, FINE)
            bins = defaultdict(list)
            for e, v in rows:
                bins[_bin(v, edges, unit)].append(e["winning_weight_lb"])
            code, text = _verdict(p_raw, p_ctl)
            g["numeric"].append({"key": k, "label": label, "events": len(rows), "rho": round(rho, 2), "p": round(p_raw, 3),
                                 "p_within_season": None if p_ctl is None else round(p_ctl, 5), "verdict": code, "verdict_text": text,
                                 "bins": [{"label": lab, "events": len(v), "median_lb": round(st.median(v), 2)} for (_, lab), v in sorted(bins.items())]})
        for k, label in CATEGORY:
            cats = defaultdict(list)
            for e in es:
                if _cv(e, k):
                    cats[str(_cv(e, k))].append(e["winning_weight_lb"])
            if cats:
                g["category"].append({"key": k, "label": label, "groups": [{"label": a.replace("_", " ").capitalize(), "events": len(v), "median_lb": round(st.median(v), 2),
                                                                           "small": len(v) < 8} for a, v in sorted(cats.items(), key=lambda x: -len(x[1]))]})
        out.append(g)
    return out


def techniques(events, rng):
    be = [e for e in events if e["baits"]]
    tech = {e["event_id"]: {g for b in e["baits"] for g in b["technique_groups"]} for e in be}
    depth = {e["event_id"]: len({b["angler"] for b in e["baits"]}) for e in be}
    strata_of = lambda e: (e["season"], depth[e["event_id"]] > 2)
    counts = defaultdict(int)
    for s in tech.values():
        for g in s:
            counts[g] += 1
    found, tested = [], 0
    for t in sorted(g for g, n in counts.items() if n >= MIN_TECH_EVENTS):
        for k, label, unit, edges in NUMERIC:
            rows = [(e, _cv(e, k)) for e in be if _cv(e, k) is not None]
            vals = [v for _, v in rows]
            flags = [t in tech[e["event_id"]] for e, _ in rows]
            n_yes = sum(flags)
            if n_yes < 8 or len(flags) - n_yes < 8:
                continue
            tested += 1

            def stat(fl, vals=vals):
                a = [v for v, f in zip(vals, fl) if f]
                b = [v for v, f in zip(vals, fl) if not f]
                return abs(st.fmean(a) - st.fmean(b))
            p_raw = _p(stat, flags, None, rng)
            if p_raw >= 0.10:
                continue
            p_ctl = _p(stat, flags, [strata_of(e) for e, _ in rows], rng)
            if p_ctl < 0.10:
                p_ctl = _p(stat, flags, [strata_of(e) for e, _ in rows], rng, FINE)
            yes, no = [v for v, f in zip(vals, flags) if f], [v for v, f in zip(vals, flags) if not f]
            bins = defaultdict(lambda: [0, 0])
            for (e, v), f in zip(rows, flags):
                b = bins[_bin(v, edges, unit)]
                b[0] += f
                b[1] += 1
            code, text = _verdict(p_raw, p_ctl)
            found.append({"technique": t, "condition": label, "kind": "numeric", "unit": unit,
                          "with_mean": round(st.fmean(yes), 1), "without_mean": round(st.fmean(no), 1), "with_events": len(yes), "without_events": len(no),
                          "direction": "higher" if st.fmean(yes) > st.fmean(no) else "lower",
                          "p": round(p_raw, 3), "p_within_season": round(p_ctl, 5), "verdict": code, "verdict_text": text,
                          "bins": [{"label": lab, "reported": a, "events": b, "share": round(a / b, 2)} for (_, lab), (a, b) in sorted(bins.items())]})
        for k, label in CATEGORY:
            rows = [(e, str(_cv(e, k))) for e in be if _cv(e, k)]
            cats = [c for _, c in rows]
            flags = [t in tech[e["event_id"]] for e, _ in rows]
            big = {c for c in set(cats) if cats.count(c) >= 8}
            if len(big) < 2:
                continue
            tested += 1
            rate = sum(flags) / len(flags)

            def stat(fl, cats=cats, big=big, rate=rate):
                tot = 0.0
                for c in big:
                    n = sum(1 for x in cats if x == c)
                    a = sum(1 for x, f in zip(cats, fl) if x == c and f)
                    tot += (a - n * rate) ** 2 / (n * rate * (1 - rate))
                return tot
            p_raw = _p(stat, flags, None, rng)
            if p_raw >= 0.10:
                continue
            p_ctl = _p(stat, flags, [strata_of(e) for e, _ in rows], rng)
            if p_ctl < 0.10:
                p_ctl = _p(stat, flags, [strata_of(e) for e, _ in rows], rng, FINE)
            code, text = _verdict(p_raw, p_ctl)
            groups = []
            for c in sorted(big, key=lambda c: -cats.count(c)):
                n = cats.count(c)
                a = sum(1 for x, f in zip(cats, flags) if x == c and f)
                groups.append({"label": c.replace("_", " ").capitalize(), "reported": a, "events": n, "share": round(a / n, 2)})
            found.append({"technique": t, "condition": label, "kind": "category", "p": round(p_raw, 3), "p_within_season": round(p_ctl, 5),
                          "verdict": code, "verdict_text": text, "bins": groups})
    order = {"holds": 0, "hint": 1, "season": 2, "none": 3}
    found.sort(key=lambda f: (order[f["verdict"]], f["p_within_season"], f["p"]))
    seasons = defaultdict(list)
    for e in be:
        seasons[e["season"] or "Undated"].append(depth[e["event_id"]])
    return {"events_with_bait_reports": len(be), "comparisons": tested, "expected_by_chance": round(tested * 0.05, 1),
            "found": [f for f in found if f["verdict"] != "none"],
            "report_depth": [{"season": s, "events": len(v), "median_anglers_named": st.median(v)} for s, v in sorted(seasons.items(), key=lambda x: -len(x[1]))]}


def wind_sides(events, rng):
    """Did winners name areas on the shore the wind was blowing onto, or in the lee, more than chance would give?
    Each named area with a known side of the lake is scored by how squarely the wind blew onto it (+1 straight onto,
    -1 straight off). The real average is compared with averages after shuffling the wind days between tournaments
    of the same season."""
    import math
    from . import edge
    sides = edge.area_bearings()
    pairs = []          # (event index, wind degrees, area bearing)
    winds, seasons, used = [], [], []
    for e in events:
        w = e["obs"].get("wind_direction")
        if not w or w["value"] is None:
            continue
        names = sorted({a for x in e["baits"] + e["locations"] for a in x["area_groups"] if a in sides})
        if not names:
            continue
        winds.append(w["value"])
        seasons.append(e["season"])
        used.append((e, names))
    if len(used) < 20:
        return None
    def score(ws):
        tot = n = 0
        for (e, names), wd in zip(used, ws):
            down = (wd + 180) % 360
            for a in names:
                tot += math.cos(math.radians(sides[a]["bearing"] - down))
                n += 1
        return tot / n
    real = score(winds)
    shuf = [score(_shuffled(winds, seasons, rng)) for _ in range(PERMS)]
    centre = st.fmean(shuf)
    p = (sum(1 for x in shuf if abs(x - centre) >= abs(real - centre) - 1e-12) + 1) / (PERMS + 1)
    def shares(ws):
        c = defaultdict(int)
        for (e, names), wd in zip(used, ws):
            down = (wd + 180) % 360
            for a in names:
                gap = abs((sides[a]["bearing"] - down + 180) % 360 - 180)
                c["onto" if gap <= 60 else "lee" if gap >= 120 else "along"] += 1
        tot = sum(c.values())
        return {k: round(c[k] / tot, 2) for k in ("onto", "along", "lee")}
    exp = defaultdict(float)
    for _ in range(100):
        for k, v in shares(_shuffled(winds, seasons, rng)).items():
            exp[k] += v / 100
    code = "holds" if p < 0.02 else "hint" if p < 0.10 else "none"
    return {"tournaments": len(used), "mentions": sum(len(n) for _, n in used), "score": round(real, 3), "chance_score": round(centre, 3),
            "p": round(p, 3), "verdict": code, "verdict_text": {"holds": "Holds up within a season", "hint": "Hint", "none": "No link found"}[code],
            "direction": "onto" if real > centre else "lee",
            "shares": shares(winds), "chance_shares": {k: round(v, 2) for k, v in exp.items()},
            "areas": sorted({a for _, n in used for a in n}),
            "basis": "Wind direction is modelled (Open-Meteo, fishing hours). Area sides come from mapped places or the area's own name (North end, West Wall). "
                     "An area counts if a report from that tournament named it, which may include practice or a co-angler's water."}


def _front_limit(con):
    from . import history
    try:
        c = history.report(con)["check"]
    except Exception:
        c = {}
    found = f" They match {c['found']} of the {c['reported']} fronts named in reports (any tournament: {round(100 * c['any_tournament'])}% by chance)." if c.get("reported") else ""
    return ("Fronts are inferred from modelled weather: a dewpoint or air drop, a pressure rise and a north wind." + found +
            " The week before is modelled air temperature against the 2000-on normal for those dates.")


def report(con):
    events = [e for e in analysis.load_events(con) if e["evidence_class"] == "tournament" and e.get("cond")]
    key = (len(events), sum(len(e["baits"]) for e in events), sum(1 for e in events if e["winning_weight_lb"]))
    if key not in _cache:
        rng = random.Random(7)
        measured = sum(1 for e in events if isinstance(e["cond"].get("water_f"), tuple) and e["cond"]["water_f"][1] != "estimated")
        _cache.clear()
        _cache[key] = {
            "tournaments": len(events), "weights": weights(events, rng), "techniques": techniques(events, rng), "shuffles": PERMS,
            "wind_sides": wind_sides(events, rng),
            "limits": [
                "This shows what went together in past tournaments, not what caused it.",
                f"Water temperature is a reading for {measured} tournaments and an estimate from air temperature for the rest; sky and wind come from a weather model. Imprecise conditions can hide a real link.",
                "Winter write-ups name more anglers than other seasons, so winter shows more of every technique. The second test allows for that by comparing only within the same season and the same depth of report.",
                "With this many comparisons a few will look real by luck. Treat a single 'Hint' as a reason to watch, not a rule.",
                "Weights compare one-day tournaments only, team and individual apart. Multi-day events are left out because there are too few to test.",
                "Water released is measured at the outlet structures by USGS (the week before each tournament); the Kissimmee River inflow is not included.",
                _front_limit(con),
                "Water clarity and algae are estimates from Sentinel-2 satellite images of open lake in the week before each tournament (2016 on), not water samples, and not the marsh edges where most fish are caught.",
            ]}
    return _cache[key]
