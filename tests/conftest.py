import pytest

from macrolog import db


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "test.db")
    # most tests were written against a configured user: gaining towards 70 kg on 3200 kcal
    c.execute("UPDATE targets SET calories = 3200")
    c.executemany("UPDATE settings SET value = ? WHERE key = ?",
                  [('"gain"', "goal_mode"), ("70", "goal_weight_kg"), ('"2027-12-31"', "goal_date")])
    yield c
    c.close()
