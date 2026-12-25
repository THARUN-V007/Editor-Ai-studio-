"""Canonical Operation Capability Registry & Semantic Duplicate Detector (Phase 5B.3).

Single source of truth shared by:
- Creative Director
- Proposal validation
- Approval system
- Timeline executor
- Visual executor & compositor
- Asset management
- Dashboard UI & friendly presentation layer

Zero contradictory hardcoded lists. An operation is marked 'supported' ONLY when
a real deterministic execution handler exists.
"""

from __future__ import annotations

from typing import Any

# Friendly status labels shown to the user (internal key -> human label)
STATUS_LABELS: dict[str, str] = {
    "pending_approval": "Needs Your Review",
    "approved_awaiting_execution": "Ready to Apply",
    "applied": "Applied",
    "included_in_preview": "Included in Current Preview",
    "waiting_for_image": "Waiting for Image",
    "waiting_for_footage": "Waiting for Footage",
    "permission_verification_needed": "Permission Verification Needed",
    "needs_config": "Needs Configuration",
    "already_suggested": "Already Suggested",
    "already_satisfied": "Already Satisfied",
    "advisory": "Helpful Guidance",
    "planned_later": "Planned for Later Update",
    "rejected": "Rejected",
    "deferred": "Deferred",
    "unsupported": "Cannot Apply Automatically",
    "failed": "Failed — Retry Available",
}

