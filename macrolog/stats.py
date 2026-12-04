from datetime import date, timedelta

from . import budget, db, timeutil


def _days(start: date, end: date) -> list[str]:
    return [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]


def trend_series(conn, start: str, end: str) -> dict[str, float]:
    """{day: mean of weigh-ins in the trailing 7 calendar days} for days in [start, end] that have one."""
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    w = {r[0]: r[1] for r in conn.execute("SELECT measured_on, kg FROM weights WHERE measured_on BETWEEN ? AND ?",
                                          ((s - timedelta(days=6)).isoformat(), end))}
    out = {}
    for day in _days(s, e):
        d = date.fromisoformat(day)
        window = [kg for m, kg in w.items() if d - timedelta(days=6) <= date.fromisoformat(m) <= d]
        if window:
            out[day] = sum(window) / len(window)
    return out


def trend_weight(conn, day: str) -> float | None:
    return trend_series(conn, day, day).get(day)


def _slope(ys: dict[str, float]) -> float | None:
    """Least-squares slope in kg per day."""
    if len(ys) < 2:
        return None
    xs = {k: date.fromisoformat(k).toordinal() for k in ys}
    mx, my = sum(xs.values()) / len(xs), sum(ys.values()) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs.values())
    return sum((xs[k] - mx) * (ys[k] - my) for k in ys) / sxx


def counted_days(conn, start: str, end: str, today: str) -> dict[str, dict]:
    """Days that count toward averages: before today, with meals, not excluded."""
    excluded = {r[0] for r in conn.execute(
        "SELECT log_date FROM days WHERE excluded = 1 AND log_date BETWEEN ? AND ?", (start, end))}
    return {d: v for d, v in budget.eaten_by_day(conn, start, end).items() if d < today and d not in excluded}


def weight(conn, today: str, settings: dict) -> dict:
    """Current trend weight, weekly change (fit over 21 days), kg to goal, required rate and projected date."""
    d = date.fromisoformat(today)
    series = trend_series(conn, (d - timedelta(days=20)).isoformat(), today)
    out = {"weigh_ins_21d": conn.execute("SELECT count(*) FROM weights WHERE measured_on BETWEEN ? AND ?",
                                         ((d - timedelta(days=20)).isoformat(), today)).fetchone()[0]}
    last = conn.execute("SELECT measured_on, kg FROM weights WHERE measured_on <= ? "
                        "ORDER BY measured_on DESC LIMIT 1", (today,)).fetchone()
    if last is None:
        return out
    out["last"] = dict(last)
    trend = series.get(today, last["kg"])  # no weigh-in this week: fall back to the last one
    out["trend_kg"] = trend
    slope = _slope(series)
    if slope is not None:
        out["weekly_change_kg"] = slope * 7
    goal = settings["goal_weight_kg"]
    if goal is None:
        return out
    out["kg_to_goal"] = goal - trend
    if slope and (goal - trend) / slope > 0:
        out["projected_goal_date"] = (d + timedelta(days=round((goal - trend) / slope))).isoformat()
    days_to_goal = (date.fromisoformat(settings["goal_date"]) - d).days if settings["goal_date"] else 0
    if days_to_goal > 0:
        out["required_kg_per_week"] = (goal - trend) / (days_to_goal / 7)
    return out


def maintenance(conn, today: str, settings: dict, wt: dict) -> dict | None:
    """§7.4 maintenance estimate and suggested target, or None until there's enough data."""
    d = date.fromisoformat(today)
    counted = counted_days(conn, (d - timedelta(days=21)).isoformat(), (d - timedelta(days=1)).isoformat(), today)
    slope = _slope(trend_series(conn, (d - timedelta(days=20)).isoformat(), today))
    if len(counted) < 14 or wt["weigh_ins_21d"] < 5 or slope is None:
        return None
    intake = sum(v["calories"] for v in counted.values()) / len(counted)
    m = intake - slope * settings["kcal_per_kg"]  # = intake − Δtrend(21d) × kcal_per_kg / 21
    out = {"intake_avg": intake, "maintenance": m, "counted_days": len(counted)}
    if "required_kg_per_week" in wt:
        out["suggested_target"] = m + wt["required_kg_per_week"] * settings["kcal_per_kg"] / 7
    return out


