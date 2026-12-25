"""Creative plan schema validator, conflict detector, grouped approval & targeted diff (Steps 15-17).

Integrates directly with existing `scripts/agent_integration/approval_manager.py`.
Never executes edits or arbitrary shell commands.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

from agent_integration.approval_manager import ApprovalManager, compute_proposal_hash

ALLOWED_CATEGORIES = frozenset(
    {
        "hook",
        "cut",
        "visual_coverage",
        "supporting_asset",
        "meme",
        "bgm",
        "sfx",
        "zoom_transition",
        "color_correction",
        "caption_preference",
        "cross_clip_merge",
    }
)

ALLOWED_OPERATIONS = frozenset(
    {
        "keep_opening",
        "remove_video_audio",
        "mute_audio",
        "exclude_transcription",
        "reorder_teaser",
        "cover_visual_keep_narration",
        "insert_supporting_asset",
        "insert_meme",
        "add_bgm",
        "add_sfx",
        "emphasis_zoom",
        "reframe",
        "transition",
        "color_correction",
        "caption_emphasis_hint",
        "merge_clips",
        "preserve_pause",
    }
)

EXCLUSIVE_DESTRUCTIVE_OPS = frozenset({"remove_video_audio"})


def _overlaps(a0: float, a1: float, b0: float, b1: float) -> bool:
    return max(a0, b0) < min(a1, b1)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def validate_creative_plan(
    plan: dict[str, Any],
    normalized_input: dict[str, Any],
) -> dict[str, Any]:
    """Validate structure, bounds, protected intervals, dependencies, and conflicts."""
    errors: list[str] = []
    warnings: list[str] = []
    clips_by_id = {c["source_clip_id"]: c for c in normalized_input["clips"]}

    for key in ("project_id", "plan_id", "plan_version", "genre", "story_map", "proposals"):
        if key not in plan:
            errors.append(f"Plan missing required field '{key}'.")
    if plan.get("project_id") != normalized_input["project_id"]:
        errors.append(
            f"Plan project_id '{plan.get('project_id')}' != expected '{normalized_input['project_id']}'."
        )

    proposals = plan.get("proposals", [])
    if not isinstance(proposals, list):
        return {"valid": False, "errors": errors + ["'proposals' must be a list."], "warnings": warnings, "conflicts": []}

    seen_ids: set[str] = set()
    prop_by_id: dict[str, dict[str, Any]] = {}
    conflicts: list[dict[str, Any]] = []

    for idx, p in enumerate(proposals):
        if not isinstance(p, dict):
            errors.append(f"proposals[{idx}] must be an object.")
            continue
        pid = p.get("proposal_id")
        if not isinstance(pid, str) or not pid.strip():
            errors.append(f"proposals[{idx}] missing valid proposal_id.")
            continue
        if pid in seen_ids:
            errors.append(f"Duplicate proposal_id: '{pid}'.")
            continue
        seen_ids.add(pid)
        prop_by_id[pid] = p

        for req in ("category", "operation_type", "source_clip_id", "start_seconds", "end_seconds", "creative_reason", "approval_status"):
            if req not in p:
                errors.append(f"{pid}: missing required field '{req}'.")

        cat = p.get("category")
        if cat not in ALLOWED_CATEGORIES:
            errors.append(f"{pid}: unsupported category '{cat}'.")

        op = p.get("operation_type")
        if op not in ALLOWED_OPERATIONS:
            errors.append(f"{pid}: unsupported operation_type '{op}'.")

        if p.get("approval_status") not in ("pending", "approved", "rejected", "modify_requested", "deferred", "revoked"):
            errors.append(f"{pid}: invalid approval_status '{p.get('approval_status')}'.")

        cid = p.get("source_clip_id")
        clip = clips_by_id.get(cid) if isinstance(cid, str) else None
        if clip is None:
            errors.append(f"{pid}: unknown source_clip_id '{cid}'.")
            continue

        s0 = p.get("start_seconds")
        s1 = p.get("end_seconds")
        if not isinstance(s0, (int, float)) or not isinstance(s1, (int, float)):
            errors.append(f"{pid}: start_seconds and end_seconds must be numeric.")
            continue
        s0f, s1f = float(s0), float(s1)
        dur = float(clip["duration_seconds"])
        if s0f < 0.0 or s1f <= s0f:
            errors.append(f"{pid}: invalid time range [{s0f}, {s1f}].")
        elif s1f > dur + 1e-4:
            errors.append(f"{pid}: range [{s0f}, {s1f}] exceeds clip duration {dur:.3f}s.")

        # Protected interval check (hard block on cuts/removals)
        if op in EXCLUSIVE_DESTRUCTIVE_OPS:
            for prot in clip.get("protected_intervals", []):
                if _overlaps(s0f, s1f, float(prot["start_seconds"]), float(prot["end_seconds"])):
                    errors.append(
                        f"{pid}: destructive cut [{s0f}, {s1f}] intersects protected interval "
                        f"[{prot['start_seconds']}, {prot['end_seconds']}]."
                    )

        # Unresolved A/V sync safety warning on precise cut boundaries
        if op in EXCLUSIVE_DESTRUCTIVE_OPS and clip.get("sync_status") == "provisional_unresolved_av_offset":
            warnings.append(
                f"{pid}: precise cut boundary marked provisional due to unresolved A/V offset "
                f"({clip.get('audio_minus_video_start_seconds')}s); execution blocked until sync resolved."
            )

    # Validate dependencies
    for pid, p in prop_by_id.items():
        for dep in p.get("dependencies", []) or []:
            if dep not in prop_by_id:
                errors.append(f"{pid}: unknown dependency '{dep}'.")
            elif dep == pid:
                errors.append(f"{pid}: self-dependency detected.")

    # Conflict detection (allow compatible overlaps like BGM + overlay + zoom; flag destructive clashes!)
    prop_list = list(prop_by_id.values())
    for i in range(len(prop_list)):
        a = prop_list[i]
        for j in range(i + 1, len(prop_list)):
            b = prop_list[j]
            if a.get("source_clip_id") != b.get("source_clip_id"):
                continue
            if not _overlaps(float(a["start_seconds"]), float(a["end_seconds"]), float(b["start_seconds"]), float(b["end_seconds"])):
                continue
            op_a, op_b = a.get("operation_type"), b.get("operation_type")
            # Two destructive cuts overlapping, OR cut overlapping preserve_pause / cover_visual_keep_narration
            if (op_a in EXCLUSIVE_DESTRUCTIVE_OPS and op_b in EXCLUSIVE_DESTRUCTIVE_OPS) or (
                (op_a in EXCLUSIVE_DESTRUCTIVE_OPS and op_b in ("preserve_pause", "cover_visual_keep_narration"))
                or (op_b in EXCLUSIVE_DESTRUCTIVE_OPS and op_a in ("preserve_pause", "cover_visual_keep_narration"))
            ):
                conflicts.append(
                    {
                        "proposal_ids": [a["proposal_id"], b["proposal_id"]],
                        "source_clip_id": a["source_clip_id"],
                        "reason": f"Incompatible overlapping operations: '{op_a}' vs '{op_b}'.",
                    }
                )

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "conflicts": conflicts,
    }


def apply_grouped_decision(
    plan: dict[str, Any],
    approval_manager: ApprovalManager,
    group_key: str,
    group_value: str,
    decision: str,
    origin: str = "actual_human",
    note: str = "",
) -> dict[str, Any]:
    """Approve/reject/defer a group of proposals while recording exact IDs, versions, and hashes."""
    project_id = plan["project_id"]
    matched = [p for p in plan.get("proposals", []) if str(p.get(group_key, "")) == str(group_value)]
    updated_records = []
    for p in matched:
        rec = approval_manager.register_proposal(dict(p, project_id=project_id))
        updated = approval_manager.record_decision(project_id, p["proposal_id"], decision, origin=origin, note=note)
        p["approval_status"] = decision
        updated_records.append(
            {
                "proposal_id": p["proposal_id"],
                "proposal_version": updated["proposal_version"],
                "proposal_content_hash": updated["proposal_content_hash"],
                "decision": decision,
            }
        )
    return {"group_key": group_key, "group_value": group_value, "count": len(updated_records), "updated": updated_records}


def apply_targeted_modification(
    plan: dict[str, Any],
    approval_manager: ApprovalManager,
    target_proposal_id: str,
    updates: dict[str, Any],
    reason: str,
) -> dict[str, Any]:
    """Modify ONLY the targeted proposal, preserve unrelated approved proposals, and emit diff."""
    project_id = plan["project_id"]
    before_plan = copy.deepcopy(plan)
    target = next((p for p in plan["proposals"] if p["proposal_id"] == target_proposal_id), None)
    if target is None:
        raise KeyError(f"Target proposal not found: {target_proposal_id}")

    old_snapshot = copy.deepcopy(target)
    for k, v in updates.items():
        if k in ("proposal_id", "project_id"):
            continue
        target[k] = v
    target["proposal_version"] = int(target.get("proposal_version", 1)) + 1
    target["approval_status"] = "pending"
    target["content_hash"] = compute_proposal_hash(dict(target, project_id=project_id))
    approval_manager.register_proposal(dict(target, project_id=project_id), version=target["proposal_version"])

    # Invalidate approved dependents referencing this modified proposal
    invalidated_ids: list[str] = []
    for p in plan["proposals"]:
        if p["proposal_id"] == target_proposal_id:
            continue
        if target_proposal_id in (p.get("dependencies") or []) and p.get("approval_status") == "approved":
            p["approval_status"] = "pending"
            approval_manager.record_decision(
                project_id, p["proposal_id"], "modify_requested", origin="actual_human",
                note=f"Invalidated because dependency '{target_proposal_id}' changed.",
            )
            invalidated_ids.append(p["proposal_id"])

    unaffected_ids = [
        p["proposal_id"] for p in plan["proposals"]
        if p["proposal_id"] != target_proposal_id and p["proposal_id"] not in invalidated_ids
    ]

    revision = {
        "revision_at": _utc_now(),
        "reason": reason,
        "modified_proposal_id": target_proposal_id,
        "invalidated_dependent_ids": invalidated_ids,
        "unaffected_proposal_ids": unaffected_ids,
        "before": old_snapshot,
        "after": copy.deepcopy(target),
    }
    plan.setdefault("revision_history", []).append(revision)
    plan["plan_version"] = int(plan.get("plan_version", 1)) + 1
    return {"revision": revision, "before_plan_version": before_plan.get("plan_version", 1), "after_plan_version": plan["plan_version"]}