OPERATION_REGISTRY: dict[str, dict[str, Any]] = {
    # --- Timeline Operations (Phase 4.10) ---
    "remove_video_audio": {
        "operation_id": "remove_video_audio",
        "display_name": "Remove unwanted footage",
        "category": "timeline",
        "handler": "timeline_executor",
        "phase": "4.10",
        "status": "supported",
        "coordinate_basis": "source",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "cut_remove",
    },
    "mute_audio": {
        "operation_id": "mute_audio",
        "display_name": "Mute audio segment",
        "category": "timeline",
        "handler": "timeline_executor",
        "phase": "4.10",
        "status": "supported",
        "coordinate_basis": "source",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "mute_audio",
    },
    "protect_interval": {
        "operation_id": "protect_interval",
        "display_name": "Protect this moment from cuts",
        "category": "timeline",
        "handler": "timeline_executor",
        "phase": "4.10",
        "status": "supported",
        "coordinate_basis": "source",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": False,
        "duplicate_group": "protect",
    },
    "preserve_pause": {
        "operation_id": "preserve_pause",
        "display_name": "Keep this natural pause",
        "category": "timeline",
        "handler": "timeline_executor",
        "phase": "4.10",
        "status": "supported",
        "coordinate_basis": "source",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": False,
        "duplicate_group": "protect",
    },
    "trim_clip": {
        "operation_id": "trim_clip",
        "display_name": "Trim clip boundary",
        "category": "timeline",
        "handler": "timeline_executor",
        "phase": "4.10",
        "status": "supported",
        "coordinate_basis": "source",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "trim",
    },
    # --- Visual Framing / Zoom / Motion Operations (Phase 5 / 5A / 5B.3) ---
    "reframe": {
        "operation_id": "reframe",
        "display_name": "Improve framing",
        "category": "visual",
        "handler": "visual_executor",
        "phase": "5B.3",
        "status": "supported",
        "coordinate_basis": "source",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "reframe_framing",
    },
    "emphasis_zoom": {
        "operation_id": "emphasis_zoom",
        "display_name": "Zoom in for emphasis",
        "category": "visual",
        "handler": "visual_executor",
        "phase": "5B.3",
        "status": "supported",
        "coordinate_basis": "source",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "zoom_emphasis",
    },
    "punch_in": {
        "operation_id": "punch_in",
        "display_name": "Quick zoom in",
        "category": "visual",
        "handler": "visual_executor",
        "phase": "5A",
        "status": "supported",
        "coordinate_basis": "edited",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "zoom_emphasis",
    },
    "punch_out": {
        "operation_id": "punch_out",
        "display_name": "Quick zoom out",
        "category": "visual",
        "handler": "visual_executor",
        "phase": "5A",
        "status": "supported",
        "coordinate_basis": "edited",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "zoom_emphasis",
    },
    "smooth_push_in": {
        "operation_id": "smooth_push_in",
        "display_name": "Slowly zoom in",
        "category": "visual",
        "handler": "visual_executor",
        "phase": "5A",
        "status": "supported",
        "coordinate_basis": "edited",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "zoom_emphasis",
    },
    "smooth_pull_out": {
        "operation_id": "smooth_pull_out",
        "display_name": "Slowly zoom out",
        "category": "visual",
        "handler": "visual_executor",
        "phase": "5A",
        "status": "supported",
        "coordinate_basis": "edited",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "zoom_emphasis",
    },
    "subject_crop_portrait": {
        "operation_id": "subject_crop_portrait",
        "display_name": "Focus the frame on your face",
        "category": "visual",
        "handler": "visual_executor",
        "phase": "5A",
        "status": "supported",
        "coordinate_basis": "edited",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "reframe_framing",
    },
    "lower_third": {
        "operation_id": "lower_third",
        "display_name": "Add introductory text",
        "category": "graphics",
        "handler": "visual_executor",
        "phase": "5",
        "status": "supported",
        "coordinate_basis": "edited",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "graphic_lower_third",
    },
    "animated_text": {
        "operation_id": "animated_text",
        "display_name": "Add animated editorial text",
        "category": "graphics",
        "handler": "visual_executor",
        "phase": "5B.4",
        "status": "supported",
        "coordinate_basis": "edited",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "graphic_text",
    },
    "quote_card": {
        "operation_id": "quote_card",
        "display_name": "Highlight an important statement",
        "category": "graphics",
        "handler": "visual_executor",
        "phase": "5",
        "status": "supported",
        "coordinate_basis": "edited",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "graphic_quote",
    },
    # --- Asset-Backed Visual Operations (Phase 5B.3) ---
    "cover_visual_keep_narration": {
        "operation_id": "cover_visual_keep_narration",
        "display_name": "Show supporting footage while you speak",
        "category": "broll",
        "handler": "visual_executor",
        "phase": "5B.3",
        "status": "supported",
        "coordinate_basis": "source",
        "requires_asset": True,
        "preferred_asset_kind": "video_or_image",
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "broll_coverage",
    },
    "insert_meme": {
        "operation_id": "insert_meme",
        "display_name": "Add a funny reaction",
        "category": "meme",
        "handler": "visual_executor",
        "phase": "5B.3",
        "status": "supported",
        "coordinate_basis": "source",
        "requires_asset": True,
        "preferred_asset_kind": "image_or_video",
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "meme_overlay",
    },
    "image_overlay": {
        "operation_id": "image_overlay",
        "display_name": "Show image overlay",
        "category": "broll",
        "handler": "visual_executor",
        "phase": "5A",
        "status": "supported",
        "coordinate_basis": "edited",
        "requires_asset": True,
        "preferred_asset_kind": "image",
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "broll_overlay",
    },
    "fullscreen_cutaway": {
        "operation_id": "fullscreen_cutaway",
        "display_name": "Show full-screen image cutaway",
        "category": "broll",
        "handler": "visual_executor",
        "phase": "5A",
        "status": "supported",
        "coordinate_basis": "edited",
        "requires_asset": True,
        "preferred_asset_kind": "image",
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "broll_coverage",
    },
    "video_cutaway": {
        "operation_id": "video_cutaway",
        "display_name": "Show full-screen video cutaway",
        "category": "broll",
        "handler": "visual_executor",
        "phase": "5B.3",
        "status": "supported",
        "coordinate_basis": "edited",
        "requires_asset": True,
        "preferred_asset_kind": "video",
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "broll_coverage",
    },
    "video_overlay": {
        "operation_id": "video_overlay",
        "display_name": "Show video overlay",
        "category": "broll",
        "handler": "visual_executor",
        "phase": "5B.3",
        "status": "supported",
        "coordinate_basis": "edited",
        "requires_asset": True,
        "preferred_asset_kind": "video",
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "broll_overlay",
    },
    "pip_overlay": {
        "operation_id": "pip_overlay",
        "display_name": "Show picture-in-picture clip",
        "category": "broll",
        "handler": "visual_executor",
        "phase": "5B.3",
        "status": "supported",
        "coordinate_basis": "edited",
        "requires_asset": True,
        "preferred_asset_kind": "video_or_image",
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "broll_overlay",
    },
    # --- Transcript Metadata Directive ---
    "exclude_transcription": {
        "operation_id": "exclude_transcription",
        "display_name": "Ignore unwanted speech",
        "category": "transcription",
        "handler": "transcript_metadata",
        "phase": "5B.3",
        "status": "supported",
        "coordinate_basis": "source",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": False,
        "duplicate_group": "exclude_speech",
    },
    # --- Advisory ---
    "keep_opening": {
        "operation_id": "keep_opening",
        "display_name": "Keep the original opening",
        "category": "structure",
        "handler": "advisory",
        "phase": "4.9",
        "status": "advisory",
        "coordinate_basis": "source",
        "requires_asset": False,
        "requires_approval": False,
        "invalidates_preview": False,
        "duplicate_group": "keep_opening",
    },
    # --- Deferred Future-Phase Operations ---
    "add_bgm": {
        "operation_id": "add_bgm",
        "display_name": "Add background music",
        "category": "audio",
        "handler": None,
        "phase": "Phase 6",
        "status": "deferred",
        "coordinate_basis": "source",
        "requires_asset": True,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "bgm",
    },
    "add_sfx": {
        "operation_id": "add_sfx",
        "display_name": "Add sound effect",
        "category": "audio",
        "handler": None,
        "phase": "Phase 6",
        "status": "deferred",
        "coordinate_basis": "source",
        "requires_asset": True,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "sfx",
    },
    "color_correction": {
        "operation_id": "color_correction",
        "display_name": "Improve colours and lighting",
        "category": "color",
        "handler": None,
        "phase": "Phase 7",
        "status": "deferred",
        "coordinate_basis": "source",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "color_grade",
    },
    "caption_emphasis_hint": {
        "operation_id": "caption_emphasis_hint",
        "display_name": "Generate English captions",
        "category": "captions",
        "handler": None,
        "phase": "Phase 8",
        "status": "deferred",
        "coordinate_basis": "source",
        "requires_asset": False,
        "requires_approval": True,
        "invalidates_preview": True,
        "duplicate_group": "captions",
    },
}


