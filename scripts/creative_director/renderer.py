"""Compact review artifact writers for Phase 4.9 (Step 22)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_review_artifacts(
    output_dir: Path,
    plan: dict[str, Any],
    validation: dict[str, Any],
    usage_info: dict[str, Any],
) -> dict[str, str]:
    """Write creative_plan.json, creative_plan_review.md, asset_requirements.json/.md, analysis_usage.json."""
    output_dir.mkdir(parents=True, exist_ok=True)
    plan_out = dict(plan)
    plan_out["validation"] = validation

    p_plan_json = output_dir / "creative_plan.json"
    p_plan_md = output_dir / "creative_plan_review.md"
    p_assets_json = output_dir / "asset_requirements.json"
    p_assets_md = output_dir / "asset_requirements.md"
    p_usage_json = output_dir / "analysis_usage.json"

    _write_json(p_plan_json, plan_out)

    assets = plan.get("asset_requirements", [])
    _write_json(
        p_assets_json,
        {
            "project_id": plan["project_id"],
            "plan_id": plan["plan_id"],
            "asset_count": len(assets),
            "assets": assets,
        },
    )
    _write_json(p_usage_json, usage_info)

    # Human-readable review markdown
    md_lines = [
        f"# Creative Plan Review — `{plan['project_id']}`",
        "",
        f"- **Plan ID:** `{plan['plan_id']}` (v{plan['plan_version']})",
        f"- **Genre:** `{plan['genre']}` | **Intensity:** `{plan['editing_intensity']['effective_level']}` | **Output:** `{plan['output_orientation']}`",
        f"- **Validation:** `valid={validation['valid']}` | Warnings: `{len(validation['warnings'])}` | Conflicts: `{len(validation['conflicts'])}`",
        f"- **Strategy:** {plan.get('overall_strategy', '')}",
        "",
        "## Story Map",
    ]
    for sec in plan.get("story_map", []):
        md_lines.append(
            f"- **{sec['section_id']}** (`{sec['start_seconds']:.2f}–{sec['end_seconds']:.2f}s`, *{sec.get('importance', 'medium')}*): "
            f"{sec['purpose']} — {sec.get('summary', '')}"
        )

    md_lines.extend(["", "## Proposals (All Require Explicit Human Approval)", ""])
    md_lines.append("| ID | Category | Clip | Time (s) | Operation | Reason | Asset | Status |")
    md_lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
    for p in plan.get("proposals", []):
        asset_ref = ", ".join(p.get("asset_request_ids", [])) or "—"
        md_lines.append(
            f"| `{p['proposal_id']}` | `{p['category']}` | `{p['source_clip_id']}` | "
            f"`{p['start_seconds']:.2f}–{p['end_seconds']:.2f}` | `{p['operation_type']}` | "
            f"{p['creative_reason']} | {asset_ref} | `{p['approval_status']}` |"
        )
    if validation["warnings"]:
        md_lines.extend(["", "## Timing & Sync Warnings"])
        for w in validation["warnings"]:
            md_lines.append(f"- {w}")
    if validation["conflicts"]:
        md_lines.extend(["", "## Detected Conflicts"])
        for c in validation["conflicts"]:
            md_lines.append(f"- {c['proposal_ids']}: {c['reason']}")

    p_plan_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    # Asset requirements markdown
    a_lines = [f"# Asset Requirements — `{plan['project_id']}`", ""]
    if not assets:
        a_lines.append("No external supporting assets required for this plan.")
    else:
        for a in assets:
            a_lines.extend(
                [
                    f"## `{a['asset_request_id']}` ({a.get('priority', 'optional')} — {a.get('asset_category', 'stock')})",
                    f"- **Proposal:** `{a.get('proposal_id')}` | **Time:** `{a.get('start_seconds')}–{a.get('end_seconds')}s` | **Mode:** `{a.get('placement_mode', 'overlay')}`",
                    f"- **Visual needed:** {a.get('visual_description', '')}",
                    f"- **Search keywords:** {', '.join(a.get('search_keywords', []))}",
                    f"- **Suggested sources / rights:** {a.get('suggested_sources', '')} | Rights: {a.get('required_rights', 'free_licensed_or_owned')}",
                    f"- **Fallback:** {a.get('fallback', 'keep_original_speaker_footage')}",
                    "",
                ]
            )
    p_assets_md.write_text("\n".join(a_lines).rstrip() + "\n", encoding="utf-8")

    return {
        "creative_plan_json": str(p_plan_json),
        "creative_plan_review_md": str(p_plan_md),
        "asset_requirements_json": str(p_assets_json),
        "asset_requirements_md": str(p_assets_md),
        "analysis_usage_json": str(p_usage_json),
    }
