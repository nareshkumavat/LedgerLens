"""Canonical local-only launcher for LedgerLens.

Always binds Uvicorn to the IPv4 loopback address (127.0.0.1). Port may be
configured via --port or LEDGERLENS_PORT (1-65535); host exposure to LAN/public
interfaces is intentionally not configurable through this launcher.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import uvicorn

LOOPBACK_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
BACKEND_DIR = Path(__file__).resolve().parent


def _parse_port(raw: str | int) -> int:
    try:
        port = int(str(raw).strip())
    except ValueError as exc:
        raise SystemExit(f"Invalid port value: {raw!r}. Expected an integer in 1-65535.") from exc
    if not (1 <= port <= 65535):
        raise SystemExit(f"Port {port} is out of range. Expected 1-65535.")
    return port


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run LedgerLens locally on 127.0.0.1 only.")
    parser.add_argument(
        "--port",
        default=os.environ.get("LEDGERLENS_PORT", DEFAULT_PORT),
        help="Loopback TCP port (1-65535). Defaults to LEDGERLENS_PORT or 8000.",
    )
    args = parser.parse_args(argv)
    port = _parse_port(args.port)

    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=LOOPBACK_HOST,
        port=port,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
