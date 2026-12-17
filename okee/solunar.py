"""Sun and moon times for a day on the lake, solunar periods, and a test of whether the reported bite times fall in them.

The moon's position comes from a low-precision formula (accurate to a few minutes for rise, set and overhead). Solunar
tables call the two hours around the moon overhead and underfoot "major" periods and the hour around moonrise and
moonset "minor" periods. The test asks whether reported bite times fall inside those periods more often than they
would if each tournament's times were set against another tournament's moon. Calculated; the claim is not assumed."""
import math
import random
import re
from datetime import date, datetime, timedelta

from . import edge

LAT, LON = edge.LAKE_CENTRE
FISH_FROM, FISH_TO = 6.5, 16.0          # the part of the day bite times can come from (about safe light to weigh-in)


def _jd(dt_utc):
    return dt_utc.timestamp() / 86400.0 + 2440587.5


def _utc_offset(d):
    """Eastern time: -4 in daylight saving (second Sunday of March to first Sunday of November), else -5."""
    mar = date(d.year, 3, 8) + timedelta(days=(6 - date(d.year, 3, 8).weekday()) % 7)
    nov = date(d.year, 11, 1) + timedelta(days=(6 - date(d.year, 11, 1).weekday()) % 7)
    return -4 if mar <= d < nov else -5


def _moon_radec(jd):
    d = jd - 2451543.5
    N = math.radians((125.1228 - 0.0529538083 * d) % 360)
    i = math.radians(5.1454)
    w = math.radians((318.0634 + 0.1643573223 * d) % 360)
    a, e = 60.2666, 0.054900
    M = math.radians((115.3654 + 13.0649929509 * d) % 360)
    E = M + e * math.sin(M) * (1 + e * math.cos(M))
    for _ in range(3):
        E = E - (E - e * math.sin(E) - M) / (1 - e * math.cos(E))
    xv, yv = a * (math.cos(E) - e), a * math.sqrt(1 - e * e) * math.sin(E)
    v, r = math.atan2(yv, xv), math.hypot(xv, yv)
    xh = r * (math.cos(N) * math.cos(v + w) - math.sin(N) * math.sin(v + w) * math.cos(i))
    yh = r * (math.sin(N) * math.cos(v + w) + math.cos(N) * math.sin(v + w) * math.cos(i))
    zh = r * math.sin(v + w) * math.sin(i)
    lon, lat = math.atan2(yh, xh), math.atan2(zh, math.hypot(xh, yh))
    # main perturbations
    Ms = math.radians((356.0470 + 0.9856002585 * d) % 360)
    ws = math.radians(282.9404 + 4.70935e-5 * d)
    Ls, Lm = Ms + ws, M + w + N
    D, F = Lm - Ls, Lm - N
    dl = (-1.274 * math.sin(M - 2 * D) + 0.658 * math.sin(2 * D) - 0.186 * math.sin(Ms) - 0.059 * math.sin(2 * M - 2 * D)
          - 0.057 * math.sin(M - 2 * D + Ms) + 0.053 * math.sin(M + 2 * D) + 0.046 * math.sin(2 * D - Ms) + 0.041 * math.sin(M - Ms)
          - 0.035 * math.sin(D) - 0.031 * math.sin(M + Ms) - 0.015 * math.sin(2 * F - 2 * D) + 0.011 * math.sin(M - 4 * D))
    db_ = (-0.173 * math.sin(F - 2 * D) - 0.055 * math.sin(M - F - 2 * D) - 0.046 * math.sin(M + F - 2 * D)
           + 0.033 * math.sin(F + 2 * D) + 0.017 * math.sin(2 * M + F))
    lon, lat = lon + math.radians(dl), lat + math.radians(db_)
    ecl = math.radians(23.4393 - 3.563e-7 * d)
    x = math.cos(lon) * math.cos(lat)
    y = math.sin(lon) * math.cos(lat)
    z = math.sin(lat)
    ye, ze = y * math.cos(ecl) - z * math.sin(ecl), y * math.sin(ecl) + z * math.cos(ecl)
    return math.atan2(ye, x), math.atan2(ze, math.hypot(x, ye))


