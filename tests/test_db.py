from macrolog import db


def test_migrate_defaults_and_pragmas(tmp_path):
    conn = db.connect(tmp_path / "test.db")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert db.get_settings(conn)["goal_mode"] == "maintain" and db.get_settings(conn)["goal_weight_kg"] is None
    assert conn.execute("SELECT calories FROM targets").fetchone()[0] == 2000
    assert db.get_settings(conn)["setup_done"] is False
    conn.execute("DELETE FROM settings WHERE key = 'setup_done'")  # a database from before first-run setup
    assert db.get_settings(conn)["setup_done"] is True
    db.connect(tmp_path / "test.db").close()  # second open is a no-op
    assert conn.execute("SELECT count(*) FROM targets").fetchone()[0] == 1
    conn.close()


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


def test_backup_daily_and_pruned(conn, tmp_path):
    import os
    folder = tmp_path / "backups"
    first = db.backup(conn, folder)
    assert first.exists() and db.backup(conn, folder) is None  # fresh one already there
    for i in range(20):
        old = folder / f"macrolog-2020-01-{i + 1:02d}.db"
        old.write_bytes(b"")
        os.utime(old, (0, 0))
    os.utime(first, (0, 0))
    assert db.backup(conn, folder) == first  # stale again, rewritten
    left = sorted(p.name for p in folder.glob("*.db"))
    assert len(left) == 14 and left[-1] == first.name
    assert db.connect(first).execute("SELECT COUNT(*) FROM settings").fetchone()[0] > 0
    assert db.backup(conn, folder, name="demo").name.startswith("demo-")  # its own slot, not macrolog's
