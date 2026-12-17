"""Command line: python -m okee <command>. Run with --help for the list."""
import argparse
import json
import os
import sys
from datetime import date

from . import analysis, db, enrich, export, importer, recommend, report, units, weekly

SEED = os.path.join(db.ROOT, "data", "seed", "okeechobee_intelligence.json")


def add_target(p):
    p.add_argument("--date", help="target date YYYY-MM-DD")
    p.add_argument("--front", choices=recommend.FRONTS, help="expected front / temperature trend")
    p.add_argument("--water-f", type=float, help="expected water temperature, F")
    p.add_argument("--wind-mph", type=float)
    p.add_argument("--wind-dir", help="for example N or SW")
    p.add_argument("--clarity", help="for example clear, stained, muddy")
    p.add_argument("--lake-trend", choices=["rising", "falling", "steady"])
    p.add_argument("--lake-ft", type=float, help="expected lake level in feet; past events within 0.75 ft weigh more")


def target_of(a):
    return {"date": a.date, "front": a.front, "water_f": a.water_f, "wind_mph": a.wind_mph, "wind_dir": a.wind_dir,
            "clarity": a.clarity, "lake_trend": a.lake_trend, "lake_ft": getattr(a, "lake_ft", None)}


def write(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def cmd_import(con, a, kind="update"):
    res = importer.import_file(con, a.file, kind)
    md = importer.summary_markdown(res)
    path = write(os.path.join(db.ROOT, "reports", f"ingestion-batch-{res['batch_id']}.md"), md) if not res["already_imported"] else None
    print(md)
    if path:
        print(f"Saved: {path}")


def cmd_status(con, a):
    for t in ("events", "standings", "bait_patterns", "conditions", "condition_observations", "lake_levels", "locations", "personal_logs",
              "recommendations", "scheduled_events", "sources", "insights", "raw_rows", "import_batches", "event_versions"):
        print(f"{t:24} {con.execute(f'SELECT count(*) FROM {t}').fetchone()[0]}")
    print(f"{'open conflicts':24} {con.execute('SELECT count(*) FROM conflicts WHERE resolution IS NULL').fetchone()[0]}")
    print(f"{'open backlog items':24} {con.execute('SELECT count(*) FROM source_backlog WHERE status=?', ('open',)).fetchone()[0]}")


def cmd_enrich(con, a):
    print(f"Moon phase calculated for {enrich.enrich_moon(con)} dated events.")
    if not a.online:
        print("Offline: weather and gauges not looked up (add --online).")
        return
    try:
        r = enrich.enrich_weather(con)
        print(f"Modelled weather stored for {r['events']} events." + (f" Too recent for the archive: {', '.join(r['skipped_recent'])}." if r["skipped_recent"] else ""))
    except Exception as err:
        print(f"Weather unavailable: {err}")
    try:
        r = enrich.enrich_gauges(con)
        print(f"Measured lake level stored for {r['events']} events.")
        for w in r["warnings"]:
            print("  warning:", w)
    except Exception as err:
        print(f"USGS gauges unavailable: {err}")
    try:
        r = enrich.enrich_flows(con)
        print(f"Water released through the outlets stored for {r['events']} events." + (f" Unavailable: {', '.join(r['failed_sites'])}." if r["failed_sites"] else ""))
    except Exception as err:
        print(f"USGS flows unavailable: {err}")
    r = enrich.enrich_water_estimate(con)
    if r["fit"]:
        print(f"Water temperature estimated for {r['events']} events from air temperature (fit on {r['fit']['tournaments']} gauge-measured "
              f"tournaments, typically within {r['fit']['typical_error_f']} F).")
    else:
        print("Water temperature not estimated: too few gauge-measured tournaments to fit.")


def cmd_summary(con, a):
    f = {"date_from": a.date_from, "date_to": a.date_to, "season": a.season, "month": a.month, "tournament": a.tournament,
         "format": a.format, "division": a.division, "technique": a.technique, "bait": a.bait, "color": a.color, "cover": a.cover,
         "area": a.area, "conditions": a.conditions, "front": a.front,
         "multiday": None if a.days is None else a.days == "multi"}
    if a.by == "division":
        res = analysis.division_performance(con, **f)
        print(json.dumps(res, indent=2) if a.json else report.table(
            ["Division", "Days", "Unique events", "Event IDs", "1st median lb", "1st min lb", "1st max lb", "Note"],
            [[r["division"], r["days"], r["unique_events"], ", ".join(r["event_ids"]), report.val(r["first_place_median_lb"]),
              report.val(r["first_place_min_lb"]), report.val(r["first_place_max_lb"]), r["note"]] for r in res]))
        return
    s = analysis.summarize(con, a.by, **f)
    print(json.dumps(s, indent=2) if a.json else report.summary_md(s))


def cmd_recommend(con, a):
    t = target_of(a)
    if not t["date"]:
        sys.exit("recommend needs --date YYYY-MM-DD")
    if units.parse_date(t["date"]) is None:
        sys.exit("--date must be YYYY-MM-DD")
    enrich.enrich_moon(con)
    rec = recommend.build(con, t)
    recommend.save_generated(con, rec)
    if a.json:
        print(json.dumps(rec, indent=2, default=str))
        return
    md = "# Okeechobee recommendations\n\n" + report.KEY + "\n" + report.recommendation_md(rec)
    path = write(os.path.join(db.ROOT, "reports", f"recommendation-{t['date']}.md"), md)
    print(md)
    print(f"Saved: {path}")


def cmd_weekly(con, a):
    as_of = units.parse_date(a.as_of) if a.as_of else date.today()
    if as_of is None:
        sys.exit("--as-of must be YYYY-MM-DD")
    r = weekly.run(con, as_of=as_of, online=a.online, target=target_of(a))
    print(f"Report: {r['report']}\nExcel:  {r['xlsx']}")
    print(f"Events in the last seven days: {r['week_events']}; in the 30-day lookback: {r['lookback_events']}")
    for b in r["batches"]:
        print(f"Inbox {b['file']}: {'already imported' if b['already_imported'] else str(len(b['warnings'])) + ' warnings'}")
    if r["checks"] is not None:
        tally = {}
        for c in r["checks"]:
            tally[c["outcome"]] = tally.get(c["outcome"], 0) + 1
        print("Source checks: " + ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in sorted(tally.items())))
    for n in r["notes"]:
        print("Note:", n)