def _sun_radec(jd):
    n = jd - 2451545.0
    L = math.radians((280.460 + 0.9856474 * n) % 360)
    g = math.radians((357.528 + 0.9856003 * n) % 360)
    lam = L + math.radians(1.915) * math.sin(g) + math.radians(0.020) * math.sin(2 * g)
    eps = math.radians(23.439 - 4e-7 * n)
    return math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam)), math.asin(math.sin(eps) * math.sin(lam))


def _altitude_and_ha(body, dt_utc):
    jd = _jd(dt_utc)
    ra, dec = body(jd)
    gmst = math.radians((280.46061837 + 360.98564736629 * (jd - 2451545.0)) % 360)
    ha = (gmst + math.radians(LON) - ra + math.pi) % (2 * math.pi) - math.pi
    phi = math.radians(LAT)
    alt = math.asin(math.sin(phi) * math.sin(dec) + math.cos(phi) * math.cos(dec) * math.cos(ha))
    return math.degrees(alt), ha


def day_times(d):
    """Local clock times (hours, e.g. 13.5 for 1:30 pm) for sunrise, sunset, moonrise, moonset, moon overhead and underfoot."""
    off = _utc_offset(d)
    start = datetime(d.year, d.month, d.day) - timedelta(hours=off)          # local midnight, as naive UTC
    from datetime import timezone
    start = start.replace(tzinfo=timezone.utc)
    step = 5 / 60
    out = {"utc_offset": off, "moonrise": None, "moonset": None, "overhead": None, "underfoot": None, "sunrise": None, "sunset": None}
    prev = None
    for k in range(0, int(24 / step) + 1):
        h = k * step
        t = start + timedelta(hours=h)
        ma, mha = _altitude_and_ha(_moon_radec, t)
        sa, _ = _altitude_and_ha(_sun_radec, t)
        if prev:
            pma, pmha, psa, ph = prev
            for key_up, key_dn, a0, a1, h0 in (("moonrise", "moonset", pma, ma, 0.125), ("sunrise", "sunset", psa, sa, -0.833)):
                if a0 < h0 <= a1 and out[key_up] is None:
                    out[key_up] = ph + step * (h0 - a0) / (a1 - a0)
                if a0 >= h0 > a1 and out[key_dn] is None:
                    out[key_dn] = ph + step * (a0 - h0) / (a0 - a1)
            if pmha < 0 <= mha and out["overhead"] is None:
                out["overhead"] = ph + step * (-pmha) / (mha - pmha)
            if pmha > 2.5 and mha < -2.5 and out["underfoot"] is None:
                out["underfoot"] = ph + step / 2
        prev = (ma, mha, sa, h)
    return out


def periods(d):
    """Solunar periods for a day: (start hour, end hour, kind)."""
    t = day_times(d)
    out = []
    for k in ("overhead", "underfoot"):
        if t[k] is not None:
            out.append((t[k] - 1, t[k] + 1, "major"))
    for k in ("moonrise", "moonset"):
        if t[k] is not None:
            out.append((t[k] - 0.5, t[k] + 0.5, "minor"))
    return out


def _clock(h):
    if h is None:
        return None
    h = h % 24
    hh, mm = int(h), int(round((h - int(h)) * 60))
    if mm == 60:
        hh, mm = hh + 1, 0
    return f"{(hh - 1) % 12 + 1}:{mm:02d} {'am' if hh % 24 < 12 else 'pm'}"


