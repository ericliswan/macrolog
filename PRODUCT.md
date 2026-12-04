# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
People who track food to hit a calorie and protein goal (gain, maintain or lose weight) and would rather tell Claude what they ate than search a food database. Started as the author's personal tool; now offered to anyone on a Mac (app) or with Python (PyPI).

The dashboard is mostly glanced at, many times a day, for a few seconds: right after logging a meal in Claude, to see what is left today. Trends and weight are looked at occasionally.

## Product Purpose
A food diary that lives in the Claude desktop app. Claude estimates calories and macros from a plain description; a local MCP server stores them in SQLite and keeps the totals. The dashboard answers "what can I still eat today?" first, then shows the meals, the week, trends, weight and a six-month record. Success: the answer to today's budget is readable in one glance, and nothing the user relies on is hidden.

## Positioning
Logging happens in conversation with Claude, not in the dashboard; the dashboard is a read-out and correction surface. Everything stays on the user's computer.

## Operating Context
Shown in its own Mac window (pywebview) and in a browser at http://127.0.0.1:8765 (also on a phone-width window). Refreshes as Claude logs meals. Settings dialog handles targets, goal, weight and CSV export; first run opens it with a welcome note.

## Capabilities and Constraints
- Vanilla HTML/CSS/JS with Chart.js, served by Starlette; no build step, no network fonts at runtime (assets must be bundled locally; the Mac app is offline-capable).
- Energy unit can be kcal or kJ. Daily target with tolerance band, hit/missed status, pace, weekly budget, streak, excluded days, low-confidence and saved-food tags.
- Every number and chart currently shown must stay available (no extra clicks to reach them).

## Brand Commitments
Name "Macrolog". App icon at `macrolog/static/icon.svg`.

Look: the category standard, done well. Quality bar is Apple Health / Fitness and MacroFactor / Cronometer. Light and dark themes follow the system. Avoid a generic fitness-app look, playfulness, and any loss of information. Today's budget leads, because the dashboard is glanced at many times a day.

## Evidence on Hand
Demo data via `scripts/seed_demo.py` (synthetic). No testimonials, users or metrics; don't invent any.

## Product Principles
- Today's budget first: the remaining number is the hero of every glance.
- Calm and exact, not motivational: no gamification, badges, neon or jokes.
- Show the numbers; never hide data behind clicks.
- The dashboard reports; Claude does the logging.
