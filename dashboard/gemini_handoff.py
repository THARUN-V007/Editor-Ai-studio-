"""Dashboard-assisted Gemini Web transcription handoff service (Step 7).

Reuses existing Phase 4.7 batch manifests, prompts, validation state, and
`validate_gemini_batches.py` conventions. Never calls private Gemini APIs,
never uses eval, and never silently invents missing segment IDs.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))


def _strip_json_fences(raw_text: str) -> str:
    s = raw_text.strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    return s


def get_gemini_handoff_state(workspace_root: Path, project_id: str) -> dict[str, Any]:
    seg_dir = workspace_root / "cache" / "segments" / project_id
    batch_dir = seg_dir / "gemini_batches"
    bm_path = batch_dir / "batch_manifest.json"
    vs_path = batch_dir / "validation_state.json"

    if not bm_path.is_file():
        return {
            "project_id": project_id,
            "prepared": False,
            "gemini_web_url": "https://gemini.google.com/",
            "batches": [],
            "validation_summary": None,
        }

    bm = json.loads(bm_path.read_text(encoding="utf-8"))
    vs = json.loads(vs_path.read_text(encoding="utf-8")) if vs_path.is_file() else {}
    vs_summary = vs.get("summary")

    batches_out: list[dict[str, Any]] = []
    for b in bm.get("batches", []):
        bid = b["batch_id"]
        audio_path = (batch_dir / b["relative_audio_path"]).resolve()
        prompt_path = (batch_dir / b["relative_prompt_path"]).resolve()
        resp_path = batch_dir / f"{bid}_response.json"
        prompt_text = prompt_path.read_text(encoding="utf-8") if prompt_path.is_file() else ""
        batches_out.append(
            {
                "batch_id": bid,
                "segment_ids": b["segment_ids"],
                "segment_count": b["segment_count"],
                "duration_seconds": b["duration_seconds"],
                "audio_filename": b["relative_audio_path"],
                "audio_abs_path": str(audio_path),
                "folder_abs_path": str(batch_dir.resolve()),
                "prompt_text": prompt_text,
                "response_present": resp_path.is_file(),
                "response_path": str(resp_path.resolve()) if resp_path.is_file() else None,
            }
        )

    return {
        "project_id": project_id,
        "prepared": True,
        "gemini_web_url": "https://gemini.google.com/",
        "source_audio_path": bm.get("source_audio_path"),
        "batch_count": len(batches_out),
        "batches": batches_out,
        "validation_summary": vs_summary,
    }


def validate_and_import_gemini_response(
    workspace_root: Path,
    project_id: str,
    batch_id: str,
    raw_text: str,
) -> dict[str, Any]:
    """Safely parse, validate exact segment IDs, and save Gemini Web JSON response."""
    seg_dir = workspace_root / "cache" / "segments" / project_id
    batch_dir = seg_dir / "gemini_batches"
    bm_path = batch_dir / "batch_manifest.json"
    if not bm_path.is_file():
        return {"valid": False, "errors": [f"Batch manifest not found for project '{project_id}'."]}

    bm = json.loads(bm_path.read_text(encoding="utf-8"))
    target_batch = next((b for b in bm.get("batches", []) if b["batch_id"] == batch_id), None)
    if target_batch is None:
        return {"valid": False, "errors": [f"Unknown batch_id '{batch_id}' for project '{project_id}'."]}

    cleaned = _strip_json_fences(raw_text)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        return {"valid": False, "errors": [f"Malformed JSON: line {exc.lineno}, col {exc.colno}: {exc.msg}"]}

    if not isinstance(parsed, dict) or not isinstance(parsed.get("segments"), list):
        return {"valid": False, "errors": ["JSON must be an object containing a 'segments' list."]}

    expected_ids = list(target_batch["segment_ids"])
    expected_set = set(expected_ids)
    seen: set[str] = set()
    errors: list[str] = []
    uncertain: list[str] = []

    for idx, entry in enumerate(parsed["segments"]):
        if not isinstance(entry, dict):
            errors.append(f"segments[{idx}] must be an object.")
            continue
        sid = entry.get("id")
        if not isinstance(sid, str) or not sid.strip():
            errors.append(f"segments[{idx}] missing valid 'id'.")
            continue
        if sid in seen:
            errors.append(f"Duplicate segment ID: '{sid}'.")
            continue
        seen.add(sid)
        if sid not in expected_set:
            errors.append(f"Unknown segment ID for {batch_id}: '{sid}'.")
        if not isinstance(entry.get("source_text"), str) or not entry["source_text"].strip():
            errors.append(f"{sid}: empty or missing 'source_text'.")
        if not isinstance(entry.get("english_translation"), str) or not entry["english_translation"].strip():
            errors.append(f"{sid}: empty or missing 'english_translation'.")
        if entry.get("needs_review") is True or entry.get("uncertain_words"):
            uncertain.append(sid)

    missing = sorted(expected_set - seen)
    if missing:
        errors.append(f"Missing expected segment ID(s): {missing}.")

    if errors:
        return {"valid": False, "errors": errors}

    # Save validated JSON into project batch folder
    out_path = batch_dir / f"{batch_id}_response.json"
    out_path.write_text(json.dumps(parsed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "valid": True,
        "saved_path": str(out_path.resolve()),
        "segment_count": len(parsed["segments"]),
        "uncertain_segment_ids": uncertain,
        "errors": [],
    }
