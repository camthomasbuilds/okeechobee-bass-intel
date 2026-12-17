"""Run from the project folder: python -m unittest discover -s tests -v"""
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import warnings  # noqa: E402

warnings.simplefilter("ignore", ResourceWarning)
from okee import analysis, db, enrich, export, importer, recommend, units, weekly  # noqa: E402

SEED = os.path.join(db.ROOT, "data", "seed", "okeechobee_intelligence.json")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="okee-test-")
        self.con = db.connect(os.path.join(self.tmp, "t.db"))

    def tearDown(self):
        self.con.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def seed(self):
        return importer.import_file(self.con, SEED, "seed")

    def batch(self, name, tables, **top):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(dict(top, tables=tables), fh)
        return importer.import_file(self.con, path)

    def one(self, sql, *p):
        return self.con.execute(sql, p).fetchone()

    def count(self, table):
        return self.one(f"SELECT count(*) FROM {table}")[0]


class UnitConversion(unittest.TestCase):
    def test_pounds_and_ounces(self):
        self.assertAlmostEqual(units.lb_oz_to_lb(8, 2), 8.125)
        self.assertAlmostEqual(units.lb_oz_to_lb(49, 5), 49.3125)
        self.assertAlmostEqual(units.parse_weight_lb("24-6"), 24.375)
        self.assertAlmostEqual(units.parse_weight_lb("8 lb 14 oz"), 8.875)
        self.assertAlmostEqual(units.parse_weight_lb("23.59 lb"), 23.59)
        self.assertAlmostEqual(units.parse_weight_lb(13.4), 13.4)

    def test_unreadable_weight_is_unknown_not_zero(self):
        for v in (None, "", "TBD", "approx", True):
            self.assertIsNone(units.parse_weight_lb(v))
        self.assertIsNone(units.lb_oz_to_lb(None, 5))

    def test_big_bass_from_notes(self):
        self.assertAlmostEqual(units.parse_big_bass_lb("Big bass 8 lb 2 oz; 5 fish"), 8.125)
        self.assertAlmostEqual(units.parse_big_bass_lb("Approximate; top five >30 lb; big bass 9.27 lb"), 9.27)
        self.assertAlmostEqual(units.parse_big_bass_lb("Big bass Timothy King 7.95 lb"), 7.95)
        self.assertIsNone(units.parse_big_bass_lb("15 teams at least 20 lb"))

    def test_lure_weights(self):
        self.assertEqual(units.parse_oz_range("3/8"), (0.375, 0.375))
        self.assertEqual(units.parse_oz_range("3/16–3/8"), (0.1875, 0.375))
        self.assertEqual(units.parse_oz_range("No external weight"), (None, None))
        self.assertEqual(units.format_oz(0.3125), "5/16 oz")
        for oz, text in ((1.5, "1 1/2 oz"), (1.25, "1 1/4 oz"), (2.0, "2 oz"), (0.75, "3/4 oz"), (2.375, "2 3/8 oz")):
            self.assertEqual(units.format_oz(oz), text)                     # a whole ounce or more is never "3/2 oz"
            self.assertEqual(units.parse_oz_range(text), (oz, oz))          # and it reads back as the same weight

    def test_depth_only_when_stated(self):
        self.assertEqual(units.parse_depth_ft("2–20 ft searched"), (2.0, 20.0))
        self.assertEqual(units.parse_depth_ft("Reeds and grass"), (None, None))

    def test_moon_and_season(self):
        self.assertEqual(units.moon_phase("2000-01-06")["name"], "New moon")
        self.assertGreater(units.moon_phase("2026-01-03")["illumination_pct"], 95)   # full moon 3 Jan 2026
        self.assertEqual(units.season_of("2026-12-12"), "Winter")
        self.assertIsNone(units.season_of(None))


class SeedImport(Base):
    def test_every_row_preserved(self):
        res = self.seed()
        raw = json.load(open(SEED, encoding="utf-8"))["tables"]
        self.assertEqual(self.count("raw_rows"), sum(len(v) for v in raw.values()))
        stored = [json.loads(r[0]) for r in self.con.execute("SELECT json FROM raw_rows WHERE table_name='Events' ORDER BY row_index")]
        self.assertEqual(stored, raw["Events"])
        expect = {"events": "Events", "standings": "Standings", "bait_patterns": "Bait Patterns", "conditions": "Conditions",
                  "lake_levels": "Lake Levels", "locations": "Locations", "personal_logs": "Personal Logs",
                  "scheduled_events": "Coverage Gaps", "insights": "Insights"}
        for table, name in expect.items():
            self.assertEqual(self.count(table), len(raw[name]), name)
            self.assertEqual(res["counts"][name]["not_loaded"], 0)
        self.assertEqual(self.one("SELECT count(*) FROM recommendations WHERE origin='imported_baseline'")[0], len(raw["Lineup"]))
        self.assertEqual(self.one("PRAGMA foreign_key_check"), None)

    def test_evidence_status_kept(self):
        self.seed()
        self.assertEqual(self.one("SELECT verification_status FROM events WHERE event_id='E11'")[0], "Conflicting")
        self.assertEqual(self.one("SELECT verification_status FROM events WHERE event_id='E01'")[0], "Reported; verify")
        e16 = self.one("SELECT occurrence_status FROM events WHERE event_id='E16'")
        self.assertEqual(e16[0], "results_pending")
        self.assertEqual(self.one("SELECT count(*) FROM events WHERE occurrence_status='confirmed_held'")[0], 0)
        self.assertEqual(self.one("SELECT count(*) FROM bait_patterns WHERE evidence_class='manufacturer_report'")[0], 3)

    def test_nulls_stay_unknown(self):
        self.seed()
        e = self.one("SELECT winner, winning_weight_lb, field_size, start_date, date_note, multiday FROM events WHERE event_id='E13'")
        self.assertIsNone(e["start_date"])
        self.assertIsNone(e["multiday"])
        self.assertIn("April 2026", e["date_note"])
        e = self.one("SELECT winner, winning_weight_lb, field_size FROM events WHERE event_id='E16'")
        self.assertEqual((e["winner"], e["winning_weight_lb"], e["field_size"]), (None, None, None))
        self.assertEqual(self.one("SELECT count(*) FROM conditions WHERE wind_mph IS NOT NULL OR moon_phase IS NOT NULL")[0], 0)
        self.assertEqual(self.one("SELECT count(*) FROM events WHERE winning_weight_lb = 0")[0], 0)
        self.assertEqual(self.one("SELECT count(*) FROM bait_patterns WHERE color IS NULL")[0], 11)
        self.assertEqual(self.one("SELECT count(DISTINCT datum) , min(datum) FROM lake_levels")[1], "Unverified")

    def test_multiday_is_one_event(self):
        self.seed()
        e = self.one("SELECT multiday, days, big_bass_lb FROM events WHERE event_id='E08'")
        self.assertEqual((e["multiday"], e["days"]), (1, 3))
        self.assertAlmostEqual(self.one("SELECT big_bass_lb FROM events WHERE event_id='E06'")[0], 8.125)

    def test_repeated_result_flagged_and_both_kept(self):
        res = self.seed()
        c = self.one("SELECT * FROM conflicts WHERE kind='repeated_result'")
        self.assertEqual(c["event_id"], "E11")
        self.assertIn("E05", c["existing_value"])
        self.assertEqual(self.one("SELECT count(*) FROM events WHERE event_id IN ('E05','E11')")[0], 2)
        self.assertTrue(any("CONFLICT" in w for w in res["warnings"]))

    def test_reimport_changes_nothing(self):
        self.seed()
        before = {t: self.count(t) for t in ("events", "standings", "bait_patterns", "raw_rows", "conflicts", "sources")}
        again = self.seed()
        self.assertTrue(again["already_imported"])
        copy = os.path.join(self.tmp, "copy.json")
        data = json.load(open(SEED, encoding="utf-8"))
        data["note"] = "same rows, different file"
        json.dump(data, open(copy, "w", encoding="utf-8"))
        res = importer.import_file(self.con, copy)
        self.assertEqual(res["counts"]["Events"]["inserted"], 0)
        self.assertEqual(res["counts"]["Events"]["duplicate_skipped"], 29)
        for t in ("events", "standings", "bait_patterns", "conflicts", "sources"):
            self.assertEqual(self.count(t), before[t], t)
        self.assertEqual(self.count("event_versions"), 0)


