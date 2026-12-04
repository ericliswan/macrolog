import os
from pathlib import Path

DB_PATH = Path(os.environ.get("MACROLOG_DB", "~/.macrolog/macrolog.db")).expanduser()
BACKUP_DIR = DB_PATH.parent / "backups"
PORT = int(os.environ.get("MACROLOG_PORT", "8765"))
DASHBOARD = os.environ.get("MACROLOG_DASHBOARD", "1") != "0"
