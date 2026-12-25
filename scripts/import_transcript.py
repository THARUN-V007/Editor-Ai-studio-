"""Import, validate, and merge manual Gemini Web JSON transcriptions with manifest timestamps.

Phase 4.7.5 / 4.7.6:
- Matches Gemini Web transcript entries to local audio segments strictly by exact ID.
- Assigns timestamps exclusively from the local segmentation `manifest.json`.
- Rejects duplicate, missing, or unknown segment IDs, malformed JSON, and out-of-bounds timestamps.
- Preserves original Tamil/Tanglish text, English translation, uncertainty metadata, and silence gaps.
- Stores an immutable `original_import` snapshot per segment alongside `manual_corrections` tracking.
- Writes UTF-8 `source_transcript.json` and human-readable `source_transcript.txt`.
- Supports deterministic caching to reuse unchanged validated imports.

No external packages, API calls, captions, word timestamps, editing decisions, or Remotion changes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0.0"
DEFAULT_PROVIDER = "gemini_web_manual"
DEFAULT_TIMELINE_TYPE = "original_source"
REPO_ROOT = Path(__file__).resolve().parent.parent
FLOAT_TOLERANCE = 1e-4


def configure_console_utf8() -> None:
    """Ensure stdout/stderr print Tamil UTF-8 characters cleanly on Windows."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def compute_sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def compute_cache_key(
    manifest_sha256: str,
    transcript_sha256: str,
    provider: str,
) -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "manifest_sha256": manifest_sha256,
        "transcript_sha256": transcript_sha256,
        "provider": provider,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def format_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def load_json_file(path: Path, label: str) -> dict[str, Any]:
    if not path.exists():
        raise ValueError(f"{label} file not found: {path}")
    if not path.is_file():
        raise ValueError(f"{label} path is not a file: {path}")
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


