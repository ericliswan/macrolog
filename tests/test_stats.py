from datetime import date, timedelta

import pytest

from macrolog import db, stats

TODAY = date(2030, 3, 22)


def day(n):  # n days before TODAY
    return (TODAY - timedelta(days=n)).isoformat()


def add_meal(conn, d, kcal, protein=100):
    mid = conn.execute("INSERT INTO meals (log_date, eaten_at, meal_type, description, created_at) "
                       "VALUES (?, ?, 'dinner', 'x', ?)", (d, d + "T19:00:00+13:00", d)).lastrowid
    conn.execute("INSERT INTO items (meal_id, name, calories, protein_g, carbs_g, fat_g) VALUES (?, 'x', ?, ?, 0, 0)",
                 (mid, kcal, protein))


def test_trend_weight_irregular():
    conn = db.connect(":memory:")
    for n, kg in [(10, 50), (6, 56), (3, 58), (0, 60)]:
        conn.execute("INSERT INTO weights (measured_on, kg) VALUES (?, ?)", (day(n), kg))
    assert stats.trend_weight(conn, day(0)) == pytest.approx((56 + 58 + 60) / 3)  # day 10 is outside the 7 days
    assert stats.trend_weight(conn, day(7)) == 50
    assert stats.trend_weight(conn, day(20)) is None


def test_maintenance_worked_example():
    # §7.4: averaging 3,000 kcal while the trend rises 0.6 kg in 21 days gives maintenance ≈ 2,780
    conn = db.connect(":memory:")
    for n in range(1, 22):
        add_meal(conn, day(n), 3000)
    for n in range(28):
        conn.execute("INSERT INTO weights (measured_on, kg) VALUES (?, ?)", (day(n), 60 - n * 0.6 / 21))
    s = db.get_settings(conn) | {"goal_weight_kg": 60 + 0.84 * 10, "goal_date": (TODAY + timedelta(weeks=10)).isoformat()}
    wt = stats.weight(conn, day(0), s)
    assert wt["weekly_change_kg"] == pytest.approx(0.2)
    assert wt["required_kg_per_week"] == pytest.approx(0.84, abs=0.01)
    m = stats.maintenance(conn, day(0), s, wt)
    assert m["maintenance"] == pytest.approx(2780)
    assert m["suggested_target"] == pytest.approx(2780 + 0.84 * 1100, abs=15)  # ≈ 3,700


def test_weight_without_a_goal():
    conn = db.connect(":memory:")  # a new database has no goal weight or date
    conn.execute("INSERT INTO weights (measured_on, kg) VALUES (?, 60), (?, 61)", (day(7), day(0)))
    wt = stats.weight(conn, day(0), db.get_settings(conn))
    assert wt["trend_kg"] == 61 and "weekly_change_kg" in wt
    assert not {"kg_to_goal", "projected_goal_date", "required_kg_per_week"} & wt.keys()
    assert stats.weight_chart(conn, day(7), day(0))["pace"] == {}


def test_maintenance_needs_enough_data():
    conn = db.connect(":memory:")
    for n in range(1, 14):  # only 13 counted days
        add_meal(conn, day(n), 3000)
    for n in range(0, 21, 3):
        conn.execute("INSERT INTO weights (measured_on, kg) VALUES (?, ?)", (day(n), 60))
    s = db.get_settings(conn)
    assert stats.maintenance(conn, day(0), s, stats.weight(conn, day(0), s)) is None


def test_summary_counts_and_hit_rate():
    conn = db.connect(":memory:")
    conn.execute("UPDATE targets SET effective_from = '2000-01-01', calories = 3000")
    add_meal(conn, day(3), 3100)   # on target, hit
    add_meal(conn, day(2), 2000)   # under, miss
    add_meal(conn, day(1), 9999)   # excluded
    conn.execute("INSERT INTO days (log_date, excluded) VALUES (?, 1)", (day(1),))
    from datetime import datetime
    at = datetime(2030, 3, 22, 12).astimezone()
    r = stats.summary(conn, day(4), day(0), at=at)
    assert r["counted_days"] == 2 and r["hit_rate"] == 0.5
    assert r["averages"]["calories"] == 2550
    assert [x.get("status") for x in r["days"]] == [None, "on target", "under", "over", None]
    assert r["days"][3]["excluded"] and r["days"][4]["in_progress"]


def test_streak():
    conn = db.connect(":memory:")
    assert stats.streak(conn, day(0)) == 0
    for n in (1, 2, 3, 5):
        add_meal(conn, day(n), 500)
    assert stats.streak(conn, day(0)) == 3  # empty today doesn't break it
    add_meal(conn, day(0), 500)
    assert stats.streak(conn, day(0)) == 4
    assert stats.streak(conn, day(-2)) == 0  # a full empty day breaks it


def test_weight_chart_pace_line():
    conn = db.connect(":memory:")
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('goal_weight_kg', '62'), ('goal_date', ?)",
                 (f'"{day(-10)}"',))
    conn.execute("INSERT INTO weights (measured_on, kg) VALUES (?, 60), (?, 61)", (day(10), day(0)))
    w = stats.weight_chart(conn, day(5), day(0))
    assert w["weigh_ins"] == {day(0): 61} and w["goal_kg"] == 62
    assert list(w["pace"]) == [day(n) for n in range(5, -1, -1)]  # clipped to the range
    assert w["pace"][day(0)] == pytest.approx(61)  # halfway from 60 on day 10 to 62 on day -10
    assert stats.weight_chart(db.connect(":memory:"), day(5), day(0))["pace"] == {}


def test_top_foods_and_meal_split():
    conn = db.connect(":memory:")
    fid = conn.execute("INSERT INTO saved_foods (name, serving, calories, protein_g, carbs_g, fat_g, created_at, "
                       "updated_at) VALUES ('Usual shake', '1', 900, 60, 90, 30, '', '')").lastrowid
    for d in (day(1), day(2)):
        add_meal(conn, d, 400)
    conn.execute("UPDATE items SET name = 'X' WHERE meal_id = 2")  # same food, different case
    conn.execute("INSERT INTO items (meal_id, name, calories, protein_g, carbs_g, fat_g, saved_food_id) "
                 "VALUES (1, 'shake', 900, 60, 90, 30, ?), (2, 'my shake', 800, 60, 90, 30, ?)", (fid, fid))
    top = stats.top_foods(conn, day(2), day(0))
    assert [(f["name"], f["times"], f["avg_calories"], f["saved"]) for f in top] == [
        ("Usual shake", 2, 850, 1), ("X", 2, 400, 0)]
    r = stats.summary(conn, day(2), day(0))
    assert r["by_meal_type"] == {"dinner": 2500} and r["days"][0]["fat_g"] == 30
