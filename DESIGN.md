# Design

The Macrolog dashboard (`macrolog/static/`) uses Apple-style grouped cards: white cards on a grey ground, or grey on black in dark mode. The theme follows the system. There is no build step and no web fonts.

## Type
- Text: the system font (`-apple-system, system-ui`), 15px base.
- Numbers: `ui-rounded` (SF Pro Rounded) with tabular figures. Hero 44px/700, week figure 34px, stats 26px, meal kcal 16px/600, item kcal 16px/500. Units sit after the number in a quieter 13px `small` (`withUnit()` in `app.js`).
- Card titles are 15px/600 and section labels 13px/600 in `--text-2`. No eyebrows and no all-caps.

## Colour
All tokens are CSS variables in `style.css` `:root`, with a dark override under `prefers-color-scheme`. `app.js` reads the chart colours from the same variables (the `TOKENS` map), so the two must keep the same names.

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | #F2F2F7 | #000 | page |
| `--card` | #FFF | #1C1C1E | cards, header, dialog |
| `--fill` / `--fill-2` | #E9E9EE / #DCDCE1 | #2C2C2E / #3A3A3C | tracks, quiet buttons, hover |
| `--text` / `--text-2` | #1D1D1F / #6C6C70 | #F5F5F7 / #98989F | ink |
| `--blue` | #0071E3 | #0A84FF | accent, protein, series 1 |
| `--s2` `--s3` `--s4` | #EB6834 #1BAF7A #EDA100 | #D95926 #199E70 #C98500 | carbs, fat, fibre / series 2–4 (CVD-validated) |
| `--good` `--warn` `--critical` | #2FA84F #CF7C00 #D70015 | #30D158 #FF9F0A #FF453A | hit, missed, destructive; status only |

## Layout
- A three-column grid, max 1280px.
- Row 1 is the budget: Today (ring plus kcal left), Macros, and This week.
- Row 2 has Meals (two columns) beside the six-month heatmap.
- Then Trends at full width: a stats row and a two-column chart grid.
- Below 1080px everything goes to one column, with the budget in two columns. Below 760px everything is one column and the header wraps.

## Components
- **Cards:** 14px radius, 20px padding, a soft shadow in light and none in dark. Cards are never nested.
- **Ring:** 12px stroke with round caps. It fills over .9s on load, which is the one motion moment, and reduced motion turns it off.
- **Ring:** a hollow pace marker on the track shows where you should be by now; the pace note below the equation carries the same circle as its key.
- **Macros:** with targets, each macro is a meter bar; without one, a plain row (swatch, name, value) on hairlines. Fibre is hidden when it has no target.
- **Meals:** one hairline row per meal: a chevron, the dish name, and type, time and macros in `--text-2`. The row is a toggle (`aria-expanded`) that shows the ingredient rows indented under it; meals start collapsed and stay open across refreshes. A meal with a single food has nothing to expand, so it is a plain row (indented to the same name column) with edit and delete. Edit and Delete are pencil and trash icon buttons in a fixed 62px column (74px with 36px targets on touch), so kcal lines up in every row. They show only on hover or focus where a pointer can hover. Delete arms to a red Confirm on the first click. On phones the edit form is a two-column grid.
- **Heatmap:** month labels above the columns, aligned to the column where each month starts.
- **Range control:** an iOS-style segmented control.
- **Buttons:** filled grey by default (Settings is one). Primary is the blue fill. Form buttons are content-width, never stretched. Disabled buttons go transparent with muted text. Text links are blue.
- **Fields:** 34px tall in the Settings grid, so labels line up across text, date, time and select fields.
- **Icons:** inline SVG, never unicode glyphs.
