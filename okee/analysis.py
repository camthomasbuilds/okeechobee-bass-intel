import re
"""Filterable summaries of tournament evidence. Personal logs are never mixed in here.

Counts are unique events, not rows. Winning weights are compared only within the
same day-count (one-day vs multi-day) and format class (team vs individual)."""
import statistics

from . import units
from .db import rows

SMALL_SAMPLE = 5
GROUPS = ["season", "month", "tournament", "trail", "format", "division", "technique", "bait",
          "color", "cover", "area", "conditions", "front", "moon", "wind", "wind_speed", "lake_level", "lake_trend", "sky", "water_temp"]


# Reported wording is kept in the database; these only decide which rows are counted together.
TECHNIQUES = [
    ("Swim jig", r"swim ?jig"), ("Bladed jig", r"jack ?hammer|chatter ?bait|bladed|vibrating jig|thunder cricket|shaker blade"),
    ("Spinnerbait", r"spinner ?bait|ninja spin"), ("Lipless crankbait", r"lipless|rat-?l-?trap|red eye shad|rattle ?bait|rattl'?n vibe|one knocker|hard knocker|\btrap\b"),
    ("Crankbait", r"crank|square ?bill"), ("Soft jerkbait", r"fluke|soft jerk ?bait|twitch ?bait|super twitch"), ("Jerkbait", r"jerk ?bait"),
    ("Forward-sonar minnow", r"jighead minnow|damiki|forward-facing"),
    ("Swimming worm", r"speed ?worm|burner worm|swimming worm|swim worm|ribbon ?tail|paddle ?tail worm|mega[- ]?vibe|big bopper"),
    ("Swimbait", r"big ez|swim ?bait|glide ?bait|skinny dipper|ez swimmer|ez vibez"), ("Frog", r"frog|toad"),
    ("Topwater", r"top ?water|spook|walking bait|buzz ?bait|popper|prop ?bait|wake ?bait"),
    ("Punching", r"punch"),
    ("Flipping and pitching", r"flip|pitch|d[- ]?bomb|creature|beaver|craws?\b|\bbug\b|brush hog|mega ?daddy|why not|ugly otter|bb cricket|flappin|muskrat"),
    ("Stick worm", r"senko|fat ace|gambler ace|stick ?worm|stick ?bait|stik-o|ocho|zinkerz|zlinky|shim-e-stick|stickz|big stick|super stick|\bgeneral\b|wacky|dinger"),
    ("Grub", r"\bgrub\b"), ("Finesse", r"finesse|(?<!power )\bned\b|neko|drop ?shot|shaky|power ?shot|free rig"), ("Carolina rig", r"carolina"),
    ("Jig (flipped or cast)", r"(?<!swim )(?<!bladed )(?<!vibrating )(?<!swinging swim )\bjigs?\b(?! ?head| trailer)"),
    ("Worm (type not stated)", r"\bworms?\b"), ("Texas rig (bait type not stated)", r"texas"),
]
# A group on the left is not counted when the same wording already matched one on the right.
TECHNIQUE_YIELDS = {
    "Topwater": ("Frog",), "Jerkbait": ("Soft jerkbait",), "Crankbait": ("Lipless crankbait",), "Swimbait": ("Forward-sonar minnow",),
    "Worm (type not stated)": ("Stick worm", "Swimming worm", "Finesse", "Carolina rig"),
    "Jig (flipped or cast)": ("Swim jig", "Bladed jig", "Forward-sonar minnow"),
    "Texas rig (bait type not stated)": ("Stick worm", "Swimming worm", "Swimbait", "Flipping and pitching", "Punching", "Worm (type not stated)", "Soft jerkbait"),
}
UNNAMED = r"not (specified|reported|stated|named|given|in snippet)|brand not|make not|model not|unnamed|^other$|^none$"