def for_day(d):
    t = day_times(d)
    ps = periods(d)
    return {"date": d.isoformat(), **{k: _clock(v) for k, v in t.items() if k != "utc_offset"},
            "periods": [{"kind": k, "from": _clock(a), "to": _clock(b), "in_fishing_hours": a < FISH_TO and b > FISH_FROM} for a, b, k in sorted(ps)],
            "basis": "Calculated for the middle of the lake (low-precision formulas; within a few minutes). Major: an hour either side of the "
                     "moon overhead or underfoot. Minor: half an hour either side of moonrise or moonset."}


def _in(h, ps, kind=None):
    return any(a <= h <= b for a, b, k in ps if kind is None or k == kind)


CLOCK = re.compile(r"(\d{1,2})(?::(\d\d))?\s*(am|pm)")


def bite_times(ms):
    """Clock times when fish were caught or the bite came on: a fish 'about 1 pm', a bite 'from about 11', the start of '8 am to 2 pm'.
    Times the bite ended are left out (solunar tables are about feeding starting). One per tournament and clock time."""
    out, seen = [], set()
    for m in ms:
        if m["kind"] not in ("at", "after", "range") or not m["date"]:
            continue
        c = CLOCK.search(m["how"] or "")
        if not c:
            continue
        h = int(c.group(1)) % 12 + (12 if c.group(3) == "pm" else 0) + int(c.group(2) or 0) / 60
        if (m["event_id"], h) in seen:
            continue
        seen.add((m["event_id"], h))
        out.append(dict(m, hour=h))
    return out


def test(con, shuffles=2000, seed=11):
    """Reported clock times of good bites and big fish, against each tournament's own solunar periods and against others'."""
    from . import timing
    pts = []
    for m in bite_times(timing.mentions(con)):
        pts.append((m["event_id"], date.fromisoformat(m["date"]), m["hour"], m["big_fish"]))
    pts = [p for p in pts if FISH_FROM <= p[2] <= FISH_TO]
    if len(pts) < 8:
        return {"times": len(pts), "verdict": "too few"}
    days = sorted({p[1] for p in pts})
    P = {d: periods(d) for d in days}

    def share(assign, kind=None):
        return sum(1 for (e, d, h, b), dd in zip(pts, assign) if _in(h, P[dd], kind)) / len(pts)
    real_days = [p[1] for p in pts]
    real = {k: share(real_days, k) for k in (None, "major", "minor")}
    rng = random.Random(seed)
    ev_day = {}
    for e, d, h, b in pts:
        ev_day.setdefault(e, d)
    evs = list(ev_day)
    sims = {k: [] for k in (None, "major", "minor")}
    for _ in range(shuffles):
        perm = evs[:]
        rng.shuffle(perm)
        mp = {a: ev_day[b] for a, b in zip(evs, perm)}
        assign = [mp[e] + (d - ev_day[e]) if (mp[e] + (d - ev_day[e])) in P else mp[e] for e, d, h, b in pts]
        for k in sims:
            sims[k].append(share(assign, k))
    out = {"times": len(pts), "tournaments": len(evs)}
    for k, lab in ((None, "any"), ("major", "major"), ("minor", "minor")):
        exp = sum(sims[k]) / len(sims[k])
        p = (sum(1 for s in sims[k] if s >= real[k] - 1e-12) + 1) / (shuffles + 1)
        out[lab] = {"inside": round(real[k] * len(pts)), "share": round(real[k], 2), "chance_share": round(exp, 2), "p": round(p, 3)}
    p = out["any"]["p"]
    out["verdict"] = "holds" if p < 0.02 else "hint" if p < 0.10 else "none"
    out["verdict_text"] = {"holds": "More than chance", "hint": "Hint", "none": "No more than chance"}[out["verdict"]]
    out["basis"] = ("Clock times from the reports (a fish or the bite starting at a stated time). Chance: each tournament's times set against "
                    "another tournament's solunar periods, shuffled 2,000 times. Times are set against the first day's moon; a fish from a later day can be off by about 50 minutes a day.")
    return out
