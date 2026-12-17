"""Weekly run: take in new batches, check sources, look up conditions, write the report.

The window is the previous seven days plus a 30-day lookback for results that were
published late. Source checks only read public pages that robots.txt allows; a page
that refuses is recorded as unavailable and left alone.
"""
import glob
import hashlib
import os
import re
import time
import urllib.error
import urllib.request
import urllib.robotparser
from datetime import date, timedelta
from urllib.parse import urlparse

from . import analysis, enrich, export, importer, recommend, report, units
from .db import ROOT, now_iso, rows


def window(as_of):
    return {"week_start": as_of - timedelta(days=7), "week_end": as_of - timedelta(days=1),
            "lookback_start": as_of - timedelta(days=37), "lookback_end": as_of - timedelta(days=8)}


def ingest_inbox(con, inbox):
    results = []
    for path in sorted(glob.glob(os.path.join(inbox, "*.json"))):
        try:
            results.append(importer.import_file(con, path, "update"))
        except (ValueError, OSError) as err:
            results.append({"file": os.path.basename(path), "batch_id": None, "already_imported": False, "counts": {},
                            "warnings": [f"NOT IMPORTED: {err}"]})
    return results


def visible_text(html):
    html = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"(?s)<[^>]+>", " ", html)).strip()


def check_sources(con, snapshot_dir, delay=1.5, opener=None):
    """Fetch each registered source once. Returns one outcome row per source."""
    robots, last_hit, out = {}, {}, []
    os.makedirs(snapshot_dir, exist_ok=True)
    for s in rows(con, "SELECT * FROM sources ORDER BY url"):
        u = urlparse(s["url"])
        outcome, status, sha, changed, note = "error", None, None, None, None
        try:
            if u.scheme not in ("http", "https"):
                raise ValueError("not a web address")
            host = f"{u.scheme}://{u.netloc}"
            if host not in robots:
                rp = urllib.robotparser.RobotFileParser(host + "/robots.txt")
                try:
                    rp.read()
                except Exception as err:   # robots.txt unreachable: do not fetch
                    rp = None
                    note = f"robots.txt unreachable ({err.__class__.__name__})"
                robots[host] = rp
            rp = robots[host]
            if rp is None:
                outcome, note = "unavailable", note or "robots.txt unreachable; page not fetched"
            elif not rp.can_fetch(enrich.USER_AGENT, s["url"]):
                outcome, note = "not_permitted", "robots.txt does not allow automated reading; check by hand"
            else:
                wait = delay - (time.time() - last_hit.get(host, 0))
                if wait > 0:
                    time.sleep(wait)
                req = urllib.request.Request(s["url"], headers={"User-Agent": enrich.USER_AGENT})
                with (opener or urllib.request.urlopen)(req, timeout=30) as r:
                    status = r.status
                    body = r.read(3_000_000).decode("utf-8", "replace")
                last_hit[host] = time.time()
                sha = hashlib.sha256(visible_text(body).encode()).hexdigest()
                prev = con.execute("SELECT sha256 FROM source_checks WHERE source_id=? AND sha256 IS NOT NULL ORDER BY id DESC LIMIT 1",
                                   (s["id"],)).fetchone()
                changed = None if prev is None else int(prev["sha256"] != sha)
                outcome = "first_check" if prev is None else "changed" if changed else "unchanged"
                with open(os.path.join(snapshot_dir, sha[:16] + ".html"), "w", encoding="utf-8") as fh:
                    fh.write(body)
        except urllib.error.HTTPError as err:
            status, outcome, note = err.code, "unavailable", f"HTTP {err.code}; not retried or worked around"
        except Exception as err:
            outcome, note = "unavailable", f"{err.__class__.__name__}: {err}"[:200]
        con.execute("INSERT INTO source_checks(source_id, checked_at, outcome, http_status, sha256, changed, note) VALUES (?,?,?,?,?,?,?)",
                    (s["id"], now_iso(), outcome, status, sha, changed, note))
        out.append({"name": s["name"], "url": s["url"], "outcome": outcome, "http_status": status, "note": note})
    con.commit()
    return out


def next_saturday(d):
    return d + timedelta(days=(5 - d.weekday()) % 7 or 7)


