import os
from pathlib import Path

DB_PATH = Path(os.environ.get("MACROLOG_DB", "~/.macrolog/macrolog.db")).expanduser()
PORT = int(os.environ.get("MACROLOG_PORT", "8765"))
DASHBOARD = os.environ.get("MACROLOG_DASHBOARD", "1") != "0"