def summary(conn, start: str, end: str, at=None) -> dict:
    settings = db.get_settings(conn)
    today = timeutil.today(settings["day_rollover_hour"], at)
    eaten = budget.eaten_by_day(conn, start, end)
    excluded = {r[0] for r in conn.execute(
        "SELECT log_date FROM days WHERE excluded = 1 AND log_date BETWEEN ? AND ?", (start, end))}
    counted = counted_days(conn, start, end, today)
    rows, hits = [], 0
    for day in _days(date.fromisoformat(start), date.fromisoformat(end)):
        tgt = db.target_for(conn, day)
        target = tgt["calories"]
        row = {"date": day, "target": target, "protein_target": tgt["protein_g"]}
        if day in eaten:
            st = budget.status(eaten[day]["calories"], target, settings["tolerance_pct"])
            row |= {k: eaten[day][k] for k in ("calories", "protein_g", "carbs_g", "fat_g")}
            row |= {"status": st, "hit": budget.is_hit(st, settings["goal_mode"])}
            hits += row["hit"] and day in counted
        if day in excluded:
            row["excluded"] = True
        if day == today:
            row["in_progress"] = True
        rows.append(row)
    n = len(counted)
    wt = weight(conn, today, settings)  # weight and maintenance are always "as of today"
    out = {"start": start, "end": end, "days": rows, "counted_days": n,
           "averages": {"calories": sum(v["calories"] for v in counted.values()) / n,
                        "protein_g": sum(v["protein_g"] for v in counted.values()) / n} if n else None,
           "hit_rate": hits / n if n else None,
           "maintenance": maintenance(conn, today, settings, wt), "weight": wt,
           "by_meal_type": {r[0]: r[1] for r in conn.execute(
               "SELECT m.meal_type, SUM(i.calories) FROM meals m JOIN items i ON i.meal_id = m.id "
               "WHERE m.log_date BETWEEN ? AND ? GROUP BY m.meal_type", (start, end))}}
    return out


def weight_chart(conn, start: str, end: str) -> dict:
    """Weigh-ins, trend and the required-pace line ({day: kg} each) for days in [start, end], plus the goal."""
    settings = db.get_settings(conn)
    goal, goal_date = settings["goal_weight_kg"], settings["goal_date"]
    out = {"weigh_ins": {r[0]: r[1] for r in conn.execute(
               "SELECT measured_on, kg FROM weights WHERE measured_on BETWEEN ? AND ?", (start, end))},
           "trend": trend_series(conn, start, end), "goal_kg": goal, "goal_date": goal_date, "pace": {}}
    # the pace line starts at the trend weight on goal_start_date, or the first weigh-in on/after it
    first = conn.execute("SELECT measured_on, kg FROM weights WHERE measured_on >= ? ORDER BY measured_on LIMIT 1",
                         (settings["goal_start_date"] or "",)).fetchone()
    if first is None or goal is None or goal_date is None:
        return out
    d0 = settings["goal_start_date"] or first[0]
    kg0 = trend_weight(conn, d0)
    if kg0 is None:
        d0, kg0 = first
    a, b = date.fromisoformat(d0), date.fromisoformat(goal_date)
    if b > a:
        for day in _days(max(a, date.fromisoformat(start)), min(b, date.fromisoformat(end))):
            out["pace"][day] = kg0 + (goal - kg0) * (date.fromisoformat(day) - a).days / (b - a).days
    return out


def top_foods(conn, start: str, end: str, limit: int = 10) -> list[dict]:
    """Most-logged items: grouped by saved food, else by name (case-insensitive)."""
    return [dict(r) for r in conn.execute(
        "SELECT COALESCE(f.name, MIN(i.name)) name, COUNT(*) times, AVG(i.calories) avg_calories, "
        "f.id IS NOT NULL saved FROM items i JOIN meals m ON m.id = i.meal_id "
        "LEFT JOIN saved_foods f ON f.id = i.saved_food_id WHERE m.log_date BETWEEN ? AND ? "
        "GROUP BY COALESCE('#' || i.saved_food_id, lower(i.name)) ORDER BY times DESC, avg_calories DESC LIMIT ?",
        (start, end, limit))]


def streak(conn, today: str) -> int:
    """Consecutive days with at least one meal, ending today (or yesterday while today is still empty)."""
    days = {r[0] for r in conn.execute("SELECT DISTINCT log_date FROM meals WHERE log_date <= ?", (today,))}
    d = date.fromisoformat(today)
    if today not in days:
        d -= timedelta(days=1)
    n = 0
    while d.isoformat() in days:
        n, d = n + 1, d - timedelta(days=1)
    return n
