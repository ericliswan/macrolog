import functools
import json
import logging
import sqlite3
import sys
from datetime import datetime
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from . import budget, db, timeutil

INSTRUCTIONS = """\
Macrolog is my food diary. You estimate calories and macros; the server stores them and does the maths.
- Split a meal into items, each with its own estimate, and log the whole meal in one log_meal call.
- If a portion is ambiguous and makes a big difference ("some pasta"), ask one short question. Otherwise assume a typical portion and say what you assumed.
- Always fill in calories, protein, carbs and fat. Fill in fibre when reasonable, and set confidence.
- Australian and NZ labels list energy in kJ: convert to kcal (divide by 4.184) before logging, and use source "label" for values read from a label or a photo of one.
- Pass my original wording as description.
- For "just now", leave out date and time. Otherwise pass date (the diary day) and/or time (HH:MM). Every response includes `now`, the server's local time; work from that.
- After logging or editing, reply briefly: what was logged and its totals, then one budget line, e.g. "1,350 kcal and 62 g protein left today, ~500 behind pace". When goal_mode is gain, never present going over target as a bad thing.
- "How much have I got left?" -> get_budget.
"""

mcp = MCPServer("macrolog", instructions=INSTRUCTIONS)
_conn: sqlite3.Connection | None = None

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


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = db.connect()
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
    """Register a tool: compact JSON out, `now` added, anticipated errors shown to Claude."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                result = fn(*args, **kwargs)
            except (ValueError, sqlite3.IntegrityError) as e:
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


def _insert_items(meal_id: int, items: list[Item]):
    conn().executemany(
        "INSERT INTO items (meal_id, name, quantity, calories, protein_g, carbs_g, fat_g, fibre_g, source, confidence) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(meal_id, i.name, i.quantity, i.calories, i.protein_g, i.carbs_g, i.fat_g, i.fibre_g, i.source, i.confidence)
         for i in items])


# --- logging -----------------------------------------------------------------

@tool()
def log_meal(items: list[Item], description: str, meal_type: MealType | None = None,
             date: str | None = None, time: str | None = None, notes: str | None = None) -> str:
    """Log a meal as a list of items with their estimated nutrition. Returns the meal and the updated budget."""
    if not items:
        raise ValueError("a meal needs at least one item")
    s = _settings()
    eaten_at, log_date = timeutil.resolve_eaten_at(date, time, meal_type, s["day_rollover_hour"])
    meal_type = meal_type or timeutil.infer_meal_type(eaten_at, s["meal_windows"])
    with db.transaction(conn()):
        meal_id = conn().execute(
            "INSERT INTO meals (log_date, eaten_at, meal_type, description, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (log_date, eaten_at.isoformat(timespec="seconds"), meal_type, description, notes,
             timeutil.now().isoformat(timespec="seconds"))).lastrowid
        _insert_items(meal_id, items)
    return {"meal": _meal(meal_id), "budget": budget.get_budget(conn(), log_date)}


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
    return {"date": b["date"], "meals": meals, "totals": _totals([m["totals"] for m in meals]), "budget": b}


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


def main():
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)  # stdout belongs to MCP
    conn()
    mcp.run()


if __name__ == "__main__":
    main()
