"""When the fish bit: time-of-day mentions pulled from the reports on file, sorted into four windows of the
tournament day, and grouped by season and conditions. Every reading keeps the words it came from, so a wrong
reading can be seen. A passage with no fish or bite in it (takeoff and weigh-in times) is ignored."""
import re
from collections import defaultdict

from . import analysis, db

WINDOWS = [("early", "Launch to 9", 0, 9), ("mid", "9 to 11", 9, 11), ("midday", "11 to 1", 11, 13), ("late", "1 to weigh-in", 13, 24)]
WIN_LABEL = {k: lab for k, lab, _, _ in WINDOWS}

CLOCK = re.compile(r"\b(\d{1,2})(?::(\d\d))?\s*(a\.?\s?m\b\.?|p\.?\s?m\b\.?|o'?clock)|\b(noon|mid-?day)\b|\baround (\d{1,2})(?::(\d\d))?\b(?! ?(?:lb|pounds|ounces|oz|feet|ft|fish|bass|teams|boats|-|\d))", re.I)
FISHY = re.compile(r"\b(fish|bass|bite|bites|bit|caught|catch|limit|kicker|pounder|keepers?|culled|weigh fish|lb|bag|strikes?|blow-?ups?|lost)\b", re.I)
WORDS = [  # phrase, window(s) it points to; the more specific phrases first
    (r"first (light|hour|two hours|thing|half[- ]hour)|at (daylight|dawn|first light)|early in the morning|early morning", ["early"]),
    (r"late morning", ["mid"]),
    (r"once the sun (was up|came out|got up|rose)|as the sun (rose|came up|got up)|after the sun (warmed|came out|got up)", ["mid", "midday", "late"]),
    (r"last (hour|two hours|few hours|\d+ minutes|half[- ]hour)|late in the day|end of the day", ["late"]),
    (r"\bafternoon\b", ["late"]),
    (r"\bmorning\b", ["early", "mid"]),
    (r"\bearly\b(?! (spawn|prespawn|season|week|practice|in the week|march|april|february|january|december|wave))", ["early"]),
]
EXCLUDE = re.compile(r"scales|weigh-?in|weighed in|take-?off|blast-?off|safe light|engine|penalty|came in early|launch|check-?in", re.I)
BAD = re.compile(r"\b(slow|tough|no fish|nothing|shut off|muddied|abandoned|quit)\b", re.I)
FADE = re.compile(r"\b(died|faded|slowed|shut off|quit|was over|over)\b", re.I)
RANGE = re.compile(r"\b(\d{1,2})(?::(\d\d))?\s*(a\.?\s?m\.?|p\.?\s?m\.?)?\s*(?:-|\u2013|to)\s*(\d{1,2})(?::(\d\d))?\s*(a\.?\s?m\b\.?|p\.?\s?m\b\.?)", re.I)
BIG = re.compile(r"\b(big bass|kicker|biggest|big fish|big ones|bigger|better fish|larger fish|\d+(\.\d+)? ?lb|\d-pounders?|pounders?|[4-9]s\b|\d+-\d+\b)", re.I)


def _hour(m):
    if m.group(4):
        return 12.0
    if m.group(5):
        h = int(m.group(5)) + (int(m.group(6)) / 60 if m.group(6) else 0)
        return h if h >= 6 else h + 12             # "around 2" in a fishing day is the afternoon
    h, mins, suf = int(m.group(1)), m.group(2), m.group(3).lower().replace(" ", "").replace(".", "")
    h = h % 12 + (12 if suf.startswith("p") else 0) if suf[0] in "ap" else (h if h >= 6 else h + 12)
    return h + (int(mins) / 60 if mins else 0)


def _win(h):
    return next(k for k, _, lo, hi in WINDOWS if lo <= h < hi)


def _clauses(text):
    return [c.strip() for c in re.split(r";|\s\|\s|(?<=[a-z0-9)])\. (?=[A-Z])", text or "") if c.strip()]


def _parts(clause):
    """A clause split where it turns ("small fish early, the big ones late"), so each part keeps its own time and fish."""
    return [p.strip() for p in re.split(r",\s*(?:then\s+|but\s+|and then\s+)?|\s+but\s+|\s+then\s+|\s+that\s+(?=improved|picked|got|turned)", clause) if p.strip()]


def _sfx(x):
    return (x or "").lower().replace(" ", "").replace(".", "")


def _range_hours(m):
    h1, m1, s1, h2, m2, s2 = m.groups()
    b = int(h2) % 12 + (12 if _sfx(s2).startswith("p") else 0) + (int(m2) / 60 if m2 else 0)
    if s1:
        a = int(h1) % 12 + (12 if _sfx(s1).startswith("p") else 0)
    else:
        a = int(h1) % 12 + (12 if _sfx(s2).startswith("p") and int(h1) % 12 + 12 <= b else 0)
    return a + (int(m1) / 60 if m1 else 0), b


