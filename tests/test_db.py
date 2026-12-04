from macrolog import db


def test_migrate_defaults_and_pragmas(conn, tmp_path):
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert db.get_settings(conn)["goal_mode"] == "gain"
    assert conn.execute("SELECT calories FROM targets").fetchone()[0] == 3200
    db.connect(tmp_path / "test.db").close()  # second open is a no-op
    assert conn.execute("SELECT count(*) FROM targets").fetchone()[0] == 1


def test_rev_bumps_and_cascade(conn):
    rev = db.get_rev(conn)
    with db.transaction(conn):
        mid = conn.execute("INSERT INTO meals (log_date, eaten_at, meal_type, description, created_at) "
                           "VALUES ('2026-12-04', 'x', 'lunch', 'd', 'x')").lastrowid
        conn.execute("INSERT INTO items (meal_id, name, calories, protein_g, carbs_g, fat_g) "
                     "VALUES (?, 'a', 1, 1, 1, 1)", (mid,))
    assert db.get_rev(conn) == rev + 2
    conn.execute("DELETE FROM meals WHERE id = ?", (mid,))
    assert conn.execute("SELECT count(*) FROM items").fetchone()[0] == 0


def test_target_for_versions(conn):
    conn.execute("UPDATE targets SET effective_from = '2026-12-01'")
    conn.execute("INSERT INTO targets (effective_from, calories) VALUES ('2026-12-10', 3400)")
    assert db.target_for(conn, "2026-11-01")["calories"] == 3200  # before first row
    assert db.target_for(conn, "2026-12-09")["calories"] == 3200
    assert db.target_for(conn, "2026-12-10")["calories"] == 3400
