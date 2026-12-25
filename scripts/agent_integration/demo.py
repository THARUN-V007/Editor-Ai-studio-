"""Minimal terminal POC demonstrating ACP editing-proposal workflow (Step 4.8A.10).

Usage (mocked — zero live quota):
    python scripts/agent_integration/demo.py --mock --project synth_narrative_01 \
        --prompt "Remove the countdown, add subtle emotional BGM, and insert supporting stock footage."

Usage (live once `agy` is updated to support `agy acp` and authenticated):
    python scripts/agent_integration/demo.py --agy-exe "%LOCALAPPDATA%\\agy\\bin\\agy.exe" \
        --project synth_narrative_01 --prompt "Recommend proposals only."

Never executes editing proposals or modifies raw media.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent_integration.acp_client import ACPClient, ACPError
from agent_integration.proposal_validator import validate_proposals_payload
from agent_integration.session_store import ProjectSessionStore

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

SYNTHETIC_PROJECTS: dict[str, dict[str, Any]] = {
    "synth_narrative_01": {
        "genre": "narrative",
        "clips": {
            "synth_clip_01": {
                "duration_seconds": 30.0,
                "protected_intervals": [{"start_seconds": 12.0, "end_seconds": 16.0}],
            }
        },
        "transcript": "[00:00.0-00:02.5] 3, 2, 1. [00:03.0-00:15.0] Storytelling narration.",
    },
    "synth_short_vlog_01": {
        "genre": "short_vlog",
        "clips": {
            "synth_vlog_clip_01": {
                "duration_seconds": 25.0,
                "protected_intervals": [{"start_seconds": 5.0, "end_seconds": 8.0}],
            }
        },
        "transcript": "[00:00.0-00:10.0] Morning coffee vlog intro.",
    },
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 4.8A ACP editing proposal POC demo.")
    parser.add_argument("--project", choices=sorted(SYNTHETIC_PROJECTS.keys()), default="synth_narrative_01")
    parser.add_argument("--prompt", default="Recommend removing the countdown and adding subtle emotional BGM. Proposals only.")
    parser.add_argument("--mock", action="store_true", help="Run against the local mocked ACP server (zero live quota).")
    parser.add_argument("--agy-exe", default="agy", help="Path to agy executable supporting `acp` subcommand.")
    parser.add_argument("--auto-approve-demo", action="store_true", help="Non-interactively approve validated proposals in demo mode.")
    parser.add_argument("--store", type=Path, default=REPO_ROOT / "temp" / "agent_poc_sessions.json")
    args = parser.parse_args()

    proj = SYNTHETIC_PROJECTS[args.project]
    store = ProjectSessionStore(args.store)
    saved = store.get_project(args.project)

    if args.mock:
        mock_script = str(Path(__file__).resolve().parent / "mock_acp_server.py")
        cmd = [sys.executable, mock_script]
    else:
        cmd = [args.agy_exe, "acp"]

    chunks: list[str] = []
    def _collect_update(p: dict[str, Any]) -> None:
        upd = p.get("update", {}) or {}
        utype = upd.get("sessionUpdate") or upd.get("type")
        if utype == "agent_thought_chunk":
            return
        content = upd.get("content")
        if isinstance(content, dict) and content.get("type") == "text":
            chunks.append(str(content.get("text", "")))

    client = ACPClient(command=cmd, cwd=str(REPO_ROOT), on_update=_collect_update)
    try:
        client.start()
        init = client.initialize()
        print(f"Connected: {init.get('agentInfo', {})} | loadSession={client.server_capabilities.get('loadSession')}")
        if saved.get("session_id") and client.server_capabilities.get("loadSession"):
            client.load_session(saved["session_id"], cwd=str(REPO_ROOT))
            session_id = saved["session_id"]
            print(f"Resumed session: {session_id}")
        else:
            session_id = client.new_session(cwd=str(REPO_ROOT))
            store.bind_session(args.project, session_id, genre=proj["genre"])
            print(f"Created session: {session_id}")

        prompt_text = (
            f"Project: {args.project} (genre={proj['genre']}). "
            f"Clips: {json.dumps(proj['clips'])}. Transcript: {proj['transcript']}. "
            f"Request: {args.prompt} Return JSON proposals only."
        )
        res = client.prompt(session_id, [{"type": "text", "text": prompt_text}])
        raw_reply = "".join(chunks) or str(res.get("text", ""))
        val = validate_proposals_payload(raw_reply, args.project, proj["clips"])
        print(f"Validation valid={val['valid']} | accepted={len(val['accepted'])} | rejected={len(val['rejected'])}")
        for e in val["errors"]:
            print(f"  [REJECTED] {e}")

        store.record_proposals(args.project, val["accepted"])
        for prop in val["accepted"]:
            print(f"  Proposal {prop['proposal_id']}: {prop['operation_type']} [{prop['start_seconds']}..{prop['end_seconds']}s] — {prop['creative_reason']}")
            if args.auto_approve_demo:
                store.record_decision(args.project, prop["proposal_id"], "approved", note="auto_approve_demo")
                print(f"    -> APPROVED (stored locally; NOT executed)")
        return 0
    except ACPError as exc:
        print(f"ACP error: {exc}", file=sys.stderr)
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