class WeeklyUpdates(Base):
    def test_new_event_appends(self):
        self.seed()
        res = self.batch("w1.json", {"Events": [{"Tournament": "Roland Martin Q1", "Format": "Team", "Start date": "2027-01-09",
                                                 "Winner": "A / B", "Winning weight": "27-8", "Status": "Reported",
                                                 "Source URL": "https://example.org/recap"}]}, retrieved_date="2027-01-11")
        self.assertEqual(res["counts"]["Events"]["inserted"], 1)
        e = self.one("SELECT * FROM events WHERE start_date='2027-01-09'")
        self.assertAlmostEqual(e["winning_weight_lb"], 27.5)
        self.assertEqual(e["winning_weight_original"], "27-8")
        self.assertEqual(e["retrieved_date"], "2027-01-11")
        self.assertEqual(self.count("events"), 30)

    def test_same_event_other_id_is_not_duplicated(self):
        self.seed()
        res = self.batch("w2.json", {"Events": [{"Event ID": "RMMC-2026-Q4", "Tournament": "Roland Martin Q4", "Format": "Team",
                                                 "Start date": "2026-08-29", "Winner": "Jared / Dillon McMillan", "Winning lb": 23.36}],
                                     "Standings": [{"Event ID": "RMMC-2026-Q4", "Division": "Team", "Place": 2, "Angler or team": "X / Y", "Weight lb": 22.1}]})
        self.assertEqual(self.count("events"), 29)
        self.assertEqual(res["counts"]["Events"]["inserted"], 0)
        self.assertEqual(self.one("SELECT event_id FROM standings WHERE angler_or_team='X / Y'")[0], "E23")

    def test_same_weight_different_tournament_is_a_new_event(self):
        self.seed()
        self.batch("w3.json", {"Events": [{"Tournament": "Some Other Trail", "Format": "Team", "Start date": "2026-08-29",
                                           "Winner": "Other", "Winning lb": 23.36}]})
        self.assertEqual(self.count("events"), 30)

    def test_day_two_row_merges_into_multiday_event(self):
        self.seed()
        self.batch("w4.json", {"Events": [{"Tournament": "MLF Toyota Series", "Format": "Pro-Am", "Start date": "2026-01-30",
                                           "Field count": 150}]})
        self.assertEqual(self.count("events"), 29)
        e = self.one("SELECT start_date, end_date, field_size FROM events WHERE event_id='E08'")
        self.assertEqual((e["start_date"], e["end_date"], e["field_size"]), ("2026-01-29", "2026-01-31", 150))
        self.assertEqual(self.one("SELECT count(*) FROM conflicts WHERE event_id='E08'")[0], 0)

    def test_conflicting_result_is_logged_not_overwritten(self):
        self.seed()
        res = self.batch("w5.json", {"Events": [{"Event ID": "E02", "Winner": "Martin / Nelson", "Winning lb": 24.59}]})
        self.assertAlmostEqual(self.one("SELECT winning_weight_lb FROM events WHERE event_id='E02'")[0], 23.59)
        c = self.one("SELECT * FROM conflicts WHERE event_id='E02'")
        self.assertEqual((c["field"], c["existing_value"], c["incoming_value"]), ("winning_weight_lb", "23.59", "24.59"))
        self.assertEqual(res["counts"]["Events"]["conflicts"], 1)
        self.assertEqual(self.one("SELECT count(*) FROM raw_rows WHERE batch_id=?", res["batch_id"])[0], 1)
        importer.resolve_conflict(self.con, c["id"], "incoming")
        self.assertAlmostEqual(self.one("SELECT winning_weight_lb FROM events WHERE event_id='E02'")[0], 24.59)
        old = json.loads(self.one("SELECT json FROM event_versions WHERE event_id='E02'")[0])
        self.assertAlmostEqual(old["winning_weight_lb"], 23.59)

    def test_filling_a_blank_keeps_the_previous_version(self):
        self.seed()
        self.batch("w6.json", {"Events": [{"Event ID": "E16", "Winner": "New / Team", "Winning lb": "19-4", "Status": "Reported"}]})
        e = self.one("SELECT winner, winning_weight_lb, occurrence_status FROM events WHERE event_id='E16'")
        self.assertEqual((e["winner"], e["winning_weight_lb"], e["occurrence_status"]), ("New / Team", 19.25, "reported_held"))
        old = json.loads(self.one("SELECT json FROM event_versions WHERE event_id='E16'")[0])
        self.assertIsNone(old["winner"])
        self.assertEqual(old["occurrence_status"], "results_pending")
        self.assertEqual(self.count("conflicts"), 1)   # only the seed's repeated result

    def test_conflicting_standing_and_orphan_row(self):
        self.seed()
        res = self.batch("w7.json", {"Standings": [
            {"Event ID": "E26", "Division": "Co-angler", "Place": 1, "Angler or team": "Somebody Else", "Weight lb": 21.0},
            {"Event ID": "E99", "Division": "Team", "Place": 1, "Angler or team": "Ghost", "Weight lb": 10}]})
        self.assertEqual(self.one("SELECT angler_or_team FROM standings WHERE event_id='E26' AND division='Co-angler' AND rank=1")[0], "Zack Dunavant")
        self.assertEqual(res["counts"]["Standings"]["conflicts"], 1)
        self.assertEqual(res["counts"]["Standings"]["not_loaded"], 1)
        self.assertEqual(self.one("SELECT count(*) FROM raw_rows WHERE batch_id=?", res["batch_id"])[0], 2)
        self.assertTrue(any("E99" in w for w in res["warnings"]))

    def test_standing_details_fill_in_without_a_second_row(self):
        self.seed()
        res = self.batch("w8.json", {"Standings": [
            {"Event ID": "E25", "Division": "Team", "Place": 1, "Angler or team": "Schirling / Nagdeman", "Weight lb": 25.17,
             "Fish count": 5, "Payout": "$5,000"}]})
        got = db.rows(self.con, "SELECT fish_count, payout, weight_lb FROM standings WHERE event_id='E25' AND rank=1")
        self.assertEqual(got, [{"fish_count": 5, "payout": "$5,000", "weight_lb": 25.17}])
        self.assertEqual(res["counts"]["Standings"]["merged"], 1)

    def test_weekly_inbox_is_idempotent(self):
        self.seed()
        inbox = os.path.join(self.tmp, "inbox")
        os.makedirs(inbox)
        json.dump({"tables": {"Events": [{"Tournament": "Bass Busters Gold", "Format": "Team", "Start date": "2026-12-12",
                                          "Winner": "P / Q", "Winning lb": 20.0, "Status": "Reported"}]}},
                  open(os.path.join(inbox, "2026-12-13.json"), "w"))
        r1 = weekly.run(self.con, as_of=date(2026, 12, 13), inbox=inbox, out_dir=self.tmp)
        n = self.count("events")
        r2 = weekly.run(self.con, as_of=date(2026, 12, 13), inbox=inbox, out_dir=self.tmp)
        self.assertEqual(self.count("events"), n)
        self.assertEqual(n, 30)
        self.assertTrue(r2["batches"][0]["already_imported"])
        text = open(r1["report"], encoding="utf-8").read()
        self.assertIn("Bass Busters Gold", text)
        self.assertIn("2026-12-06 to 2026-12-12", text)
        self.assertIn("2026-11-06 to 2026-12-05", text)
        self.assertIn("None is verified", text)
        self.assertTrue(zipfile.is_zipfile(r1["xlsx"]))

    def test_window(self):
        w = weekly.window(date(2026, 12, 14))
        self.assertEqual((w["week_start"], w["week_end"]), (date(2026, 12, 7), date(2026, 12, 13)))
        self.assertEqual((w["lookback_start"], w["lookback_end"]), (date(2026, 11, 7), date(2026, 12, 6)))


class PersonalLogsStaySeparate(Base):
    def test_not_in_tournament_tables_or_summaries(self):
        self.seed()
        self.assertEqual(self.count("personal_logs"), 10)
        self.assertEqual(self.one("SELECT count(*) FROM bait_patterns WHERE model LIKE '%Rage Craw%' OR model LIKE '%Big EZ%'")[0], 0)
        groups = {g["group"] for g in analysis.summarize(self.con, "color")["groups"]}
        self.assertNotIn("Copperfield", groups)
        self.assertNotIn("Watermelon flake", groups)
        self.assertNotIn("E29", [e["event_id"] for e in analysis.filtered(self.con)])   # personal-log event
        areas = {g["group"] for g in analysis.summarize(self.con, "area")["groups"]}
        self.assertFalse(any("HP-01" in a for a in areas))

    def test_log_from_another_lake_is_shown_but_not_scored(self):
        self.seed()
        rec = recommend.build(self.con, {"date": "2027-01-09"})
        bladed = next(r for r in rec["lineup"] + rec["backups"] if r["technique"] == "Bladed jig")
        self.assertEqual(bladed["personal_score"], 0)
        self.assertFalse(bladed["personal_logs"][0]["counted"])


