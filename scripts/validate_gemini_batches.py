"""Validate Gemini Web batch responses and manage selective transcription retries.

Phase 4.7.10:
- Reads the original segmentation `manifest.json`, `batch_manifest.json`, and batch responses.
- Validates every returned segment ID belongs to its expected batch.
- Detects missing, duplicate, unknown, or cross-batch IDs, malformed JSON, empty
  transcriptions, missing translations, and Gemini-flagged uncertain speech.
- Distinguishes statuses: `awaiting_manual_review`, `approved`, and `requires_retry`
  (never treats Gemini's `needs_review: false` as proof of accuracy).
- Preserves valid responses and cached approved entries without retranscribing them.
- Supports manual retry flagging, selective retry WAV + prompt generation (using
  original individual segment WAVs without separator tones), retry response import
  with full append-only history, and final consolidation into `gemini_manual.json`
  compatible with `scripts/import_transcript.py`.

Python standard library only. No package installs, API calls, or browser automation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0.0"
REPO_ROOT = Path(__file__).resolve().parent.parent

STATUS_AWAITING_REVIEW = "awaiting_manual_review"
STATUS_APPROVED = "approved"
STATUS_REQUIRES_RETRY = "requires_retry"


def configure_console_utf8() -> None:
    """Ensure stdout/stderr print Tamil UTF-8 characters cleanly on Windows."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def compute_sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def format_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def load_json_object(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise ValueError(f"{label} file not found: {path}")
    try:
        raw = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{label} is not valid UTF-8: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Malformed JSON in {label} ({path}): line {exc.lineno}, col {exc.colno}: {exc.msg}"
        ) from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label} root must be a JSON object.")
    return data


def find_batch_response_path(batch_dir: Path, batch_id: str) -> Path | None:
    """Locate `<batch_id>_response.json` or fallback `<batch_id>_gemini_response.json`."""
    candidates = [
        batch_dir / f"{batch_id}_response.json",
        batch_dir / f"{batch_id}_gemini_response.json",
    ]
    existing = [p for p in candidates if p.is_file()]
    if not existing:
        return None
    if len(existing) > 1:
        raise ValueError(
            f"Multiple response files found for {batch_id}: {[p.name for p in existing]}. "
            "Keep only one to avoid ambiguity."
        )
    return existing[0]


def validate_response_entry(entry: dict[str, Any], sid: str) -> tuple[bool, list[str], dict[str, Any]]:
    """Validate one segment entry inside a Gemini response JSON.

    Returns (structurally_valid, retry_reasons, normalized_fields).
    """
    reasons: list[str] = []
    source_text = entry.get("source_text")
    english_translation = entry.get("english_translation")
    needs_review = entry.get("needs_review")
    uncertain_words = entry.get("uncertain_words")

    structurally_valid = True
    if not isinstance(source_text, str):
        structurally_valid = False
        reasons.append(f"{sid}: 'source_text' missing or not a string")
        source_text = ""
    elif not source_text.strip():
        reasons.append(f"{sid}: empty 'source_text'")

    if not isinstance(english_translation, str):
        structurally_valid = False
        reasons.append(f"{sid}: 'english_translation' missing or not a string")
        english_translation = ""
    elif not english_translation.strip():
        reasons.append(f"{sid}: missing/empty 'english_translation'")

    if not isinstance(needs_review, bool):
        structurally_valid = False
        reasons.append(f"{sid}: 'needs_review' missing or not a boolean")
        needs_review = True

    if not isinstance(uncertain_words, list) or not all(isinstance(w, str) for w in uncertain_words):
        structurally_valid = False
        reasons.append(f"{sid}: 'uncertain_words' missing or not a list of strings")
        uncertain_words = []

    if needs_review is True:
        reasons.append(f"{sid}: provider flagged needs_review=true")
    if uncertain_words:
        reasons.append(f"{sid}: uncertain_words={uncertain_words}")

    normalized = {
        "source_text": source_text,
        "english_translation": english_translation,
        "needs_review": needs_review,
        "uncertain_words": list(uncertain_words),
    }
    return structurally_valid, reasons, normalized


