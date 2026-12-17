# User guide

A personal tool for a co-angler: it keeps Lake Okeechobee tournament results, winning
baits, conditions and your own fishing logs in one database, and turns them into a
weekly report and a ranked seven-rod lineup. It never fills a gap with a guess: a value
nobody reported stays empty and is printed as "unknown".

## What you need

Python 3.10 or newer. Nothing else to install (standard library only).

## Commands

Run these from the project's top folder.

```powershell
python -m okee init
```

Creates `data/okeechobee.db` and imports the seed file `data/seed/okeechobee_intelligence.json`.
Safe to run again: the same file is never imported twice.

```powershell
python -m okee weekly --online
```

The weekly run (see below). Leave out `--online` to work without the internet.

```powershell
python -m okee recommend --date 2027-01-09 --front cold_front --wind-mph 15 --water-f 60 --lake-trend rising
```

A ranked seven-rod lineup, backups, starting areas and comparable past events for that
date. Only `--date` is required. `--front` is one of `cold_front`, `post_front`,
`warming`, `stable`.

```powershell
python -m okee summary --by technique --season Winter --front cold_front
```

Counts by `season`, `month`, `tournament`, `trail`, `format`, `division`, `technique`,
`bait`, `color`, `cover`, `area`, `conditions`, `front`, `moon`, `wind` or `lake_trend`.
Filters: `--date-from`, `--date-to`, `--season`, `--month`, `--tournament`, `--format`,
`--division`, `--technique`, `--bait`, `--color`, `--cover`, `--area`, `--conditions`,
`--front`, `--days one|multi`. Add `--json` for raw output.

```powershell
python -m okee log --date 2026-12-19 --area "Okeechobee HP-01" --bait "Swim jig + white trailer" --color "White" --outcome "3 bass, 9 lb" --conditions "Post-front, NW wind"
```

Adds one of your own fishing log entries.

```powershell
python -m okee ui
```

Opens the web app at http://127.0.0.1:8765 (leave the window running; Ctrl+C stops it).
Five screens: **Game Plan** (pick a date and expected conditions, get the ranked rods,
backups, starting areas and closest past events), **Tournaments** (search, then click
one for its standings, baits and conditions), **Patterns**, **My Log** (add entries)
and **Sources** (coverage, disagreements, backlog). It follows your light or dark
setting, works on a phone-sized window, and is reachable only from this computer.
Colored dots show where each detail came from; a grey dot means unknown.

The **Map** screen draws the lake's outline with a pin for each fishing area and
launch ramp named in the evidence; click a pin for the tournaments behind it. The
outline and pin positions come from OpenStreetMap (looked up 2026-12-13, stored in
`okee/ui/lake.json` and `okee/places.json`, so the map works offline). A pin marks
the named place (a bay, an island, a canal mouth, a marina), never a waypoint.
Anything too vague to place ("Southern end", "Main lake") or not found on
OpenStreetMap (Scott Driver ramp, your own area names such as "West Wall") is listed
under "Not on the map" rather than guessed. To place one yourself, add an entry to
`okee/places.json`.

Other commands: `import <file.json>`, `enrich --online`, `export`, `status`, `conflicts`,
`resolve-conflict <id> --accept existing|incoming`, `backlog [--add "..."] [--done <id>]`.

```powershell
python -m unittest discover -s tests
```

Runs the tests (37, about two seconds, no internet).

## The weekly run

Target: Monday morning, Eastern Time. **Nothing is scheduled for you**; run the command
yourself, or set up a schedule (below).

`python -m okee weekly --online` does this, in order:

1. Imports any new `.json` files in `inbox/`. A file already imported is skipped.
2. Calculates the moon phase for every dated event.
3. Looks up historical weather (Open-Meteo archive, a reanalysis model, never a
   forecast) and USGS lake level for event dates. Events in the last five days wait
   until the archive has them.
4. Reads each page in the source list once, if the site's robots.txt allows it, and
   records whether the page changed since last week. A page that refuses is recorded as
   unavailable and left alone.
