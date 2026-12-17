"""A saved, read-only page per upcoming tournament, for the phone. One self-contained HTML file:
no scripts, no network, so it opens with no signal. It is a copy of the plan at the moment it was saved."""
import os
import re
from datetime import date, datetime
from html import escape as h

from . import db, mine, units

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "offline")

CSS = """
:root{--bg:#f5f5f7;--card:#fff;--text:#1d1d1f;--sub:#5c5c63;--line:#e3e3e8;--blue:#0060d0;--good:#126b34;--goodbg:#e3f5e9;--warn:#8a4b00;--warnbg:#fdf0dc;--need:#4a4a52;--needbg:#ececf0}
@media (prefers-color-scheme:dark){:root{--bg:#000;--card:#1c1c1e;--text:#f5f5f7;--sub:#a8a8b0;--line:#38383c;--blue:#5aa9ff;--good:#7be0a0;--goodbg:#123321;--warn:#ffc876;--warnbg:#3a2a10;--need:#c8c8d0;--needbg:#2c2c30}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:17px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;-webkit-text-size-adjust:100%}
main{max-width:680px;margin:0 auto;padding:18px 14px 60px}
.eyebrow{color:var(--blue);font-size:13px;font-weight:600;letter-spacing:.04em;text-transform:uppercase}
h1{font-size:28px;line-height:1.15;margin:4px 0 6px}
h2{font-size:21px;margin:30px 0 4px}
.sub{color:var(--sub);font-size:15px;margin:0 0 10px}
.saved{background:var(--warnbg);color:var(--warn);border-radius:12px;padding:10px 12px;font-size:14px;margin:12px 0}
nav{display:flex;flex-wrap:wrap;gap:6px;margin:14px 0 0}
nav a{background:var(--card);color:var(--text);text-decoration:none;border-radius:980px;padding:7px 13px;font-size:14px;border:1px solid var(--line)}
.card{background:var(--card);border-radius:16px;overflow:hidden}
.row{display:flex;gap:12px;padding:13px 14px;border-top:1px solid var(--line)}
.row:first-child{border-top:0}
.k{flex:0 0 26px;font-size:20px;font-weight:700;color:var(--sub);text-align:center}
.b{flex:1;min-width:0}
.t{font-weight:650;font-size:18px}
.d{font-size:16px}
.s{color:var(--sub);font-size:14px}
.tag{display:inline-block;border-radius:980px;padding:2px 9px;font-size:12px;font-weight:600;vertical-align:middle;white-space:nowrap}
.good{background:var(--goodbg);color:var(--good)}.warn{background:var(--warnbg);color:var(--warn)}.need{background:var(--needbg);color:var(--need)}
.tiles{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.tile{background:var(--card);border-radius:14px;padding:12px}
.tile b{display:block;font-size:22px}
.tile span{color:var(--sub);font-size:13px}
.note{color:var(--sub);font-size:14px;margin:8px 2px 0}
"""


def _slug(t):
    return t["date"] + "-" + (re.sub(r"[^a-z0-9]+", "-", (t["name"] or "tournament").lower()).strip("-") or "tournament")[:50]


def _join(*parts):
    return " · ".join(str(p) for p in parts if p)


def _lb(v):
    return "Unknown" if v is None else f"{v:.2f} lb"


def _day(s, year=True):
    d = units.parse_date(s)
    return s if d is None else d.strftime("%a, %b ") + str(d.day) + (d.strftime(", %Y") if year else "")


def rod_line(rod):
    """One line for a rod's specs, using only what was entered."""
    lb = rod.get("line_lb")
    line = " ".join(x for x in (f"{lb:g} lb" if lb is not None else None, rod.get("line_type")) if x)
    return " · ".join(x for x in (rod.get("rod_length"), " ".join(x for x in (rod.get("power"), rod.get("action")) if x), rod.get("reel"), rod.get("gear_ratio"), line) if x)