# Same bait under different spellings. First match in each part of the reported text wins.
BAITS = [
    ("Z-Man Evergreen ChatterBait JackHammer", r"jack ?hammer"), ("Z-Man Original ChatterBait", r"original chatter ?bait"),
    ("ChatterBait (model not named)", r"chatter ?bait"), ("Strike King Thunder Cricket", r"thunder cricket"),
    ("Yamamoto Senko", r"yamamoto.*senko"), ("Senko (brand not stated)", r"senko(?!-style)"), ("Gambler Fat Ace", r"fat ace"), ("Gambler Ace", r"gambler ace"),
    ("Gambler Big EZ", r"big ez"), ("Gambler EZ Swimmer", r"ez swimmer"), ("Gambler EZ Vibez", r"ez vibez"),
    ("Gambler Burner Craw", r"burner craw"), ("Gambler Burner Worm", r"burner worm"), ("Gambler Why Not", r"why not"),
    ("Gambler BB Cricket", r"bb cricket"), ("Gambler Ugly Otter", r"ugly otter"), ("Gambler Mega Daddy", r"mega ?daddy"),
    ("Gambler Popping Frog", r"gambler popping frog"), ("SPRO Bronzeye Poppin' Frog", r"bronzeye|spro.*(frog|pop)"),
    ("Reaction Innovations Sweet Beaver", r"sweet beaver|reaction (innovations )?(black and blue )?beaver"),
    ("Reaction Innovations Spicy Beaver", r"spicy beaver"), ("Reaction Innovations Skinny Dipper", r"skinny dipper"),
    ("Medlock Jig", r"medlock"), ("Zoom Magnum UltraVibe Speed Worm", r"magnum (ultra ?vibe )?speed worm|magnum ultra ?vibe"),
    ("Zoom Speed Worm", r"zoom (uv |ultra ?vibe )?speed worm"), ("Speed worm (brand not named)", r"speed ?worm"),
    ("Zoom UV Speed Craw", r"speed craw"), ("Zoom Magnum Trick Worm", r"magnum trick worm"), ("Zoom Trick Worm", r"trick worm"),
    ("Strike King Rage Bug", r"rage bug"), ("Yo-Zuri Rattl'n Vibe", r"rattl'?n vibe"), ("Zara Spook", r"spook(?!-style)"),
    ("Bass Assassin Tapout", r"tap ?out"), ("Berkley PowerBait The General", r"\bgeneral\b"),
    ("Bruiser Baits Stick Worm", r"bruiser baits (6-inch )?stick worm"), ("Bruiser Baits Bullet", r"bruiser baits bullet"),
    ("Megabass Vision 110", r"vision 110"), ("Rapala X-Rap Prop", r"x-rap prop"), ("Greenfish Tackle TAT", r"\btat\b"),
    ("Missile Baits D Bomb", r"(?<!baby )d[- ]?bomb"), ("Bitter's Mega Vibe", r"mega[- ]?vibe"), ("Zoom Big Salty Chunk", r"big salty"),
]
COVERS = [
    ("Reeds and bulrush", r"reed|bulrush|buggy ?whip|pencil"), ("Cattails", r"cattail"), ("Kissimmee grass", r"kissimmee grass"),
    ("Eelgrass", r"eel ?grass"), ("Hydrilla", r"hydrilla"), ("Lily pads", r"\bpads?\b|lily|dollarweed"),
    ("Mats (hyacinth, tussock, matted grass)", r"\bmats?\b|matted|hyacinth|tussock"),
    ("Shell beds and hard bottom", r"shell|hard[- ]bottom|hard spots?"), ("Rock", r"rock|rip ?rap"),
    ("Bluegill or bream beds", r"(bluegill|bream) beds?"),
    ("Spawning beds and bedding fish", r"(?<!shell )(?<!hydrilla )(?<!bluegill )(?<!bream )\bbeds?\b|bedding|spawn"),
    ("Canals and ditches", r"canal|ditch"), ("Isolated cover", r"isolated"),
    ("Offshore or open water", r"offshore|open water|suspended|ledge|brush ?pile|deep(er|est)? water"),
    ("Clean or clear water", r"clea[nr]"),
    ("Grass (type not stated)", r"grass|vegetation|weed ?line"),
]
COVER_YIELDS = {"Grass (type not stated)": ("Kissimmee grass", "Eelgrass", "Hydrilla", "Mats (hyacinth, tussock, matted grass)")}
AREAS = [
    ("Harney Pond", r"harney"), ("Monkey Box", r"monkey box"), ("North Shore", r"north shore"), ("Kings Bar", r"king'?s bar"),
    ("Tin House", r"tin house"), ("Observation Shoal", r"observation shoal"), ("The Shoal", r"(?<!observation )\bshoal\b"),
    ("West side", r"west side(?! of the shoal)"), ("Main lake", r"^(mid-lake|main lake)"), ("Canals", r"^canals?$"), ("South Bay", r"south bay"),
    ("Pelican Bay", r"pelican bay"), ("Eagle Bay", r"eagle bay"), ("Ritta Island", r"rit+a island"),
    ("Rim canal / rim ditch", r"rim (canal|ditch)"), ("Kissimmee River", r"kissimmee river|'the river'"),
    ("The Aquarium", r"aquarium"), ("Taylor Creek", r"taylor creek"), ("Moore Haven", r"moore haven"), ("Three Pole", r"three pole"), ("Worm Cove", r"worm cove"), ("Bay Bottom", r"bay bottom"), ("Moonshine Bay", r"moonshine"),
    ("J&S Canal", r"j ?& ?s"), ("Grassy", r"^grassy"), ("Bird Island", r"bird island"), ("Horse Island", r"horse island"),
    ("East Wall", r"east wall"), ("West Wall", r"west wall"), ("Indian Prairie", r"indian prairie"),
    ("North end", r"north(ern)? (end|side)|north-side|northeast"), ("South end", r"south(ern)? (end|side)"),
]
VAGUE = r"^(shallow water|not named|not specified|unspecified|unknown|area not named)|\(area not named\)|not named\)$"


