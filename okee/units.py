"""Unit parsing. Every function returns None for unknown input; nothing is guessed."""
import re
from datetime import date, timedelta

_NUM = r"(\d+(?:\.\d+)?)"


def lb_oz_to_lb(pounds, ounces=0):
    """Pounds and ounces to decimal pounds: lb + oz/16."""
    if pounds is None:
        return None
    return float(pounds) + (float(ounces or 0) / 16.0)


def parse_weight_lb(value):
    """Decimal pounds from a number, '24-6', '24 lb 6 oz', '24.38 lb' or '24.38'.

    '24-6' is read as pounds-ounces (the tournament convention). None, '' and
    text that is not a weight return None.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().lower().replace(",", "")
    if not s:
        return None
    m = re.fullmatch(_NUM + r"\s*(?:lb|lbs|pounds?)\.?\s*" + _NUM + r"\s*(?:oz|ounces?)\.?", s)
    if m:
        return lb_oz_to_lb(m.group(1), m.group(2))
    m = re.fullmatch(r"(\d+)\s*-\s*(\d+(?:\.\d+)?)", s)
    if m and float(m.group(2)) < 16:
        return lb_oz_to_lb(m.group(1), m.group(2))
    m = re.fullmatch(_NUM + r"\s*(?:lb|lbs|pounds?)?\.?", s)
    if m:
        return float(m.group(1))
    return None


def _one_oz(s):
    s = s.strip()
    m = re.fullmatch(r"(\d+)\s*/\s*(\d+)", s)
    if m and int(m.group(2)):
        return int(m.group(1)) / int(m.group(2))
    m = re.fullmatch(r"(\d+)\s+(\d+)\s*/\s*(\d+)", s)
    if m and int(m.group(3)):
        return int(m.group(1)) + int(m.group(2)) / int(m.group(3))
    m = re.fullmatch(_NUM, s)
    if m:
        return float(m.group(1))
    return None


def parse_oz_range(value):
    """(min_oz, max_oz) from 0.5, '3/8', '3/16–3/8', '1/2 oz'. (None, None) if not a weight."""
    if value is None or isinstance(value, bool):
        return (None, None)
    if isinstance(value, (int, float)):
        return (float(value), float(value))
    s = re.sub(r"\s*(oz|ounces?)\.?\s*$", "", str(value).strip().lower())
    parts = [p for p in re.split(r"\s*(?:–|—|-|\bto\b)\s*", s) if p]
    vals = [_one_oz(p) for p in parts]
    if not vals or any(v is None for v in vals) or len(vals) > 2:
        return (None, None)
    return (min(vals), max(vals))


def format_oz(oz):
    """0.375 -> '3/8 oz'; 1.5 -> '1 1/2 oz'. None -> None."""
    if oz is None:
        return None
    for den in (1, 2, 4, 8, 16, 32):
        num = oz * den
        if abs(num - round(num)) < 1e-6 and round(num) > 0:
            whole, num = divmod(int(round(num)), den)
            return f"{whole} oz" if not num else f"{whole} {num}/{den} oz" if whole else f"{num}/{den} oz"
    return f"{oz:.2f} oz"


def parse_big_bass_lb(text):
    """Big-bass weight from free text such as 'Big bass 8 lb 2 oz; 5 fish'. None if absent."""
    if not text:
        return None
    m = re.search(r"big bass[^0-9;]*?" + _NUM + r"\s*lb(?:\s*(\d+(?:\.\d+)?)\s*oz)?", str(text), re.I)
    if not m:
        return None
    return lb_oz_to_lb(m.group(1), m.group(2) or 0)


def parse_depth_ft(text):
    """(min_ft, max_ft) only when the text states feet, e.g. '2–20 ft searched'."""
    if not text:
        return (None, None)
    m = re.search(_NUM + r"\s*(?:–|—|-|to)\s*" + _NUM + r"\s*(?:ft|feet|foot)", str(text), re.I)
    if m:
        return (float(m.group(1)), float(m.group(2)))
    m = re.search(_NUM + r"\s*(?:ft|feet|foot)", str(text), re.I)
    if m:
        return (float(m.group(1)), float(m.group(1)))
    return (None, None)


def parse_date(value):
    """ISO date string -> date, else None."""
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def daterange(start, end):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


SEASONS = {12: "Winter", 1: "Winter", 2: "Winter", 3: "Spring", 4: "Spring", 5: "Spring",
           6: "Summer", 7: "Summer", 8: "Summer", 9: "Fall", 10: "Fall", 11: "Fall"}


def season_of(d):
    """Calendar season (Dec-Feb winter, Mar-May spring, Jun-Aug summer, Sep-Nov fall)."""
    d = parse_date(d) if not isinstance(d, date) else d
    return SEASONS[d.month] if d else None


def moon_phase(d):
    """Calculated moon phase near midday Eastern (simple synodic formula, good to ~half a day)."""
    d = parse_date(d) if not isinstance(d, date) else d
    if d is None:
        return None
    import math
    jd = d.toordinal() + 1721424.5 + 17 / 24.0  # 17:00 UTC
    syn = 29.530588853
    age = (jd - 2451550.26) % syn
    names = ["New moon", "Waxing crescent", "First quarter", "Waxing gibbous",
             "Full moon", "Waning gibbous", "Last quarter", "Waning crescent"]
    return {"age_days": round(age, 1),
            "illumination_pct": round((1 - math.cos(2 * math.pi * age / syn)) / 2 * 100),
            "name": names[int(age / syn * 8 + 0.5) % 8]}


def compass(deg):
    if deg is None:
        return None
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int((deg % 360) / 45 + 0.5) % 8]
