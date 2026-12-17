"""Import the seed JSON and weekly update batches.

Rules: every input row is stored verbatim in raw_rows; null stays null; an event is
matched by ID, alias, or tournament + format + date (a date inside a multi-day event's
range is the same event); a differing winner/weight/date is logged as a conflict and
never overwrites; filling a blank or changing a status keeps the previous version.
"""
import hashlib
import json
import os
import re
from urllib.parse import urlparse

from . import units
from .db import now_iso, rows

TABLES = ["Events", "Standings", "Bait Patterns", "Conditions", "Lake Levels", "Locations",
          "Personal Logs", "Lineup", "Coverage Gaps", "Sources", "Insights"]
OCCURRENCE = {"scheduled", "reported_held", "confirmed_held", "postponed", "canceled", "results_pending"}
CONFLICT_FIELDS = ["start_date", "end_date", "winner", "winning_weight_lb", "field_size",
                   "big_bass_lb", "launch_ramp", "format"]
UPDATE_FIELDS = ["occurrence_status", "verification_status", "source_url", "source_scope",
                 "retrieved_date", "trail", "date_note"]


def norm(s):
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def clean(v):
    """Blank strings become None; everything else is returned unchanged."""
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


def get(row, *names):
    for n in names:
        if n in row and clean(row[n]) is not None:
            return clean(row[n])
    return None


