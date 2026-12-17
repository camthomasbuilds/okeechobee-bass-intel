"""The user's own side of a tournament: the boater they drew, the tackle they own, and the week-of forecast.
None of this is evidence. It shapes how the evidence is presented for one angler's day."""
import json
import re
from datetime import date

from . import analysis, db, enrich, recommend, units

# How a boater fishes decides what a co-angler can reach. "boater" lists the techniques that mark the style in past reports.
# "fits" and "hard" are suggestions from how the boat is positioned, not evidence, and are labelled that way everywhere.
STYLES = {
    "flipping": {
        "label": "Flipping and pitching heavy cover",
        "boater": {"Flipping and pitching", "Punching", "Jig (flipped or cast)"},
        "fits": {
            "Stick worm": "Drop it into the cover the boater just flipped; fish that ignored a jig may take a slow fall.",
            "Swimming worm": "Swim it along the outside edge while the boat sits tight to the cover.",
            "Swim jig": "Reach the pockets and points behind the boat's line.",
            "Bladed jig": "Work the open lanes between clumps that a flipping bait skips.",
            "Frog": "Cover the mats and pads the boat slides past.",
            "Soft jerkbait": "Skip it to gaps the boater passed up.",
        },
        "hard": {
            "Flipping and pitching": "The boater reaches every target first; pitch only to what they skip.",
            "Punching": "The best mats are in front of the boat, and the boater gets them first.",
            "Jerkbait": "The boat sits tight to cover, with little open water behind it.",
            "Crankbait": "The boat sits tight to cover, with little open water behind it.",
            "Carolina rig": "Too much vegetation near the boat to drag a rig.",
            "Forward-sonar minnow": "Needs open water and the boater's screen.",
        },
    },
    "moving": {
        "label": "Covering water with moving baits",
        "boater": {"Bladed jig", "Swim jig", "Spinnerbait", "Lipless crankbait", "Swimbait", "Topwater", "Frog", "Swimming worm"},
        "fits": {
            "Swimming worm": "A different speed and profile over water the boater has just covered.",
            "Bladed jig": "Throw it when the boater has the swim jig on, in another color, to the other side of the boat.",
            "Swim jig": "Throw it when the boater has the bladed jig on, in another color, to the other side of the boat.",
            "Lipless crankbait": "Keeps pace with a fast boat over open grass.",
            "Swimbait": "A bigger profile behind the boater's reaction bait.",
            "Soft jerkbait": "A follow-up for fish that swirl on the boater's bait and miss.",
            "Spinnerbait": "Keeps pace with the boat through reeds and grass.",
        },
        "hard": {
            "Stick worm": "The boat moves too fast for a slow fall; save it for when the boater stops.",
            "Finesse": "The boat moves too fast for a slow presentation.",
            "Flipping and pitching": "The boat rarely sits close enough to cover for long.",
            "Punching": "The boat rarely stops on mats.",
            "Carolina rig": "The boat moves too fast to drag a rig.",
        },
    },
    "slow": {
        "label": "Fishing slowly: beds, finesse, soaking an area",
        "boater": {"Stick worm", "Finesse", "Worm (type not stated)", "Carolina rig", "Soft jerkbait"},
        "fits": {
            "Stick worm": "The boat holds still, so a slow fall gets its full time.",
            "Finesse": "The boat holds still long enough to work it.",
            "Swimming worm": "Search the water around the boat while the boater soaks one spot.",
            "Swim jig": "Fan-cast the area the boat is holding in.",
            "Worm (type not stated)": "Drag it through the area the boat is holding in.",
            "Soft jerkbait": "Twitch it over the beds and holes the boater is not looking at.",
        },
        "hard": {
            "Punching": "A slow boater is rarely parked on mats.",
            "Lipless crankbait": "Fast baits can spook the fish the boater is working; ask first.",
        },
    },
    "offshore": {
        "label": "Offshore or open water: shell, rock, canals, forward sonar",
        "boater": {"Crankbait", "Jerkbait", "Forward-sonar minnow", "Carolina rig", "Lipless crankbait"},
        "fits": {
            "Jerkbait": "Open water all around the boat gives it room.",
            "Crankbait": "Open water all around the boat gives it room.",
            "Lipless crankbait": "Covers the same hard bottom at another depth.",
            "Carolina rig": "Drag it behind the boat across the shell or rock.",
            "Swimbait": "Slow-roll it where the boater is cranking.",
            "Worm (type not stated)": "Drag a big worm through the same hard spot.",
            "Finesse": "For fish that follow and will not commit.",
        },
        "hard": {
            "Frog": "No shallow cover in reach of the back deck.",
            "Flipping and pitching": "No cover in reach of the back deck.",
            "Punching": "No mats in reach of the back deck.",
            "Forward-sonar minnow": "Only works if the boater shares the screen.",
        },
    },
}


