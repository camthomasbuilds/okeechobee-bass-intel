"""Does the ranking predict what was reported? Each past tournament is hidden in turn, ranked from the others,
and compared with the techniques its own source reported. Nothing here changes the database."""
from . import analysis, recommend

FRONT_FROM_TREND = {"cooling": "cold_front", "warming": "warming", "stable": "stable"}


def target_of(e):
    """What could be known going into this tournament: its date, trail, launch area and the looked-up conditions."""
    obs = e["obs"]
    front = e["front_reported"][0] if e["front_reported"] else FRONT_FROM_TREND.get(e["front_inferred"])
    return {"date": e["start_date"], "format_class": e["format_class"], "trail": e["trail"], "ramp": analysis.ramp_group(e["launch_ramp"]),
            "front": front if front in recommend.FRONTS else None,
            "wind_mph": obs["wind_mph"]["value"] if "wind_mph" in obs else None,
            "lake_trend": obs.get("lake_level_change_7d_ft", {}).get("value_text"),
            "lake_ft": obs["lake_level_ft"]["value"] if "lake_level_ft" in obs else None,
            "water_f": e["cond"]["water_f"][0] if e["cond"]["water_f"] else None,
            "sky": e["cond"]["sky"][0] if e["cond"]["sky"] else None}


def truth(e):
    return {g for b in e["baits"] for g in b["technique_groups"]}


def run(events, P=None, earlier_only=False, popularity=False):
    """Scores averaged over every dated tournament with a reported technique.
    top3 / top7: share of the reported techniques that the ranking had in its first 3 / 7.
    first: how often the number-one pick was one of the reported techniques.
    ap: average precision, which rewards putting reported techniques higher."""
    cases = [e for e in events if e["start_date"] and truth(e)]
    coanglers = recommend.coangler_set(events)
    tot, n = {"top3": 0.0, "top7": 0.0, "first": 0.0, "ap": 0.0}, 0
    for e in cases:
        rest = [x for x in events if x["event_id"] != e["event_id"] and (not earlier_only or (x["start_date"] or "9") < e["start_date"])]
        if sum(1 for x in rest if truth(x)) < 10:
            continue
        target = {"date": e["start_date"]} if popularity else target_of(e)
        P2 = dict(P or recommend.PARAMS, month=(1, 1, 1, 1), alpha=0.0, co=0.0, half_life_years=None, match_power=0) if popularity else P
        tech, _ = recommend.score_techniques(rest, target, P2, coanglers)
        order = [t["technique"] for t in sorted(tech.values(), key=lambda t: (-t["tournament_score"], -t["n"], t["technique"]))]
        T = truth(e)
        hits, ap = 0, 0.0
        for i, name in enumerate(order, 1):
            if name in T:
                hits += 1
                ap += hits / i
        tot["top3"] += len(T & set(order[:3])) / min(len(T), 3)
        tot["top7"] += len(T & set(order[:7])) / min(len(T), 7)
        tot["first"] += 1.0 if order and order[0] in T else 0.0
        tot["ap"] += ap / len(T)
        n += 1
    return {"tournaments": n, **{k: round(v / n, 3) if n else None for k, v in tot.items()}}


def run_coangler(events, own_ranking):
    """Hide each tournament with a co-angler report and predict what its co-anglers reported:
    from every angler's reports, or from co-angler reports alone."""
    coanglers = recommend.coangler_set(events)
    co_truth = lambda e: {g for b in e["baits"] if recommend.is_coangler_row(e, b, coanglers) for g in b["technique_groups"]}
    tot, n = {"top3": 0.0, "top5": 0.0, "first": 0.0}, 0
    for e in events:
        T = co_truth(e) if e["start_date"] else set()
        if not T:
            continue
        rest = [x for x in events if x["event_id"] != e["event_id"]]
        tech, _ = recommend.score_techniques(rest, target_of(e), None, coanglers, only_coangler=own_ranking)
        order = [t["technique"] for t in sorted(tech.values(), key=lambda t: (-t["tournament_score"], -t["n"], t["technique"]))]
        tot["top3"] += len(T & set(order[:3])) / min(len(T), 3)
        tot["top5"] += len(T & set(order[:5])) / min(len(T), 5)
        tot["first"] += 1.0 if order and order[0] in T else 0.0
        n += 1
    return {"tournaments": n, **{k: round(v / n, 3) if n else None for k, v in tot.items()}}


def report(con):
    events = [e for e in analysis.load_events(con) if e["evidence_class"] == "tournament"]
    return {"always_most_common": run(events, popularity=True), "current_ranking": run(events),
            "current_ranking_earlier_events_only": run(events, earlier_only=True),
            "always_most_common_earlier_events_only": run(events, popularity=True, earlier_only=True),
            "coangler_patterns_from_everyone": run_coangler(events, False),
            "coangler_patterns_from_coanglers_only": run_coangler(events, True)}