def cmd_export(con, a):
    as_of = date.today().isoformat()
    path = a.out or os.path.join(db.ROOT, "exports", f"okeechobee-intel-{as_of}.xlsx")
    names = export.export(con, path, os.path.splitext(path)[0] + "-csv")
    print(f"Wrote {path} ({len(names)} sheets) and CSV files beside it.")


def cmd_backtest(con, a):
    from . import backtest
    r = backtest.report(con)
    print("Each past tournament is hidden, ranked from the others, and compared with what its source reported.")
    for k, v in r.items():
        print(f"  {k.replace('_', ' ')}: " + ", ".join(f"{m} {x}" for m, x in v.items()))


def cmd_refresh(con, a):
    from . import mine
    r = mine.refresh(con, force=a.force)
    if not r:
        print(f"Nothing to refresh: no tournament of yours is within {mine.WINDOW_DAYS} days, or today's look is already saved.")
    for x in r:
        if not x["ok"]:
            print(f"{x.get('name', '')}: not refreshed ({x['reason']})")
        elif x["first_look"]:
            print(f"{x['name']}: first forecast look saved.")
        else:
            print(f"{x['name']}: " + ("; ".join(x["changes"]) if x["changes"] else "no change worth flagging."))


def cmd_offline(con, a):
    from . import offline
    from . import onwater
    w = offline.write_all(con)
    w += onwater.write_all(con)
    print("\n".join(f"Saved {p}" for p in w) if w else "No upcoming tournament on your list, so nothing was saved.")


def cmd_satellite(con, a):
    from . import satellite
    print(f"Latest images read: {satellite.refresh_current(con)}")
    r = satellite.enrich_events(con, log=print)
    print(f"Satellite clarity and algae stored for {r['events']} more tournaments; {r['without_clear_image']} had no clear image in the week before.")


