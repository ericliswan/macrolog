"""Macrolog.app entry point. No arguments opens the window; `mcp` runs the Claude connector over stdio."""
import sys

if sys.argv[1:2] == ["mcp"]:
    from macrolog.mcp_server import main
else:
    from macrolog.app import main
main()
