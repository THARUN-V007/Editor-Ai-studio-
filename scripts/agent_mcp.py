"""MCP server over stdio, for AI apps on this computer (Claude Code, Claude Desktop, Cursor, ...).

    claude mcp add ai-studio -- <repo>/.venv/Scripts/python.exe <repo>/scripts/agent_mcp.py

The dashboard does not need to be running. Use --scopes to limit what the AI may do.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from agent_studio import mcp  # noqa: E402
from agent_studio.keys import DEFAULT_SCOPES, SCOPES  # noqa: E402
from agent_studio.service import Access, Studio  # noqa: E402
from dashboard.jobs import JobManager  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scopes", default=",".join(DEFAULT_SCOPES), help=f"comma separated: {', '.join(SCOPES)}")
    ap.add_argument("--root", default=str(ROOT), help="studio folder (default: this repository)")
    ap.add_argument("--tools", choices=("core", "all"), default="core", help="core lists the everyday tools and find_tools for the rest (fewer tokens); all lists every tool")
    args = ap.parse_args()
    scopes = [s.strip() for s in args.scopes.split(",") if s.strip()]
    if not set(scopes) <= set(SCOPES):
        ap.error(f"unknown scope; valid: {', '.join(SCOPES)}")
    root = Path(args.root)
    # Each process keeps its own job log; sharing the dashboard's would mark its running jobs as failed.
    job_log = root / "cache" / f"agent_jobs_{os.getpid()}.json"
    studio, access = Studio(root, JobManager(job_log)), Access(scopes, name="mcp-stdio")

    # stdout carries only protocol messages; anything a library prints goes to stderr.
    out, sys.stdout = sys.stdout, sys.stderr
    out.reconfigure(encoding="utf-8", newline="\n")
    sys.stdin.reconfigure(encoding="utf-8")
    lock = threading.Lock()

    def send(reply: dict | None) -> None:
        if reply is not None:
            with lock:
                out.write(json.dumps(reply, ensure_ascii=False) + "\n")
                out.flush()

    try:
        with ThreadPoolExecutor(4) as pool:  # a long render must not block pings or other calls
            for line in sys.stdin:
                if not line.strip():
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid JSON."}})
                    continue
                pool.submit(lambda m=msg: send(mcp.handle(studio, access, m, args.tools == "all")))
    finally:
        job_log.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
