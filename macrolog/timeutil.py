from datetime import date, datetime, time, timedelta

DEFAULT_TIMES = {"breakfast": time(8), "lunch": time(12, 30), "dinner": time(19), "snack": time(15)}


def now() -> datetime:
    return datetime.now().astimezone()


def log_date_for(dt: datetime, rollover_hour: int) -> str:
    return (dt - timedelta(hours=rollover_hour)).date().isoformat()


def today(rollover_hour: int, at: datetime | None = None) -> str:
    return log_date_for(at or now(), rollover_hour)


def infer_meal_type(dt: datetime, windows: dict) -> str:
    h = dt.hour + dt.minute / 60
    for meal, (start, end) in windows.items():
        if start <= h < end:
            return meal
    return "snack"


def parse_date(s: str) -> date:
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise ValueError(f"bad date {s!r}, expected YYYY-MM-DD") from None


def parse_time(s: str) -> time:
    try:
        return time.fromisoformat(s)
    except ValueError:
        raise ValueError(f"bad time {s!r}, expected HH:MM") from None


def _local(d: date, t: time) -> datetime:
    return datetime.combine(d, t).astimezone()  # naive -> local offset in effect on that date


def resolve_eaten_at(date_s: str | None, time_s: str | None, meal_type: str | None,
                     rollover_hour: int, at: datetime | None = None) -> tuple[datetime, str]:
    """Apply the §6.2 timing rules. Returns (eaten_at, log_date).

    `date` is the diary day, so date=D with time=01:00 (before rollover) means the
    early hours of the calendar day after D, and still counts toward D.
    """
    at = at or now()
    if date_s is None and time_s is None:
        return at, log_date_for(at, rollover_hour)
    if date_s is None:
        t = parse_time(time_s)
        dt = _local(at.date(), t)
        if dt > at:
            dt = _local(at.date() - timedelta(days=1), t)
        return dt, log_date_for(dt, rollover_hour)
    d = parse_date(date_s)
    t = parse_time(time_s) if time_s else DEFAULT_TIMES[meal_type or "snack"]
    cal_day = d + timedelta(days=1) if t.hour < rollover_hour else d
    return _local(cal_day, t), d.isoformat()