def _hits(text, table, yields):
    t = (text or "").lower()
    hit = [name for name, pat in table if re.search(pat, t)]
    return [h for h in hit if not any(y in hit for y in yields.get(h, ()))]


def technique_groups(technique, model=None):
    """Every counting bucket a reported pattern belongs to. 'Flipping stick worm' counts as flipping and as a stick worm.
    Wording that matches nothing stays as written; wording that names no technique counts for none."""
    out = []
    for text in (technique, model):
        for h in _hits(text, TECHNIQUES, TECHNIQUE_YIELDS):
            if h not in out:
                out.append(h)
    for weak, strong in TECHNIQUE_YIELDS.items():          # e.g. 'Texas rig' + a Senko model is a stick worm, not an unknown rig
        if weak in out and any(x in out for x in strong):
            out.remove(weak)
    if out:
        return out
    t = re.sub(r"\s*\(.*?\)", "", technique or "").strip()
    return [t[0].upper() + t[1:]] if t and not re.search(UNNAMED, technique, re.I) and not re.search(r"^moving baits?|^shallow spawning", t, re.I) else []


def technique_group(technique, model=None):
    g = technique_groups(technique, model)
    return g[0] if g else None


def _parts(text):
    return [p.strip() for p in re.split(r";|\bor\b|,? alternated|,(?= (?:a|an|the)\b)", text or "") if p.strip()]


def bait_names(model):
    """Named baits in a reported model, under one spelling each. Baits the source did not name count for none."""
    out = []
    for part in _parts(model):
        low = part.lower()
        name = next((n for n, pat in BAITS if re.search(pat, low)), None)
        if name is None:
            if re.search(UNNAMED, low) or re.search(r"^(custom|prototype|homemade)\b.*\b(bait|worm)\b", low):
                continue
            name = re.sub(r"\s*\(.*?\)", "", part)                                   # notes in brackets
            name = re.sub(r",?\s*\d+(\.\d+)?(-| )?(in|inch)\b.*$", "", name, flags=re.I)  # sizes
            name = re.sub(r"\s+", " ", name).strip(" ,")
            if len(name) < 3:
                continue
        if name not in out:
            out.append(name)
    return out