def get_op_spec(operation_type: str) -> dict[str, Any]:
    return OPERATION_REGISTRY.get(
        operation_type,
        {
            "operation_id": operation_type,
            "display_name": operation_type.replace("_", " ").capitalize(),
            "category": "other",
            "handler": None,
            "phase": "unknown",
            "status": "unsupported",
            "coordinate_basis": "source",
            "requires_asset": False,
            "requires_approval": True,
            "invalidates_preview": True,
            "duplicate_group": operation_type,
        },
    )


def get_timeline_executable_ops() -> frozenset[str]:
    return frozenset(k for k, v in OPERATION_REGISTRY.items() if v.get("handler") == "timeline_executor" and v.get("status") == "supported")


def get_visual_executable_ops() -> frozenset[str]:
    return frozenset(k for k, v in OPERATION_REGISTRY.items() if v.get("handler") == "visual_executor" and v.get("status") == "supported")


def map_source_interval_to_edited(
    source_start: float,
    source_end: float,
    edited_timeline: dict[str, Any] | None,
) -> dict[str, Any]:
    """Map a [source_start, source_end) interval into edited timeline coordinates.

    Returns status: 'mapped' | 'partial' | 'already_removed'.
    Never blindly subtracts cut durations — reads actual segment mappings.
    """
    if not edited_timeline or not edited_timeline.get("segments"):
        return {
            "status": "mapped",
            "edited_start_seconds": round(max(0.0, source_start), 4),
            "edited_end_seconds": round(max(0.0, source_end), 4),
        }

    total_req = max(0.001, source_end - source_start)
    covered = 0.0
    ed_min: float | None = None
    ed_max: float | None = None

    for seg in edited_timeline["segments"]:
        if seg.get("kind") != "media":
            continue
        s_in = float(seg["source_in_seconds"])
        s_out = float(seg["source_out_seconds"])
        e_in = float(seg["edited_start_seconds"])
        ov_0 = max(source_start, s_in)
        ov_1 = min(source_end, s_out)
        if ov_1 > ov_0:
            covered += ov_1 - ov_0
            m0 = e_in + (ov_0 - s_in)
            m1 = e_in + (ov_1 - s_in)
            ed_min = m0 if ed_min is None else min(ed_min, m0)
            ed_max = m1 if ed_max is None else max(ed_max, m1)

    if ed_min is None or ed_max is None or covered <= 0.01:
        return {"status": "already_removed", "edited_start_seconds": None, "edited_end_seconds": None}

    ratio = covered / total_req
    return {
        "status": "mapped" if ratio >= 0.85 else "partial",
        "edited_start_seconds": round(ed_min, 4),
        "edited_end_seconds": round(ed_max, 4),
        "coverage_ratio": round(ratio, 3),
    }


