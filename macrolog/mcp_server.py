import difflib
import functools
import json
import logging
import sqlite3
import sys
import threading
from datetime import datetime, timedelta
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field, validate_call

from . import budget, config, db, stats, timeutil

INSTRUCTIONS = """\
Macrolog is my food diary. You estimate calories and macros; the server stores them and does the maths.
- If I mention a regular ("my usual shake", or a saved name), look it up with list_saved_foods and log it as a saved-food item {saved_food, servings}. The list is short, so fetch it once per conversation and reuse it.
- Split a meal into items, each with its own estimate, and log the whole meal in one log_meal call, mixing saved-food items and estimated items.
- If a portion is ambiguous and makes a big difference ("some pasta"), ask one short question. Otherwise assume a typical portion and say what you assumed.
- Always fill in calories, protein, carbs and fat. Fill in fibre when reasonable, and set confidence.
- On first use, if get_settings shows setup_done false, ask me briefly about my goal (gain, maintain or lose; goal weight and date) and daily calorie and protein targets, and save them with update_settings and set_targets. Then call update_settings(setup_done=true), also if I skip the questions, so I'm not asked again.
- Labels that list energy in kJ (Australia, NZ, much of Europe): convert to kcal (divide by 4.184) before logging, and use source "label" for values read from a label or a photo of one.
- Set description to a short name for the dish, e.g. "French toast" or "Chicken burrito and a Coke", not the list of ingredients; the ingredients go in items.
- For "just now", leave out date and time. Otherwise pass date (the diary day) and/or time (HH:MM). Every response includes `now`, the server's local time; work from that.
- If a response contains warnings, fix the entry or tell me about it.
- After logging or editing, reply briefly: what was logged and its totals, then one budget line, e.g. "1,350 kcal and 62 g protein left today, ~500 behind pace". When goal_mode is gain, never present going over target as a bad thing.
- "How much have I got left?" -> get_budget.
"""

mcp = MCPServer("macrolog", instructions=INSTRUCTIONS)
_conn: sqlite3.Connection | None = None
_lock = threading.RLock()  # one shared connection; the in-process dashboard calls tools from other threads

MealType = Literal["breakfast", "lunch", "dinner", "snack"]
NonNeg = Annotated[float | None, Field(ge=0)]
Positive = Annotated[float | None, Field(gt=0)]
NUTRIENTS = ["calories", "protein_g", "carbs_g", "fat_g", "fibre_g"]


class Item(BaseModel):
    name: str
    quantity: str | None = None
    calories: float = Field(ge=0, description="kcal")
    protein_g: float = Field(ge=0)
    carbs_g: float = Field(ge=0)
    fat_g: float = Field(ge=0)
    fibre_g: NonNeg = None
    confidence: Literal["low", "medium", "high"] | None = None
    source: Literal["estimate", "label", "manual"] = "estimate"


class SavedRef(BaseModel):
    saved_food: str = Field(description="name or alias of a saved food")
    servings: float = Field(1, gt=0)


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = db.connect()
        try:
            db.backup(_conn, config.BACKUP_DIR, name=config.DB_PATH.stem)
        except Exception:  # a failed backup must not stop logging
            logging.getLogger(__name__).exception("backup failed")
    return _conn


def compact(v, key=None):
    if isinstance(v, dict):
        return {k: compact(x, k) for k, x in v.items() if x is not None}
    if isinstance(v, list):
        return [compact(x) for x in v]
    if isinstance(v, float):
        return round(v, 2 if key in ("progress", "fraction") else 1)
    return v


def tool(**hints):
    """Register a tool: compact JSON out, `now` added, anticipated errors shown to Claude.
    Arguments are validated here too, so direct callers (the dashboard) get the same checks as MCP."""
    def deco(fn):
        checked = validate_call(fn)

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                with _lock:
                    result = checked(*args, **kwargs)
            except (ValueError, sqlite3.IntegrityError) as e:  # pydantic's ValidationError is a ValueError
                raise ToolError(str(e)) from e
            return json.dumps(compact({"now": timeutil.now().isoformat(timespec="seconds"), **result}),
                              separators=(",", ":"))
        mcp.tool(annotations=ToolAnnotations(**hints) if hints else None)(wrapper)
        return wrapper
    return deco


def _settings():
    return db.get_settings(conn())