def validate_manifest(manifest: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate manifest structure, segment IDs, ordering, non-overlap, and source bounds."""
    errors: list[str] = []

    for key in ("source_audio_path", "source_sha256", "sample_rate", "total_samples", "duration_seconds", "segments"):
        if key not in manifest:
            errors.append(f"Manifest missing required field '{key}'.")

    if errors:
        return [], errors

    sample_rate = manifest.get("sample_rate")
    total_samples = manifest.get("total_samples")
    duration_seconds = manifest.get("duration_seconds")
    raw_segments = manifest.get("segments")

    if not isinstance(sample_rate, int) or sample_rate <= 0:
        errors.append(f"Manifest invalid sample_rate: {sample_rate!r}")
    if not isinstance(total_samples, int) or total_samples < 0:
        errors.append(f"Manifest invalid total_samples: {total_samples!r}")
    if not isinstance(duration_seconds, (int, float)) or duration_seconds < 0:
        errors.append(f"Manifest invalid duration_seconds: {duration_seconds!r}")
    if not isinstance(raw_segments, list):
        errors.append("Manifest 'segments' must be a list.")
        return [], errors

    if errors:
        return [], errors

    expected_duration = total_samples / sample_rate
    if abs(float(duration_seconds) - expected_duration) > FLOAT_TOLERANCE:
        errors.append(
            f"Manifest duration_seconds ({duration_seconds}) does not match "
            f"total_samples / sample_rate ({expected_duration:.6f})."
        )

    seen_ids: set[str] = set()
    validated: list[dict[str, Any]] = []
    prev_end_sample: int | None = None
    prev_start_sample: int | None = None

    for idx, seg in enumerate(raw_segments):
        if not isinstance(seg, dict):
            errors.append(f"Manifest segment[{idx}] must be an object.")
            continue

        sid = seg.get("segment_id")
        if not isinstance(sid, str) or not sid.strip():
            errors.append(f"Manifest segment[{idx}] has missing/invalid segment_id.")
            continue
        if sid in seen_ids:
            errors.append(f"Duplicate segment_id in manifest: '{sid}'.")
            continue
        seen_ids.add(sid)

        start_sample = seg.get("start_sample")
        end_sample = seg.get("end_sample")
        start_s = seg.get("start_seconds")
        end_s = seg.get("end_seconds")
        dur_s = seg.get("duration_seconds")
        sample_count = seg.get("sample_count")

        if not isinstance(start_sample, int) or not isinstance(end_sample, int):
            errors.append(f"Manifest segment '{sid}': start_sample/end_sample must be integers.")
            continue
        if start_sample < 0 or end_sample > total_samples:
            errors.append(
                f"Manifest segment '{sid}': sample bounds [{start_sample}, {end_sample}) "
                f"out of source bounds [0, {total_samples})."
            )
        if end_sample <= start_sample:
            errors.append(
                f"Manifest segment '{sid}': non-positive sample duration ({start_sample} >= {end_sample})."
            )
        if sample_count is not None and sample_count != (end_sample - start_sample):
            errors.append(
                f"Manifest segment '{sid}': sample_count {sample_count} != {end_sample - start_sample}."
            )
        if prev_start_sample is not None and start_sample < prev_start_sample:
            errors.append(
                f"Manifest segment '{sid}': out of order (start {start_sample} < prev start {prev_start_sample})."
            )
        if prev_end_sample is not None and start_sample < prev_end_sample:
            errors.append(
                f"Manifest segment '{sid}': overlap (start {start_sample} < prev end {prev_end_sample})."
            )

        if not isinstance(start_s, (int, float)) or not isinstance(end_s, (int, float)):
            errors.append(f"Manifest segment '{sid}': start_seconds/end_seconds must be numeric.")
        else:
            if start_s < 0.0 or end_s > float(duration_seconds) + FLOAT_TOLERANCE:
                errors.append(
                    f"Manifest segment '{sid}': timestamp bounds [{start_s}, {end_s}]s "
                    f"out of source duration [0, {duration_seconds}]s."
                )
            if end_s <= start_s:
                errors.append(
                    f"Manifest segment '{sid}': non-positive duration ({start_s} >= {end_s})."
                )
            expected_start_s = start_sample / sample_rate
            expected_end_s = end_sample / sample_rate
            if abs(float(start_s) - expected_start_s) > FLOAT_TOLERANCE:
                errors.append(
                    f"Manifest segment '{sid}': start_seconds ({start_s}) != "
                    f"start_sample/sample_rate ({expected_start_s:.6f})."
                )
            if abs(float(end_s) - expected_end_s) > FLOAT_TOLERANCE:
                errors.append(
                    f"Manifest segment '{sid}': end_seconds ({end_s}) != "
                    f"end_sample/sample_rate ({expected_end_s:.6f})."
                )
            if dur_s is not None and abs(float(dur_s) - (float(end_s) - float(start_s))) > FLOAT_TOLERANCE:
                errors.append(
                    f"Manifest segment '{sid}': duration_seconds ({dur_s}) mismatch."
                )

        prev_start_sample = start_sample
        prev_end_sample = end_sample
        validated.append(seg)

    return validated, errors


def validate_gemini_transcript(
    transcript_data: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], list[str], list[str]]:
    """Validate manual Gemini JSON structure and detect duplicate IDs."""
    errors: list[str] = []
    warnings: list[str] = []

    raw_segments = transcript_data.get("segments")
    if not isinstance(raw_segments, list):
        errors.append("Transcript JSON must contain a 'segments' list.")
        return {}, errors, warnings

    by_id: dict[str, dict[str, Any]] = {}
    timestamp_like_keys = {"start", "end", "start_seconds", "end_seconds", "start_sample", "end_sample", "timestamp"}

    for idx, entry in enumerate(raw_segments):
        if not isinstance(entry, dict):
            errors.append(f"Transcript segment[{idx}] must be an object.")
            continue

        sid = entry.get("id")
        if not isinstance(sid, str) or not sid.strip():
            errors.append(f"Transcript segment[{idx}] has missing or invalid 'id'.")
            continue

        if sid in by_id:
            errors.append(f"Duplicate segment ID in transcript JSON: '{sid}'.")
            continue

        source_text = entry.get("source_text")
        english_translation = entry.get("english_translation")
        needs_review = entry.get("needs_review")
        uncertain_words = entry.get("uncertain_words")

        if not isinstance(source_text, str):
            errors.append(f"Transcript segment '{sid}': 'source_text' must be a string.")
        if not isinstance(english_translation, str):
            errors.append(f"Transcript segment '{sid}': 'english_translation' must be a string.")
        if not isinstance(needs_review, bool):
            errors.append(f"Transcript segment '{sid}': 'needs_review' must be a boolean.")
        if not isinstance(uncertain_words, list) or not all(
            isinstance(w, str) for w in uncertain_words
        ):
            errors.append(
                f"Transcript segment '{sid}': 'uncertain_words' must be a list of strings."
            )

        ignored_ts = sorted(timestamp_like_keys.intersection(entry.keys()))
        if ignored_ts:
            warnings.append(
                f"Transcript segment '{sid}': ignored provider timestamp field(s) {ignored_ts}; "
                "timestamps are assigned exclusively from the local manifest."
            )

        by_id[sid] = entry

    return by_id, errors, warnings


def build_human_readable_text(payload: dict[str, Any]) -> str:
    """Format a UTF-8 human-readable timestamped transcript for manual verification."""
    lines: list[str] = [
        f"Source Audio : {payload['source_audio_path']}",
        f"Source SHA256: {payload['source_sha256']}",
        f"Duration     : {payload['duration_timestamp']} ({payload['duration_seconds']:.3f}s)",
        f"Provider     : {payload['transcription_provider']}",
        f"Timeline     : {payload['timeline_type']}",
        f"Segments     : {payload['segment_count']} (needs_review: {payload['needs_review_count']})",
        "Note         : Segment boundaries are Silero VAD-estimated from the local manifest (not word timestamps).",
        "",
    ]

    for seg in payload["segments"]:
        gap = float(seg["silence_gap_before_seconds"])
        if gap > 0.0:
            lines.append(f"  [silence gap before: {gap:.3f}s]")
        review_tag = " [NEEDS REVIEW]" if seg["needs_review"] else ""
        forced_tag = " [FORCED SPLIT]" if seg.get("forced_split") else ""
        lines.append(
            f"[{seg['segment_id']}] {seg['start_timestamp']} --> {seg['end_timestamp']} "
            f"(samples {seg['start_sample']}..{seg['end_sample']}, {seg['duration_seconds']:.3f}s)"
            f"{review_tag}{forced_tag}"
        )
        lines.append(f"  TA/TG: {seg['source_text']}")
        lines.append(f"  EN   : {seg['english_translation']}")
        if seg["uncertain_words"]:
            lines.append(f"  Uncertain words: {', '.join(seg['uncertain_words'])}")
        if seg["manual_corrections"]:
            lines.append(f"  Manual corrections: {len(seg['manual_corrections'])}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def try_load_cached_output(
    out_json_path: Path,
    out_txt_path: Path,
    expected_cache_key: str,
) -> dict[str, Any] | None:
    if not (out_json_path.is_file() and out_txt_path.is_file()):
        return None
    try:
        cached = json.loads(out_json_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if cached.get("cache_key") != expected_cache_key:
        return None
    if not cached.get("validation", {}).get("valid", False):
        return None
    return cached


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Validate and merge a manually obtained Gemini Web JSON transcript with "
            "a local segmentation manifest.json."
        )
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        required=True,
        help="Path to local segmentation manifest.json.",
    )
    parser.add_argument(
        "--transcript",
        type=Path,
        required=True,
        help="Path to manually obtained Gemini Web JSON transcription file.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Directory for merged source_transcript.json and source_transcript.txt.",
    )
    parser.add_argument(
        "--provider",
        default=DEFAULT_PROVIDER,
        help=f"Transcription provider identifier (default: '{DEFAULT_PROVIDER}').",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Bypass cache and regenerate output files.",
    )
    return parser.parse_args()


def main() -> int:
    configure_console_utf8()
    args = parse_args()

    manifest_path = args.manifest.resolve()
    transcript_path = args.transcript.resolve()
    output_dir = args.output_dir.resolve()
    out_json_path = output_dir / "source_transcript.json"
    out_txt_path = output_dir / "source_transcript.txt"

    t0 = time.perf_counter()

    # Load JSON files safely.
    try:
        manifest = load_json_file(manifest_path, "manifest")
        transcript_data = load_json_file(transcript_path, "transcript")
    except ValueError as exc:
        print(f"Validation error: {exc}", file=sys.stderr)
        return 1

    manifest_sha256 = compute_sha256_file(manifest_path)
    transcript_sha256 = compute_sha256_file(transcript_path)
    cache_key = compute_cache_key(manifest_sha256, transcript_sha256, args.provider)

    if not args.force:
        cached = try_load_cached_output(out_json_path, out_txt_path, cache_key)
        if cached is not None:
            print(f"Cache hit: reusing validated transcript at {out_json_path}")
            print(f"Source: {cached['source_audio_path']} (sha256={cached['source_sha256'][:12]}...)")
            print(
                f"Segments: {cached['segment_count']} "
                f"(needs_review: {cached['needs_review_count']}, "
                f"valid: {cached['validation']['valid']})"
            )
            return 0

    # Validate manifest and transcript independently.
    manifest_segments, manifest_errors = validate_manifest(manifest)
    transcript_by_id, transcript_errors, warnings = validate_gemini_transcript(transcript_data)

    # Check exact ID set alignment.
    manifest_ids = [seg["segment_id"] for seg in manifest_segments]
    manifest_id_set = set(manifest_ids)
    transcript_id_set = set(transcript_by_id.keys())

    missing_ids = sorted(manifest_id_set - transcript_id_set)
    unknown_ids = sorted(transcript_id_set - manifest_id_set)

    alignment_errors: list[str] = []
    if missing_ids:
        alignment_errors.append(
            f"Missing segment ID(s) in transcript JSON (present in manifest): {missing_ids}."
        )
    if unknown_ids:
        alignment_errors.append(
            f"Unknown segment ID(s) in transcript JSON (absent from manifest): {unknown_ids}."
        )

    all_errors = manifest_errors + transcript_errors + alignment_errors
    if all_errors:
        print("Validation failed. Merged transcript was NOT written:", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    # Merge strictly using manifest timestamps and preserving original import verbatim.
    merged_segments: list[dict[str, Any]] = []
    silence_gaps: list[dict[str, Any]] = []
    needs_review_count = 0
    uncertain_word_count = 0
    prev_end_sample = 0
    sample_rate = int(manifest["sample_rate"])

    for m_seg in manifest_segments:
        sid = m_seg["segment_id"]
        t_seg = transcript_by_id[sid]

        start_sample = int(m_seg["start_sample"])
        end_sample = int(m_seg["end_sample"])
        if start_sample > prev_end_sample:
            silence_gaps.append(
                {
                    "after_segment_id": merged_segments[-1]["segment_id"] if merged_segments else None,
                    "before_segment_id": sid,
                    "start_sample": prev_end_sample,
                    "end_sample": start_sample,
                    "duration_seconds": round((start_sample - prev_end_sample) / sample_rate, 6),
                }
            )
        prev_end_sample = end_sample

        needs_review = bool(t_seg["needs_review"])
        uncertain_words = list(t_seg["uncertain_words"])
        if needs_review:
            needs_review_count += 1
        uncertain_word_count += len(uncertain_words)

        original_snapshot = {
            "source_text": t_seg["source_text"],
            "english_translation": t_seg["english_translation"],
            "needs_review": needs_review,
            "uncertain_words": list(uncertain_words),
        }

        merged_segments.append(
            {
                "segment_id": sid,
                "start_sample": start_sample,
                "end_sample": end_sample,
                "sample_count": int(m_seg.get("sample_count", end_sample - start_sample)),
                "start_seconds": float(m_seg["start_seconds"]),
                "end_seconds": float(m_seg["end_seconds"]),
                "duration_seconds": float(m_seg["duration_seconds"]),
                "start_timestamp": m_seg["start_timestamp"],
                "end_timestamp": m_seg["end_timestamp"],
                "silence_gap_before_seconds": float(m_seg.get("silence_gap_before_seconds", 0.0)),
                "boundary_type": m_seg.get("boundary_type", "vad_estimated_with_padding"),
                "forced_split": bool(m_seg.get("forced_split", False)),
                "split_reason": m_seg.get("split_reason", "natural_silence"),
                "relative_audio_path": m_seg.get("relative_path"),
                "source_text": t_seg["source_text"],
                "english_translation": t_seg["english_translation"],
                "needs_review": needs_review,
                "uncertain_words": uncertain_words,
                "status": "needs_review" if needs_review else "imported",
                "original_import": original_snapshot,
                "manual_corrections": [],
            }
        )

    total_samples = int(manifest["total_samples"])
    if prev_end_sample < total_samples:
        silence_gaps.append(
            {
                "after_segment_id": merged_segments[-1]["segment_id"] if merged_segments else None,
                "before_segment_id": None,
                "start_sample": prev_end_sample,
                "end_sample": total_samples,
                "duration_seconds": round((total_samples - prev_end_sample) / sample_rate, 6),
            }
        )

    elapsed_s = time.perf_counter() - t0
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "timeline_type": DEFAULT_TIMELINE_TYPE,
        "source_audio_path": manifest["source_audio_path"],
        "source_sha256": manifest["source_sha256"],
        "sample_rate": sample_rate,
        "total_samples": total_samples,
        "duration_seconds": float(manifest["duration_seconds"]),
        "duration_timestamp": manifest.get("duration_timestamp", ""),
        "manifest_path": format_path(manifest_path),
        "manifest_sha256": manifest_sha256,
        "manifest_cache_key": manifest.get("cache_key"),
        "transcript_input_path": format_path(transcript_path),
        "transcript_input_sha256": transcript_sha256,
        "transcription_provider": args.provider,
        "import_mode": "manual_json_exact_id_match",
        "cache_key": cache_key,
        "boundary_precision_note": (
            "All timestamps are assigned exclusively from the local segmentation manifest.json. "
            "Segment sample bounds are exact PCM indices of the saved WAV slices; speech start/end "
            "times are Silero VAD estimates and are NOT word-level timestamps or final captions."
        ),
        "segment_count": len(merged_segments),
        "needs_review_count": needs_review_count,
        "uncertain_word_count": uncertain_word_count,
        "total_speech_duration_seconds": float(manifest.get("total_speech_duration_seconds", 0.0)),
        "total_silence_gap_seconds": float(manifest.get("total_silence_gap_seconds", 0.0)),
        "processing_time_seconds": round(elapsed_s, 3),
        "validation": {
            "valid": True,
            "checks": {
                "manifest_valid": True,
                "transcript_schema_valid": True,
                "no_duplicate_ids": True,
                "no_missing_ids": True,
                "no_unknown_ids": True,
                "timestamps_within_source_bounds": True,
            },
            "warnings": warnings,
            "errors": [],
        },
        "silence_gaps": silence_gaps,
        "segments": merged_segments,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    out_json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    out_txt_path.write_text(build_human_readable_text(payload), encoding="utf-8")

    for w in warnings:
        print(f"Warning: {w}", file=sys.stderr)
    print(f"Import validated and merged: {len(merged_segments)} segment(s)")
    print(f"Source: {payload['source_audio_path']} (sha256={payload['source_sha256'][:12]}...)")
    print(f"Provider: {payload['transcription_provider']}")
    print(f"Needs review: {needs_review_count} | Uncertain words: {uncertain_word_count}")
    print(f"JSON output: {out_json_path}")
    print(f"Text output: {out_txt_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