def color_names(color):
    """Reported colors under one spelling each: 'Black/blue', 'black and blue' and 'Blue/black' are one color."""
    out = []
    for part in _parts(color):
        c = re.sub(r"\s*\(.*?\)", "", part).strip().lower().strip("'\" ")
        c = re.sub(r"\s*(/|&)\s*", " and ", c)
        c = re.sub(r"\s+", " ", c).replace("june bug", "junebug")
        c = re.sub(r"^(blue and black|black blue|black and blue combinations?)\b", "black and blue", c)
        c = re.sub(r" (skirt|color|colored)$", "", c)
        if not c or re.search(UNNAMED, c) or c in ("custom", "custom color", "matching", "varied") or re.search(r"\b(drew|bites|worked|better)\b", c):
            continue
        keep = {w.lower(): w for w in re.findall(r"[A-Za-z']+", part) if sum(ch.isupper() for ch in w) > 1}   # JB, BHite
        c = " ".join(keep.get(w, w) for w in c.split(" "))
        c = c[0].upper() + c[1:]
        if c not in out:
            out.append(c)
    return out


def cover_groups(*texts):
    """Kinds of cover named in reported wording. 'Not stated' counts for none."""
    out = []
    for t in texts:
        if not t or re.search(r"^not (stated|disclosed|reported)", t, re.I):
            continue
        for h in _hits(t, COVERS, COVER_YIELDS):
            if h not in out:
                out.append(h)
    return out


RAMPS = [("Clewiston", r"clewiston|roland"), ("Okeechobee (Scott Driver)", r"scott driver"), ("Harney Pond", r"harney"), ("Lakeport", r"lakeport")]


def ramp_group(ramp):
    """The launch area a reported ramp belongs to, or None when it is not one of the known ones."""
    return next((n for n, pat in RAMPS if re.search(pat, ramp or "", re.I)), None)


def format_group(fmt):
    f = (fmt or "").lower()
    if not f:
        return "Unknown"
    if re.search(r"individual and team", f):
        return "Mixed individual and team"
    if re.search(r"pro-?am|co-?angler|non-?boater", f) and not re.search(r"no co-?anglers", f):
        return "Pro-Am (boater and co-angler)"
    if re.search(r"youth|college|high school|junior", f):
        return "Youth or college team"
    if "club" in f:
        return "Club"
    if "team" in f:
        return "Team"
    if re.search(r"pro only|individual|solo", f):
        return "Individual, no co-anglers"
    return fmt


def division_group(div):
    d = re.sub(r"\s*\(.*?\)", "", div or "").split(" - ")[0].strip()
    return d or "Unknown"


FRONT_LABEL = {"cold_front": "Cold front", "post_front": "Post-front", "warming": "Warming", "stable": "Stable", "cooling": "Cooling"}


def area_groups(area, named_only=False):
    """Named areas a reported location belongs to. 'Monkey Box / Harney Pond' counts for both; vague text counts for none."""
    a = (area or "").strip()
    if not a or re.search(VAGUE, a, re.I):
        return []
    hit = [name for name, pat in AREAS if re.search(pat, a, re.I)]
    named = [h for h in hit if h not in ("North end", "South end")]
    return named or hit or ([] if named_only else [a])


