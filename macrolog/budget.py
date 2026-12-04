from datetime import date, datetime, time, timedelta

from . import db, timeutil

MACROS = ["protein_g", "carbs_g", "fat_g", "fibre_g"]
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
HITS = {"gain": {"on target", "over"}, "maintain": {"on target"}, "lose": {"on target", "under"}}


def status(eaten: float, target: float, tolerance_pct: float) -> str:
    t = tolerance_pct / 100
    if eaten < target * (1 - t):
        return "under"
    if eaten > target * (1 + t):
        return "over"
    return "on target"


def is_hit(st: str, goal_mode: str) -> bool:
    return st in HITS[goal_mode]


def eaten_by_day(conn, start: str, end: str) -> dict[str, dict]:
    """{log_date: {calories, protein_g, ...}} for days in [start, end] that have meals."""
    rows = conn.execute(
        "SELECT m.log_date, SUM(i.calories) calories, SUM(i.protein_g) protein_g, "
        "SUM(i.carbs_g) carbs_g, SUM(i.fat_g) fat_g, SUM(i.fibre_g) fibre_g "
        "FROM meals m JOIN items i ON i.meal_id = m.id "
        "WHERE m.log_date BETWEEN ? AND ? GROUP BY m.log_date", (start, end))
    return {r["log_date"]: dict(r) for r in rows}


def _pace(target: float, eaten: float, day: str, settings: dict, at: datetime) -> dict:
    midnight = datetime.combine(date.fromisoformat(day), time())
    mins = (at.replace(tzinfo=None) - midnight).total_seconds() / 60  # >24h after midnight past rollover
    start, end = (timeutil.parse_time(settings[k]) for k in ("eating_start", "eating_end"))
    s, e = start.hour * 60 + start.minute, end.hour * 60 + end.minute
    f = min(max((mins - s) / (e - s), 0), 1)
    expected = target * f
    return {"fraction": f, "expected": expected, "delta": eaten - expected}


def _weekly(conn, day: str, settings: dict, eaten_today: float) -> dict:
    d = date.fromisoformat(day)
    first = d - timedelta(days=(d.weekday() - WEEKDAYS.index(settings["week_start"])) % 7)
    week = [(first + timedelta(days=i)).isoformat() for i in range(7)]
    excluded = {r[0] for r in conn.execute(
        "SELECT log_date FROM days WHERE excluded = 1 AND log_date BETWEEN ? AND ?", (week[0], week[-1]))}
    W = [x for x in week if x not in excluded]
    eaten = eaten_by_day(conn, week[0], week[-1])
    week_target = sum(db.target_for(conn, x)["calories"] for x in W)
    done = sum(eaten.get(x, {}).get("calories") or 0 for x in W if x < day)
    days_left = sum(1 for x in W if x >= day)
    today_counted = eaten_today if day in W else 0
    out = {"start": week[0], "end": week[-1], "target": week_target, "done": done,
           "eaten": done + today_counted, "remaining": week_target - done - today_counted,
           "days_left": days_left, "closed": days_left == 0}
    if days_left:
        out["per_day_needed"] = (week_target - done) / days_left
    return out


def get_budget(conn, day: str | None = None, at: datetime | None = None) -> dict:
    settings = db.get_settings(conn)
    at = at or timeutil.now()
    today = timeutil.today(settings["day_rollover_hour"], at)
    day = day or today
    tgt = db.target_for(conn, day)
    totals = eaten_by_day(conn, day, day).get(day, {})
    eaten = totals.get("calories") or 0
    target = tgt["calories"]

    daily = {"target": target, "eaten": eaten, "remaining": target - eaten,
             "progress": eaten / target if target else None,
             "status": status(eaten, target, settings["tolerance_pct"])}
    daily["hit"] = is_hit(daily["status"], settings["goal_mode"])

    macros = {}
    for m in MACROS:
        row = {"eaten": totals.get(m) or 0}
        if tgt[m] is not None:
            row |= {"target": tgt[m], "remaining": tgt[m] - row["eaten"],
                    "progress": row["eaten"] / tgt[m] if tgt[m] else None}
        macros[m] = row

    ml = conn.execute("SELECT COALESCE(SUM(ml), 0) FROM water WHERE log_date = ?", (day,)).fetchone()[0]
    water = {"ml": ml}
    if tgt["water_ml"] is not None:
        water |= {"target": tgt["water_ml"], "remaining": tgt["water_ml"] - ml}

    out = {"date": day, "is_today": day == today, "daily": daily, "macros": macros, "water": water,
           "weekly": _weekly(conn, day, settings, eaten), "energy_unit": settings["energy_unit"]}
    if day == today:
        out["pace"] = _pace(target, eaten, day, settings, at)
    return out