5. Writes `reports/weekly-<date>.md` and `exports/okeechobee-intel-<date>.xlsx` (plus
   CSV files). Each run writes new files; earlier reports are kept.

The report covers the previous seven days and a 30-day lookback for results published
late, then upcoming events, recommendations, coverage gaps, open conflicts and the
source backlog.

**What the weekly run cannot do by itself:** read a recap and pull out the winner,
baits and area. Step 4 tells you which pages changed; turning a page into data is done
by hand. The routine is: run the weekly command, research the changed and unchecked
sources in this week's report and write an inbox file, review the file, then run the
weekly command again.

### Adding new data (inbox files)

Put a JSON file in `inbox/` with the same table names and column names as the seed
file. Include only the tables you have. Example:

```json
{
  "retrieved_date": "2027-01-11",
  "tables": {
    "Events": [
      {"Tournament": "Roland Martin Q1", "Format": "Team", "Start date": "2027-01-09",
       "Winner": "Smith / Jones", "Winning weight": "27-8", "Field count": 104,
       "Launch ramp": "Clewiston", "Status": "Reported",
       "Source URL": "https://example.org/recap", "Source scope": "Event recap or results"}
    ],
    "Bait Patterns": [
      {"Event ID": "EV-...", "Angler": "Smith / Jones", "Technique": "Swim jig",
       "Bait model": null, "Color": null, "Source URL": "https://example.org/recap"}
    ]
  }
}
```

- Weights may be decimal pounds (`27.5`) or pounds-ounces (`"27-8"`, `"27 lb 8 oz"`);
  ounces are divided by 16. The original text is kept beside the converted value.
- Leave a value out, or use `null`, when it is unknown. Do not put 0.
- Give an `Event ID` if you know the existing one. Without it the event is matched by
  tournament name, format and date; a date inside a multi-day event's range is treated
  as that event. A new event with no ID gets a stable generated one (shown in the
  ingestion summary), which later rows should use.
- Extra columns the seed does not have are accepted: `Trail`, `Launch ramp`,
  `Occurrence status` (`scheduled`, `reported_held`, `confirmed_held`, `postponed`,
  `canceled`, `results_pending`), `Big bass lb`, `Retrieved date`; standings `Fish count`,
  `Big bass lb`, `Payout`; baits `Trailer color`, `Hooks`, `Line`; conditions
  `Wind gust mph`, `Cloud / rain`, `Pressure trend`, `Recent front`, `Lake datum`, `Basis`
  (`measured`, `reported` or `inferred`); locations `Depth min ft`, `Depth max ft`,
  `Vegetation`, `Bottom`, `Position`, `Wind exposure`.

### When new data disagrees with old data

Nothing is overwritten. A different winner, weight, date, field size or placing is
logged as a conflict and the stored value stays. `python -m okee conflicts` lists them;
`resolve-conflict <id> --accept incoming` applies the new value and keeps the old
version in the `event_versions` table. Filling in a blank, or changing a status, is
applied straight away and the earlier version is kept the same way. Every row of every
file is also stored word for word in `raw_rows`.

### Optional: schedule it for Monday 7:00 am

This creates a Windows scheduled task. It is not set up until you run it.

```powershell
schtasks /Create /TN "Okeechobee weekly" /SC WEEKLY /D MON /ST 07:00 /TR "cmd /c cd /d \"%USERPROFILE%\Desktop\Okeechobee Fishing\okeechobee-intel\" && python -m okee weekly --online"
```

The time is your computer's clock, so it is Eastern only if the computer is set to
Eastern. To remove it: `schtasks /Delete /TN "Okeechobee weekly"`.

## Your own tournaments: boater, tackle and the week-of refresh

These three things are about you, not about the lake. None of them is stored as
evidence and none of them changes what past tournaments are recorded as showing.

**Boater-aware back seat.** On an Upcoming card or the Game Plan, pick what your boater
plans to do: flip heavy cover, cover water, fish slowly, or go offshore. The back-seat
rods are ranked from co-angler reports first and everyone's reports second, then moved
up or down for the boater's style. Each rod says whether it fits behind that boater and
why. The style adjustment is a suggestion from how the boat is positioned. It cannot be
back-tested, because no source says which co-angler fished behind which boater. The
"same-style days" count is the nearest evidence there is: tournaments where boaters
reported that style and a co-angler reported the technique.

