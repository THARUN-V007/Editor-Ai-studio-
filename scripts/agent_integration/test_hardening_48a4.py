"""Deterministic hardening & regression test suite for Phase 4.8A.4.

Covers context isolation, approval gating, model routing, quota management,
safe local execution, path traversal rejection, and raw/ protection.
Uses zero live AI quota.
"""

from __future__ import annotations

import json
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from agent_integration.approval_manager import ApprovalManager
from agent_integration.context_bundle import build_project_context_bundle, is_session_context_compatible
from agent_integration.model_router import route_task
from agent_integration.quota_manager import (
    STATE_CRITICAL,
    STATE_EXHAUSTED,
    STATE_LOW,
    STATE_NORMAL,
    STATE_UNKNOWN,
    QuotaGate,
    parse_agy_usage_json,
)
from agent_integration.safe_executor import ExecutionSecurityError, SafeLocalExecutor


def run_all() -> None:
    tmp = ROOT / "temp" / "_test_48a4"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)

    try:
        # 1. Project context isolation & version compatibility (3 projects)
        b_nar = build_project_context_bundle("synth_narrative_01", "narrative", {"pace": "story"})
        b_sv = build_project_context_bundle("synth_short_vlog_01", "short_vlog", {"pace": "snappy"})
        b_lv = build_project_context_bundle("synth_long_vlog_01", "long_vlog", {"captions": False})
        assert len({b_nar["context_hash"], b_sv["context_hash"], b_lv["context_hash"]}) == 3
        ok, _ = is_session_context_compatible(b_nar["context_hash"], b_nar["bundle_version"], b_nar)
        assert ok is True
        ok_cross, r_cross = is_session_context_compatible(b_nar["context_hash"], b_nar["bundle_version"], b_sv)
        assert ok_cross is False and r_cross == "context_hash_changed"
        ok_ver, r_ver = is_session_context_compatible(b_nar["context_hash"], "0.9.0", b_nar)
        assert ok_ver is False and "bundle_version_mismatch" in r_ver
        print("[PASS] 1. 3-project context isolation & version/hash compatibility")

        # 2. Approval state machine, unverified historical, modification invalidation, revocation, duplicate block
        ledger = tmp / "approvals.json"
        am = ApprovalManager(ledger)
        p1 = {
            "proposal_id": "prop_live_001",
            "project_id": "synth_narrative_01",
            "source_clip_id": "synth_clip_01",
            "start_seconds": 0.0,
            "end_seconds": 2.0,
            "operation_type": "remove_video_audio",
            "parameters": {"ripple": True},
            "creative_reason": "Remove countdown",
            "approval_status": "pending",
        }
        am.register_proposal(p1)
        assert am.can_execute("synth_narrative_01", p1)[0] is False  # pending
        am.record_decision("synth_narrative_01", "prop_live_001", "approved", origin="actual_human")
        am.mark_historical_unverified("synth_narrative_01", "prop_live_001")
        assert am.can_execute("synth_narrative_01", p1) == (False, "unverified_historical_approval_blocked")

        # Synthetic test origin blocked for production
        p2 = dict(p1, proposal_id="prop_syn_01")
        am.register_proposal(p2)
        am.record_decision("synth_narrative_01", "prop_syn_01", "approved", origin="synthetic_test")
        assert am.can_execute("synth_narrative_01", p2, allow_synthetic_test=False)[0] is False
        assert am.can_execute("synth_narrative_01", p2, allow_synthetic_test=True)[0] is True

        # Cross-project rejection
        assert am.can_execute("synth_short_vlog_01", p2, allow_synthetic_test=True) == (False, "cross_project_mismatch")

        # Modification invalidates approval
        p2_mod = dict(p2, end_seconds=2.5)
        assert am.can_execute("synth_narrative_01", p2_mod, allow_synthetic_test=True)[0] is False
        am.register_proposal(p2_mod)
        assert am.can_execute("synth_narrative_01", p2_mod, allow_synthetic_test=True)[0] is False

        # Revocation blocks execution
        am.record_decision("synth_narrative_01", "prop_syn_01", "approved", origin="actual_human")
        assert am.can_execute("synth_narrative_01", p2_mod)[0] is True
        am.record_decision("synth_narrative_01", "prop_syn_01", "revoked", origin="actual_human")
        assert am.can_execute("synth_narrative_01", p2_mod)[0] is False

        # Persistence across restart
        am.record_decision("synth_narrative_01", "prop_syn_01", "approved", origin="actual_human")
        am2 = ApprovalManager(ledger)
        assert am2.can_execute("synth_narrative_01", p2_mod)[0] is True
        print("[PASS] 2. Approval manager: pending, unverified_historical, synthetic_test, cross-project, modification invalidation, revocation, persistence")

        # 3. Safe local executor: read-only ops, traversal block, raw/ write block, duplicate execution block
        exec_ = SafeLocalExecutor(ROOT, am2, audit_path=tmp / "audit.jsonl")
        h_res = exec_.execute_read_only("compute_sha256", "cache/segments/phase4_real_test/manifest.json")
        assert len(h_res["sha256"]) == 64
        j_res = exec_.execute_read_only("inspect_json", "cache/segments/phase4_real_test/manifest.json")
        assert "segments" in j_res["top_level_keys"]

        for bad_op, fn in [
            ("path_traversal", lambda: exec_.resolve_safe_path("../../Windows/System32/cmd.exe", for_write=False)),
            ("raw_write", lambda: exec_.resolve_safe_path("raw/evil_overwrite.mp4", for_write=True)),
        ]:
            raised = False
            try:
                fn()
            except ExecutionSecurityError:
                raised = True
            assert raised, f"{bad_op} should have raised ExecutionSecurityError"

        out_syn = tmp / "authorized_out.json"
        ex_res = exec_.execute_authorized_synthetic_write("synth_narrative_01", p2_mod, out_syn, {"ok": True})
        assert ex_res["status"] == "executed" and out_syn.is_file()
        # Duplicate execution blocked
        dup_blocked = False
        try:
            exec_.execute_authorized_synthetic_write("synth_narrative_01", p2_mod, out_syn, {"ok": False})
        except ExecutionSecurityError:
            dup_blocked = True
        assert dup_blocked
        print("[PASS] 3. SafeLocalExecutor: read-only ok, traversal blocked, raw/ write blocked, atomic write ok, duplicate execution blocked")

        # 4. Dynamic model routing & bounded escalation
        assert route_task("file_hashing", "low", STATE_NORMAL).use_ai is False
        assert route_task("edit_update", "low", STATE_NORMAL).model_id == "gemini-helium-low"
        assert route_task("scene_plan", "medium", STATE_NORMAL).model_id == "gemini-helium-medium"
        assert route_task("complex_story", "high", STATE_NORMAL).model_id == "gemini-helium-high"
        assert route_task("complex_story", "high", STATE_CRITICAL).thinking_level == "medium"
        assert route_task("scene_plan", "medium", STATE_EXHAUSTED).use_ai is False
        esc1 = route_task("edit_update", "low", STATE_NORMAL, previous_failed_model="gemini-helium-low")
        assert esc1.use_ai is True and esc1.model_id == "gemini-helium-medium"
        esc_cap = route_task("complex_story", "high", STATE_NORMAL, previous_failed_model="gemini-helium-high")
        assert esc_cap.use_ai is False  # cap reached
        print("[PASS] 4. Dynamic model routing & bounded escalation")

        # 5. Quota states: NORMAL, LOW, CRITICAL, EXHAUSTED, UNKNOWN + recovery + idempotency
        qg = QuotaGate(tmp / "quota.json")
        assert qg.update_from_usage("{broken") == STATE_UNKNOWN
        assert qg.update_from_usage({"status": "SUCCESS", "command": {"data": {"groups": [{"name": "G", "buckets": [{"id": "w", "remaining_fraction": 0.20}]}]}}}) == STATE_LOW
        assert qg.update_from_usage({"status": "SUCCESS", "command": {"data": {"groups": [{"name": "G", "buckets": [{"id": "w", "remaining_fraction": 0.05}]}]}}}) == STATE_CRITICAL
        assert qg.can_submit_ai_request("req_noness", essential=False)[0] is False
        assert qg.can_submit_ai_request("req_ess", essential=True)[0] is True
        assert qg.update_from_usage({"status": "SUCCESS", "command": {"data": {"groups": [{"name": "G", "buckets": [{"id": "w", "remaining_fraction": 0.0}]}]}}}) == STATE_EXHAUSTED
        assert qg.can_submit_ai_request("req_after_ex", essential=True)[0] is False
        assert qg.can_continue_local_task() is True
        qg.defer_request("req_deferred", "synth_narrative_01", "quota_exhausted")
        # Recovery
        assert qg.update_from_usage({"status": "SUCCESS", "command": {"data": {"groups": [{"name": "G", "buckets": [{"id": "w", "remaining_fraction": 0.90}]}]}}}) == STATE_NORMAL
        assert qg.can_submit_ai_request("req_deferred", essential=True)[0] is True
        qg.record_submitted("req_deferred")
        assert qg.can_submit_ai_request("req_deferred", essential=True) == (False, "duplicate_request_blocked")
        print("[PASS] 5. QuotaGate: UNKNOWN/LOW/CRITICAL/EXHAUSTED/NORMAL, local continuation, defer/recover, idempotency")

        # 6. Zero secrets check
        for jf in (ledger, tmp / "quota.json", tmp / "audit.jsonl"):
            txt = jf.read_text(encoding="utf-8").lower()
            assert "password" not in txt and "cookie" not in txt and "access_token" not in txt
        print("[PASS] 6. Zero secrets in all persisted state/audit files")
        print("ALL_HARDENING_48A4_TESTS_PASSED: True (6/6 suites, 0 live AI quota consumed)")
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)


if __name__ == "__main__":
    run_all()
