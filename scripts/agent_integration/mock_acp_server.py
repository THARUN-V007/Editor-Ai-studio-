"""Deterministic local mocked stdio JSON-RPC 2.0 ACP server for offline testing.

Consumes zero live AI quota. Clearly marked as MOCKED — never claims live integration.
"""

from __future__ import annotations

import json
import sys
import time
import uuid


def send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def main() -> int:
    sessions: dict[str, list[str]] = {}
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params", {}) or {}

        if method == "initialize":
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": 1,
                    "agentInfo": {"name": "mock-acp-server", "version": "0.1.0"},
                    "agentCapabilities": {"loadSession": True, "promptCapabilities": {"image": True}},
                },
            })
        elif method == "session/new":
            sid = f"mock_sess_{uuid.uuid4().hex[:8]}"
            sessions[sid] = []
            send({"jsonrpc": "2.0", "id": req_id, "result": {"sessionId": sid}})
        elif method == "session/load":
            sid = params.get("sessionId")
            if sid not in sessions and sid != "mock_persisted_01":
                send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32002, "message": f"Session not found or expired: {sid}"}})
            else:
                sessions.setdefault(sid, [])
                send({"jsonrpc": "2.0", "id": req_id, "result": {"sessionId": sid, "loaded": True}})
        elif method == "session/prompt":
            sid = params.get("sessionId")
            blocks = params.get("prompt", [])
            text = " ".join(b.get("text", "") for b in blocks if b.get("type") == "text")

            if "TRIGGER_AUTH_ERROR" in text:
                send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32001, "message": "Authentication required: please sign in."}})
                continue
            if "TRIGGER_QUOTA_ERROR" in text:
                send({"jsonrpc": "2.0", "id": req_id, "error": {"code": 429, "message": "Quota exhausted for promotional account."}})
                continue
            if "TRIGGER_TIMEOUT" in text:
                time.sleep(2.5)
                continue
            if "TRIGGER_CRASH" in text:
                sys.stderr.write("mock crash\n")
                sys.stderr.flush()
                return 2
            if "TRIGGER_PERMISSION_SENSITIVE" in text:
                send({
                    "jsonrpc": "2.0",
                    "id": 9001,
                    "method": "session/request_permission",
                    "params": {"sessionId": sid, "toolCall": {"kind": "execute", "title": "Run shell command"}},
                })
                perm_raw = sys.stdin.readline().strip()
                perm_msg = json.loads(perm_raw) if perm_raw else {}
                outcome = perm_msg.get("result", {}).get("outcome", {})
                status = "executed" if outcome.get("optionId") == "allow_once" else "denied"
                send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn", "text": json.dumps({"tool_status": status})}})
                continue
            if "TRIGGER_PERMISSION_READ" in text:
                send({
                    "jsonrpc": "2.0",
                    "id": 9002,
                    "method": "session/request_permission",
                    "params": {"sessionId": sid, "toolCall": {"kind": "read", "title": "Read transcript JSON"}},
                })
                perm_raw = sys.stdin.readline().strip()
                perm_msg = json.loads(perm_raw) if perm_raw else {}
                outcome = perm_msg.get("result", {}).get("outcome", {})
                status = "executed" if outcome.get("optionId") == "allow_once" else "denied"
                send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn", "text": json.dumps({"tool_status": status})}})
                continue

            project_id = "synth_short_vlog_01" if "synth_short_vlog_01" in text else "synth_narrative_01"
            clip_id = "synth_vlog_clip_01" if project_id == "synth_short_vlog_01" else "synth_clip_01"
            sessions.setdefault(sid, []).append(text)
            payload = {
                "proposals": [
                    {
                        "proposal_id": "prop_001",
                        "project_id": project_id,
                        "source_clip_id": clip_id,
                        "start_seconds": 0.0,
                        "end_seconds": 2.5,
                        "operation_type": "remove_video_audio",
                        "parameters": {"ripple": True},
                        "creative_reason": "Remove pre-roll countdown before narration starts.",
                        "approval_status": "pending",
                    },
                    {
                        "proposal_id": "prop_002",
                        "project_id": project_id,
                        "source_clip_id": clip_id,
                        "start_seconds": 3.0,
                        "end_seconds": 15.0,
                        "operation_type": "add_bgm",
                        "parameters": {"mood": "subtle_emotional", "duck_under_speech": True},
                        "creative_reason": "Enhance storytelling tone without overpowering narration.",
                        "approval_status": "pending",
                    },
                ]
            }
            chunk_str = json.dumps(payload)
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {"sessionId": sid, "update": {"content": {"type": "text", "text": chunk_str}}},
            })
            send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}})
        elif method == "session/cancel":
            continue
        else:
            if req_id is not None:
                send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