**Tackle.** The Tackle tab holds what you own (bait, color, weight, technique). Each
plan is checked against it: *Have it* (a bait the sources named), *Close substitute*
(same technique, different bait), or *Need*. Nothing is ordered or priced.

**Week-of refresh.** When one of your tournaments is within 10 days, the forecast
(Open-Meteo, a model) and the latest USGS lake level are fetched once a day, the plan is
rebuilt on those conditions, and that day's look is saved. The card then says what moved
since the previous look: sky, front, wind (4 mph or more), estimated water temperature
(3 F or more), lake level (0.15 ft or more), and any rod entering, leaving or changing
place in the top three. It runs when the app is opened, or with:

```
python -m okee refresh
```

A Windows scheduled task, "Okeechobee Intel daily refresh" (set up 2026-12-14), runs
`daily-refresh.cmd` every day at 6:00 AM while you are signed in, or at the next sign-in if
the computer was off. Output goes to `reports\refresh-log.txt`. Remove it with
`Unregister-ScheduledTask -TaskName 'Okeechobee Intel daily refresh'`.

**Offline page for your phone.** `python -m okee offline` (or *Save for my phone* on an
Upcoming card) writes one page per upcoming tournament into the `offline` folder:
conditions, weight to aim for, back-seat rods, tackle check, what winners reported,
areas and the closest past tournaments. The page is a single file with no scripts and
nothing to download, so it opens with no signal. It is a copy: it says when it was
saved, it cannot be changed, and it is only as fresh as that. The daily scheduled task
rewrites the pages each morning; getting the file onto the phone is a manual step.

**The whole app as one web page.** `python -m okee web` writes `web/index.html` and
`web/app.json`: the normal screens, with this package's own Python code and a copy of the
database running inside the browser (Pyodide, loaded from cdn.jsdelivr.net) instead of
on a server. It is what gets published as the private "Okeechobee" artifact. It is a
copy as of the moment it was built: changes made in it are not kept, the forecast and
gauge look-ups are off, and it needs a connection to load. Try it locally at
`http://127.0.0.1:8765/web/` while the app is running.

## Debriefs, recent results, water, wind and places (added 2026-12-15)

- **Tournament debriefs** (My Log tab, or "Debrief it" on a fished tournament under Upcoming): your place, weight, bites,
  what your boater did, and each bait with bites and keepers. Every bait becomes a personal log entry labelled
  "Tournament debrief", so it counts toward later rankings as your own evidence. It is never added to tournament evidence.
  Editing a debrief replaces its log entries; removing it removes them.
- **On the lake lately** (Game Plan): tournaments in the 30 days before the date (or before today, for a future date),
  widened to 45 or 60 days until three results are in it, with techniques reported and winning weights against the usual
  for the season.
- **Water let out of the lake**: USGS daily flow at S-77, S-308, S-354/S-3 and S-351, and Fisheating Creek inflow, fetched once
  a day by the refresh. The Kissimmee River has no active USGS gauge at its mouth, so it is missing. Flows do not change the ranking.
- **Plant control notices**: FWC's robots.txt blocks AI crawlers, so the app does not fetch FWC pages. Paste what a notice says
  under Water and spraying on the Game Plan; named areas it mentions are flagged under Where to start.
- **Wind by area**: wind direction (from the forecast, or picked by hand) sorts named places into the shore the wind blows onto,
  the lee, along-shore and mid-lake, from each place's side of the lake only (inferred; it does not know grass or marsh).
- **What it takes to place**: median weight at 3rd, 5th and 10th per division, one-day and multi-day apart, with this trail and
  this season where they have results. Sources mostly list only the top places, so how deep a field pays is usually unknown.

## Releases, wind and satellite clarity in the history (added 2026-12-15)