class Summaries(Base):
    def test_unique_events_not_rows(self):
        self.seed()
        s = analysis.summarize(self.con, "technique")
        jerk = next(g for g in s["groups"] if g["group"] == "Jerkbait")
        self.assertEqual(self.one("SELECT count(*) FROM bait_patterns WHERE technique='Jerkbait'")[0], 4)
        self.assertEqual(jerk["unique_events"], 2)
        self.assertIn("small sample", jerk["caveat"])

    def test_patterns_group_accurately(self):
        g = analysis.technique_groups
        self.assertEqual(g("Flipping stick worm", "Gambler Fat Ace"), ["Flipping and pitching", "Stick worm"])
        self.assertEqual(g("Topwater frog", "SPRO popping frog"), ["Frog"])                 # not also plain topwater
        self.assertEqual(g("Texas rig", "Yamamoto Senko"), ["Stick worm"])
        self.assertEqual(g("Swim jig", None), ["Swim jig"])                                 # never the plain jig group
        self.assertEqual(g("Flipping jig", "Medlock Jig"), ["Flipping and pitching", "Jig (flipped or cast)"])
        self.assertEqual(g("Not specified", None), [])
        self.assertEqual(g("Punching", "Gambler Power Ned"), ["Punching"])                  # a weight named Ned is not finesse
        c = analysis.color_names
        self.assertEqual(c("Black/blue"), c("black and blue"))
        self.assertEqual(c("Blue/black"), ["Black and blue"])
        self.assertEqual(c("Black and blue; JB blue"), ["Black and blue", "JB blue"])
        self.assertEqual(c("Not reported"), [])
        b = analysis.bait_names
        self.assertEqual(b("Z-Man/Evergreen ChatterBait Jack Hammer"), b("Z-Man Evergreen ChatterBait JackHammer"))
        self.assertEqual(b("Chatterbait (brand not stated)"), b("ChatterBait (model not given)"))
        self.assertEqual(b("Yamamoto Senko, 6 in"), ["Yamamoto Senko"])
        self.assertEqual(b("Senko"), ["Senko (brand not stated)"])
        self.assertEqual(b("Frog (brand not given)"), [])
        self.assertEqual(analysis.cover_groups("Not stated"), [])
        self.assertEqual(analysis.cover_groups("Isolated pencil reeds"), ["Reeds and bulrush", "Isolated cover"])
        self.assertEqual(analysis.cover_groups("Hole in the grass with a shell bed"), ["Shell beds and hard bottom", "Grass (type not stated)"])
        self.assertEqual(analysis.format_group("Individual (pro, no co-anglers)"), "Individual, no co-anglers")
        self.assertEqual(analysis.format_group("Pro-Am (boater / non-boater)"), "Pro-Am (boater and co-angler)")
        self.assertEqual(analysis.division_group("Co-angler - standings after Day 2 of 3 (cut)"), "Co-angler")

    def test_pattern_counts_are_unique_events(self):
        self.seed()
        for by in ("technique", "bait", "color", "area", "cover", "front", "moon", "wind", "wind_speed", "lake_level", "lake_trend", "season", "format"):
            s = analysis.summarize(self.con, by)
            for grp in s["groups"]:
                self.assertEqual(len(grp["event_ids"]), len(set(grp["event_ids"])), by)
                self.assertEqual(grp["unique_events"], len(grp["event_ids"]), by)
            counted = {i for grp in s["groups"] for i in grp["event_ids"]}
            self.assertEqual(len(counted) + len(s["events_without_this_evidence"]), s["events_considered"], by)
        front = analysis.summarize(self.con, "front")            # reported and inferred never both count for one event
        ids = [i for grp in front["groups"] for i in grp["event_ids"] if "Cold front" in grp["group"] or "inferred" in grp["group"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_stacked_filters_match_their_bars(self):
        self.seed()
        base = analysis.explore(self.con, "technique")
        top = base["groups"][0]
        one = analysis.explore(self.con, "color", [("technique", top["group"])])
        self.assertEqual(one["events_considered"], top["unique_events"])            # the filter keeps exactly the bar's events
        self.assertEqual({m["event_id"] for m in one["matching"]}, set(top["event_ids"]))
        if one["groups"]:
            c = one["groups"][0]
            two = analysis.explore(self.con, "area", [("technique", top["group"]), ("color", c["group"])])
            self.assertEqual(two["events_considered"], c["unique_events"])
            self.assertTrue({m["event_id"] for m in two["matching"]} <= set(top["event_ids"]))
        from okee import server
        self.assertEqual(server.api(self.con, "/api/summary", {"by": ["season"], "where": ['[["technique", "%s"]]' % top["group"]]})["events_considered"], top["unique_events"])
        with self.assertRaises(ValueError):
            analysis.explore(self.con, "technique", [("nonsense", "x")])

    def test_weights_never_pooled(self):
        self.seed()
        stats = analysis.weight_stats(analysis.filtered(self.con))
        keys = {(w["days"], w["format_class"]) for w in stats}
        self.assertIn(("one-day", "team"), keys)
        self.assertIn(("multi-day", "team"), keys)
        one_day_team = next(w for w in stats if (w["days"], w["format_class"]) == ("one-day", "team"))
        self.assertLess(one_day_team["max_lb"], 49)      # the two-day 49.46 lb total is not in the one-day group
        self.assertEqual(sum(w["events"] for w in stats), 25)   # 26 weights on record; E11 is flagged Conflicting and left out

    def test_filters(self):
        self.seed()
        self.assertEqual([e["event_id"] for e in analysis.filtered(self.con, color="junebug")], ["E02", "E28"])
        self.assertEqual([e["event_id"] for e in analysis.filtered(self.con, front="cold_front")], ["E02", "E07", "E08"])
        self.assertEqual(len(analysis.filtered(self.con, season="Summer", format="team")), 4)
        self.assertEqual([e["event_id"] for e in analysis.filtered(self.con, division="co-angler")], ["E08", "E26"])
        self.assertEqual([e["event_id"] for e in analysis.filtered(self.con, area="coot")], ["E06"])


class Recommendations(Base):
    def test_seven_rods_with_evidence_and_no_invented_values(self):
        self.seed()
        rec = recommend.build(self.con, {"date": "2027-01-09", "front": "cold_front"})
        self.assertEqual(len(rec["lineup"]), 7)
        self.assertEqual([r["rank"] for r in rec["lineup"]], [1, 2, 3, 4, 5, 6, 7])
        # every color shown must trace back to a reported row (spellings are merged, never invented)
        colors = {n for r in self.con.execute("SELECT color FROM bait_patterns WHERE color IS NOT NULL") for n in analysis.color_names(r[0])}
        for r in rec["lineup"] + rec["backups"]:
            for k in ("bait", "color", "weight", "trailer", "line", "retrieve", "area_or_cover"):
                f = r[k]
                self.assertIn(f["basis"], ("tournament evidence", "personal log", "baseline suggestion", "unknown"))
                self.assertEqual(f["value"] is None, f["basis"] == "unknown")
                if f["basis"] == "tournament evidence":
                    self.assertTrue(f["refs"] and set(f["refs"]) <= set(r["events"]))
            if r["color"]["basis"] == "tournament evidence":
                self.assertTrue(any(c in r["color"]["value"] for c in colors))
        finesse = next(r for r in rec["lineup"] + rec["backups"] if r["technique"] == "Finesse")
        self.assertIsNone(finesse["color"]["value"])     # no source gave a color; it stays unknown
        self.assertIsNone(finesse["bait"]["value"])

    def test_upcoming_tournament_plan_uses_only_past_events(self):
        from datetime import date
        from okee import server
        self.seed()
        with self.assertRaises(ValueError):
            server.api(self.con, "/api/upcoming", {}, {"date": "2099-01-23"})                # needs a name or a trail
        trail = self.one("SELECT trail FROM events WHERE evidence_class='tournament' AND trail IS NOT NULL AND start_date IS NOT NULL")[0]
        self.assertTrue(server.api(self.con, "/api/upcoming", {}, {"date": "2099-01-23", "trail": trail, "ramp": "Clewiston", "days": "1"})["saved"])
        u = server.api(self.con, "/api/upcoming", {})
        t = u["upcoming"][0]
        self.assertEqual(len(t["rods"]), 7)
        self.assertTrue(t["same_trail"] and all(h["start_date"] < "2099-01-23" for h in t["same_trail"]))
        self.assertTrue(any("same trail" in w for c in t["closest"] for w in c["why"]))
        b = t["benchmark"]["winning"]                                                          # one-day events only, never pooled
        pool = [h for h in t["same_trail"] if h["near_date"] and h["days"] == 1 and h["winning_weight_lb"] is not None]
        self.assertEqual(b["events"] if b else 0, len(pool))
        before = analysis.summarize(self.con, "technique")["events_considered"]              # the schedule is a plan, not evidence
        self.assertEqual(before, len(analysis.filtered(self.con)))
        self.assertEqual(self.one("SELECT count(*) FROM events WHERE start_date='2099-01-23'")[0], 0)
        server.api(self.con, "/api/upcoming", {}, {"delete": t["id"]})
        self.assertEqual(server.api(self.con, "/api/upcoming", {})["upcoming"], [])

    def test_backtest_never_sees_the_hidden_tournament(self):
        from okee import backtest
        self.seed()
        events = [e for e in analysis.load_events(self.con) if e["evidence_class"] == "tournament"]
        e = next(x for x in events if x["start_date"] and backtest.truth(x))
        rest = [x for x in events if x["event_id"] != e["event_id"]]
        tech, weights = recommend.score_techniques(rest, backtest.target_of(e))
        self.assertNotIn(e["event_id"], weights)
        self.assertFalse(any(e["event_id"] in t["events"] for t in tech.values()))
        r = backtest.report(self.con)
        self.assertEqual(set(r["current_ranking"]) , {"tournaments", "top3", "top7", "first", "ap"})

    def test_coangler_ranking_uses_only_coangler_reports(self):
        self.seed()
        co = recommend.build(self.con, {"date": "2027-01-09", "who": "coangler"})
        self.assertEqual(co["who"], "coangler")
        events = {e["event_id"]: e for e in analysis.load_events(self.con)}
        cs = recommend.coangler_set(events.values())
        for r in co["lineup"]:
            self.assertNotEqual(r["evidence_tier"][:8], "Baseline")
            for i in r["events"]:                         # every event behind a rod has a co-angler report of that technique
                self.assertTrue(any(recommend.is_coangler_row(events[i], b, cs) and r["technique"] in b["technique_groups"] for b in events[i]["baits"]))
        everyone = recommend.build(self.con, {"date": "2027-01-09"})
        self.assertIn("up", everyone["leans"])
        for l in everyone["leans"]["up"] + everyone["leans"]["down"]:
            self.assertGreaterEqual(l["events"], analysis.SMALL_SAMPLE)

    def test_boater_style_moves_back_seat_rods_and_says_why(self):
        from okee import mine
        self.seed()
        plain = mine.back_seat(self.con, {"date": "2027-01-09"})
        self.assertIsNone(plain["style"])
        self.assertTrue(all(r["fit"] is None for r in plain["rods"]))
        flip = mine.back_seat(self.con, {"date": "2027-01-09"}, "flipping")
        place = lambda bs, name: next((r["rank"] for r in bs["rods"] if r["technique"] == name), 99)
        self.assertGreaterEqual(place(flip, "Flipping and pitching"), place(plain, "Flipping and pitching"))   # never moves up behind a flipper
        for r in flip["rods"]:
            self.assertEqual(r["fit_note"] is None, r["fit"] is None)
            self.assertIn(r["detail_from"][:8], ("co-angle", "everyone"))
        self.assertIn("suggestion", flip["basis"])
        self.assertEqual(mine.back_seat(self.con, {"date": "2027-01-09"}, "nonsense")["style"], None)

    def test_tackle_check_have_substitute_need(self):
        from okee import mine
        self.seed()
        rods = recommend.build(self.con, {"date": "2027-01-09"})["lineup"]
        named = next(r for r in rods if r["bait"].get("options") and not __import__("re").search("not named|not stated|not given", r["bait"]["options"][0]["text"]))
        other = next(r for r in rods if r["technique"] != named["technique"])
        self.assertIsNotNone(mine.add_tackle(self.con, named["bait"]["options"][0]["text"], "Black and blue"))
        self.con.execute("INSERT INTO my_tackle(bait, technique) VALUES ('Some other brand', ?)", (other["technique"],))
        chk = mine.tackle_check(mine.tackle(self.con), rods)
        by = {i["technique"]: i for i in chk["items"]}
        self.assertEqual(by[named["technique"]]["status"], "have")
        self.assertEqual(by[other["technique"]]["status"], "substitute")
        self.assertEqual(chk["have"] + chk["substitute"] + chk["need"], len(rods))
        self.assertTrue(any(i["status"] == "need" for i in chk["items"]))
        self.assertEqual(self.one("SELECT count(*) FROM bait_patterns WHERE model='Some other brand'")[0], 0)   # the box is never evidence

    def test_week_of_refresh_saves_one_look_a_day_and_flags_changes(self):
        from datetime import date
        from okee import mine
        self.seed()
        self.con.execute("INSERT INTO my_tournaments(date, name, trail, ramp, days) VALUES ('2027-01-09', 'Mine', NULL, 'Clewiston', 1)")
        self.con.execute("INSERT INTO my_tournaments(date, name) VALUES ('2027-03-20', 'Far off')")
        cloud = {"v": 10}

        def fake(url):
            if "waterservices" in url:
                return "# no data\n"
            days = ["2026-12-%02d" % d for d in range(25, 32)] + ["2027-01-%02d" % d for d in range(1, 16)]
            hours = [f"{d}T{h:02d}:00" for d in days for h in range(24)]
            return json.dumps({"daily": {"time": days, "temperature_2m_mean": [70] * len(days), "temperature_2m_max": [78] * len(days), "temperature_2m_min": [62] * len(days)},
                               "hourly": {"time": hours, "wind_speed_10m": [8] * len(hours), "cloud_cover": [cloud["v"]] * len(hours)}})
        r1 = mine.refresh(self.con, date(2027, 1, 4), fetcher=fake)
        self.assertEqual([(x["name"], x["ok"], x["first_look"]) for x in r1], [("Mine", True, True)])       # the far-off one is left alone
        self.assertEqual(mine.refresh(self.con, date(2027, 1, 4), fetcher=fake), [])                          # once a day
        cloud["v"] = 95
        r2 = mine.refresh(self.con, date(2027, 1, 5), fetcher=fake)
        self.assertTrue(any("Sky: Sunny to Cloudy" in c for c in r2[0]["changes"]))
        card = mine.card(self.con, dict(self.con.execute("SELECT * FROM my_tournaments WHERE name='Mine'").fetchone()), date(2027, 1, 5))
        self.assertEqual((card["forecast"]["looks"], card["forecast"]["conditions"]["sky"]), (2, "Cloudy"))
        self.assertIn("Sky", card["matched_on"])
        self.assertEqual(self.one("SELECT count(*) FROM condition_observations WHERE event_id NOT IN (SELECT event_id FROM events)")[0], 0)

    def test_offline_page_is_self_contained_and_marks_unknowns(self):
        import tempfile
        from datetime import date
        from okee import mine, offline
        self.seed()
        self.con.execute("INSERT INTO my_tournaments(date, name, ramp, days, boater) VALUES ('2027-01-09', 'Mine <b>', 'Clewiston', 1, 'flipping')")
        self.con.execute("INSERT INTO my_tournaments(date, name) VALUES ('2020-01-01', 'Long gone')")
        mine.add_tackle(self.con, "Yamamoto Senko", "Junebug")
        with tempfile.TemporaryDirectory() as d:
            written = offline.write_all(self.con, date(2026, 12, 14), d)
            self.assertEqual(len(written), 1)                                   # only the upcoming one
            html = open(written[0], encoding="utf-8").read()
        for needle in ("From the back seat", "Tackle check", "Weight to aim for", "Conditions", "Saved copy", "Fits this boater", "No forecast yet"):
            self.assertIn(needle, html)
        self.assertIn("Mine &lt;b&gt;", html)                                   # names are escaped
        for banned in ("<script", "http://", "https://", "src=", "@import", "url("):
            self.assertNotIn(banned, html)                                      # nothing to load: opens with no signal

    def test_conditions_study_is_repeatable_and_keeps_formats_apart(self):
        from okee import study
        self.seed()
        a = study.report(self.con)
        study._cache.clear()
        b = study.report(self.con)
        self.assertEqual(a, b)                                                  # fixed seed: same answer every run
        self.assertTrue(all(g["format"] in ("team", "individual") for g in a["weights"]))
        for f in a["techniques"]["found"]:
            self.assertIn(f["verdict"], ("holds", "hint", "season"))
            self.assertTrue(0 < f["p"] <= 1 and 0 < f["p_within_season"] <= 1)
        self.assertTrue(any("not what caused it" in l for l in a["limits"]))

    def test_shuffling_inside_strata_keeps_each_stratum(self):
        import random
        from okee import study
        vals, strata = [1, 2, 3, 10, 20, 30], ["a", "a", "a", "b", "b", "b"]
        for _ in range(20):
            out = study._shuffled(vals, strata, random.Random())
            self.assertEqual((sorted(out[:3]), sorted(out[3:])), ([1, 2, 3], [10, 20, 30]))

    def test_conditions_change_the_ranking_and_cite_reasons(self):
        self.seed()
        cold = recommend.build(self.con, {"date": "2027-01-09", "front": "cold_front"})
        summer = recommend.build(self.con, {"date": "2027-07-10"})
        plain = recommend.build(self.con, {"date": "2027-01-09"})
        place = lambda r, name: next(x["rank"] for x in r["lineup"] + r["backups"] if x["technique"] == name)
        self.assertLessEqual(place(cold, "Jerkbait"), place(plain, "Jerkbait"))  # the cold-front tournaments reported it
        self.assertNotEqual([r["technique"] for r in cold["lineup"]], [r["technique"] for r in summer["lineup"]])
        top = next(c for c in cold["comparable_events"] if c["event_id"] in ("E02", "E07", "E08"))   # a reported cold front is among the closest
        self.assertTrue(any("cold front" in w for w in top["why"]))
        self.assertEqual(next(p for p in top["match"]["parts"] if p["key"] == "front")["closeness"], 1.0)
        self.assertEqual(cold["matched_on"], ["Time of year", "Front"])
        self.assertTrue(cold["like_this"]["techniques"])
        self.assertIsNotNone(cold["alternate"])

    def test_generated_lineup_is_stored_apart_from_evidence(self):
        self.seed()
        n = self.count("bait_patterns")
        recommend.save_generated(self.con, recommend.build(self.con, {"date": "2027-01-09"}))
        recommend.save_generated(self.con, recommend.build(self.con, {"date": "2027-01-09"}))
        self.assertEqual(self.one("SELECT count(*) FROM recommendations WHERE origin='generated'")[0], 7)
        self.assertEqual(self.count("bait_patterns"), n)


class ConditionsLookups(Base):
    def fake(self, url):
        if "waterservices.usgs.gov" in url:
            if "62614" in url:
                return "# header\nagency_cd\tsite_no\tdatetime\tvalue\tcd\nUSGS\t02276400\t2026-11-07\t12.90\tA\nUSGS\t02276400\t2026-10-31\t12.50\tA\n"
            return "# no data\n"
        days = ["2025-12-%02d" % d for d in range(10, 15)]
        if "daily=" in url:
            return json.dumps({"daily": {"time": days, "temperature_2m_mean": [72, 71, 70, 69, 58], "temperature_2m_max": [80, 79, 78, 77, 64],
                                         "temperature_2m_min": [64, 63, 62, 61, 50], "cloud_cover_mean": [10, 10, 10, 10, 80],
                                         "precipitation_sum": [0, 0, 0, 0, 0.2]}})
        t, ws, wd, wg, p = [], [], [], [], []
        for d in days:
            for h in range(24):
                t.append(f"{d}T{h:02d}:00"); ws.append(12); wd.append(0); wg.append(22); p.append(1010 if d < "2025-12-14" else 1018)
        return json.dumps({"hourly": {"time": t, "wind_speed_10m": ws, "wind_direction_10m": wd, "wind_gusts_10m": wg, "pressure_msl": p}})

    def test_basis_labels(self):
        self.batch("one.json", {"Events": [{"Event ID": "E01", "Tournament": "T", "Format": "Club", "Start date": "2025-12-14"},
                                           {"Event ID": "E26", "Tournament": "N", "Format": "Pro-Am", "Start date": "2026-11-07"}],
                                "Lake Levels": [{"Date": "2026-11-07", "Elevation ft": 14.15, "Datum": "Unverified"}]})
        enrich.enrich_moon(self.con)
        con2 = self.con
        # weather: restrict to the first event by pretending today is just after it
        enrich.enrich_weather(con2, fetcher=self.fake, today=date(2025, 12, 25))
        enrich.enrich_gauges(con2, fetcher=self.fake, today=date(2026, 12, 13))
        obs = {(o["event_id"], o["variable"]): o for o in db.rows(con2, "SELECT * FROM condition_observations")}
        self.assertEqual(obs[("E01", "moon_phase")]["basis"], "calculated")
        self.assertEqual(obs[("E01", "wind_mph")]["basis"], "modelled")
        self.assertEqual(obs[("E01", "wind_direction")]["value_text"], "N")
        self.assertEqual(obs[("E01", "wind_gust_mph")]["value"], 22)
        self.assertEqual(obs[("E01", "pressure_change_inhg")]["value_text"], "rising")
        self.assertEqual((obs[("E01", "air_trend_3day")]["basis"], obs[("E01", "air_trend_3day")]["value_text"]), ("inferred", "cooling"))
        self.assertNotIn(("E26", "wind_mph"), obs)            # no weather fetched: stays unknown
        lvl = obs[("E26", "lake_level_ft")]
        self.assertEqual((lvl["basis"], lvl["value"], lvl["unit"]), ("measured", 12.9, "ft NGVD29"))
        self.assertEqual(obs[("E26", "lake_level_change_7d_ft")]["value_text"], "rising")
        self.assertEqual(self.count("conditions"), 0)         # looked-up values never enter the reported table
        chk = enrich.datum_check(con2)[0]
        self.assertEqual((chk["reported_datum"], chk["usgs_datum"], chk["difference_ft"]), ("Unverified", "NGVD29", 1.25))


class ExcelExport(Base):
    def test_workbook_opens_and_blank_is_not_zero(self):
        self.seed()
        path = os.path.join(self.tmp, "out.xlsx")
        names = export.export(self.con, path, os.path.join(self.tmp, "csv"),
                              recommend.build(self.con, {"date": "2027-01-09", "front": "cold_front"}))
        for want in ("Results", "Top standings", "Bait patterns", "Conditions reported", "Locations", "Personal logs",
                     "Recommended lineup", "Coverage gaps", "Conflicts", "Source backlog", "Sources"):
            self.assertIn(want, names)
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            import xml.dom.minidom as minidom
            for n in z.namelist():
                if n.endswith(".xml") or n.endswith(".rels"):
                    minidom.parseString(z.read(n))
            results = z.read("xl/worksheets/sheet2.xml").decode()
        self.assertEqual(results.count("<row "), 30)
        import csv
        rows_ = list(csv.DictReader(open(os.path.join(self.tmp, "csv", "results.csv"), encoding="utf-8-sig")))
        e16 = next(r for r in rows_ if r["event_id"] == "E16")
        self.assertEqual((e16["winner"], e16["winning_weight_lb"]), ("", ""))


class LakeLevelMatch(unittest.TestCase):
    def test_measured_level_within_range_weighs_more(self):
        from okee import recommend
        from okee import analysis
        e = {"start_date": "2026-01-10", "month": "01", "season": "Winter", "front_reported": [], "front_inferred": None, "trail": None,
             "launch_ramp": None, "conditions": [],
             "obs": {"lake_level_ft": {"value": 12.4, "basis": "measured", "value_text": None},
                     "sky": {"value": 20, "basis": "modelled", "value_text": "Sunny"},
                     "water_temp_est_f": {"value": 66, "basis": "estimated", "value_text": None}}}
        e["cond"] = analysis.conditions_of(e)
        self.assertEqual(e["cond"]["water_f"], (66, "estimated"))                 # an estimate is labelled as one
        near = recommend.condition_match(e, {"date": "2027-01-09", "lake_ft": 12.9})
        far = recommend.condition_match(e, {"date": "2027-01-09", "lake_ft": 15.0})
        self.assertGreater(near["score"], far["score"])
        self.assertEqual(next(p for p in near["parts"] if p["key"] == "lake_ft")["basis"], "measured")
        self.assertEqual(recommend.condition_match(e, {"date": "2027-01-09"})["compared"], 1)   # unknown conditions are not compared
        sunny = recommend.condition_match(e, {"date": "2027-01-09", "sky": "Sunny", "water_f": 66})
        cloudy = recommend.condition_match(e, {"date": "2027-01-09", "sky": "Cloudy", "water_f": 78})
        self.assertGreater(sunny["score"], cloudy["score"])
        self.assertGreater(recommend.similarity(e, {"date": "2027-01-09", "lake_ft": 12.9})[0], recommend.similarity(e, {"date": "2027-01-09", "lake_ft": 15.0})[0])


class Ties(Base):
    def test_published_tie_keeps_both_anglers(self):
        self.seed()
        n = self.count("conflicts")
        row = lambda a, w: {"Event ID": "E06", "Division": "Co-angler", "Place": 1, "Angler": a, "Weight lb": w}
        self.batch("tie.json", {"Standings": [row("A. Angler", "16-2"), row("B. Angler", "16-2")]})
        got = [r["angler_or_team"] for r in self.con.execute(
            "SELECT angler_or_team FROM standings WHERE event_id='E06' AND division='Co-angler' AND rank=1 ORDER BY 1")]
        self.assertEqual((got, self.count("conflicts")), (["A. Angler", "B. Angler"], n))
        self.batch("clash.json", {"Standings": [row("C. Angler", "17-0")]})
        self.assertEqual(self.count("conflicts"), n + 1)


class WebApp(Base):
    def test_api(self):
        from okee import server
        self.seed()
        o = server.api(self.con, "/api/overview", {})
        self.assertEqual((o["events"], o["personal_logs"], o["open_conflicts"]), (29, 10, 1))
        self.assertEqual(len(server.api(self.con, "/api/events", {})), 29)
        e = server.api(self.con, "/api/event", {"id": ["E08"]})
        self.assertEqual((e["days"], len(e["standings"])), (3, 4))
        r = server.api(self.con, "/api/recommend", {"date": ["2027-01-09"], "front": ["cold_front"], "wind_mph": [""]})
        self.assertEqual(len(r["lineup"]), 7)
        self.assertIsNone(r["target"]["wind_mph"])
        json.dumps(r, default=str)
        with self.assertRaises(ValueError):
            server.api(self.con, "/api/recommend", {"date": ["soon"]})
        self.assertIs(server.api(self.con, "/api/nope", {}), KeyError)
        self.assertEqual(server.api(self.con, "/api/summary", {"by": ["division"]})["by"], "division")
        self.assertIn("coverage", server.api(self.con, "/api/gaps", {}))

    def test_map_places_only_what_was_looked_up(self):
        from okee import server
        self.seed()
        self.batch("ramp.json", {"Events": [{"Event ID": "E23", "Launch ramp": "Roland Martin Marina, Clewiston"},
                                            {"Event ID": "E09", "Launch ramp": "Scott Driver Ramp"}]})
        m = server.api(self.con, "/api/map", {})
        pins = {p["name"]: p for p in m["pins"]}
        self.assertEqual(set(pins), {"Coot Bay", "Observation Island", "Indian Prairie Canal mouth", "Roland Martin Marina"})
        for p in pins.values():
            self.assertTrue(p["source"].startswith("OpenStreetMap") and p["lat"] and p["lon"])
        self.assertEqual([e["event_id"] for e in pins["Coot Bay"]["events"]], ["E06"])
        unplaced = {u["name"]: u for u in m["unplaced"]}
        for name in ("South end", "Main lake", "Scott Driver Ramp", "Okeechobee West Wall", "Okeechobee HP-01"):
            self.assertIn(name, unplaced)
            self.assertNotIn("lat", unplaced[name])
        self.assertEqual(unplaced["Okeechobee HP-01"]["kind"], "personal")
        self.assertGreater(len(m["lake"]["rings"][0]), 100)
        json.dumps(m)

    def test_log_entry_goes_only_to_personal_logs(self):
        from okee import server
        self.seed()
        n = self.count("bait_patterns")
        with self.assertRaises(ValueError):
            server.api(self.con, "/api/logs", {}, {"date": "2026-12-19", "area": "Okeechobee", "bait": ""})
        body = {"date": "2026-12-19", "area": "Okeechobee HP-01", "bait": "Swim jig", "outcome": "3 bass", "weight_oz": "0.375"}
        self.assertTrue(server.api(self.con, "/api/logs", {}, body)["saved"])
        self.assertFalse(server.api(self.con, "/api/logs", {}, body)["saved"])
        logs = server.api(self.con, "/api/logs", {})
        self.assertEqual((len(logs), logs[0]["weight_oz"], logs[0]["is_okeechobee"]), (11, 0.375, 1))
        self.assertEqual(self.count("bait_patterns"), n)



class Edge(Base):
    def test_debrief_counts_as_personal_evidence_and_is_removed_cleanly(self):
        from okee import edge, server
        self.seed()
        n_logs, n_baits = self.count("personal_logs"), self.count("bait_patterns")
        with self.assertRaises(ValueError):
            server.api(self.con, "/api/debriefs", {}, {"date": "2027-01-09", "name": ""})
        with self.assertRaises(ValueError):
            server.api(self.con, "/api/debriefs", {}, {"date": "2027-01-09", "name": "X", "boater_style": "trolling"})
        did = server.api(self.con, "/api/debriefs", {}, {"date": "2027-01-09", "name": "Club", "boater_style": "flipping", "bites": "5",
                                                          "baits": [{"bait": "Yamamoto Senko", "bites": "4", "keepers": "2"},
                                                                    {"bait": "Zoom Speed Worm", "bites": "0", "keepers": "0"},
                                                                    {"bait": "  "}]})["saved"]
        self.assertEqual(self.count("my_debrief_baits"), 2)                    # the blank row is dropped
        self.assertEqual(self.count("personal_logs"), n_logs + 2)
        self.assertEqual(self.count("bait_patterns"), n_baits)                   # never tournament evidence
        outcomes = [r[0] for r in self.con.execute("SELECT outcome FROM personal_logs WHERE row_hash LIKE 'debrief|%' ORDER BY id")]
        self.assertEqual(outcomes, ["Tournament: 4 bites, 2 keepers", "No bites in the tournament"])
        own = edge.own_days(self.con, "flipping")
        self.assertEqual((own["same_boater"], own["baits"][0]["technique"], own["baits"][0]["keepers"]), (1, "Stick worm", 2))
        rec = server.api(self.con, "/api/recommend", {"date": ["2027-01-09"], "boater": ["flipping"]})
        self.assertEqual(len(rec["edge"]["own"]["debriefs"]), 1)
        server.api(self.con, "/api/debriefs", {}, {"id": did, "date": "2027-01-09", "name": "Club", "baits": [{"bait": "Senko"}]})
        self.assertEqual((self.count("my_debriefs"), self.count("personal_logs")), (1, n_logs + 1))   # an edit replaces, never adds
        server.api(self.con, "/api/debriefs", {}, {"delete": did})
        self.assertEqual((self.count("my_debriefs"), self.count("my_debrief_baits"), self.count("personal_logs")), (0, 0, n_logs))

    def test_recent_widens_window_and_never_counts_scheduled_events(self):
        from okee import edge
        self.seed()
        self.batch("r.json", {"Events": [
            {"Event ID": "R1", "Tournament": "A", "Start date": "2026-12-01", "Winning lb": 20, "Format": "Team", "Status": "Reported"},
            {"Event ID": "R2", "Tournament": "B", "Start date": "2026-11-01", "Winning lb": 22, "Format": "Team", "Status": "Reported"},
            {"Event ID": "R3", "Tournament": "C", "Start date": "2026-10-20", "Winning lb": 24, "Format": "Team", "Status": "Reported"},
            {"Event ID": "R4", "Tournament": "D", "Start date": "2026-12-05", "Occurrence status": "scheduled"}]})
        r = edge.recent(self.con, "2026-12-19", today=date(2026, 12, 10))
        self.assertEqual(r["to"], "2026-12-10")                                  # never looks past today
        ids = [e["event_id"] for e in r["events"]]
        self.assertTrue({"R1", "R2"} <= set(ids))
        dates = [e["start_date"] for e in r["events"]]
        self.assertEqual(dates, sorted(dates, reverse=True))                    # newest first
        self.assertTrue(all("2026-12-10" >= d > r["from"] for d in dates))
        self.assertGreaterEqual(len(ids), 3)                                    # widened until three results are in it
        self.assertNotIn("R4", ids)

    def test_wind_by_area_puts_downwind_shore_onto(self):
        from okee import edge
        w = edge.wind_by_area("NE", 15)
        onto = {p["name"] for p in w["groups"]["onto"]}
        lee = {p["name"] for p in w["groups"]["lee"]}
        self.assertIn("Clewiston", onto)                                          # south-west shore takes a north-east wind
        self.assertIn("Okeechobee", lee)
        self.assertEqual(w["strength"], "strong")
        self.assertIsNone(edge.wind_by_area(None))
        with self.assertRaises(ValueError):
            edge.wind_by_area("NNE")

    def test_flows_summary_from_gauges(self):
        from datetime import timedelta
        from okee import edge
        today = date(2026, 12, 15)
        def fake(url):
            site = url.split("sites=")[1].split("&")[0]
            base = {"02292010": 1000, "02257000": 100}.get(site, 0)
            return "\n".join(f"USGS\t{site}\t{(today - timedelta(days=k)).isoformat()}\t{base * (2 if k <= 7 else 1)}\tP" for k in range(1, 15))
        self.assertGreater(edge.refresh_flows(self.con, fetcher=fake, today=today), 0)
        self.assertEqual(edge.refresh_flows(self.con, fetcher=fake, today=today), 0)     # once a day
        f = edge.flow_summary(self.con)
        s77 = next(x for x in f["sites"] if x["site"] == "02292010")
        self.assertEqual((s77["cfs"], s77["week_before_cfs"], s77["trend"]), (2000, 1000, "up"))
        self.assertEqual(f["released"]["trend"], "up")
        self.assertIn("Kissimmee", f["note"])

    def test_places_and_spray_notices(self):
        from okee import edge, server
        self.seed()
        c = edge.cash(self.con)
        for g in c["groups"]:
            self.assertIn(g["division"], ("Co-angler", "Boater", "Team", "Club"))
            for n, p in g["places"].items():
                self.assertLessEqual(p["min_lb"], p["median_lb"])
        with self.assertRaises(ValueError):
            server.api(self.con, "/api/sprays", {}, {"start_date": "2026-12-01", "area": ""})
        with self.assertRaises(ValueError):
            server.api(self.con, "/api/sprays", {}, {"start_date": "2026-12-01", "area": "Coot Bay", "source_url": "javascript:x"})
        server.api(self.con, "/api/sprays", {}, {"start_date": "2026-12-01", "area": "Coot Bay", "acres": "300", "plants": "Torpedograss"})
        near = edge.sprays_near(self.con, "2026-12-19")
        self.assertEqual((len(near), near[0]["days_before"], near[0]["area_groups"]), (1, 18, ["Coot Bay"]))
        self.assertEqual(edge.sprays_near(self.con, "2027-06-01"), [])

    def test_offline_page_carries_new_sections_and_stays_offline(self):
        from okee import mine, offline
        self.seed()
        self.con.execute("INSERT INTO my_tournaments(date, name, trail) VALUES ('2027-01-09', 'Mine', 'MLF Phoenix BFL Gator')")
        self.con.execute("INSERT INTO spray_notices(start_date, area, source_url) VALUES ('2026-12-20', 'Coot Bay', 'https://example.org/n')")
        tid = self.one("SELECT id FROM my_tournaments")[0]
        name, html = offline.build_one(self.con, tid, date(2026, 12, 14))
        for needle in ("On the lake lately", "To place", "Plant control"):
            self.assertIn(needle, html)
        self.assertNotIn("https://", html)


class SatelliteAndWind(Base):
    def fake_post(self, url, body):
        if "stac" in url:
            return {"features": [{"id": "S2X_T1", "properties": {"datetime": "2026-12-08T16:00:00Z", "eo:cloud_cover": 10, "s2:processing_baseline": "05.13"}},
                                 {"id": "S2X_T2", "properties": {"datetime": "2026-12-08T16:00:00Z", "eo:cloud_cover": 20, "s2:processing_baseline": "05.13"}}]}
        feats = []
        for i, f in enumerate(body["features"]):
            if "T2" in url and i > 3:
                share = None                                   # outside the second tile
            else:
                share = 0.2 if (i == 1 and "T1" in url) else 1.0
            st = [{"mean": share}, {"mean": None if share is None else share * 1400}, {"mean": None if share is None else share * 0.08}]
            feats.append({"properties": {"name": f["properties"]["name"], "statistics": {f"b{k}": v for k, v in enumerate(st)}}})
        return {"features": feats}

    def test_zones_sit_inside_the_lake_and_readings_keep_the_clearest_tile(self):
        from okee import satellite
        zs = satellite.zones()
        self.assertEqual(len(zs), 9)
        for name, lat, lon, _ in zs:
            self.assertTrue(26.7 < lat < 27.15 and -81.0 < lon < -80.65, name)
        self.assertEqual(satellite.zone_of(10), "North lake")
        n = satellite.refresh_current(self.con, today=date(2026, 12, 15), post=self.fake_post)
        self.assertEqual(n, 1)
        self.assertEqual(satellite.refresh_current(self.con, today=date(2026, 12, 15), post=self.fake_post), 0)   # once a day
        cur = satellite.current(self.con)
        names = {r["region"] for r in cur["regions"]}
        self.assertEqual(len(names), 9)                       # the square with little water in tile 1 is read from tile 2
        r = cur["regions"][0]
        self.assertAlmostEqual(r["fnu"], round(228.1 * 0.04 / (1 - 0.04 / 0.1641), 1))   # offset 1000 removed: (1400-1000)/10000
        self.assertIsNone(r["clarity"])                       # too few past images to say what is usual

    def test_study_includes_releases_wind_quarter_and_wind_sides(self):
        from okee import analysis, study
        self.assertEqual(analysis.wind_quarter(350), "From the north")
        self.assertEqual(analysis.wind_quarter(100), "From the east")
        self.assertEqual(analysis.wind_quarter(225), "From the west")
        self.seed()
        r = study.report(self.con)
        self.assertIn("wind_sides", r)                        # None when fewer than 20 tournaments have both
        keys = [k for k, *_ in study.NUMERIC]
        self.assertIn("release_cfs", keys)
        self.assertIn("sat_fnu", keys)


def fake_weather(front_day=date(2025, 1, 10)):
    """An hourly archive for any range: mild southerly weather, with one cold front on front_day
    (dewpoint and air drop, pressure jump, north wind for two days)."""
    from datetime import timedelta
    from urllib.parse import parse_qsl, urlparse

    def fetch(url):
        q = dict(parse_qsl(urlparse(url).query))
        if "start_date" in q:
            a, b = date.fromisoformat(q["start_date"]), date.fromisoformat(q["end_date"])
        else:                                           # the forecast: ten days back, sixteen ahead of a fixed today
            a, b = date(2025, 1, 3), date(2025, 1, 27)
        h = {k: [] for k in ("time", "temperature_2m", "dew_point_2m", "wind_speed_10m", "wind_direction_10m", "wind_gusts_10m",
                             "pressure_msl", "cloud_cover", "precipitation")}
        d = a
        while d <= b:
            k = (d - front_day).days
            cold = 0 <= k <= 1
            for hr in range(24):
                h["time"].append(f"{d}T{hr:02d}:00")
                h["temperature_2m"].append((58 if cold else 70) + (6 if 10 <= hr <= 16 else 0))
                h["dew_point_2m"].append(40 if cold else 62)
                h["wind_speed_10m"].append(16 if k == 0 else 9)
                h["wind_direction_10m"].append(350 if cold else 170)
                h["wind_gusts_10m"].append(22 if k == 0 else 14)
                h["pressure_msl"].append(1024 if cold else 1016)
                h["cloud_cover"].append(10 if cold else 60)
                h["precipitation"].append(0.1 if (k == -1 and hr == 15) else 0)
            d += timedelta(days=1)
        return json.dumps({"hourly": h})
    return fetch


class WeatherHistory(Base):
    def load(self):
        from okee import history
        n = history.refresh_weather(self.con, fetcher=fake_weather(), today=date(2025, 2, 6), first=date(2024, 12, 1))
        self.assertEqual(n, 62 * 24)                            # Dec 1 to Jan 31: the archive stops six days short of today
        return history

    def test_front_found_and_phases(self):
        history = self.load()
        fronts = history.front_dates(self.con)
        self.assertEqual(fronts, {date(2025, 1, 10)})           # the second cold day does not count again
        P = lambda d: history.phase(d, fronts)[0]
        self.assertEqual(P(date(2025, 1, 8)), "ahead")
        self.assertEqual(P(date(2025, 1, 10)), "front")
        self.assertEqual(P(date(2025, 1, 11)), "after1")
        self.assertEqual(P(date(2025, 1, 13)), "after3")
        self.assertEqual(P(date(2025, 1, 15)), "after4")
        self.assertEqual(P(date(2025, 1, 25)), "settled")
        self.assertEqual(history.phase(date(2025, 1, 8), fronts, known_until=date(2025, 1, 8))[0], "settled")   # cannot see ahead

    def test_south_wind_drop_is_not_a_front(self):
        from okee import history
        days = {"2025-01-01": dict(t_mean=72, dew=64, p_mean=1015, dir=180), "2025-01-02": dict(t_mean=60, dew=45, p_mean=1022, dir=180)}
        self.assertEqual(history.find_fronts(days), [])
        days["2025-01-02"]["dir"] = 330
        self.assertEqual([f["date"] for f in history.find_fronts(days)], ["2025-01-02"])

    def test_events_tagged_climatology_runup_and_replay(self):
        history = self.load()
        self.batch("ev.json", {"Events": [{"Event ID": "F1", "Tournament": "Front Day Open", "Format": "Team", "Start date": "2025-01-11",
                                           "Status": "Reported", "Source URL": "https://example.org/f1"}]})
        self.assertEqual(history.enrich_events(self.con, today=date(2025, 2, 6))["events"], 1)
        o = {r["variable"]: r for r in enrich.observations(self.con, "F1")}
        self.assertEqual((o["front_phase"]["value_text"], o["front_phase"]["basis"]), ("after1", "inferred"))
        self.assertEqual(o["runup_fronts"]["value"], 1)
        c = history.climatology(self.con, date(2026, 1, 9))
        self.assertEqual(c["year_count"], 2)
        self.assertEqual(c["front_years"], 1)                   # only 2025 has days on both sides of Jan 9 on record
        self.assertEqual([p["years"] for p in c["front_phase"] if p["key"] == "ahead"], [1])
        self.assertIsNone(c["lake"])                            # no lake history in this test: stays unknown
        r = history.runup(self.con, date(2025, 1, 12), today=date(2025, 1, 12), fetcher=fake_weather())
        self.assertTrue(r["complete"])
        self.assertEqual(r["fronts"], 1)
        self.assertEqual(r["phase"]["key"], "after2")
        rp = history.replay(self.con, "F1")
        self.assertEqual([h["hour"] for h in rp["days"][0]["hours"]], list(range(5, 19)))
        self.assertEqual(rp["days"][0]["hours"][0]["wind_from"], "N")
        self.assertEqual(rp["fronts"], ["2025-01-10"])

    def test_web_copy_keeps_only_tournament_days_of_hourly_weather(self):
        from okee import webbuild
        self.load()
        self.batch("ev.json", {"Events": [{"Event ID": "F1", "Tournament": "Front Day Open", "Format": "Team", "Start date": "2025-01-11",
                                           "Status": "Reported", "Source URL": "https://example.org/f1"}]})
        out = os.path.join(self.tmp, "web")
        webbuild.build(self.con, out_dir=out)
        sql = json.load(open(os.path.join(out, "app.json"), encoding="utf-8"))["sql"]
        hours = [l for l in sql.split("\n") if l.startswith('INSERT INTO "weather_hourly"')]
        self.assertEqual(len(hours), 24)
        self.assertTrue(all("'2025-01-11T" in l for l in hours))
        self.assertEqual(sum(1 for l in sql.split("\n") if l.startswith('INSERT INTO "weather_daily"')), 62)

    def test_web_copy_ships_slow_answers_and_runs_off_the_page(self):
        from okee import webbuild
        self.load()
        out = os.path.join(self.tmp, "web")
        webbuild.build(self.con, out_dir=out)
        with open(os.path.join(out, "app.json"), encoding="utf-8") as fh:
            cache = json.load(fh)["cache"]
        self.assertEqual(sorted(cache), sorted(webbuild.PRECOMPUTED))
        self.assertIn("tests", cache["/api/holdup"])
        with open(os.path.join(out, "engine.js"), encoding="utf-8") as fh:
            eng = fh.read()
        self.assertIn("importScripts", eng)
        with open(os.path.join(out, "index.html"), encoding="utf-8") as fh:
            page = fh.read()
        self.assertIn('new Worker("engine.js")', page)
        self.assertNotIn("__BOOT__", page + eng)


class LakeSurfaceTemperature(Base):
    def fake_post(self, url, body):
        if "stac" in url:
            return {"features": [{"id": "LC09_X", "properties": {"datetime": "2025-01-05T16:00:00Z", "eo:cloud_cover": 5}}]}
        feats = []
        for i, f in enumerate(body["features"]):
            share = 0.3 if i == 0 else 1.0
            feats.append({"properties": {"name": f["properties"]["name"], "statistics": {"b0": {"mean": share}, "b1": {"mean": share * 43000}}}})
        return {"features": feats}

    def test_thermal_band_to_fahrenheit_and_tournament_value(self):
        from okee import watertemp
        n = watertemp.history(self.con, date(2025, 1, 1), date(2025, 1, 10), today=date(2025, 1, 12), post=self.fake_post)
        self.assertEqual(n, 1)
        k = 43000 * 0.00341802 + 149.0
        f = round((k - 273.15) * 9 / 5 + 32, 1)
        s = watertemp.lake_series(self.con)
        self.assertEqual(s["2025-01-05"], {"temp_f": f, "squares": 8})        # the square with 30% clear water is left out
        self.batch("ev.json", {"Events": [{"Event ID": "W1", "Tournament": "Cold Water Open", "Format": "Team", "Start date": "2025-01-11",
                                           "Status": "Reported", "Source URL": "https://example.org/w1"}]})
        self.assertEqual(watertemp.enrich_events(self.con)["events"], 1)       # image six days before: inside eight days
        o = {r["variable"]: r for r in enrich.observations(self.con, "W1")}
        self.assertEqual((o["sat_water_temp_f"]["value"], o["sat_water_temp_f"]["basis"]), (round(f), "estimated"))


class BiteTiming(unittest.TestCase):
    def test_reads_time_of_day_from_report_words(self):
        from okee import timing
        r = lambda t: [(x["windows"], x["big"]) for x in timing.read(t)]
        self.assertEqual(r("all fish caught by 9:30 am"), [(["early", "mid"], False)])
        self.assertEqual(r("bite died about 10:45 am on day 3"), [(["early", "mid"], False)])
        self.assertEqual(r("no limit until about 2 pm"), [(["late"], False)])
        self.assertEqual(r("15 keepers from 8 a.m. to 2 p.m."), [(["early", "mid", "midday", "late"], False)])
        self.assertEqual(r("Co-angler big bass 7.13 lb, about 1:30 pm"), [(["late"], True)])
        self.assertEqual(r("small fish early, the big ones came in the last few hours"), [(["early"], False), (["late"], True)])
        self.assertEqual(r("Slow morning bite that improved as the sun rose"), [(["midday", "late"], False), (["mid", "midday", "late"], False)])
        self.assertEqual(r("bite faded by late morning"), [(["early"], False)])
        self.assertEqual(r("the bite picked up around 11 o'clock"), [(["midday", "late"], False)])
        for admin in ("Scales opened at noon for angler and fish safety", "takeoff 7 am and weigh-in 3 pm with 200 bass",
                      "five-fish, artificial-only, safe light to 3:00 pm", "won by 3 oz", "Big bass 9-5 by Tyler"):
            self.assertEqual(timing.read(admin), [], admin)

    def test_report_counts_tournaments_once_per_window(self):
        from okee import timing
        ms = [{"event_id": "A", "windows": ["early"], "season": "Winter", "big_fish": True, "co_angler": False, "sky": "Sunny", "wind_mph": 5,
               "date": "2020-01-01", "tournament": "T", "words": "w", "how": "early", "technique": None, "kind": "word"},
              {"event_id": "A", "windows": ["early", "mid"], "season": "Winter", "big_fish": False, "co_angler": False, "sky": "Sunny", "wind_mph": 5,
               "date": "2020-01-01", "tournament": "T", "words": "w2", "how": "morning", "technique": None, "kind": "word"},
              {"event_id": "B", "windows": ["late"], "season": "Winter", "big_fish": False, "co_angler": True, "sky": None, "wind_mph": None,
               "date": "2021-01-01", "tournament": "U", "words": "w3", "how": "afternoon", "technique": None, "kind": "word"}]
        r = timing.report(None, "Winter", ms=ms)
        self.assertEqual([w["tournaments"] for w in r["focus"]["windows"]], [1, 1, 0, 1])
        self.assertEqual(r["focus"]["split"], {"early_only": 1, "later_only": 1, "both": 0, "tournaments": 2})
        self.assertEqual(r["big_fish"]["tournaments"], 1)
        self.assertEqual(r["co_angler"]["tournaments"], 1)


class SpotsSunMoonGrass(Base):
    def test_depths_read_from_words_and_moved_to_a_lake_level(self):
        from okee import spots
        self.assertEqual(spots.depths_in("Pitched to isolated pad clumps in 2 to 5 ft"), [(2.0, 5.0)])
        self.assertEqual(spots.depths_in("about 3 1/2 ft of water"), [(3.5, 3.5)])
        self.assertEqual(spots.depths_in("boat held about 5 ft off the bank"), [])
        self.assertEqual(spots.depths_in("fish about 3 ft off the rock piles"), [])
        self.assertEqual(spots.depths_in("a 7 ft rod"), [])

    def test_sun_and_moon_times(self):
        from okee import solunar
        m = solunar.for_day(date(2019, 2, 9))                       # five days after the new moon
        self.assertEqual(m["sunrise"][:4], "7:04")
        self.assertTrue(m["moonrise"].endswith("am") and m["moonset"].endswith("pm"))
        self.assertEqual(sum(p["kind"] == "major" for p in m["periods"]), 2)
        self.assertEqual(solunar._utc_offset(date(2026, 7, 1)), -4)
        self.assertEqual(solunar._utc_offset(date(2026, 12, 19)), -5)

    def test_big_bass_would_have_won(self):
        from okee import spots
        rows = [{"Event ID": f"B{i}", "Tournament": "Pot Open", "Format": "Team", "Start date": f"2024-01-{10 + i}", "Status": "Reported",
                 "Big bass lb": bb, "Source URL": f"https://example.org/b{i}"} for i, bb in enumerate([6.5, 7.5, 8.5, 9.5])]
        self.batch("bb.json", {"Events": rows})
        b = spots.big_bass(self.con, date(2024, 1, 20))
        self.assertEqual(b["season"]["tournaments"], 4)
        self.assertEqual({w["lb"]: w["share"] for w in b["season"]["would_win"]}[8], 0.5)
        self.assertEqual(b["window"], [12, 1, 2])

    def test_grass_area_cut_to_the_lake(self):
        from okee import grass
        box = grass._clip([(0, 0), (4, 0), (4, 4), (0, 4)], 1, 1, 6, 6)
        self.assertEqual(sorted(set(box)), [(1, 1), (1, 4), (4, 1), (4, 4)])
        self.assertTrue(all(len(a["coords"]) >= 4 for a in grass.areas()))

    def test_grass_change_flagged(self):
        from okee import grass
        grass.store(self.con, [({"id": "S1", "date": "2026-10-01", "cloud": 1}, {"area": "Coot Bay", "seen_share": 1, "green_share": 0.6, "ndvi": 0.4})], date(2026, 12, 1))
        grass.store(self.con, [({"id": "S2", "date": "2026-11-20", "cloud": 1}, {"area": "Coot Bay", "seen_share": 1, "green_share": 0.3, "ndvi": 0.1})], date(2026, 12, 1))
        r = grass.report(self.con, date(2026, 12, 1))["areas"][0]
        self.assertEqual(r["flags"], ["Less green than on 2026-10-01"])


class BackSeatExtras(Base):
    def test_color_families(self):
        from okee import backseat
        self.assertEqual(backseat.families("Black/blue; Killer Gill"), ["Black and blue, junebug (dark)", "Bluegill and bream"])
        self.assertEqual(backseat.families("Gold Rush"), ["Shiner and gold"])
        self.assertEqual(backseat.families("Green pumpkin"), ["Green pumpkin, watermelon (natural)"])

    def test_spawn_words_and_negation(self):
        from okee import backseat
        self.batch("sp.json", {"Events": [{"Event ID": "S1", "Tournament": "Spawn Open", "Format": "Team", "Start date": "2025-02-08", "Status": "Reported",
                                            "Source URL": "https://example.org/s1", "Notes": "Caught prespawn fish staging on the outside grass."},
                                           {"Event ID": "S2", "Tournament": "Cold Open", "Format": "Team", "Start date": "2025-02-15", "Status": "Reported",
                                            "Source URL": "https://example.org/s2", "Notes": "No beds anywhere yet; fish on the outside grass."}]})
        ev, m = backseat.spawn_mentions(self.con)
        self.assertEqual(m["S1"]["stages"], {"Prespawn"})
        self.assertNotIn("S2", m)

    def test_mats_on_the_downwind_shore(self):
        from okee import backseat, edge
        wind = edge.wind_by_area("N", 15)
        onto = wind["groups"]["onto"][0]["name"]
        g = {"areas": [{"area": onto, "latest": {"date": "2026-12-01", "green": 0.6}, "previous": {"date": "2026-11-01", "green": 0.4}}]}
        m = backseat.mats(g, wind)
        self.assertEqual((m["areas"][0]["side"], m["areas"][0]["rising"]), ("onto", True))


class OnTheWater(Base):
    def test_day_log_becomes_a_debrief(self):
        import json
        from okee import edge, onwater, server
        from datetime import datetime
        t0 = datetime(2027, 1, 9, 8, 10).timestamp() * 1000
        log = {"date": "2027-01-09", "name": "Club Day", "bites": [
            {"t": t0, "outcome": "kept", "bait": "Stick worm, Senko", "technique": "Stick worm", "color": "Black and blue", "note": None},
            {"t": t0 + 20 * 60000, "outcome": "lost", "bait": "Stick worm, Senko", "technique": "Stick worm", "color": "Black and blue", "note": "reeds"},
            {"t": t0 + 4 * 3600000, "outcome": "kept", "bait": "Bladed jig", "technique": "Bladed jig", "color": None, "note": None}]}
        text = onwater.LOG_MARK + "\n" + json.dumps(log)
        r = server.api(self.con, "/api/daylog", {}, {"text": text})
        self.assertEqual((r["bites"], r["kept"]), (3, 2))
        d = edge.debriefs(self.con)[0]
        self.assertEqual((d["name"], d["fish"], d["bites"]), ("Club Day", 2, 3))
        self.assertEqual(sorted((b["bait"], b["bites"], b["keepers"]) for b in d["baits"]), [("Bladed jig", 1, 1), ("Stick worm, Senko", 2, 1)])
        self.assertIn("8 to 9 am", d["best_time"])
        with self.assertRaises(ValueError):
            onwater.parse_day_log("hello")

    def test_holdup_correction(self):
        from okee import holdup
        self.assertEqual([round(a, 3) for a in holdup.bh([0.001, 0.02, 0.5], 3)], [0.003, 0.03, 0.5])
        self.assertEqual([round(a, 3) for a in holdup.bh([0.001, 0.02], 200)], [0.2, 1.0])     # 198 more tests that found nothing
        self.assertEqual(holdup.Q, 0.10)


class Setups(Base):
    def tour(self):
        self.con.execute("INSERT INTO my_tournaments(date,name,created_at) VALUES('2099-01-09','Club day','x')")
        self.con.commit()
        return self.one("SELECT id FROM my_tournaments")[0]

    def test_rods_round_trip(self):
        from okee import setups
        setups.save_rod(self.con, 3, {"name": "7'3 MH flipping", "line_type": "Braid", "line_lb": "65", "techniques": ["Flipping and pitching"]})
        rods = setups.rods(self.con)
        self.assertEqual([r["slot"] for r in rods], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual((rods[2]["name"], rods[2]["line_lb"], rods[2]["techniques"]), ("7'3 MH flipping", 65.0, ["Flipping and pitching"]))
        self.assertIsNone(rods[0]["name"])
        self.assertEqual(rods[0]["techniques"], [])
        setups.save_rod(self.con, 3, {"name": " ", "line_lb": ""})
        self.assertIsNone(setups.rods(self.con)[2]["name"])
        self.assertEqual(self.count("my_rods"), 0)
        for bad in (0, 8, "x"):
            with self.assertRaises(ValueError):
                setups.save_rod(self.con, bad, {"name": "a"})
        with self.assertRaises(ValueError):
            setups.save_rod(self.con, 1, {"name": "a", "line_lb": "heavy"})

    def test_lineup_round_trip_and_bad_tournament(self):
        from okee import setups
        tid = self.tour()
        setups.save_rod(self.con, 2, {"name": "Jig rod"})
        setups.save_lineup(self.con, tid, [{"slot": 2, "technique": "Bladed jig", "bait": "ChatterBait", "color": "Black and blue", "weight": "1/2 oz"},
                                           {"slot": 5, "bait": "Speed Worm"}, {"slot": 6, "bait": "  "}])
        rows = setups.lineup(self.con, tid)
        self.assertEqual(len(rows), 7)
        self.assertEqual((rows[1]["bait"], rows[1]["source"], rows[1]["rod"]["name"]), ("ChatterBait", "yours", "Jig rod"))
        self.assertEqual(rows[4]["bait"], "Speed Worm")
        self.assertIsNone(rows[5]["bait"])
        self.assertEqual(self.count("my_lineups"), 2)
        setups.save_lineup(self.con, tid, [{"slot": 1, "bait": "Frog"}])           # a save replaces the lineup
        self.assertEqual(self.count("my_lineups"), 1)
        with self.assertRaises(ValueError):
            setups.save_lineup(self.con, 999, [{"slot": 1, "bait": "Frog"}])
        with self.assertRaises(ValueError):
            setups.save_lineup(self.con, tid, [{"slot": 9, "bait": "Frog"}])
        self.assertEqual(self.count("my_lineups"), 1)

    def test_suggest_matches_marked_rods(self):
        from okee import setups
        setups.save_rod(self.con, 2, {"name": "a", "techniques": ["Bladed jig"]})
        setups.save_rod(self.con, 5, {"name": "b", "techniques": ["Flipping and pitching"]})
        picks = [{"technique": "Flipping and pitching", "bait": "Creature", "color": None, "weight": "1 oz"},
                 {"technique": "Swimming worm", "bait": "Speed Worm", "color": "Junebug", "weight": None},
                 {"technique": "Bladed jig", "bait": "ChatterBait", "color": None, "weight": None}]
        got = setups.suggest(setups.rods(self.con), picks)
        self.assertEqual([r.get("technique") for r in got], ["Swimming worm", "Bladed jig", None, None, "Flipping and pitching", None, None])
        self.assertEqual(got[4]["source"], "game plan suggestion")
        self.assertIsNone(got[0]["weight"])                                        # nothing invented
        other = db.connect(os.path.join(self.tmp, "u.db"))
        self.addCleanup(other.close)
        plain = setups.suggest(setups.rods(other), picks)
        self.assertEqual([r.get("technique") for r in plain][:4], ["Flipping and pitching", "Swimming worm", "Bladed jig", None])


    def test_setup_api(self):
        from okee import server
        self.seed()
        tid = self.tour()
        api = lambda path, q=None, body=None: server.api(self.con, path, q or {}, body)
        self.assertTrue(api("/api/rods", body={"slot": 1, "name": "Worm rod", "techniques": ["Swimming worm"]})["saved"])
        got = api("/api/rods")
        self.assertEqual(got["rods"][0]["name"], "Worm rod")
        self.assertIn("Swimming worm", got["techniques"])
        self.assertTrue(api("/api/lineup", body={"tournament_id": tid, "rows": [{"slot": 1, "bait": "Speed Worm", "technique": "Swimming worm"}]})["saved"])
        lu = api("/api/lineup", {"tournament": [str(tid)], "suggest": ["1"]})
        self.assertEqual((lu["tournament"]["name"], lu["rows"][0]["bait"], len(lu["rows"])), ("Club day", "Speed Worm", 7))
        self.assertEqual(len(lu["suggestion"]), 7)
        filled = [r for r in lu["suggestion"] if r.get("technique")]
        self.assertTrue(filled)
        self.assertTrue(all(r["source"] == "game plan suggestion" for r in filled))
        self.assertEqual(len({r["technique"] for r in filled}), len(filled))        # no technique twice
        self.assertNotIn("suggestion", api("/api/lineup", {"tournament": [str(tid)]}))
        with self.assertRaises(ValueError):
            api("/api/lineup", {"tournament": ["999"]})
        card = api("/api/upcoming", {"refresh": ["0"]})["upcoming"][0]
        self.assertEqual(card["lineup_count"], 1)
        api("/api/upcoming", body={"delete": tid})
        self.assertEqual(self.count("my_lineups"), 0)

    def test_debrief_list_carries_the_lineup(self):
        from okee import server, setups
        self.con.execute("INSERT INTO my_tournaments(date,name,created_at) VALUES('2020-01-09','Old day','x')")
        self.con.commit()
        tid = self.one("SELECT id FROM my_tournaments")[0]
        setups.save_lineup(self.con, tid, [{"slot": 4, "bait": "Frog", "technique": "Frog"}])
        td = server.api(self.con, "/api/debriefs", {}, None)["to_debrief"][0]
        self.assertEqual([(r["slot"], r["bait"]) for r in td["lineup"]], [(4, "Frog")])


    def test_phone_pages_show_lineup(self):
        from okee import mine, offline, onwater, setups
        self.seed()
        tid = self.tour()
        t = dict(self.con.execute("SELECT * FROM my_tournaments WHERE id=?", (tid,)).fetchone())
        today = date(2026, 12, 16)
        before = mine.card(self.con, dict(t), today)
        self.assertEqual(before["my_lineup"], [])
        self.assertNotIn("Your seven setups", offline.page(before))
        setups.save_rod(self.con, 2, {"name": "Jig rod", "line_type": "Fluorocarbon", "line_lb": 17})
        setups.save_lineup(self.con, tid, [{"slot": 2, "technique": "Bladed jig", "bait": "ZZ Test Blade", "color": "Green pumpkin"}])
        c = mine.card(self.con, dict(t), today)
        self.assertEqual([(r["slot"], r["bait"], r["rod"]["name"]) for r in c["my_lineup"]], [(2, "ZZ Test Blade", "Jig rod")])
        self.assertEqual([r["technique"] for r in c["rods"]], [r["technique"] for r in before["rods"]])      # the ranking is untouched
        html = offline.page(c)
        for want in ("Your seven setups", "ZZ Test Blade", "Jig rod", "17 lb Fluorocarbon"):
            self.assertIn(want, html)
        water = onwater.page(c, None)
        self.assertIn("ZZ Test Blade", water)
        data = json.loads(water.split('id="data">')[1].split("</script>")[0].replace("<\\/", "</"))
        self.assertEqual([r["bait"] for r in data["rods"]], ["ZZ Test Blade"])
        self.assertIn("Your seven setups", water)
        self.assertNotIn("Back-seat order from co-angler reports", water)
        self.assertIn('<div class="k">2</div>', water)                              # numbered by rod, not by position

    def test_on_water_never_invents_a_technique(self):
        from okee import mine, onwater, setups
        self.seed()
        tid = self.tour()
        t = dict(self.con.execute("SELECT * FROM my_tournaments WHERE id=?", (tid,)).fetchone())
        setups.save_lineup(self.con, tid, [{"slot": 5, "bait": "Speed Worm"}, {"slot": 6, "notes": "spare"}])
        water = onwater.page(mine.card(self.con, t, date(2026, 12, 16)), None)
        data = json.loads(water.split('id="data">')[1].split("</script>")[0].replace("<\\/", "</"))
        self.assertEqual([(r["label"], r["technique"], r["bait"]) for r in data["rods"]], [("Speed Worm", None, "Speed Worm")])       # a notes-only rod is not a bait
        self.assertIn('technique: r ? r.technique : null', water)
        self.assertIn('r.bait || r.label', water)

    def test_fill_keeps_filled_rods_and_rank_order(self):
        from okee import server, setups
        picks = [{"technique": f"T{i}", "bait": f"B{i}", "color": None, "weight": None} for i in range(1, 8)]
        got = setups.suggest(setups.rods(self.con), picks, skip=[1, 2, 3, 4, 5], have=["T2"])
        self.assertEqual([(r["slot"], r.get("technique")) for r in got], [(1, None), (2, None), (3, None), (4, None), (5, None), (6, "T1"), (7, "T3")])
        self.seed()
        tid = self.tour()
        lu = server.api(self.con, "/api/lineup", {"tournament": [str(tid)], "suggest": ["1"]})
        top = [r["technique"] for r in lu["suggestion"] if r.get("technique")]
        part = server.api(self.con, "/api/lineup", {"tournament": [str(tid)], "suggest": ["1"], "filled": ["1,2,3,4,5"], "have": [top[0]]})
        self.assertEqual([r.get("technique") for r in part["suggestion"]], [None] * 5 + top[1:3])


    def test_bad_input_is_refused_cleanly(self):
        from okee import setups
        tid = self.tour()
        for lb in ("inf", "-5", "nan"):
            with self.assertRaises(ValueError):
                setups.save_rod(self.con, 1, {"name": "a", "line_lb": lb})
        for techs in ("Frog", ["Not a technique"], [3]):
            with self.assertRaises(ValueError):
                setups.save_rod(self.con, 1, {"name": "a", "techniques": techs})
        self.assertEqual(self.count("my_rods"), 0)
        for tid_bad, rows in ((None, []), ("x", []), (tid, "rows"), (tid, ["row"]), (tid, [{"slot": 1, "bait": 5}])):
            if rows == [{"slot": 1, "bait": 5}]:
                setups.save_lineup(self.con, tid_bad, rows)                       # a number is just text
                continue
            with self.assertRaises(ValueError):
                setups.save_lineup(self.con, tid_bad, rows)
        with self.assertRaises(ValueError):
            setups.save_rod(self.con, 1, "not a rod")

    def test_rods_save_together_or_not_at_all(self):
        from okee import server, setups
        api = lambda body: server.api(self.con, "/api/rods", {}, body)
        self.assertTrue(api({"rods": [{"slot": 1, "name": "One"}, {"slot": 2, "name": "Two", "techniques": ["Frog"]}]})["saved"])
        self.assertEqual([r["name"] for r in setups.rods(self.con)][:2], ["One", "Two"])
        with self.assertRaises(ValueError):
            api({"rods": [{"slot": 1, "name": "Changed"}, {"slot": 2, "name": "Two", "line_lb": "heavy"}]})
        self.assertEqual(setups.rods(self.con)[0]["name"], "One")                  # the good row was not saved alone
        with self.assertRaises(ValueError):
            api({"rods": "all of them"})

    def test_lineup_has_no_stored_source_and_old_databases_are_tidied(self):
        from okee import server, setups
        self.assertNotIn("source", [r[1] for r in self.con.execute("PRAGMA table_info(my_lineups)")])
        tid = self.tour()
        setups.save_lineup(self.con, tid, [{"slot": 1, "bait": "Frog"}])
        self.assertEqual([r["source"] for r in setups.lineup(self.con, tid)][:2], ["yours", None])
        old = os.path.join(self.tmp, "old.db")
        c = db.connect(old)
        c.execute("ALTER TABLE my_lineups ADD COLUMN source TEXT")
        c.execute("INSERT INTO my_lineups(tournament_id, slot, bait, source) VALUES (1, 1, 'Frog', 'yours')")
        c.commit()
        c.close()
        c = db.connect(old)
        self.addCleanup(c.close)
        self.assertNotIn("source", [r[1] for r in c.execute("PRAGMA table_info(my_lineups)")])
        self.assertEqual(c.execute("SELECT bait FROM my_lineups").fetchone()[0], "Frog")
        self.seed()
        card = server.api(self.con, "/api/upcoming", {"refresh": ["0"]})["upcoming"][0]
        self.assertEqual((card["lineup_count"], len(card["my_lineup"])), (1, 1))


if __name__ == "__main__":
    unittest.main()
