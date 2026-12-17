"""SQLite schema. Tournament evidence, personal logs, recommendations and scheduled
events live in separate tables; raw_rows keeps every imported row exactly as supplied."""
import os
import sqlite3
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB = os.path.join(ROOT, "data", "okeechobee.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS import_batches (
  id INTEGER PRIMARY KEY, file TEXT, sha256 TEXT UNIQUE, kind TEXT, imported_at TEXT,
  retrieved_date TEXT, dataset_provenance TEXT, row_counts TEXT, warnings TEXT);
CREATE TABLE IF NOT EXISTS raw_rows (
  id INTEGER PRIMARY KEY, batch_id INTEGER NOT NULL REFERENCES import_batches(id),
  table_name TEXT NOT NULL, row_index INTEGER NOT NULL, json TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS events (
  event_id TEXT PRIMARY KEY,
  tournament TEXT, trail TEXT, start_date TEXT, end_date TEXT, date_note TEXT,
  format TEXT, format_class TEXT,            -- team | individual | unknown
  launch_ramp TEXT, field_size INTEGER,
  winner TEXT, winning_weight_lb REAL, winning_weight_original TEXT,
  big_bass_lb REAL, multiday INTEGER, days INTEGER,
  occurrence_status TEXT,                    -- scheduled | reported_held | confirmed_held | postponed | canceled | results_pending
  verification_status TEXT,                  -- as supplied by the source data
  evidence_class TEXT,                       -- tournament | personal_log
  notes TEXT, source_url TEXT, source_scope TEXT, retrieved_date TEXT,
  dedup_key TEXT, batch_id INTEGER REFERENCES import_batches(id), updated_at TEXT);
CREATE TABLE IF NOT EXISTS event_aliases (alias_id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(event_id));
CREATE TABLE IF NOT EXISTS event_versions (
  id INTEGER PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(event_id),
  batch_id INTEGER, recorded_at TEXT, reason TEXT, json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS conflicts (
  id INTEGER PRIMARY KEY, kind TEXT, table_name TEXT, event_id TEXT, field TEXT,
  existing_value TEXT, incoming_value TEXT, detail TEXT, incoming_json TEXT,
  batch_id INTEGER, recorded_at TEXT, resolution TEXT, resolved_at TEXT);

CREATE TABLE IF NOT EXISTS standings (
  id INTEGER PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(event_id),
  division TEXT, rank INTEGER, angler_or_team TEXT, fish_count INTEGER, weight_lb REAL,
  weight_original TEXT, big_bass_lb REAL, payout TEXT, source_url TEXT,
  row_hash TEXT UNIQUE, batch_id INTEGER);
CREATE TABLE IF NOT EXISTS bait_patterns (
  id INTEGER PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(event_id),
  angler TEXT, technique TEXT, model TEXT, color TEXT, size TEXT,
  weight_oz REAL, weight_original TEXT, trailer TEXT, trailer_color TEXT,
  hooks TEXT, line TEXT, rig_original TEXT, retrieve TEXT, fishing_area TEXT,
  evidence TEXT, source_url TEXT, evidence_status TEXT,
  evidence_class TEXT,                       -- angler_report | manufacturer_report
  row_hash TEXT UNIQUE, batch_id INTEGER);
CREATE TABLE IF NOT EXISTS conditions (
  id INTEGER PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(event_id),
  summary TEXT, front_tag TEXT,              -- front_tag is read from the reported text only
  air_f REAL, water_min_f REAL, water_max_f REAL, productive_water_f REAL,
  wind_mph REAL, wind_gust_mph REAL, wind_direction TEXT, cloud_rain TEXT,
  pressure TEXT, pressure_trend TEXT, moon_phase TEXT,
  lake_start_ft REAL, lake_end_ft REAL, lake_datum TEXT, clarity TEXT,
  basis TEXT,                                -- measured | reported | inferred
  context TEXT, source_url TEXT, row_hash TEXT UNIQUE, batch_id INTEGER);
CREATE TABLE IF NOT EXISTS condition_observations (
  id INTEGER PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(event_id),
  variable TEXT NOT NULL, value REAL, value_text TEXT, unit TEXT,
  basis TEXT NOT NULL,                       -- measured | modelled | calculated
  method TEXT, source_url TEXT, retrieved_date TEXT,
  UNIQUE(event_id, variable, basis));
CREATE TABLE IF NOT EXISTS lake_levels (
  id INTEGER PRIMARY KEY, date TEXT, elevation_ft REAL, datum TEXT, basis TEXT,
  source_url TEXT, source_status TEXT, retrieved_date TEXT, row_hash TEXT UNIQUE, batch_id INTEGER);
CREATE TABLE IF NOT EXISTS locations (
  id INTEGER PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(event_id),
  area TEXT, cover_or_depth_original TEXT, depth_min_ft REAL, depth_max_ft REAL, depth_note TEXT,
  vegetation TEXT, bottom TEXT, position TEXT, wind_exposure TEXT,
  technique TEXT, limitation TEXT, source_url TEXT, row_hash TEXT UNIQUE, batch_id INTEGER);

-- The user's own schedule. A plan, not evidence: never counted in any summary.
CREATE TABLE IF NOT EXISTS my_tournaments (
  id INTEGER PRIMARY KEY, date TEXT NOT NULL, name TEXT NOT NULL, trail TEXT, ramp TEXT, days INTEGER, created_at TEXT);

-- What the user owns. Used only to check a plan against the box; never evidence.
CREATE TABLE IF NOT EXISTS my_tackle (
  id INTEGER PRIMARY KEY, bait TEXT NOT NULL, color TEXT, weight_oz REAL, technique TEXT, created_at TEXT);
-- The user's seven rods and what is tied on each for one tournament. Their own choices: never evidence, never ranked.
CREATE TABLE IF NOT EXISTS my_rods (
  slot INTEGER PRIMARY KEY CHECK(slot BETWEEN 1 AND 7), name TEXT, rod_length TEXT, power TEXT, action TEXT, reel TEXT,
  gear_ratio TEXT, line_type TEXT, line_lb REAL, techniques TEXT, notes TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS my_lineups (
  tournament_id INTEGER NOT NULL, slot INTEGER NOT NULL CHECK(slot BETWEEN 1 AND 7), technique TEXT, bait TEXT, color TEXT,
  weight TEXT, notes TEXT, updated_at TEXT, PRIMARY KEY(tournament_id, slot));
-- One saved look at a tournament's forecast and plan per day, so changes can be flagged.
CREATE TABLE IF NOT EXISTS plan_snapshots (
  id INTEGER PRIMARY KEY, tournament_id INTEGER NOT NULL, taken_on TEXT NOT NULL, taken_at TEXT,
  conditions TEXT, lineup TEXT, back_seat TEXT, UNIQUE(tournament_id, taken_on));

-- The user's own account of a tournament they fished. Personal evidence: never pooled with tournament evidence.
CREATE TABLE IF NOT EXISTS my_debriefs (
  id INTEGER PRIMARY KEY, tournament_id INTEGER, date TEXT NOT NULL, name TEXT NOT NULL, boater_style TEXT, boater_did TEXT,
  place INTEGER, field_size INTEGER, fish INTEGER, weight_lb REAL, bites INTEGER, best_time TEXT, areas TEXT,
  conditions TEXT, change_next TEXT, notes TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS my_debrief_baits (
  id INTEGER PRIMARY KEY, debrief_id INTEGER NOT NULL REFERENCES my_debriefs(id) ON DELETE CASCADE,
  bait TEXT NOT NULL, color TEXT, technique TEXT, bites INTEGER, keepers INTEGER, note TEXT);
-- Daily mean flow through the lake's structures (USGS, provisional). Negative is water flowing back into the lake.
CREATE TABLE IF NOT EXISTS flows (
  date TEXT NOT NULL, site TEXT NOT NULL, cfs REAL, source_url TEXT, retrieved_date TEXT, PRIMARY KEY(date, site));
-- Herbicide or other plant-control notices the user pasted in. Their own record of a public notice.
CREATE TABLE IF NOT EXISTS spray_notices (
  id INTEGER PRIMARY KEY, start_date TEXT NOT NULL, end_date TEXT, area TEXT NOT NULL, acres REAL, plants TEXT,
  method TEXT, source_url TEXT, note TEXT, created_at TEXT);
-- Satellite estimates per square of open lake per image (see satellite.py). Estimates from space, not samples.
CREATE TABLE IF NOT EXISTS sat_readings (
  item_id TEXT NOT NULL, date TEXT NOT NULL, region TEXT NOT NULL, water_share REAL, red_refl REAL, ndci REAL, fnu REAL,
  tile_cloud_pct REAL, retrieved_date TEXT, PRIMARY KEY(item_id, region));
CREATE TABLE IF NOT EXISTS personal_logs (
  id INTEGER PRIMARY KEY, date TEXT, lake_area TEXT, is_okeechobee INTEGER,
  bait TEXT, color TEXT, weight_oz REAL, presentation TEXT, outcome TEXT,
  conditions TEXT, evidence TEXT, row_hash TEXT UNIQUE, batch_id INTEGER);
CREATE TABLE IF NOT EXISTS recommendations (
  id INTEGER PRIMARY KEY, origin TEXT,       -- imported_baseline | generated
  set_label TEXT, rank INTEGER, bait TEXT, color TEXT, weight_original TEXT,
  weight_min_oz REAL, weight_max_oz REAL, use_note TEXT, evidence_type TEXT,
  row_hash TEXT UNIQUE, batch_id INTEGER);
CREATE TABLE IF NOT EXISTS scheduled_events (
  id INTEGER PRIMARY KEY, scheduled_date TEXT, trail TEXT, division_event TEXT,
  status TEXT, status_code TEXT,             -- scheduled | results_unverified | discover | postponed | canceled | verified
  source_url TEXT, row_hash TEXT UNIQUE, batch_id INTEGER);
CREATE TABLE IF NOT EXISTS insights (
  id INTEGER PRIMARY KEY, finding TEXT, evidence TEXT, caveat TEXT, origin TEXT,
  row_hash TEXT UNIQUE, batch_id INTEGER);
CREATE TABLE IF NOT EXISTS sources (
  id INTEGER PRIMARY KEY, name TEXT, url TEXT UNIQUE, source_type TEXT, caveat TEXT,
  first_seen TEXT, batch_id INTEGER);
CREATE TABLE IF NOT EXISTS source_checks (
  id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources(id),
  checked_at TEXT, outcome TEXT, http_status INTEGER, sha256 TEXT, changed INTEGER, note TEXT);
CREATE TABLE IF NOT EXISTS source_backlog (
  id INTEGER PRIMARY KEY, item TEXT UNIQUE, detail TEXT, status TEXT DEFAULT 'open', created_at TEXT);
"""

BACKLOG = [
    ("Verify repeated Jan 18 / Mar 22 team result",
     "E05 and E11 both list Bartels / Carr at 25.56 lb. Confirm each date's actual winner and weight from the organizer's results."),
    ("Find exact April youth dates",
     "E13 (B.A.S.S. High School) and E14 (B.A.S.S. Junior) are dated only 'April 2026'."),
    ("Confirm Indian Prairie attribution",
     "E07 college winners' area is recorded as 'Indian Prairie area (verify)'. Check the recap or interviews."),
    ("Verify lake elevations and vertical datum",
     "All five imported lake levels have datum 'Unverified'. Compare with the USGS NGVD29 gauge (run: enrich --online) and the USACE archive."),
    ("Bass Busters results",
     "22 scheduled Silver / Gold / Classic / Toys for Kids dates have no verified occurrence or results."),
    ("Local clubs",
     "Cape Coral Bass Club, Florida Elite Anglers, independent jackpots, private club posts, youth state championships: discover events and results."),
    ("Public interviews and videos",
     "Look for winner interviews (bait, color, area) for events that only have a winner and weight."),
    ("Big O Showdown Championship schedule",
     "Prior context says Oct 24-25 2026 was postponed to Mar 20-21 2027. Verify with the organizer before treating it as upcoming."),
    ("Incomplete winner names",
     "E01 (Javier) and E03 (Nick) have first names only."),
]


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path=None):
    path = path or os.environ.get("OKEE_DB") or DEFAULT_DB
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    if "boater" not in [r[1] for r in con.execute("PRAGMA table_info(my_tournaments)")]:
        con.execute("ALTER TABLE my_tournaments ADD COLUMN boater TEXT")
    if "source" in [r[1] for r in con.execute("PRAGMA table_info(my_lineups)")]:     # never read: a saved row is always the user's
        con.execute("ALTER TABLE my_lineups DROP COLUMN source")
    for item, detail in BACKLOG:
        con.execute("INSERT OR IGNORE INTO source_backlog(item, detail, created_at) VALUES (?,?,?)",
                    (item, detail, now_iso()))
    con.commit()
    return con


def rows(con, sql, params=()):
    return [dict(r) for r in con.execute(sql, params).fetchall()]
