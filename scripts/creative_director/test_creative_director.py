"""Comprehensive deterministic test suite for Phase 4.9 Creative Editing Director.

Zero live AI quota consumed. Tests real Phase 4.7/4.8 metadata normalization plus
isolated synthetic multi-clip, genre, conflict, approval, modification, and
preference-learning scenarios.
"""

from __future__ import annotations

import json
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from agent_integration.approval_manager import ApprovalManager
from creative_director.director import generate_creative_plan
from creative_director.normalizer import build_normalized_clip, build_normalized_project_input
from creative_director.plan_validator import (
    apply_grouped_decision,
    apply_targeted_modification,
    validate_creative_plan,
)
from creative_director.preferences import PreferenceStore
from creative_director.profiles import resolve_editing_intensity
from creative_director.renderer import write_review_artifacts


def run_all() -> None:
    tmp = ROOT / "temp" / "_test_49"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)

    try:
        # 1. Real Phase 4.7/4.8 normalization verifies seg_0011 effective approval & A/V offset
        clip_real = build_normalized_clip(
            source_clip_id="phase4_real_test_5e8cca82",
            visual_manifest_path=ROOT / "cache/analysis/phase4_real_test/visual/visual_manifest.json",
            transcript_path=ROOT / "cache/transcripts/gemini/phase4_real_test/source_transcript.json",
            validation_state_path=ROOT / "cache/segments/phase4_real_test/gemini_batches/validation_state.json",
        )
        assert clip_real["effective_unresolved_transcript_count"] == 0
        seg11 = next(s for s in clip_real["transcript_segments"] if s["segment_id"] == "seg_0011")
        assert seg11["provider_original_needs_review"] is True
        assert seg11["human_approved"] is True
        assert seg11["effective_unresolved_review"] is False
        assert clip_real["sync_status"] == "provisional_unresolved_av_offset"
        assert abs(clip_real["audio_minus_video_start_seconds"] - 0.073604167) < 1e-5
        print("[PASS] 1. Real normalization: seg_0011 effectively approved, A/V offset preserved verbatim")

        # 2. Genre profiles & automatic intensity softening
        i_nar = resolve_editing_intensity("narrative", "auto")
        assert i_nar["effective_level"] == "balanced" and i_nar["rigid_effect_quotas"] is False
        i_sv_emo = resolve_editing_intensity("short_vlog", "auto", emotional_tone="emotional")
        assert i_sv_emo["effective_level"] == "balanced"  # softened from high
        i_lv = resolve_editing_intensity("long_vlog", "auto", speech_density=0.2)
        assert i_lv["effective_level"] == "low"
        i_ovr = resolve_editing_intensity("long_vlog", "high")
        assert i_ovr["effective_level"] == "high"
        print("[PASS] 2. Genre profiles & automatic/override editing intensity")

        # 3. Multi-clip input + compatible overlaps vs. incompatible conflicts + protected interval block
        c1 = build_normalized_clip(
            source_clip_id="clip_a",
            source_duration_override_s=20.0,
            protected_intervals=[{"start_seconds": 8.0, "end_seconds": 12.0}],
        )
        c2 = build_normalized_clip(source_clip_id="clip_b", source_duration_override_s=15.0)
        norm = build_normalized_project_input("synth_multi_01", "narrative", [c1, c2])

        plan, val, usage = generate_creative_plan(norm, mode="mock", workspace_root=ROOT)
        assert val["valid"] is True and usage["live_calls"] == 0

        # Compatible overlap (overlay + BGM + zoom on same span) -> 0 conflicts
        comp_plan = {
            "project_id": "synth_multi_01",
            "plan_id": "p_comp",
            "plan_version": 1,
            "genre": "narrative",
            "story_map": [],
            "proposals": [
                {"proposal_id": "p1", "category": "bgm", "operation_type": "add_bgm", "source_clip_id": "clip_a", "start_seconds": 0.0, "end_seconds": 10.0, "creative_reason": "r", "approval_status": "pending"},
                {"proposal_id": "p2", "category": "supporting_asset", "operation_type": "insert_supporting_asset", "source_clip_id": "clip_a", "start_seconds": 2.0, "end_seconds": 5.0, "creative_reason": "r", "approval_status": "pending", "dependencies": ["p1"]},
                {"proposal_id": "p3", "category": "zoom_transition", "operation_type": "emphasis_zoom", "source_clip_id": "clip_a", "start_seconds": 2.0, "end_seconds": 4.0, "creative_reason": "r", "approval_status": "pending"},
                {"proposal_id": "p4", "category": "cross_clip_merge", "operation_type": "merge_clips", "source_clip_id": "clip_b", "start_seconds": 0.0, "end_seconds": 2.0, "creative_reason": "join", "approval_status": "pending"},
            ],
        }
        v_comp = validate_creative_plan(comp_plan, norm)
        assert v_comp["valid"] is True and len(v_comp["conflicts"]) == 0

        # Incompatible overlap + protected cut + out-of-bounds + bad dependency
        bad_plan = {
            "project_id": "synth_multi_01",
            "plan_id": "p_bad",
            "plan_version": 1,
            "genre": "narrative",
            "story_map": [],
            "proposals": [
                {"proposal_id": "c1", "category": "cut", "operation_type": "remove_video_audio", "source_clip_id": "clip_a", "start_seconds": 9.0, "end_seconds": 11.0, "creative_reason": "cut", "approval_status": "pending"},
                {"proposal_id": "c2", "category": "cut", "operation_type": "preserve_pause", "source_clip_id": "clip_a", "start_seconds": 9.5, "end_seconds": 10.5, "creative_reason": "keep", "approval_status": "pending"},
                {"proposal_id": "c3", "category": "bgm", "operation_type": "add_bgm", "source_clip_id": "clip_a", "start_seconds": 18.0, "end_seconds": 25.0, "creative_reason": "oob", "approval_status": "pending", "dependencies": ["missing_id"]},
            ],
        }
        v_bad = validate_creative_plan(bad_plan, norm)
        assert v_bad["valid"] is False
        assert len(v_bad["conflicts"]) == 1
        assert any("protected interval" in e for e in v_bad["errors"])
        assert any("exceeds clip duration" in e for e in v_bad["errors"])
        assert any("unknown dependency" in e for e in v_bad["errors"])
        print("[PASS] 3. Compatible overlaps allowed; conflicts, protected cuts, OOB, and bad deps rejected")

        # 4. Grouped approval + targeted modification preserving unrelated approved & invalidating dependent
        am = ApprovalManager(tmp / "approvals.json")
        grp_res = apply_grouped_decision(comp_plan, am, "category", "bgm", "approved", origin="actual_human")
        assert grp_res["count"] == 1
        apply_grouped_decision(comp_plan, am, "category", "supporting_asset", "approved", origin="actual_human")
        apply_grouped_decision(comp_plan, am, "category", "zoom_transition", "approved", origin="actual_human")
        mod_res = apply_targeted_modification(comp_plan, am, "p1", {"end_seconds": 12.0}, "extend BGM 2s")
        assert mod_res["after_plan_version"] == 2
        p_map = {p["proposal_id"]: p for p in comp_plan["proposals"]}
        assert p_map["p1"]["approval_status"] == "pending"  # modified -> renewed approval required
        assert p_map["p2"]["approval_status"] == "pending"  # dependent -> invalidated
        assert p_map["p3"]["approval_status"] == "approved"  # unrelated -> preserved!
        print("[PASS] 4. Grouped approval + targeted mod preserved unrelated p3 & invalidated dependent p2")

        # 5. Preference learning requires >= 2 consistent signals and never auto-approves
        ps = PreferenceStore(tmp / "prefs.json")
        ps.record_feedback("narrative", "proj_1", "add_bgm", "approved")
        assert "tendency_add_bgm" not in ps.get_effective_preferences("narrative", "proj_1")["effective"]
        ps.record_feedback("narrative", "proj_2", "add_bgm", "approved")
        eff = ps.get_effective_preferences("narrative", "proj_3")
        assert eff["effective"]["tendency_add_bgm"] == "frequently_approved_recommendation"
        assert eff["auto_approve_enabled"] is False
        print("[PASS] 5. Preference learning: soft tendency after >=2 signals, auto_approve_enabled=False")

        # 6. Review artifact rendering
        out_dir = tmp / "out"
        paths = write_review_artifacts(out_dir, plan, val, usage)
        for p in paths.values():
            assert pathlib.Path(p).is_file()
        print("[PASS] 6. All 5 review artifacts rendered cleanly")
        print("ALL_PHASE49_TESTS_PASSED: True (6/6 suites, 0 live AI quota consumed)")
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)


if __name__ == "__main__":
    run_all()