- `python -m okee enrich --online` now also stores, for every tournament, the water released through the outlet structures in
  the week before (USGS, measured) and whether releases were rising, falling or steady. Wind direction was already stored
  (Open-Meteo, modelled); the study groups it into four quarters.
- `python -m okee satellite` reads Sentinel-2 images through Microsoft's Planetary Computer (free, no account): nine squares of
  open lake, placed by geometry on the OpenStreetMap outline (the middle, and 60% of the way to the shore in eight directions),
  water pixels only. It stores estimated turbidity (Dogliotti 2015, FNU) and an algae index (NDCI, Mishra and Mishra 2012)
  for the latest images and, for each tournament since late 2016, from the clearest image in the week before. The daily
  refresh reads the latest images. These are estimates from space, of open water, not samples and not the marsh edges.
- The Conditions tab tests all of these like the other conditions, and adds "Wind and where winners fished": whether the areas
  named in a tournament sat on the shore the wind blew onto or in its lee, against shuffled wind days from the same season.

## How evidence is kept apart

| Kind | Where | Label in reports |
|---|---|---|
| Tournament results and patterns | `events`, `standings`, `bait_patterns`, `conditions`, `locations` | Tournament evidence, or Manufacturer report |
| Looked-up conditions | `condition_observations`, `lake_levels` | Measured, Modelled, Calculated or Inferred |
| Your fishing logs | `personal_logs` | Personal log |
| Lineups (imported and generated) | `recommendations` | Suggestion |
| Schedules without verified results | `scheduled_events` | Coverage gap |
| Source links and what to chase | `sources`, `source_checks`, `source_backlog` | Registry / backlog |

"Reported" does not mean "verified". The seed file says its web claims were not
rechecked when it was exported, so no event is marked `confirmed_held` until an update
says so. Events whose only link is an organizer's home page are listed in the report as
leads, not proof.

## How recommendations are ranked

Each past event gets a match weight for the target date: 1.0 in the same season or
within a month, 0.35 otherwise; plus 1.0 if its source reported the same front, 0.6 for
a related front or a matching modelled temperature trend, 0.4 for water temperature
within 4°F, 0.3 each for similar modelled wind and the same measured lake trend, 0.2
for the same moon phase. A technique's score is the sum of the weights of the events it
appears in (an event counts once, however many bait rows it has), times 0.6 if only a
manufacturer reported it, plus half again when a co-angler reported using it. Your own
Okeechobee logs add 0.4 for a day it got bites and subtract 0.2 for a day it did not;
logs from other lakes are shown but not scored. These weights are judgement calls, not
statistics. Seasons are Dec-Feb winter, Mar-May spring, Jun-Aug summer, Sep-Nov fall.

Color, lure weight, trailer, line and presentation are copied from the evidence, with
the event that reported each. If no event reported one, your log is used, then the
imported baseline lineup, each labelled; otherwise it is "unknown". The one-line
co-angler tips are generic suggestions and are labelled as such.

## Do conditions matter? (the Conditions tab)

`okee/study.py` tests water temperature, lake level, wind, cloud cover, air temperature,
sky, lake trend and air trend against (a) the winning weight in one-day tournaments, team
and individual apart, and (b) which techniques were reported. Each comparison is checked
against 600 shuffles of the data. Anything that looks real is tested again with the
shuffling done only inside the same season and the same depth of report (one or two
anglers named, or more), because winter write-ups name about six anglers and other
seasons about one. The screen labels each pattern *Holds up within a season*, *Hint* or
*Mostly time of year*, and says how many comparisons were run and how many would look
real by luck. The random seed is fixed, so the same data gives the same answer. It shows
what went together, never cause.

## Ten-year history (imported 2026-12-13)

Four files in `inbox/` (`2026-12-13-history-*.json`) added events back to December 2016:
MLF/FLW (Tour, Toyota/Costa Series, BFL Gator Division), B.A.S.S. (Elite, Open, college,
regional), American Bass Anglers, Roland Martin Marine Center Series, Xtreme Bass Series
and clubs. `data/okeechobee-before-history.db` is the database as it was before.

