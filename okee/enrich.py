"""Conditions for event dates, kept apart from what sources reported.

Offline: moon phase (calculated). With online=True: historical weather from the
Open-Meteo archive (a reanalysis model, never a forecast) and USGS gauge readings.
Each value is stored with its basis: measured, modelled, calculated or inferred.
The gauges and the lake point are the ones the user's lake-kit already uses.
"""
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

from . import units
from .db import rows

USER_AGENT = "okeechobee-intel/0.1 (personal research tool)"
LAKE_POINT = (26.95, -80.8)          # a point on the lake, for the weather model only
TIMEZONE = "America/New_York"
FISHING_HOURS = (7, 16)
LEVEL_GAUGES = [("02276400", "62614", "NGVD29", "USGS 02276400 lake elevation"),
                ("264514080550700", "00065", "NGVD29 (Clewiston gauge height; lake-kit found it within 0.04 ft of the lake gauge)",
                 "USGS 264514080550700 gauge height")]
WATER_TEMP_GAUGES = ["02292010", "02276877"]   # S-77 Moore Haven and S-308 Port Mayaca outlets
FRONT_DELTA_F = 8.0                  # change in daily mean air temperature that is labelled a trend


def fetch(url, tries=3, timeout=45):
    last = None
    for a in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
            time.sleep(1.5 * (a + 1))
    raise ConnectionError(f"{url.split('?')[0]}: {last}")


def usgs_daily(site, parameter, start, end, fetcher=fetch):
    url = ("https://waterservices.usgs.gov/nwis/dv/?format=rdb&sites=%s&parameterCd=%s&statCd=00003&startDT=%s&endDT=%s"
           % (site, parameter, start, end))
    out = {}
    for line in fetcher(url).split("\n"):
        if not line.startswith("USGS"):
            continue
        c = line.split("\t")
        try:
            out[c[2]] = float(c[3])
        except (IndexError, ValueError):
            pass
    return out, url.split("&startDT")[0]


def put(con, event_id, variable, basis, value=None, text=None, unit=None, method=None, url=None):
    if value is None and text is None:
        return
    con.execute(
        "INSERT INTO condition_observations(event_id, variable, value, value_text, unit, basis, method, source_url, retrieved_date)"
        " VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(event_id, variable, basis) DO UPDATE SET value=excluded.value,"
        " value_text=excluded.value_text, unit=excluded.unit, method=excluded.method, source_url=excluded.source_url,"
        " retrieved_date=excluded.retrieved_date",
        (event_id, variable, value, text, unit, basis, method, url, date.today().isoformat()))


def dated_events(con):
    out = []
    for e in rows(con, "SELECT event_id, start_date, end_date FROM events WHERE start_date IS NOT NULL ORDER BY start_date"):
        s = units.parse_date(e["start_date"])
        out.append((e["event_id"], s, units.parse_date(e["end_date"]) or s))
    return out


