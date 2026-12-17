"""The user's seven rods, and what is tied on each for one tournament. These are the user's own choices: they are never
evidence and never change a ranking. A field left empty stays empty."""
import json

from . import db

SLOTS = range(1, 8)
ROD_TEXT = ("name", "rod_length", "power", "action", "reel", "gear_ratio", "line_type", "notes")
LINE_TEXT = ("technique", "bait", "color", "weight", "notes")
YOURS, SUGGESTED = "yours", "game plan suggestion"


def _slot(v):
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ValueError("Rod number must be 1 to 7")
    if n not in SLOTS:
        raise ValueError("Rod number must be 1 to 7")
    return n


def _text(v):
    return str(v).strip() or None if v is not None else None


def rods(con):
    """Always seven, in slot order; a rod not set up yet has every field empty."""
    have = {r["slot"]: r for r in db.rows(con, "SELECT * FROM my_rods")}
    out = []
    for n in SLOTS:
        r = have.get(n) or {"slot": n, **{k: None for k in ROD_TEXT}, "line_lb": None, "techniques": None}
        out.append({**r, "techniques": json.loads(r["techniques"]) if r["techniques"] else []})
    return out


def save_rod(con, slot, fields):
    n = _slot(slot)
    vals = {k: _text(fields.get(k)) for k in ROD_TEXT}
    lb = _text(fields.get("line_lb"))
    try:
        lb = float(lb) if lb is not None else None
    except ValueError:
        raise ValueError("Line strength must be a number of pounds")
    techs = [t for t in (fields.get("techniques") or []) if _text(t)]
    con.execute("DELETE FROM my_rods WHERE slot=?", (n,))
    if any(vals.values()) or lb is not None or techs:
        con.execute(f"INSERT INTO my_rods(slot,{','.join(ROD_TEXT)},line_lb,techniques,updated_at) VALUES ({','.join('?' * (len(ROD_TEXT) + 4))})",
                    (n, *[vals[k] for k in ROD_TEXT], lb, json.dumps(techs) if techs else None, db.now_iso()))
    con.commit()


def lineup(con, tid):
    """Seven rows in slot order for one tournament, each with the rod it is tied on."""
    have = {r["slot"]: r for r in db.rows(con, "SELECT * FROM my_lineups WHERE tournament_id=?", (int(tid),))}
    return [{**(have.get(r["slot"]) or {"slot": r["slot"], **{k: None for k in LINE_TEXT}, "source": None}), "rod": r} for r in rods(con)]


def save_lineup(con, tid, rows):
    """Replace the tournament's lineup. Rows with nothing in them are dropped."""
    tid = int(tid)
    if not con.execute("SELECT 1 FROM my_tournaments WHERE id=?", (tid,)).fetchone():
        raise ValueError("That tournament is not in your list")
    keep = {}
    for r in rows or []:
        vals = {k: _text(r.get(k)) for k in LINE_TEXT}
        if any(vals.values()):
            keep[_slot(r.get("slot"))] = vals
    con.execute("DELETE FROM my_lineups WHERE tournament_id=?", (tid,))
    for n, v in keep.items():
        con.execute(f"INSERT INTO my_lineups(tournament_id,slot,{','.join(LINE_TEXT)},source,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (tid, n, *[v[k] for k in LINE_TEXT], YOURS, db.now_iso()))
    con.commit()


def suggest(rod_list, picks, skip=(), have=()):
    """Put the plan's picks on rods: first on a rod marked for that technique, then on the free rods in order.
    Rods in `skip` (already filled by the user) are left alone and techniques in `have` are not offered again, so the
    free rods get the highest-ranked picks that are left. A slot with no pick stays empty; nothing is added to a pick."""
    rod_list = [r for r in rod_list if r["slot"] not in set(skip)]
    picks = [p for p in picks if p.get("technique") not in set(have)][:len(rod_list)]
    placed, left = {}, []
    for p in picks:
        n = next((r["slot"] for r in rod_list if r["slot"] not in placed and p.get("technique") in (r.get("techniques") or [])), None)
        if n is None:
            left.append(p)
        else:
            placed[n] = p
    free = [r["slot"] for r in rod_list if r["slot"] not in placed]
    placed.update(zip(free, left))
    return [{"slot": n, **{k: placed[n].get(k) for k in ("technique", "bait", "color", "weight")}, "source": SUGGESTED} if n in placed else {"slot": n}
            for n in SLOTS]