def _row(table: str, id: int) -> sqlite3.Row:
    r = conn().execute(f"SELECT * FROM {table} WHERE id = ?", (id,)).fetchone()
    if r is None:
        raise ValueError(f"no {table[:-1]} with id {id}")
    return r


def _totals(items: list[dict]) -> dict:
    return {n: sum(i[n] or 0 for i in items) for n in NUTRIENTS}


def _meal(meal_id: int) -> dict:
    m = dict(_row("meals", meal_id))
    m["items"] = [dict(r) for r in conn().execute("SELECT * FROM items WHERE meal_id = ? ORDER BY id", (meal_id,))]
    for i in m["items"]:
        del i["meal_id"]
    m["totals"] = _totals(m["items"])
    del m["created_at"]
    return m


def _find_food(name: str) -> sqlite3.Row | None:
    return conn().execute(
        "SELECT * FROM saved_foods WHERE name = ? OR id = (SELECT food_id FROM saved_food_aliases WHERE alias = ?)",
        (name, name)).fetchone()


def _food_names() -> list[str]:
    return [r[0] for r in conn().execute("SELECT name FROM saved_foods UNION ALL SELECT alias FROM saved_food_aliases")]


def _resolve(items: list[Item | SavedRef]) -> list[dict]:
    """Turn input items into item rows, looking up and scaling saved foods."""
    rows = []
    for i in items:
        if isinstance(i, Item):
            rows.append(i.model_dump() | {"saved_food_id": None})
            continue
        f = _find_food(i.saved_food)
        if f is None:
            close = difflib.get_close_matches(i.saved_food.lower(), [n.lower() for n in _food_names()], n=3, cutoff=0.5)
            raise ValueError(f"unknown saved food {i.saved_food!r}" + (f"; close matches: {', '.join(close)}" if close else ""))
        k = i.servings
        rows.append({"name": f["name"], "quantity": f["serving"] if k == 1 else f"{k:g} × {f['serving']}",
                     **{n: f[n] * k if f[n] is not None else None for n in NUTRIENTS},
                     "source": "saved_food", "confidence": None, "saved_food_id": f["id"]})
    return rows


def _warnings(rows: list[dict]) -> list[str]:
    out = []
    for r in rows:
        from_macros = 4 * r["protein_g"] + 4 * r["carbs_g"] + 9 * r["fat_g"]
        diff = abs(r["calories"] - from_macros)
        if diff > 0.15 * max(r["calories"], from_macros) and diff > 10:  # ignore noise on tiny items
            out.append(f"{r['name']}: {r['calories']:.0f} kcal but macros add up to {from_macros:.0f} kcal "
                       "(4/4/9); check the numbers unless it contains alcohol")
        if r["calories"] > 3000:
            out.append(f"{r['name']}: {r['calories']:.0f} kcal is unusually large for one item")
    return out


def _insert_items(meal_id: int, rows: list[dict]):
    cols = ["name", "quantity", *NUTRIENTS, "source", "confidence", "saved_food_id"]
    conn().executemany(
        f"INSERT INTO items (meal_id, {', '.join(cols)}) VALUES (?, {', '.join('?' * len(cols))})",
        [[meal_id] + [r[c] for c in cols] for r in rows])


def _recent_duplicate(rows: list[dict]) -> int | None:
    names = sorted(r["name"].lower() for r in rows)
    since = (timeutil.now() - timedelta(minutes=5)).isoformat(timespec="seconds")
    for (mid,) in conn().execute("SELECT id FROM meals WHERE created_at >= ? ORDER BY id DESC", (since,)):
        got = sorted(r[0].lower() for r in conn().execute("SELECT name FROM items WHERE meal_id = ?", (mid,)))
        if got == names:
            return mid
    return None


# --- logging -----------------------------------------------------------------

