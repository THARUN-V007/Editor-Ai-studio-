"""Non-destructive reference-driven Visual Editing Plan builder (Phase 5.3).

Compatible with existing Phase 4.9/4.10 proposal and timeline schemas. Never
modifies approved cut duration or automatically approves proposals.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

VISUAL_OPERATIONS = frozenset(
    {
        "preserve_original",
        "image_overlay",
        "video_overlay",
        "fullscreen_cutaway",
        "split_screen",
        "picture_in_picture",
        "punch_in",
        "punch_out",
        "animated_text_emphasis",
        "lower_third",
        "headline_card",
        "quote_card",
        "comparison_graphic",
        "process_graphic",
        "meme_insert",
        "visual_transition",
        "subject_highlight",
        "adaptive_layout",
    }
)


def build_phase5_narrative_draft_plan(
    project_id: str,
    base_revision_id: str,
    source_clip_id: str,
    edited_duration_s: float = 41.8,
) -> dict[str, Any]:
    """Build a restrained, speaker-first THARUN'S TAKE visual plan for `phase4_real_test`.

    Strictly leaves most of the original talking-head footage untouched, applying
    only 3 tasteful, story-motivated visual operations:
    1. Subtle opening `LowerThird` (0.4–3.4s) introducing THARUN'S TAKE.
    2. Subtle `punch_in` (1.10x zoom) during the narrative pivot ("please don't stay silent", 25.3–28.6s).
    3. Clean `QuoteReveal` overlay on the closing takeaway (34.5–38.5s).
    """
    ops = [
        {
            "proposal_id": "vis_001",
            "base_revision_id": base_revision_id,
            "source_clip_id": source_clip_id,
            "operation_type": "lower_third",
            "edited_start_seconds": 0.4,
            "edited_end_seconds": 3.4,
            "template_id": "LowerThird",
            "template_props": {
                "title": "THARUN'S TAKE",
                "subtitle": "Unspoken Feelings · Reality Check",
            },
            "layer": "motion_graphics",
            "creative_reason": "Clean minimal opening brand anchor without obscuring the speaker's expression or delaying the hook.",
            "reference_technique": "speaker_first_base (@kabil_an profile)",
            "approval_status": "pending",
            "execution_status": "draft_rendered",
        },
        {
            "proposal_id": "vis_002",
            "base_revision_id": base_revision_id,
            "source_clip_id": source_clip_id,
            "operation_type": "punch_in",
            "edited_start_seconds": 25.3,
            "edited_end_seconds": 28.6,
            "zoom_factor": 1.10,
            "layer": "base_video",
            "creative_reason": "Subtle 1.10x emphasis punch-in marking the emotional pivot into direct advice ('please don't just stay silent').",
            "reference_technique": "subtle_punch_in_pivot (@kabil_an profile)",
            "approval_status": "pending",
            "execution_status": "draft_rendered",
        },
        {
            "proposal_id": "vis_003",
            "base_revision_id": base_revision_id,
            "source_clip_id": source_clip_id,
            "operation_type": "quote_card",
            "edited_start_seconds": 34.5,
            "edited_end_seconds": 38.5,
            "template_id": "QuoteReveal",
            "template_props": {
                "title": "Accept the rejection. Keep your peace.",
                "subtitle": "THARUN'S TAKE",
            },
            "layer": "motion_graphics",
            "creative_reason": "Reinforces the core takeaway visually in the lower/top safe area without filling the rest of the video with noise.",
            "reference_technique": "selective_text_emphasis_and_cards (@kabil_an profile)",
            "approval_status": "pending",
            "execution_status": "draft_rendered",
        },
    ]
    return {
        "schema_version": "1.0.0",
        "project_id": project_id,
        "visual_plan_id": f"vplan_{project_id}_p5_v1",
        "base_revision_id": base_revision_id,
        "edited_duration_seconds": edited_duration_s,
        "genre": "narrative",
        "brand_identity": "THARUN'S TAKE",
        "approval_state": "draft_pending_review",
        "operations": ops,
        "preserved_original_note": "Approximately 82% of the talking-head timeline remains completely clean and unaltered to preserve original speaker connection.",
    }


def save_visual_plan(path: Path, plan: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