def same_day(events, style):
    """Evidence, such as it is: in tournaments where boaters reported this style, what did co-anglers report?"""
    cs = recommend.coangler_set(events)
    marks, n, tally = STYLES[style]["boater"], 0, {}
    for e in events:
        co = {g for b in e["baits"] if recommend.is_coangler_row(e, b, cs) for g in b["technique_groups"]}
        boat = {g for b in e["baits"] if not recommend.is_coangler_row(e, b, cs) for g in b["technique_groups"]}
        if co and boat & marks:
            n += 1
            for g in co:
                tally.setdefault(g, []).append(e["event_id"])
    return {"tournaments": n, "by_technique": tally}


def back_seat(con, target, style=None, everyone=None):
    """Rods for the back deck. Co-angler reports lead, everyone's reports fill in, and the boater's style
    moves rods up or down. Each rod says which of those put it there."""
    style = style if style in STYLES else None
    base = {k: v for k, v in target.items() if k != "who"}
    co = recommend.build(con, dict(base, who="coangler", _nested=True))
    al = everyone or recommend.build(con, dict(base, _nested=True))
    rods = {}
    for src, rec in (("co", co), ("all", al)):
        ranked = [r for r in rec["lineup"] + rec["backups"] if r["events"]]
        top = max((r["tournament_score"] for r in ranked), default=0) or 1
        for r in ranked:
            x = rods.setdefault(r["technique"], {"technique": r["technique"], "co": 0.0, "all": 0.0, "co_rod": None, "all_rod": None})
            x[src], x[src + "_rod"] = r["tournament_score"] / top, r
    events = [e for e in analysis.load_events(con) if e["evidence_class"] == "tournament"]
    sd = same_day(events, style) if style else None
    out = []
    for x in rods.values():
        fit = "fits" if style and x["technique"] in STYLES[style]["fits"] else "hard" if style and x["technique"] in STYLES[style]["hard"] else None
        rod = x["co_rod"] or x["all_rod"]
        out.append({
            "technique": x["technique"], "score": round((0.6 * x["co"] + 0.4 * x["all"]) * {"fits": 1.4, "hard": 0.4, None: 1.0}[fit], 3),
            "fit": fit, "fit_note": STYLES[style][fit][x["technique"]] if fit else None,
            "detail_from": "co-angler reports" if x["co_rod"] else "everyone's reports (no co-angler report of this)",
            "coangler_events": len(x["co_rod"]["events"]) if x["co_rod"] else 0,
            "all_events": len(x["all_rod"]["events"]) if x["all_rod"] else 0,
            "same_day_events": len(sd["by_technique"].get(x["technique"], [])) if sd else None,
            "bait": rod["bait"], "color": rod["color"], "weight": rod["weight"], "retrieve": rod["retrieve"]})
    out.sort(key=lambda r: (-r["score"], r["technique"]))
    for i, r in enumerate(out, 1):
        r["rank"] = i
    return {"style": style, "style_label": STYLES[style]["label"] if style else None,
            "rods": out[:7], "held_back": [r for r in out[7:] if r["fit"] == "hard"][:4],
            "same_day": {"tournaments": sd["tournaments"]} if sd else None,
            "basis": "Order: co-angler reports first, everyone's reports second" + (", then moved up or down for the boater's style. "
                     "The style adjustment is a suggestion from how the boat is positioned; it cannot be back-tested because no source "
                     "says which co-angler fished behind which boater." if style else ".")}


# ---------- tackle ----------
def tackle(con):
    return db.rows(con, "SELECT * FROM my_tackle ORDER BY technique IS NULL, technique, bait, id")


def add_tackle(con, bait, color=None, weight_oz=None, technique=None):
    bait = (bait or "").strip()
    if not bait:
        raise ValueError("Bait is required")
    groups = analysis.technique_groups(technique or bait, bait)
    known = [n for n, _ in analysis.TECHNIQUES]
    tech = technique if technique in known else next((g for g in groups if g in known), None)
    con.execute("INSERT INTO my_tackle(bait, color, weight_oz, technique, created_at) VALUES (?,?,?,?,?)",
                (bait, (color or "").strip() or None, weight_oz, tech, db.now_iso()))
    con.commit()
    return tech


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _same_bait(owned, option):
    a, b = _norm(owned), _norm(option)
    if not a or not b or re.search(r"not named|not stated|not given", option, re.I):
        return False
    names = {_norm(n) for n in analysis.bait_names(owned)}
    return b in names or a == b or (len(a) > 5 and a in b) or (len(b) > 5 and b in a)