@tool()
def log_meal(items: list[Item | SavedRef], description: str, meal_type: MealType | None = None,
             date: str | None = None, time: str | None = None, notes: str | None = None,
             allow_duplicate: bool = False) -> str:
    """Log a meal. Each item is either an estimate {name, quantity, calories, protein_g, carbs_g, fat_g, ...}
    or a saved food {saved_food, servings}. Returns the meal, any warnings, and the updated budget."""
    if not items:
        raise ValueError("a meal needs at least one item")
    rows = _resolve(items)
    s = _settings()
    eaten_at, log_date = timeutil.resolve_eaten_at(date, time, meal_type, s["day_rollover_hour"])
    meal_type = meal_type or timeutil.infer_meal_type(eaten_at, s["meal_windows"])
    if not allow_duplicate and (dup := _recent_duplicate(rows)):
        meal = _meal(dup)
        return {"meal": meal, "warnings": [f"possible_duplicate: meal {dup} with the same items was logged in the "
                                           "last 5 minutes, so nothing new was logged. Pass allow_duplicate=true "
                                           "if this really is a second serving."],
                "budget": budget.get_budget(conn(), meal["log_date"])}
    with db.transaction(conn()):
        meal_id = conn().execute(
            "INSERT INTO meals (log_date, eaten_at, meal_type, description, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (log_date, eaten_at.isoformat(timespec="seconds"), meal_type, description, notes,
             timeutil.now().isoformat(timespec="seconds"))).lastrowid
        _insert_items(meal_id, rows)
    return {"meal": _meal(meal_id), "warnings": _warnings(rows) or None, "budget": budget.get_budget(conn(), log_date)}


@tool()
def add_items(meal_id: int, items: list[Item | SavedRef]) -> str:
    """Add items to an existing meal ("oh, and a Coke with that")."""
    if not items:
        raise ValueError("no items given")
    _row("meals", meal_id)
    rows = _resolve(items)
    with db.transaction(conn()):
        _insert_items(meal_id, rows)
    meal = _meal(meal_id)
    return {"meal": meal, "warnings": _warnings(rows) or None, "budget": budget.get_budget(conn(), meal["log_date"])}


@tool(idempotent_hint=True)
def log_weight(kg: Annotated[float, Field(gt=20, lt=400)], date: str | None = None, note: str | None = None) -> str:
    """Log a weigh-in (one per day; logging again for the same day replaces it)."""
    st = _settings()
    day = timeutil.parse_date(date).isoformat() if date else timeutil.today(st["day_rollover_hour"])
    conn().execute("INSERT INTO weights (measured_on, kg, note) VALUES (?, ?, ?) "
                   "ON CONFLICT(measured_on) DO UPDATE SET kg = excluded.kg, note = excluded.note", (day, kg, note))
    prev = conn().execute("SELECT measured_on, kg FROM weights WHERE measured_on < ? "
                          "ORDER BY measured_on DESC LIMIT 1", (day,)).fetchone()
    wt = stats.weight(conn(), day, st)
    return {"entry": {"measured_on": day, "kg": kg, "note": note},
            "change_since_last": {"kg": kg - prev["kg"], "since": prev["measured_on"]} if prev else None,
            "trend_kg": wt.get("trend_kg"), "kg_to_goal": wt.get("kg_to_goal")}


@tool()
def log_water(ml: Annotated[int, Field(gt=0)], date: str | None = None, time: str | None = None) -> str:
    """Log water drunk. Returns the day's total vs target."""
    at, day = timeutil.resolve_eaten_at(date, time, None, _settings()["day_rollover_hour"])
    conn().execute("INSERT INTO water (log_date, logged_at, ml) VALUES (?, ?, ?)",
                   (day, at.isoformat(timespec="seconds"), ml))
    return {"date": day, "water": budget.get_budget(conn(), day)["water"]}


# --- editing -----------------------------------------------------------------

@tool()
def update_meal(meal_id: int, meal_type: MealType | None = None, date: str | None = None, time: str | None = None,
                description: str | None = None, notes: str | None = None) -> str:
    """Edit a meal. `date` is the diary day; changing date or time keeps the other part and recomputes the day."""
    m = _row("meals", meal_id)
    old_date = m["log_date"]
    eaten_at, log_date = m["eaten_at"], old_date
    if date or time:
        dt, log_date = timeutil.resolve_eaten_at(
            date or old_date, time or datetime.fromisoformat(m["eaten_at"]).strftime("%H:%M"),
            None, _settings()["day_rollover_hour"])
        eaten_at = dt.isoformat(timespec="seconds")
    conn().execute(
        "UPDATE meals SET log_date = ?, eaten_at = ?, meal_type = COALESCE(?, meal_type), "
        "description = COALESCE(?, description), notes = COALESCE(?, notes) WHERE id = ?",
        (log_date, eaten_at, meal_type, description, notes, meal_id))
    out = {"meal": _meal(meal_id), "budget": budget.get_budget(conn(), log_date)}
    if old_date != log_date:
        out["previous_day_budget"] = budget.get_budget(conn(), old_date)
    return out