def parse_batch_response_file(
    resp_path: Path,
    expected_ids: set[str],
    all_manifest_ids: set[str],
    batch_id: str,
) -> tuple[dict[str, dict[str, Any]], dict[str, list[str]], list[str]]:
    """Parse and validate a single batch response file.

    Returns:
        (entries_by_id, per_id_errors, batch_level_errors)
    """
    entries_by_id: dict[str, dict[str, Any]] = {}
    per_id_errors: dict[str, list[str]] = {}
    batch_errors: list[str] = []

    try:
        data = load_json_object(resp_path, f"{batch_id} response")
    except ValueError as exc:
        return {}, {}, [str(exc)]

    raw_segments = data.get("segments")
    if not isinstance(raw_segments, list):
        return {}, {}, [f"{batch_id}: response JSON must contain a 'segments' list."]

    duplicate_ids: set[str] = set()
    seen_ids: set[str] = set()

    for idx, entry in enumerate(raw_segments):
        if not isinstance(entry, dict):
            batch_errors.append(f"{batch_id}: segment[{idx}] is not a JSON object.")
            continue
        sid = entry.get("id")
        if not isinstance(sid, str) or not sid.strip():
            batch_errors.append(f"{batch_id}: segment[{idx}] has missing or invalid 'id'.")
            continue

        if sid not in expected_ids:
            if sid in all_manifest_ids:
                batch_errors.append(
                    f"{batch_id}: segment '{sid}' belongs to a different batch (wrong batch assignment)."
                )
            else:
                batch_errors.append(
                    f"{batch_id}: unknown segment ID '{sid}' (not in manifest)."
                )
            continue

        if sid in seen_ids:
            duplicate_ids.add(sid)
            per_id_errors.setdefault(sid, []).append(f"Duplicate segment ID '{sid}' in {batch_id} response.")
            continue

        seen_ids.add(sid)
        entries_by_id[sid] = entry

    for dup_id in sorted(duplicate_ids):
        batch_errors.append(f"{batch_id}: duplicate segment ID '{dup_id}' in response.")

    return entries_by_id, per_id_errors, batch_errors


def compute_summary(state: dict[str, Any]) -> dict[str, int]:
    counts = {
        "total_segments": len(state["segments"]),
        STATUS_APPROVED: 0,
        STATUS_AWAITING_REVIEW: 0,
        STATUS_REQUIRES_RETRY: 0,
        "missing_response": 0,
        "batch_error_count": sum(len(v) for v in state.get("batch_errors", {}).values()),
    }
    for seg in state["segments"].values():
        st = seg["status"]
        if st in counts:
            counts[st] += 1
        if seg["current_response"] is None:
            counts["missing_response"] += 1
    return counts


