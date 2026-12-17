"""The weather around every tournament, from an hourly record for a point on the lake going back to 2000.

From that one record come four things:
  - cold fronts, found from the weather itself (dewpoint or air temperature drops, pressure jumps, wind turns north),
    so each tournament can be placed in the front cycle: ahead of a front, front day, 1, 2 or 3 days after, and so on;
  - what a date usually looks like: the same two weeks of the calendar in every past year;
  - the week before each tournament against normal for the time of year;
  - an hour-by-hour replay of each tournament day.
The weather is a model (Open-Meteo archive reanalysis), not a station, and is labelled that way. Fronts are inferred
from it, never reported. The lake level history comes from the USGS lake gauge (measured)."""
import json
import math
import statistics as st
import urllib.parse
from datetime import date, timedelta

from . import db, enrich, units

ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
FORECAST = "https://api.open-meteo.com/v1/forecast"
START = date(2000, 1, 1)
LAG_DAYS = 6                       # the archive runs about five days behind
HOURLY = ("temperature_2m", "dew_point_2m", "wind_speed_10m", "wind_direction_10m", "wind_gusts_10m", "pressure_msl", "cloud_cover", "precipitation")
COLS = ("temp_f", "dew_f", "wind_mph", "wind_dir", "gust_mph", "pressure_hpa", "cloud_pct", "precip_in")
FISH = enrich.FISHING_HOURS
WEATHER_BASIS = ("Open-Meteo archive reanalysis for a point on the lake (26.95, -80.8): a weather model, not a station. "
                 "Wind reads lower than on the water.")
# A front day: the wind's daily mean comes from the north-west round to the north-east, and against the day before
# the dewpoint falls 6 F or more or the air 4 F or more, with pressure up at least 3 hPa by that day or the next.
FRONT_RULE = dict(dew_drop=6.0, temp_drop=4.0, pressure_rise=3.0, west=280, east=60)
FRONT_METHOD = ("Inferred from the modelled weather: a day whose mean wind is from the north-west round to the north-east, "
                "with the dewpoint down 6 F or more or the air down 4 F or more on the day before, and pressure up 3 hPa or more "
                "by that day or the next. Not a reported front.")
FRONT_SEASON = ("10", "11", "12", "01", "02", "03", "04")
PHASES = [("ahead", "Ahead of a front (1 to 2 days)"), ("front", "Front day"), ("after1", "1 day after a front"),
          ("after2", "2 days after"), ("after3", "3 days after"), ("after4", "4 to 6 days after"), ("settled", "A week or more since a front")]
PHASE_LABEL = dict(PHASES)
SCHEMA = """
CREATE TABLE IF NOT EXISTS weather_hourly (
  time TEXT PRIMARY KEY, temp_f REAL, dew_f REAL, wind_mph REAL, wind_dir REAL, gust_mph REAL, pressure_hpa REAL,
  cloud_pct REAL, precip_in REAL, retrieved_date TEXT);
CREATE TABLE IF NOT EXISTS weather_daily (
  date TEXT PRIMARY KEY, t_mean REAL, t_min REAL, t_max REAL, dew REAL, p_mean REAL, dir REAL, wind_day REAL, dir_day REAL,
  dir_steady REAL, cloud_day REAL, rain_day REAL, gust_max REAL);
CREATE TABLE IF NOT EXISTS fronts (
  date TEXT PRIMARY KEY, dew_drop_f REAL, temp_drop_f REAL, pressure_rise_hpa REAL, wind_dir REAL);
"""
_daily_cache = {}


def _url(base, **q):
    return base + "?" + urllib.parse.urlencode(q, safe=",")


def _params(start, end):
    return dict(latitude=enrich.LAKE_POINT[0], longitude=enrich.LAKE_POINT[1], timezone=enrich.TIMEZONE, start_date=start.isoformat(),
                end_date=end.isoformat(), temperature_unit="fahrenheit", wind_speed_unit="mph", precipitation_unit="inch", hourly=",".join(HOURLY))