Known holes, also listed on the Sources screen: Roland Martin series 2017-2019; ABA from
March 2019 through 2022; Florida B.A.S.S. Nation adult events before 2026; Big O Showdown
and Bass Busters before 2026; Costa Series January 2018 (held, results not found); most
co-angler standings for the 2024 Bassmaster Open. MLF's own site disallows automated
reading, so MLF rows come from republished releases and search excerpts (marked as such).

Reported technique and area wording is stored as written. For counting, similar wording
is grouped (`TECHNIQUES` and `AREAS` in `okee/analysis.py`): "ChatterBait" and "vibrating
jig" count as Bladed jig; "Harney Pond area, west side" counts as Harney Pond. School and
college events are a separate format class, and an every-fish-counts total is left out of
winning-weight benchmarks.

## Limitations

- **Small sample.** 29 events, 20 bait rows from 9 events, 9 with a reported color.
  Most techniques rest on one or two events. Rankings show what winners were reported
  using, not what causes a win. This is a first-pass baseline, not a census.
- **The Excel workbook named in the brief was not found** (`okeechobee_tournament_intelligence.xlsx`),
  so only the JSON was imported. If it holds anything the JSON lacks, it is not here.
- **Research is not automated.** The weekly run detects changed pages; it does not
  extract results from them. Some sites refuse automated reading (see the report's
  source-check table), so those need checking by hand.
- **Weather is modelled**, from a reanalysis for one point on the lake (26.95, -80.80,
  the point the lake-kit uses). Wind reads low. The cooling/warming label is inferred
  from modelled temperature (8°F change against the prior three days), not from an
  observed front.
- **Lake level** comes from the USGS Clewiston gauge (264514080550700), which the
  lake-kit found within 0.04 ft of the NGVD29 lake gauge. Reported levels keep their
  "Unverified" datum; the report shows them beside the gauge but does not relabel them.
  No NGVD29-to-NAVD88 conversion is applied.
- **Water temperature**: the USGS outlet gauges returned no values for these dates, so
  it is unknown except where a source reported it.
- **Wind direction and water clarity** you supply for a target date are recorded but do
  not affect the ranking: no event ties an area to wind exposure and only one has a
  clarity report.
- **Locations are names only.** No coordinates, and most have no depth. Launch ramp is
  empty for every seed event.
- **Technique matching for your logs** uses keywords (for example "Speed Worm" counts
  as a swimming worm, "Big EZ" as a swimbait). Check `okee/recommend.py` if a bait is
  grouped wrongly.
- **Conflicts in standings and lake levels** are logged but can only be settled by
  importing a corrected file; `resolve-conflict` applies event fields only.
- A day-two row for a multi-day event must carry the event's ID or fall inside its
  recorded date range; otherwise it would be read as a new event.

## Files

```
okee/            the program (importer, enrich, analysis, recommend, weekly, report, export, cli, server)
okee/ui/         the web app's single page
okee_ui.py       starts the web app from any folder
tests/           unit tests
data/seed/       the seed JSON, unchanged
data/okeechobee.db   the database (created by init)
data/snapshots/  pages saved by source checks
inbox/           put weekly update files here
reports/         weekly reports, recommendations, ingestion summaries
exports/         Excel workbooks and CSV folders
```

## When they bit (added 2026-12-15)

`okee/timing.py` reads time-of-day mentions from the report words already on file (bait evidence and retrieve notes,
condition summaries, location notes and event notes). Clock times ("limit by 10:30 am", "until about 2 pm",
"8 a.m. to 2 p.m.") and words ("first hour", "afternoon", "slow morning", "once the sun was up") are placed in four
windows: launch to 9, 9 to 11, 11 to 1, and 1 to weigh-in. Takeoff, weigh-in, scales, safe-light and engine times are
ignored. Each reading keeps the words it came from. Counts are tournaments, not fish; a tournament counts once per window.
The Game Plan shows the target season's split ("early only", "later only", "both") and big-fish times, with every quote;
the Conditions tab shows the split by season, sky and wind. A lean is only stated when one side has at least 1.5 times
the other and three more tournaments. No test against chance is run: the groups are too small. API: `/api/timing?season=Winter`.