def init_or_refresh_state(
    manifest: dict[str, Any],
    manifest_path: Path,
    manifest_sha256: str,
    batch_manifest: dict[str, Any],
    batch_manifest_path: Path,
    batch_manifest_sha256: str,
    batch_dir: Path,
    existing_state: dict[str, Any] | None,
) -> dict[str, Any]:
    """Build or incrementally refresh validation state while preserving approved cache."""
    now = utc_now_iso()
    source_sha256 = manifest["source_sha256"]
    reuse_existing = (
        existing_state is not None
        and existing_state.get("source_sha256") == source_sha256
    )

    old_segments: dict[str, dict[str, Any]] = (
        existing_state.get("segments", {}) if reuse_existing else {}
    )

    manifest_seg_by_id = {s["segment_id"]: s for s in manifest["segments"]}
    all_manifest_ids = set(manifest_seg_by_id.keys())

    # Map each segment to its expected batch and check batch_manifest coverage.
    seg_to_batch: dict[str, dict[str, Any]] = {}
    batch_seg_hash: dict[str, str] = {}
    for batch in batch_manifest["batches"]:
        b_id = batch["batch_id"]
        for bs in batch["segments"]:
            sid = bs["segment_id"]
            seg_to_batch[sid] = batch
            batch_seg_hash[sid] = bs.get("segment_wav_sha256", "")

    new_segments: dict[str, dict[str, Any]] = {}
    batch_errors: dict[str, list[str]] = {}

    for batch in batch_manifest["batches"]:
        b_id = batch["batch_id"]
        expected_ids = set(batch["segment_ids"])
        try:
            resp_path = find_batch_response_path(batch_dir, b_id)
        except ValueError as exc:
            batch_errors[b_id] = [str(exc)]
            resp_path = None

        entries_by_id: dict[str, dict[str, Any]] = {}
        per_id_errors: dict[str, list[str]] = {}
        if resp_path is not None:
            entries_by_id, per_id_errors, b_errs = parse_batch_response_file(
                resp_path=resp_path,
                expected_ids=expected_ids,
                all_manifest_ids=all_manifest_ids,
                batch_id=b_id,
            )
            if b_errs:
                batch_errors[b_id] = b_errs
            resp_sha256 = compute_sha256_file(resp_path)
            resp_label = format_path(resp_path)
        else:
            resp_sha256 = None
            resp_label = None

        for sid in batch["segment_ids"]:
            m_seg = manifest_seg_by_id[sid]
            wav_sha = batch_seg_hash.get(sid, "")
            old = old_segments.get(sid)

            # Reuse cached segment state if source audio hash and segment WAV hash match
            # AND the segment is already approved or was already updated via selective retry.
            if old is not None and old.get("segment_wav_sha256") == wav_sha:
                if old.get("status") == STATUS_APPROVED:
                    new_segments[sid] = old
                    continue
                if (
                    old.get("current_response") is not None
                    and str(old["current_response"].get("origin", "")).startswith("retry:")
                ):
                    new_segments[sid] = old
                    continue
                if (
                    old.get("status") == STATUS_REQUIRES_RETRY
                    and old.get("manually_flagged", False)
                ):
                    new_segments[sid] = old
                    continue

            history = list(old.get("history", [])) if old else []

            if resp_path is None:
                new_segments[sid] = {
                    "segment_id": sid,
                    "batch_id": b_id,
                    "source_start_sample": int(m_seg["start_sample"]),
                    "source_end_sample": int(m_seg["end_sample"]),
                    "source_start_timestamp": m_seg["start_timestamp"],
                    "source_end_timestamp": m_seg["end_timestamp"],
                    "duration_seconds": float(m_seg["duration_seconds"]),
                    "relative_audio_path": m_seg["relative_path"],
                    "segment_wav_sha256": wav_sha,
                    "status": STATUS_REQUIRES_RETRY,
                    "structurally_valid": False,
                    "provider_needs_review": None,
                    "manually_flagged": False,
                    "retry_reasons": [f"Missing response file for {b_id}."],
                    "current_response": None,
                    "approved_at": None,
                    "approved_by_user": False,
                    "history": history,
                }
                continue

            dup_or_id_errs = per_id_errors.get(sid, [])
            raw_entry = entries_by_id.get(sid)

            if dup_or_id_errs:
                # Duplicate ID conflict -> must retry; preserve previous response if any.
                if old and old.get("current_response") is not None:
                    cur_resp = old["current_response"]
                else:
                    cur_resp = None
                new_segments[sid] = {
                    "segment_id": sid,
                    "batch_id": b_id,
                    "source_start_sample": int(m_seg["start_sample"]),
                    "source_end_sample": int(m_seg["end_sample"]),
                    "source_start_timestamp": m_seg["start_timestamp"],
                    "source_end_timestamp": m_seg["end_timestamp"],
                    "duration_seconds": float(m_seg["duration_seconds"]),
                    "relative_audio_path": m_seg["relative_path"],
                    "segment_wav_sha256": wav_sha,
                    "status": STATUS_REQUIRES_RETRY,
                    "structurally_valid": False,
                    "provider_needs_review": None,
                    "manually_flagged": False,
                    "retry_reasons": dup_or_id_errs,
                    "current_response": cur_resp,
                    "approved_at": None,
                    "approved_by_user": False,
                    "history": history,
                }
                continue

            if raw_entry is None:
                new_segments[sid] = {
                    "segment_id": sid,
                    "batch_id": b_id,
                    "source_start_sample": int(m_seg["start_sample"]),
                    "source_end_sample": int(m_seg["end_sample"]),
                    "source_start_timestamp": m_seg["start_timestamp"],
                    "source_end_timestamp": m_seg["end_timestamp"],
                    "duration_seconds": float(m_seg["duration_seconds"]),
                    "relative_audio_path": m_seg["relative_path"],
                    "segment_wav_sha256": wav_sha,
                    "status": STATUS_REQUIRES_RETRY,
                    "structurally_valid": False,
                    "provider_needs_review": None,
                    "manually_flagged": False,
                    "retry_reasons": [f"Missing segment '{sid}' in {b_id} response."],
                    "current_response": None,
                    "approved_at": None,
                    "approved_by_user": False,
                    "history": history,
                }
                continue

            struct_ok, reasons, normalized = validate_response_entry(raw_entry, sid)
            cur_resp = {
                **normalized,
                "origin": f"batch:{resp_label}",
                "origin_sha256": resp_sha256,
                "recorded_at": now,
            }

            # Append to history only if new or changed from last history entry.
            if not history or (
                history[-1].get("origin_sha256") != resp_sha256
                or history[-1].get("source_text") != normalized["source_text"]
                or history[-1].get("english_translation") != normalized["english_translation"]
            ):
                history.append({"event": "batch_response_loaded", **cur_resp})

            status = STATUS_REQUIRES_RETRY if reasons else STATUS_AWAITING_REVIEW
            new_segments[sid] = {
                "segment_id": sid,
                "batch_id": b_id,
                "source_start_sample": int(m_seg["start_sample"]),
                "source_end_sample": int(m_seg["end_sample"]),
                "source_start_timestamp": m_seg["start_timestamp"],
                "source_end_timestamp": m_seg["end_timestamp"],
                "duration_seconds": float(m_seg["duration_seconds"]),
                "relative_audio_path": m_seg["relative_path"],
                "segment_wav_sha256": wav_sha,
                "status": status,
                "structurally_valid": struct_ok,
                "provider_needs_review": normalized["needs_review"],
                "manually_flagged": False,
                "retry_reasons": reasons,
                "current_response": cur_resp,
                "approved_at": None,
                "approved_by_user": False,
                "history": history,
            }

    state: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "source_audio_path": manifest["source_audio_path"],
        "source_sha256": source_sha256,
        "manifest_path": format_path(manifest_path),
        "manifest_sha256": manifest_sha256,
        "batch_manifest_path": format_path(batch_manifest_path),
        "batch_manifest_sha256": batch_manifest_sha256,
        "updated_at": now,
        "accuracy_disclaimer": (
            "Gemini's needs_review=false only indicates the model did not self-flag uncertainty; "
            "it is NOT proof of transcription accuracy. All segments require explicit user "
            "approval before final consolidation."
        ),
        "batch_errors": batch_errors,
        "segments": new_segments,
    }
    state["summary"] = compute_summary(state)
    return state