def load_events(con):
    """Every tournament event with its evidence attached."""
    ev = {e["event_id"]: dict(e, baits=[], conditions=[], locations=[], standings=[], obs={})
          for e in rows(con, "SELECT * FROM events ORDER BY start_date IS NULL, start_date, event_id")}
    for table, key in (("bait_patterns", "baits"), ("conditions", "conditions"), ("locations", "locations"), ("standings", "standings")):
        for r in rows(con, f"SELECT * FROM {table} ORDER BY id"):
            if r["event_id"] in ev:
                r = dict(r)
                if key == "baits":
                    r["technique_reported"] = r["technique"]
                    r["technique_groups"] = technique_groups(r["technique"], r["model"])
                    r["technique"] = r["technique_groups"][0] if r["technique_groups"] else None
                    r["area_groups"] = area_groups(r["fishing_area"], named_only=True)  # this column often holds cover, not a place
                elif key == "locations":
                    r["area_groups"] = area_groups(r["area"])
                ev[r["event_id"]][key].append(r)
    for o in rows(con, "SELECT * FROM condition_observations"):
        if o["event_id"] in ev:
            ev[o["event_id"]]["obs"][o["variable"]] = o
    for e in ev.values():
        e["season"] = units.season_of(e["start_date"])
        e["month"] = e["start_date"][5:7] if e["start_date"] else None
        tags = {c["front_tag"] for c in e["conditions"] if c["front_tag"]}
        e["front_reported"] = sorted(tags)
        trend = e["obs"].get("air_trend_3day")
        e["front_inferred"] = trend["value_text"] if trend else None
        e["cond"] = conditions_of(e)
    return list(ev.values())


