"""Single-command launcher for the Tharun AI Studio local dashboard (Phase 5B.1).

Usage:
    .venv\\Scripts\\python.exe scripts/launch_dashboard.py

Binds strictly to http://127.0.0.1:8765 (never exposed publicly).
Stop cleanly with Ctrl+C.
"""

from __future__ import annotations

import socket
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

HOST = "127.0.0.1"
PORT = 8765


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def main() -> int:
    from dashboard.server import get_build_info

    info = get_build_info()
    if _port_in_use(HOST, PORT):
        print(f"Tharun AI Studio dashboard appears to already be running at http://{HOST}:{PORT}/")
        print(f"Expected local build: {info['app_version']} ({info['build_id']})")
        print("Restart that existing server if you updated code or frontend assets.")
        return 0

    print("=" * 64)
    print(f"Tharun AI Studio Dashboard — {info['app_version']} (build {info['build_id']})")
    print(f"URL:          http://{HOST}:{PORT}/")
    print(f"Asset hash:   {info['asset_hash']}")
    print(f"Project root: {REPO_ROOT}")
    print("Security:     loopback (127.0.0.1) only. Press Ctrl+C to stop.")
    print("=" * 64)

    import uvicorn

    uvicorn.run("dashboard.server:app", host=HOST, port=PORT, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
