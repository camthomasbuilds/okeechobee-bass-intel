"""Excel (.xlsx) and CSV export using only the standard library."""
import csv
import os
import re
import zipfile
from xml.sax.saxutils import escape

from . import analysis, enrich


def col(n):
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def clean_xml(s):
    return escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(s)))


def sheet_xml(headers, body):
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
           '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
           '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>',
           "<cols>"]
    for i, h in enumerate(headers):
        width = max([len(str(h))] + [len(str(r[i])) for r in body if i < len(r) and r[i] is not None] + [8])
        out.append(f'<col min="{i + 1}" max="{i + 1}" width="{min(width + 2, 60)}" customWidth="1"/>')
    out.append("</cols><sheetData>")
    for ri, r in enumerate([headers] + body):
        out.append(f'<row r="{ri + 1}">')
        for ci, v in enumerate(r):
            if v is None:
                continue          # unknown stays an empty cell, never 0
            ref = f"{col(ci)}{ri + 1}"
            style = ' s="1"' if ri == 0 else ""
            if isinstance(v, bool):
                v = str(v)
            if isinstance(v, (int, float)):
                out.append(f'<c r="{ref}"{style}><v>{v}</v></c>')
            else:
                out.append(f'<c r="{ref}"{style} t="inlineStr"><is><t xml:space="preserve">{clean_xml(v)}</t></is></c>')
        out.append("</row>")
    out.append("</sheetData></worksheet>")
    return "".join(out)


