# Macrolog — Spec

A personal, local-only food tracker. I tell Claude what I ate. Claude estimates the calories and macros and logs them into a local database through an MCP server. A local dashboard shows my calorie budget, trends and progression graphs.

Status: draft v0.2 (4 Dec 2026). Appendix A lists the changes since v0.1.

---

## 1. Goals, non-goals and principles

### Goals
- Log meals by talking to Claude naturally, including by sending photos of meals or nutrition labels.
- See my **calorie budget** at a glance, in both the dashboard and chat: how much I've eaten today and how much I still need to eat.
- Track progress toward a goal: calorie and protein targets, and my body-weight trend toward a goal weight by a goal date.
- Run everything on my laptop. No cloud hosting, no accounts, and no ports open to the network.
- Keep one source of truth: a single SQLite file that the MCP server and the dashboard both use.
- Make corrections easy, through Claude or the dashboard.

### Non-goals (v1)
- Multiple users, auth, remote access, or logging from my phone.
- A native mobile app.
- Barcode scanning. Photos still work: Claude reads the images I attach in chat, so the app never has to process images.
- Micronutrients other than fibre.
- Exercise tracking (see open question 4).

### Principles
- **Consistency matters more than precision.** Claude's estimates are approximate, and restaurant meals can be off by 20–30%. Trends, weekly averages and the maintenance estimate (§7.4) still work as long as I log consistently. Saved foods and label values give exact numbers for staples.
- **Past entries stay as they were logged.** Editing a saved food or changing my targets never rewrites past days.
- **Only MCP messages go to stdout** (see §9).

---

## 2. Architecture

```
┌──────────────────────┐   stdio (MCP)   ┌──────────────────────────────┐
│ Claude desktop app   │ ◄─────────────► │ macrolog-mcp                 │
│ (estimates macros,   │                 │ MCP server; also starts the  │
│  calls tools)        │                 │ dashboard in-process (opt.)  │
└──────────────────────┘                 └──────────────┬───────────────┘
                                                        │
                                                        ▼
                                              ┌───────────────────┐
                                              │ SQLite DB (WAL)   │
                                              │ ~/.macrolog/      │
                                              │   macrolog.db     │
                                              └─────────┬─────────┘
                                                        ▲
┌──────────────────────┐  HTTP (127.0.0.1)  ┌───────────┴──────────┐
│ Browser / installed  │ ◄────────────────► │ dashboard            │
│ app window           │                    │ (Starlette app)      │
└──────────────────────┘                    └──────────────────────┘
```

- **MCP server** (`macrolog-mcp`): the Claude desktop app starts it over stdio, as configured under Settings → Developer → Edit Config. It provides the tools in §6.
- **Dashboard**: a Starlette app on `127.0.0.1:8765` that serves a static frontend and a JSON API. **By default the MCP server also starts the dashboard inside its own process**, so the dashboard is up whenever the Claude desktop app is open. `macrolog-dash` runs it on its own, for when the app is closed. If the port is already taken, the MCP server doesn't start a second copy.
- **Database**: SQLite in WAL mode, so both processes can read and write safely.
- **Claude does all the estimating.** The server stores the data, validates it and does the maths (budget, stats).

Configuration comes from environment variables:

| variable | default | purpose |
|---|---|---|
| `MACROLOG_DB` | `~/.macrolog/macrolog.db` | database path |
| `MACROLOG_PORT` | `8765` | dashboard port |
| `MACROLOG_DASHBOARD` | `1` | set to `0` to stop the MCP server from starting the dashboard |

---

## 3. Tech stack

| Part | Choice | Notes |
|---|---|---|
| Language | Python 3.11+ | |
| MCP | `mcp` Python SDK v2 (`MCPServer`), pinned `mcp>=2,<3` | v2 renamed `FastMCP` to `MCPServer`. Tool annotations use snake_case fields (`read_only_hint`, …) |
| DB | SQLite (stdlib `sqlite3`) | No setup; a single file |
| Web server | Starlette + uvicorn | mcp v2 already depends on both, but they're declared explicitly because the code imports them |
| Frontend | Vanilla HTML/CSS/JS | No build step |
| Charts | Chart.js + `chartjs-adapter-date-fns`, both **vendored** | The time axis needs the date adapter. Vendoring them means the dashboard works offline |
| Packaging | `pyproject.toml` with console scripts | Gives the Claude config an absolute command path |