def enrich_moon(con):
    n = 0
    for eid, s, e in dated_events(con):
        days = list(units.daterange(s, e))
        m = units.moon_phase(days[(len(days) - 1) // 2])
        method = "synodic-month formula for the event's middle day; accurate to about half a day"
        put(con, eid, "moon_phase", "calculated", text=m["name"], method=method)
        put(con, eid, "moon_illumination_pct", "calculated", value=m["illumination_pct"], unit="%", method=method)
        n += 1
    con.commit()
    return n


def mean(a):
    a = [x for x in a if x is not None]
    return sum(a) / len(a) if a else None


def enrich_weather(con, fetcher=fetch, today=None):
    """Modelled air temperature, sky, rain, wind and pressure; inferred temperature trend."""
    today = today or date.today()
    ev = [(i, s, e) for i, s, e in dated_events(con) if e <= today - timedelta(days=6)]
    skipped = [i for i, s, e in dated_events(con) if e > today - timedelta(days=6)]
    if not ev:
        return {"events": 0, "skipped_recent": skipped}
    start = min(s for _, s, _ in ev) - timedelta(days=8)
    end = max(e for _, _, e in ev)
    base = ("https://archive-api.open-meteo.com/v1/archive?latitude=%s&longitude=%s&start_date=%s&end_date=%s&timezone=%s"
            % (LAKE_POINT[0], LAKE_POINT[1], start, end, urllib.parse.quote(TIMEZONE)))
    daily = json.loads(fetcher(base + "&daily=temperature_2m_mean,temperature_2m_max,temperature_2m_min,cloud_cover_mean,precipitation_sum"
                               "&temperature_unit=fahrenheit&precipitation_unit=inch"))["daily"]
    hourly = json.loads(fetcher(base + "&hourly=wind_speed_10m,wind_direction_10m,wind_gusts_10m,pressure_msl,cloud_cover&wind_speed_unit=mph"))["hourly"]
    di = {d: i for i, d in enumerate(daily["time"])}
    by_day = {}
    for i, t in enumerate(hourly["time"]):
        hr = int(t[11:13])
        if FISHING_HOURS[0] <= hr <= FISHING_HOURS[1]:
            by_day.setdefault(t[:10], []).append(i)
    src = "https://archive-api.open-meteo.com/v1/archive"
    how = f"Open-Meteo archive reanalysis for {LAKE_POINT[0]}, {LAKE_POINT[1]} (a model, not a weather station; wind reads low)"
    hrs = f"; fishing hours {FISHING_HOURS[0]}:00-{FISHING_HOURS[1]}:59 local"

    def dval(name, d):
        i = di.get(d.isoformat())
        return daily[name][i] if i is not None else None

    for eid, s, e in ev:
        days = list(units.daterange(s, e))
        hi, lo = mean([dval("temperature_2m_max", d) for d in days]), mean([dval("temperature_2m_min", d) for d in days])
        put(con, eid, "air_high_f", "modelled", value=None if hi is None else round(hi), unit="F", method=how, url=src)
        put(con, eid, "air_low_f", "modelled", value=None if lo is None else round(lo), unit="F", method=how, url=src)
        cl = mean([dval("cloud_cover_mean", d) for d in days])
        put(con, eid, "cloud_cover_pct", "modelled", value=None if cl is None else round(cl), unit="%", method=how, url=src)
        cc = hourly.get("cloud_cover") or []
        sky = mean([cc[i] for d in days for i in by_day.get(d.isoformat(), []) if i < len(cc) and cc[i] is not None])
        if sky is not None:
            put(con, eid, "sky", "modelled", value=round(sky), text=sky_name(sky), unit="% cloud",
                method=how + hrs + "; under 30% is called sunny, 30 to 70% partly cloudy, over 70% cloudy", url=src)
        week = [dval("temperature_2m_mean", s - timedelta(days=k)) for k in range(7)]
        if all(x is not None for x in week):
            put(con, eid, "air_mean_7d_f", "modelled", value=round(mean(week), 1), unit="F",
                method=how + "; mean of the daily mean air temperature over the seven days ending on the first day", url=src)
        rn = [dval("precipitation_sum", d) for d in days]
        if any(x is not None for x in rn):
            put(con, eid, "rain_in", "modelled", value=round(sum(x for x in rn if x is not None), 2), unit="in", method=how, url=src)
        idx = [i for d in days for i in by_day.get(d.isoformat(), [])]
        sp = [(hourly["wind_speed_10m"][i], hourly["wind_direction_10m"][i]) for i in idx
              if hourly["wind_speed_10m"][i] is not None and hourly["wind_direction_10m"][i] is not None]
        if sp:
            x = sum(v * math.sin(math.radians(d)) for v, d in sp)
            y = sum(v * math.cos(math.radians(d)) for v, d in sp)
            deg = math.degrees(math.atan2(x, y)) % 360
            put(con, eid, "wind_mph", "modelled", value=round(mean([v for v, _ in sp])), unit="mph", method=how + hrs, url=src)
            put(con, eid, "wind_direction", "modelled", value=round(deg), text=units.compass(deg), unit="deg from", method=how + hrs, url=src)
            g = [hourly["wind_gusts_10m"][i] for i in idx if hourly["wind_gusts_10m"][i] is not None]
            if g:
                put(con, eid, "wind_gust_mph", "modelled", value=round(max(g)), unit="mph", method=how + hrs, url=src)
        inhg = 0.0295299830714

        def pday(d):
            return mean([hourly["pressure_msl"][i] for i in by_day.get(d.isoformat(), [])])
        p1, p0 = pday(s), pday(s - timedelta(days=1))
        if p1 is not None:
            put(con, eid, "pressure_inhg", "modelled", value=round(p1 * inhg, 2), unit="inHg", method=how + hrs + "; first day", url=src)
        if p1 is not None and p0 is not None:
            ch = (p1 - p0) * inhg
            put(con, eid, "pressure_change_inhg", "modelled", value=round(ch, 2), unit="inHg vs day before",
                text="rising" if ch > 0.03 else "falling" if ch < -0.03 else "steady", method=how + hrs, url=src)
        t1 = dval("temperature_2m_mean", s)
        prior = [dval("temperature_2m_mean", s - timedelta(days=k)) for k in (1, 2, 3)]
        prior = [p for p in prior if p is not None]
        if t1 is not None and prior:
            delta = t1 - max(prior) if t1 < mean(prior) else t1 - min(prior)
            tag = "cooling" if delta <= -FRONT_DELTA_F else "warming" if delta >= FRONT_DELTA_F else "stable"
            put(con, eid, "air_trend_3day", "inferred", value=round(delta, 1), text=tag, unit="F",
                method=f"first-day modelled mean air temperature vs the prior three days; {FRONT_DELTA_F:.0f} F or more is labelled "
                       "cooling or warming. Inferred from a model, not an observed frontal passage", url=src)
    con.commit()
    return {"events": len(ev), "skipped_recent": skipped}


def enrich_flows(con, fetcher=fetch, today=None):
    """Water let out of the lake in the week before each tournament: USGS daily mean flow at the outlet structures,
    summed (water flowing back in counts as none), and whether it was more or less than the week before. Measured."""
    from . import edge
    today = today or date.today()
    ev = dated_events(con)
    if not ev:
        return {"events": 0}
    start = min(s for _, s, _ in ev) - timedelta(days=15)
    series, urls, failed = {}, {}, []
    for site, label, way in edge.FLOW_SITES:
        try:
            vals, url = usgs_daily(site, "00060", start, today, fetcher)
        except ConnectionError:
            failed.append(site)
            continue
        series[site], urls[site] = vals, url
        for d, v in vals.items():
            con.execute("INSERT INTO flows(date, site, cfs, source_url, retrieved_date) VALUES (?,?,?,?,?)"
                        " ON CONFLICT(date, site) DO UPDATE SET cfs=excluded.cfs", (d, site, v, url, today.isoformat()))
    out_sites = [s for s, _, way in edge.FLOW_SITES if way == "out" and s in series]
    main = edge.FLOW_SITES[0][0]
    done = 0
    for eid, s, e in ev:
        def week(end):
            days = [(end - timedelta(days=k)).isoformat() for k in range(7)]
            if sum(1 for d in days if d in series.get(main, {})) < 5:
                return None, []
            used, tot = [], 0.0
            for site in out_sites:
                xs = [series[site][d] for d in days if d in series[site]]
                if len(xs) >= 5:
                    tot += max(mean(xs), 0)
                    used.append(site)
            return tot, used
        in_sites = [x for x, _, way in edge.FLOW_SITES if way == "in"]
        days7 = [(s - timedelta(days=k)).isoformat() for k in range(7)]
        ins = [[series[x][d] for d in days7 if d in series.get(x, {})] for x in in_sites]
        if all(len(xs) >= 5 for xs in ins):
            put(con, eid, "inflow_cfs", "measured", value=round(sum(max(mean(xs), 0) for xs in ins)), unit="cfs",
                method="USGS daily mean discharge, mean of the seven days ending on the first day, summed over the north and west inflow gauges "
                       + ", ".join(in_sites) + " (Fisheating Creek, Harney Pond Canal, Indian Prairie Canal, Taylor Creek). "
                       "Kissimmee River not included: no active USGS gauge at its mouth.", url="https://waterservices.usgs.gov/nwis/dv/")
        now, used = week(s)
        if now is None:
            continue
        how = ("USGS daily mean discharge, mean of the seven days ending on the first day, summed over outlet structures "
               + ", ".join(used) + "; a structure moving water back into the lake counts as zero. Kissimmee River inflow not included.")
        put(con, eid, "release_cfs", "measured", value=round(now), unit="cfs", method=how, url="https://waterservices.usgs.gov/nwis/dv/")
        before, _ = week(s - timedelta(days=7))
        if before is not None:
            gap = now - before
            tag = edge._trend(now, before)
            put(con, eid, "release_change_cfs", "measured", value=round(gap), text={"up": "rising", "down": "falling", "steady": "steady"}[tag],
                unit="cfs vs week before", method=how + " Rising or falling means a change of more than 150 cfs and a quarter.",
                url="https://waterservices.usgs.gov/nwis/dv/")
        done += 1
    con.commit()
    return {"events": done, "failed_sites": failed}


COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def compass(deg):
    """The eight-point direction the wind blows from."""
    return COMPASS[round(deg / 45) % 8]


def sky_name(cloud_pct):
    return "Sunny" if cloud_pct < 30 else "Partly cloudy" if cloud_pct <= 70 else "Cloudy"


def water_fit(con):
    """Straight-line fit of measured outlet water temperature on the week's mean air temperature.
    Returns (slope, intercept, typical error in F, tournaments used) or None when there is too little to fit."""
    pts = con.execute("SELECT a.value, w.value FROM condition_observations a JOIN condition_observations w USING(event_id)"
                      " WHERE a.variable='air_mean_7d_f' AND w.variable='outlet_water_temp_f' AND a.value IS NOT NULL AND w.value IS NOT NULL").fetchall()
    if len(pts) < 20:
        return None
    n, mx, my = len(pts), mean([p[0] for p in pts]), mean([p[1] for p in pts])
    sxx = sum((p[0] - mx) ** 2 for p in pts)
    if not sxx:
        return None
    slope = sum((p[0] - mx) * (p[1] - my) for p in pts) / sxx
    icpt = my - slope * mx
    err = math.sqrt(sum((p[1] - (slope * p[0] + icpt)) ** 2 for p in pts) / n)
    return slope, icpt, err, n


def enrich_water_estimate(con):
    """Where no gauge measured the water, estimate it from the week's air temperature. Stored as an estimate, never as a reading."""
    fit = water_fit(con)
    if not fit:
        return {"events": 0, "fit": None}
    slope, icpt, err, n = fit
    con.execute("DELETE FROM condition_observations WHERE variable='water_temp_est_f'")
    rows_ = con.execute("SELECT event_id, value FROM condition_observations WHERE variable='air_mean_7d_f' AND value IS NOT NULL").fetchall()
    for eid, air in rows_:
        put(con, eid, "water_temp_est_f", "estimated", value=round(slope * air + icpt), unit="F",
            method=f"estimated from the week's modelled mean air temperature, using a straight-line fit to {n} tournaments where USGS outlet "
                   f"gauges measured the water (typically within {err:.1f} F of the gauge). An estimate for the main lake, not a reading")
    con.commit()
    return {"events": len(rows_), "fit": {"slope": round(slope, 3), "intercept": round(icpt, 1), "typical_error_f": round(err, 1), "tournaments": n}}


def forecast_for(con, day, fetcher=fetch, today=None):
    """Expected conditions for an upcoming date from the Open-Meteo forecast (about 16 days out) and the latest gauge reading.
    A forecast for a future day only; it is never stored against a past tournament."""
    today = today or date.today()
    ahead = (day - today).days
    if ahead < 0:
        return {"available": False, "reason": "That date has passed; past tournaments use the weather archive instead."}
    if ahead > 15:
        return {"available": False, "reason": f"The forecast reaches about 16 days. This date is {ahead} days out, so only the time of year is used for now."}
    url = ("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s&timezone=%s&past_days=7&forecast_days=16"
           "&daily=temperature_2m_mean,temperature_2m_max,temperature_2m_min&hourly=wind_speed_10m,wind_direction_10m,cloud_cover"
           "&temperature_unit=fahrenheit&wind_speed_unit=mph" % (LAKE_POINT[0], LAKE_POINT[1], urllib.parse.quote(TIMEZONE)))
    data = json.loads(fetcher(url))
    daily, hourly = data["daily"], data["hourly"]
    di = {d: i for i, d in enumerate(daily["time"])}
    tmean = lambda d: daily["temperature_2m_mean"][di[d.isoformat()]] if d.isoformat() in di else None
    if tmean(day) is None:
        return {"available": False, "reason": "The forecast does not cover that date yet."}
    idx = [i for i, t in enumerate(hourly["time"]) if t[:10] == day.isoformat() and FISHING_HOURS[0] <= int(t[11:13]) <= FISHING_HOURS[1]]
    cloud = mean([hourly["cloud_cover"][i] for i in idx if hourly["cloud_cover"][i] is not None])
    wind = mean([hourly["wind_speed_10m"][i] for i in idx if hourly["wind_speed_10m"][i] is not None])
    out = {"available": True, "date": day.isoformat(), "days_ahead": ahead,
           "source": "Open-Meteo forecast for a point on the lake (a model; wind reads low)", "notes": []}
    if cloud is not None:
        out["sky"], out["cloud_pct"] = sky_name(cloud), round(cloud)
    if wind is not None:
        out["wind_mph"] = round(wind)
    dirs = hourly.get("wind_direction_10m")
    if dirs:
        pairs = [(hourly["wind_speed_10m"][i] or 0, dirs[i]) for i in idx if dirs[i] is not None]
        x = sum(sp * math.sin(math.radians(d)) for sp, d in pairs)
        y = sum(sp * math.cos(math.radians(d)) for sp, d in pairs)
        if pairs and math.hypot(x, y) > 0.3 * sum(sp for sp, _ in pairs):      # a steady direction, not a day of shifting wind
            out["wind_dir_deg"] = round(math.degrees(math.atan2(x, y)) % 360)
            out["wind_dir"] = compass(out["wind_dir_deg"])
        elif pairs:
            out["notes"].append("Wind direction shifts through the day in the forecast, so no single direction is given.")
    i = di[day.isoformat()]
    out["air_high_f"], out["air_low_f"] = round(daily["temperature_2m_max"][i]), round(daily["temperature_2m_min"][i])
    prior = [p for p in (tmean(day - timedelta(days=k)) for k in (1, 2, 3)) if p is not None]
    if prior:
        t1 = tmean(day)
        delta = t1 - max(prior) if t1 < mean(prior) else t1 - min(prior)
        out["front"] = "cold_front" if delta <= -FRONT_DELTA_F else "warming" if delta >= FRONT_DELTA_F else "stable"
        out["notes"].append(f"Front is inferred from the forecast air temperature ({delta:+.0f} F against the three days before), not a forecast frontal passage.")
    week = [tmean(day - timedelta(days=k)) for k in range(7)]
    fit = water_fit(con)
    if fit and all(x is not None for x in week):
        out["water_f"] = round(fit[0] * mean(week) + fit[1])
        out["notes"].append(f"Water temperature is an estimate from the week's air temperature (typically within {fit[2]:.1f} F of the outlet gauges).")
    lv = con.execute("SELECT date, elevation_ft FROM lake_levels WHERE basis='measured' ORDER BY date DESC LIMIT 1").fetchone()
    if lv:
        out["lake_ft"] = round(lv[1], 2)
        out["notes"].append(f"Lake level is the latest gauge reading on file ({lv[0]}), not a forecast.")
        wk = con.execute("SELECT elevation_ft FROM lake_levels WHERE basis='measured' AND date<=date(?, '-6 day') ORDER BY date DESC LIMIT 1", (lv[0],)).fetchone()
        if wk:
            ch = lv[1] - wk[0]
            out["lake_trend"] = "rising" if ch > 0.05 else "falling" if ch < -0.05 else "steady"
    return out


def refresh_lake(con, fetcher=fetch, today=None):
    """Bring the measured lake level up to date (the last three weeks of daily gauge readings)."""
    today = today or date.today()
    added = 0
    for site, param, datum, label in LEVEL_GAUGES:
        try:
            vals, url = usgs_daily(site, param, today - timedelta(days=21), today, fetcher)
        except ConnectionError:
            continue
        for d, v in vals.items():
            cur = con.execute("INSERT OR IGNORE INTO lake_levels(date, elevation_ft, datum, basis, source_url, source_status, retrieved_date, row_hash)"
                              " VALUES (?,?,?,?,?,?,?,?)", (d, v, datum, "measured", url, label + ", daily mean", today.isoformat(), f"usgs|{d}|{label}"))
            added += cur.rowcount
        if vals:
            break
    con.commit()
    return added


def enrich_gauges(con, fetcher=fetch, today=None):
    """Measured lake level (with datum) and outlet water temperature from USGS daily values."""
    today = today or date.today()
    ev = dated_events(con)
    warnings = []
    if not ev:
        return {"events": 0, "warnings": warnings}
    extra = [units.parse_date(r["date"]) for r in rows(con, "SELECT DISTINCT date FROM lake_levels WHERE basis!='measured'")]
    extra = [d for d in extra if d]
    start = min([s for _, s, _ in ev] + extra) - timedelta(days=8)
    end = min(max([e for _, _, e in ev] + extra), today)
    series = []
    for site, param, datum, label in LEVEL_GAUGES:
        try:
            vals, url = usgs_daily(site, param, start, end, fetcher)
        except ConnectionError as err:
            warnings.append(f"{label}: unavailable ({err})")
            continue
        if not vals:
            warnings.append(f"{label}: no daily values for {start} to {end}")
        series.append((vals, datum, label, url))

    def level(d):
        for vals, datum, label, url in series:
            if d.isoformat() in vals:
                return vals[d.isoformat()], datum, label, url
        return None

    n = 0
    for eid, s, e in ev:
        got = [level(d) for d in units.daterange(s, e)]
        got = [g for g in got if g]
        if not got:
            continue
        n += 1
        _, datum, label, url = got[0]
        put(con, eid, "lake_level_ft", "measured", value=round(mean([g[0] for g in got]), 2), unit=f"ft {datum}",
            method=f"{label}, daily mean over the event days", url=url)
        a, b = level(s), level(s - timedelta(days=7))
        if a and b and a[1] == b[1]:
            ch = a[0] - b[0]
            put(con, eid, "lake_level_change_7d_ft", "measured", value=round(ch, 2), unit="ft",
                text="rising" if ch > 0.05 else "falling" if ch < -0.05 else "steady",
                method=f"{label}, first day vs seven days earlier (same gauge and datum)", url=url)
    for d in sorted(set(extra)):
        g = level(d)
        if g:
            con.execute("INSERT OR IGNORE INTO lake_levels(date, elevation_ft, datum, basis, source_url, source_status, retrieved_date, row_hash)"
                        " VALUES (?,?,?,?,?,?,?,?)",
                        (d.isoformat(), g[0], g[1], "measured", g[3], g[2] + ", daily mean", today.isoformat(),
                         f"usgs|{d}|{g[2]}"))
    temps = []
    for site in WATER_TEMP_GAUGES:
        try:
            vals, url = usgs_daily(site, "00010", start, end, fetcher)
            temps.append((vals, url))
        except ConnectionError as err:
            warnings.append(f"USGS {site} water temperature: unavailable ({err})")
    if not any(v for v, _ in temps):
        warnings.append("USGS outlet water temperature: no daily values for these dates; water temperature stays unknown")
    for eid, s, e in ev:
        vals = [v[d.isoformat()] for d in units.daterange(s, e) for v, _ in temps if d.isoformat() in v]
        if vals:
            put(con, eid, "outlet_water_temp_f", "measured", value=round(mean(vals) * 9 / 5 + 32), unit="F",
                method="USGS gauges at the S-77 and S-308 outlets, daily mean. Main-lake outlets, not the protected grass",
                url=temps[0][1])
    con.commit()
    return {"events": n, "warnings": warnings}


def datum_check(con):
    """Imported (unverified datum) lake levels next to the measured NGVD29 gauge on the same date."""
    out = []
    for r in rows(con, "SELECT * FROM lake_levels WHERE basis!='measured' ORDER BY date"):
        m = con.execute("SELECT elevation_ft, datum FROM lake_levels WHERE basis='measured' AND date=?", (r["date"],)).fetchone()
        out.append({"date": r["date"], "reported_ft": r["elevation_ft"], "reported_datum": r["datum"],
                    "reported_source": r["source_url"],
                    "usgs_ft": m["elevation_ft"] if m else None, "usgs_datum": m["datum"] if m else None,
                    "difference_ft": round(r["elevation_ft"] - m["elevation_ft"], 2) if m and r["elevation_ft"] is not None else None})
    return out


def observations(con, event_id):
    return rows(con, "SELECT * FROM condition_observations WHERE event_id=? ORDER BY variable, basis", (event_id,))
