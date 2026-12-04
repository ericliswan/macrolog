import pytest
from starlette.testclient import TestClient

from macrolog import dashboard
from macrolog import mcp_server as s
from macrolog.mcp_server import Item

ORIGIN = {"origin": "http://127.0.0.1:8765"}


@pytest.fixture
def client(conn, monkeypatch):
    monkeypatch.setattr(s, "_conn", conn)
    return TestClient(dashboard.create_app(8765), base_url="http://127.0.0.1:8765")


def test_host_allowlist(client):
    assert client.get("/api/rev").status_code == 200
    assert client.get("/api/rev", headers={"host": "localhost:8765"}).status_code == 200
    assert client.get("/api/rev", headers={"host": "evil.example:8765"}).status_code == 403
    assert client.get("/api/rev", headers={"host": "127.0.0.1:9999"}).status_code == 403


def test_writes_need_json_and_origin(client):
    body = {"calories": 3300}
    assert client.post("/api/targets", json=body).status_code == 403  # no Origin
    assert client.post("/api/targets", json=body, headers={"origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/targets", content="calories=3300", headers=ORIGIN | {
        "content-type": "application/x-www-form-urlencoded"}).status_code == 415
    r = client.post("/api/targets", json=body, headers=ORIGIN)
    assert r.status_code == 200 and r.json()["targets"]["calories"] == 3300
    assert "access-control-allow-origin" not in r.headers


def test_reads_and_validation(client):
    rev = client.get("/api/rev").json()["rev"]
    meal = s.log_meal(items=[Item(name="toast", calories=200, protein_g=6, carbs_g=30, fat_g=5)], description="toast")
    assert client.get("/api/rev").json()["rev"] > rev
    day = client.get("/api/day").json()
    assert day["totals"]["calories"] == 200 and day["streak"] == 1
    assert client.get("/api/budget").json()["daily"]["eaten"] == 200
    assert client.get("/api/range?days=all").json()["days"][-1]["calories"] == 200
    assert client.get("/api/range?days=7").json()["days"][-1]["in_progress"]
    assert client.get("/api/day?date=nope").status_code == 400
    r = client.post("/api/weights", json={"kg": -3}, headers=ORIGIN)
    assert r.status_code == 400 and "greater than" in r.json()["error"]
    assert client.post("/api/weights", json=[1], headers=ORIGIN).status_code == 400
    r = client.put("/api/settings", json={"goal_mode": "lose", "bogus": 1}, headers=ORIGIN)
    assert r.status_code == 400


def test_mark_day_and_delete(client):
    import json
    meal = json.loads(s.log_meal(items=[Item(name="toast", calories=200, protein_g=6, carbs_g=30, fat_g=5)],
                                 description="toast"))["meal"]
    r = client.post(f"/api/days/{meal['log_date']}", json={"excluded": True}, headers=ORIGIN)
    assert r.json()["day"]["excluded"] == 1
    assert client.get(f"/api/day?date={meal['log_date']}").json()["excluded"] is True
    r = client.request("DELETE", f"/api/items/{meal['items'][0]['id']}", headers=ORIGIN | {"content-type": "application/json"})
    assert r.json()["deleted_meal"] == meal["id"]
    assert client.request("DELETE", "/api/meals/999", headers=ORIGIN | {"content-type": "application/json"}).status_code == 400


def test_weight_chart_and_top_foods(client):
    s.log_meal(items=[Item(name="toast", calories=200, protein_g=6, carbs_g=30, fat_g=5)], description="toast")
    s.log_weight(kg=60)
    rng = client.get("/api/range?days=7").json()
    q = f"?start={rng['start']}&end={rng['end']}"
    assert list(client.get("/api/weights" + q).json()["weigh_ins"].values()) == [60]
    assert client.get("/api/top-foods" + q).json()[0]["name"] == "toast"
    assert client.get("/api/top-foods?start=nope&end=x").status_code == 400


def test_export_csv(client):
    s.log_meal(items=[Item(name="toast, buttered", calories=200, protein_g=6, carbs_g=30, fat_g=5)], description="toast")
    r = client.get("/api/export.csv?table=items")
    assert r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
    lines = r.text.splitlines()
    assert lines[0].startswith("log_date,eaten_at") and '"toast, buttered"' in lines[1]
    assert client.get("/api/export.csv?table=targets").text.count("\n") == 2
    assert client.get("/api/export.csv?table=settings").status_code == 400


def test_manual_entry_quick_add_and_edit(client):
    s.save_food(name="Shake", serving="1 scoop", calories=120, protein_g=24, carbs_g=3, fat_g=1)
    assert client.get("/api/saved-foods").json()["saved_foods"][0]["name"] == "Shake"
    item = {"name": "rice", "quantity": "1 cup", "calories": 200, "protein_g": 4, "carbs_g": 44, "fat_g": 0,
            "source": "manual"}
    meal = client.post("/api/meals", json={"description": "rice", "items": [item]}, headers=ORIGIN).json()["meal"]
    r = client.post(f"/api/meals/{meal['id']}/items", json={"items": [{"saved_food": "shake", "servings": 2}]},
                    headers=ORIGIN).json()
    assert r["meal"]["totals"]["calories"] == 440
    item_id = meal["items"][0]["id"]
    r = client.patch(f"/api/items/{item_id}", json={"calories": 250}, headers=ORIGIN).json()
    assert r["meal"]["totals"]["calories"] == 490
    assert client.patch(f"/api/items/{item_id}", json={"calories": -1}, headers=ORIGIN).status_code == 400
    assert client.post("/api/meals", json={"description": "x", "items": []}, headers=ORIGIN).status_code == 400
