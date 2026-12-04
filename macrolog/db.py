import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from . import config

DATA_TABLES = ["meals", "items", "saved_foods", "saved_food_aliases", "targets",
               "weights", "water", "days", "settings"]

DEFAULT_SETTINGS = {
    "goal_mode": "maintain",
    "goal_weight_kg": None,  # null until the user sets a goal
    "goal_date": None,
    "goal_start_date": None,  # null = date of the first weigh-in
    "tolerance_pct": 10,
    "day_rollover_hour": 3,
    "eating_start": "07:00",
    "eating_end": "22:00",
    "week_start": "monday",
    "energy_unit": "kcal",
    "kcal_per_kg": 7700,
    "meal_windows": {"breakfast": [4, 11], "lunch": [11, 16], "dinner": [16, 22]},
    "setup_done": True,  # databases from before first-run setup count as set up; new ones are seeded False
}

SCHEMA_V1 = """
CREATE TABLE meals (
    id INTEGER PRIMARY KEY,
    log_date TEXT NOT NULL,
    eaten_at TEXT NOT NULL,
    meal_type TEXT NOT NULL CHECK (meal_type IN ('breakfast','lunch','dinner','snack')),
    description TEXT NOT NULL,
    notes TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX meals_log_date ON meals(log_date);

CREATE TABLE saved_foods (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    serving TEXT NOT NULL,
    calories REAL NOT NULL, protein_g REAL NOT NULL, carbs_g REAL NOT NULL, fat_g REAL NOT NULL,
    fibre_g REAL,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE saved_food_aliases (
    alias TEXT PRIMARY KEY COLLATE NOCASE,
    food_id INTEGER NOT NULL REFERENCES saved_foods(id) ON DELETE CASCADE
);

CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    meal_id INTEGER NOT NULL REFERENCES meals(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    quantity TEXT,
    calories REAL NOT NULL, protein_g REAL NOT NULL, carbs_g REAL NOT NULL, fat_g REAL NOT NULL,
    fibre_g REAL,
    source TEXT NOT NULL DEFAULT 'estimate' CHECK (source IN ('estimate','saved_food','label','manual')),
    saved_food_id INTEGER REFERENCES saved_foods(id) ON DELETE SET NULL,
    confidence TEXT CHECK (confidence IN ('low','medium','high'))
);
CREATE INDEX items_meal_id ON items(meal_id);

CREATE TABLE targets (
    id INTEGER PRIMARY KEY,
    effective_from TEXT NOT NULL UNIQUE,
    calories REAL NOT NULL,
    protein_g REAL, carbs_g REAL, fat_g REAL, fibre_g REAL,
    water_ml INTEGER,
    note TEXT
);

CREATE TABLE weights (
    id INTEGER PRIMARY KEY,
    measured_on TEXT NOT NULL UNIQUE,
    kg REAL NOT NULL,
    note TEXT
);

CREATE TABLE water (
    id INTEGER PRIMARY KEY,
    log_date TEXT NOT NULL,
    logged_at TEXT NOT NULL,
    ml INTEGER NOT NULL
);
CREATE INDEX water_log_date ON water(log_date);

CREATE TABLE days (
    log_date TEXT PRIMARY KEY,
    excluded INTEGER NOT NULL DEFAULT 0,
    note TEXT
);

CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);  -- value is JSON

CREATE TABLE meta (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
INSERT INTO meta VALUES ('rev', 0);
""" + "".join(
    f"CREATE TRIGGER {t}_{op.lower()}_rev AFTER {op} ON {t} "
    f"BEGIN UPDATE meta SET value = value + 1 WHERE key = 'rev'; END;\n"
    for t in DATA_TABLES for op in ("INSERT", "UPDATE", "DELETE")
)

MIGRATIONS = [SCHEMA_V1]  # index i migrates user_version i -> i+1


def _statements(script: str):
    buf = ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            yield buf
            buf = ""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if conn.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
        conn.execute("PRAGMA journal_mode = WAL")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA user_version").fetchone()[0] >= len(MIGRATIONS):
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]  # re-check under the write lock
        for i in range(version, len(MIGRATIONS)):
            for stmt in _statements(MIGRATIONS[i]):
                conn.execute(stmt)
            if i == 0:
                conn.executemany("INSERT INTO settings VALUES (?, ?)",
                                 [(k, json.dumps(v)) for k, v in {**DEFAULT_SETTINGS, "setup_done": False}.items()])
                conn.execute("INSERT INTO targets (effective_from, calories) VALUES (?, 2000)",
                             (date.today().isoformat(),))
        conn.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


@contextmanager
def transaction(conn):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def get_settings(conn) -> dict:
    stored = {r["key"]: json.loads(r["value"]) for r in conn.execute("SELECT key, value FROM settings")}
    return {**DEFAULT_SETTINGS, **stored}


def target_for(conn, day: str) -> sqlite3.Row:
    """Row in effect on `day`; days before the first row use the first row."""
    return (conn.execute("SELECT * FROM targets WHERE effective_from <= ? "
                         "ORDER BY effective_from DESC LIMIT 1", (day,)).fetchone()
            or conn.execute("SELECT * FROM targets ORDER BY effective_from LIMIT 1").fetchone())


def get_rev(conn) -> int:
    return conn.execute("SELECT value FROM meta WHERE key = 'rev'").fetchone()[0]


def backup(conn, folder: Path, keep: int = 14, name: str = "macrolog") -> Path | None:
    """§9: VACUUM INTO a dated snapshot if the newest one is over 24 h old (a file copy of a live WAL DB can be torn).
    `name` is the DB's stem, so a demo DB in the same folder doesn't take the real one's daily slot."""
    folder.mkdir(parents=True, exist_ok=True)
    files = sorted(folder.glob(f"{name}-*.db"))
    if files and time.time() - files[-1].stat().st_mtime < 86400:
        return None
    dest = folder / f"{name}-{date.today().isoformat()}.db"
    dest.unlink(missing_ok=True)  # VACUUM INTO refuses to overwrite
    conn.execute("VACUUM INTO ?", (str(dest),))
    for old in sorted(folder.glob(f"{name}-*.db"))[:-keep]:
        old.unlink()
    return dest