---

## 4. Data model

### 4.1 Times and days
- Timestamps are stored as ISO-8601 local time **with the UTC offset**, e.g. `2026-12-04T18:05:00+10:00`. For a food diary the local clock time is what matters. The offset keeps entries unambiguous if the laptop's timezone changes, e.g. when travelling from UTC+10 to UTC+13.
- Each meal has a `log_date`: the diary day it counts toward. It's computed from the local time and `day_rollover_hour` when the meal is logged. With the default rollover of 3, a 1 am snack counts toward the previous day. Changing settings later never moves existing meals.
- "Today" means the same thing everywhere: in the dashboard, in the tools and in the budget.

### 4.2 Tables

**`meals`**
| column | type | notes |
|---|---|---|
| id | INTEGER PK | |
| log_date | TEXT (`YYYY-MM-DD`), indexed | the diary day |
| eaten_at | TEXT | local datetime with offset |
| meal_type | TEXT | `breakfast` / `lunch` / `dinner` / `snack`; inferred if not given (§4.3) |
| description | TEXT | my original words, kept so items can be re-estimated |
| notes | TEXT NULL | |
| created_at | TEXT | |

**`items`** (one meal has many items)
| column | type | notes |
|---|---|---|
| id | INTEGER PK | |
| meal_id | INTEGER FK → meals, ON DELETE CASCADE, indexed | |
| name | TEXT | e.g. "Weet-Bix" |
| quantity | TEXT | free text, e.g. "2 biscuits", "250 ml" |
| calories | REAL | kcal (the stored unit) |
| protein_g, carbs_g, fat_g | REAL | |
| fibre_g | REAL NULL | |
| source | TEXT | `estimate` / `saved_food` / `label` / `manual` |
| saved_food_id | INTEGER FK → saved_foods, ON DELETE SET NULL, NULL | used for grouping in stats |
| confidence | TEXT NULL | `low` / `medium` / `high` |

Items keep a copy of their nutrition values, so editing a saved food never changes past meals.

**`saved_foods`** (my regulars)
| column | type | notes |
|---|---|---|
| id | INTEGER PK | |
| name | TEXT UNIQUE COLLATE NOCASE | e.g. "usual shake" |
| serving | TEXT | what one serving is |
| calories, protein_g, carbs_g, fat_g, fibre_g | REAL | per serving (fibre nullable) |
| notes | TEXT NULL | e.g. the ingredients of a recipe |
| created_at, updated_at | TEXT | |

A saved food can be a whole recipe, like my shake, stored as the total per serving.

**`saved_food_aliases`**
| column | type | notes |
|---|---|---|
| alias | TEXT PK COLLATE NOCASE | |
| food_id | INTEGER FK → saved_foods, ON DELETE CASCADE | |

Names and aliases must be unique across all saved foods.

**`targets`** (versioned)
| column | type | notes |
|---|---|---|
| id | INTEGER PK | |
| effective_from | TEXT date, UNIQUE | |
| calories | REAL | |
| protein_g | REAL NULL | |
| carbs_g, fat_g, fibre_g | REAL NULL | optional; if null, the nutrient is tracked but has no budget |
| water_ml | INTEGER NULL | |
| note | TEXT NULL | e.g. "+200 kcal, weight stalled" |

The target for day D is the row with the latest `effective_from` on or before D. Days before the first row use the first row. This way, raising calories partway through doesn't change how earlier days are judged. The first row is created at install with 2,000 kcal and the other fields null.

**`weights`**
| column | type | notes |
|---|---|---|
| id | INTEGER PK | |
| measured_on | TEXT date, UNIQUE | logging again on the same day overwrites |
| kg | REAL | |
| note | TEXT NULL | |