## Fronts, the usual weather for a date, the week before, replays and lake surface temperature (added 2026-12-15)

`python -m okee history` stores an hourly weather record for a point on the lake from 2000 on (Open-Meteo archive
reanalysis: a model, not a station), keeps daily summaries of it (`weather_daily`), adds the USGS lake-gauge level
history from 2000, and finds cold fronts in the weather (`fronts`). A front day is a day whose mean wind is from the
north-west round to the north-east, with the dewpoint down 6 F or more or the air down 4 F or more on the day before,
and pressure up 3 hPa or more by that day or the next. About 16 a year, none in summer. Fronts are inferred, never
reported; the app shows how many of the fronts named in reports they match, and the chance rate.

Each tournament gets `front_phase` (ahead of a front, front day, 1, 2, 3 or 4 to 6 days after, or a week or more;
inferred), `runup_air_vs_normal_f` (the week before against the 2000-on normal for those dates; calculated),
`runup_fronts` and `runup_windy_days`. The study tests front cycle and week before like every other condition.

The Game Plan adds "What the date usually looks like" (the date and a week either side in every year: air, wind,
wind direction, sky, rain, the front cycle on that date, lake level, releases, lake surface temperature) and "The week
before, and the front cycle" (the record, then the forecast, against normal; the date's place in the front cycle once
the forecast reaches it; and past October-to-April tournaments grouped by front cycle). The Conditions tab adds a
Fronts section. Each tournament's sheet adds "Day by day": hourly air, wind, gusts, direction, cloud and rain from
5 am to 6 pm, with the reports' own words about when fish bit. API: `/api/fronts`, `/api/replay?id=`.

`python -m okee watertemp` reads lake surface temperature from Landsat 8 and 9 thermal images (Microsoft Planetary
Computer, free, no account) for the same nine open-lake squares as the clarity readings, clear-water pixels only, since
2013. It is checked against the two USGS outlet gauges that measured water temperature from late 2020 to late 2024. On 152
days with both, Landsat was typically within 2.3 F of them (70% of days within 3 F), about as close as the existing
estimate from air temperature, so it is shown as its own "lake surface" figure and does not replace that estimate.
Each tournament gets `sat_water_temp_f` (estimated) from an image in the eight days up to its first day.

The South Florida Water Management District's data service refused automated requests ("Web Page Blocked"), so its
lake stations are not read.

The daily refresh brings all of this up to date. The web copy carries the daily summaries in full but hourly weather
only for tournament days, to keep it small.

## Depth now, areas by lake level, big bass, sun and moon, bite-time tests, and grass changes

- **Past spots at this lake level** (Game Plan): every depth a tournament report states ("about 3 ft", "2 to 5 ft") with the
  USGS lake gauge that day, moved to the level entered (or the latest gauge reading): depth then + (level now - level then).
  Calculated; a reported depth is often rounded and bottoms change. Distances ("5 ft off the bank") are not read as depths.
- **Areas by lake level**: each named area counted once per tournament, split under 13 ft / 13 to 14.5 / 14.5 and up.
  An area "leans" toward this level when its share here is 1.5 times its share overall, with at least three tournaments.
- **What it takes for big bass**: the heaviest fish of each tournament on file; by month, by division, and how often a
  fish of 6 to 10 lb would have taken the big-bass award (the month before to the month after the date, all years).
- **Sun and moon** (`okee/solunar.py`): sunrise, sunset, moonrise, moonset and solunar periods, calculated for the middle of
  the lake. Under Conditions → Time of day, the reported bite clock times are tested against each tournament's solunar
  periods versus another tournament's (shuffled 2,000 times). With 22 times from 19 tournaments: no more than chance.
- **Wind and cloud at the moment the bite changed**: the change from an hour before to an hour after each reported time,
  against random hours of the same days. No more than chance for wind or cloud with 21 times; too few "bite ended" times.