def run(con, as_of=None, online=False, inbox=None, out_dir=None, target=None):
    as_of = as_of or date.today()
    inbox = inbox or os.path.join(ROOT, "inbox")
    out_dir = out_dir or ROOT
    w = window(as_of)
    notes = []
    batches = ingest_inbox(con, inbox)
    enrich.enrich_moon(con)
    checks = None
    if online:
        try:
            r = enrich.enrich_weather(con, today=as_of)
            if r["skipped_recent"]:
                notes.append("Weather archive lags about five days; not yet looked up for: " + ", ".join(r["skipped_recent"]) + ".")
        except Exception as err:
            notes.append(f"Historical weather unavailable this run: {err}")
        try:
            notes += enrich.enrich_gauges(con, today=as_of)["warnings"]
        except Exception as err:
            notes.append(f"USGS gauges unavailable this run: {err}")
        checks = check_sources(con, os.path.join(out_dir, "data", "snapshots", as_of.isoformat()))
    else:
        notes.append("Offline run: sources were not checked and no weather or gauge values were looked up (add --online).")

    events = [e for e in analysis.load_events(con)]
    def within(e, a, b):
        s = units.parse_date(e["start_date"])
        en = units.parse_date(e["end_date"]) or s
        return bool(s) and s <= b and en >= a
    week = [e for e in events if within(e, w["week_start"], w["week_end"])]
    look = [e for e in events if within(e, w["lookback_start"], w["lookback_end"])]
    new_ids = {b["batch_id"] for b in batches if b.get("batch_id") and not b["already_imported"]}
    late = [e for e in events if e["batch_id"] in new_ids and e not in week] if new_ids else []
    updated = []
    if new_ids:
        marks = ",".join("?" * len(new_ids))
        updated = rows(con, f"SELECT v.event_id, v.reason, e.tournament, e.start_date FROM event_versions v JOIN events e USING(event_id) WHERE v.batch_id IN ({marks})", list(new_ids))
    sched = rows(con, "SELECT * FROM scheduled_events WHERE scheduled_date IS NOT NULL ORDER BY scheduled_date")
    to_check = [s for s in sched if w["lookback_start"].isoformat() <= s["scheduled_date"] <= w["week_end"].isoformat()
                and s["status_code"] != "verified"]
    pending = [e for e in look + week if e["occurrence_status"] == "results_pending" or e["winner"] is None]
    upcoming_s = [s for s in sched if s["scheduled_date"] >= as_of.isoformat()]
    upcoming_e = [e for e in events if e["start_date"] and e["start_date"] >= as_of.isoformat()]

    target = dict(target or {})
    if not target.get("date"):
        nxt = sorted([s["scheduled_date"] for s in upcoming_s] + [e["start_date"] for e in upcoming_e])
        target["date"] = nxt[0] if nxt else next_saturday(as_of).isoformat()
        target_note = ("the next event on record" if nxt else "next Saturday; no upcoming event is on record")
    else:
        target_note = "the date you supplied"
    rec = recommend.build(con, target)
    recommend.save_generated(con, rec)

    L = [f"# Lake Okeechobee weekly tournament intelligence", "", f"As of **{as_of}** (run {now_iso()}).",
         f"Window: {w['week_start']} to {w['week_end']}, plus late-publication lookback {w['lookback_start']} to {w['lookback_end']}.", "",
         report.KEY, ""]
    L += ["## This run", ""]
    for b in batches:
        tot = sum(c["inserted"] for c in b["counts"].values()) if b["counts"] else 0
        conf = sum(c["conflicts"] for c in b["counts"].values()) if b["counts"] else 0
        L.append(f"- Inbox file `{b['file']}`: " + ("already imported earlier, nothing changed" if b["already_imported"]
                 else f"{tot} rows added, {conf} conflicts, {len(b['warnings'])} warnings"))
        L += [f"  - {x}" for x in b["warnings"][:12]]
    if not batches:
        L.append("- No new data files in the inbox.")
    L += [f"- {n}" for n in notes]
    L.append("")
    if checks is not None:
        L += ["### Source checks", "",
              "A changed page is a prompt to read it, not a result. Nothing is taken from a page automatically.", "",
              report.table(["Source", "Outcome", "Note", "Link"],
                           [[c["name"] or "-", c["outcome"].replace("_", " "), c["note"] or "", report.link(c["url"], "open")] for c in checks])]
    L += [f"## Events in the last seven days ({len(week)})", "", report.results_table(week)]
    L += [f"## Late updates ({len(late) + len(updated)})", ""]
    if late or updated:
        L += [report.results_table(late)] if late else []
        L += [f"- {u['event_id']} {u['tournament']} ({u['start_date']}): {u['reason']}" for u in updated]
    else:
        L.append("_No earlier event was added or changed in this run._")
    L += ["", f"## Earlier events inside the 30-day lookback ({len(look)})", "", report.results_table(look)]
    L += ["## Results still to find in the window", "",
          report.table(["Date", "Trail / tournament", "Division / event", "Status", "Source"],
                       [[s["scheduled_date"], s["trail"], report.val(s["division_event"]), report.val(s["status"]), report.link(s["source_url"])] for s in to_check]
                       + [[report.dates(e), e["tournament"], report.val(e["format"]), report.val(e["verification_status"]), report.link(e["source_url"])] for e in pending])]
    L += [f"## Evidence for events in the window and lookback", ""] + report.event_detail(week + [e for e in look if e not in week])
    L += ["## Upcoming events", ""]
    verified = [s for s in upcoming_s if s["status_code"] == "verified"] + [e for e in upcoming_e if e["occurrence_status"] == "scheduled" and "verified" in (e["verification_status"] or "").lower()]
    L.append(f"Verified upcoming events: {len(verified)}." + ("" if verified else " None is verified; the dates below come from schedules that have not been confirmed."))
    L += ["", report.table(["Date", "Trail / tournament", "Division / event", "Status", "Source"],
                           [[s["scheduled_date"], s["trail"], report.val(s["division_event"]), report.val(s["status"]), report.link(s["source_url"])] for s in upcoming_s]
                           + [[report.dates(e), e["tournament"], report.val(e["format"]), report.val(e["verification_status"]), report.link(e["source_url"])] for e in upcoming_e])]
    L.append(report.recommendation_md(rec, f"## Recommendations for {target['date']} ({target_note})"))
    season = units.season_of(target["date"])
    for by in ("technique", "color", "area"):
        L.append(report.summary_md(analysis.summarize(con, by, season=season)).replace("## Summary by", f"## {season} patterns by"))
    L.append(report.coverage_md(con))
    md_path = os.path.join(out_dir, "reports", f"weekly-{as_of}.md")
    os.makedirs(os.path.dirname(md_path), exist_ok=True)
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))
    xlsx_path = os.path.join(out_dir, "exports", f"okeechobee-intel-{as_of}.xlsx")
    export.export(con, xlsx_path, os.path.join(out_dir, "exports", f"csv-{as_of}"), rec)
    return {"report": md_path, "xlsx": xlsx_path, "week_events": len(week), "lookback_events": len(look),
            "batches": batches, "checks": checks, "notes": notes, "target": rec["target"]}
