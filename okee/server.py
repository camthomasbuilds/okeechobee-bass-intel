"""Local web app: python -m okee ui. Listens on this computer only (127.0.0.1)."""
import json
import os
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import analysis, db, edge, enrich, importer, mine, recommend, units, weekly

UI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "index.html")


def num(v):
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


def slim(e):
    keys = ("event_id", "tournament", "trail", "start_date", "end_date", "date_note", "format", "format_class", "days", "multiday",
            "launch_ramp", "field_size", "winner", "winning_weight_lb", "big_bass_lb", "occurrence_status", "verification_status",
            "evidence_class", "season", "source_url")
    d = {k: e[k] for k in keys}
    d["techniques"] = sorted({g for b in e["baits"] for g in b["technique_groups"]})
    d["has"] = {"standings": len(e["standings"]), "baits": len(e["baits"]), "locations": len(e["locations"]),
                "conditions": len(e["conditions"]), "observations": len(e["obs"])}
    d["front_reported"], d["front_inferred"] = e["front_reported"], e["front_inferred"]
    d["cond"] = e["cond"]
    return d


def load_json(*parts):
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts), encoding="utf-8") as fh:
        return json.load(fh)


def map_data(con):
    """Named areas and ramps from the evidence, joined to looked-up positions. Unmatched names stay unplaced."""
    places = load_json("places.json")["places"]
    lake = load_json("ui", "lake.json")
    found = {}

    def add(name, kind, item):
        place = next((p for p in places if any(m in name.lower() for m in p.get("match", []))), None)
        key = (place["name"], "placed") if place else (name, kind)
        g = found.setdefault(key, {"name": key[0], "kind": place["kind"] if place else kind, "placed": bool(place),
                                   "as_reported": set(), "events": {}, "logs": [],
                                   **({k: place.get(k) for k in ("lat", "lon", "label", "source", "url", "note")} if place else {})})
        g["as_reported"].add(name)
        if "event_id" in item:
            e = g["events"].setdefault(item["event_id"], dict(item, roles=set(), details=set()))
            e["roles"].add(item["role"])
            if item.get("detail"):
                e["details"].add(item["detail"])
        else:
            g["logs"].append(item)

    for e in analysis.load_events(con):
        base = {"event_id": e["event_id"], "tournament": e["tournament"], "start_date": e["start_date"], "winner": e["winner"],
                "winning_weight_lb": e["winning_weight_lb"], "days": e["days"], "personal": e["evidence_class"] == "personal_log"}
        for l in e["locations"]:
            for name in l["area_groups"]:
                add(name, "area", dict(base, role="fished", detail=" - ".join(x for x in (l["technique"], l["cover_or_depth_original"]) if x and x.lower() != "not disclosed")))
        for b in e["baits"]:
            for name in b["area_groups"]:
                add(name, "area", dict(base, role="fished", detail=b["technique"]))
        if e["launch_ramp"]:
            add(e["launch_ramp"], "ramp", dict(base, role="launch"))
    for lg in db.rows(con, "SELECT * FROM personal_logs WHERE is_okeechobee=1 ORDER BY date"):
        add(lg["lake_area"], "personal", {"date": lg["date"], "bait": lg["bait"], "outcome": lg["outcome"]})
    out = []
    for g in found.values():
        g["as_reported"] = sorted(g["as_reported"])
        g["events"] = sorted(({**e, "roles": sorted(e["roles"]), "details": sorted(e["details"])} for e in g["events"].values()),
                             key=lambda e: e["start_date"] or "", reverse=True)
        out.append(g)
    return {"lake": lake, "towns": [p for p in places if p["kind"] == "town"],
            "pins": sorted((g for g in out if g["placed"]), key=lambda g: -len(g["events"])),
            "unplaced": sorted((g for g in out if not g["placed"]), key=lambda g: (g["kind"], g["name"]))}


