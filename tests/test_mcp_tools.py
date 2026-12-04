import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp.server.mcpserver.exceptions import ToolError

from macrolog import mcp_server as s
from macrolog.mcp_server import Item


@pytest.fixture(autouse=True)
def use_test_db(conn, monkeypatch):
    monkeypatch.setattr(s, "_conn", conn)


def call(fn, **kw):
    return json.loads(fn(**kw))


def weetbix(**kw):
    return Item(**{"name": "Weet-Bix", "quantity": "2 biscuits", "calories": 134, "protein_g": 4.5,
                   "carbs_g": 22.6, "fat_g": 0.6, **kw})


def test_log_meal_and_budget():
    r = call(s.log_meal, items=[weetbix(), Item(name="milk", calories=130, protein_g=8.5, carbs_g=12, fat_g=5)],
             description="weetbix with milk", meal_type="breakfast")
    assert "now" in r
    assert r["meal"]["totals"]["calories"] == 264
    assert len(r["meal"]["items"]) == 2 and "fibre_g" not in r["meal"]["items"][0]  # nulls dropped
    assert r["budget"]["daily"]["remaining"] == 3200 - 264
    day = call(s.get_day)
    assert [m["id"] for m in day["meals"]] == [r["meal"]["id"]]


def test_infers_meal_type_from_time():
    r = call(s.log_meal, items=[weetbix()], description="x", date="2026-12-01", time="12:15")
    assert (r["meal"]["meal_type"], r["meal"]["log_date"]) == ("lunch", "2026-12-01")


def test_update_item_scale_and_delete_last_item():
    r = call(s.log_meal, items=[weetbix()], description="x")
    item_id = r["meal"]["items"][0]["id"]
    r = call(s.update_item, item_id=item_id, scale=0.5)
    assert r["meal"]["items"][0]["calories"] == 67
    r = call(s.delete_item, item_id=item_id)
    assert "deleted_meal" in r and r["budget"]["daily"]["eaten"] == 0
    with pytest.raises(ToolError, match="no meal"):
        s.delete_meal(meal_id=r["deleted_meal"])


def test_update_meal_moves_day():
    r = call(s.log_meal, items=[weetbix()], description="x", date="2026-12-01", time="19:00")
    r = call(s.update_meal, meal_id=r["meal"]["id"], date="2026-12-02")
    assert r["meal"]["log_date"] == "2026-12-02" and r["meal"]["eaten_at"].startswith("2026-12-02T19:00")
    assert r["previous_day_budget"]["daily"]["eaten"] == 0


def test_set_targets_carries_over():
    call(s.set_targets, protein_g=160, effective_from="2030-01-01")
    r = call(s.set_targets, calories=3400, effective_from="2030-01-10", note="stalled")
    assert r["targets"]["protein_g"] == 160 and r["targets"]["calories"] == 3400
    hist = call(s.get_settings)["target_history"]
    assert [h["calories"] for h in hist][-2:] == [3200, 3400]


def test_bad_date_is_clear_error():
    with pytest.raises(ToolError, match="expected YYYY-MM-DD"):
        s.get_day(date="tomorrow")


def test_stdio_end_to_end(tmp_path):
    exe = Path(sys.executable).parent / "macrolog-mcp"
    params = StdioServerParameters(command=str(exe), env={**os.environ, "MACROLOG_DB": str(tmp_path / "e2e.db"),
                                                                "MACROLOG_DASHBOARD": "0"})

    async def run():
        async with Client(params) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            assert {"log_meal", "get_budget", "set_targets", "delete_item"} <= names
            ok = await c.call_tool("log_meal", {"description": "toast", "items": [
                {"name": "toast", "calories": 100, "protein_g": 3, "carbs_g": 18, "fat_g": 1}]})
            assert not ok.is_error and json.loads(ok.content[0].text)["budget"]["daily"]["eaten"] == 100
            bad = await c.call_tool("log_meal", {"description": "x", "items": [
                {"name": "x", "calories": -5, "protein_g": 0, "carbs_g": 0, "fat_g": 0}]})
            assert bad.is_error

    asyncio.run(run())


# --- M2: saved foods, warnings, duplicate guard ---------------------------------

from macrolog.mcp_server import SavedRef


def shake(**kw):
    return call(s.save_food, **{"name": "Protein shake", "serving": "1 shake", "calories": 400, "protein_g": 40,
                                "carbs_g": 40, "fat_g": 8, "aliases": ["usual shake", "shake"], **kw})


def test_saved_food_create_update_and_aliases():
    f = shake()["saved_food"]
    assert f["aliases"] == ["shake", "usual shake"]
    f2 = shake(calories=450, aliases=["my shake"], name="protein SHAKE")["saved_food"]  # same food, case-insensitive
    assert (f2["id"], f2["name"], f2["calories"], f2["aliases"]) == (f["id"], "Protein shake", 450, ["my shake"])
    assert [x["name"] for x in call(s.list_saved_foods, query="my sh")["saved_foods"]] == ["Protein shake"]
    with pytest.raises(ToolError, match="already"):
        call(s.save_food, name="Oats", serving="50 g", calories=190, protein_g=6, carbs_g=33, fat_g=3.5,
             aliases=["my shake"])
    with pytest.raises(ToolError, match="alias"):
        call(s.save_food, name="my shake", serving="x", calories=1, protein_g=0, carbs_g=0, fat_g=0)