def page(c, saved_at=None):
    """The whole page for one card from mine.card()."""
    saved_at = saved_at or datetime.now()
    saved = saved_at.strftime("%a, %b ") + f"{saved_at.day}, {saved_at.year} at " + saved_at.strftime("%I:%M %p").lstrip("0")
    out, secs = [], []

    def sec(anchor, title, sub=None):
        secs.append((anchor, title.rstrip(".")))
        out.append(f'<h2 id="{anchor}">{h(title)}</h2>' + (f'<p class="sub">{h(sub)}</p>' if sub else ""))

    # --- conditions
    f = c.get("forecast")
    sec("conditions", "Conditions")
    if f:
        k = f["conditions"]
        tiles = [("Sky", k.get("sky"), "forecast model"),
                 ("Air", k.get("air_low_f") is not None and f"{k['air_low_f']} to {k['air_high_f']} F", "forecast model"),
                 ("Wind", k.get("wind_mph") is not None and f"{k['wind_mph']} mph", "forecast model; reads low on open water"),
                 ("Water", k.get("water_f") is not None and f"about {k['water_f']} F", "estimated from air temperature"),
                 ("Lake level", k.get("lake_ft") is not None and f"{k['lake_ft']} ft", "gauge, measured" + (f"; {k['lake_trend']}" if k.get("lake_trend") else "")),
                 ("Front", k.get("front") and k["front"].replace("_", " "), "inferred from forecast air temperature")]
        out.append('<div class="tiles">' + "".join(f'<div class="tile"><span>{h(a)}</span><b>{h(str(b))}</b><span>{h(n)}</span></div>' for a, b, n in tiles if b) + "</div>")
        out.append(f'<p class="note">Forecast checked {h(_day(f["taken_on"]))}. The plan below is matched on it.'
                   + (f' Changed since {h(_day(f["since"], False))}: {h(". ".join(f["changes"]))}.' if f.get("changes") else "") + "</p>")
    else:
        out.append(f'<p class="note">No forecast yet. It is checked once the tournament is within {h(str(c["forecast_window_days"]))} days. '
                   f'Until then this plan is matched on time of year ({h(c["season"])}, {h(c["moon"])}).</p>')

    E = c.get("edge") or {}
    W = E.get("wind")
    if W:
        sec("wind", "Wind by area", f"Wind from the {W['from']}" + (f", {W['mph']} mph" if W.get("mph") is not None else "") + ". From each place's side of the lake.")
        names = {"onto": "Blows onto", "lee": "In the lee", "along": "Runs along", "open": "Middle of the lake"}
        out.append('<div class="card">' + "".join(
            f'<div class="row"><div class="b"><div class="t">{names[k]}</div><div class="d">{h(", ".join(p["name"] for p in W["groups"][k]))}</div>'
            f'<div class="s">{h(W["reading"][k])}</div></div></div>' for k in ("onto", "lee", "along", "open") if W["groups"][k]) + "</div>")
        out.append(f'<p class="note">{h(W["caveat"])}</p>')
    F = E.get("flows")
    if F or E.get("sprays") or E.get("satellite"):
        sec("water", "Water and spraying")
        if F:
            out.append('<div class="card">' + "".join(
                f'<div class="row"><div class="b"><div class="t">{h(x["label"])}</div><div class="d">{x["cfs"]:,} cfs, last 7 days'
                + (f' ({x["trend"]} from {x["week_before_cfs"]:,})' if x.get("trend") else "") + "</div></div></div>" for x in F["sites"]) + "</div>")
            out.append(f'<p class="note">{h(F["reading"])} Readings through {h(_day(F["through"], False))}. {h(F["note"])}</p>')
        Z = E.get("satellite")
        if Z:
            out.append('<div class="card">' + "".join(
                f'<div class="row"><div class="b"><div class="t">{h(x["region"])}</div><div class="d">{h(_join("turbidity " + str(x["fnu"]) + " FNU" + (" (" + x["clarity"] + ")" if x.get("clarity") else ""), "algae index " + str(x["ndci"]) + (" (" + x["algae"] + ")" if x.get("algae") else "")))}</div>'
                f'<div class="s">Image of {h(_day(x["date"], False))}</div></div></div>' for x in Z["regions"]) + "</div>")
            out.append('<p class="note">Clarity and algae are estimates from satellite images of open lake, not samples, and not the marsh edges.</p>')
        for x in E.get("sprays") or []:
            out.append(f'<p class="note"><b>Plant control:</b> {h(_join(x["area"], _day(x["start_date"], False), str(x["acres"]) + " acres" if x.get("acres") is not None else None, x.get("plants"), x.get("method")))}.</p>')

    # --- targets
    b = c.get("benchmark") or {}
    sec("targets", "Weight to aim for")
    tiles = []
    for label, x in (("To win", b.get("winning")), ("Co-angler win", b.get("coangler"))):
        if x:
            tiles.append(f'<div class="tile"><span>{label}, median</span><b>{_lb(x["median_lb"])}</b><span>{_lb(x["min_lb"])} to {_lb(x["max_lb"])} · {x["events"]} event{"s" if x["events"] != 1 else ""}{", small sample" if x["events"] < 5 else ""}</span></div>')
        else:
            tiles.append(f'<div class="tile"><span>{label}</span><b>Unknown</b><span>no past result on record</span></div>')
    out.append('<div class="tiles">' + "".join(tiles) + "</div>")
    if b.get("basis"):
        out.append(f'<p class="note">From {h(b["basis"])}. One-day and multi-day weights are never mixed.</p>')
    cash = (E.get("cash") or {}).get("groups") or []
    if cash:
        rows = []
        for g in cash:
            cells = []
            for n in (3, 5, 10):
                p = g["places"].get(n)
                if p:
                    cells.append(f'{n}th {_lb(p["median_lb"])}'.replace("3th", "3rd") + (f' ({p["events"]})' if p["events"] < 5 else ""))
            rows.append(f'<div class="row"><div class="b"><div class="t">{h(g["division"])}, {g["days"]}-day</div><div class="d">{h(" · ".join(cells))}</div>'
                        + (f'<div class="s">Prize money listed to place {h(str(g["prize_listed_to"]["median_place"]))} (median)</div>' if g.get("prize_listed_to") else "")
                        + "</div></div>")
        out.append('<h3>To place</h3><div class="card">' + "".join(rows) + f'</div><p class="note">Median weight at each place. {h(E["cash"]["note"])}</p>')
    C = E.get("usual")
    if C:
        fy = C["front_years"]
        near = sum(p["years"] for p in C["front_phase"] if p["key"] in ("front", "after1", "after2", "after3"))
        rows = [("Air", f'{C["air_low_f"]["median"]} to {C["air_high_f"]["median"]} F usual low to high'),
                ("Wind", f'{C["wind_mph"]["median"]} mph usual; 15 or more on {round(C["wind_mph"]["share_15"] * 100)}% of days'),
                ("Fronts", f"{near} of {fy} years had a front on the day or the 3 days before")]
        if C.get("lake"):
            L = C["lake"]
            rows.append(("Lake", f'{L["median_ft"]:.2f} ft usual ({L["low_ft"]} to {L["high_ft"]})' + (f'; now {L["latest"]["ft"]} ft' if L.get("latest") else "")))
        W = E.get("water_temp")
        if W and W.get("same_weeks"):
            rows.append(("Water", f'{round(W["same_weeks"]["median_f"])} F usual surface (satellite); latest {round(W["temp_f"])} F on {W["date"]}'))
        sec("usual", "Usual for the date", f'{C["window"]}, {C["years"]}. Modelled weather; fronts inferred.')
        out.append('<div class="card">' + "".join(f'<div class="row"><div class="b"><div class="t">{h(k)}</div><div class="d">{h(v)}</div></div></div>' for k, v in rows) + "</div>")
    R = E.get("runup")
    if R and R.get("days"):
        sec("runup", "The week before", (f'{R["label"]} ({R["air_vs_normal_f"]:+} F), {R["fronts"]} front(s).' if R.get("complete") else "As far as it is known.")
            + (f' This date: {R["phase"]["label"].lower()}.' if R.get("phase") else ""))
        out.append('<div class="card">' + "".join(
            f'<div class="row"><div class="b"><div class="t">{h(d["date"])}{" · front" if d["front"] else ""}{" · forecast" if d["forecast"] else ""}</div>'
            f'<div class="d">{round(d["t_mean"])} F mean, normal {round(d["normal"])} F</div></div></div>' for d in R["days"]) + "</div>")
    T = E.get("timing")
    if T and T["focus"]["tournaments"]:
        F, sp = T["focus"], T["focus"]["split"]
        sec("timing", "When they bit", f"{c['season']} reports: {F['tournaments']} tournaments say when the good bite came.")
        out.append('<div class="card">' + "".join(
            f'<div class="row"><div class="b"><div class="t">{h(w["label"])}</div><div class="d">{w["tournaments"]} of {F["tournaments"]} tournaments</div></div></div>'
            for w in F["windows"]) + "</div>")
        big = T["big_fish"]
        out.append(f'<p class="note">Early only (before 11): {sp["early_only"]}; later only: {sp["later_only"]}; both: {sp["both"]}. '
                   f'Big fish, all seasons: ' + h(", ".join(f'{w["label"].lower()} {w["tournaments"]}' for w in big["windows"])) + '. Read from the words of the reports.</p>')
    M = E.get("sun_moon")
    if M:
        per = [f'{p["kind"]} {p["from"]} to {p["to"]}' for p in M["periods"] if p["in_fishing_hours"]]
        sec("sunmoon", "Sun and moon", "Calculated for the middle of the lake.")
        out.append('<div class="card">' + "".join(f'<div class="row"><div class="b"><div class="t">{h(k)}</div><div class="d">{h(v)}</div></div></div>' for k, v in (
            ("Sun", f'up {M["sunrise"]}, down {M["sunset"]}'), ("Moon", f'rises {M["moonrise"] or "not today"}, sets {M["moonset"] or "not today"}'),
            ("Solunar", ", ".join(per) or "none in fishing hours"))) + "</div>")
        out.append('<p class="note">Reported bite times on this lake fell in solunar periods no more often than chance.</p>')
    D = E.get("depths")
    if D and any(x.get("now_ft") for x in D["spots"]):
        sec("depth", "Past spots at this level", f'Reported depths moved to {D["level_ft"]:.2f} ft. Calculated; bottoms change.')
        out.append('<div class="card">' + "".join(
            f'<div class="row"><div class="b"><div class="t">{h(x["area"] or "Area not named")}: {x["now_ft"][0]:g}' + (f' to {x["now_ft"][1]:g}' if x["now_ft"][1] != x["now_ft"][0] else "")
            + f' ft now</div><div class="d">{x["then_ft"][0]:g}' + (f' to {x["then_ft"][1]:g}' if x["then_ft"][1] != x["then_ft"][0] else "")
            + f' ft at {x["lake_then_ft"]:.2f} ft lake, {h(_day(x["date"], False))}, {x["date"][:4]}</div></div></div>' for x in D["spots"] if x.get("now_ft")) + "</div>")
    A = E.get("areas_level")
    if A and A.get("band"):
        lean = [a for a in A["areas"] if a["lean"]]
        if lean:
            sec("arealevel", "Areas at this lake level", f'{A["band"]}: tournaments that named each area at this level.')
            out.append('<div class="card">' + "".join(f'<div class="row"><div class="b"><div class="t">{h(a["area"])}</div><div class="d">{h(a["lean"])}: {a["here"]} of '
                                                      f'{next(b["of"] for b in a["by_band"] if b["band"] == A["band"])} here, {a["tournaments"]} in all</div></div></div>' for a in lean) + "</div>")
    SP = E.get("spawn")
    if SP and SP.get("months"):
        mo = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        sec("spawn", "The spawn", "Tournaments whose reports mention each stage, by month.")
        out.append('<div class="card">' + "".join(
            f'<div class="row"><div class="b"><div class="t">{mo[m["month"] - 1]}</div><div class="d">prespawn {m["Prespawn"]}, spawning or beds {m["Spawning"]}, '
            f'postspawn {m["Postspawn"]} of {m["tournaments"]}</div></div></div>' for m in SP["months"] if m["month"] in (12, 1, 2, 3, 4)) + "</div>")
    CO = E.get("coangler")
    if CO and (CO.get("near") or CO.get("all")):
        S = CO.get("near") or CO["all"]
        pd = S["per_day"]
        sec("coangler", "What the back seat weighed", f'Co-angler results, {S["tournaments"]} tournaments around this month, per day.')
        out.append('<p class="note">' + h("; ".join(x for x in (f'won {pd[1]:.2f} lb' if 1 in pd else None, f'3rd {pd[3]:.2f}' if 3 in pd else None,
                                                             f'5th {pd[5]:.2f}' if 5 in pd else None,
                                                             f'average fish {S["avg_fish_lb"]:.2f} lb' if S.get("avg_fish_lb") else None) if x))
                   + '. Results list only the top finishers.</p>')
    CL = E.get("colors")
    if CL and CL.get("overall"):
        top = sorted(CL["overall"], key=lambda f: -f["share"])[:3]
        sec("color", "Color", f'{CL["tournaments"]} tournaments name a color.')
        out.append('<p class="note">' + h(", ".join(f'{f["family"]} {round(f["share"] * 100)}%' for f in top))
                   + '. ' + h(next((f'{f["family"]} by {sp["label"].lower()}: a hint, likely chance among {CL["tests"]} tests.'
                                    for sp in CL["splits"] for f in sp["families"] if f["verdict"] in ("holds", "hint")),
                                   "Water clarity and sky made no difference beyond chance in these records.")) + '</p>')
    B = E.get("big_bass")
    if B and (B.get("season") or B.get("all")):
        S = B.get("season") or B["all"]
        ww = {w["lb"]: w["share"] for w in S["would_win"]}
        sec("bigbass", "Big bass pot", f'Heaviest fish of {S["tournaments"]} tournaments around this month.')
        out.append(f'<p class="note">Usual big bass {S["median_lb"]:.2f} lb ({S["low_lb"]:.2f} to {S["high_lb"]:.2f}). '
                   f'An 8 would have taken it {round(ww[8] * 100)}% of the time, a 9 {round(ww[9] * 100)}%, a 10 {round(ww[10] * 100)}%.</p>')
    R = E.get("recent")
    if R:
        sec("lately", "On the lake lately", f"Tournaments from {_day(R['from'], False)} to {_day(R['to'], False)}.")
        out.append('<div class="card">' + ("".join(
            f'<div class="row"><div class="b"><div class="t">{h(e["tournament"])}</div><div class="d">{h(_join(_day(e["start_date"], False), e.get("winner"), _lb(e["winning_weight_lb"]) if e.get("winning_weight_lb") is not None else None))}</div>'
            f'<div class="s">{h(", ".join(e["techniques"]) or "No bait report")}</div></div></div>' for e in R["events"]) or '<div class="row"><div class="b">No results on record in that window.</div></div>') + "</div>")

    # --- the user's own lineup, when one is saved
    if c.get("my_lineup"):
        sec("setups", "Your seven setups", "What you chose to tie on each rod. Your own lineup, not a ranking.")
        out.append('<div class="card">' + "".join(
            f'<div class="row"><div class="k">{r["slot"]}</div><div class="b"><div class="t">{h(r["technique"] or r["bait"] or "Rod " + str(r["slot"]))}</div>'
            f'<div class="d">{h(_join(r["bait"] if r["technique"] else None, r["color"], r["weight"]) or "No bait detail entered")}</div>'
            + (f'<div class="s">{h(_join(r["rod"]["name"], rod_line(r["rod"])))}</div>' if r["rod"]["name"] or rod_line(r["rod"]) else "")
            + (f'<div class="s"><i>{h(r["notes"])}</i></div>' if r["notes"] else "") + "</div></div>" for r in c["my_lineup"]) + "</div>")

    # --- back seat
    bs = c["back_seat_plan"]
    sec("backseat", "From the back seat", ("Behind a boater: " + bs["style_label"].lower() + ".") if bs["style"] else "Boater's plan not set. Co-angler reports first.")
    rows = []
    for r in bs["rods"]:
        tag = {"fits": '<span class="tag good">Fits this boater</span>', "hard": '<span class="tag need">Hard behind this boater</span>'}.get(r["fit"], "")
        rows.append(f'<div class="row"><div class="k">{r["rank"]}</div><div class="b"><div class="t">{h(r["technique"])} {tag}</div>'
                    f'<div class="d">{h(_join(r["bait"], r["color"], r["weight"]) or "No bait detail reported")}</div>'
                    + (f'<div class="s">Retrieve: {h(r["retrieve"])}</div>' if r.get("retrieve") else "")
                    + (f'<div class="s"><i>{h(r["fit_note"])}</i></div>' if r.get("fit_note") else "")
                    + f'<div class="s">{h(_join(str(r["coangler_events"]) + " co-angler reports" if r["coangler_events"] else "no co-angler report", str(r["all_events"]) + " tournaments in all"))}</div></div></div>')
    out.append('<div class="card">' + "".join(rows) + "</div>")
    if bs["held_back"]:
        out.append('<p class="note"><b>Held back for this boater:</b> ' + h(" ".join(f'{x["technique"]} ({x["fit_note"]})' for x in bs["held_back"])) + "</p>")
    out.append(f'<p class="note">{h(bs["basis"])}</p>')
    O = E.get("own")
    if O and O["debriefs"]:
        sec("own", "Your own days", f"{len(O['debriefs'])} tournament debriefs. Your own evidence.")
        out.append('<div class="card">' + "".join(
            f'<div class="row"><div class="b"><div class="t">{h(b["technique"])}</div><div class="d">{b["keepers"]} keepers, {b["bites"]} bites in {b["tournaments"]} tournaments</div></div></div>'
            for b in O["baits"]) + "</div>")
        for d in [d for d in O["debriefs"] if d.get("change_next")][:3]:
            out.append(f'<p class="note"><b>{h(d["name"])}, change next time:</b> {h(d["change_next"])}</p>')

    # --- tackle
    tk = c.get("tackle")
    sec("tackle", "Tackle check")
    if tk:
        name = {"have": ("Have it", "good"), "substitute": ("Close substitute", "warn"), "need": ("Need", "need")}
        out.append(f'<p class="sub">{tk["have"]} you have, {tk["substitute"]} with a close substitute, {tk["need"]} to get.</p><div class="card">'
                   + "".join(f'<div class="row"><div class="b"><div class="t">{h(i["technique"])} <span class="tag {name[i["status"]][1]}">{name[i["status"]][0]}</span></div>'
                             + (f'<div class="d">Yours: {h("; ".join(i["yours"]))}</div>' if i["yours"] else "")
                             + (f'<div class="s">{h(i["note"])}</div>' if i.get("note") else "") + "</div></div>" for i in tk["items"]) + "</div>")
    else:
        out.append('<p class="note">No tackle entered yet. Add what you own under the Tackle tab in the app, then save this page again.</p>')

    # --- winners' rods
    sec("winners", "What winners reported", "Everyone's reports, mostly boaters. Useful for knowing what your boater is likely to throw.")
    out.append('<div class="card">' + "".join(
        f'<div class="row"><div class="k">{r["rank"]}</div><div class="b"><div class="t">{h(r["technique"])}</div>'
        f'<div class="d">{h(_join(r["bait"], r["color"], r["weight"]) or "No bait detail reported")}</div>'
        + (f'<div class="s"><i>{h(r["tip"])}</i></div>' if r.get("tip") else "")
        + f'<div class="s">{h(_join(str(r["events"]) + " tournaments", str(r["coangler_events"]) + " co-angler" if r.get("coangler_events") else None))}</div></div></div>'
        for r in c["rods"]) + "</div>")

    # --- areas
    if c.get("areas"):
        sec("areas", "Where past winners fished")
        out.append('<div class="card">' + "".join(
            f'<div class="row"><div class="b"><div class="t">{h(a["area"])}</div><div class="s">{a["events"]} tournaments · {h(", ".join(a["techniques"]))}</div></div></div>'
            for a in c["areas"]) + "</div>")

    # --- closest
    if c.get("closest"):
        sec("closest", "Closest past tournaments")
        rows = []
        for e in c["closest"]:
            cond = ", ".join(f'{k.lower()} {v["value"]}' for k, v in (e.get("conditions") or {}).items() if v and v.get("value"))
            rows.append(f'<div class="row"><div class="b"><div class="t">{h(e["tournament"])}</div>'
                        f'<div class="d">{h(_join(_day(e["start_date"]), e.get("winner"), _lb(e["winning_weight_lb"]) + (f" over {e["days"]} days" if (e.get("days") or 1) > 1 else "") if e.get("winning_weight_lb") is not None else None))}</div>'
                        f'<div class="s">{h(_join(str(e["match"]["score"]) + "% alike" if e.get("match") else None, cond))}</div></div></div>')
        out.append('<div class="card">' + "".join(rows) + "</div>")

    # --- same trail
    if c.get("same_trail"):
        sec("trail", "This trail before")
        out.append('<div class="card">' + "".join(
            f'<div class="row"><div class="b"><div class="d">{h(_join(_day(e["start_date"]), e.get("winner"), _lb(e["winning_weight_lb"]) if e.get("winning_weight_lb") is not None else "weight unknown"))}</div>'
            + (f'<div class="s">Co-angler win {_lb(e["coangler_winning_lb"])}</div>' if e.get("coangler_winning_lb") is not None else "") + "</div></div>"
            for e in c["same_trail"]) + "</div>")

    head = (f'<div class="eyebrow">{h(_day(c["date"]))}</div><h1>{h(c["name"] or "Tournament")}</h1>'
            f'<p class="sub">{h(_join("Launch: " + c["ramp"] if c.get("ramp") else "Launch not set", str(c["days"]) + "-day" if c.get("days") else None, c["season"], c["moon"]))}</p>'
            f'<div class="saved"><b>Saved copy.</b> Saved {h(saved)}. It does not update by itself and cannot be changed here; save it again from the app for a newer one.</div>'
            '<nav>' + "".join(f'<a href="#{a}">{h(t)}</a>' for a, t in secs) + "</nav>")
    foot = ('<p class="note" style="margin-top:34px">Rods and weights come from past tournament results and what anglers reported to the sources on file. '
            'Forecast, water temperature and boater-fit notes are labelled as modelled, estimated or suggested. Nothing here was filled in where a source was silent.</p>')
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{h(c["name"] or "Tournament")} · {h(c["date"])}</title>'
            f'<meta name="claude:search" content="A read-only bass tournament game plan page for a phone. It lists conditions, the weight to aim for, ranked rods for the back seat with bait, color and weight, a tackle check, where past winners fished and the closest past tournaments. A saved fishing cheat sheet with jump links, in light or dark.">'
            f'<style>{CSS}</style></head><body><main>{head}{"".join(out)}{foot}</main></body></html>')


def build_one(con, tid, today=None):
    t = con.execute("SELECT * FROM my_tournaments WHERE id=?", (tid,)).fetchone()
    if t is None:
        raise ValueError("No such tournament")
    t = dict(t)
    return _slug(t) + ".html", page(mine.card(con, t, today or date.today()))


def write_all(con, today=None, out_dir=None):
    """Write one page per upcoming tournament. Pages for tournaments that have passed or been removed are left alone."""
    today = today or date.today()
    out_dir = out_dir or OUT
    os.makedirs(out_dir, exist_ok=True)
    written = []
    for t in db.rows(con, "SELECT id FROM my_tournaments WHERE date>=? ORDER BY date", (today.isoformat(),)):
        name, html = build_one(con, t["id"], today)
        path = os.path.join(out_dir, name)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(html)
        written.append(path)
    return written
