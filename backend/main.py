"""Entry point for the OpenDive Python backend."""

from __future__ import annotations

import asyncio
import sys

from desktop_control import enable_windows_dpi_awareness
from server import create_server


def main() -> None:
    enable_windows_dpi_awareness()
    server = create_server()
    try:
        asyncio.run(server.serve())
    except KeyboardInterrupt:
        print("[OpenDive] Shutting down.", flush=True)
        sys.exit(0)


if __name__ == "__main__":
    main()
