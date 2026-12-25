"""Build Phase 4.10 project timelines, sync report, and draft preview for phase4_real_test.

Leaves all 16 creative proposals in PENDING state (zero auto-approval!).
Never modifies raw/ footage or existing Phase 4.7 transcripts.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from timeline.engine import TimelineProject, build_source_entry
from timeline.history import TimelineHistory
from timeline.preview_renderer import render_draft_preview
from timeline.sync_verifier import verify_source_av_sync

REPO_ROOT = Path(__file__).resolve().parent.parent


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    raw_real = REPO_ROOT / "raw" / "phase4_real_test.mp4"
    raw_short = REPO_ROOT / "raw" / "phase4_test.mp4"
    wav_real = REPO_ROOT / "cache" / "audio" / "phase4_real_test.wav"
    wav_short = REPO_ROOT / "cache" / "audio" / "phase4_test.wav"
    plan_path = REPO_ROOT / "projects" / "phase4_real_test" / "creative_plan" / "creative_plan.json"
    out_dir = REPO_ROOT / "projects" / "phase4_real_test" / "timeline"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Verify A/V sync for both real raw videos (read-only)
    sync_real = verify_source_av_sync(raw_real, wav_real)
    sync_short = verify_source_av_sync(raw_short, wav_short)
    sync_report = {
        "phase4_real_test": sync_real,
        "phase4_test": sync_short,
    }
    (out_dir / "sync_verification.json").write_text(json.dumps(sync_report, indent=2) + "\n", encoding="utf-8")

    # 2. Build immutable source inventory + assembly + draft edited timeline
    raw_sha = sha256_file(raw_real)
    proj = TimelineProject("phase4_real_test", output_orientation="landscape")
    proj.add_source(
        build_source_entry(
            source_id="phase4_real_test_5e8cca82",
            file_path="raw/phase4_real_test.mp4",
            source_sha256=raw_sha,
            duration_s=sync_real["video_stream"]["duration_seconds"],
            width=3840,
            height=2160,
            fps_num=30,
            fps_den=1,
            has_audio=True,
            sample_rate=48000,
            channels=2,
            audio_offset_s=sync_real["audio_minus_video_start_seconds"],
            is_vfr=True,
            sync_status="stream_offset_verified_perceptual_unverified",
        )
    )
    occ_id = proj.append_occurrence("phase4_real_test_5e8cca82")

    # Register deferred future creative proposals & anchors from Phase 4.9 (all remain PENDING)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    for p in plan.get("proposals", []):
        if p["operation_type"] in ("add_bgm", "add_sfx", "cover_visual_keep_narration", "insert_meme", "emphasis_zoom", "reframe", "color_correction", "caption_emphasis_hint"):
            proj.deferred_proposals.append(
                {
                    "proposal_id": p["proposal_id"],
                    "operation_type": p["operation_type"],
                    "source_range": [p["start_seconds"], p["end_seconds"]],
                    "approval_status": "pending",
                    "execution_phase": "deferred_to_phase_5_to_8",
                }
            )
            if p["operation_type"] in ("cover_visual_keep_narration", "insert_meme", "add_bgm"):
                proj.add_effect_anchor(
                    anchor_id=f"anc_{p['proposal_id']}",
                    template_or_asset_id=",".join(p.get("asset_request_ids", [])) or p["operation_type"],
                    layer=p["category"],
                    source_id="phase4_real_test_5e8cca82",
                    start_s=p["start_seconds"],
                    end_s=p["end_seconds"],
                    occurrence_id=occ_id,
                )

    # Save committed baseline (unaltered full 47.5587s) in timeline history
    history = TimelineHistory(out_dir / "timeline_history.json")
    if history.current_revision is None:
        base_dicts = proj.to_dicts()
        history.commit(
            base_dicts["edited_timeline"],
            operation_ids=[],
            reason="Initial unedited baseline assembly (all 16 creative proposals remain pending).",
            source_hashes={"phase4_real_test_5e8cca82": raw_sha},
            is_draft=False,
        )

    # Apply prop_001 (0.0-3.7s) & prop_003 (45.5-47.5587s) into a SEPARATE DRAFT ONLY
    # while explicitly protecting prop_004 (19.128-20.264s reflective pause)
    proj.add_protected_interval("phase4_real_test_5e8cca82", 19.128, 20.264, reason="prop_004 reflective pause")
    op1 = proj.remove_source_range("phase4_real_test_5e8cca82", 0.0, 3.7, ripple=True, operation_id="prop_001", reason="DRAFT: trim countdown/pre-roll")
    op3 = proj.remove_source_range("phase4_real_test_5e8cca82", 45.5, sync_real["video_stream"]["duration_seconds"], ripple=True, operation_id="prop_003", reason="DRAFT: trim trailing Cut it. cue")

    draft_dicts = proj.to_dicts()
    draft_dicts["edited_timeline"]["draft_status"] = "draft_only_awaiting_human_approval"
    (out_dir / "source_inventory.json").write_text(json.dumps(draft_dicts["source_inventory"], indent=2) + "\n", encoding="utf-8")
    (out_dir / "assembly_timeline.json").write_text(json.dumps(draft_dicts["assembly_timeline"], indent=2) + "\n", encoding="utf-8")
    (out_dir / "edited_timeline_draft.json").write_text(json.dumps(draft_dicts["edited_timeline"], indent=2) + "\n", encoding="utf-8")

    # Coordinate mapping sample
    mapping_sample = {
        "source_10_0_to_edited": proj.map_source_to_edited("phase4_real_test_5e8cca82", 10.0),
        "source_1_5_removed": proj.map_source_to_edited("phase4_real_test_5e8cca82", 1.5),
        "source_19_5_pause": proj.map_source_to_edited("phase4_real_test_5e8cca82", 19.5),
        "edited_0_0_to_source": proj.map_edited_to_source(0.0),
    }
    (out_dir / "timeline_mapping.json").write_text(json.dumps(mapping_sample, indent=2) + "\n", encoding="utf-8")

    # 3. Render lightweight 480p DRAFT preview MP4 (cached!)
    preview_mp4 = out_dir / "previews" / "phase4_real_test_draft_480p.mp4"
    prev_res = render_draft_preview(
        edited_timeline=draft_dicts["edited_timeline"],
        sources=proj.sources,
        output_mp4=preview_mp4,
        workspace_root=REPO_ROOT,
        target_short_side=480,
        target_fps=30,
        backend="cpu",
    )

    # Confirm raw file hash unchanged!
    assert sha256_file(raw_real) == raw_sha

    review_md = [
        "# Timeline Draft Review — `phase4_real_test`",
        "",
        f"- **Status:** `DRAFT_ONLY_AWAITING_HUMAN_APPROVAL` (committed baseline remains full `{sync_real['video_stream']['duration_seconds']:.4f}s`)",
        f"- **Draft Duration:** `{draft_dicts['edited_timeline']['total_duration_seconds']:.4f}s` (removed `{op1['removed_duration_seconds'] + op3['removed_duration_seconds']:.4f}s`)",
        f"- **Protected Pause (`prop_004`):** `19.128–20.264s` source -> `{mapping_sample['source_19_5_pause']['matches'][0]['edited_seconds']:.3f}s` edited (preserved)",
        f"- **Audio Offset Cause:** `{sync_real['classified_cause']}`",
        f"- **Perceptual Lip Sync:** `{sync_real['perceptual_lip_sync']}`",
        f"- **Draft Preview MP4:** `{preview_mp4}` (`{prev_res['processing_time_seconds']}s`, `{prev_res['file_size_bytes']} B`, backend=`{prev_res['backend_used']}`, cache_hit=`{prev_res['cache_hit']}`)",
        f"- **Raw SHA-256 Unchanged:** `{raw_sha[:16]}...` (PASS)",
        "",
        "| Operation | Source Range | Edited Status | Delta | Approval |",
        "| :--- | :--- | :--- | :--- | :--- |",
        f"| `prop_001` | `0.000–3.700s` | Removed (ripple) | `-{op1['removed_duration_seconds']:.3f}s` | `pending` |",
        "| `prop_004` | `19.128–20.264s` | Preserved (protected) | `0.000s` | `pending` |",
        f"| `prop_003` | `45.500–{sync_real['video_stream']['duration_seconds']:.3f}s` | Removed (ripple) | `-{op3['removed_duration_seconds']:.3f}s` | `pending` |",
    ]
    (out_dir / "timeline_review.md").write_text("\n".join(review_md) + "\n", encoding="utf-8")

    print(f"DRAFT PREVIEW OK: {preview_mp4} ({prev_res['target_resolution']}@{prev_res['target_fps']}fps, {prev_res['video_frames_written']}f, audio_dur={prev_res['audio_duration_seconds']}s, time={prev_res['processing_time_seconds']}s, size={prev_res['file_size_bytes']}B, mem={prev_res['peak_python_traced_memory_mb']}MB, cache_hit={prev_res['cache_hit']})")
    print(f"ORIGINAL={sync_real['video_stream']['duration_seconds']:.4f}s | DRAFT={draft_dicts['edited_timeline']['total_duration_seconds']:.4f}s | RAW_HASH_UNCHANGED=True")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
