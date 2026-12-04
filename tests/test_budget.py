from datetime import date, datetime

import pytest

from macrolog import budget, db

# Thursday 3 Dec 2026, week starting Monday 30 Nov
THU = "2026-12-03"
AT = datetime(2026, 12, 3, 18, 0).astimezone()


def add(conn, day, kcal, protein=0):
    mid = conn.execute("INSERT INTO meals (log_date, eaten_at, meal_type, description, created_at) "
                       "VALUES (?, '', 'lunch', '', '')", (day,)).lastrowid
    conn.execute("INSERT INTO items (meal_id, name, calories, protein_g, carbs_g, fat_g) "
                 "VALUES (?, 'x', ?, ?, 0, 0)", (mid, kcal, protein))


@pytest.fixture
def week(conn):
    assert date.fromisoformat(THU).weekday() == 3
    conn.execute("UPDATE targets SET effective_from = '2026-11-01'")
    for d, k in [("2026-11-30", 2900), ("2026-12-01", 3300), ("2026-12-02", 2600), (THU, 1850)]:
        add(conn, d, k)
    return conn


def test_daily_and_pace(week):
    b = budget.get_budget(week, at=AT)
    assert b["date"] == THU and b["is_today"]
    assert b["daily"]["remaining"] == 1350
    assert b["daily"]["status"] == "under" and not b["daily"]["hit"]
    assert b["pace"]["expected"] == pytest.approx(3200 * 11 / 15)
    assert round(b["pace"]["delta"]) == -497


def test_pace_edges(week):
    early = budget.get_budget(week, at=datetime(2026, 12, 3, 6, 0).astimezone())
    assert early["pace"]["fraction"] == 0
    after_midnight = budget.get_budget(week, at=datetime(2026, 12, 4, 1, 0).astimezone())
    assert after_midnight["date"] == THU and after_midnight["pace"]["fraction"] == 1


def test_weekly_spec_example(week):
    w = budget.get_budget(week, at=AT)["weekly"]
    assert (w["target"], w["done"], w["days_left"]) == (22400, 8800, 4)
    assert w["per_day_needed"] == 3400
    assert w["remaining"] == 11750


def test_weekly_excluded_and_versioned(week):
    week.execute("INSERT INTO days (log_date, excluded) VALUES ('2026-12-01', 1)")
    week.execute("INSERT INTO targets (effective_from, calories) VALUES ('2026-12-05', 3400)")
    w = budget.get_budget(week, at=AT)["weekly"]
    assert w["target"] == 3200 * 4 + 3400 * 2
    assert w["done"] == 2900 + 2600
    assert w["days_left"] == 4


def test_week_closed_when_last_day_excluded(conn):
    conn.execute("INSERT INTO days (log_date, excluded) VALUES ('2026-12-06', 1)")
    w = budget.get_budget(conn, at=datetime(2026, 12, 6, 12).astimezone())["weekly"]
    assert w["closed"] and "per_day_needed" not in w


@pytest.mark.parametrize("mode,eaten,hit", [
    ("gain", 3600, True), ("gain", 2800, False), ("maintain", 3600, False),
    ("maintain", 3300, True), ("lose", 2800, True), ("lose", 3600, False)])
def test_goal_modes(conn, mode, eaten, hit):
    st = budget.status(eaten, 3200, 10)
    assert budget.is_hit(st, mode) is hit


def test_macro_targets(week):
    week.execute("UPDATE targets SET protein_g = 160")
    b = budget.get_budget(week, at=AT)
    assert b["macros"]["protein_g"]["remaining"] == 160
    assert "target" not in b["macros"]["fat_g"]