@tool()
def update_item(item_id: int, name: str | None = None, quantity: str | None = None,
                calories: NonNeg = None, protein_g: NonNeg = None,
                carbs_g: NonNeg = None, fat_g: NonNeg = None,
                fibre_g: NonNeg = None,
                confidence: Literal["low", "medium", "high"] | None = None,
                source: Literal["estimate", "label", "manual"] | None = None,
                scale: Annotated[float | None, Field(gt=0, description="multiply all nutrition values, e.g. 0.5 for 'I only had half'")] = None) -> str:
    """Edit one item. Fields left out stay as they are; `scale` is applied after any new values."""
    it = dict(_row("items", item_id))
    given = {"name": name, "quantity": quantity, "calories": calories, "protein_g": protein_g, "carbs_g": carbs_g,
             "fat_g": fat_g, "fibre_g": fibre_g, "confidence": confidence, "source": source}
    it |= {k: v for k, v in given.items() if v is not None}
    if scale is not None:
        it |= {n: it[n] * scale for n in NUTRIENTS if it[n] is not None}
    cols = list(given)
    conn().execute(f"UPDATE items SET {', '.join(c + ' = ?' for c in cols)} WHERE id = ?",
                   [it[c] for c in cols] + [item_id])
    meal = _meal(it["meal_id"])
    return {"meal": meal, "budget": budget.get_budget(conn(), meal["log_date"])}


@tool(destructive_hint=True)
def delete_meal(meal_id: int) -> str:
    """Delete a meal and all its items."""
    day = _row("meals", meal_id)["log_date"]
    conn().execute("DELETE FROM meals WHERE id = ?", (meal_id,))
    return {"deleted_meal": meal_id, "budget": budget.get_budget(conn(), day)}


@tool(destructive_hint=True)
def delete_item(item_id: int) -> str:
    """Delete one item. Deleting a meal's last item deletes the meal."""
    meal_id = _row("items", item_id)["meal_id"]
    day = _row("meals", meal_id)["log_date"]
    with db.transaction(conn()):
        conn().execute("DELETE FROM items WHERE id = ?", (item_id,))
        left = conn().execute("SELECT count(*) FROM items WHERE meal_id = ?", (meal_id,)).fetchone()[0]
        if not left:
            conn().execute("DELETE FROM meals WHERE id = ?", (meal_id,))
    out = {"deleted_item": item_id, "budget": budget.get_budget(conn(), day)}
    out |= {"meal": _meal(meal_id)} if left else {"deleted_meal": meal_id}
    return out


# --- saved foods -------------------------------------------------------------

def _food_out(f: sqlite3.Row) -> dict:
    out = {k: f[k] for k in f.keys() if k not in ("created_at", "updated_at")}
    out["aliases"] = [r[0] for r in conn().execute(
        "SELECT alias FROM saved_food_aliases WHERE food_id = ? ORDER BY alias", (f["id"],))]
    return out


@tool()
def save_food(name: str, serving: str, calories: Annotated[float, Field(ge=0)], protein_g: Annotated[float, Field(ge=0)],
              carbs_g: Annotated[float, Field(ge=0)], fat_g: Annotated[float, Field(ge=0)], fibre_g: NonNeg = None,
              aliases: list[str] | None = None, notes: str | None = None) -> str:
    """Create or update a saved food (values per serving). Giving aliases replaces the existing ones.
    Past items logged from it keep their values."""
    now_s = timeutil.now().isoformat(timespec="seconds")
    c = conn()
    with db.transaction(c):
        clash = c.execute("SELECT 1 FROM saved_food_aliases WHERE alias = ? AND food_id IS NOT "
                             "(SELECT id FROM saved_foods WHERE name = ?)", (name, name)).fetchone()
        if clash:
            raise ValueError(f"{name!r} is already an alias of another saved food")
        c.execute(
            "INSERT INTO saved_foods (name, serving, calories, protein_g, carbs_g, fat_g, fibre_g, notes, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET serving = excluded.serving, "
            "calories = excluded.calories, protein_g = excluded.protein_g, carbs_g = excluded.carbs_g, "
            "fat_g = excluded.fat_g, fibre_g = excluded.fibre_g, notes = COALESCE(excluded.notes, notes), "
            "updated_at = excluded.updated_at",
            (name, serving, calories, protein_g, carbs_g, fat_g, fibre_g, notes, now_s, now_s))
        f = c.execute("SELECT * FROM saved_foods WHERE name = ?", (name,)).fetchone()
        if aliases is not None:
            c.execute("DELETE FROM saved_food_aliases WHERE food_id = ?", (f["id"],))
            for a in dict.fromkeys(a.strip() for a in aliases if a.strip()):
                if a.lower() == f["name"].lower():
                    continue
                if c.execute("SELECT 1 FROM saved_foods WHERE name = ?", (a,)).fetchone():
                    raise ValueError(f"alias {a!r} is already the name of another saved food")
                try:
                    c.execute("INSERT INTO saved_food_aliases VALUES (?, ?)", (a, f["id"]))
                except sqlite3.IntegrityError:
                    raise ValueError(f"alias {a!r} already belongs to another saved food") from None
    return {"saved_food": _food_out(f)}