def cmd_history(con, a):
    from . import history
    print(f"Hourly weather added: {history.refresh_weather(con)} hours")
    print(f"Lake-level history added: {history.refresh_lake_history(con)} days")
    print(f"Fronts found: {con.execute('SELECT count(*) FROM fronts').fetchone()[0]}")
    print(f"Tournaments tagged with front cycle and week before: {history.enrich_events(con)['events']}")


def cmd_watertemp(con, a):
    from datetime import date
    from . import watertemp
    start = date.fromisoformat(a.start) if a.start else date(2013, 4, 1)
    print(f"Landsat passes read: {watertemp.history(con, start, date.today(), log=print)}")
    print(f"Checked against the USGS outlet gauges: {watertemp.check(con)}")
    print(f"Tournaments with a satellite water temperature: {watertemp.enrich_events(con)['events']}")


def cmd_grass(con, a):
    from datetime import date
    from . import grass
    start = date.fromisoformat(a.start) if a.start else date(2017, 1, 1)
    print(f"Sentinel-2 passes read for green cover: {grass.history(con, start, log=print)}")
    for r in grass.report(con)["areas"]:
        print(f"{r['area']}: {r['latest']['green']:.0%} green on {r['latest']['date']}" + (f" ({'; '.join(r['flags'])})" if r["flags"] else ""))


def cmd_web(con, a):
    from . import webbuild
    r = webbuild.build(con)
    print(f"Web copy written to {r['dir']} (page {r['page_bytes'] // 1024} KB, data {r['data_bytes'] // 1024} KB), as of {r['saved']}.")


def cmd_conflicts(con, a):
    c = db.rows(con, "SELECT * FROM conflicts ORDER BY id")
    print(report.table(["#", "Kind", "Event", "Field", "Kept", "Incoming", "Detail", "Resolution"],
                       [[x["id"], x["kind"], report.val(x["event_id"]), report.val(x["field"]), report.val(x["existing_value"]),
                         report.val(x["incoming_value"]), report.val(x["detail"]), x["resolution"] or "open"] for x in c]))


def cmd_resolve(con, a):
    importer.resolve_conflict(con, a.id, a.accept)
    print(f"Conflict {a.id} resolved: kept the {a.accept} value. The earlier version is in event_versions.")


def cmd_backlog(con, a):
    if a.add:
        con.execute("INSERT OR IGNORE INTO source_backlog(item, detail, created_at) VALUES (?,?,?)", (a.add, a.detail, db.now_iso()))
    if a.done:
        con.execute("UPDATE source_backlog SET status='done' WHERE id=?", (a.done,))
    con.commit()
    b = db.rows(con, "SELECT * FROM source_backlog ORDER BY status DESC, id")
    print(report.table(["#", "Status", "Item", "Detail"], [[x["id"], x["status"], x["item"], report.val(x["detail"])] for x in b]))