def apply_flag_retry(
    state: dict[str, Any],
    ids: list[str],
    reason: str,
    allow_override_approved: bool,
) -> list[str]:
    errors: list[str] = []
    now = utc_now_iso()
    for sid in ids:
        if sid not in state["segments"]:
            errors.append(f"Cannot flag unknown segment ID for retry: '{sid}'.")
            continue
        seg = state["segments"][sid]
        if seg["status"] == STATUS_APPROVED and not allow_override_approved:
            errors.append(
                f"Segment '{sid}' is already approved. Pass --allow-override-approved to flag it for retry."
            )
            continue
        seg["status"] = STATUS_REQUIRES_RETRY
        seg["manually_flagged"] = True
        seg["approved_at"] = None
        seg["approved_by_user"] = False
        reason_text = f"manual_flag: {reason}"
        if reason_text not in seg["retry_reasons"]:
            seg["retry_reasons"].append(reason_text)
        seg["history"].append(
            {
                "event": "manual_retry_flagged",
                "reason": reason,
                "recorded_at": now,
            }
        )
    state["updated_at"] = now
    state["summary"] = compute_summary(state)
    return errors


def apply_approvals(
    state: dict[str, Any],
    ids: list[str],
    approve_all_valid: bool,
    allow_override_approved: bool,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    approved_now: list[str] = []
    now = utc_now_iso()

    targets = list(ids)
    if approve_all_valid:
        for sid, seg in state["segments"].items():
            if seg["status"] == STATUS_AWAITING_REVIEW and seg["structurally_valid"] and not seg["retry_reasons"]:
                if sid not in targets:
                    targets.append(sid)

    for sid in targets:
        if sid not in state["segments"]:
            errors.append(f"Cannot approve unknown segment ID: '{sid}'.")
            continue
        seg = state["segments"][sid]
        if seg["status"] == STATUS_APPROVED and not allow_override_approved:
            continue
        if seg["current_response"] is None:
            errors.append(f"Cannot approve '{sid}': no transcription response present.")
            continue
        if not seg["structurally_valid"]:
            errors.append(f"Cannot approve '{sid}': response is not structurally valid.")
            continue
        if seg["status"] == STATUS_REQUIRES_RETRY and not allow_override_approved:
            errors.append(
                f"Cannot approve '{sid}': currently requires_retry ({seg['retry_reasons']}). "
                "Import a clean retry response or pass --allow-override-approved."
            )
            continue

        seg["status"] = STATUS_APPROVED
        seg["manually_flagged"] = False
        seg["approved_at"] = now
        seg["approved_by_user"] = True
        seg["history"].append(
            {
                "event": "approved_by_user",
                "recorded_at": now,
            }
        )
        approved_now.append(sid)

    state["updated_at"] = now
    state["summary"] = compute_summary(state)
    return approved_now, errors


def prepare_retry_package(
    state: dict[str, Any],
    manifest_dir: Path,
    batch_dir: Path,
) -> tuple[Path | None, dict[str, Any]]:
    """Copy original individual segment WAVs (no separators) and write retry prompt/report."""
    retry_segments = [
        seg for seg in state["segments"].values() if seg["status"] == STATUS_REQUIRES_RETRY
    ]
    if not retry_segments:
        return None, {"retry_segment_count": 0, "segments": []}

    retries_root = batch_dir / "retries"
    retries_root.mkdir(parents=True, exist_ok=True)
    existing_rounds = sorted(p.name for p in retries_root.iterdir() if p.is_dir() and p.name.startswith("round_"))
    next_num = 1
    if existing_rounds:
        nums = []
        for name in existing_rounds:
            suffix = name.replace("round_", "")
            if suffix.isdigit():
                nums.append(int(suffix))
        if nums:
            next_num = max(nums) + 1
    round_id = f"round_{next_num:03d}"
    round_dir = retries_root / round_id
    wav_dir = round_dir / "segments"
    wav_dir.mkdir(parents=True, exist_ok=True)

    report_entries: list[dict[str, Any]] = []
    prompt_lines: list[str] = [
        f"Selective Retry Round: {round_id}",
        "==================================",
        "",
        "Task:",
        "Re-transcribe and translate ONLY the following individual Tamil/Tanglish audio clips.",
        "Each uploaded file is a clean original speech segment with NO separator tones.",
        "",
        "Important rules:",
        "1. Return EXACTLY ONE JSON entry for EACH segment ID listed below.",
        "2. Use the exact segment ID string matching each uploaded filename (without .wav).",
        "3. Do NOT generate or include any timestamps.",
        "4. Preserve original spoken Tamil/Tanglish wording in 'source_text'.",
        "5. Provide natural English translation in 'english_translation'.",
        "6. If speech is still unclear, cut off, or non-lexical, set 'needs_review': true and list uncertain words.",
        "7. Output valid JSON only.",
        "",
        "Problematic segments requiring retry:",
    ]

    for seg in retry_segments:
        sid = seg["segment_id"]
        src_wav = manifest_dir / seg["relative_audio_path"]
        if not src_wav.is_file():
            raise FileNotFoundError(f"Original segment WAV missing for retry: {src_wav}")
        dst_wav = wav_dir / f"{sid}.wav"
        shutil.copy2(src_wav, dst_wav)

        reasons = list(seg["retry_reasons"])
        report_entries.append(
            {
                "segment_id": sid,
                "batch_id": seg["batch_id"],
                "source_start_sample": seg["source_start_sample"],
                "source_end_sample": seg["source_end_sample"],
                "source_start_timestamp": seg["source_start_timestamp"],
                "source_end_timestamp": seg["source_end_timestamp"],
                "duration_seconds": seg["duration_seconds"],
                "retry_audio_file": f"segments/{sid}.wav",
                "retry_reasons": reasons,
                "previous_response": seg["current_response"],
            }
        )
        prompt_lines.append(
            f"  - {sid} (file: segments/{sid}.wav, {seg['duration_seconds']:.3f}s) | reasons: {'; '.join(reasons)}"
        )

    example_id = retry_segments[0]["segment_id"]
    prompt_lines.extend(
        [
            "",
            "Required JSON response format:",
            "{",
            '  "segments": [',
            "    {",
            f'      "id": "{example_id}",',
            '      "source_text": "<verbatim Tamil/Tanglish transcription>",',
            '      "english_translation": "<natural English translation>",',
            '      "needs_review": false,',
            '      "uncertain_words": []',
            "    }",
            "  ]",
            "}",
        ]
    )

    retry_report = {
        "schema_version": SCHEMA_VERSION,
        "round_id": round_id,
        "created_at": utc_now_iso(),
        "source_audio_path": state["source_audio_path"],
        "source_sha256": state["source_sha256"],
        "retry_segment_count": len(report_entries),
        "retry_segment_ids": [e["segment_id"] for e in report_entries],
        "expected_response_file": f"{round_id}_response.json",
        "segments": report_entries,
    }

    (round_dir / "retry_prompt.txt").write_text("\n".join(prompt_lines) + "\n", encoding="utf-8")
    (round_dir / "retry_report.json").write_text(
        json.dumps(retry_report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return round_dir, retry_report


def import_retry_response(
    state: dict[str, Any],
    retry_json_path: Path,
    allow_override_approved: bool,
) -> tuple[list[str], list[str]]:
    """Import selective retry JSON, updating only affected segment entries."""
    errors: list[str] = []
    updated_ids: list[str] = []
    now = utc_now_iso()

    try:
        data = load_json_object(retry_json_path, "retry response")
    except ValueError as exc:
        return [], [str(exc)]

    raw_segments = data.get("segments")
    if not isinstance(raw_segments, list) or not raw_segments:
        return [], ["Retry response JSON must contain a non-empty 'segments' list."]

    seen_ids: set[str] = set()
    retry_entries: list[tuple[str, dict[str, Any]]] = []
    for idx, entry in enumerate(raw_segments):
        if not isinstance(entry, dict):
            errors.append(f"Retry segment[{idx}] must be a JSON object.")
            continue
        sid = entry.get("id")
        if not isinstance(sid, str) or not sid.strip():
            errors.append(f"Retry segment[{idx}] has missing or invalid 'id'.")
            continue
        if sid in seen_ids:
            errors.append(f"Duplicate segment ID in retry response: '{sid}'.")
            continue
        if sid not in state["segments"]:
            errors.append(f"Unknown segment ID in retry response: '{sid}'.")
            continue
        seg = state["segments"][sid]
        if seg["status"] == STATUS_APPROVED and not allow_override_approved:
            errors.append(
                f"Conflicting retry ID '{sid}': segment is already approved. "
                "Pass --allow-override-approved to replace it."
            )
            continue
        if seg["status"] != STATUS_REQUIRES_RETRY and not allow_override_approved:
            errors.append(
                f"Conflicting retry ID '{sid}': segment status is '{seg['status']}', not 'requires_retry'. "
                "Flag it for retry first or pass --allow-override-approved."
            )
            continue
        seen_ids.add(sid)
        retry_entries.append((sid, entry))

    if errors:
        return [], errors

    retry_sha256 = compute_sha256_file(retry_json_path)
    retry_label = format_path(retry_json_path)

    for sid, entry in retry_entries:
        seg = state["segments"][sid]
        struct_ok, reasons, normalized = validate_response_entry(entry, sid)
        new_resp = {
            **normalized,
            "origin": f"retry:{retry_label}",
            "origin_sha256": retry_sha256,
            "recorded_at": now,
        }
        seg["history"].append(
            {
                "event": "retry_response_imported",
                "replaced_response": seg["current_response"],
                **new_resp,
            }
        )
        seg["current_response"] = new_resp
        seg["structurally_valid"] = struct_ok
        seg["provider_needs_review"] = normalized["needs_review"]
        seg["manually_flagged"] = False
        seg["retry_reasons"] = reasons
        seg["approved_at"] = None
        seg["approved_by_user"] = False
        seg["status"] = STATUS_REQUIRES_RETRY if reasons else STATUS_AWAITING_REVIEW
        updated_ids.append(sid)

    state["updated_at"] = now
    state["summary"] = compute_summary(state)
    return updated_ids, []


def consolidate_manual_json(
    state: dict[str, Any],
    manifest: dict[str, Any],
    output_path: Path,
    force: bool,
) -> list[str]:
    """Write consolidated `gemini_manual.json` compatible with `scripts/import_transcript.py`."""
    errors: list[str] = []
    if state.get("batch_errors"):
        errors.append(f"Unresolved batch-level errors remain: {state['batch_errors']}")

    unapproved = [
        (sid, seg["status"])
        for sid, seg in state["segments"].items()
        if seg["status"] != STATUS_APPROVED
    ]
    if unapproved:
        errors.append(
            f"Cannot consolidate: {len(unapproved)} segment(s) are not yet approved: {unapproved}"
        )
        return errors

    if output_path.is_file() and not force:
        errors.append(
            f"Output file already exists: {output_path}. Pass --force to explicitly overwrite it."
        )
        return errors

    ordered_segments: list[dict[str, Any]] = []
    for m_seg in manifest["segments"]:
        sid = m_seg["segment_id"]
        seg = state["segments"][sid]
        cur = seg["current_response"]
        if cur is None:
            errors.append(f"Segment '{sid}' has no transcription response.")
            return errors
        ordered_segments.append(
            {
                "id": sid,
                "source_text": cur["source_text"],
                "english_translation": cur["english_translation"],
                "needs_review": bool(cur["needs_review"]),
                "uncertain_words": list(cur["uncertain_words"]),
            }
        )

    payload = {"segments": ordered_segments}
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return []


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Validate Gemini Web batch transcription responses, manage selective retries, "
            "and consolidate approved entries into gemini_manual.json."
        )
    )
    parser.add_argument("--manifest", type=Path, required=True, help="Path to source segmentation manifest.json.")
    parser.add_argument("--batch-dir", type=Path, required=True, help="Path to gemini_batches directory.")
    parser.add_argument(
        "--flag-retry",
        nargs="+",
        default=[],
        metavar="SEG_ID",
        help="Manually flag specific segment IDs for retry.",
    )
    parser.add_argument(
        "--reason",
        default="manual quality review requested retry",
        help="Reason recorded when using --flag-retry.",
    )
    parser.add_argument(
        "--approve",
        nargs="+",
        default=[],
        metavar="SEG_ID",
        help="Explicitly approve specific segment IDs.",
    )
    parser.add_argument(
        "--approve-all-valid",
        action="store_true",
        help="Explicitly approve all segments currently awaiting_manual_review (excludes requires_retry).",
    )
    parser.add_argument(
        "--prepare-retry",
        action="store_true",
        help="Generate retry WAV copies (no separators), prompt, and report for requires_retry segments.",
    )
    parser.add_argument(
        "--import-retry",
        type=Path,
        default=None,
        help="Import a selective retry JSON response updating only matching retry segments.",
    )
    parser.add_argument(
        "--consolidate",
        action="store_true",
        help="Consolidate all approved segments into gemini_manual.json for import_transcript.py.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output path for --consolidate (default: <manifest_dir>/gemini_manual.json).",
    )
    parser.add_argument(
        "--allow-override-approved",
        action="store_true",
        help="Explicitly allow overriding or re-flagging an already approved segment.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow overwriting an existing consolidated gemini_manual.json.",
    )
    return parser.parse_args()


def print_status_summary(state: dict[str, Any]) -> None:
    s = state["summary"]
    print(f"Source: {state['source_audio_path']} (sha256={state['source_sha256'][:12]}...)")
    print(
        f"Summary: total={s['total_segments']} | approved={s['approved']} | "
        f"awaiting_manual_review={s['awaiting_manual_review']} | "
        f"requires_retry={s['requires_retry']} | "
        f"missing_response={s['missing_response']} | "
        f"batch_errors={s['batch_error_count']}"
    )
    for b_id, errs in state.get("batch_errors", {}).items():
        for err in errs:
            print(f"  [BATCH ERROR] {b_id}: {err}", file=sys.stderr)
    for sid, seg in state["segments"].items():
        if seg["status"] == STATUS_REQUIRES_RETRY:
            print(f"  {sid} ({seg['batch_id']}): {seg['status']} -> {'; '.join(seg['retry_reasons'])}")
        elif seg["status"] == STATUS_AWAITING_REVIEW:
            print(f"  {sid} ({seg['batch_id']}): {seg['status']} (structurally_valid={seg['structurally_valid']})")
        else:
            print(f"  {sid} ({seg['batch_id']}): {seg['status']}")


def main() -> int:
    configure_console_utf8()
    args = parse_args()

    manifest_path = args.manifest.resolve()
    manifest_dir = manifest_path.parent
    batch_dir = args.batch_dir.resolve()
    batch_manifest_path = batch_dir / "batch_manifest.json"
    state_path = batch_dir / "validation_state.json"

    try:
        manifest = load_json_object(manifest_path, "manifest")
        batch_manifest = load_json_object(batch_manifest_path, "batch_manifest")
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    existing_state: dict[str, Any] | None = None
    if state_path.is_file():
        try:
            existing_state = load_json_object(state_path, "validation_state")
        except ValueError:
            existing_state = None

    manifest_sha256 = compute_sha256_file(manifest_path)
    batch_manifest_sha256 = compute_sha256_file(batch_manifest_path)

    state = init_or_refresh_state(
        manifest=manifest,
        manifest_path=manifest_path,
        manifest_sha256=manifest_sha256,
        batch_manifest=batch_manifest,
        batch_manifest_path=batch_manifest_path,
        batch_manifest_sha256=batch_manifest_sha256,
        batch_dir=batch_dir,
        existing_state=existing_state,
    )

    exit_code = 0

    if args.import_retry is not None:
        updated, errs = import_retry_response(
            state=state,
            retry_json_path=args.import_retry.resolve(),
            allow_override_approved=args.allow_override_approved,
        )
        if errs:
            for err in errs:
                print(f"Retry import error: {err}", file=sys.stderr)
            return 1
        print(f"Imported retry response for segment(s): {updated}")

    if args.flag_retry:
        errs = apply_flag_retry(
            state=state,
            ids=args.flag_retry,
            reason=args.reason,
            allow_override_approved=args.allow_override_approved,
        )
        if errs:
            for err in errs:
                print(f"Flag retry error: {err}", file=sys.stderr)
            exit_code = 1
        else:
            print(f"Flagged for retry: {args.flag_retry}")

    if args.approve or args.approve_all_valid:
        approved_now, errs = apply_approvals(
            state=state,
            ids=args.approve,
            approve_all_valid=args.approve_all_valid,
            allow_override_approved=args.allow_override_approved,
        )
        if errs:
            for err in errs:
                print(f"Approval error: {err}", file=sys.stderr)
            exit_code = 1
        if approved_now:
            print(f"Approved segment(s): {approved_now}")

    # Persist validation_state.json
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print_status_summary(state)
    print(f"State file: {state_path}")

    if args.prepare_retry:
        try:
            round_dir, retry_report = prepare_retry_package(
                state=state,
                manifest_dir=manifest_dir,
                batch_dir=batch_dir,
            )
        except Exception as exc:
            print(f"Prepare retry error: {exc}", file=sys.stderr)
            return 1
        if round_dir is None:
            print("No segments currently require retry; no retry package generated.")
        else:
            print(
                f"Prepared retry package: {round_dir} "
                f"({retry_report['retry_segment_count']} segment(s): {retry_report['retry_segment_ids']})"
            )

    if args.consolidate:
        out_path = (
            args.output.resolve()
            if args.output is not None
            else (manifest_dir / "gemini_manual.json").resolve()
        )
        errs = consolidate_manual_json(
            state=state,
            manifest=manifest,
            output_path=out_path,
            force=args.force,
        )
        if errs:
            for err in errs:
                print(f"Consolidation error: {err}", file=sys.stderr)
            return 1
        print(f"Consolidated manual transcript written: {out_path}")

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