@tool(read_only_hint=True)
def list_saved_foods(query: str | None = None) -> str:
    """Saved foods (values are per serving), optionally filtered by a substring of the name or an alias."""
    rows = conn().execute(
        "SELECT * FROM saved_foods WHERE ?1 IS NULL OR name LIKE '%' || ?1 || '%' OR id IN "
        "(SELECT food_id FROM saved_food_aliases WHERE alias LIKE '%' || ?1 || '%') ORDER BY name", (query,))
    return {"saved_foods": [_food_out(f) for f in rows]}


@tool(destructive_hint=True)
def delete_saved_food(name: str) -> str:
    """Delete a saved food (by name or alias). Past items keep their values."""
    f = _find_food(name)
    if f is None:
        raise ValueError(f"no saved food called {name!r}")
    conn().execute("DELETE FROM saved_foods WHERE id = ?", (f["id"],))
    return {"deleted_saved_food": f["name"]}


# --- reading -----------------------------------------------------------------

@tool(read_only_hint=True)
def get_budget(date: str | None = None) -> str:
    """Calorie budget: daily remaining, pace (today only), macros, water and the weekly budget."""
    return budget.get_budget(conn(), date and timeutil.parse_date(date).isoformat())


@tool(read_only_hint=True)
def get_day(date: str | None = None) -> str:
    """All meals for a diary day with their items and totals, plus the budget."""
    b = budget.get_budget(conn(), date and timeutil.parse_date(date).isoformat())
    ids = [r[0] for r in conn().execute("SELECT id FROM meals WHERE log_date = ? ORDER BY eaten_at", (b["date"],))]
    meals = [_meal(i) for i in ids]
    day = conn().execute("SELECT excluded, note FROM days WHERE log_date = ?", (b["date"],)).fetchone()
    return {"date": b["date"], "meals": meals, "totals": _totals([m["totals"] for m in meals]),
            "excluded": bool(day and day["excluded"]), "day_note": day and day["note"], "budget": b}


@tool(read_only_hint=True)
def get_summary(days: Annotated[int, Field(ge=1, le=366)] = 7, start: str | None = None, end: str | None = None) -> str:
    """Per-day rows (target, status), averages and hit rate over the counted days (not today, not empty,
    not excluded), weight trend, and the maintenance estimate once there's enough data.
    Covers the last `days` days, or `start` to `end`."""
    if bool(start) != bool(end):
        raise ValueError("give both start and end, or neither")
    if start:
        start, end = timeutil.parse_date(start).isoformat(), timeutil.parse_date(end).isoformat()
        if start > end:
            raise ValueError("start is after end")
    else:
        t = timeutil.parse_date(timeutil.today(_settings()["day_rollover_hour"]))
        start, end = (t - timedelta(days=days - 1)).isoformat(), t.isoformat()
    return stats.summary(conn(), start, end)


@tool(read_only_hint=True)
def search_meals(query: str, limit: Annotated[int, Field(ge=1, le=100)] = 20) -> str:
    """Meals whose description, notes or item names contain `query`, newest first."""
    like = f"%{query}%"
    ids = [r[0] for r in conn().execute(
        "SELECT id FROM meals WHERE description LIKE ?1 OR notes LIKE ?1 OR id IN "
        "(SELECT meal_id FROM items WHERE name LIKE ?1) ORDER BY eaten_at DESC LIMIT ?2", (like, limit))]
    return {"meals": [_meal(i) for i in ids]}


# --- settings ----------------------------------------------------------------

def _targets_today():
    return dict(db.target_for(conn(), timeutil.today(_settings()["day_rollover_hour"])))


