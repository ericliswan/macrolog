"""Fill a separate demo database with ~60 days of fake meals and weigh-ins, for checking the dashboard by eye.

    python scripts/seed_demo.py [path]          # default ~/.macrolog/demo.db
    MACROLOG_DB=~/.macrolog/demo.db MACROLOG_PORT=8799 macrolog-dash
"""
import os
import random
import sys
from datetime import date, timedelta
from pathlib import Path

REAL = Path("~/.macrolog/macrolog.db").expanduser()
path = Path(sys.argv[1] if len(sys.argv) > 1 else "~/.macrolog/demo.db").expanduser().resolve()
if path == REAL.resolve() or path.exists():
    sys.exit(f"refusing to write to {path}: it is the real database or already exists (delete it first)")
os.environ["MACROLOG_DB"] = str(path)

from macrolog import mcp_server as t, timeutil  # noqa: E402  (reads MACROLOG_DB on import)

DAYS = 60
MEALS = {  # (name, quantity, kcal, protein, carbs, fat)
    "breakfast": [("Oats with banana and peanut butter", "1 bowl", 620, 20, 85, 22),
                  ("Eggs on toast", "3 eggs, 2 slices", 540, 30, 38, 28),
                  ("Greek yoghurt and granola", "250 g", 480, 28, 55, 15)],
    "lunch": [("Chicken burrito", "1 large", 950, 48, 110, 32), ("Ham and cheese toastie", "2", 820, 42, 70, 38),
              ("Sushi", "12 pieces", 700, 28, 115, 12), ("Pad thai", "1 plate", 900, 32, 120, 30)],
    "dinner": [("Spaghetti bolognese", "1 big plate", 1050, 50, 125, 34), ("Chicken, rice and broccoli", "1 plate", 850, 60, 105, 18),
               ("Steak and potatoes", "300 g steak", 1150, 75, 70, 60), ("Beef stir fry with noodles", "1 plate", 980, 52, 110, 34)],
    "snack": [("Protein bar", "1 bar", 220, 20, 22, 8), ("Apple", "1 medium", 95, 0.5, 25, 0.3),
              ("Toast with butter", "2 slices", 300, 8, 36, 13), ("Chocolate milk", "500 ml", 380, 18, 55, 9)],
}
TIMES = {"breakfast": "07:45", "lunch": "12:30", "dinner": "19:00", "snack": "15:30"}

random.seed(7)
today = date.fromisoformat(timeutil.today(3))
start = today - timedelta(days=DAYS)
t.update_settings(goal_mode="gain", goal_weight_kg=70, goal_date=(today + timedelta(days=90)).isoformat(),
                  goal_start_date=start.isoformat())
t.set_targets(calories=3000, protein_g=140, carbs_g=380, fat_g=95, water_ml=3000, effective_from=start.isoformat())
t.set_targets(calories=3200, protein_g=150, carbs_g=400, fat_g=100, water_ml=3000,
              effective_from=(today - timedelta(days=20)).isoformat(), note="trend was flat")
t.save_food(name="Protein shake", serving="1 scoop in 300 ml milk", calories=320, protein_g=37, carbs_g=17, fat_g=11,
            aliases=["my shake"])

for i in range(DAYS, -1, -1):
    d = (start + timedelta(days=DAYS - i)).isoformat()
    if random.random() < 0.05:
        continue  # forgot to log
    for mt, options in MEALS.items():
        if i == 0 and TIMES[mt] > timeutil.now().strftime("%H:%M"):
            continue  # today is still in progress
        name, qty, kcal, p, c, f = random.choice(options)
        k = random.uniform(0.8, 1.25)
        item = {"name": name, "quantity": qty, "calories": round(kcal * k), "protein_g": round(p * k, 1),
                "carbs_g": round(c * k, 1), "fat_g": round(f * k, 1), "confidence": random.choice(["medium", "high", "low"])}
        items = [item] + ([{"saved_food": "Protein shake", "servings": 1}] if mt == "breakfast" and random.random() < 0.6 else [])
        t.log_meal(items=items, description=name.lower(), meal_type=mt, date=d, time=TIMES[mt], allow_duplicate=True)
    if random.random() < 0.7:
        t.log_weight(kg=round(60 + (DAYS - i) * 0.025 + random.uniform(-0.5, 0.5), 1), date=d)
    t.log_water(ml=random.choice([1500, 2000, 2500, 3000]), date=d, time="18:00")

t.mark_day(date=(today - timedelta(days=9)).isoformat(), excluded=True, note="travel day, didn't log dinner")
print(f"demo data written to {path}")