def test_log_saved_food_scaled_and_delete_keeps_items():
    shake()
    r = call(s.log_meal, items=[SavedRef(saved_food="usual shake", servings=1.5), weetbix()], description="shake")
    it = r["meal"]["items"][0]
    assert (it["name"], it["quantity"], it["calories"], it["source"]) == ("Protein shake", "1.5 × 1 shake", 600, "saved_food")
    with pytest.raises(ToolError, match="close matches: protein shake"):
        s.log_meal(items=[SavedRef(saved_food="protein shak")], description="x")
    call(s.delete_saved_food, name="shake")
    it = call(s.get_day)["meals"][0]["items"][0]
    assert it["calories"] == 600 and "saved_food_id" not in it


def test_add_items_and_warnings():
    r = call(s.log_meal, items=[Item(name="milk", calories=130, protein_g=8.5, carbs_g=12, fat_g=5)], description="x")
    assert "warnings" not in r
    r = call(s.add_items, meal_id=r["meal"]["id"],
             items=[Item(name="beer", calories=150, protein_g=1, carbs_g=12, fat_g=0),
                    Item(name="feast", calories=3500, protein_g=150, carbs_g=400, fat_g=145)])
    assert len(r["meal"]["items"]) == 3
    assert [w.split(":")[0] for w in r["warnings"]] == ["beer", "feast"]


def test_duplicate_guard():
    a = call(s.log_meal, items=[weetbix()], description="x")
    b = call(s.log_meal, items=[weetbix()], description="x again")
    assert b["meal"]["id"] == a["meal"]["id"] and b["warnings"][0].startswith("possible_duplicate")
    c = call(s.log_meal, items=[weetbix()], description="x again", allow_duplicate=True)
    assert c["meal"]["id"] != a["meal"]["id"] and c["budget"]["daily"]["eaten"] == 268


# --- M2: weight, water, days, settings, summary, search -------------------------

def test_log_weight_replaces_same_day():
    call(s.log_weight, kg=60, date="2026-12-01")
    r = call(s.log_weight, kg=60.4, date="2026-12-03")
    assert r["change_since_last"] == {"kg": 0.4, "since": "2026-12-01"}
    r = call(s.log_weight, kg=60.6, date="2026-12-03", note="after breakfast")
    assert r["trend_kg"] == 60.3 and r["kg_to_goal"] == 9.7
    assert s.conn().execute("SELECT count(*) FROM weights").fetchone()[0] == 2


def test_log_water():
    call(s.set_targets, water_ml=3000)
    call(s.log_water, ml=500)
    r = call(s.log_water, ml=250)
    assert r["water"] == {"ml": 750, "target": 3000, "remaining": 2250}


def test_mark_day_and_update_settings():
    r = call(s.mark_day, date="2026-12-01", excluded=True)
    assert r["day"]["excluded"] == 1
    r = call(s.mark_day, date="2026-12-01", note="forgot lunch")
    assert (r["day"]["excluded"], r["day"]["note"]) == (1, "forgot lunch")
    r = call(s.update_settings, goal_mode="maintain", eating_end="23:30", meal_windows={"lunch": [11, 15]})
    assert r["settings"]["goal_mode"] == "maintain" and r["settings"]["eating_end"] == "23:30"
    assert r["settings"]["meal_windows"] == {"breakfast": [4, 11], "lunch": [11, 15], "dinner": [16, 22]}
    assert call(s.update_settings, setup_done=True)["settings"]["setup_done"] is True
    with pytest.raises(ToolError, match="eating_start"):
        s.update_settings(eating_end="06:00")
    with pytest.raises(ToolError, match="no settings"):
        s.update_settings()


def test_get_summary_and_search():
    call(s.log_meal, items=[weetbix()], description="brekkie", date="2026-12-01")
    call(s.log_meal, items=[Item(name="pad thai", calories=800, protein_g=30, carbs_g=100, fat_g=30)],
         description="dinner at Thai Palace", date="2026-12-02")
    r = call(s.get_summary, start="2026-12-01", end="2026-12-02")
    assert [d["calories"] for d in r["days"]] == [134, 800]
    assert len(call(s.get_summary, days=3)["days"]) == 3
    assert [m["description"] for m in call(s.search_meals, query="thai")["meals"]] == ["dinner at Thai Palace"]
    assert call(s.search_meals, query="weet-bix")["meals"][0]["description"] == "brekkie"
    with pytest.raises(ToolError, match="both"):
        s.get_summary(start="2026-12-01")