def refresh_weather(con, fetcher=enrich.fetch, today=None, years=5, first=START):
    """Fill the hourly record from 2000 (or from the last stored hour) to about a week ago. Returns hours added."""
    today = today or date.today()
    con.executescript(SCHEMA)
    last = con.execute("SELECT max(time) FROM weather_hourly").fetchone()[0]
    start = date.fromisoformat(last[:10]) + timedelta(days=1) if last else first
    end = today - timedelta(days=LAG_DAYS)
    added = 0
    while start <= end:
        stop = min(end, date(start.year + years, 1, 1) - timedelta(days=1))
        h = json.loads(fetcher(_url(ARCHIVE, **_params(start, stop))))["hourly"]
        rows = [(t, *[h[k][i] for k in ("temperature_2m", "dew_point_2m", "wind_speed_10m", "wind_direction_10m", "wind_gusts_10m",
                                         "pressure_msl", "cloud_cover", "precipitation")], today.isoformat())
                for i, t in enumerate(h["time"]) if h["temperature_2m"][i] is not None]
        con.executemany("INSERT OR REPLACE INTO weather_hourly(time, temp_f, dew_f, wind_mph, wind_dir, gust_mph, pressure_hpa, cloud_pct,"
                        " precip_in, retrieved_date) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        con.commit()
        added += len(rows)
        start = stop + timedelta(days=1)
    if added or not con.execute("SELECT 1 FROM weather_daily LIMIT 1").fetchone():
        rebuild_daily(con)
        refresh_fronts(con)
    return added


DAILY = ("t_mean", "t_min", "t_max", "dew", "p_mean", "dir", "wind_day", "dir_day", "dir_steady", "cloud_day", "rain_day", "gust_max")


def rebuild_daily(con):
    """Daily summaries of the whole hourly record, kept as their own table (small enough to ship with the web copy)."""
    con.executescript(SCHEMA)
    days = summarize_hours(db.rows(con, "SELECT * FROM weather_hourly ORDER BY time"))
    con.execute("DELETE FROM weather_daily")
    con.executemany(f"INSERT INTO weather_daily(date, {', '.join(DAILY)}) VALUES (?{', ?' * len(DAILY)})",
                    [(d, *[None if x[k] is None else round(x[k], 3) for k in DAILY]) for d, x in sorted(days.items())])
    con.commit()
    _daily_cache.clear()
    return len(days)


def refresh_lake_history(con, fetcher=enrich.fetch, today=None):
    """Daily lake level from the USGS lake gauge back to 2000, for the 'usual for the date' figures. Measured."""
    today = today or date.today()
    have = con.execute("SELECT count(*) FROM lake_levels WHERE basis='measured' AND date<?", ((today - timedelta(days=60)).isoformat(),)).fetchone()[0]
    if have > 3000:
        return 0
    site, param, datum, label = enrich.LEVEL_GAUGES[0]
    vals, url = enrich.usgs_daily(site, param, START, today, fetcher)
    n = 0
    for d, v in vals.items():
        n += con.execute("INSERT OR IGNORE INTO lake_levels(date, elevation_ft, datum, basis, source_url, source_status, retrieved_date, row_hash)"
                         " VALUES (?,?,?,?,?,?,?,?)", (d, v, datum, "measured", url, label + ", daily mean", today.isoformat(), f"usgs|{d}|{label}")).rowcount
    con.commit()
    return n


def _vec(pairs):
    x = sum(s * math.sin(math.radians(d)) for s, d in pairs)
    y = sum(s * math.cos(math.radians(d)) for s, d in pairs)
    return math.degrees(math.atan2(x, y)) % 360, math.hypot(x, y) / max(1e-9, sum(s for s, _ in pairs))


def summarize_hours(hours):
    """Daily figures from hourly rows (dicts with the COLS keys and 'time'). Fishing-hours figures use 7:00 to 16:59."""
    days = {}
    for h in hours:
        days.setdefault(h["time"][:10], []).append(h)
    out = {}
    for d, hs in days.items():
        if len(hs) < 20:
            continue
        fish = [h for h in hs if FISH[0] <= int(h["time"][11:13]) <= FISH[1]]
        m = lambda k, xs=hs: sum(h[k] for h in xs) / len(xs)
        ddir, steady = _vec([(h["wind_mph"], h["wind_dir"]) for h in hs])
        fdir, fsteady = _vec([(h["wind_mph"], h["wind_dir"]) for h in fish]) if fish else (None, 0)
        out[d] = {"date": d, "t_mean": m("temp_f"), "t_min": min(h["temp_f"] for h in hs), "t_max": max(h["temp_f"] for h in hs),
                  "dew": m("dew_f"), "p_mean": m("pressure_hpa"), "dir": ddir,
                  "wind_day": m("wind_mph", fish) if fish else None, "dir_day": fdir, "dir_steady": fsteady,
                  "cloud_day": m("cloud_pct", fish) if fish else None, "rain_day": sum(h["precip_in"] or 0 for h in fish),
                  "gust_max": max((h["gust_mph"] or 0) for h in fish) if fish else None}
    return out


def daily(con):
    """Every day in the stored record, summarized. Cached until the record grows."""
    con.executescript(SCHEMA)
    key = tuple(con.execute("SELECT count(*), max(date) FROM weather_daily").fetchone())
    if key not in _daily_cache:
        _daily_cache.clear()
        _daily_cache[key] = {r["date"]: dict(r) for r in db.rows(con, "SELECT * FROM weather_daily ORDER BY date")}
    return _daily_cache[key]


def find_fronts(days):
    """Front days in a run of daily summaries (dict by ISO date). A front on two days running counts once, on the first."""
    ds = sorted(days)
    out = []
    R = FRONT_RULE
    for k in range(1, len(ds)):
        a, b = days[ds[k - 1]], days[ds[k]]
        if (date.fromisoformat(ds[k]) - date.fromisoformat(ds[k - 1])).days != 1:
            continue
        c = days.get((date.fromisoformat(ds[k]) + timedelta(days=1)).isoformat())
        north = b["dir"] >= R["west"] or b["dir"] <= R["east"]
        rise = max(b["p_mean"], c["p_mean"] if c else b["p_mean"]) - a["p_mean"]
        dew, temp = b["dew"] - a["dew"], b["t_mean"] - a["t_mean"]
        if north and (dew <= -R["dew_drop"] or temp <= -R["temp_drop"]) and rise >= R["pressure_rise"]:
            if out and (date.fromisoformat(ds[k]) - date.fromisoformat(out[-1]["date"])).days <= 1:
                continue
            out.append({"date": ds[k], "dew_drop_f": round(-dew, 1), "temp_drop_f": round(-temp, 1), "pressure_rise_hpa": round(rise, 1),
                        "wind_dir": round(b["dir"])})
    return out


def refresh_fronts(con):
    con.executescript(SCHEMA)
    fr = find_fronts(daily(con))
    con.execute("DELETE FROM fronts")
    con.executemany("INSERT INTO fronts(date, dew_drop_f, temp_drop_f, pressure_rise_hpa, wind_dir) VALUES (?,?,?,?,?)",
                    [(f["date"], f["dew_drop_f"], f["temp_drop_f"], f["pressure_rise_hpa"], f["wind_dir"]) for f in fr])
    con.commit()
    return len(fr)


def front_dates(con):
    con.executescript(SCHEMA)
    return {date.fromisoformat(r[0]) for r in con.execute("SELECT date FROM fronts")}


def phase(day, fronts, known_until=None):
    """Where a day sits in the front cycle. fronts: a set of dates. known_until: the last date the weather is known for;
    'ahead' needs the two days after the day to be known. Returns (key, days since the last front or None)."""
    if day in fronts:
        return "front", 0
    known_until = known_until or day + timedelta(days=2)
    if any(day + timedelta(days=k) in fronts for k in (1, 2) if day + timedelta(days=k) <= known_until):
        return "ahead", None
    for k in range(1, 7):
        if day - timedelta(days=k) in fronts:
            return ("after1", "after2", "after3", "after4", "after4", "after4")[k - 1], k
    return "settled", None


def normals(days):
    """Normal daily mean air temperature for each day of the year: the median over all years of the 15 days centred on it."""
    by = {}
    for d, x in days.items():
        doy = min(date.fromisoformat(d).timetuple().tm_yday, 365)
        by.setdefault(doy, []).append(x["t_mean"])
    out = {}
    for doy in range(1, 366):
        vals = [v for k in range(-7, 8) for v in by.get((doy - 1 + k) % 365 + 1, [])]
        out[doy] = st.median(vals) if vals else None
    return out


def _normal(norm, d):
    return norm.get(min(d.timetuple().tm_yday, 365))


def runup_of(days, norm, fronts, s):
    """The seven days before a first day: air against normal, fronts, windy days. None when the record does not cover them."""
    week = [s - timedelta(days=k) for k in range(7, 0, -1)]
    xs = [days.get(d.isoformat()) for d in week]
    if any(x is None for x in xs):
        return None
    anom = st.fmean(x["t_mean"] - _normal(norm, d) for x, d in zip(xs, week))
    first3 = st.fmean(x["t_mean"] for x in xs[:3])
    last3 = st.fmean(x["t_mean"] for x in xs[-3:])
    return {"air_vs_normal_f": round(anom, 1), "trend_f": round(last3 - first3, 1),
            "fronts": sum(1 for d in week if d in fronts), "windy_days": sum(1 for x in xs if (x["wind_day"] or 0) >= 15),
            "label": "Warmer than normal" if anom >= 3 else "Colder than normal" if anom <= -3 else "About normal",
            "days": [{"date": d.isoformat(), "t_mean": round(x["t_mean"], 1), "normal": round(_normal(norm, d), 1),
                      "front": d in fronts, "wind_day": None if x["wind_day"] is None else round(x["wind_day"])} for x, d in zip(xs, week)]}


def enrich_events(con, today=None):
    """Per tournament: front phase on the first day (inferred) and the week before against normal (calculated from the model)."""
    today = today or date.today()
    days = daily(con)
    if not days:
        return {"events": 0}
    norm, fronts = normals(days), front_dates(con)
    last = date.fromisoformat(max(days))
    n = 0
    for eid, s, e in enrich.dated_events(con):
        if s > last - timedelta(days=2) or s < START + timedelta(days=8):
            continue
        key, since = phase(s, fronts, last)
        enrich.put(con, eid, "front_phase", "inferred", value=since, text=key, unit="days since front", method=FRONT_METHOD, url=ARCHIVE)
        during = [d.isoformat() for d in units.daterange(s, e) if d in fronts and d != s]
        if during:
            enrich.put(con, eid, "front_during", "inferred", text=", ".join(during), method=FRONT_METHOD + " A front on a later tournament day.", url=ARCHIVE)
        r = runup_of(days, norm, fronts, s)
        if r:
            enrich.put(con, eid, "runup_air_vs_normal_f", "calculated", value=r["air_vs_normal_f"], text=r["label"], unit="F",
                       method="Mean modelled air temperature of the seven days before the first day, minus the 2000-on median for those dates. " + WEATHER_BASIS, url=ARCHIVE)
            enrich.put(con, eid, "runup_fronts", "inferred", value=r["fronts"], unit="fronts in the week before", method=FRONT_METHOD, url=ARCHIVE)
            enrich.put(con, eid, "runup_windy_days", "calculated", value=r["windy_days"], unit="days of 15 mph or more (fishing hours)",
                       method=WEATHER_BASIS, url=ARCHIVE)
        n += 1
    con.commit()
    return {"events": n}


# ---------------------------------------------------------------- what a date usually looks like

def _pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    i = (len(xs) - 1) * q
    lo = int(i)
    return xs[lo] + (xs[min(lo + 1, len(xs) - 1)] - xs[lo]) * (i - lo)


def climatology(con, day, half=7):
    """The same stretch of the calendar (the date, a week either side) in every year on record."""
    days = daily(con)
    if not days:
        return None
    fronts = front_dates(con)
    last = date.fromisoformat(max(days))
    years = sorted({int(d[:4]) for d in days})
    window, on_day = [], []
    for y in years:
        try:
            c = day.replace(year=y)
        except ValueError:
            c = day.replace(year=y, day=28)
        for k in range(-half, half + 1):
            x = days.get((c + timedelta(days=k)).isoformat())
            if x:
                window.append(x)
        if c + timedelta(days=2) <= last and c.isoformat() in days:
            on_day.append(phase(c, fronts, last)[0])
    if not window:
        return None
    hi, lo = [x["t_max"] for x in window], [x["t_min"] for x in window]
    wind = [x["wind_day"] for x in window if x["wind_day"] is not None]
    quarter = {}
    for x in window:
        if x["dir_day"] is not None and x["dir_steady"] >= 0.3:
            q = ["From the north", "From the east", "From the south", "From the west"][int(((x["dir_day"] + 45) % 360) // 90)]
            quarter[q] = quarter.get(q, 0) + 1
    steady = sum(quarter.values())
    sky = {}
    for x in window:
        if x["cloud_day"] is not None:
            k = enrich.sky_name(x["cloud_day"])
            sky[k] = sky.get(k, 0) + 1
    ph = {}
    for k in on_day:
        ph[k] = ph.get(k, 0) + 1
    near = sum(ph.get(k, 0) for k in ("front", "after1", "after2", "after3"))
    out = {"date": day.isoformat(), "window": f"{_md(day - timedelta(days=half))} to {_md(day + timedelta(days=half))}",
           "years": f"{years[0]} to {years[-1]}", "year_count": len(years), "days": len(window),
           "air_high_f": {"median": round(st.median(hi)), "low10": round(_pct(hi, 0.1)), "high90": round(_pct(hi, 0.9))},
           "air_low_f": {"median": round(st.median(lo)), "low10": round(_pct(lo, 0.1)), "high90": round(_pct(lo, 0.9))},
           "wind_mph": {"median": round(st.median(wind)), "share_15": round(sum(1 for w in wind if w >= 15) / len(wind), 2),
                        "share_under_8": round(sum(1 for w in wind if w < 8) / len(wind), 2)},
           "wind_from": [{"label": k, "share": round(v / steady, 2)} for k, v in sorted(quarter.items(), key=lambda kv: -kv[1])] if steady else [],
           "wind_shifting_share": round(1 - steady / len(window), 2),
           "sky": [{"label": k, "share": round(sky.get(k, 0) / max(1, sum(sky.values())), 2)} for k in ("Sunny", "Partly cloudy", "Cloudy")],
           "rain_share": round(sum(1 for x in window if x["rain_day"] >= 0.05) / len(window), 2),
           "front_years": len(on_day), "front_phase": [{"key": k, "label": PHASE_LABEL[k], "years": ph.get(k, 0)} for k, _ in PHASES],
           "front_within_3_days_share": round(near / len(on_day), 2) if on_day else None,
           "basis": WEATHER_BASIS + " Fronts are inferred from that weather. 'Fishing hours' are 7 am to 5 pm."}
    out["lake"] = _lake_usual(con, day, half)
    out["releases"] = _release_usual(con, day, half)
    return out


def _md(d):
    return f"{d.strftime('%b')} {d.day}"


def _lake_usual(con, day, half):
    rows = db.rows(con, "SELECT date, elevation_ft FROM lake_levels WHERE basis='measured' AND elevation_ft IS NOT NULL")
    by = {}
    for r in rows:
        d = units.parse_date(r["date"])
        if not d:
            continue
        try:
            c = day.replace(year=d.year)
        except ValueError:
            c = day.replace(year=d.year, day=28)
        if abs((d - c).days) <= half:
            by.setdefault(d.year, []).append(r["elevation_ft"])
    if len(by) < 3:
        return None
    per = {y: st.fmean(v) for y, v in by.items()}
    vals = list(per.values())
    latest = con.execute("SELECT date, elevation_ft FROM lake_levels WHERE basis='measured' ORDER BY date DESC LIMIT 1").fetchone()
    return {"years": len(per), "median_ft": round(st.median(vals), 2), "low_ft": round(min(vals), 2), "high_ft": round(max(vals), 2),
            "latest": {"date": latest[0], "ft": round(latest[1], 2)} if latest else None,
            "latest_rank_pct": round(100 * sum(1 for v in vals if v < latest[1]) / len(vals)) if latest else None,
            "basis": "USGS lake gauge 02276400, daily mean, NGVD29. Measured."}


def _release_usual(con, day, half):
    from . import edge
    outs = [s for s, _, way in edge.FLOW_SITES if way == "out"]
    rows = db.rows(con, f"SELECT date, site, cfs FROM flows WHERE site IN ({','.join('?' * len(outs))})", outs)
    by = {}
    for r in rows:
        d = units.parse_date(r["date"])
        try:
            c = day.replace(year=d.year)
        except ValueError:
            c = day.replace(year=d.year, day=28)
        if abs((d - c).days) <= half and r["cfs"] is not None:
            by.setdefault((d.year, r["date"]), 0.0)
            by[(d.year, r["date"])] += max(0.0, r["cfs"])
    per = {}
    for (y, _), v in by.items():
        per.setdefault(y, []).append(v)
    if len(per) < 3:
        return None
    vals = [st.fmean(v) for v in per.values()]
    return {"years": len(per), "median_cfs": round(st.median(vals)), "low_cfs": round(min(vals)), "high_cfs": round(max(vals)),
            "basis": "USGS daily mean flow at the outlet structures, summed; water moving back in counts as none. Measured."}


# ---------------------------------------------------------------- the week before an upcoming date

_fc_cache = {}


def forecast_days(fetcher=enrich.fetch):
    """Daily summaries for the last ten days and the next sixteen, from the Open-Meteo forecast service. Kept for an hour."""
    from datetime import datetime
    key = (datetime.now().strftime("%Y-%m-%d %H"), id(fetcher) if fetcher is not enrich.fetch else 0)
    if key not in _fc_cache:
        _fc_cache.clear()
        _fc_cache[key] = _forecast_days(fetcher)
    return _fc_cache[key]


def _forecast_days(fetcher):
    q = dict(latitude=enrich.LAKE_POINT[0], longitude=enrich.LAKE_POINT[1], timezone=enrich.TIMEZONE, past_days=10, forecast_days=16,
             temperature_unit="fahrenheit", wind_speed_unit="mph", precipitation_unit="inch", hourly=",".join(HOURLY))
    h = json.loads(fetcher(_url(FORECAST, **q)))["hourly"]
    keys = dict(zip(HOURLY, COLS))
    hours = [dict({"time": t}, **{keys[k]: h[k][i] for k in HOURLY}) for i, t in enumerate(h["time"]) if h["temperature_2m"][i] is not None]
    for x in hours:
        for c in COLS:
            x[c] = 0.0 if x[c] is None else x[c]
    return summarize_hours(hours)


def runup(con, day, today=None, fetcher=enrich.fetch):
    """The week before a target date as far as it is known: the record, then the forecast. Also its front phase when the
    forecast reaches it, and past tournaments of the same season grouped by how their week before compared with normal."""
    today = today or date.today()
    if not daily(con):
        return None
    days = dict(daily(con))
    fc_err = None
    if day > today - timedelta(days=LAG_DAYS + 7):
        try:
            for k, v in forecast_days(fetcher).items():
                if k not in days or date.fromisoformat(k) > today - timedelta(days=LAG_DAYS):
                    days[k] = dict(v, forecast=date.fromisoformat(k) >= today)
        except Exception as err:                       # offline, or the web copy, which cannot reach the forecast
            fc_err = str(err) or type(err).__name__
    if not days:
        return None
    norm = normals(daily(con)) if daily(con) else None
    fronts = front_dates(con) | {date.fromisoformat(f["date"]) for f in find_fronts({k: v for k, v in days.items() if k >= (today - timedelta(days=12)).isoformat()})}
    known = date.fromisoformat(max(days))
    out = {"date": day.isoformat(), "known_until": known.isoformat(), "forecast_error": fc_err}
    week = [day - timedelta(days=k) for k in range(7, 0, -1)]
    shown = [d for d in week if d.isoformat() in days]
    out["days"] = [{"date": d.isoformat(), "t_mean": round(days[d.isoformat()]["t_mean"], 1), "normal": round(_normal(norm, d), 1),
                    "front": d in fronts, "forecast": bool(days[d.isoformat()].get("forecast")),
                    "wind_day": None if days[d.isoformat()]["wind_day"] is None else round(days[d.isoformat()]["wind_day"])} for d in shown]
    out["complete"] = len(shown) == 7
    if out["complete"]:
        anom = st.fmean(x["t_mean"] - x["normal"] for x in out["days"])
        out["air_vs_normal_f"] = round(anom, 1)
        out["label"] = "Warmer than normal" if anom >= 3 else "Colder than normal" if anom <= -3 else "About normal"
        out["fronts"] = sum(1 for x in out["days"] if x["front"])
    out["phase"] = None
    if day <= known - timedelta(days=0) and day.isoformat() in days:
        key, since = phase(day, fronts, known)
        out["phase"] = {"key": key, "label": PHASE_LABEL[key], "certain_ahead": day + timedelta(days=2) <= known,
                        "from_forecast": day >= today}
    out["basis"] = (WEATHER_BASIS + " Days from " + today.isoformat() + " on are a forecast. Normal is the 2000-on median for each date. "
                    "Fronts are inferred from the weather, the forecast ones included.")
    return out


# ---------------------------------------------------------------- past tournaments by front phase and week before

def _index(events):
    """Each one-day winning weight as a share of the median for its season and format (team or individual)."""
    groups = {}
    for e in events:
        if e["winning_weight_lb"] and e["days"] == 1 and e["format_class"] in ("team", "individual"):
            groups.setdefault((e["season"], e["format_class"]), []).append(e)
    out = {}
    for g in groups.values():
        if len(g) < 5:
            continue
        m = st.median(e["winning_weight_lb"] for e in g)
        for e in g:
            out[e["event_id"]] = e["winning_weight_lb"] / m
    return out


def report(con):
    """Past tournaments in front season (October to April) grouped by front phase and by the week before."""
    from . import analysis
    events = [e for e in analysis.load_events(con) if e["evidence_class"] == "tournament" and e["start_date"]
              and e["month"] in FRONT_SEASON and e["occurrence_status"] not in ("canceled", "postponed", "scheduled")]
    idx = _index(events)
    groups = [("Ahead of a front or front day", ("ahead", "front")), ("1 to 2 days after a front", ("after1", "after2")),
              ("3 to 6 days after a front", ("after3", "after4")), ("A week or more since a front", ("settled",))]
    def summarize(sel):
        ids = [e for e in sel]
        wi = [idx[e["event_id"]] for e in ids if e["event_id"] in idx]
        be = [e for e in ids if e["baits"]]
        tech = {}
        for e in be:
            for g in {g for b in e["baits"] for g in b["technique_groups"]}:
                tech[g] = tech.get(g, 0) + 1
        return {"tournaments": len(ids), "with_weight": len(wi), "weight_vs_usual_pct": round(100 * (st.median(wi) - 1)) if len(wi) >= 3 else None,
                "with_baits": len(be), "techniques": [{"technique": k, "tournaments": v, "share": round(v / len(be), 2)}
                                                      for k, v in sorted(tech.items(), key=lambda kv: -kv[1])[:6]] if be else []}
    by_phase = []
    for label, keys in groups:
        sel = [e for e in events if (e["obs"].get("front_phase") or {}).get("value_text") in keys]
        by_phase.append(dict(summarize(sel), label=label, keys=list(keys)))
    by_week = []
    for label in ("Colder than normal", "About normal", "Warmer than normal"):
        sel = [e for e in events if (e["obs"].get("runup_air_vs_normal_f") or {}).get("value_text") == label]
        by_week.append(dict(summarize(sel), label=label))
    rep = [e for e in events if any(t in ("cold_front", "post_front") for t in e["front_reported"])]
    fr = front_dates(con)
    def near(e):
        s = units.parse_date(e["start_date"])
        en = units.parse_date(e["end_date"]) or s
        return any(s - timedelta(days=k) in fr for k in range(0, 5)) or any(d in fr for d in units.daterange(s, en))
    known = [e for e in rep if e["obs"].get("front_phase")]
    base = [e for e in events if e["obs"].get("front_phase")]
    return {"by_phase": by_phase, "by_week": by_week, "tournaments": sum(1 for e in events if e["obs"].get("front_phase")),
            "check": {"reported": len(known), "found": sum(1 for e in known if near(e)),
                      "any_tournament": round(sum(1 for e in base if near(e)) / len(base), 2) if base else None},
            "fronts_per_year": _fronts_per_month(con),
            "method": FRONT_METHOD, "basis": "Weights are one-day winning weights against the median for the same season and format. "
                      "Front phase is for the first day. Groups are small: this is what went together, not a cause."}


def _fronts_per_month(con):
    rows = con.execute("SELECT substr(date,6,2), count(*), count(DISTINCT substr(date,1,4)) FROM fronts GROUP BY 1").fetchall()
    yrs = con.execute("SELECT count(DISTINCT substr(time,1,4)) FROM weather_hourly").fetchone()[0] or 1
    return [{"month": int(m), "per_year": round(n / yrs, 1)} for m, n, _ in rows]


# ---------------------------------------------------------------- a tournament day by day

def replay(con, event_id):
    """Hour by hour, 5 am to 6 pm, for each day of a past tournament, with the reports' own words about timing."""
    from . import timing
    ev = db.rows(con, "SELECT event_id, tournament, start_date, end_date FROM events WHERE event_id=?", (event_id,))
    if not ev or not ev[0]["start_date"]:
        return None
    e = ev[0]
    s = units.parse_date(e["start_date"])
    en = units.parse_date(e["end_date"]) or s
    fronts = front_dates(con)
    days = []
    for d in units.daterange(s, en):
        hs = db.rows(con, "SELECT * FROM weather_hourly WHERE time >= ? AND time <= ? ORDER BY time", (f"{d}T05:00", f"{d}T18:00"))
        if not hs:
            continue
        key, since = phase(d, fronts)
        days.append({"date": d.isoformat(), "phase": PHASE_LABEL[key],
                     "hours": [{"hour": int(h["time"][11:13]), "temp_f": round(h["temp_f"]), "wind_mph": round(h["wind_mph"]),
                                "gust_mph": None if h["gust_mph"] is None else round(h["gust_mph"]), "wind_from": enrich.compass(h["wind_dir"]),
                                "wind_dir": round(h["wind_dir"]), "pressure_hpa": round(h["pressure_hpa"], 1), "cloud_pct": round(h["cloud_pct"]),
                                "rain_in": round(h["precip_in"] or 0, 2)} for h in hs]})
    before = sorted((f for f in fronts if s - timedelta(days=10) <= f <= en), reverse=True)
    words = [m for m in timing.mentions(con) if m["event_id"] == event_id]
    return {"event_id": event_id, "tournament": e["tournament"], "days": days,
            "fronts": [f.isoformat() for f in before],
            "timing": [{"how": m["how"], "words": m["words"], "windows": m["windows"], "big_fish": m["big_fish"]} for m in words],
            "sun_moon": [_sun_moon(x["date"]) for x in days],
            "basis": WEATHER_BASIS + " Fronts are inferred from that weather."}


def _sun_moon(d):
    from . import solunar
    try:
        return solunar.for_day(date.fromisoformat(d))
    except Exception:
        return None


def bite_changes(con, shuffles=2000, seed=5):
    """Did the bite turning on or dying line up with the wind laying down or coming up, or clouds moving in or out?

    For each reported clock time (a fish or the bite starting: 'on'; the bite over by a time: 'off') the change in wind and
    cloud from an hour before to an hour after is compared with the same change at random hours of the same days
    (7 am to 3 pm). Wind and cloud are modelled hourly values (Open-Meteo archive), not on-the-water readings."""
    import random
    import re
    from . import solunar, timing
    hrs = {}
    for r in con.execute("SELECT time, wind_mph, cloud_pct FROM weather_hourly"):
        hrs[r[0]] = (r[1], r[2])

    def at(d, h):
        return hrs.get(f"{d}T{int(h):02d}:00")

    def change(d, h):
        a, b = at(d, h - 1), at(d, h + 1)
        if not a or not b or None in a or None in b:
            return None
        return (b[0] - a[0], b[1] - a[1])
    ms = timing.mentions(con)
    pts = [(m["event_id"], m["date"], round(m["hour"]), "on") for m in solunar.bite_times(ms)]
    clock = re.compile(r"before (\d{1,2})(?::(\d\d))?\s*(am|pm)")
    seen = set()
    for m in ms:
        c = clock.search(m["how"] or "") if m["kind"] == "before" else None
        if c and m["date"]:
            h = int(c.group(1)) % 12 + (12 if c.group(3) == "pm" else 0) + int(c.group(2) or 0) / 60
            if (m["event_id"], round(h)) not in seen:
                seen.add((m["event_id"], round(h)))
                pts.append((m["event_id"], m["date"], round(h), "off"))
    rows, done = [], set()
    for eid, d, h, kind in pts:
        if (eid, h, kind) in done:
            continue
        done.add((eid, h, kind))
        ch = change(d, h)
        if ch:
            rows.append({"event_id": eid, "date": d, "hour": h, "kind": kind, "wind_change": round(ch[0], 1), "cloud_change": round(ch[1])})
    rng = random.Random(seed)
    out = {"times": len(rows), "basis": bite_changes.__doc__.split("\n\n")[1].strip()}
    for kind in ("on", "off"):
        sub = [r for r in rows if r["kind"] == kind]
        if len(sub) < 6:
            out[kind] = {"times": len(sub), "verdict": "too few"}
            continue
        res = {"times": len(sub)}
        for var, lab in (("wind_change", "wind"), ("cloud_change", "cloud")):
            real = st.mean(r[var] for r in sub)
            sims = []
            for _ in range(shuffles):
                vals = []
                for r in sub:
                    c = change(r["date"], rng.randint(7, 15))
                    if c:
                        vals.append(c[0] if lab == "wind" else c[1])
                if vals:
                    sims.append(st.mean(vals))
            mu = st.mean(sims)
            p = (sum(1 for s in sims if abs(s - mu) >= abs(real - mu) - 1e-9) + 1) / (len(sims) + 1)
            res[lab] = {"mean_change": round(real, 1), "usual_change": round(mu, 1), "p": round(p, 3),
                        "rose": sum(1 for r in sub if r[var] > (1 if lab == "wind" else 10)),
                        "fell": sum(1 for r in sub if r[var] < (-1 if lab == "wind" else -10))}
            res[lab]["verdict"] = "holds" if p < 0.02 else "hint" if p < 0.10 else "none"
        out[kind] = res
    out["rows"] = rows
    return out
