"""Speech-visual association module using effective human-reviewed status.

Step 4.8.7:
- Associates visual scenes, motion intervals, and keyframes with approved Phase 4.7
  speech segments without altering original transcriptions or timestamps.
- Consumes effective human review status from `validation_state.json` when available,
  rather than relying solely on Gemini's original `needs_review` flag.
- Preserves both `video_pts_seconds` and `wav_source_seconds` coordinate systems.
  When an A/V stream start offset is unresolved, marks the mapping as
  `provisional_unresolved_av_offset` and never blindly shifts timestamps.
- Identifies speech regions, silent regions, potentially active silent intervals,
  and speech-associated visual changes. Absence of speech is never treated as proof
  that footage is unnecessary.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import SCHEMA_VERSION, format_repo_path, format_timestamp


def load_speech_segments_with_effective_status(
    transcript_path: Path,
    validation_state_path: Path | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load Phase 4.7 `source_transcript.json` enriched with human-verified status."""
    transcript = json.loads(transcript_path.read_text(encoding="utf-8"))
    val_segments: dict[str, Any] = {}
    if validation_state_path is not None and validation_state_path.is_file():
        vs = json.loads(validation_state_path.read_text(encoding="utf-8"))
        val_segments = vs.get("segments", {})

    enriched: list[dict[str, Any]] = []
    for seg in transcript.get("segments", []):
        sid = seg["segment_id"]
        v_entry = val_segments.get(sid)
        provider_flag = bool(seg.get("needs_review", False))
        if v_entry is not None:
            human_approved = bool(v_entry.get("approved_by_user", False))
            human_status = v_entry.get("status", "unknown")
            effective_unresolved = human_status != "approved"
        else:
            human_approved = False
            human_status = "not_provided"
            effective_unresolved = provider_flag

        enriched.append(
            {
                "segment_id": sid,
                "wav_start_seconds": float(seg["start_seconds"]),
                "wav_end_seconds": float(seg["end_seconds"]),
                "start_seconds": float(seg["start_seconds"]),
                "end_seconds": float(seg["end_seconds"]),
                "start_timestamp": seg.get("start_timestamp", format_timestamp(seg["start_seconds"])),
                "end_timestamp": seg.get("end_timestamp", format_timestamp(seg["end_seconds"])),
                "duration_seconds": float(seg["duration_seconds"]),
                "source_text": seg.get("source_text", ""),
                "english_translation": seg.get("english_translation", ""),
                "provider_original_needs_review": provider_flag,
                "human_verification_status": human_status,
                "human_approved": human_approved,
                "effective_unresolved_review": effective_unresolved,
            }
        )

    meta = {
        "transcript_path": format_repo_path(transcript_path),
        "validation_state_path": format_repo_path(validation_state_path) if (validation_state_path and validation_state_path.is_file()) else None,
        "transcript_source_audio_path": transcript.get("source_audio_path"),
        "transcript_source_sha256": transcript.get("source_sha256"),
        "transcript_duration_seconds": transcript.get("duration_seconds"),
        "segment_count": len(enriched),
        "human_approved_count": sum(1 for s in enriched if s["human_approved"]),
        "effective_unresolved_count": sum(1 for s in enriched if s["effective_unresolved_review"]),
    }
    return meta, enriched


def _overlaps(a_start: float, a_end: float, b_start: float, b_end: float) -> bool:
    return max(a_start, b_start) < min(a_end, b_end)