def read(text):
    """What one clause says about when fish were biting: a list of readings, each with the windows it points to,
    how it was read, and the words it came from. Empty when it says nothing usable."""
    out = []
    if not FISHY.search(text) or EXCLUDE.search(text):
        return out
    parts = _parts(text)
    for part in parts:
        _read_part(part, text, out)
    # "big bass 7.13 lb, about 1:30 pm": the size and the time sit in different parts of one clause
    if len(out) == 1 and not out[0]["big"] and any(BIG.search(p) for p in parts):
        out[0]["big"] = True
    return out


def _read_part(part, text, out):
    """Readings from one part of a clause, appended to out."""
    if True:
        big = bool(BIG.search(part))
        bad = BAD.search(part)
        rng = [m for m in RANGE.finditer(part)]
        if rng:
            for m in rng:
                a, b = _range_hours(m)
                if not (6 <= a < b <= 17):
                    continue
                if bad:
                    continue                                # "9:30 to 11 with nothing": no bite to place
                before = part[:m.start()]
                if re.search(r"\buntil\s*(about\s*)?$", before, re.I):
                    wins, how = [k for k, _, lo, hi in WINDOWS if hi > a], f"good from about {_clock(a)}"
                else:
                    wins, how = [k for k, _, lo, hi in WINDOWS if lo < b and hi > a], f"{_clock(a)} to {_clock(b)}"
                out.append({"windows": wins, "how": how, "kind": "range", "part": part, "big": big})
            return
        times = [(m, _hour(m)) for m in CLOCK.finditer(part)]
        times = [(m, h) for m, h in times if 6 <= h <= 17]
        if times:
            for m, h in times:
                before = part[:m.start()]
                if re.search(r"\b(died|faded|slowed|shut off|quit|over)\s*(about|around|by|before)?\s*$", before, re.I) or \
                   (re.search(r"\b(by|before)\s*(about\s*)?$", before, re.I) and not re.search(r"\b(no|nothing|only|until)\b", before, re.I)):
                    out.append({"windows": [k for k, _, lo, hi in WINDOWS if lo < h], "how": f"good before {_clock(h)}", "kind": "before", "part": part, "big": big})
                elif re.search(r"\b(until|from|after|after a)\s*(about\s*)?$", before, re.I) or \
                        re.search(r"\bhad (one|two|three|four|\d) (fish|bass|keepers?)\s*(at|by)\s*(about\s*)?$", before, re.I) or \
                        re.search(r"\b(left|with one fish)\b", part, re.I) and re.search(r"\bcaught the rest\b", text, re.I):
                    out.append({"windows": [k for k, _, lo, hi in WINDOWS if hi > h], "how": f"good from about {_clock(h)}", "kind": "after", "part": part, "big": big})
                elif re.search(r"\b(picked up|turned on|improved|got better)\b", part, re.I):
                    out.append({"windows": [k for k, _, lo, hi in WINDOWS if hi > h], "how": f"improved about {_clock(h)}", "kind": "after", "part": part, "big": big})
                elif bad:
                    continue
                else:
                    out.append({"windows": [_win(h)], "how": f"about {_clock(h)}", "kind": "at", "part": part, "big": big})
            return
        rest = part
        for pat, wins in WORDS:
            m = re.search(pat, rest, re.I)
            if not m:
                continue
            phrase = m.group(0).lower()
            rest = rest[:m.start()] + " " * len(m.group(0)) + rest[m.end():]       # "late morning" is not also "morning"
            near = part[max(0, m.start() - 25): m.end() + 25]
            fade_before = re.search(r"(died|faded|slowed|shut off|quit|over)\s+(by|before)\s+$", part[:m.start()], re.I)
            if fade_before:
                first = min(WINDOWS.index(next(w for w in WINDOWS if w[0] == k)) for k in wins)
                good = [k for k, *_ in WINDOWS[:first]] or ["early"]
                out.append({"windows": good, "how": f"good until {phrase}, then faded", "kind": "before", "part": part, "big": big})
            elif BAD.search(near) or FADE.search(near) and re.search(r"(faded|died|slowed|shut off)\s+" + re.escape(m.group(0)), part, re.I):
                out.append({"windows": [k for k, *_ in WINDOWS if k not in wins], "how": f"slow {phrase}", "kind": "not", "part": part, "big": big})
            else:
                out.append({"windows": wins, "how": phrase, "kind": "word", "part": part, "big": big})


def _clock(h):
    hh, mm = int(h), round((h - int(h)) * 60)
    return f"{(hh - 1) % 12 + 1}{':%02d' % mm if mm else ''} {'am' if hh < 12 else 'pm'}"


