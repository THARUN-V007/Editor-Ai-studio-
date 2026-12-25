"""Normalized creative analysis input builder (Steps 2 & 3).

Combines existing Phase 4.7 effective transcripts (preserving historical provider
uncertainty while respecting human approvals like seg_0011) and Phase 4.8 visual
manifests/contact sheets/inspection clips across one or more source clips.

Never modifies original media or transcript files. Preserves unresolved A/V
offsets verbatim and marks affected precise cut points provisional.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import PLAN_SCHEMA_VERSION
from .profiles import GENRE_CREATIVE_PROFILES, resolve_editing_intensity


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def build_normalized_clip(
    source_clip_id: str,
    visual_manifest_path: Path | None = None,
    transcript_path: Path | None = None,
    validation_state_path: Path | None = None,
    protected_intervals: list[dict[str, float]] | None = None,
    manual_exclusions: list[dict[str, float]] | None = None,
    source_duration_override_s: float | None = None,
    role: str = "primary",
) -> dict[str, Any]:
    """Build one normalized source clip record without mutating any source files."""
    vm: dict[str, Any] = _read_json(visual_manifest_path) if (visual_manifest_path and visual_manifest_path.is_file()) else {}
    src_meta = vm.get("source_metadata", {})
    v_stream = src_meta.get("video_stream", {})
    a_stream = src_meta.get("audio_stream")

    duration_s = float(
        source_duration_override_s
        if source_duration_override_s is not None
        else (v_stream.get("duration_seconds") or src_meta.get("container_duration_seconds") or 0.0)
    )
    av_offset = src_meta.get("audio_minus_video_start_seconds")
    has_unresolved_offset = bool(av_offset is not None and abs(float(av_offset)) > 1e-6)

    # Load effective human-reviewed transcript
    val_segs: dict[str, Any] = {}
    if validation_state_path is not None and validation_state_path.is_file():
        val_segs = _read_json(validation_state_path).get("segments", {})

    effective_segments: list[dict[str, Any]] = []
    speech_dur_s = 0.0
    if transcript_path is not None and transcript_path.is_file():
        tr = _read_json(transcript_path)
        for seg in tr.get("segments", []):
            sid = seg["segment_id"]
            v_entry = val_segs.get(sid)
            provider_uncertain = bool(seg.get("needs_review", False))
            if v_entry is not None:
                human_approved = bool(v_entry.get("approved_by_user", False))
                human_status = v_entry.get("status", "unknown")
                effective_unresolved = human_status != "approved"
            else:
                human_approved = False
                human_status = "not_provided"
                effective_unresolved = provider_uncertain

            seg_dur = float(seg.get("duration_seconds", 0.0))
            speech_dur_s += seg_dur
            effective_segments.append(
                {
                    "segment_id": sid,
                    "start_seconds": float(seg["start_seconds"]),
                    "end_seconds": float(seg["end_seconds"]),
                    "duration_seconds": seg_dur,
                    "source_text": seg.get("source_text", ""),
                    "english_translation": seg.get("english_translation", ""),
                    "provider_original_needs_review": provider_uncertain,
                    "uncertain_words_historical": list(seg.get("uncertain_words", [])),
                    "human_verification_status": human_status,
                    "human_approved": human_approved,
                    "effective_unresolved_review": effective_unresolved,
                    "timing_precision": "estimated_vad_region",
                }
            )

    # Load concise visual references (scenes, keyframes, contact sheets)
    scenes: list[dict[str, Any]] = []
    keyframes: list[dict[str, Any]] = []
    contact_sheets: list[str] = []
    motion_mean = 0.0
    quality_finding_count = 0

    if visual_manifest_path is not None and visual_manifest_path.is_file():
        v_dir = visual_manifest_path.parent
        scenes_p = v_dir / "scenes.json"
        if scenes_p.is_file():
            scenes = _read_json(scenes_p).get("scenes", [])
        kfs_p = v_dir / "keyframes.json"
        if kfs_p.is_file():
            kf_data = _read_json(kfs_p)
            keyframes = [
                {
                    "frame_id": k["frame_id"],
                    "pts_seconds": k["pts_seconds"],
                    "timestamp": k["timestamp"],
                    "scene_id": k.get("scene_id"),
                    "selection_reasons": k.get("selection_reasons", []),
                }
                for k in kf_data.get("keyframes", [])
            ]
            contact_sheets = [str((v_dir / s["relative_path"]).resolve()) for s in kf_data.get("contact_sheets", [])]
        mq_p = v_dir / "motion_quality.json"
        if mq_p.is_file():
            mq = _read_json(mq_p)
            motion_mean = float(mq.get("motion_summary", {}).get("mean_motion_score", 0.0))
            quality_finding_count = int(mq.get("quality_summary", {}).get("finding_count", 0))

    return {
        "source_clip_id": source_clip_id,
        "role": role,
        "source_file_path": vm.get("source_file_path"),
        "source_sha256": vm.get("source_sha256"),
        "duration_seconds": round(duration_s, 6),
        "resolution": f"{v_stream.get('display_width', 0)}x{v_stream.get('display_height', 0)}" if v_stream else None,
        "orientation": v_stream.get("display_orientation", "unknown"),
        "is_vfr_indicator": bool(v_stream.get("is_vfr_indicator", False)),
        "has_audio": a_stream is not None or bool(effective_segments),
        "audio_minus_video_start_seconds": av_offset,
        "sync_status": "provisional_unresolved_av_offset" if has_unresolved_offset else "aligned_no_offset",
        "speech_density": round(speech_dur_s / duration_s, 3) if duration_s > 0 else 0.0,
        "mean_motion_score": motion_mean,
        "quality_finding_count": quality_finding_count,
        "effective_unresolved_transcript_count": sum(1 for s in effective_segments if s["effective_unresolved_review"]),
        "transcript_segments": effective_segments,
        "scenes": scenes,
        "keyframes": keyframes,
        "contact_sheets": contact_sheets,
        "protected_intervals": list(protected_intervals or []),
        "manual_exclusions": list(manual_exclusions or []),
    }


def build_normalized_project_input(
    project_id: str,
    genre: str,
    clips: list[dict[str, Any]],
    requested_intensity: str = "auto",
    output_orientation: str = "landscape",
    user_instructions: list[str] | None = None,
    preferences: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble the complete normalized project input for Phase 4.9 planning."""
    profile = GENRE_CREATIVE_PROFILES.get(genre, GENRE_CREATIVE_PROFILES["narrative"])
    mean_motion = sum(float(c.get("mean_motion_score", 0.0)) for c in clips) / max(1, len(clips))
    mean_speech = sum(float(c.get("speech_density", 0.0)) for c in clips) / max(1, len(clips))
    intensity = resolve_editing_intensity(
        genre=profile.genre,
        requested_intensity=requested_intensity,
        motion_mean_score=mean_motion,
        speech_density=mean_speech,
    )

    return {
        "schema_version": PLAN_SCHEMA_VERSION,
        "project_id": project_id,
        "genre": profile.genre,
        "reference_profile": {
            "name": profile.reference_name,
            "url": profile.reference_url,
            "verification_note": profile.verification_note,
            "base_captions_enabled": profile.base_captions_enabled,
            "ai_cuts_allowed_after_approval": profile.ai_cuts_allowed_after_approval,
        },
        "editing_intensity": intensity,
        "output_orientation": output_orientation,
        "timelines": {
            "original_source": "Authoritative per-clip source coordinates (never modified).",
            "assembly": [c["source_clip_id"] for c in clips],
            "edited": "Future timeline produced only after human approval (Phase 4.10).",
        },
        "clip_count": len(clips),
        "total_duration_seconds": round(sum(float(c["duration_seconds"]) for c in clips), 6),
        "clips": clips,
        "user_instructions": list(user_instructions or []),
        "effective_preferences": dict(preferences or {}),
    }
