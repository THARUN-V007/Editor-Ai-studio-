"""Strict local validator for structured AI editing proposals (Step 4.8A.6).

Never executes editing proposals. Treats all model-generated strings, paths, and
commands as untrusted until validated. Rejects:
- Malformed JSON
- Missing required fields
- Unknown project/source clip IDs
- Invalid or out-of-bounds timestamps
- Cuts/removals/trims intersecting protected intervals
- Unsupported operation types
- Proposals falsely claiming approval_status != 'pending'
"""

from __future__ import annotations

import json
from typing import Any

ALLOWED_OPERATIONS = frozenset(
    {
        "remove_video_audio",
        "mute_audio",
        "exclude_transcription",
        "add_bgm",
        "add_sfx",
        "insert_supporting_asset",
        "insert_meme",
        "color_correction",
        "emphasis_zoom",
        "cover_visual_keep_narration",
    }
)

CUT_LIKE_OPERATIONS = frozenset({"remove_video_audio"})


def _overlaps(a_start: float, a_end: float, b_start: float, b_end: float) -> bool:
    return max(a_start, b_start) < min(a_end, b_end)


def validate_proposals_payload(
    raw_json_or_dict: str | dict[str, Any],
    expected_project_id: str,
    known_clips: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Validate structured editing proposals against project/clip constraints.

    known_clips maps source_clip_id -> {
        "duration_seconds": float,
        "protected_intervals": [{"start_seconds": float, "end_seconds": float}, ...]
    }
    """
    errors: list[str] = []
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    if isinstance(raw_json_or_dict, str):
        try:
            data = json.loads(raw_json_or_dict)
        except json.JSONDecodeError as exc:
            return {
                "valid": False,
                "accepted": [],
                "rejected": [],
                "errors": [f"Malformed JSON: line {exc.lineno}, col {exc.colno}: {exc.msg}"],
            }
    elif isinstance(raw_json_or_dict, dict):
        data = raw_json_or_dict
    else:
        return {"valid": False, "accepted": [], "rejected": [], "errors": ["Payload must be JSON string or object."]}

    if not isinstance(data, dict) or not isinstance(data.get("proposals"), list):
        return {"valid": False, "accepted": [], "rejected": [], "errors": ["Payload must contain a 'proposals' list."]}

    seen_ids: set[str] = set()
    required_fields = (
        "proposal_id",
        "project_id",
        "source_clip_id",
        "start_seconds",
        "end_seconds",
        "operation_type",
        "parameters",
        "creative_reason",
        "approval_status",
    )

    for idx, prop in enumerate(data["proposals"]):
        p_errors: list[str] = []
        if not isinstance(prop, dict):
            errors.append(f"proposal[{idx}]: must be an object.")
            rejected.append({"index": idx, "errors": ["not an object"]})
            continue

        pid = prop.get("proposal_id", f"<idx:{idx}>")
        for field in required_fields:
            if field not in prop:
                p_errors.append(f"{pid}: missing required field '{field}'.")

        if isinstance(prop.get("proposal_id"), str):
            if not prop["proposal_id"].strip():
                p_errors.append(f"proposal[{idx}]: empty proposal_id.")
            elif prop["proposal_id"] in seen_ids:
                p_errors.append(f"{pid}: duplicate proposal_id.")
            else:
                seen_ids.add(prop["proposal_id"])

        if prop.get("project_id") != expected_project_id:
            p_errors.append(
                f"{pid}: project_id '{prop.get('project_id')}' != expected '{expected_project_id}'."
            )

        clip_id = prop.get("source_clip_id")
        clip = known_clips.get(clip_id) if isinstance(clip_id, str) else None
        if clip is None:
            p_errors.append(f"{pid}: unknown source_clip_id '{clip_id}'.")

        op = prop.get("operation_type")
        if op not in ALLOWED_OPERATIONS:
            p_errors.append(f"{pid}: unsupported operation_type '{op}'.")

        start_s = prop.get("start_seconds")
        end_s = prop.get("end_seconds")
        if not isinstance(start_s, (int, float)) or not isinstance(end_s, (int, float)):
            p_errors.append(f"{pid}: start_seconds and end_seconds must be numeric.")
        else:
            start_f, end_f = float(start_s), float(end_s)
            if start_f < 0.0 or end_f <= start_f:
                p_errors.append(f"{pid}: invalid timestamp interval [{start_f}, {end_f}].")
            elif clip is not None:
                dur = float(clip["duration_seconds"])
                if end_f > dur + 1e-4:
                    p_errors.append(
                        f"{pid}: interval [{start_f}, {end_f}] exceeds source duration {dur:.3f}s."
                    )
                if op in CUT_LIKE_OPERATIONS:
                    for prot in clip.get("protected_intervals", []):
                        ps, pe = float(prot["start_seconds"]), float(prot["end_seconds"])
                        if _overlaps(start_f, end_f, ps, pe):
                            p_errors.append(
                                f"{pid}: cut [{start_f}, {end_f}] intersects protected interval [{ps}, {pe}]."
                            )

        if not isinstance(prop.get("parameters"), dict):
            p_errors.append(f"{pid}: 'parameters' must be an object.")
        if not isinstance(prop.get("creative_reason"), str) or not prop["creative_reason"].strip():
            p_errors.append(f"{pid}: 'creative_reason' must be a non-empty string.")
        if prop.get("approval_status") != "pending":
            p_errors.append(
                f"{pid}: model proposals must have approval_status='pending' (got '{prop.get('approval_status')}')."
            )

        if p_errors:
            errors.extend(p_errors)
            rejected.append({"proposal_id": pid, "errors": p_errors})
        else:
            accepted.append(prop)

    return {
        "valid": len(errors) == 0,
        "accepted": accepted,
        "rejected": rejected,
        "errors": errors,
    }
