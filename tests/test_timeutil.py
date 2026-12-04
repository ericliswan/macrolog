from datetime import datetime, timedelta, timezone

from macrolog import db
from macrolog.timeutil import infer_meal_type, log_date_for, resolve_eaten_at

BNE = timezone(timedelta(hours=10))
AKL = timezone(timedelta(hours=13))
WIN = db.DEFAULT_SETTINGS["meal_windows"]


def test_rollover():
    assert log_date_for(datetime(2026, 12, 5, 1, 0, tzinfo=BNE), 3) == "2026-12-04"
    assert log_date_for(datetime(2026, 12, 5, 3, 0, tzinfo=BNE), 3) == "2026-12-05"
    # local clock time decides, whatever the offset
    assert log_date_for(datetime(2026, 12, 5, 1, 0, tzinfo=AKL), 3) == "2026-12-04"


def test_meal_type():
    assert infer_meal_type(datetime(2026, 12, 4, 4, 0), WIN) == "breakfast"
    assert infer_meal_type(datetime(2026, 12, 4, 11, 0), WIN) == "lunch"
    assert infer_meal_type(datetime(2026, 12, 4, 21, 59), WIN) == "dinner"
    assert infer_meal_type(datetime(2026, 12, 4, 23, 0), WIN) == "snack"
    assert infer_meal_type(datetime(2026, 12, 4, 2, 0), WIN) == "snack"


def test_timing_rules():
    at = datetime(2026, 12, 4, 18, 5).astimezone()
    assert resolve_eaten_at(None, None, None, 3, at) == (at, "2026-12-04")
    dt, d = resolve_eaten_at(None, "12:30", None, 3, at)
    assert (dt.hour, d) == (12, "2026-12-04")
    dt, d = resolve_eaten_at(None, "20:00", None, 3, at)  # future -> yesterday
    assert (dt.date().isoformat(), d) == ("2026-12-03", "2026-12-03")
    dt, d = resolve_eaten_at("2026-12-01", None, "dinner", 3, at)
    assert (dt.hour, d) == (19, "2026-12-01")
    dt, d = resolve_eaten_at("2026-12-01", "01:00", None, 3, at)  # late snack on diary day 1st
    assert (dt.date().isoformat(), d) == ("2026-12-02", "2026-12-01")


def test_time_only_after_midnight():
    at = datetime(2026, 12, 5, 1, 0).astimezone()  # still diary day 4th
    dt, d = resolve_eaten_at(None, "23:00", None, 3, at)
    assert (dt.date().isoformat(), d) == ("2026-12-04", "2026-12-04")