def cmd_log(con, a):
    if units.parse_date(a.date) is None:
        sys.exit("--date must be YYYY-MM-DD")
    row = {"Date": a.date, "Lake / area": a.area, "Bait": a.bait, "Color": a.color, "Weight oz": a.weight_oz,
           "Presentation": a.presentation, "Outcome": a.outcome, "Conditions": a.conditions, "Evidence": "User log"}
    imp = importer.Importer(con)
    imp.import_personal(row, 0)
    con.commit()
    print("Personal log saved." if imp.counts["Personal Logs"]["inserted"] else "That exact log entry already exists; nothing added.")


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="okee", description="Lake Okeechobee tournament intelligence")
    p.add_argument("--db", help="database file (default data/okeechobee.db)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init", help="create the database and import the seed JSON")
    s.add_argument("--seed", default=SEED)
    s = sub.add_parser("import", help="import a weekly update JSON (same table layout as the seed)")
    s.add_argument("file")
    sub.add_parser("status", help="row counts")
    s = sub.add_parser("enrich", help="look up conditions for event dates (moon offline; weather and gauges with --online)")
    s.add_argument("--online", action="store_true")
    s = sub.add_parser("summary", help="filterable summary; counts unique events")
    s.add_argument("--by", required=True, choices=analysis.GROUPS)
    for f in ("date-from", "date-to", "season", "month", "tournament", "format", "division", "technique", "bait", "color", "cover", "area", "conditions"):
        s.add_argument("--" + f)
    s.add_argument("--front", choices=["cold_front", "post_front", "warming", "cooling", "stable"])
    s.add_argument("--days", choices=["one", "multi"], help="one-day or multi-day events only")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("recommend", help="ranked seven-rod co-angler lineup for a date and expected conditions")
    add_target(s)
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("weekly", help="weekly run: inbox, source checks, report, Excel")
    s.add_argument("--as-of", help="run date YYYY-MM-DD (default today)")
    s.add_argument("--online", action="store_true", help="check sources and look up weather and gauges")
    add_target(s)
    s = sub.add_parser("export", help="write the Excel workbook and CSV files")
    s.add_argument("--out")
    sub.add_parser("conflicts", help="list contradictory values")
    s = sub.add_parser("refresh", help="week-of refresh: forecast and lake level for your upcoming tournaments, with changes flagged")
    s.add_argument("--force", action="store_true", help="refresh even if today's look is already saved")
    sub.add_parser("offline", help="save a read-only page per upcoming tournament into the offline folder, for your phone")
    sub.add_parser("history", help="hourly lake weather since 2000, cold fronts, lake-level history; tags each tournament with its front cycle and week before")
    w = sub.add_parser("watertemp", help="lake surface temperature from Landsat thermal images since 2013 (slow the first time)")
    w.add_argument("--start", help="first date to read, YYYY-MM-DD (default 2013-04-01)")
    g = sub.add_parser("grass", help="green cover (grass, pads, floating mats) at each mapped area from Sentinel-2 images since 2017 (slow the first time)")
    g.add_argument("--start", help="first month to read, YYYY-MM-DD (default 2017-01-01)")
    sub.add_parser("satellite", help="water clarity and algae from Sentinel-2 images: the latest, and each past tournament since 2016 (slow the first time)")
    sub.add_parser("web", help="build a copy of the whole app that runs in one web page (the web folder)")
    sub.add_parser("backtest", help="check how well the ranking predicts past tournaments")
    s = sub.add_parser("resolve-conflict", help="settle a conflict; the earlier version is kept")
    s.add_argument("id", type=int)
    s.add_argument("--accept", required=True, choices=["existing", "incoming"])
    s = sub.add_parser("backlog", help="list, add or close source backlog items")
    s.add_argument("--add")
    s.add_argument("--detail")
    s.add_argument("--done", type=int)
    s = sub.add_parser("log", help="add a personal fishing log entry")
    for f, req in (("date", True), ("area", True), ("bait", True), ("outcome", True), ("color", False), ("presentation", False), ("conditions", False)):
        s.add_argument("--" + f, required=req)
    s.add_argument("--weight-oz", type=float)
    s = sub.add_parser("ui", help="open the web app on this computer (http://127.0.0.1:8765)")
    s.add_argument("--port", type=int, default=8765)
    a = p.parse_args(argv)
    con = db.connect(a.db)
    if a.cmd == "ui":
        con.close()
        from . import server
        return server.serve(a.db, a.port)
    try:
        if a.cmd == "init":
            a.file = a.seed
            cmd_import(con, a, "seed")
        else:
            {"import": cmd_import, "status": cmd_status, "enrich": cmd_enrich, "summary": cmd_summary, "recommend": cmd_recommend,
             "weekly": cmd_weekly, "export": cmd_export, "conflicts": cmd_conflicts, "backtest": cmd_backtest, "refresh": cmd_refresh, "offline": cmd_offline, "web": cmd_web, "satellite": cmd_satellite, "history": cmd_history, "watertemp": cmd_watertemp, "grass": cmd_grass, "resolve-conflict": cmd_resolve,
             "backlog": cmd_backlog, "log": cmd_log}[a.cmd](con, a)
    except (ValueError, FileNotFoundError) as err:
        sys.exit(f"Error: {err}")
    finally:
        con.close()


if __name__ == "__main__":
    main()
