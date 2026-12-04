# macrolog

A food diary that lives in the Claude desktop app. You tell Claude what you ate. Claude estimates the calories and macros, and an MCP server stores them in a local SQLite file and keeps the totals. A dashboard at http://127.0.0.1:8765 shows today's budget, your meals, trend charts and weight. The full design is in [SPEC.md](SPEC.md).

## Setup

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

On Windows the command is `C:\\path\\to\\macrolog\\.venv\\Scripts\\macrolog-mcp.exe`. Backslashes must be doubled in JSON.

Then:

1. Fully quit the app and open it again.
2. Click "+" in the chat box, then Connectors. macrolog and its tools should be listed. The app asks for your approval the first time Claude uses each tool.
3. Open the dashboard at http://127.0.0.1:8765.

## Configuration

Set these environment variables in an `"env": {}` block next to `"command"`:

| Variable | Default | Meaning |
|---|---|---|
| `MACROLOG_DB` | `~/.macrolog/macrolog.db` | Path to the database file |
| `MACROLOG_PORT` | `8765` | Dashboard port |
| `MACROLOG_DASHBOARD` | `1` | Set to `0` to stop the MCP server from also running the dashboard |

## Dashboard

The MCP server runs the dashboard itself, so the dashboard is up whenever the Claude app is open. When the app is closed, run `macrolog-dash` to start the dashboard on its own. It only accepts connections from `127.0.0.1` and `localhost`.

## Mac app

To open the dashboard in its own window, without needing the Claude app or a browser:

```bash
pip install -e ".[app]"
sh scripts/make_app.sh            # builds ~/Applications/Macrolog.app
```

Open Macrolog from Launchpad or Spotlight, or drag it to the Dock. The app runs its own copy of the dashboard on a free port and uses the same database as Claude, so both stay in sync. Closing the window quits the app. `macrolog-app` starts it from a terminal.

The app is a small launcher for this folder's `.venv`. If you move the folder or recreate the venv, run `make_app.sh` again. On other systems, use Chrome or Edge instead: open the dashboard and choose "Install" in the address bar.

## Backups and export

- **Backups:** the first time the MCP server connects each day, it writes a copy of the database to `<db folder>/backups/`. The last 14 copies are kept. To restore, quit the Claude app and copy a backup over the database file.
- **Export:** Settings → Export (CSV) downloads your meals and items, weights, or targets.

## Demo data

To try the dashboard without touching your real diary:

```bash
python scripts/seed_demo.py                 # writes ~/.macrolog/demo.db
MACROLOG_DB=~/.macrolog/demo.db MACROLOG_PORT=8799 macrolog-dash
```

Then open http://127.0.0.1:8799. The script won't write to the real database or overwrite an existing file.

## Troubleshooting

- Check `mcp.log` and `mcp-server-macrolog.log` in the Claude app's logs folder:
  - macOS: `~/Library/Logs/Claude`
  - Windows: `%APPDATA%\Claude\logs`
  - Linux: `~/.config/Claude/logs`
- Run `macrolog-mcp` in a terminal to see startup errors.
- If the dashboard doesn't load, port 8765 may already be in use. Set `MACROLOG_PORT` to a different port.

## Tests

```bash
pip install -e ".[dev]"
pytest
```