def api(con, path, q, body=None):
    g = lambda k: (q.get(k) or [None])[0] or None
    if path == "/api/overview":
        ev = analysis.load_events(con)
        dated = [e["start_date"] for e in ev if e["start_date"]]
        last = con.execute("SELECT file, imported_at FROM import_batches ORDER BY id DESC LIMIT 1").fetchone()
        return {"today": date.today().isoformat(), "next_saturday": weekly.next_saturday(date.today()).isoformat(),
                "events": len(ev), "first_date": min(dated) if dated else None, "last_date": max(dated) if dated else None,
                "confirmed": sum(1 for e in ev if e["occurrence_status"] == "confirmed_held"),
                "bait_events": sum(1 for e in ev if e["baits"]),
                "personal_logs": con.execute("SELECT count(*) FROM personal_logs").fetchone()[0],
                "open_conflicts": con.execute("SELECT count(*) FROM conflicts WHERE resolution IS NULL").fetchone()[0],
                "last_import": dict(last) if last else None,
                "latest_lake": next(iter(db.rows(con, "SELECT date, elevation_ft FROM lake_levels WHERE basis='measured' ORDER BY date DESC LIMIT 1")), None)}
    if path == "/api/events":
        return [slim(e) for e in analysis.load_events(con)]
    if path == "/api/event":
        for e in analysis.load_events(con):
            if e["event_id"] == g("id"):
                e = dict(e)
                e["obs"] = sorted(e["obs"].values(), key=lambda o: o["variable"])
                e["versions"] = con.execute("SELECT count(*) FROM event_versions WHERE event_id=?", (e["event_id"],)).fetchone()[0]
                return e
        return None
    if path == "/api/recommend":
        d = g("date") or weekly.next_saturday(date.today()).isoformat()
        if units.parse_date(d) is None:
            raise ValueError("date must be YYYY-MM-DD")
        target = {"date": d, "front": g("front"), "water_f": num(g("water_f")), "wind_mph": num(g("wind_mph")),
                  "wind_dir": g("wind_dir") or None, "clarity": g("clarity"), "lake_trend": g("lake_trend"), "lake_ft": num(g("lake_ft")),
                  "trail": g("trail"), "ramp": g("ramp"), "who": g("who"), "sky": g("sky")}
        rec = recommend.build(con, target)
        bs = mine.back_seat(con, target, g("boater"), everyone=rec if rec["who"] == "all" else None)
        box = mine.tackle(con)
        rec["back_seat"] = bs
        rec["boater_styles"] = [[k, v["label"]] for k, v in mine.STYLES.items()]
        rec["tackle"] = {"lineup": mine.tackle_check(box, rec["lineup"]), "back_seat": mine.tackle_check(box, bs["rods"])} if box else None
        rec["edge"] = edge.for_plan(con, target, g("boater"))
        return rec
    if path == "/api/daylog":
        from . import onwater
        if body is None:
            raise ValueError("Paste a day log")
        d = onwater.to_debrief(onwater.parse_day_log(body.get("text")))
        t = con.execute("SELECT id FROM my_tournaments WHERE date=?", (d["date"],)).fetchone()
        if t:
            d["tournament_id"] = t[0]
        return {"saved": edge.save_debrief(con, d), "bites": d["bites"], "kept": d["fish"]}
    if path == "/api/debriefs":
        if body is not None:
            if body.get("delete") is not None:
                edge.delete_debrief(con, int(body["delete"]))
                return {"deleted": True}
            return {"saved": edge.save_debrief(con, body)}
        return {"debriefs": edge.debriefs(con), "styles": [[k, v["label"]] for k, v in mine.STYLES.items()],
                "techniques": [n for n, _ in analysis.TECHNIQUES],
                "to_debrief": [dict(t, lineup=db.rows(con, "SELECT slot, technique, bait, color, weight FROM my_lineups WHERE tournament_id=? ORDER BY slot", (t["id"],)))
                               for t in db.rows(con, "SELECT t.* FROM my_tournaments t WHERE t.date < ? AND NOT EXISTS"
                                                     " (SELECT 1 FROM my_debriefs d WHERE d.tournament_id=t.id) ORDER BY t.date DESC", (date.today().isoformat(),))]}
    if path == "/api/sprays":
        if body is not None:
            if body.get("delete") is not None:
                con.execute("DELETE FROM spray_notices WHERE id=?", (int(body["delete"]),))
                con.commit()
                return {"deleted": True}
            edge.save_spray(con, body)
            return {"saved": True}
        return {"notices": edge.sprays(con), "fwc_notices": edge.FWC_NOTICES}
    if path == "/api/tackle":
        if body is not None:
            if body.get("delete") is not None:
                con.execute("DELETE FROM my_tackle WHERE id=?", (int(body["delete"]),))
                con.commit()
                return {"deleted": True}
            return {"saved": True, "technique": mine.add_tackle(con, body.get("bait"), body.get("color"), num(body.get("weight_oz")), body.get("technique") or None)}
        return {"items": mine.tackle(con), "techniques": [n for n, _ in analysis.TECHNIQUES]}
    if path == "/api/rods":
        from . import setups
        if body is not None:
            if "rods" in body:
                setups.save_rods(con, body["rods"])
            else:
                setups.save_rod(con, body.get("slot"), body)
            return {"saved": True}
        return {"rods": setups.rods(con), "techniques": [n for n, _ in analysis.TECHNIQUES]}
    if path == "/api/lineup":
        from . import setups
        if body is not None:
            setups.save_lineup(con, body.get("tournament_id"), body.get("rows"))
            return {"saved": True}
        t = next(iter(db.rows(con, "SELECT * FROM my_tournaments WHERE id=?", (int(g("tournament") or 0),))), None)
        if t is None:
            raise ValueError("That tournament is not in your list")
        out = {"tournament": t, "rows": setups.lineup(con, t["id"]), "techniques": [n for n, _ in analysis.TECHNIQUES]}
        if g("suggest"):
            # Back-seat rods first (this is a co-angler's lineup), then the rest of the plan's seven. No technique twice.
            c = mine.card(con, dict(t), date.today())
            picks = []
            for r in c["back_seat_plan"]["rods"] + c["rods"]:
                if r["technique"] not in {p["technique"] for p in picks}:
                    picks.append({k: r.get(k) for k in ("technique", "bait", "color", "weight")})
            filled = [int(x) for x in (g("filled") or "").split(",") if x.strip().isdigit()]
            out["suggestion"] = setups.suggest(setups.rods(con), picks[:7], skip=filled, have=[x for x in (g("have") or "").split("|") if x])
        return out
    if path == "/api/forecast":
        d = units.parse_date(g("date"))
        if d is None:
            raise ValueError("date must be YYYY-MM-DD")
        try:
            return enrich.forecast_for(con, d)
        except Exception as err:
            return {"available": False, "reason": f"The forecast could not be reached ({err})."}
    if path == "/api/fronts":
        from . import history
        return history.report(con)
    if path == "/api/replay":
        from . import history
        return history.replay(con, g("id"))
    if path == "/api/holdup":
        from . import holdup
        return holdup.report(con)
    if path == "/api/biteclock":
        from . import history, solunar
        return {"solunar": solunar.test(con), "weather": {k: v for k, v in history.bite_changes(con).items() if k != "rows"}}
    if path == "/api/timing":
        from . import timing
        return timing.report(con, g("season") or None)
    if path == "/api/study":
        from . import study
        return study.report(con)
    if path == "/api/backtest":
        from . import backtest
        return backtest.report(con)
    if path == "/api/refresh":
        try:
            return {"refreshed": mine.refresh(con, date.today())}
        except Exception as err:
            return {"refreshed": [], "error": str(err)}
    if path == "/api/upcoming":
        if body is not None:
            if body.get("delete") is not None:
                con.execute("DELETE FROM my_tournaments WHERE id=?", (int(body["delete"]),))
                con.execute("DELETE FROM plan_snapshots WHERE tournament_id=?", (int(body["delete"]),))
                con.execute("DELETE FROM my_lineups WHERE tournament_id=?", (int(body["delete"]),))
                con.commit()
                return {"deleted": True}
            if body.get("update") is not None:
                if body.get("boater") not in (None, "") and body["boater"] not in mine.STYLES:
                    raise ValueError("Unknown boater style")
                con.execute("UPDATE my_tournaments SET boater=? WHERE id=?", (body.get("boater") or None, int(body["update"])))
                con.commit()
                return {"saved": True}
            if body.get("refresh"):
                return {"refreshed": mine.refresh(con, force=True)}
            if units.parse_date(body.get("date")) is None:
                raise ValueError("Date is required (YYYY-MM-DD)")
            name, trail = str(body.get("name") or "").strip(), str(body.get("trail") or "").strip() or None
            if not (name or trail):
                raise ValueError("Give the tournament a name or pick its trail")
            ramp = body.get("ramp") or None
            if ramp and ramp not in [r for r, _ in analysis.RAMPS]:
                raise ValueError("Unknown launch area")
            days = int(body["days"]) if str(body.get("days") or "").strip() else None
            con.execute("INSERT INTO my_tournaments(date,name,trail,ramp,days,created_at) VALUES(?,?,?,?,?,?)",
                        (body["date"], name or trail, trail, ramp, days, db.now_iso()))
            con.commit()
            return {"saved": True}
        today = date.today()
        try:
            refreshed = mine.refresh(con, today) if g("refresh") != "0" else []       # once a day per tournament in the forecast window
        except Exception as err:
            refreshed = [{"ok": False, "reason": str(err)}]
        box = mine.tackle(con)
        mine_rows = db.rows(con, "SELECT * FROM my_tournaments ORDER BY date, id")
        trails = db.rows(con, "SELECT trail, count(*) n, max(start_date) last FROM events WHERE evidence_class='tournament' AND trail IS NOT NULL GROUP BY trail ORDER BY n DESC")
        sched = db.rows(con, "SELECT event_id, tournament, trail, start_date, format FROM events WHERE occurrence_status='scheduled' AND start_date>=? ORDER BY start_date", (today.isoformat(),))
        have = {(m["date"], m["trail"]) for m in mine_rows}
        return {"today": today.isoformat(), "refreshed": refreshed,
                "upcoming": [dict(c, lineup_count=len(c["my_lineup"])) for c in (mine.card(con, dict(m), today, box) for m in mine_rows if m["date"] >= today.isoformat())],
                "passed": [dict(m, debriefed=bool(con.execute("SELECT 1 FROM my_debriefs WHERE tournament_id=?", (m["id"],)).fetchone()))
                           for m in mine_rows if m["date"] < today.isoformat()],
                "suggestions": [s for s in sched if (s["start_date"], s["trail"]) not in have],
                "trails": trails, "ramps": [r for r, _ in analysis.RAMPS]}
    if path == "/api/summary":
        f = {"season": g("season"), "format": g("format"), "front": g("front")}
        where = json.loads(g("where") or "[]")
        if not (isinstance(where, list) and all(isinstance(w, list) and len(w) == 2 for w in where)):
            raise ValueError("where must be a list of [grouping, label] pairs")
        return analysis.explore(con, g("by") or "technique", [tuple(w) for w in where], **f)
    if path == "/api/logs":
        if body is not None:
            if units.parse_date(body.get("date")) is None:
                raise ValueError("Date is required (YYYY-MM-DD)")
            for k in ("area", "bait", "outcome"):
                if not str(body.get(k) or "").strip():
                    raise ValueError(f"{k.capitalize()} is required")
            imp = importer.Importer(con)
            imp.import_personal({"Date": body["date"], "Lake / area": body["area"], "Bait": body["bait"], "Color": body.get("color"),
                                 "Weight oz": num(body.get("weight_oz")), "Presentation": body.get("presentation"),
                                 "Outcome": body["outcome"], "Conditions": body.get("conditions"), "Evidence": "User log"}, 0)
            con.commit()
            return {"saved": bool(imp.counts["Personal Logs"]["inserted"])}
        return db.rows(con, "SELECT * FROM personal_logs ORDER BY date DESC, id DESC")
    if path == "/api/map":
        return map_data(con)
    if path == "/api/gaps":
        return {"coverage": analysis.coverage(con),
                "scheduled": db.rows(con, "SELECT * FROM scheduled_events ORDER BY scheduled_date IS NULL, scheduled_date"),
                "conflicts": db.rows(con, "SELECT * FROM conflicts WHERE resolution IS NULL ORDER BY id"),
                "backlog": db.rows(con, "SELECT * FROM source_backlog WHERE status='open' ORDER BY id"),
                "datum": enrich.datum_check(con),
                "sources": db.rows(con, "SELECT s.name, s.url, s.source_type, (SELECT outcome FROM source_checks c WHERE c.source_id=s.id ORDER BY c.id DESC LIMIT 1) outcome,"
                                        " (SELECT checked_at FROM source_checks c WHERE c.source_id=s.id ORDER BY c.id DESC LIMIT 1) checked_at,"
                                        " (SELECT note FROM source_checks c WHERE c.source_id=s.id ORDER BY c.id DESC LIMIT 1) note FROM sources s ORDER BY s.url")}
    return KeyError