def mentions(con):
    """Every usable time-of-day reading in the reports, with its tournament and source words."""
    events = {e["event_id"]: e for e in analysis.load_events(con) if e["evidence_class"] == "tournament"}
    out = []
    srcs = [("bait_patterns", "evidence", "angler"), ("bait_patterns", "retrieve", "angler"), ("conditions", "summary", None),
            ("conditions", "context", None), ("locations", "limitation", None), ("events", "notes", None)]
    seen = set()
    for table, col, who in srcs:
        extra = f", {who}" if who else ""
        tech = ", technique, model" if table == "bait_patterns" else ""
        for r in db.rows(con, f"SELECT event_id, {col} AS text{extra}{tech} FROM {table} WHERE {col} IS NOT NULL"):
            e = events.get(r["event_id"])
            if not e:
                continue
            for c in _clauses(r["text"]):
                key = (r["event_id"], c.lower())
                if key in seen:
                    continue
                seen.add(key)
                for x in read(c):
                    if not x["windows"]:
                        continue
                    big = x.pop("big")
                    out.append({"event_id": e["event_id"], "date": e["start_date"], "season": e["season"], "tournament": e["tournament"],
                                "co_angler": bool(re.search(r"co-?angler|non-?boater", (r.get("angler") or "") + " " + c, re.I)), "clause": c,
                                "big_fish": big, "technique": analysis.technique_group(r["technique"], r["model"]) if tech else None,
                                "words": c, "source": f"{table}.{col}", **x,
                                "sky": (e["cond"].get("sky") or [None])[0], "front": e["front_reported"][0] if e["front_reported"] else (e["front_inferred"] or None),
                                "wind_mph": (e["cond"].get("wind_mph") or [None])[0]})
    return out


def _tally(ms):
    """Per window: how many tournaments had a reading pointing there. A tournament counts once per window."""
    by = defaultdict(set)
    for m in ms:
        for w in m["windows"]:
            by[w].add(m["event_id"])
    n = len({m["event_id"] for m in ms})
    return {"tournaments": n, "windows": [{"key": k, "label": lab, "tournaments": len(by[k]), "share": round(len(by[k]) / n, 2) if n else 0}
                                          for k, lab, *_ in WINDOWS]}


def _early_late(ms):
    """Did the good bite come early (before 11) or later? Each tournament is counted once: early, later, or both."""
    ev = defaultdict(set)
    for m in ms:
        ev[m["event_id"]].update("early" if w in ("early", "mid") else "later" for w in m["windows"])
    c = defaultdict(int)
    for s in ev.values():
        c["both" if len(s) == 2 else next(iter(s))] += 1
    return {"early_only": c["early"], "later_only": c["later"], "both": c["both"], "tournaments": len(ev)}


def report(con, season=None, sky=None, ms=None):
    ms = mentions(con) if ms is None else ms
    big = [m for m in ms if m["big_fish"]]
    seasons = {}
    for s in ("Winter", "Spring", "Summer", "Fall"):
        sm = [m for m in ms if m["season"] == s]
        if sm:
            seasons[s] = {**_tally(sm), "split": _early_late(sm)}
    by_sky = {}
    for k in ("Sunny", "Partly cloudy", "Cloudy"):
        sm = [m for m in ms if m["sky"] == k]
        if sm:
            by_sky[k] = {**_tally(sm), "split": _early_late(sm)}
    by_wind = {}
    for lab, lo, hi in (("Under 8 mph", 0, 8), ("8 to 12 mph", 8, 12), ("12 mph and up", 12, 99)):
        sm = [m for m in ms if m["wind_mph"] is not None and lo <= m["wind_mph"] < hi]
        if sm:
            by_wind[lab] = {**_tally(sm), "split": _early_late(sm)}
    focus = [m for m in ms if (season is None or m["season"] == season)]
    return {"all": {**_tally(ms), "split": _early_late(ms)}, "seasons": seasons, "sky": by_sky, "wind": by_wind,
            "big_fish": {**_tally(big), "times": sorted(({"event_id": m["event_id"], "how": m["how"], "words": m["words"], "date": m["date"]}
                                                       for m in big), key=lambda x: x["date"] or "")},
            "co_angler": {**_tally([m for m in ms if m["co_angler"]]), "split": _early_late([m for m in ms if m["co_angler"]])},
            "focus": {"season": season, **_tally(focus), "split": _early_late(focus),
                      "quotes": [{k: m[k] for k in ("event_id", "date", "tournament", "words", "how", "windows", "co_angler", "big_fish", "technique")}
                                 for m in sorted(focus, key=lambda m: m["date"] or "", reverse=True)]},
            "windows": [[k, lab] for k, lab, *_ in WINDOWS],
            "basis": "Read from the words of the reports on file: clock times where given, otherwise words like 'first hour' or "
                     "'afternoon'. Each reading keeps its words. Reported, not measured; writers mention memorable moments, "
                     "so big fish and turning points are over-represented. Counts are tournaments, not fish."}
