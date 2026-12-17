"""Every chance test the app runs, in one list, corrected for how many there are.

Each part of the app tests its own question against chance (shuffling the records many times). Run enough tests and some
pass by luck: at 1 in 20 each, 200 tests give about 10. The Benjamini-Hochberg correction keeps the share of false finds
among those reported to about one in ten. A finding that survives it is worth acting on; one that does not may still be
real, but these records cannot tell it from luck."""
Q = 0.10


def collect(con):
    from . import backseat, history, solunar, study
    tests = []
    S = study.report(con)
    T = S["techniques"]
    found = {(f["technique"], f["condition"]): f for f in T["found"]}
    for (tech, cond), f in found.items():
        tests.append({"family": "Bait and conditions", "name": f"{tech} with {cond.lower()}", "p": f["p_within_season"],
                      "detail": ", ".join(f'{b["label"]}: {b["reported"]} of {b["events"]}' for b in f["bins"]), "where": "Conditions"})
    untested = T["comparisons"] - len(found)
    for g in S["weights"]:
        for n in g["numeric"]:
            tests.append({"family": "Winning weight", "name": f'{g["format"].capitalize()} winning weight with {n["label"].lower()}',
                          "p": n["p_within_season"] if n["p_within_season"] is not None else n["p"],
                          "detail": ", ".join(f'{b["label"]}: {b["median_lb"]} lb ({b["events"]})' for b in n["bins"]), "where": "Conditions"})
    W = S.get("wind_sides")
    if W:
        tests.append({"family": "Wind", "name": "Winners on the shore the wind blew onto (or the lee)", "p": W["p"],
                      "detail": f'onto {W["shares"]["onto"]:.0%} vs {W["chance_shares"]["onto"]:.0%} by chance', "where": "Conditions"})
    C = backseat.color_by(con)
    for sp in C["splits"]:
        for f in sp["families"]:
            tests.append({"family": "Color", "name": f'{f["family"]} by {sp["label"].lower()}', "p": f["p"],
                          "detail": ", ".join(f'{g["group"]}: {g["reported"]} of {g["of"]}' for g in f["groups"]), "where": "Game Plan"})
    so = solunar.test(con)
    if so.get("any"):
        tests.append({"family": "Time of day", "name": "Bite times inside solunar periods", "p": so["any"]["p"],
                      "detail": f'{so["any"]["inside"]} of {so["times"]} inside, {so["any"]["chance_share"]:.0%} by chance', "where": "Conditions"})
    bc = history.bite_changes(con)
    for k, lab in (("wind", "Wind change"), ("cloud", "Cloud change")):
        if bc.get("on", {}).get(k):
            x = bc["on"][k]
            tests.append({"family": "Time of day", "name": f"{lab} when the bite started", "p": x["p"],
                          "detail": f'{x["mean_change"]:+} against {x["usual_change"]:+} usual', "where": "Conditions"})
    return tests, untested


def bh(ps, m):
    """Benjamini-Hochberg corrected values for p-values sorted from smallest, out of m tests in all."""
    adj, best = [None] * len(ps), 1.0
    for i in range(len(ps) - 1, -1, -1):
        best = min(best, ps[i] * m / (i + 1))
        adj[i] = min(best, 1.0)
    return adj


_memo = {}


def report(con):
    key = con.execute("SELECT (SELECT count(*) FROM condition_observations), (SELECT count(*) FROM bait_patterns), "
                      "(SELECT count(*) FROM events)").fetchone()
    if key in _memo:
        return _memo[key]
    _memo.clear()
    _memo[key] = _report(con)
    return _memo[key]


def _report(con):
    tests, untested = collect(con)
    m = len(tests) + untested
    ranked = sorted(tests, key=lambda t: t["p"])
    adj = bh([t["p"] for t in ranked], m)
    for t, a in zip(ranked, adj):
        t["q"] = round(min(a, 1.0), 3)
        t["survives"] = a <= Q
        t["p"] = round(t["p"], 4)
    raw = sum(t["p"] < 0.05 for t in ranked)
    return {"tests": m, "listed": len(ranked), "not_listed": untested, "raw_under_05": raw, "expected_by_luck": round(m * 0.05, 1),
            "survive": [t for t in ranked if t["survives"]], "rest": [t for t in ranked if not t["survives"]][:40], "q": Q,
            "basis": __doc__.split("\n\n")[1].replace("\n", " "),
            "note": f"{untested} bait-and-condition comparisons showed nothing (above 0.10 before any correction) and are counted "
                    "in the total but not listed. Candidates under 0.10 are re-tested with 20,000 shuffles."}