@tool(read_only_hint=True)
def get_settings() -> str:
    """Targets in effect today, the target history, and the other settings."""
    history = [dict(r) for r in conn().execute("SELECT * FROM targets ORDER BY effective_from")]
    return {"targets": _targets_today(), "target_history": history, "settings": _settings()}


@tool(idempotent_hint=True)
def set_targets(calories: Positive = None, protein_g: NonNeg = None,
                carbs_g: NonNeg = None, fat_g: NonNeg = None,
                fibre_g: NonNeg = None, water_ml: Annotated[int | None, Field(ge=0)] = None,
                effective_from: str | None = None, note: str | None = None) -> str:
    """Create a new target version from `effective_from` (default today). Fields left out carry over."""
    day = timeutil.parse_date(effective_from).isoformat() if effective_from \
        else timeutil.today(_settings()["day_rollover_hour"])
    cur = dict(db.target_for(conn(), day))
    given = {"calories": calories, "protein_g": protein_g, "carbs_g": carbs_g, "fat_g": fat_g,
             "fibre_g": fibre_g, "water_ml": water_ml}
    row = {k: v if v is not None else cur[k] for k, v in given.items()} | {"effective_from": day, "note": note}
    cols = list(row)
    conn().execute(
        f"INSERT INTO targets ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
        f"ON CONFLICT(effective_from) DO UPDATE SET {', '.join(f'{c} = excluded.{c}' for c in cols)}",
        [row[c] for c in cols])
    return {"targets": row, "budget": budget.get_budget(conn())}


@tool(idempotent_hint=True)
def update_settings(goal_mode: Literal["gain", "maintain", "lose"] | None = None,
                    goal_weight_kg: Annotated[float | None, Field(gt=20, lt=400)] = None,
                    goal_date: str | None = None, goal_start_date: str | None = None,
                    tolerance_pct: Annotated[float | None, Field(ge=0, le=50)] = None,
                    day_rollover_hour: Annotated[int | None, Field(ge=0, le=12)] = None,
                    eating_start: str | None = None, eating_end: str | None = None,
                    week_start: Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
                                        "sunday"] | None = None,
                    energy_unit: Literal["kcal", "kJ"] | None = None,
                    kcal_per_kg: Positive = None,
                    meal_windows: dict[Literal["breakfast", "lunch", "dinner"],
                                       Annotated[list[Annotated[float, Field(ge=0, le=24)]],
                                                 Field(min_length=2, max_length=2)]] | None = None,
                    setup_done: bool | None = None) -> str:
    """Change settings. Only the keys given are changed. Targets are set with set_targets."""
    given = {k: v for k, v in locals().items() if v is not None}
    for k in ("goal_date", "goal_start_date"):
        if k in given:
            given[k] = timeutil.parse_date(given[k]).isoformat()
    for k in ("eating_start", "eating_end"):
        if k in given:
            given[k] = timeutil.parse_time(given[k]).strftime("%H:%M")
    merged = _settings() | given
    if merged["eating_start"] >= merged["eating_end"]:
        raise ValueError("eating_start must be before eating_end")
    if meal_windows:
        merged["meal_windows"] = _settings()["meal_windows"] | meal_windows
        given["meal_windows"] = merged["meal_windows"]
        if any(a >= b for a, b in merged["meal_windows"].values()):
            raise ValueError("each meal window must be [start_hour, end_hour] with start < end")
    if not given:
        raise ValueError("no settings given")
    conn().executemany("INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                       [(k, json.dumps(v)) for k, v in given.items()])
    return {"updated": sorted(given), "settings": _settings()}


@tool(idempotent_hint=True)
def mark_day(date: str, excluded: bool | None = None, note: str | None = None) -> str:
    """Mark a diary day as excluded from stats (an incomplete log) or not, and/or attach a note."""
    day = timeutil.parse_date(date).isoformat()
    conn().execute("INSERT INTO days (log_date, excluded, note) VALUES (?, COALESCE(?, 0), ?) ON CONFLICT(log_date) "
                   "DO UPDATE SET excluded = COALESCE(?, excluded), note = COALESCE(?, note)",
                   (day, excluded, note, excluded, note))
    return {"day": dict(conn().execute("SELECT * FROM days WHERE log_date = ?", (day,)).fetchone()),
            "budget": budget.get_budget(conn(), day)}


def main():
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)  # stdout belongs to MCP
    conn()
    if config.DASHBOARD:
        from . import dashboard
        dashboard.start_in_background()
    mcp.run()


if __name__ == "__main__":
    main()