def wind_quarter(deg):
    """Which quarter the wind blew from: north is from the north-west to the north-east, and so on."""
    return ["From the north", "From the east", "From the south", "From the west"][int(((deg + 45) % 360) // 90)]


FRONT_GROUP = {"ahead": "Ahead of a front or front day", "front": "Ahead of a front or front day", "after1": "1 to 2 days after a front",
               "after2": "1 to 2 days after a front", "after3": "3 to 6 days after a front", "after4": "3 to 6 days after a front",
               "settled": "A week or more since a front"}


def conditions_of(e):
    """One line of conditions per tournament, each value with where it came from. Missing stays missing."""
    o = e["obs"]
    num = lambda k: (o[k]["value"], o[k]["basis"]) if k in o and o[k]["value"] is not None else None
    txt = lambda k: (o[k]["value_text"], o[k]["basis"]) if k in o and o[k]["value_text"] else None
    rep = [c["productive_water_f"] if c["productive_water_f"] is not None else
           (c["water_min_f"] + c["water_max_f"]) / 2 if c["water_min_f"] is not None and c["water_max_f"] is not None else
           c["water_min_f"] if c["water_min_f"] is not None else c["water_max_f"] for c in e["conditions"]]
    rep = [r for r in rep if r is not None]
    water = (round(sum(rep) / len(rep)), "reported by a source") if rep else num("outlet_water_temp_f") or num("water_temp_est_f")
    return {"lake_ft": num("lake_level_ft"), "lake_trend": txt("lake_level_change_7d_ft"), "water_f": water, "sky": txt("sky"),
            "cloud_pct": num("sky"), "wind_mph": num("wind_mph"), "wind_dir": txt("wind_direction"), "air_high_f": num("air_high_f"),
            "air_low_f": num("air_low_f"), "air_trend": txt("air_trend_3day"), "rain_in": num("rain_in"), "moon": txt("moon_phase"),
            "release_cfs": num("release_cfs"), "release_trend": txt("release_change_cfs"), "inflow_cfs": num("inflow_cfs"),
            "sat_fnu": num("sat_turbidity_fnu"), "sat_ndci": num("sat_algae_ndci"), "sat_water_f": num("sat_water_temp_f"),
            "front_cycle": (FRONT_GROUP[o["front_phase"]["value_text"]], "inferred") if "front_phase" in o and o["front_phase"]["value_text"] in FRONT_GROUP else None,
            "front_phase": txt("front_phase"), "runup": txt("runup_air_vs_normal_f"), "runup_anom_f": num("runup_air_vs_normal_f"),
            "wind_quarter": (wind_quarter(o["wind_direction"]["value"]), o["wind_direction"]["basis"])
            if "wind_direction" in o and o["wind_direction"]["value"] is not None else None,
            "front_reported": e["front_reported"]}


def has(text, needle):
    return needle.lower() in (text or "").lower()


def matches(e, f):
    """f: dict of optional filters. A filter on evidence the event lacks excludes it."""
    d = e["start_date"]
    if f.get("date_from") and (not d or d < f["date_from"]):
        return False
    if f.get("date_to") and (not d or d > f["date_to"]):
        return False
    if f.get("season") and (e["season"] or "").lower() != f["season"].lower():
        return False
    if f.get("month") and e["month"] != str(f["month"]).zfill(2):
        return False
    if f.get("tournament") and not (has(e["tournament"], f["tournament"]) or has(e["trail"], f["tournament"])):
        return False
    if f.get("format") and not (has(e["format"], f["format"]) or e["format_class"] == f["format"].lower()):
        return False
    if f.get("multiday") is not None and e["multiday"] != (1 if f["multiday"] else 0):
        return False
    if f.get("division") and not any(has(s["division"], f["division"]) for s in e["standings"]):
        return False
    if f.get("technique") and not any(has(g, f["technique"]) for b in e["baits"] for g in b["technique_groups"]):
        return False
    if f.get("bait") and not any(has(b["model"], f["bait"]) or has(b["trailer"], f["bait"]) for b in e["baits"]):
        return False
    if f.get("color") and not any(has(b["color"], f["color"]) for b in e["baits"]):
        return False
    if f.get("cover") and not any(has(l["cover_or_depth_original"], f["cover"]) or has(l["vegetation"], f["cover"])
                                  or has(l["bottom"], f["cover"]) for l in e["locations"]):
        return False
    if f.get("area") and not (any(has(l["area"], f["area"]) for l in e["locations"])
                              or any(has(b["fishing_area"], f["area"]) for b in e["baits"])):
        return False
    if f.get("conditions") and not any(has(c["summary"], f["conditions"]) or has(c["context"], f["conditions"]) for c in e["conditions"]):
        return False
    if f.get("front") and f["front"] not in e["front_reported"] and not (
            f["front"] == "cold_front" and e["front_inferred"] == "cooling") and f["front"] != e["front_inferred"]:
        return False
    return True


def filtered(con, **f):
    f = {k: v for k, v in f.items() if v is not None}
    return [e for e in load_events(con) if e["evidence_class"] == "tournament" and matches(e, f)]


def weight_stats(events):
    """Winning-weight statistics, split so unlike events are never pooled.

    A result flagged Conflicting in its source data is left out until it is verified."""
    events = [e for e in events if (e["verification_status"] or "").lower() != "conflicting"]
    out = []
    for multiday, mlabel in ((0, "one-day"), (1, "multi-day"), (None, "day count unknown")):
        for fc in ("team", "individual", "student team", "unknown"):
            w = [e["winning_weight_lb"] for e in events
                 if e["multiday"] == multiday and e["format_class"] == fc and e["winning_weight_lb"] is not None
                 and "every-fish" not in (e["notes"] or "").lower().replace("every fish", "every-fish")]
            if not w:
                continue
            out.append({"days": mlabel, "format_class": fc, "events": len(w), "min_lb": round(min(w), 2),
                        "median_lb": round(statistics.median(w), 2), "max_lb": round(max(w), 2),
                        "note": "small sample" if len(w) < SMALL_SAMPLE else ""})
    return out


def group_values(e, by):
    """The group labels one event belongs to (an event counts once per label)."""
    if by in ("season", "month", "tournament", "trail"):
        return [e[by] or "Unknown"]
    if by == "format":
        return [format_group(e["format"])]
    if by == "division":
        return sorted({division_group(s["division"]) for s in e["standings"] if s["division"]})
    if by == "technique":
        return sorted({g for b in e["baits"] for g in b["technique_groups"]})
    if by == "bait":
        return sorted({n for b in e["baits"] for n in bait_names(b["model"])})
    if by == "color":
        return sorted({c for b in e["baits"] for c in color_names(b["color"])})
    if by == "cover":
        return sorted(set(cover_groups(*[t for l in e["locations"] for t in (l["cover_or_depth_original"], l["vegetation"], l["bottom"])],
                                       *[t for b in e["baits"] for t in (b["retrieve"], b["fishing_area"])])))
    if by == "area":
        return sorted({a for x in e["locations"] + e["baits"] for a in x["area_groups"]})
    if by == "conditions":
        return sorted({c["summary"] for c in e["conditions"] if c["summary"]})
    if by == "front":
        # what a source reported wins; the modelled trend is used only when nothing was reported
        if e["front_reported"]:
            return [f"{FRONT_LABEL.get(t, t)} (reported)" for t in e["front_reported"]]
        return [f"{FRONT_LABEL.get(e['front_inferred'], e['front_inferred'])} (inferred from modelled air temperature)"] if e["front_inferred"] else []
    if by == "sky":
        s = e["cond"]["sky"]
        return [s[0] + " (modelled)"] if s else []
    if by == "water_temp":
        w = e["cond"]["water_f"]
        if not w:
            return []
        lo = int(w[0] // 5 * 5)
        return [f"{lo} to {lo + 4} F"]
    if by == "moon":
        o = e["obs"].get("moon_phase")
        return [o["value_text"] + " (calculated)"] if o else []
    if by == "wind":
        o = e["obs"].get("wind_direction")
        return [o["value_text"] + " (modelled)"] if o and o["value_text"] else []
    if by == "wind_speed":
        o = e["obs"].get("wind_mph")
        if not o or o["value"] is None:
            return []
        v = o["value"]
        return [("Under 8 mph" if v < 8 else "8 to 12 mph" if v < 13 else "13 to 17 mph" if v < 18 else "18 mph or more") + " (modelled)"]
    if by == "lake_level":
        o = e["obs"].get("lake_level_ft")
        if not o or o["value"] is None:
            return []
        lo = int(o["value"])
        return [f"{lo} to {lo + 1} ft (measured)"]
    if by == "lake_trend":
        o = e["obs"].get("lake_level_change_7d_ft")
        return [o["value_text"].capitalize() + " over the prior week (measured)"] if o and o["value_text"] else []
    raise ValueError(f"Unknown grouping {by!r}; choose from {', '.join(GROUPS)}")


ORDERED = {"sky": ["Sunny", "Partly", "Cloudy"], "wind_speed": ["Under 8", "8 to 12", "13 to 17", "18 mph"], "season": ["Winter", "Spring", "Summer", "Fall", "Unknown"],
           "moon": ["New moon", "Waxing crescent", "First quarter", "Waxing gibbous", "Full moon", "Waning gibbous", "Last quarter", "Waning crescent"],
           "wind": ["N ", "NE", "E ", "SE", "S ", "SW", "W ", "NW"]}


def summarize(con, by, **f):
    return summarize_events(filtered(con, **f), by)


def explore(con, by, where=(), **f):
    """A summary with stacked filters. Each filter is (grouping, label) and keeps the events counted under that bar,
    so a filter always matches exactly what its bar showed."""
    for w, _ in where:
        if w not in GROUPS:
            raise ValueError(f"Unknown grouping {w!r}")
    events = [e for e in filtered(con, **f) if all(label in group_values(e, w) for w, label in where)]
    out = {"by": "division", "rows": division_performance(con, events=events)} if by == "division" else summarize_events(events, by)
    out["events_considered"] = len(events)
    out["where"] = [list(w) for w in where]
    out["matching"] = [{"event_id": e["event_id"], "tournament": e["tournament"], "start_date": e["start_date"], "winner": e["winner"],
                        "winning_weight_lb": e["winning_weight_lb"], "bait_reports": len(e["baits"])}
                       for e in sorted(events, key=lambda e: e["start_date"] or "", reverse=True)]
    out["snapshot"] = {d: [{"group": g["group"], "unique_events": g["unique_events"]} for g in
                           sorted(summarize_events(events, d)["groups"], key=lambda g: (-g["unique_events"], str(g["group"])))[:3]]
                       for d in ("technique", "bait", "color", "area", "cover")}
    out["weights"] = weight_stats(events)
    return out


def summarize_events(events, by):
    groups, without = {}, []
    for e in events:
        vals = group_values(e, by)
        if not vals:
            without.append(e["event_id"])
        for v in vals:
            groups.setdefault(v, []).append(e)
    out = []
    for label, evs in groups.items():
        out.append({"group": label, "unique_events": len(evs), "event_ids": [e["event_id"] for e in evs],
                    "weights": weight_stats(evs),
                    "caveat": "small sample; association only, not a cause" if len(evs) < SMALL_SAMPLE else "association only, not a cause"})
    out.sort(key=lambda g: (-g["unique_events"], str(g["group"])))
    if by in ORDERED:        # natural order reads better than biggest-first for these
        rank = lambda g: next((i for i, p in enumerate(ORDERED[by]) if str(g["group"]).startswith(p)), 99)
        out.sort(key=rank)
    elif by in ("lake_level", "water_temp"):
        out.sort(key=lambda g: int(str(g["group"]).split()[0]))
    return {"by": by, "events_considered": len(events), "events_without_this_evidence": without, "groups": out,
            "ordered": by in ORDERED or by in ("lake_level", "water_temp")}


def division_performance(con, events=None, **f):
    """Top standings by division; first place compared within day-count."""
    out = {}
    for e in (filtered(con, **f) if events is None else events):
        for s in e["standings"]:
            key = (division_group(s["division"]), "multi-day" if e["multiday"] == 1 else "one-day" if e["multiday"] == 0 else "day count unknown")
            g = out.setdefault(key, {"division": key[0], "days": key[1], "events": set(), "winning": []})
            g["events"].add(e["event_id"])
            if s["rank"] == 1 and s["weight_lb"] is not None:
                g["winning"].append(s["weight_lb"])
    res = []
    for g in out.values():
        w = g["winning"]
        res.append({"division": g["division"], "days": g["days"], "unique_events": len(g["events"]),
                    "event_ids": sorted(g["events"]),
                    "first_place_median_lb": round(statistics.median(w), 2) if w else None,
                    "first_place_min_lb": round(min(w), 2) if w else None, "first_place_max_lb": round(max(w), 2) if w else None,
                    "note": "small sample" if len(g["events"]) < SMALL_SAMPLE else ""})
    return sorted(res, key=lambda r: (r["division"], r["days"]))


def coverage(con):
    """How much of the evidence each event has; the gaps drive the backlog."""
    ev = [e for e in load_events(con) if e["evidence_class"] == "tournament"]
    n = len(ev)

    def cnt(fn):
        return sum(1 for e in ev if fn(e))
    return {
        "events": n,
        "with_date": cnt(lambda e: e["start_date"]), "with_winner": cnt(lambda e: e["winner"]),
        "with_weight": cnt(lambda e: e["winning_weight_lb"] is not None), "with_field_size": cnt(lambda e: e["field_size"] is not None),
        "with_launch_ramp": cnt(lambda e: e["launch_ramp"]), "with_standings": cnt(lambda e: e["standings"]),
        "with_bait_pattern": cnt(lambda e: e["baits"]), "with_color": cnt(lambda e: any(b["color"] for b in e["baits"])),
        "with_location": cnt(lambda e: e["locations"]), "with_reported_conditions": cnt(lambda e: e["conditions"]),
        "with_wind": cnt(lambda e: "wind_mph" in e["obs"] or any(c["wind_mph"] is not None for c in e["conditions"])),
        "with_lake_level": cnt(lambda e: "lake_level_ft" in e["obs"]),
        "without_bait_pattern": [e["event_id"] for e in ev if not e["baits"] and e["winner"]],
        "homepage_only_source": [e["event_id"] for e in ev if has(e["source_scope"], "homepage")],
    }
