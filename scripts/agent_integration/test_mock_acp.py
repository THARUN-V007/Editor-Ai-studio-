"""Comprehensive offline mocked test suite for Phase 4.8A ACP integration.

All tests in this file use the LOCAL MOCKED ACP server — zero live AI quota consumed.
"""

from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from agent_integration.acp_client import (
    ACPAuthRequiredError,
    ACPClient,
    ACPError,
    ACPQuotaExhaustedError,
    ACPSessionError,
    ACPTimeoutError,
)
from agent_integration.proposal_validator import validate_proposals_payload
from agent_integration.session_store import ProjectSessionStore

MOCK_SERVER = str(ROOT / "scripts" / "agent_integration" / "mock_acp_server.py")


def run_all() -> None:
    tmp = ROOT / "temp" / "_test_48a"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)

    try:
        # 1. Protocol lifecycle + streaming + session isolation
        chunks: list[str] = []
        client = ACPClient([sys.executable, MOCK_SERVER], cwd=str(ROOT), on_update=lambda p: chunks.append(p["update"]["content"]["text"]))
        client.start()
        init = client.initialize()
        assert init["agentCapabilities"]["loadSession"] is True
        s1 = client.new_session(str(ROOT))
        s2 = client.new_session(str(ROOT))
        assert s1 != s2
        client.prompt(s1, [{"type": "text", "text": "Project: synth_narrative_01"}])
        raw_s1 = "".join(chunks)
        chunks.clear()
        client.prompt(s2, [{"type": "text", "text": "Project: synth_short_vlog_01"}])
        raw_s2 = "".join(chunks)
        assert "synth_narrative_01" in raw_s1 and "synth_short_vlog_01" not in raw_s1
        assert "synth_short_vlog_01" in raw_s2 and "synth_narrative_01" not in raw_s2
        client.cancel(s1)
        print("[PASS] 1. MOCKED initialize, session/new, streaming session/update, 2-project isolation, session/cancel")

        # 2. Proposal validator: valid + all 7 rejection cases
        clips = {
            "synth_clip_01": {
                "duration_seconds": 30.0,
                "protected_intervals": [{"start_seconds": 12.0, "end_seconds": 16.0}],
            }
        }
        ok_res = validate_proposals_payload(raw_s1, "synth_narrative_01", clips)
        assert ok_res["valid"] is True and len(ok_res["accepted"]) == 2

        bad_cases = [
            ("malformed_json", "{broken"),
            ("invalid_timestamps", {"proposals": [{"proposal_id": "p1", "project_id": "synth_narrative_01", "source_clip_id": "synth_clip_01", "start_seconds": 5.0, "end_seconds": 2.0, "operation_type": "mute_audio", "parameters": {}, "creative_reason": "r", "approval_status": "pending"}]}),
            ("unknown_source_id", {"proposals": [{"proposal_id": "p1", "project_id": "synth_narrative_01", "source_clip_id": "nope", "start_seconds": 0.0, "end_seconds": 1.0, "operation_type": "mute_audio", "parameters": {}, "creative_reason": "r", "approval_status": "pending"}]}),
            ("out_of_bounds", {"proposals": [{"proposal_id": "p1", "project_id": "synth_narrative_01", "source_clip_id": "synth_clip_01", "start_seconds": 25.0, "end_seconds": 40.0, "operation_type": "mute_audio", "parameters": {}, "creative_reason": "r", "approval_status": "pending"}]}),
            ("protected_cut", {"proposals": [{"proposal_id": "p1", "project_id": "synth_narrative_01", "source_clip_id": "synth_clip_01", "start_seconds": 13.0, "end_seconds": 15.0, "operation_type": "remove_video_audio", "parameters": {}, "creative_reason": "r", "approval_status": "pending"}]}),
            ("unsupported_op", {"proposals": [{"proposal_id": "p1", "project_id": "synth_narrative_01", "source_clip_id": "synth_clip_01", "start_seconds": 0.0, "end_seconds": 2.0, "operation_type": "delete_raw_file", "parameters": {}, "creative_reason": "r", "approval_status": "pending"}]}),
            ("fake_approval", {"proposals": [{"proposal_id": "p1", "project_id": "synth_narrative_01", "source_clip_id": "synth_clip_01", "start_seconds": 0.0, "end_seconds": 2.0, "operation_type": "mute_audio", "parameters": {}, "creative_reason": "r", "approval_status": "approved"}]}),
        ]
        for label, payload in bad_cases:
            res = validate_proposals_payload(payload, "synth_narrative_01", clips)
            assert res["valid"] is False, f"{label} should have failed"
        print("[PASS] 2. Proposal validator accepted valid proposals and rejected all 7 invalid cases")

        # 3. Permission callbacks: read allowed, sensitive denied
        r_read = client.prompt(s1, [{"type": "text", "text": "TRIGGER_PERMISSION_READ"}])
        assert json.loads(r_read["text"])["tool_status"] == "executed"
        r_sens = client.prompt(s1, [{"type": "text", "text": "TRIGGER_PERMISSION_SENSITIVE"}])
        assert json.loads(r_sens["text"])["tool_status"] == "denied"
        print("[PASS] 3. MOCKED permission callbacks: low-risk read allowed, sensitive execute denied")

        # 4. Auth, quota exhaustion, invalid session, timeout errors
        for label, trigger, exc_cls in [
            ("auth_required", "TRIGGER_AUTH_ERROR", ACPAuthRequiredError),
            ("quota_exhausted", "TRIGGER_QUOTA_ERROR", ACPQuotaExhaustedError),
            ("timeout", "TRIGGER_TIMEOUT", ACPTimeoutError),
        ]:
            raised = False
            try:
                client.prompt(s1, [{"type": "text", "text": trigger}], timeout_s=0.4)
            except exc_cls:
                raised = True
            assert raised, f"Expected {exc_cls.__name__} for {label}"
        try:
            client.load_session("nonexistent_session_xyz", str(ROOT))
            raise AssertionError("Expected ACPSessionError")
        except ACPSessionError:
            pass
        print("[PASS] 4. MOCKED error handling: auth_required, quota_exhausted, timeout, invalid session")

        # 5. Subprocess crash recovery
        crash_raised = False
        try:
            client.prompt(s1, [{"type": "text", "text": "TRIGGER_CRASH"}])
        except ACPError:
            crash_raised = True
        assert crash_raised
        client.close()
        print("[PASS] 5. MOCKED subprocess crash cleanly unblocked pending call")

        # 6. Local session store persistence survives restart without secrets
        store_path = tmp / "sessions.json"
        store1 = ProjectSessionStore(store_path)
        store1.bind_session("synth_narrative_01", "mock_persisted_01", "narrative")
        store1.record_proposals("synth_narrative_01", ok_res["accepted"])
        store1.record_decision("synth_narrative_01", "prop_001", "approved", "looks good")
        store2 = ProjectSessionStore(store_path)
        proj = store2.get_project("synth_narrative_01")
        assert proj["session_id"] == "mock_persisted_01"
        assert proj["decisions"][0]["decision"] == "approved"
        raw_store = store_path.read_text(encoding="utf-8").lower()
        assert "token" not in raw_store and "password" not in raw_store and "cookie" not in raw_store
        print("[PASS] 6. Local session store persists mappings & approvals across restarts with zero secrets")

        # 7. Dangerously-skip-permissions refused
        refused = False
        try:
            ACPClient(["agy", "acp", "--dangerously-skip-permissions"])
        except ValueError:
            refused = True
        assert refused
        print("[PASS] 7. Client refuses --dangerously-skip-permissions")

        # 8. End-to-end terminal demo POC (mocked)
        demo_store = tmp / "demo_store.json"
        r_demo = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "agent_integration" / "demo.py"),
                "--mock",
                "--project",
                "synth_narrative_01",
                "--auto-approve-demo",
                "--store",
                str(demo_store),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert r_demo.returncode == 0, r_demo.stderr
        assert "APPROVED (stored locally; NOT executed)" in r_demo.stdout
        print("[PASS] 8. Terminal POC demo.py --mock ran end-to-end cleanly")

        print("ALL_MOCKED_48A_TESTS_PASSED: True (8/8 suites, 0 live AI quota consumed)")
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)


if __name__ == "__main__":
    run_all()
