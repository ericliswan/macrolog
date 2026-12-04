"""Macrolog as a desktop window: serves the dashboard on a private port and shows it in a native webview.

Its own port means it keeps working when the Claude app (and the dashboard it hosts) quits. Both use the same DB.
"""
import logging
import sys

import webview

from . import dashboard
from . import mcp_server as t


def main():
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)
    t.conn()  # migrate and back up before the first request
    port = dashboard.start_in_background(0)
    webview.settings["ALLOW_DOWNLOADS"] = True  # CSV export links
    webview.create_window("Macrolog", f"http://127.0.0.1:{port}/", width=1200, height=900, min_size=(420, 500),
                          background_color="#121211")
    webview.start()


if __name__ == "__main__":
    main()