- **Green cover from satellite** (`okee/grass.py`, `python -m okee grass`): for each mapped area and ramp, the lake part
  of a 2.6 km square, read in Sentinel-2 images (monthly since 2017, and the latest with the daily refresh) for the share
  with NDVI above 0.3: grass, pads and floating mats. A change of 15 points against the image a few weeks before, or
  against the same time of year, is flagged. The image cannot say why (spraying, storm, cold, high water, mats blowing in).
  Estimated; 10 m pixels.

## Spawn, color, inflows, back-seat weights, mats and launch runs

- **The spawn** (`okee/backseat.py`): tournaments whose reports mention prespawn, spawning or beds, or postspawn, by month,
  with the water temperature and techniques at each stage. "No beds" and similar are not counted.
- **Color by water and sky**: color families (dark, natural, white and shad, bluegill, shiner and gold, bright) by satellite
  clarity and by sky, each tested against chance. In these records: dark colors in nearly every tournament, clear or
  muddy; no family follows clarity or sky beyond chance.
- **Water flowing in**: USGS daily flow at Fisheating Creek, Harney Pond Canal (S-71), Indian Prairie Canal (S-72) and
  Taylor Creek, shown with the outlets and tagged on each tournament (`inflow_cfs`, measured) for the conditions study.
  The Kissimmee River has no active USGS gauge at its mouth.
- **What the back seat weighed**: co-angler weights at 1st, 3rd and 5th per day, average fish and fish per day, by month.
  Results list only top finishers.
- **Where floating plants may pile up**: mapped areas on the shore the chosen wind blows onto, with their latest green
  cover from satellite (images over 30 days old left out). Inferred.
- **Where boats went from each launch**: areas named in reports by launch ramp, with straight-line miles where both points
  are mapped (the Okeechobee and Lakeport ramps are not named on OpenStreetMap, so the town point is used).

## What holds up, and the on-the-water page

- **What holds up** (Conditions tab, `okee/holdup.py`): every chance test in the app in one list (baits with conditions,
  winning weights, wind sides, color, solunar, bite changes), corrected for how many there are (Benjamini-Hochberg, one
  false find in ten allowed). Candidates under 0.10 are re-tested with 20,000 shuffles so the correction can be met.
  On Dec 15, 2026: 197 tests, 15 under 0.05 where luck gives about 10, none survives the correction; the closest are
  bladed jig with lake level and worm with algae (corrected 0.108).
- **On the water** (`python -m okee offline` also writes `offline/<date>-<name>-on-the-water.html`): sunrise, solunar
  periods, the wind by the hour (saved, and "Update the wind" fetches Open-Meteo from the phone), the back-seat rods, and
  buttons to log each bite (kept, short, lost, missed). The log lives in the phone browser's storage; "Copy the day"
  gives text to paste under My Log → "Paste a day's log", which makes a debrief (bites and keepers per bait, best hour,
  the timeline as notes). The page must be opened in a real browser (Chrome on Android opens a downloaded file; on an
  iPhone the Files preview does not run the page's buttons).

## My seven rods and tournament lineups (added 2026-12-16)

- **My seven rods** (Tackle tab): seven slots for the rods you carry. Each takes a nickname, length, power, action, reel,
  gear ratio, line type and pound test, the techniques the rod is set up for, and notes. Everything is optional.
- **My seven setups** (button on each tournament under Upcoming): what is tied on each rod for that tournament: technique,
  bait, color, weight and notes. "Fill empty rods from the game plan" puts the plan's top picks on the rods you have not
  filled, matching a pick to a rod marked for that technique where it can. Filled picks are outlined as suggestions until
  you change or save them. Unsaved edits are kept while you move between tabs.
- A saved lineup is printed on the tournament's phone page ("Your seven setups") and becomes the rod list on the
  on-the-water page. Save the phone page again after changing the lineup.
- In a debrief, "Start from my lineup" adds the lineup's baits as marked rows. A marked row you do not touch is left out
  when you save, so a rod you never picked up is never recorded as fished.
- Rods and lineups are your own choices. They are never evidence and never change a ranking.