**`water`**
| column | type |
|---|---|
| id | INTEGER PK |
| log_date | TEXT, indexed |
| logged_at | TEXT |
| ml | INTEGER |

**`days`** (only has rows for days with a flag or note)
| column | type | notes |
|---|---|---|
| log_date | TEXT PK | |
| excluded | INTEGER 0/1 | 1 = incomplete log; left out of stats |
| note | TEXT NULL | |

**`settings`** (key/value, not versioned)
| key | default | notes |
|---|---|---|
| goal_mode | `maintain` | `gain` / `maintain` / `lose`; decides what counts as hitting the target (§5.1) |
| goal_weight_kg | null | no goal line or pace until set |
| setup_done | false (new databases) | first-run questions; missing in older databases counts as true |
| goal_date | null | no required pace until set |
| goal_start_date | date of the first weigh-in | where the required-pace line starts |
| tolerance_pct | 10 | |
| day_rollover_hour | 3 | |
| eating_start / eating_end | 07:00 / 22:00 | the eating window used for pace (§5.1) |
| week_start | `monday` | |
| energy_unit | `kcal` | `kcal` or `kJ`; affects display only |
| kcal_per_kg | 7700 | rule-of-thumb energy per kg of body-weight change |
| meal_windows | breakfast 04–11, lunch 11–16, dinner 16–22 | any other time is a snack |

**`meta`**: holds a `rev` integer. Triggers increment it on every insert, update or delete in the data tables, and the dashboard polls it to know when to refresh.

The schema version is tracked with `PRAGMA user_version`, and migrations run at startup.

### 4.3 Meal type inference
If `meal_type` isn't given, it's inferred from `meal_windows` using the time the meal was eaten. Times outside every window become `snack`. Claude passes the meal type explicitly when it's clear, e.g. "for lunch" or "as a snack".

---

## 5. Calorie budget

This is the core feature: at any moment, how much have I eaten, and how much do I still need?

### 5.1 Definitions

**Daily budget**
```
target(d)    = calories of the targets row in effect on day d
eaten(d)     = Σ items.calories for meals with log_date = d
remaining(d) = target(d) − eaten(d)          (negative = over)
progress(d)  = eaten(d) / target(d)
```

**Status**, with tolerance t (default 10%, i.e. 2,880–3,520 kcal for a 3,200 target):
| status | condition |
|---|---|
| under | eaten < target × (1 − t) |
| on target | within ±t of target |
| over | eaten > target × (1 + t) |

Whether a day counts as **hit** depends on `goal_mode`:
- `gain`: on target or over is a hit.
- `maintain`: only on target is a hit.
- `lose`: on target or under is a hit.

Colours follow the same rules, so going over target while gaining is never shown as bad.

**Pace** (today only). This compares what I've eaten with what I'd expect to have eaten by this time of day, using the eating window from `start` to `end`:
```
f          = clamp((now − start) / (end − start), 0, 1)
expected   = target × f
pace_delta = eaten − expected        (+ ahead, − behind)
```
Example: with a 3,200 target and 1,850 eaten at 6 pm, and a 07:00–22:00 window, f = 0.73 and expected ≈ 2,347. That's about **500 kcal behind pace**.

**Macros**: the same remaining and progress numbers for protein, plus carbs, fat and fibre when those targets are set. Water works the same way against its own target.

**Weekly budget**: lets me make up for a low day over the rest of the week.
```
W              = the days of the current week (from week_start), minus excluded days
week_target    = Σ target(d) for d in W
done           = Σ eaten(d) for d in W before today
days_left      = number of days in W from today to the end of the week
per_day_needed = (week_target − done) / days_left
week_remaining = week_target − done − eaten(today)
```
Example: the week starts Monday and today is Thursday. Monday was 2,900, Tuesday 3,300 and Wednesday 2,600, so 8,800 of 22,400 is done. That means **3,400/day is needed from Thursday to Sunday**. With 1,850 eaten today, 11,750 is left for the week.
If today is excluded and it's the last day of the week, `days_left` is 0 and the week shows as closed.

