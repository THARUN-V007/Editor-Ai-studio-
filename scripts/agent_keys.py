"""Create, list and revoke API keys for external AIs.

    python scripts/agent_keys.py create "My agent"
    python scripts/agent_keys.py create "Reviewer" --scopes read,render --project my_video --days 30
    python scripts/agent_keys.py list
    python scripts/agent_keys.py revoke key_1a2b3c4d
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from agent_studio.keys import DEFAULT_SCOPES, SCOPES, KeyStore  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("name")
    c.add_argument("--scopes", default=",".join(DEFAULT_SCOPES), help=f"comma separated: {', '.join(SCOPES)}")
    c.add_argument("--project", action="append", help="limit to this project (repeatable)")
    c.add_argument("--days", type=int, help="expire after this many days")
    sub.add_parser("list")
    sub.add_parser("revoke").add_argument("key_id")
    args = ap.parse_args()
    store = KeyStore(ROOT / "config" / "agent_keys.json")
    if args.cmd == "create":
        try:
            secret, rec = store.create(args.name, args.scopes.split(","), args.project, args.days)
        except ValueError as exc:
            ap.error(str(exc))
        print(f"{secret}\n\n{rec['id']} ({', '.join(rec['scopes'])}). Copy the key now; it cannot be shown again.")
    elif args.cmd == "list":
        for k in store.list():
            state = "revoked" if k["revoked"] else f"expires {k['expires_at'] or 'never'}"
            print(f"{k['id']}  ...{k['hint']}  {k['name']}  [{','.join(k['scopes'])}]  {state}  last used {k['last_used_at'] or 'never'}")
    elif not store.revoke(args.key_id):
        print("No such key.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