def build_speech_visual_association(
    metadata: dict[str, Any],
    analysis_result: dict[str, Any],
    transcript_meta: dict[str, Any],
    speech_segments: list[dict[str, Any]],
) -> dict[str, Any]:
    """Associate visual scenes, motion, and keyframes with Phase 4.7 speech segments."""
    av_offset_s = metadata.get("audio_minus_video_start_seconds")
    has_unresolved_offset = bool(av_offset_s is not None and abs(float(av_offset_s)) > 1e-6)
    mapping_status = (
        "provisional_unresolved_av_offset"
        if has_unresolved_offset
        else "nominal_aligned_no_stream_start_offset"
    )

    video_dur = float(
        metadata["video_stream"].get("duration_seconds")
        or metadata.get("container_duration_seconds")
        or 0.0
    )

    motion_ivs = analysis_result["motion_intervals"]
    reaction_ivs = analysis_result["reaction_gesture_candidates"]
    keyframes = analysis_result["keyframes"]

    # Build silent intervals from WAV speech timeline (coordinate system explicitly labeled).
    silent_regions: list[dict[str, Any]] = []
    cursor = 0.0
    for seg in sorted(speech_segments, key=lambda s: s["wav_start_seconds"]):
        s_start = seg["wav_start_seconds"]
        s_end = seg["wav_end_seconds"]
        if s_start > cursor + 1e-4:
            silent_regions.append(
                {
                    "start_seconds": round(cursor, 6),
                    "end_seconds": round(s_start, 6),
                    "start_timestamp": format_timestamp(cursor),
                    "end_timestamp": format_timestamp(s_start),
                    "duration_seconds": round(s_start - cursor, 6),
                }
            )
        cursor = max(cursor, s_end)
    if cursor < video_dur - 1e-4:
        silent_regions.append(
            {
                "start_seconds": round(cursor, 6),
                "end_seconds": round(video_dur, 6),
                "start_timestamp": format_timestamp(cursor),
                "end_timestamp": format_timestamp(video_dur),
                "duration_seconds": round(video_dur - cursor, 6),
            }
        )

    # Identify visually active silent intervals (NEVER auto-delete!).
    active_silent_intervals: list[dict[str, Any]] = []
    for sr in silent_regions:
        overlapping_motion = [
            m for m in motion_ivs if _overlaps(sr["start_seconds"], sr["end_seconds"], m["start_seconds"], m["end_seconds"])
        ]
        overlapping_reactions = [
            r for r in reaction_ivs if _overlaps(sr["start_seconds"], sr["end_seconds"], r["start_seconds"], r["end_seconds"])
        ]
        is_visually_active = bool(overlapping_motion or overlapping_reactions)
        sr_entry = {
            **sr,
            "coordinate_system": "wav_source_seconds_provisional_against_video_pts" if has_unresolved_offset else "source_seconds",
            "is_visually_active": is_visually_active,
            "overlapping_motion_count": len(overlapping_motion),
            "overlapping_reaction_count": len(overlapping_reactions),
            "removal_policy": "preserve_pending_creative_review",
        }
        if is_visually_active:
            active_silent_intervals.append(sr_entry)

    # Associate keyframes & visual changes with each speech segment.
    segment_associations: list[dict[str, Any]] = []
    for seg in speech_segments:
        s_start = seg["wav_start_seconds"]
        s_end = seg["wav_end_seconds"]
        assoc_kfs = [
            kf["frame_id"]
            for kf in keyframes
            if (s_start - 0.15) <= float(kf["pts_seconds"]) <= (s_end + 0.15)
        ]
        assoc_motion = [
            {"start_seconds": m["start_seconds"], "end_seconds": m["end_seconds"], "peak_score": m["peak_score"]}
            for m in motion_ivs
            if _overlaps(s_start, s_end, m["start_seconds"], m["end_seconds"])
        ]
        segment_associations.append(
            {
                "segment_id": seg["segment_id"],
                "wav_source_interval": {
                    "start_seconds": s_start,
                    "end_seconds": s_end,
                    "start_timestamp": seg["start_timestamp"],
                    "end_timestamp": seg["end_timestamp"],
                },
                "provider_original_needs_review": seg["provider_original_needs_review"],
                "human_verification_status": seg["human_verification_status"],
                "human_approved": seg["human_approved"],
                "effective_unresolved_review": seg["effective_unresolved_review"],
                "source_text": seg["source_text"],
                "english_translation": seg["english_translation"],
                "associated_keyframe_ids": assoc_kfs,
                "associated_motion_intervals": assoc_motion,
            }
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "source_clip_id": metadata["source_clip_id"],
        "source_file_path": metadata["source_file_path"],
        "transcript_metadata": transcript_meta,
        "coordinate_systems": {
            "video_timeline": "normalized_video_pts_seconds (video stream start_time subtracted)",
            "audio_wav_timeline": "wav_source_seconds (from Phase 4.7 source_transcript.json)",
            "observed_audio_minus_video_start_seconds": av_offset_s,
            "mapping_status": mapping_status,
            "note": (
                f"Source audio stream starts {av_offset_s:.6f}s after video stream. "
                "Both coordinate systems are preserved separately; timestamps were NOT shifted."
                if has_unresolved_offset
                else "No stream start offset detected between audio and video."
            ),
        },
        "summary": {
            "speech_segment_count": len(speech_segments),
            "silent_region_count": len(silent_regions),
            "visually_active_silent_interval_count": len(active_silent_intervals),
            "human_approved_count": transcript_meta["human_approved_count"],
            "effective_unresolved_count": transcript_meta["effective_unresolved_count"],
        },
        "silent_regions_policy": "Absence of speech is never proof that footage is unnecessary.",
        "visually_active_silent_intervals": active_silent_intervals,
        "silent_regions": silent_regions,
        "segment_associations": segment_associations,
    }