def tackle_check(box, rods):
    """Each rod against the box: have it, have a close substitute (same technique), or need it."""
    out = []
    for r in rods:
        opts = [o["text"] for o in (r["bait"].get("options") or [])] or ([r["bait"]["value"]] if r["bait"]["value"] else [])
        colors = [o["text"] for o in (r["color"].get("options") or [])]
        named = [o for o in opts if not re.search(r"not named|not stated|not given", o, re.I)]
        have = [(t, o) for o in opts for t in box if _same_bait(t["bait"], o)]
        subs = [t for t in box if t["technique"] == r["technique"]]
        item = {"technique": r["technique"], "reported": named[:3], "reported_colors": colors[:3]}
        if have:
            t, o = have[0]
            mine = {c for x, _ in have for c in analysis.color_names(x["color"])}
            hit = [c for c in colors if c in mine]
            item.update(status="have", yours=[f"{x['bait']}{' in ' + x['color'] if x['color'] else ''}" for x, _ in have][:3],
                        note=(f"Color matches a reported one ({hit[0]})." if hit else
                              f"Most reported color is {colors[0]}; yours is {', '.join(sorted(mine)) or 'not entered'}." if colors else None))
        elif subs:
            item.update(status="substitute", yours=[f"{x['bait']}{' in ' + x['color'] if x['color'] else ''}" for x in subs][:3],
                        note=f"Same technique, different bait. Most reported: {named[0]}." if named else "Same technique; no source named a bait.")
        else:
            item.update(status="need", yours=[],
                        note=(f"Most reported: {named[0]}" + (f" in {colors[0]}" if colors else "") + ".") if named else
                             f"No source named a bait; any {r['technique'].lower()} bait" + (f" in {colors[0]}" if colors else "") + ".")
        out.append(item)
    return {"items": out, "have": sum(1 for i in out if i["status"] == "have"), "substitute": sum(1 for i in out if i["status"] == "substitute"),
            "need": sum(1 for i in out if i["status"] == "need"), "box_size": len(box)}


# ---------- week-of refresh ----------
WINDOW_DAYS = 10
COND_LABEL = {"sky": "Sky", "wind_mph": "Wind", "water_f": "Water (estimated)", "front": "Front", "lake_ft": "Lake level", "lake_trend": "Lake trend", "wind_dir": "Wind from"}
COND_STEP = {"wind_mph": 4, "water_f": 3, "lake_ft": 0.15}      # smaller moves than this are not flagged
COND_UNIT = {"wind_mph": " mph", "water_f": " F", "lake_ft": " ft"}


def differences(prev, cur):
    """What moved between two saved looks: conditions past a threshold, and rods entering, leaving or changing place in the top three."""
    out = []
    pc, cc = prev["conditions"], cur["conditions"]
    for k, label in COND_LABEL.items():
        a, b = pc.get(k), cc.get(k)
        if a is None or b is None or a == b:
            continue
        if k in COND_STEP and abs(a - b) < COND_STEP[k]:
            continue
        show = lambda v: f"{v}{COND_UNIT.get(k, '')}" if k in COND_STEP else str(v).replace("_", " ")
        out.append(f"{label}: {show(a)} to {show(b)}")
    for key, name in (("lineup", "the seven rods"), ("back_seat", "the back-seat rods")):
        a, b = prev[key], cur[key]
        came, went = [t for t in b if t not in a], [t for t in a if t not in b]
        if came or went:
            out.append(f"In {name}: " + "; ".join(x for x in (came and "added " + ", ".join(came), went and "dropped " + ", ".join(went)) if x))
        elif a[:3] != b[:3]:
            out.append(f"Top three of {name} now: {', '.join(b[:3])}")
    return out


def snapshots(con, tid):
    return [{"taken_on": r["taken_on"], "conditions": json.loads(r["conditions"]), "lineup": json.loads(r["lineup"]), "back_seat": json.loads(r["back_seat"])}
            for r in db.rows(con, "SELECT * FROM plan_snapshots WHERE tournament_id=? ORDER BY taken_on", (tid,))]