def _interval_overlap_ratio(a0: float, a1: float, b0: float, b1: float) -> float:
    inter = max(0.0, min(a1, b1) - max(a0, b0))
    if inter <= 0:
        return 0.0
    union = max(0.001, max(a1, b1) - min(a0, b0))
    return inter / union


def annotate_semantic_duplicates(proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect exact & near duplicates across repeated AI planning sessions.

    Preserves the first canonical proposal and links later matching proposals with
    duplicate_of / duplicate_kind without deleting historical approval provenance.
    """
    canonicals: list[dict[str, Any]] = []
    out: list[dict[str, Any]] = []

    for p in proposals:
        item = dict(p)
        op_type = str(item.get("operation_type", ""))
        spec = get_op_spec(op_type)
        grp = spec.get("duplicate_group", op_type)
        s0 = float(item.get("start_seconds", 0.0))
        s1 = float(item.get("end_seconds", s0))
        clip = str(item.get("source_clip_id", ""))
        params = item.get("parameters") or {}
        z_end = params.get("zoom_end", params.get("scale_relative_to_baseline", params.get("suggested_scale_factor")))

        matched_canon: dict[str, Any] | None = None
        dup_kind: str | None = None

        # Only deduplicate within same clip + same semantic group + overlapping interval
        for c in canonicals:
            if c["clip"] != clip or c["grp"] != grp:
                continue
            iou = _interval_overlap_ratio(s0, s1, c["s0"], c["s1"])
            if iou >= 0.85:
                if z_end is None or c["z_end"] is None or abs(float(z_end) - float(c["z_end"])) <= 0.025:
                    matched_canon = c
                    dup_kind = "exact_duplicate"
                    break
                matched_canon = c
                dup_kind = "near_duplicate"
                break
            if iou >= 0.65:
                matched_canon = c
                dup_kind = "near_duplicate"
                break

        if matched_canon is not None:
            item["duplicate_of"] = matched_canon["proposal_id"]
            item["duplicate_kind"] = dup_kind
        else:
            item["duplicate_of"] = None
            item["duplicate_kind"] = None
            canonicals.append(
                {
                    "proposal_id": item["proposal_id"],
                    "grp": grp,
                    "clip": clip,
                    "s0": s0,
                    "s1": s1,
                    "z_end": z_end,
                }
            )
        out.append(item)
    return out


def adapt_proposal_to_visual_op(
    proposal: dict[str, Any],
    edited_timeline: dict[str, Any],
    *,
    bound_asset_path: str | None = None,
    bound_asset_kind: str | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Translate a canonical proposal into a compositor-ready visual_plan operation.

    Returns (visual_op_dict, error_or_skip_reason).
    """
    op_type = str(proposal.get("operation_type", ""))
    params = dict(proposal.get("parameters") or {})
    spec = get_op_spec(op_type)
    if spec.get("handler") != "visual_executor":
        return None, f"Operation '{op_type}' is not handled by visual_executor."

    s0 = float(proposal.get("start_seconds", 0.0))
    s1 = float(proposal.get("end_seconds", s0))
    if spec.get("coordinate_basis") == "source":
        m = map_source_interval_to_edited(s0, s1, edited_timeline)
        if m["status"] == "already_removed":
            return None, "already_removed"
        ed_s0, ed_s1 = float(m["edited_start_seconds"]), float(m["edited_end_seconds"])
    else:
        ed_s0, ed_s1 = s0, s1

    total_ed = float(edited_timeline.get("total_duration_seconds", ed_s1))
    ed_s0 = max(0.0, min(total_ed, ed_s0))
    ed_s1 = max(ed_s0, min(total_ed, ed_s1))
    if ed_s1 <= ed_s0 + 0.05:
        return None, "interval_too_short_after_mapping"

    pid = str(proposal["proposal_id"])
    ax = float(params.get("anchor_x", 0.5))
    ay = float(params.get("anchor_y", 0.38))

    if op_type == "emphasis_zoom":
        z_from = float(params.get("zoom_start", params.get("zoom_from", 1.0)))
        z_to = float(params.get("zoom_end", params.get("zoom_to", params.get("scale_relative_to_baseline", 1.08))))
        return {
            "proposal_id": pid,
            "source_operation_type": op_type,
            "operation_type": "smooth_push_in" if z_to >= z_from else "smooth_pull_out",
            "display_name": spec["display_name"],
            "edited_start_seconds": round(ed_s0, 4),
            "edited_end_seconds": round(ed_s1, 4),
            "zoom_from": z_from,
            "zoom_to": z_to,
            "zoom_factor": z_to,
            "anchor_x": ax,
            "anchor_y": ay,
            "easing": str(params.get("easing", "ease_in_out")),
            "enabled": True,
        }, None

    if op_type == "reframe":
        scale = float(params.get("suggested_scale_factor", params.get("zoom_factor", 1.12)))
        pan = str(params.get("pan_bias", "")).lower()
        if "right" in pan:
            ax = min(0.65, ax + 0.04)
        if "left" in pan:
            ax = max(0.35, ax - 0.04)
        if "up" in pan:
            ay = max(0.28, ay - 0.04)
        return {
            "proposal_id": pid,
            "source_operation_type": op_type,
            "operation_type": "smooth_push_in",
            "display_name": spec["display_name"],
            "edited_start_seconds": round(ed_s0, 4),
            "edited_end_seconds": round(ed_s1, 4),
            "zoom_from": scale,
            "zoom_to": scale,
            "zoom_factor": scale,
            "anchor_x": ax,
            "anchor_y": ay,
            "easing": "linear",
            "enabled": True,
        }, None

    if op_type in ("punch_in", "punch_out", "smooth_push_in", "smooth_pull_out"):
        return {
            "proposal_id": pid,
            "source_operation_type": op_type,
            "operation_type": op_type,
            "display_name": spec["display_name"],
            "edited_start_seconds": round(ed_s0, 4),
            "edited_end_seconds": round(ed_s1, 4),
            "zoom_from": float(params.get("zoom_from", 1.0)),
            "zoom_to": float(params.get("zoom_to", params.get("zoom_factor", 1.08))),
            "zoom_factor": float(params.get("zoom_factor", params.get("zoom_to", 1.08))),
            "anchor_x": ax,
            "anchor_y": ay,
            "easing": str(params.get("easing", "ease_in_out")),
            "enabled": True,
        }, None

    if op_type in ("lower_third", "quote_card", "animated_text"):
        tmpl_map = {
            "lower_third": "LowerThird",
            "quote_card": "QuoteReveal",
            "animated_text": "AnimatedTextEmphasis",
        }
        title = str(params.get("title") or params.get("text") or proposal.get("creative_reason") or "THARUN'S TAKE")[:48]
        subtitle = str(params.get("subtitle") or "")[:64]
        return {
            "proposal_id": pid,
            "source_operation_type": op_type,
            "operation_type": op_type,
            "display_name": spec["display_name"],
            "edited_start_seconds": round(ed_s0, 4),
            "edited_end_seconds": round(ed_s1, 4),
            "template_id": str(params.get("template_id") or tmpl_map[op_type]),
            "template_props": {
                "title": title,
                "subtitle": subtitle,
                "accentText": str(params.get("accent_text") or ""),
            },
            "position": str(params.get("position") or ("bottom" if op_type == "lower_third" else "center")),
            "enabled": True,
        }, None

    if op_type in ("cover_visual_keep_narration", "insert_meme", "image_overlay", "fullscreen_cutaway", "video_cutaway", "video_overlay", "pip_overlay"):
        asset_path = bound_asset_path or params.get("local_asset_path")
        if not asset_path:
            return None, "missing_asset"
        is_video = (bound_asset_kind == "video") or str(asset_path).lower().endswith((".mp4", ".mov", ".webm", ".mkv"))
        if op_type in ("cover_visual_keep_narration", "fullscreen_cutaway", "video_cutaway"):
            comp_type = "video_cutaway" if is_video else "fullscreen_cutaway"
        elif op_type == "pip_overlay":
            comp_type = "pip_overlay"
        else:
            comp_type = "video_overlay" if is_video else "image_overlay"
        return {
            "proposal_id": pid,
            "source_operation_type": op_type,
            "operation_type": comp_type,
            "display_name": spec["display_name"],
            "edited_start_seconds": round(ed_s0, 4),
            "edited_end_seconds": round(ed_s1, 4),
            "local_asset_path": str(asset_path),
            "media_kind": "video" if is_video else "image",
            "mute_asset_audio": True,
            "keep_narration_audio": True,
            "position": str(params.get("position", "top_left" if op_type == "insert_meme" else "center")),
            "enabled": True,
        }, None

    return None, f"adapter_not_implemented_for_{op_type}"