def write_xlsx(path, sheets):
    """sheets: list of (name, headers, rows). Names are trimmed to Excel's 31 characters."""
    names = [re.sub(r"[\[\]:*?/\\]", " ", n)[:31] for n, _, _ in sheets]
    ct = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
          '<Default Extension="xml" ContentType="application/xml"/>',
          '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
          '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>']
    wb = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>']
    rel = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    for i, n in enumerate(names, 1):
        ct.append(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
        wb.append(f'<sheet name="{clean_xml(n)}" sheetId="{i}" r:id="rId{i}"/>')
        rel.append(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>')
    rel.append(f'<Relationship Id="rId{len(names) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
              '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
              '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
              '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
              '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs></styleSheet>')
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "".join(ct) + "</Types>")
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                  '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", "".join(wb) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", "".join(rel))
        z.writestr("xl/styles.xml", styles)
        for i, (_, headers, body) in enumerate(sheets, 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", sheet_xml(headers, body))


def q(con, sql):
    cur = con.execute(sql)
    return [d[0] for d in cur.description], [list(r) for r in cur.fetchall()]


def build_sheets(con, rec=None):
    sheets = [("Read me", ["Sheet", "What it holds", "Evidence type"], [
        ["Results", "One row per event. Multi-day events are one row. Empty cell = unknown, not zero.", "Tournament evidence (reported unless marked verified)"],
        ["Top standings", "Placings as published", "Tournament evidence"],
        ["Bait patterns", "Winning and top-finisher baits as reported", "Tournament evidence / manufacturer report (see column)"],
        ["Conditions reported", "What sources said about conditions", "Reported"],
        ["Conditions looked up", "Gauge, weather-model and moon values per event", "Measured / modelled / calculated / inferred (see column)"],
        ["Lake levels", "Reported levels and USGS readings, with datum", "Reported or measured"],
        ["Locations", "Fishing areas (not launch ramps). No coordinates.", "Tournament evidence"],
        ["Personal logs", "Your own fishing notes", "Personal observation"],
        ["Recommended lineup", "Generated ranked lineup with the basis of every field", "Suggestion"],
        ["Baseline lineup", "Lineup imported with the seed data and earlier generated lineups", "Suggestion"],
        ["Coverage gaps", "Scheduled or undiscovered events without verified results", "Not evidence"],
        ["Conflicts", "Contradictory values; nothing was overwritten", "Needs verification"],
        ["Source backlog", "What to verify or find next", "To do"],
        ["Sources", "Every source link and its last check", "Registry"]])]
    sheets.append(("Results",) + q(con, "SELECT event_id, start_date, end_date, date_note, tournament, trail, format, format_class, multiday, days,"
                                        " launch_ramp, field_size, winner, winning_weight_lb, winning_weight_original, big_bass_lb, occurrence_status,"
                                        " verification_status, evidence_class, notes, source_url, source_scope, retrieved_date FROM events"
                                        " ORDER BY start_date IS NULL, start_date, event_id"))
    sheets.append(("Top standings",) + q(con, "SELECT s.event_id, e.start_date, e.tournament, s.division, s.rank, s.angler_or_team, s.fish_count,"
                                              " s.weight_lb, s.weight_original, s.big_bass_lb, s.payout, s.source_url FROM standings s JOIN events e USING(event_id)"
                                              " ORDER BY e.start_date, s.event_id, s.division, s.rank"))
    sheets.append(("Bait patterns",) + q(con, "SELECT b.event_id, e.start_date, e.tournament, b.angler, b.technique, b.model, b.color, b.size, b.weight_oz,"
                                              " b.weight_original, b.trailer, b.trailer_color, b.hooks, b.line, b.rig_original, b.retrieve, b.fishing_area,"
                                              " b.evidence, b.evidence_class, b.evidence_status, b.source_url FROM bait_patterns b JOIN events e USING(event_id)"
                                              " ORDER BY e.start_date, b.id"))
    sheets.append(("Conditions reported",) + q(con, "SELECT c.event_id, e.start_date, c.basis, c.summary, c.front_tag, c.air_f, c.water_min_f, c.water_max_f,"
                                                    " c.productive_water_f, c.wind_mph, c.wind_gust_mph, c.wind_direction, c.cloud_rain, c.pressure,"
                                                    " c.pressure_trend, c.moon_phase, c.lake_start_ft, c.lake_end_ft, c.lake_datum, c.clarity, c.context, c.source_url"
                                                    " FROM conditions c JOIN events e USING(event_id) ORDER BY e.start_date, c.id"))
    sheets.append(("Conditions looked up",) + q(con, "SELECT o.event_id, e.start_date, o.variable, o.value, o.value_text, o.unit, o.basis, o.method, o.source_url,"
                                                     " o.retrieved_date FROM condition_observations o JOIN events e USING(event_id)"
                                                     " ORDER BY e.start_date, o.event_id, o.variable"))
    h, b = ["date", "reported_ft", "reported_datum", "usgs_ft", "usgs_datum", "difference_ft", "reported_source"], []
    for d in enrich.datum_check(con):
        b.append([d[k] for k in h])
    lh, lb = q(con, "SELECT date, elevation_ft, datum, basis, source_status, source_url, retrieved_date FROM lake_levels ORDER BY date, basis")
    sheets.append(("Lake levels", lh, lb))
    sheets.append(("Lake datum check", h, b))
    sheets.append(("Locations",) + q(con, "SELECT l.event_id, e.start_date, l.area, l.cover_or_depth_original, l.depth_min_ft, l.depth_max_ft, l.depth_note,"
                                          " l.vegetation, l.bottom, l.position, l.wind_exposure, l.technique, l.limitation, l.source_url"
                                          " FROM locations l JOIN events e USING(event_id) ORDER BY e.start_date, l.id"))
    sheets.append(("Personal logs",) + q(con, "SELECT date, lake_area, is_okeechobee, bait, color, weight_oz, presentation, outcome, conditions, evidence"
                                              " FROM personal_logs ORDER BY date, id"))
    if rec:
        body = []
        for r in rec["lineup"] + rec["backups"]:
            row = [r["rank"], "Lineup" if r["rank"] <= len(rec["lineup"]) else "Backup", r["technique"], r["evidence_tier"], r["score"],
                   ", ".join(r["events"])]
            for k in ("bait", "color", "weight", "trailer", "line", "retrieve", "area_or_cover"):
                row += [r[k]["value"], r[k]["basis"] + (" " + ", ".join(r[k]["refs"]) if r[k]["refs"] else "")]
            row += [r["coangler_suggestion"], r["caveat"], " ".join(r["sources"])]
            body.append(row)
        heads = ["rank", "role", "technique", "evidence_tier", "score", "evidence_events"]
        for k in ("bait", "color", "lure_weight", "trailer", "line", "presentation", "area_or_cover"):
            heads += [k, k + "_basis"]
        t = rec["target"]
        sheets.append(("Recommended lineup", heads + ["coangler_suggestion (not evidence)", "caveat", "sources"], body))
        sheets.append(("Recommendation target", ["field", "value"],
                       [[k, str(v)] for k, v in t.items() if v is not None] + [["note", u] for u in rec["unknowns"]]))
        sheets.append(("Starting locations", ["area", "match_score", "events", "cover_as_reported", "depth", "techniques", "limitation", "sources"],
                       [[a["area"], a["score"], ", ".join(a["events"]), "; ".join(a["cover"]) or None, "; ".join(a["depth"]) or None,
                         "; ".join(a["techniques"]) or None, "; ".join(a["limitations"]) or None, " ".join(a["sources"]) or None] for a in rec["locations"]]))
    sheets.append(("Baseline lineup",) + q(con, "SELECT origin, set_label, rank, bait, color, weight_original, weight_min_oz, weight_max_oz, use_note, evidence_type"
                                                " FROM recommendations ORDER BY origin DESC, set_label, rank"))
    for by in ("season", "technique", "color", "area", "format"):
        s = analysis.summarize(con, by)
        sheets.append((f"By {by}", [by, "unique_events", "event_ids", "winning_weights (split by day-count and format)", "caveat"],
                       [[g["group"], g["unique_events"], ", ".join(g["event_ids"]),
                         "; ".join(f"{x['days']} {x['format_class']}: n={x['events']} median {x['median_lb']} ({x['min_lb']}-{x['max_lb']})" for x in g["weights"]) or None,
                         g["caveat"]] for g in s["groups"]]))
    sheets.append(("Coverage gaps",) + q(con, "SELECT scheduled_date, trail, division_event, status, status_code, source_url FROM scheduled_events"
                                              " ORDER BY scheduled_date IS NULL, scheduled_date"))
    sheets.append(("Conflicts",) + q(con, "SELECT id, kind, table_name, event_id, field, existing_value, incoming_value, detail, recorded_at, resolution FROM conflicts ORDER BY id"))
    sheets.append(("Source backlog",) + q(con, "SELECT id, item, detail, status FROM source_backlog ORDER BY id"))
    sheets.append(("Sources",) + q(con, "SELECT s.name, s.url, s.source_type, s.caveat, (SELECT checked_at FROM source_checks c WHERE c.source_id=s.id ORDER BY c.id DESC LIMIT 1) last_checked,"
                                        " (SELECT outcome FROM source_checks c WHERE c.source_id=s.id ORDER BY c.id DESC LIMIT 1) last_outcome FROM sources s ORDER BY s.url"))
    sheets.append(("Insights (imported)",) + q(con, "SELECT finding, evidence, caveat, origin FROM insights ORDER BY id"))
    return sheets


def export(con, xlsx_path, csv_dir=None, rec=None):
    sheets = build_sheets(con, rec)
    write_xlsx(xlsx_path, sheets)
    if csv_dir:
        os.makedirs(csv_dir, exist_ok=True)
        for name, headers, body in sheets:
            fn = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") + ".csv"
            with open(os.path.join(csv_dir, fn), "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.writer(fh)
                w.writerow(headers)
                w.writerows([["" if v is None else v for v in r] for r in body])
    return [s[0] for s in sheets]