def row_hash(table, key, row):
    body = {k: v for k, v in row.items() if k != "Event ID"}
    blob = json.dumps([table, key, body], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def same(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 0.005
    return str(a).strip().casefold() == str(b).strip().casefold()


def derive_trail(tournament):
    """Trail name = tournament name without its stop label (Q1, Championship, Stop 10)."""
    if not tournament:
        return None
    t = re.sub(r"\s+(Q\d+|Championship|Classic|weekend|Trail Stop \d+|Stop \d+)\s*$", "", tournament, flags=re.I)
    return t.strip() or tournament


def format_class(fmt):
    f = (fmt or "").lower()
    if re.search(r"youth|college|high school|junior|student", f):
        return "student team"   # kept apart: school-age and college fields are not comparable with adult team trails
    if "team" in f:
        return "team"
    if "pro-am" in f or "pro am" in f or "individual" in f or "boater" in f or "pro only" in f:
        return "individual"
    return "unknown"


def occurrence_from_status(status, winner, weight):
    s = (status or "").lower()
    for code in OCCURRENCE:
        if s == code or s == code.replace("_", " "):
            return code
    if "cancel" in s:
        return "canceled"
    if "postpon" in s:
        return "postponed"
    if "missing" in s or "pending" in s:
        return "results_pending"
    if "confirmed" in s or ("verified" in s and "not verified" not in s):
        return "confirmed_held"
    if "scheduled" in s:
        return "scheduled"
    if "reported" in s or "conflict" in s or "personal log" in s or winner or weight is not None:
        return "reported_held"
    return None


def front_tag(text):
    t = (text or "").lower()
    if re.search(r"post[- ](cold[- ])?front", t):
        return "post_front"
    if "cold front" in t:
        return "cold_front"
    if "warming" in t:
        return "warming"
    return None


def source_type(url, scope=None, status=None):
    host = (urlparse(url or "").hostname or "").lower()
    if "manufacturer" in (status or "").lower() or "gambler-lures" in host:
        return "manufacturer"
    if host.endswith(".mil") or host.endswith(".gov"):
        return "government agency"
    if scope and "homepage" in scope.lower():
        return "organizer homepage / index (discovery lead, not proof)"
    return "organizer or media page"


class Importer:
    def __init__(self, con):
        self.con = con
        self.warnings = []
        self.counts = {}
        self.batch_id = None
        self.retrieved = None

    # ---- helpers -------------------------------------------------------
    def warn(self, msg):
        self.warnings.append(msg)

    def bump(self, table, key):
        self.counts.setdefault(table, {"input": 0, "inserted": 0, "duplicate_skipped": 0,
                                       "merged": 0, "conflicts": 0, "not_loaded": 0})[key] += 1

    def conflict(self, kind, table, event_id, field, existing, incoming, detail, row=None):
        dup = self.con.execute(
            "SELECT 1 FROM conflicts WHERE kind=? AND table_name=? AND ifnull(event_id,'')=ifnull(?,'') "
            "AND ifnull(field,'')=ifnull(?,'') AND ifnull(incoming_value,'')=ifnull(?,'')",
            (kind, table, event_id, field, None if incoming is None else str(incoming))).fetchone()
        if dup:
            return
        self.con.execute(
            "INSERT INTO conflicts(kind, table_name, event_id, field, existing_value, incoming_value, detail,"
            " incoming_json, batch_id, recorded_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (kind, table, event_id, field, None if existing is None else str(existing),
             None if incoming is None else str(incoming), detail,
             json.dumps(row, ensure_ascii=False) if row is not None else None, self.batch_id, now_iso()))
        self.bump(table, "conflicts")
        self.warn(f"CONFLICT [{table}] {event_id or ''} {field or ''}: kept {existing!r}, incoming {incoming!r} - {detail}")

    def register_source(self, url, name=None, caveat=None, scope=None, status=None):
        if not url:
            return
        cur = self.con.execute("SELECT id, name, caveat FROM sources WHERE url=?", (url,)).fetchone()
        if cur is None:
            self.con.execute("INSERT INTO sources(name, url, source_type, caveat, first_seen, batch_id) VALUES (?,?,?,?,?,?)",
                             (name, url, source_type(url, scope, status), caveat, now_iso(), self.batch_id))
        elif name and not cur["name"]:
            self.con.execute("UPDATE sources SET name=?, caveat=coalesce(caveat, ?) WHERE id=?", (name, caveat, cur["id"]))

    def resolve_event(self, raw_id):
        if raw_id is None:
            return None
        if self.con.execute("SELECT 1 FROM events WHERE event_id=?", (raw_id,)).fetchone():
            return raw_id
        a = self.con.execute("SELECT event_id FROM event_aliases WHERE alias_id=?", (raw_id,)).fetchone()
        return a["event_id"] if a else None

    # ---- events --------------------------------------------------------
    def event_fields(self, r):
        tournament = get(r, "Tournament")
        start, end = get(r, "Start date"), get(r, "End date")
        for label, val in (("Start date", start), ("End date", end)):
            if val and units.parse_date(val) is None:
                self.warn(f"Event {get(r, 'Event ID')}: {label} {val!r} is not a date; kept as a note, date left unknown")
        sd, ed = units.parse_date(start), units.parse_date(end)
        notes = get(r, "Notes")
        w_orig = get(r, "Winning lb", "Winning weight", "Winning lb-oz")
        weight = units.parse_weight_lb(w_orig)
        if w_orig is not None and weight is None:
            self.warn(f"Event {get(r, 'Event ID')}: winning weight {w_orig!r} could not be read; left unknown")
        winner = get(r, "Winner")
        status = get(r, "Status")
        fmt = get(r, "Format")
        date_note = get(r, "Date note")
        if sd is None and notes and re.search(r"exact date unknown|date unknown", notes, re.I):
            date_note = date_note or notes
        if start and sd is None:
            date_note = (date_note + "; " if date_note else "") + f"source start date: {start}"
        bb = units.parse_weight_lb(get(r, "Big bass lb"))
        if bb is None:
            bb = units.parse_big_bass_lb(notes)
        fs = get(r, "Field count", "Field size")
        return {
            "tournament": tournament, "trail": get(r, "Trail") or derive_trail(tournament),
            "start_date": sd.isoformat() if sd else None, "end_date": ed.isoformat() if ed else None,
            "date_note": date_note, "format": fmt, "format_class": format_class(fmt),
            "launch_ramp": get(r, "Launch ramp"), "field_size": int(fs) if isinstance(fs, (int, float)) else None,
            "winner": winner, "winning_weight_lb": weight,
            "winning_weight_original": None if w_orig is None else str(w_orig),
            "big_bass_lb": bb,
            "occurrence_status": get(r, "Occurrence status") or occurrence_from_status(status, winner, weight),
            "verification_status": status,
            "evidence_class": "personal_log" if "personal log" in (status or "").lower() else "tournament",
            "notes": notes, "source_url": get(r, "Source URL"), "source_scope": get(r, "Source scope"),
            "retrieved_date": get(r, "Retrieved date") or self.retrieved,
        }

    @staticmethod
    def finish(f):
        sd, ed = units.parse_date(f.get("start_date")), units.parse_date(f.get("end_date"))
        if sd and ed and ed > sd:
            f["multiday"], f["days"] = 1, (ed - sd).days + 1
        elif sd:
            f["multiday"], f["days"] = 0, 1   # one date reported and no end date
        else:
            f["multiday"], f["days"] = None, None
        f["dedup_key"] = "|".join([norm(f.get("tournament")), f.get("start_date") or "", norm(f.get("format"))])
        return f

    def find_event(self, raw_id, f):
        target = self.resolve_event(raw_id)
        if target:
            return target
        sd = units.parse_date(f["start_date"])
        if not sd or not f["tournament"]:
            return None
        for e in rows(self.con, "SELECT event_id, tournament, format, start_date, end_date FROM events WHERE start_date IS NOT NULL"):
            if norm(e["tournament"]) != norm(f["tournament"]) or norm(e["format"]) != norm(f["format"]):
                continue
            es = units.parse_date(e["start_date"])
            ee = units.parse_date(e["end_date"]) or es
            if es <= sd <= ee:
                return e["event_id"]
        return None

    def save_version(self, event_id, reason):
        cur = dict(self.con.execute("SELECT * FROM events WHERE event_id=?", (event_id,)).fetchone())
        self.con.execute("INSERT INTO event_versions(event_id, batch_id, recorded_at, reason, json) VALUES (?,?,?,?,?)",
                         (event_id, self.batch_id, now_iso(), reason, json.dumps(cur, ensure_ascii=False)))

    def import_event(self, r, i):
        raw_id = get(r, "Event ID")
        f = self.event_fields(r)
        if not raw_id and not f["tournament"]:
            self.warn(f"Events row {i + 1}: no Event ID and no Tournament; kept in raw_rows only")
            self.bump("Events", "not_loaded")
            return
        target = self.find_event(raw_id, f)
        if target is None:
            eid = raw_id
            if not eid:
                basis = "|".join([norm(f["tournament"]), f["start_date"] or norm(f["date_note"]), norm(f["format"]), norm(f["winner"]) if not f["start_date"] else ""])
                eid = "EV-" + (f["start_date"] or "undated").replace("-", "") + "-" + hashlib.sha1(basis.encode()).hexdigest()[:8]
                target = self.resolve_event(eid)
            if target is None:
                self.finish(f)
                f.update(event_id=eid, batch_id=self.batch_id, updated_at=now_iso())
                cols = list(f)
                self.con.execute(f"INSERT INTO events({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", [f[c] for c in cols])
                self.bump("Events", "inserted")
                self.register_source(f["source_url"], scope=f["source_scope"])
                return
        if raw_id and raw_id != target and not self.resolve_event(raw_id):
            self.con.execute("INSERT OR IGNORE INTO event_aliases(alias_id, event_id) VALUES (?,?)", (raw_id, target))
        self.merge_event(target, f, r)

    def merge_event(self, event_id, f, r):
        cur = dict(self.con.execute("SELECT * FROM events WHERE event_id=?", (event_id,)).fetchone())
        # a row dated inside a multi-day event is that event, not a new start date
        sd, cs, ce = units.parse_date(f["start_date"]), units.parse_date(cur["start_date"]), units.parse_date(cur["end_date"])
        if sd and cs and ce and cs < sd <= ce and not f["end_date"]:
            f = dict(f, start_date=None)
        changes, had_conflict = {}, False
        for k in CONFLICT_FIELDS:
            new = f.get(k)
            if new is None:
                continue
            if cur.get(k) is None:
                changes[k] = new
            elif not same(cur[k], new):
                had_conflict = True
                self.conflict("event_field", "Events", event_id, k, cur[k], new,
                              "existing value kept; resolve with: resolve-conflict", r)
        for k in UPDATE_FIELDS:
            new = f.get(k)
            if new is not None and (cur.get(k) is None or not same(cur[k], new)):
                changes[k] = new
        if f.get("notes") and norm(f["notes"]) not in norm(cur.get("notes")):
            changes["notes"] = (cur["notes"] + " | " if cur.get("notes") else "") + f["notes"]
        if "winning_weight_lb" in changes:
            changes["winning_weight_original"] = f["winning_weight_original"]
        if changes:
            self.save_version(event_id, "before update: " + ", ".join(sorted(changes)))
            merged = self.finish({**cur, **changes})
            for k in ("multiday", "days", "dedup_key"):
                changes[k] = merged[k]
            if "format" in changes:
                changes["format_class"] = format_class(changes["format"])
            changes["updated_at"] = now_iso()
            sets = ",".join(f"{k}=?" for k in changes)
            self.con.execute(f"UPDATE events SET {sets} WHERE event_id=?", list(changes.values()) + [event_id])
            self.bump("Events", "merged")
            self.register_source(f.get("source_url"), scope=f.get("source_scope"))
        elif not had_conflict:
            self.bump("Events", "duplicate_skipped")

    def flag_repeated_results(self):
        ev = rows(self.con, "SELECT event_id, trail, winner, winning_weight_lb, start_date FROM events "
                            "WHERE winner IS NOT NULL AND winning_weight_lb IS NOT NULL ORDER BY start_date, event_id")
        for i, a in enumerate(ev):
            for b in ev[i + 1:]:
                if (norm(a["trail"]) == norm(b["trail"]) and norm(a["winner"]) == norm(b["winner"])
                        and same(a["winning_weight_lb"], b["winning_weight_lb"]) and a["start_date"] != b["start_date"]):
                    self.conflict("repeated_result", "Events", b["event_id"], "winner+winning_weight_lb",
                                  f"{a['event_id']} {a['start_date']}: {a['winner']} {a['winning_weight_lb']}",
                                  f"{b['event_id']} {b['start_date']}: {b['winner']} {b['winning_weight_lb']}",
                                  "same winner and weight on two dates; both rows kept, verify with the organizer")

    # ---- child tables --------------------------------------------------
    def child_event(self, table, r, i):
        raw = get(r, "Event ID")
        eid = self.resolve_event(raw)
        if eid is None:
            self.warn(f"{table} row {i + 1}: Event ID {raw!r} does not match any event; kept in raw_rows only")
            self.bump(table, "not_loaded")
        return eid

    def insert(self, table_label, sql_table, data, h):
        if self.con.execute(f"SELECT 1 FROM {sql_table} WHERE row_hash=?", (h,)).fetchone():
            self.bump(table_label, "duplicate_skipped")
            return False
        data = dict(data, row_hash=h, batch_id=self.batch_id)
        cols = list(data)
        self.con.execute(f"INSERT INTO {sql_table}({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", [data[c] for c in cols])
        self.bump(table_label, "inserted")
        return True

    def import_standing(self, r, i):
        eid = self.child_event("Standings", r, i)
        if not eid:
            return
        w_orig = get(r, "Weight lb", "Weight")
        d = {"event_id": eid, "division": get(r, "Division"), "rank": get(r, "Place", "Rank"),
             "angler_or_team": get(r, "Angler or team", "Angler", "Team"), "fish_count": get(r, "Fish count", "Fish"),
             "weight_lb": units.parse_weight_lb(w_orig), "weight_original": None if w_orig is None else str(w_orig),
             "big_bass_lb": units.parse_weight_lb(get(r, "Big bass lb", "Big bass")),
             "payout": None if get(r, "Payout") is None else str(get(r, "Payout")), "source_url": get(r, "Source URL")}
        h = row_hash("Standings", eid, r)
        if not self.con.execute("SELECT 1 FROM standings WHERE row_hash=?", (h,)).fetchone():
            placed = rows(self.con, "SELECT * FROM standings WHERE event_id=? AND ifnull(division,'')=ifnull(?,'') AND rank=?",
                          (eid, d["division"], d["rank"]))
            mine = [ex for ex in placed if same(ex["angler_or_team"], d["angler_or_team"])]
            # a different angler at the same place with the same weight is a published tie, not a contradiction
            tie = d["weight_lb"] is not None and all(ex["weight_lb"] is not None and same(ex["weight_lb"], d["weight_lb"]) for ex in placed)
            for ex in (mine or ([] if tie else placed)):
                if not same(ex["angler_or_team"], d["angler_or_team"]) or (
                        ex["weight_lb"] is not None and d["weight_lb"] is not None and not same(ex["weight_lb"], d["weight_lb"])):
                    self.conflict("standing", "Standings", eid, f"{d['division']} place {d['rank']}",
                                  f"{ex['angler_or_team']} {ex['weight_lb']}", f"{d['angler_or_team']} {d['weight_lb']}",
                                  "existing standing kept", r)
                    return
                # same placing, angler and weight: fill in what the stored row lacks instead of adding a second row
                fill = {k: d[k] for k in ("fish_count", "weight_lb", "weight_original", "big_bass_lb", "payout")
                        if ex[k] is None and d[k] is not None}
                if fill:
                    self.con.execute(f"UPDATE standings SET {','.join(k + '=?' for k in fill)} WHERE id=?", list(fill.values()) + [ex["id"]])
                    self.bump("Standings", "merged")
                else:
                    self.bump("Standings", "duplicate_skipped")
                return
        self.insert("Standings", "standings", d, h)
        self.register_source(d["source_url"])

    def import_bait(self, r, i):
        eid = self.child_event("Bait Patterns", r, i)
        if not eid:
            return
        w_orig = get(r, "Weight oz", "Weight")
        lo, hi = units.parse_oz_range(w_orig)
        rig = get(r, "Line / rig / blades")
        line, hooks = get(r, "Line"), get(r, "Hooks")
        for part in (rig or "").split(";"):
            p = part.strip()
            if not p:
                continue
            if line is None and re.search(r"\d+\s*lb\b", p, re.I):
                line = p
            elif hooks is None and re.search(r"hook|gamakatsu|\d/0", p, re.I):
                hooks = p
        status = get(r, "Evidence status")
        d = {"event_id": eid, "angler": get(r, "Angler"), "technique": get(r, "Technique"), "model": get(r, "Bait model", "Model"),
             "color": get(r, "Color"), "size": get(r, "Size"), "weight_oz": lo if lo == hi else None,
             "weight_original": None if w_orig is None else str(w_orig), "trailer": get(r, "Trailer"),
             "trailer_color": get(r, "Trailer color"), "hooks": hooks, "line": line, "rig_original": rig,
             "retrieve": get(r, "Presentation", "Retrieve"), "fishing_area": get(r, "Fishing area"),
             "evidence": get(r, "Evidence detail", "Evidence"), "source_url": get(r, "Source URL"), "evidence_status": status,
             "evidence_class": "manufacturer_report" if source_type(get(r, "Source URL"), status=status) == "manufacturer" else "angler_report"}
        if (d["fishing_area"] or "").lower() == "unknown":
            d["fishing_area"] = None
        self.insert("Bait Patterns", "bait_patterns", d, row_hash("Bait Patterns", eid, r))
        self.register_source(d["source_url"], status=status)

    def import_condition(self, r, i):
        eid = self.child_event("Conditions", r, i)
        if not eid:
            return
        summary, ctx = get(r, "Conditions reported", "Summary"), get(r, "Context")
        wind = get(r, "Wind mph")
        d = {"event_id": eid, "summary": summary,
             "front_tag": get(r, "Recent front") and front_tag(get(r, "Recent front")) or front_tag(summary),
             "air_f": get(r, "Air F"), "water_min_f": get(r, "Main lake water min F"), "water_max_f": get(r, "Main lake water max F"),
             "productive_water_f": get(r, "Productive water F"),
             "wind_mph": wind if isinstance(wind, (int, float)) else None, "wind_gust_mph": get(r, "Wind gust mph"),
             "wind_direction": get(r, "Wind direction"), "cloud_rain": get(r, "Cloud / rain", "Cloud", "Rain"),
             "pressure": None if get(r, "Pressure") is None else str(get(r, "Pressure")), "pressure_trend": get(r, "Pressure trend"),
             "moon_phase": get(r, "Moon phase"), "lake_start_ft": get(r, "Lake start ft"), "lake_end_ft": get(r, "Lake end ft"),
             "lake_datum": get(r, "Lake datum") or ("Unverified" if get(r, "Lake start ft", "Lake end ft") is not None else None),
             "clarity": get(r, "Water clarity", "Clarity"),
             "basis": (get(r, "Basis") or "reported").lower(), "context": ctx, "source_url": get(r, "Source URL")}
        self.insert("Conditions", "conditions", d, row_hash("Conditions", eid, r))
        self.register_source(d["source_url"])

    def import_location(self, r, i):
        eid = self.child_event("Locations", r, i)
        if not eid:
            return
        cover = get(r, "Cover or depth")
        text = (cover or "").lower()
        lo, hi = units.parse_depth_ft(cover)
        veg = [v for v in ("reeds", "grass", "hydrilla", "cattail", "lily pads", "pads", "mats", "vegetation") if v in text]
        limitation = get(r, "Evidence / limitation")
        d = {"event_id": eid, "area": get(r, "Area"),
             "cover_or_depth_original": cover,
             "depth_min_ft": get(r, "Depth min ft") if get(r, "Depth min ft") is not None else lo,
             "depth_max_ft": get(r, "Depth max ft") if get(r, "Depth max ft") is not None else hi,
             "depth_note": "stated range; see limitation" if lo is not None else None,
             "vegetation": get(r, "Vegetation") or (", ".join(veg) or None),
             "bottom": get(r, "Bottom") or ("hard" if "hard" in ((get(r, "Area") or "") + " " + text).lower() else None),
             "position": get(r, "Position"), "wind_exposure": get(r, "Wind exposure"),
             "technique": get(r, "Technique"), "limitation": limitation, "source_url": get(r, "Source URL")}
        self.insert("Locations", "locations", d, row_hash("Locations", eid, r))
        self.register_source(d["source_url"])

    def import_lake_level(self, r, i):
        d = {"date": get(r, "Date"), "elevation_ft": get(r, "Elevation ft"), "datum": get(r, "Datum") or "Unverified",
             "basis": (get(r, "Basis") or "reported").lower(), "source_url": get(r, "Source URL"),
             "source_status": get(r, "Source status"), "retrieved_date": get(r, "Retrieved date") or self.retrieved}
        h = row_hash("Lake Levels", "", r)
        if not self.con.execute("SELECT 1 FROM lake_levels WHERE row_hash=?", (h,)).fetchone():
            ex = self.con.execute("SELECT * FROM lake_levels WHERE date=? AND ifnull(source_url,'')=ifnull(?,'') AND datum=?",
                                  (d["date"], d["source_url"], d["datum"])).fetchone()
            if ex and not same(ex["elevation_ft"], d["elevation_ft"]):
                self.conflict("lake_level", "Lake Levels", None, d["date"], ex["elevation_ft"], d["elevation_ft"],
                              "same date, source and datum; existing kept", r)
                return
        self.insert("Lake Levels", "lake_levels", d, h)
        self.register_source(d["source_url"])

    def import_personal(self, r, i):
        area = get(r, "Lake / area")
        w = get(r, "Weight oz")
        lo, hi = units.parse_oz_range(w)
        d = {"date": get(r, "Date"), "lake_area": area, "is_okeechobee": 1 if "okeechobee" in (area or "").lower() else 0,
             "bait": get(r, "Bait"), "color": get(r, "Color"), "weight_oz": lo if lo == hi else None,
             "presentation": get(r, "Presentation"), "outcome": get(r, "Outcome"),
             "conditions": get(r, "Conditions"), "evidence": get(r, "Evidence") or "User log"}
        self.insert("Personal Logs", "personal_logs", d, row_hash("Personal Logs", "", r))

    def import_lineup(self, r, i, label):
        w = get(r, "Starting weight oz", "Weight oz")
        lo, hi = units.parse_oz_range(w)
        d = {"origin": "imported_baseline", "set_label": label, "rank": get(r, "Rank"), "bait": get(r, "Bait"),
             "color": get(r, "Color"), "weight_original": None if w is None else str(w), "weight_min_oz": lo, "weight_max_oz": hi,
             "use_note": get(r, "Use / adjustment"), "evidence_type": get(r, "Evidence type") or "Recommendation"}
        self.insert("Lineup", "recommendations", d, row_hash("Lineup", "", r))

    def import_scheduled(self, r, i):
        status = get(r, "Status")
        s = (status or "").lower()
        code = ("canceled" if "cancel" in s else "postponed" if "postpon" in s else "discover" if "discover" in s
                else "results_unverified" if "results not verified" in s else "scheduled" if "scheduled" in s
                else "verified" if "verified" in s else None)
        d = {"scheduled_date": get(r, "Scheduled date"), "trail": get(r, "Trail"), "division_event": get(r, "Division / event"),
             "status": status, "status_code": code, "source_url": get(r, "Source URL")}
        key = "|".join([d["scheduled_date"] or "", norm(d["trail"]), norm(d["division_event"])])
        ex = self.con.execute("SELECT id, status FROM scheduled_events WHERE row_hash=?", (key,)).fetchone()
        if ex:
            if status and not same(ex["status"], status):
                self.con.execute("UPDATE scheduled_events SET status=?, status_code=?, source_url=coalesce(?, source_url) WHERE id=?",
                                 (status, code, d["source_url"], ex["id"]))
                self.bump("Coverage Gaps", "merged")
            else:
                self.bump("Coverage Gaps", "duplicate_skipped")
            return
        self.insert("Coverage Gaps", "scheduled_events", d, key)
        self.register_source(d["source_url"])

    # ---- batch ---------------------------------------------------------
    def run(self, path, kind="update"):
        with open(path, "rb") as fh:
            blob = fh.read()
        sha = hashlib.sha256(blob).hexdigest()
        prev = self.con.execute("SELECT id, imported_at FROM import_batches WHERE sha256=?", (sha,)).fetchone()
        if prev:
            return {"batch_id": prev["id"], "already_imported": True, "file": os.path.basename(path),
                    "counts": {}, "warnings": [f"This exact file was already imported on {prev['imported_at']}; nothing changed."]}
        data = json.loads(blob.decode("utf-8-sig"))
        tables = data.get("tables", data) if isinstance(data, dict) else None
        if not isinstance(tables, dict):
            raise ValueError("Expected a JSON object with a 'tables' object")
        self.retrieved = clean(data.get("retrieved_date")) if isinstance(data, dict) else None
        cur = self.con.execute(
            "INSERT INTO import_batches(file, sha256, kind, imported_at, retrieved_date, dataset_provenance) VALUES (?,?,?,?,?,?)",
            (os.path.basename(path), sha, kind, now_iso(), self.retrieved,
             json.dumps({k: v for k, v in data.items() if k != "tables"}, ensure_ascii=False)))
        self.batch_id = cur.lastrowid
        for name, body in tables.items():
            if name not in TABLES:
                self.warn(f"Unknown table {name!r}: rows kept in raw_rows only")
            if not isinstance(body, list):
                self.warn(f"Table {name!r} is not a list; skipped")
                continue
            for i, r in enumerate(body):
                self.con.execute("INSERT INTO raw_rows(batch_id, table_name, row_index, json) VALUES (?,?,?,?)",
                                 (self.batch_id, name, i, json.dumps(r, ensure_ascii=False)))
        seen = {}
        for i, r in enumerate(tables.get("Events") or []):
            eid = get(r, "Event ID") if isinstance(r, dict) else None
            if eid and eid in seen:
                self.warn(f"Events: Event ID {eid} appears twice in this file (rows {seen[eid] + 1} and {i + 1}); second row merged into the first")
            if eid:
                seen.setdefault(eid, i)
        handlers = [("Sources", lambda r, i: (self.bump("Sources", "inserted" if not self.con.execute("SELECT 1 FROM sources WHERE url=?", (get(r, "URL"),)).fetchone() else "duplicate_skipped"),
                                              self.register_source(get(r, "URL"), get(r, "Source"), get(r, "Scope / caveat")))),
                    ("Events", self.import_event), ("Standings", self.import_standing), ("Bait Patterns", self.import_bait),
                    ("Conditions", self.import_condition), ("Locations", self.import_location),
                    ("Lake Levels", self.import_lake_level), ("Personal Logs", self.import_personal),
                    ("Lineup", lambda r, i: self.import_lineup(r, i, os.path.basename(path))),
                    ("Coverage Gaps", self.import_scheduled),
                    ("Insights", lambda r, i: self.insert("Insights", "insights", {
                        "finding": get(r, "Finding"), "evidence": get(r, "Evidence"), "caveat": get(r, "Caveat"),
                        "origin": "imported"}, row_hash("Insights", "", r)))]
        for name, fn in handlers:
            for i, r in enumerate(tables.get(name) or []):
                if not isinstance(r, dict):
                    self.warn(f"{name} row {i + 1} is not an object; kept in raw_rows only")
                    continue
                self.bump(name, "input")
                fn(r, i)
        self.flag_repeated_results()
        self.quality_warnings()
        self.con.execute("UPDATE import_batches SET row_counts=?, warnings=? WHERE id=?",
                         (json.dumps(self.counts), json.dumps(self.warnings, ensure_ascii=False), self.batch_id))
        self.con.commit()
        return {"batch_id": self.batch_id, "already_imported": False, "file": os.path.basename(path),
                "counts": self.counts, "warnings": self.warnings}

    def quality_warnings(self):
        for e in rows(self.con, "SELECT * FROM events WHERE batch_id=?", (self.batch_id,)):
            if e["start_date"] is None:
                self.warn(f"{e['event_id']} {e['tournament']}: date unknown ({e['date_note'] or 'no note'})")
            if e["winner"] is None and e["occurrence_status"] != "scheduled":
                self.warn(f"{e['event_id']} {e['tournament']}: winner unknown")
            if e["winning_weight_lb"] is None and e["occurrence_status"] != "scheduled":
                self.warn(f"{e['event_id']} {e['tournament']}: winning weight unknown")
        n = self.con.execute("SELECT count(*) c FROM lake_levels WHERE batch_id=? AND datum='Unverified'", (self.batch_id,)).fetchone()["c"]
        if n:
            self.warn(f"{n} lake level(s) have an unverified vertical datum and are not compared with other levels")


def import_file(con, path, kind="update"):
    return Importer(con).run(path, kind)


def summary_markdown(result):
    out = [f"# Ingestion summary: {result['file']}", "", f"Batch {result['batch_id']}"
           + (" (already imported; no changes)" if result["already_imported"] else ""), ""]
    if result["counts"]:
        out += ["| Table | In file | Inserted | Duplicates skipped | Merged into existing | Conflicts | Not loaded |", "|---|---|---|---|---|---|---|"]
        for t, c in result["counts"].items():
            out.append(f"| {t} | {c['input']} | {c['inserted']} | {c['duplicate_skipped']} | {c['merged']} | {c['conflicts']} | {c['not_loaded']} |")
        out.append("")
    out.append(f"## Warnings ({len(result['warnings'])})")
    out += [f"- {w}" for w in result["warnings"]] or ["- none"]
    return "\n".join(out) + "\n"


def resolve_conflict(con, conflict_id, accept):
    """accept='existing' keeps the stored value; 'incoming' applies the logged value, keeping the old version."""
    c = con.execute("SELECT * FROM conflicts WHERE id=?", (conflict_id,)).fetchone()
    if c is None:
        raise ValueError(f"No conflict {conflict_id}")
    if c["resolution"]:
        raise ValueError(f"Conflict {conflict_id} is already resolved ({c['resolution']})")
    if accept not in ("existing", "incoming"):
        raise ValueError("accept must be 'existing' or 'incoming'")
    if accept == "incoming":
        if c["kind"] != "event_field":
            raise ValueError("Only event field conflicts can be applied automatically; for other tables, import a corrected batch")
        imp = Importer(con)
        imp.batch_id = c["batch_id"]
        imp.save_version(c["event_id"], f"before resolving conflict {conflict_id} ({c['field']})")
        val = c["incoming_value"]
        if c["field"] in ("winning_weight_lb", "big_bass_lb"):
            val = float(val)
        elif c["field"] == "field_size":
            val = int(float(val))
        con.execute(f"UPDATE events SET {c['field']}=?, updated_at=? WHERE event_id=?", (val, now_iso(), c["event_id"]))
        cur = Importer.finish(dict(con.execute("SELECT * FROM events WHERE event_id=?", (c["event_id"],)).fetchone()))
        con.execute("UPDATE events SET multiday=?, days=?, dedup_key=? WHERE event_id=?",
                    (cur["multiday"], cur["days"], cur["dedup_key"], c["event_id"]))
    con.execute("UPDATE conflicts SET resolution=?, resolved_at=? WHERE id=?", (accept, now_iso(), conflict_id))
    con.commit()