def refresh(con, today=None, fetcher=None, force=False):
    """For each of the user's tournaments inside the forecast window: fetch the forecast and gauge once a day,
    rebuild the plan, and save it so changes can be flagged. Returns what happened per tournament."""
    today = today or date.today()
    due = [t for t in db.rows(con, "SELECT * FROM my_tournaments ORDER BY date")
           if 0 <= (units.parse_date(t["date"]) - today).days <= WINDOW_DAYS]
    done = {r["tournament_id"] for r in db.rows(con, "SELECT tournament_id FROM plan_snapshots WHERE taken_on=?", (today.isoformat(),))}
    todo = [t for t in due if force or t["id"] not in done]
    out = []
    try:
        from . import edge
        edge.refresh_flows(con, fetcher=fetcher, today=today)          # once a day, whether or not a tournament is due
    except Exception:
        pass
    if fetcher is None:                                                 # tests pass a fake fetcher; the satellite has its own
        try:
            from . import satellite
            satellite.refresh_current(con, today=today)
        except Exception:
            pass
        try:
            from . import watertemp
            if watertemp.refresh_current(con, today=today):
                watertemp.enrich_events(con, today=today)
        except Exception:
            pass
        try:
            from . import grass
            grass.refresh_current(con, today=today)
        except Exception:
            pass
        try:
            from . import history
            if history.refresh_weather(con, today=today):
                history.enrich_events(con, today=today)
        except Exception:
            pass
    if not todo:
        return out
    kw = {"fetcher": fetcher} if fetcher else {}
    try:
        enrich.refresh_lake(con, today=today, **kw)
    except Exception:
        pass
    for t in todo:
        try:
            f = enrich.forecast_for(con, units.parse_date(t["date"]), today=today, **kw)
        except Exception as err:
            out.append({"id": t["id"], "name": t["name"], "ok": False, "reason": f"forecast could not be reached ({err})"})
            continue
        if not f.get("available"):
            out.append({"id": t["id"], "name": t["name"], "ok": False, "reason": f.get("reason")})
            continue
        cond = {k: f.get(k) for k in COND_LABEL} | {"air_high_f": f.get("air_high_f"), "air_low_f": f.get("air_low_f"), "cloud_pct": f.get("cloud_pct")}
        target = {"date": t["date"], "trail": t["trail"], "ramp": t["ramp"], **{k: v for k, v in cond.items() if k in COND_LABEL and v is not None}}
        rec = recommend.build(con, target)
        bs = back_seat(con, target, t["boater"], everyone=rec)
        con.execute("INSERT INTO plan_snapshots(tournament_id, taken_on, taken_at, conditions, lineup, back_seat) VALUES (?,?,?,?,?,?)"
                    " ON CONFLICT(tournament_id, taken_on) DO UPDATE SET taken_at=excluded.taken_at, conditions=excluded.conditions,"
                    " lineup=excluded.lineup, back_seat=excluded.back_seat",
                    (t["id"], today.isoformat(), db.now_iso(), json.dumps(cond), json.dumps([r["technique"] for r in rec["lineup"]]),
                     json.dumps([r["technique"] for r in bs["rods"]])))
        con.commit()
        snaps = snapshots(con, t["id"])
        out.append({"id": t["id"], "name": t["name"], "ok": True,
                    "changes": differences(snaps[-2], snaps[-1]) if len(snaps) > 1 else [], "first_look": len(snaps) == 1})
    return out


def card(con, t, today, box=None):
    """Everything shown for one upcoming tournament."""
    snaps = snapshots(con, t["id"]) if t.get("id") is not None else []
    latest = snaps[-1] if snaps else None
    c = recommend.for_upcoming(con, t, today, conditions=latest["conditions"] if latest else None)
    rec = c.pop("_rec")
    target = {k: v for k, v in rec["target"].items() if k not in ("season", "moon", "who")}
    bs = back_seat(con, target, t.get("boater"), everyone=rec)
    c["boater_styles"] = [[k, v["label"]] for k, v in STYLES.items()]
    c["back_seat_plan"] = {**bs, "rods": [{k: (recommend._top(v) if k in ("bait", "color", "weight", "retrieve") else v) for k, v in r.items()} for r in bs["rods"]],
                           "held_back": [{"technique": r["technique"], "fit_note": r["fit_note"]} for r in bs["held_back"]]}
    box = tackle(con) if box is None else box
    c["tackle"] = tackle_check(box, bs["rods"]) if box else None
    c["forecast"] = {"taken_on": latest["taken_on"], "conditions": latest["conditions"], "looks": len(snaps),
                     "changes": differences(snaps[-2], snaps[-1]) if len(snaps) > 1 else [],
                     "since": snaps[-2]["taken_on"] if len(snaps) > 1 else None} if latest else None
    c["forecast_window_days"] = WINDOW_DAYS
    # The user's own seven setups for this tournament, when they saved any. Their choice: shown beside the plan, never ranked.
    from . import setups
    c["my_lineup"] = [r for r in setups.lineup(con, t["id"]) if any(r[k] for k in setups.LINE_TEXT)] if t.get("id") is not None else []
    from . import edge
    k = latest["conditions"] if latest else {}
    c["edge"] = edge.for_plan(con, {"date": t["date"], "trail": t.get("trail"), "wind_dir": k.get("wind_dir"), "wind_mph": k.get("wind_mph")},
                              t.get("boater"), today)
    return c