### 5.2 Where it shows up
- **Dashboard** (§7.1): the budget panel is the first thing on the page.
- **Chat**: every tool that changes food data returns the updated budget. Claude ends each log with a one-line budget, e.g. "1,350 kcal and 62 g protein left today, ~500 behind pace". Asking "how much have I got left?" calls `get_budget`.
- **Browser tab title**: "1,350 left · Macrolog", so it's visible without switching to the tab.
- **Units**: shown in kcal or kJ depending on `energy_unit` (1 kcal = 4.184 kJ). Always stored in kcal.

---

## 6. MCP server

### 6.1 Server instructions (sent to Claude)
- If I mention a regular ("my usual shake", or a saved name), look it up with `list_saved_foods` and log it as a saved-food item. The list is short, so fetch it once per conversation and reuse it.
- Split a meal into items, each with its own estimate. Log the whole meal in one `log_meal` call, mixing saved-food items and estimated items.
- If a portion is ambiguous and makes a big difference to the estimate ("some pasta"), ask one short question. Otherwise assume a typical portion and say what was assumed.
- Always fill in calories, protein, carbs and fat. Fill in fibre when reasonable, and set `confidence`.
- On first use (setup_done is false), ask once about the goal and targets and save them, then set setup_done, also if skipped. The dashboard instead opens Settings with a welcome note on first launch; closing it sets setup_done.
- Labels that list energy in kJ (Australia, NZ, much of Europe). Convert to kcal (÷ 4.184) before logging, and use `source: "label"` for values read from a label or a photo of one.
- Set `description` to a short name for the dish ("French toast"), not the ingredients; those are the items.
- For "just now", leave out the date and time. For other times, pass `date` and/or `time`. Every response includes `now` (the server's local time) to work from.
- If a response contains `warnings`, fix the entry or tell me about it.
- After logging or editing, reply briefly: what was logged and its totals, then the budget line. When `goal_mode` is `gain`, don't present going over target as a bad thing.

### 6.2 Tools

**Logging**
| tool | params | returns |
|---|---|---|
| `log_meal` | `items[]`, `description`, `meal_type?`, `date?`, `time?`, `notes?`, `allow_duplicate = false` | the meal with its item ids, totals, warnings, budget |
| `add_items` | `meal_id`, `items[]` | the meal, warnings, budget ("oh, and a Coke with that") |
| `log_weight` | `kg`, `date?`, `note?` | the entry, change since the last weigh-in, trend weight, kg to goal |
| `log_water` | `ml`, `date?`, `time?` | the day's water total vs target |

Each item is either:
- an estimate: `{name, quantity, calories, protein_g, carbs_g, fat_g, fibre_g?, confidence?, source?}`, or
- a saved-food reference: `{saved_food, servings = 1}`. The server looks it up by name or alias and scales the values by the number of servings.

Timing rules:
- No date or time: now.
- Time only: today, or yesterday if that time is still in the future.
- Date only: a default time for the meal type (breakfast 08:00, lunch 12:30, dinner 19:00, snack 15:00).

Validation:
- Negative values are rejected. An unknown saved food is rejected, and the error lists close matches.
- A warning is returned if the calories and the macros disagree by more than 15% (using 4/4/9 kcal per g; alcohol is the usual reason).
- A warning is returned if one item is over 3,000 kcal.
- **Duplicate guard**: if a meal with the same item names was logged in the last 5 minutes, the new one isn't inserted. The response gives the existing meal's id with a `possible_duplicate` warning, unless `allow_duplicate` is true. This protects against a tool call being retried.

**Editing** (all return the updated budget)
| tool | params | notes |
|---|---|---|
| `update_meal` | `meal_id`, `meal_type?`, `date?`, `time?`, `description?`, `notes?` | changing the date or time recomputes `log_date` |
| `update_item` | `item_id`, any item field, `scale?` | `scale` multiplies all nutrition values: "I only had half" → 0.5 |
| `delete_meal` | `meal_id` | |
| `delete_item` | `item_id` | deleting a meal's last item deletes the meal |

**Saved foods**
| tool | params | notes |
|---|---|---|
| `save_food` | `name`, `serving`, `calories`, `protein_g`, `carbs_g`, `fat_g`, `fibre_g?`, `aliases?`, `notes?` | creates or updates |
| `list_saved_foods` | `query?` | |
| `delete_saved_food` | `name` | past items keep their values |

**Reading**
| tool | params | returns |
|---|---|---|
| `get_budget` | `date?` | the §5 numbers: daily, pace (today only), macros, water, weekly |
| `get_day` | `date?` | meals with items, totals, budget |
| `get_summary` | `days = 7`, or `start` + `end` | per-day rows (with target and status), averages, hit rate, weight trend, maintenance estimate once available |
| `search_meals` | `query`, `limit = 20` | matching meals ("what did I have at that Thai place?") |

**Settings and days**
| tool | params | notes |
|---|---|---|
| `get_settings` | — | the targets in effect today, target history, and the other settings |
| `set_targets` | `calories?`, `protein_g?`, `carbs_g?`, `fat_g?`, `fibre_g?`, `water_ml?`, `effective_from = today`, `note?` | creates a new target version; fields left out carry over from the current one |
| `update_settings` | any key in `settings` | |
| `mark_day` | `date`, `excluded?`, `note?` | marks a day as incomplete so it's left out of stats |

### 6.3 Annotations and responses
- Tool annotations:
  - `read_only_hint` on `get_*`, `list_*` and `search_*`.
  - `destructive_hint` on `delete_*`.
  - `idempotent_hint` on `set_targets`, `update_settings`, `mark_day` and `log_weight`.
- Every response includes `now`. Responses are compact JSON, with nulls left out and numbers rounded.
- Errors (unknown id, bad date, failed validation) come back as a clear message, never a stack trace.

---

## 7. Dashboard

A single page with a dark theme. It polls `/api/rev` every 5 s and refetches only when the data has changed. That way, meals logged through Claude appear within seconds, and the charts don't redraw unnecessarily.

**Header**
- A date navigator (← today →) and a date picker.
- My logging streak: consecutive days with at least one meal. An empty today doesn't break the streak until the day ends.
- A settings button.
- A compact **budget strip** showing remaining kcal and protein. It stays pinned to the top while scrolling.

### 7.1 Budget panel (top of the page)
- **Daily budget card**: the equation **Target 3,200 − Food 1,850 = 1,350 left**, a progress ring, and a pace marker with "~500 behind pace" (today only). Past days show their final result instead, e.g. "Finished 140 under".
- **Macro rows**: eaten / target and grams left for protein, plus carbs, fat and fibre if they have targets. Water is shown the same way.
- **Weekly card**: the week's target, how much I've eaten so far, how much is left, and "3,400/day needed Thu–Sun".

### 7.2 Day panel
- Meals grouped by meal type, each showing its time, description and items with macros. Low-confidence estimates are flagged, and items from saved foods or labels are marked.
- Delete buttons need a second click to confirm.
- A toggle: "Exclude this day from stats (incomplete log)".
- In M5: inline editing of items, quick-add from saved foods, and manual item entry.

### 7.3 Trends (range: 7d / 30d / 90d / all)
Days with no meals and excluded days show as gaps, not zeros.
1. **Calories per day**: bars coloured by status (§5.1), the target as a step line (because targets are versioned), and the tolerance band.
2. **Protein per day**: a line with the target.
3. **Macro split**: stacked bars showing calories from protein, carbs and fat each day.
4. **Body weight**: weigh-ins as points, plus:
   - a trend line (each point is the mean of the weigh-ins in the trailing 7 calendar days),
   - the goal line,
   - a dashed required-pace line from the weight on `goal_start_date` to the goal weight on the goal date.
5. **Calories by meal type**: a doughnut chart.

### 7.4 Stats cards (for the selected range)
Averages and hit rates leave out today (still in progress), days with no meals, and excluded days.
- Average calories and average protein.
- Hit rate: days hit ÷ days counted, as a %.
- Weekly change in trend weight, from a straight-line fit over the last 21 days.
- Kg left to goal, the rate needed to reach the goal by the goal date, and the projected goal date at the current rate.
- **Estimated maintenance (TDEE)** and a **suggested target**. These only appear once there are at least 14 counted days and at least 5 weigh-ins in the last 21 days.
```
intake_avg    = mean eaten(d) over the counted days in the last 21
Δtrend        = slope of the straight-line fit through trend weight (last 21 days) × 21   (kg)
maintenance   ≈ intake_avg − Δtrend × kcal_per_kg / 21
required_rate = (goal_weight − current trend weight) / weeks to goal_date   (kg/week)
suggested     = maintenance + required_rate × kcal_per_kg / 7
```
Example: averaging 3,000 kcal while the trend rises 0.6 kg in 21 days gives a maintenance of ≈ 2,780. Needing to gain 0.84 kg/week gives a suggested target of ≈ 3,700.
The maintenance estimate is based on my own logged intake, so a consistent over- or under-estimate by Claude mostly cancels out. In effect, it's "maintenance measured in my own logging units". The card has a "set as target" button, which creates a new target version.

### 7.5 Calendar heatmap
A GitHub-style grid of the last ~6 months. Each cell is coloured by that day's status under `goal_mode`, excluded days are hatched, and today is outlined. Hovering over a cell shows that day's totals, and clicking it opens that day.

### 7.6 Top foods
The most-logged items in the range, with how often each was logged and its average calories. Items are grouped by saved food where possible, otherwise by name (case-insensitive).

### 7.7 Settings
- Targets. Saving creates a new version starting today or on a chosen date. Next to the calorie target, the form shows the calories the macro targets add up to (4P + 4C + 9F), so a mismatch is obvious.
- Goal weight, goal date and goal mode; tolerance; eating window; week start; day rollover; energy unit.
- A quick "log weight" input. Weigh-ins are the one thing worth entering without Claude.

### 7.8 Making it feel like an app
- A web app manifest and icon, so the dashboard can be installed as its own window from Chrome or Edge ("Install app") instead of living in a browser tab.
- In M5: CSV export of meals/items, weights and targets.

### 7.9 JSON API (localhost only)
| method | path | purpose |
|---|---|---|
| GET | `/api/rev` | the change counter |
| GET | `/api/budget?date=` | the §5 numbers |
| GET | `/api/day?date=` | data for the day panel |
| GET | `/api/range?days=` or `?start=&end=` | per-day series and stats |
| GET | `/api/weights` | weigh-ins and trend |
| GET | `/api/heatmap?days=180` | per-day status |
| GET | `/api/top-foods?days=` | top items |
| GET / PUT | `/api/settings` | read or update settings |
| POST | `/api/targets` | create a new target version |
| POST | `/api/weights` | log a weight |
| POST | `/api/days/{date}` | exclude a day or add a note |
| DELETE | `/api/meals/{id}`, `/api/items/{id}` | delete |
| GET | `/api/export.csv?table=` | CSV export (M5) |

The dashboard and the MCP server use the same `db.py`, `budget.py` and `stats.py`, so the numbers in chat and on the dashboard always match.

---

## 8. Security and privacy
- The dashboard listens on `127.0.0.1` only.
- Requests are rejected unless the Host header is `127.0.0.1:8765` or `localhost:8765` (Starlette's `TrustedHostMiddleware`). This blocks DNS-rebinding attacks, where a website I visit tries to read the local API.
- Requests that change data (POST, PUT, DELETE) must have `Content-Type: application/json` and an `Origin` that matches the dashboard. The server sends no CORS headers. Together this stops other websites from changing my data.
- Data only leaves the laptop through Claude conversations: what I tell Claude, and what the tools return to it, are part of the chat like anything else.

---

## 9. Implementation notes
- **stdout is reserved for MCP.** The stdio transport sends protocol messages over stdout, so anything else printed there breaks the connection. All logging goes to stderr; the Claude desktop app saves it to `mcp-server-macrolog.log` in its logs folder.
- **uvicorn's access log writes to stdout by default.** When the dashboard runs inside the MCP process, turn the access log off or redirect it to stderr.
- **SQLite settings, on every connection:**
  - `PRAGMA foreign_keys = ON`. It's off by default, and without it the cascades silently do nothing.
  - `PRAGMA busy_timeout = 5000`.
  - WAL mode is set once when the database is created. Keep write transactions short.
- **Backups** use `VACUUM INTO` or the sqlite backup API, not a file copy, because copying a live WAL database can produce an inconsistent file. On startup, if the newest backup is more than 24 h old, write `~/.macrolog/backups/macrolog-YYYY-MM-DD.db`. Keep the last 14.
- **Migrations** use `PRAGMA user_version`. Whichever process opens the database first applies them, inside a transaction.

---

## 10. Project layout

```
macrolog/
├── pyproject.toml          # console scripts: macrolog-mcp, macrolog-dash
├── README.md               # setup + Claude desktop config
├── spec.md
├── macrolog/
│   ├── __init__.py
│   ├── config.py           # env vars, paths
│   ├── db.py               # connections, schema, migrations, queries
│   ├── timeutil.py         # log_date, rollover, meal windows, timing rules
│   ├── budget.py           # daily/weekly budget, pace (§5)
│   ├── stats.py            # trend weight, maintenance, streaks, hit rate
│   ├── mcp_server.py       # MCPServer, instructions, tools
│   ├── dashboard.py        # Starlette app, API, security middleware
│   └── static/
│       ├── index.html
│       ├── app.js
│       ├── style.css
│       ├── manifest.webmanifest
│       ├── icon.svg
│       └── vendor/
│           ├── chart.umd.min.js
│           └── chartjs-adapter-date-fns.bundle.min.js
├── scripts/
│   └── seed_demo.py        # ~60 days of fake data in a separate demo DB
└── tests/
    ├── test_timeutil.py
    ├── test_budget.py
    ├── test_stats.py
    ├── test_db.py
    ├── test_mcp_tools.py
    └── test_dashboard_api.py
```

---

## 11. Setup (target experience)

```bash
cd macrolog
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e .
```

In the Claude desktop app, open Settings → Developer → Edit Config and add:
```json
{
  "mcpServers": {
    "macrolog": {
      "command": "/absolute/path/to/macrolog/.venv/bin/macrolog-mcp"
    }
  }
}
```
On Windows, the command is `...\.venv\Scripts\macrolog-mcp.exe`. The environment variables from §2 go in an `"env": {}` block.

Then:
1. Fully quit the app and reopen it.
2. The "+" button in the chat box → Connectors should list macrolog and its tools. The app asks for approval when Claude uses a tool.
3. The dashboard is at http://127.0.0.1:8765.

If it doesn't connect:
- Check `mcp.log` and `mcp-server-macrolog.log` in the app's logs folder: `~/Library/Logs/Claude` (macOS), `%APPDATA%\Claude\logs` (Windows) or `~/.config/Claude/logs` (Linux).
- Run `macrolog-mcp` in a terminal to see any startup errors.

Optional (M5): package it as a desktop extension (`manifest.json` + `mcpb pack`) for one-click install.

---

## 12. Testing
- **Budget**: daily and weekly maths, pace at the edges of the eating window, versioned targets changing mid-week, excluded days, and each goal mode.
- **Time**: rollover hour, "time in the future → yesterday", changes in timezone offset, and meal-type inference.
- **Tools**: saved-food lookup and scaling, aliases, the duplicate guard, validation warnings, and cascading deletes. Tests call the tool functions directly, plus one end-to-end test that runs the server over stdio with the SDK's client.
- **Stats**: trend weight with irregular weigh-ins, the maintenance estimate checked against a worked example, and the streak rules.
- **API**: the Host allowlist and Origin checks reject bad requests.
- **Visual check**: a demo DB generated by `seed_demo.py`, for checking the dashboard by eye.

---

## 13. Milestones
1. **M1 – Logging + budget**: DB layer and migrations, `log_meal` (estimated items), `get_budget`, `get_day`, the edit and delete tools, `set_targets`, `get_settings`. Test end to end in the Claude desktop app.
2. **M2 – Full toolset**: saved foods (`save_food`, `list_saved_foods`, `delete_saved_food`, aliases, saved-food items in `log_meal`), `add_items`, `log_weight`, `log_water`, `get_summary`, `search_meals`, `mark_day`, `update_settings`, validation and the duplicate guard.
3. **M3 – Dashboard v1**: budget panel (daily, pace, macros, weekly), day panel, calorie and protein trends, settings, security middleware, autostart from the MCP server.
4. **M4 – Progression**: weight chart with trend and required pace, stats cards, maintenance estimate, heatmap, macro split, meal-type doughnut, top foods.
5. **M5 – Polish**: inline editing, quick-add, manual entry, CSV export, installable app manifest, backups, demo seed, tests, README, optional desktop extension.

---

## 14. Open questions
1. **Macro targets**: what's my protein target? Carbs and fat can stay unset: they'd still be tracked, just without a budget.
2. **Day rollover**: is a 3 am default right?
3. **Eating window for pace**: is 07:00–22:00 right?
4. **Exercise**: keep a fixed daily target that already accounts for my activity (the default), or add logged exercise calories to the budget, the way MyFitnessPal does? A fixed target is simpler, and the maintenance estimate is designed around it.
5. **Goal pace**: each 1 kg/week of change needs roughly 1,100 kcal/day above or below maintenance (7,700 kcal/kg). The weight chart and the suggested target (§7.4) will show whether the calorie target is enough.
6. **Week start**: Monday?
7. **Name**: "Macrolog" is a placeholder.

---

## 15. Later ideas (not in v1)
- Logging from my phone through a remote MCP server or tunnel. This would break local-only.
- Nutrition database lookup (USDA FoodData Central, Open Food Facts) for packaged foods.
- MCP prompts as shortcuts, e.g. "plan the rest of today to hit my budget" or "weekly review".
- A tray or menu-bar widget showing remaining calories.
- Exercise logging.

---

## Appendix A: Changes since v0.1
- **Added the calorie budget (§5).** This covers:
  - daily remaining calories with pace,
  - macro budgets,
  - a weekly budget with a catch-up figure,
  - the budget returned by every food tool, plus a new `get_budget` tool,
  - a budget panel, pinned budget strip and tab title in the dashboard.
- **Tool changes.**
  - `log_saved_food` is merged into `log_meal`, so one meal can mix saved and estimated items. v0.1 would have split a breakfast with a shake into two meals.
  - Added `add_items`, `scale` on `update_item`, `mark_day`, `get_settings` and `update_settings`. Removed `get_targets`.
- **Targets are now versioned** (this was an open question). Raising calories partway through no longer changes how earlier days are judged.
- **Time handling.**
  - Timestamps are stored with their UTC offset.
  - Meals have an explicit `log_date` that uses the rollover hour.
  - The server returns `now`, because Claude doesn't reliably know the current time.
  - The rules for interpreting dates and times are now spelled out.
- **Correct stats.**
  - Today, unlogged days and excluded days are left out of averages.
  - Charts show gaps instead of zeros.
  - `goal_mode` decides what counts as hitting the target.
- **New features.**
  - Maintenance (TDEE) estimate and a suggested target.
  - kJ handling for labels that list kJ.
  - Photo and label logging through Claude.
  - Duplicate guard and validation warnings.
  - Tool annotations.
- **Fixes.**
  - Backups use `VACUUM INTO` instead of copying a live file.
  - The `foreign_keys` pragma is set on every connection.
  - stdout rules now cover uvicorn's access log.
  - The Chart.js date adapter is included.
  - Aliases have their own table.
  - New security section: Host allowlist and Origin checks.
- **Setup.**
  - The dashboard starts automatically with the MCP server.
  - The Claude desktop setup steps are now accurate, including the log locations.
  - Windows paths are included.