class Handler(BaseHTTPRequestHandler):
    db_path = None

    def log_message(self, fmt, *args):
        if "/api/" not in (args[0] if args else ""):
            super().log_message(fmt, *args)

    def send(self, code, body, ctype="application/json; charset=utf-8", filename=None, csp=True):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("X-Content-Type-Options", "nosniff")
        if csp:
            self.send_header("Content-Security-Policy", csp if isinstance(csp, str) else "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self' data:")
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost", "[::1]")

    def handle_api(self, body=None):
        u = urlparse(self.path)
        con = db.connect(self.db_path)
        try:
            res = api(con, u.path, parse_qs(u.query), body)
            if res is KeyError:
                return self.send(404, {"error": "Not found"})
            self.send(200, res)
        except ValueError as err:
            self.send(400, {"error": str(err)})
        finally:
            con.close()

    def do_GET(self):
        if not self.local():
            return self.send(403, {"error": "Local use only"})
        if urlparse(self.path).path in ("/", "/index.html"):
            with open(UI, "rb") as fh:
                return self.send(200, fh.read(), "text/html; charset=utf-8")
        wp = urlparse(self.path).path
        if wp.startswith("/web/"):                                          # try the web copy locally (built by: python -m okee web)
            web = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
            rel = wp[5:] or "index.html"
            f = os.path.join(web, *rel.split("/"))
            if ".." in rel or rel.endswith(".zip") or not os.path.isfile(f):       # .zip refused, as the artifact host refuses it
                return self.send(404, {"error": "Run: python -m okee web"})
            kinds = {".html": "text/html; charset=utf-8", ".json": "application/json", ".js": "text/javascript", ".wasm": "application/wasm", ".zip": "application/zip"}
            with open(f, "rb") as fh:
                # a policy as strict as a hosted page: nothing from any other host
                return self.send(200, fh.read(), kinds.get(os.path.splitext(f)[1], "application/octet-stream"), csp="default-src 'self' 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval' data: blob:")
        if urlparse(self.path).path == "/offline":
            from . import offline
            con = db.connect(self.db_path)
            try:
                q = parse_qs(urlparse(self.path).query)
                name, html = offline.build_one(con, int(q.get("id", ["0"])[0]))
                offline.write_all(con)                      # keep the folder copy in step with the download
                return self.send(200, html.encode("utf-8"), "text/html; charset=utf-8", filename=None if q.get("view") else name)
            except ValueError as err:
                return self.send(404, {"error": str(err)})
            finally:
                con.close()
        self.handle_api()

    def do_POST(self):
        origin = self.headers.get("Origin")
        if not self.local() or (origin and urlparse(origin).hostname not in ("127.0.0.1", "localhost")):
            return self.send(403, {"error": "Local use only"})
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            return self.send(415, {"error": "JSON only"})
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 100_000)) or b"{}")
        except ValueError:
            return self.send(400, {"error": "Bad JSON"})
        self.handle_api(body if isinstance(body, dict) else {})


def serve(db_path=None, port=8765):
    Handler.db_path = db_path
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Okeechobee intelligence is running at http://127.0.0.1:{port}  (Ctrl+C to stop)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
