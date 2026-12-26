import argparse
import os
import sys
import webbrowser
from pathlib import Path

import uvicorn

from onceonly.api import create_app


def data_file() -> Path:
    default = Path.home() / ".local" / "share"
    base = os.getenv("LOCALAPPDATA") if os.name == "nt" else os.getenv("XDG_DATA_HOME")
    return Path(base or default) / "OnceOnly" / "lab.sqlite3"


class BrowserServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            webbrowser.open(f"http://127.0.0.1:{self.config.port}/")


def main():
    parser = argparse.ArgumentParser(description="Run the OnceOnly inventory lab on localhost.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", type=Path, default=data_file(), help="SQLite database path")
    parser.add_argument(
        "--open",
        action=argparse.BooleanOptionalAction,
        default=getattr(sys, "frozen", False),
        help="Open the lab in your browser (default for a Windows build)",
    )
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    app = create_app(args.db)
    config = uvicorn.Config(
        app, host="127.0.0.1", port=args.port, access_log=False, proxy_headers=False, ws="none"
    )
    server = BrowserServer if args.open else uvicorn.Server
    server(config).run()


if __name__ == "__main__":
    main()
