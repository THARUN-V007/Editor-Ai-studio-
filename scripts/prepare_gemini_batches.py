"""Prepare temporary Gemini Web audio upload batches from a validated manifest.

Phase 4.7.9:
- Reads a validated segmentation `manifest.json` and existing mono PCM WAV segments.
- Combines consecutive speech segments into temporary WAV batches within configurable
  segment-count and total-duration limits (including separators), without splitting
  existing speech segments (oversized segments are placed in solo batches and flagged).
- Inserts an identifiable low-volume tone separator cushioned by silence between segments
  with zero overlap and zero speed/pitch modification to speech.
- Generates `batch_manifest.json`, per-batch Gemini transcription prompt text files
  (never requesting Gemini timestamps), and a human-readable `upload_checklist.txt`.
- Verifies that every segment appears exactly once across batches and that extracted
  batch speech PCM samples match the original segment WAVs bit-for-bit.
- Supports deterministic caching based on source/segment hashes and batch settings.

Uses Python standard library and NumPy only. No external APIs or package installs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np

SCHEMA_VERSION = "1.0.0"
DEFAULT_MAX_SEGMENTS = 12
DEFAULT_MAX_BATCH_S = 60.0
DEFAULT_SEPARATOR_LEAD_MS = 350
DEFAULT_SEPARATOR_TONE_MS = 300
DEFAULT_SEPARATOR_TRAIL_MS = 350
DEFAULT_TONE_FREQ_HZ = 880.0
DEFAULT_TONE_AMPLITUDE = 0.08  # ~ -22 dBFS
DEFAULT_FADE_MS = 15

REPO_ROOT = Path(__file__).resolve().parent.parent


def configure_console_utf8() -> None:
    """Ensure stdout/stderr print UTF-8 cleanly on Windows."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def format_timestamp(seconds: float) -> str:
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"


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


def load_manifest(manifest_path: Path) -> dict[str, Any]:
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Manifest root must be a JSON object.")
    if not data.get("validation", {}).get("valid", False):
        raise ValueError("Source manifest is not marked valid (validation.valid != true).")
    for key in ("source_audio_path", "source_sha256", "sample_rate", "channels", "sample_width_bytes", "segments"):
        if key not in data:
            raise ValueError(f"Manifest missing required field '{key}'.")
    if data["sample_width_bytes"] != 2:
        raise ValueError(
            f"Unsupported sample_width_bytes={data['sample_width_bytes']}. Expected 16-bit PCM (2 bytes)."
        )
    if data["channels"] != 1:
        raise ValueError(f"Unsupported channels={data['channels']}. Expected mono (1 channel).")
    return data


def read_wav_pcm_bytes(
    wav_path: Path,
    expected_sr: int,
    expected_ch: int,
    expected_sw: int,
    expected_samples: int,
) -> bytes:
    if not wav_path.is_file():
        raise FileNotFoundError(f"Segment WAV missing: {wav_path}")
    with wave.open(str(wav_path), "rb") as wf:
        if wf.getcomptype() != "NONE":
            raise ValueError(f"Segment WAV is compressed ({wf.getcomptype()}): {wav_path}")
        if wf.getframerate() != expected_sr:
            raise ValueError(f"Sample rate mismatch in {wav_path}: {wf.getframerate()} != {expected_sr}")
        if wf.getnchannels() != expected_ch:
            raise ValueError(f"Channel count mismatch in {wav_path}: {wf.getnchannels()} != {expected_ch}")
        if wf.getsampwidth() != expected_sw:
            raise ValueError(f"Sample width mismatch in {wav_path}: {wf.getsampwidth()} != {expected_sw}")
        nframes = wf.getnframes()
        if nframes != expected_samples:
            raise ValueError(
                f"Sample count mismatch in {wav_path}: {nframes} != manifest {expected_samples}"
            )
        return wf.readframes(nframes)


def build_separator_pcm(
    sample_rate: int,
    lead_ms: int,
    tone_ms: int,
    trail_ms: int,
    tone_freq_hz: float,
    tone_amplitude: float,
    fade_ms: int = DEFAULT_FADE_MS,
) -> tuple[bytes, int, int, int]:
    """Generate a low-volume faded sine tone cushioned by silence (mono 16-bit PCM).

    Returns:
        (pcm_bytes, lead_samples, tone_samples, trail_samples)
    """
    lead_samples = int(round(sample_rate * lead_ms / 1000.0))
    tone_samples = int(round(sample_rate * tone_ms / 1000.0))
    trail_samples = int(round(sample_rate * trail_ms / 1000.0))

    lead = np.zeros(lead_samples, dtype=np.float32)
    trail = np.zeros(trail_samples, dtype=np.float32)

    if tone_samples > 0:
        t = np.arange(tone_samples, dtype=np.float32) / float(sample_rate)
        tone = float(tone_amplitude) * np.sin(2.0 * np.pi * float(tone_freq_hz) * t)
        fade_samples = min(tone_samples // 2, int(round(sample_rate * fade_ms / 1000.0)))
        if fade_samples > 0:
            ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fade_samples, dtype=np.float32)))
            tone[:fade_samples] *= ramp
            tone[-fade_samples:] *= ramp[::-1]
    else:
        tone = np.empty(0, dtype=np.float32)

    sep_f32 = np.concatenate([lead, tone, trail])
    sep_i16 = np.clip(np.round(sep_f32 * 32767.0), -32768, 32767).astype("<i2")
    return sep_i16.tobytes(), lead_samples, tone_samples, trail_samples


def plan_batches(
    segments: list[dict[str, Any]],
    sample_rate: int,
    max_segments: int,
    max_batch_s: float,
    sep_total_samples: int,
) -> list[tuple[list[dict[str, Any]], bool]]:
    """Group consecutive segments into batches without ever splitting a segment.

    Returns list of (batch_segments, is_oversized).
    """
    max_batch_samples = int(round(max_batch_s * sample_rate))
    batches: list[tuple[list[dict[str, Any]], bool]] = []
    current: list[dict[str, Any]] = []
    current_samples = 0

    for seg in segments:
        seg_samples = int(seg["sample_count"])

        # Handle oversized individual segment separately in its own batch.
        if seg_samples > max_batch_samples:
            if current:
                batches.append((current, False))
                current = []
                current_samples = 0
            batches.append(([seg], True))
            continue

        if not current:
            current = [seg]
            current_samples = seg_samples
            continue

        projected_samples = current_samples + sep_total_samples + seg_samples
        if (len(current) + 1) <= max_segments and projected_samples <= max_batch_samples:
            current.append(seg)
            current_samples = projected_samples
        else:
            batches.append((current, False))
            current = [seg]
            current_samples = seg_samples

    if current:
        batches.append((current, False))

    return batches


def compute_cache_key(
    source_sha256: str,
    manifest_sha256: str,
    segment_hashes: list[dict[str, str]],
    settings: dict[str, Any],
) -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "source_sha256": source_sha256,
        "manifest_sha256": manifest_sha256,
        "segment_hashes": segment_hashes,
        "settings": settings,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def try_load_cached_batch_manifest(
    batch_manifest_path: Path,
    expected_cache_key: str,
    output_dir: Path,
) -> dict[str, Any] | None:
    if not batch_manifest_path.is_file():
        return None
    try:
        cached = json.loads(batch_manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if cached.get("cache_key") != expected_cache_key:
        return None
    if not cached.get("validation", {}).get("valid", False):
        return None
    checklist_path = output_dir / "upload_checklist.txt"
    if not checklist_path.is_file():
        return None
    for batch in cached.get("batches", []):
        if not (output_dir / batch["relative_audio_path"]).is_file():
            return None
        if not (output_dir / batch["relative_prompt_path"]).is_file():
            return None
    return cached


def build_batch_prompt(batch: dict[str, Any]) -> str:
    """Create a clear Gemini Web prompt for one batch without requesting timestamps."""
    seg_lines = []
    for s in batch["segments"]:
        seg_lines.append(
            f"  - {s['segment_id']}: batch-local audio {s['batch_start_timestamp']} to "
            f"{s['batch_end_timestamp']} ({s['duration_seconds']:.3f}s)"
        )

    example_id = batch["segments"][0]["segment_id"]
    lines = [
        f"Batch ID: {batch['batch_id']}",
        f"Audio file to upload: {batch['relative_audio_path']} ({batch['duration_seconds']:.3f}s total)",
        "",
        "Task:",
        "Transcribe and translate the attached Tamil/Tanglish speech audio batch.",
        "This temporary batch contains consecutive speech clips separated by a short,",
        "low-volume beep tone surrounded by silence.",
        "",
        "Important rules:",
        "1. IGNORE the short low-volume separator beep tones and silence between clips.",
        "2. Return EXACTLY ONE JSON object in the 'segments' array for EACH segment ID listed below, in the EXACT same order.",
        "3. Use the exact segment ID strings provided below. Do NOT invent, merge, skip, or rename IDs.",
        "4. Do NOT generate or include any timestamps.",
        "5. Preserve the original spoken Tamil/Tanglish wording in 'source_text' (keep English loanwords naturally).",
        "6. Provide a natural, accurate English translation in 'english_translation'.",
        "7. If any speech is unclear, cut off, or uncertain, set 'needs_review': true and list the uncertain words in 'uncertain_words'.",
        "8. Output valid JSON only (no extra commentary or markdown explanations).",
        "",
        "Ordered segment IDs and TEMPORARY batch-local speech intervals",
        "(these are positions inside the uploaded batch WAV, NOT original source timestamps):",
        *seg_lines,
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
    return "\n".join(lines) + "\n"


def build_upload_checklist(batch_manifest: dict[str, Any], output_dir: Path) -> str:
    """Create a human-readable upload checklist for manual Gemini Web transcription."""
    lines = [
        "Gemini Web Manual Upload Checklist",
        "==================================",
        f"Source audio     : {batch_manifest['source_audio_path']}",
        f"Source manifest  : {batch_manifest['source_manifest_path']}",
        f"Output directory : {format_path(output_dir)}",
        f"Total segments   : {batch_manifest['total_segments']}",
        f"Total batches    : {batch_manifest['batch_count']}",
        "",
        "Note: Batch audio intervals inside prompt files are TEMPORARY batch-local positions.",
        "Original source timestamps remain authoritative in the source manifest.json and",
        "will be restored by scripts/import_transcript.py during import.",
        "",
    ]

    for batch in batch_manifest["batches"]:
        oversized_tag = " [OVERSIZED SINGLE SEGMENT]" if batch["oversized_segment"] else ""
        lines.extend(
            [
                f"[{batch['batch_id']}]{oversized_tag}",
                f"  1. Upload audio : {batch['relative_audio_path']} "
                f"({batch['duration_seconds']:.3f}s, {batch['file_size_bytes']} bytes)",
                f"  2. Paste prompt : {batch['relative_prompt_path']}",
                f"  3. Segment IDs  : {', '.join(batch['segment_ids'])} ({batch['segment_count']} segment(s))",
                f"  4. Save reply   : {batch['batch_id']}_gemini_response.json (inside this folder)",
                "",
            ]
        )

    return "\n".join(lines).rstrip() + "\n"


def validate_generated_batches(
    batches: list[dict[str, Any]],
    source_segments: list[dict[str, Any]],
    source_pcm_by_id: dict[str, bytes],
    output_dir: Path,
    sample_rate: int,
    channels: int,
    sample_width: int,
    max_segments: int,
    max_batch_s: float,
) -> dict[str, Any]:
    """Verify exact coverage, non-overlap, limits, and bit-exact PCM round-trip."""
    errors: list[str] = []
    seen_ids: list[str] = []

    for batch in batches:
        batch_wav_path = output_dir / batch["relative_audio_path"]
        if not batch_wav_path.is_file():
            errors.append(f"{batch['batch_id']}: missing batch WAV file {batch_wav_path}")
            continue

        if not batch["oversized_segment"]:
            if batch["segment_count"] > max_segments:
                errors.append(
                    f"{batch['batch_id']}: segment_count {batch['segment_count']} > limit {max_segments}"
                )
            if batch["duration_seconds"] > max_batch_s + 1e-5:
                errors.append(
                    f"{batch['batch_id']}: duration {batch['duration_seconds']:.3f}s > limit {max_batch_s:.3f}s"
                )

        with wave.open(str(batch_wav_path), "rb") as wf:
            if (
                wf.getframerate() != sample_rate
                or wf.getnchannels() != channels
                or wf.getsampwidth() != sample_width
            ):
                errors.append(f"{batch['batch_id']}: batch WAV format mismatch.")
                continue
            if wf.getnframes() != batch["total_samples"]:
                errors.append(
                    f"{batch['batch_id']}: frame count {wf.getnframes()} != expected {batch['total_samples']}."
                )
                continue
            batch_pcm = wf.readframes(batch["total_samples"])

        # Check ordering and non-overlap of speech + separator intervals.
        prev_end = 0
        for seg, sep_idx in zip(batch["segments"], range(len(batch["segments"]))):
            s_start = int(seg["batch_start_sample"])
            s_end = int(seg["batch_end_sample"])
            sid = seg["segment_id"]
            seen_ids.append(sid)

            if s_start < prev_end:
                errors.append(
                    f"{batch['batch_id']}: overlap detected before {sid} ({s_start} < {prev_end})."
                )
            if s_end <= s_start:
                errors.append(f"{batch['batch_id']}: non-positive speech span for {sid}.")

            byte_start = s_start * sample_width
            byte_end = s_end * sample_width
            extracted_pcm = batch_pcm[byte_start:byte_end]
            original_pcm = source_pcm_by_id[sid]
            if extracted_pcm != original_pcm:
                errors.append(
                    f"{batch['batch_id']}: PCM byte mismatch for {sid} "
                    f"(extracted {len(extracted_pcm)} bytes != original {len(original_pcm)} bytes)."
                )
            prev_end = s_end

            if sep_idx < len(batch["separators"]):
                sep = batch["separators"][sep_idx]
                if sep["batch_start_sample"] != s_end:
                    errors.append(
                        f"{batch['batch_id']}: separator {sep['separator_index']} does not start cleanly after {sid}."
                    )
                prev_end = int(sep["batch_end_sample"])

    expected_ids = [s["segment_id"] for s in source_segments]
    exact_once = (len(seen_ids) == len(expected_ids)) and (set(seen_ids) == set(expected_ids))
    exact_order = seen_ids == expected_ids
    if not exact_once:
        errors.append(
            f"Segment coverage mismatch: expected {expected_ids}, got {seen_ids}."
        )
    elif not exact_order:
        errors.append("Segment order across batches does not match source manifest order.")

    return {
        "valid": len(errors) == 0,
        "checks": {
            "every_segment_exactly_once": exact_once,
            "preserves_segment_order": exact_order,
            "bit_exact_pcm_roundtrip": not any("PCM byte mismatch" in e for e in errors),
            "no_overlap_with_separators": not any("overlap detected" in e for e in errors),
            "respects_batch_limits": not any("limit" in e for e in errors),
        },
        "errors": errors,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Prepare temporary Gemini Web audio upload batches from a validated "
            "source segmentation manifest.json."
        )
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        required=True,
        help="Path to validated source segmentation manifest.json.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory for batch files (default: <manifest_dir>/gemini_batches).",
    )
    parser.add_argument(
        "--max-segments",
        type=int,
        default=DEFAULT_MAX_SEGMENTS,
        help=f"Maximum speech segments per batch (default: {DEFAULT_MAX_SEGMENTS}).",
    )
    parser.add_argument(
        "--max-batch-s",
        type=float,
        default=DEFAULT_MAX_BATCH_S,
        help=(
            "Maximum total batch duration in seconds including separators "
            f"(default: {DEFAULT_MAX_BATCH_S})."
        ),
    )
    parser.add_argument(
        "--separator-lead-ms",
        type=int,
        default=DEFAULT_SEPARATOR_LEAD_MS,
        help=f"Leading silence before separator tone in ms (default: {DEFAULT_SEPARATOR_LEAD_MS}).",
    )
    parser.add_argument(
        "--separator-tone-ms",
        type=int,
        default=DEFAULT_SEPARATOR_TONE_MS,
        help=f"Separator tone duration in ms (default: {DEFAULT_SEPARATOR_TONE_MS}).",
    )
    parser.add_argument(
        "--separator-trail-ms",
        type=int,
        default=DEFAULT_SEPARATOR_TRAIL_MS,
        help=f"Trailing silence after separator tone in ms (default: {DEFAULT_SEPARATOR_TRAIL_MS}).",
    )
    parser.add_argument(
        "--tone-freq-hz",
        type=float,
        default=DEFAULT_TONE_FREQ_HZ,
        help=f"Separator tone frequency in Hz (default: {DEFAULT_TONE_FREQ_HZ}).",
    )
    parser.add_argument(
        "--tone-amplitude",
        type=float,
        default=DEFAULT_TONE_AMPLITUDE,
        help=f"Separator tone peak amplitude 0..1 (default: {DEFAULT_TONE_AMPLITUDE}).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore cache and regenerate batch files.",
    )
    return parser.parse_args()


def main() -> int:
    configure_console_utf8()
    args = parse_args()

    if args.max_segments < 1:
        print("Error: --max-segments must be >= 1.", file=sys.stderr)
        return 1
    if args.max_batch_s <= 0:
        print("Error: --max-batch-s must be > 0.", file=sys.stderr)
        return 1
    if args.separator_lead_ms < 0 or args.separator_tone_ms < 0 or args.separator_trail_ms < 0:
        print("Error: separator durations must be >= 0.", file=sys.stderr)
        return 1
    if not (0.0 <= args.tone_amplitude <= 0.5):
        print("Error: --tone-amplitude must be between 0.0 and 0.5.", file=sys.stderr)
        return 1

    manifest_path = args.manifest.resolve()
    manifest_dir = manifest_path.parent
    output_dir = (
        args.output_dir.resolve()
        if args.output_dir is not None
        else (manifest_dir / "gemini_batches").resolve()
    )
    batch_manifest_path = output_dir / "batch_manifest.json"
    checklist_path = output_dir / "upload_checklist.txt"

    t0 = time.perf_counter()
    try:
        manifest = load_manifest(manifest_path)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    source_segments = manifest["segments"]
    if not source_segments:
        print("Notice: Manifest contains 0 speech segments. Nothing to batch.")
        return 0

    sample_rate = int(manifest["sample_rate"])
    channels = int(manifest["channels"])
    sample_width = int(manifest["sample_width_bytes"])
    manifest_sha256 = compute_sha256_file(manifest_path)

    settings = {
        "max_segments": int(args.max_segments),
        "max_batch_seconds": float(args.max_batch_s),
        "separator_lead_ms": int(args.separator_lead_ms),
        "separator_tone_ms": int(args.separator_tone_ms),
        "separator_trail_ms": int(args.separator_trail_ms),
        "tone_freq_hz": float(args.tone_freq_hz),
        "tone_amplitude": float(args.tone_amplitude),
        "fade_ms": DEFAULT_FADE_MS,
    }

    # Read all source segment WAVs read-only and hash them for cache + provenance.
    source_pcm_by_id: dict[str, bytes] = {}
    segment_hash_by_id: dict[str, str] = {}
    segment_hashes_list: list[dict[str, str]] = []
    try:
        for seg in source_segments:
            sid = seg["segment_id"]
            seg_wav = manifest_dir / seg["relative_path"]
            pcm = read_wav_pcm_bytes(
                seg_wav,
                expected_sr=sample_rate,
                expected_ch=channels,
                expected_sw=sample_width,
                expected_samples=int(seg["sample_count"]),
            )
            seg_hash = compute_sha256_file(seg_wav)
            source_pcm_by_id[sid] = pcm
            segment_hash_by_id[sid] = seg_hash
            segment_hashes_list.append({"segment_id": sid, "sha256": seg_hash})
    except Exception as exc:
        print(f"Error reading source segment WAV: {exc}", file=sys.stderr)
        return 1

    cache_key = compute_cache_key(
        source_sha256=manifest["source_sha256"],
        manifest_sha256=manifest_sha256,
        segment_hashes=segment_hashes_list,
        settings=settings,
    )

    if not args.force:
        cached = try_load_cached_batch_manifest(batch_manifest_path, cache_key, output_dir)
        if cached is not None:
            print(f"Cache hit: reusing existing batch manifest at {batch_manifest_path}")
            print(
                f"Batches: {cached['batch_count']} | Segments: {cached['total_segments']} "
                f"| Valid: {cached['validation']['valid']}"
            )
            return 0

    sep_pcm, lead_samples, tone_samples, trail_samples = build_separator_pcm(
        sample_rate=sample_rate,
        lead_ms=settings["separator_lead_ms"],
        tone_ms=settings["separator_tone_ms"],
        trail_ms=settings["separator_trail_ms"],
        tone_freq_hz=settings["tone_freq_hz"],
        tone_amplitude=settings["tone_amplitude"],
        fade_ms=DEFAULT_FADE_MS,
    )
    sep_total_samples = lead_samples + tone_samples + trail_samples

    planned_batches = plan_batches(
        segments=source_segments,
        sample_rate=sample_rate,
        max_segments=settings["max_segments"],
        max_batch_s=settings["max_batch_seconds"],
        sep_total_samples=sep_total_samples,
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    # Clean stale batch files inside this managed output directory only.
    for stale in list(output_dir.glob("batch_*.wav")) + list(output_dir.glob("batch_*_prompt.txt")):
        stale.unlink()

    batches_meta: list[dict[str, Any]] = []
    oversized_batch_count = 0

    for b_idx, (b_segments, is_oversized) in enumerate(planned_batches, start=1):
        batch_id = f"batch_{b_idx:03d}"
        batch_wav_name = f"{batch_id}.wav"
        batch_prompt_name = f"{batch_id}_prompt.txt"
        batch_wav_path = output_dir / batch_wav_name
        batch_prompt_path = output_dir / batch_prompt_name

        if is_oversized:
            oversized_batch_count += 1

        chunks: list[bytes] = []
        batch_seg_entries: list[dict[str, Any]] = []
        batch_sep_entries: list[dict[str, Any]] = []
        cursor = 0
        speech_samples = 0
        sep_samples_total = 0

        for s_idx, seg in enumerate(b_segments):
            sid = seg["segment_id"]
            pcm = source_pcm_by_id[sid]
            s_count = int(seg["sample_count"])
            b_start = cursor
            b_end = cursor + s_count
            chunks.append(pcm)
            cursor = b_end
            speech_samples += s_count

            batch_seg_entries.append(
                {
                    "segment_id": sid,
                    "source_start_sample": int(seg["start_sample"]),
                    "source_end_sample": int(seg["end_sample"]),
                    "source_start_seconds": float(seg["start_seconds"]),
                    "source_end_seconds": float(seg["end_seconds"]),
                    "source_start_timestamp": seg["start_timestamp"],
                    "source_end_timestamp": seg["end_timestamp"],
                    "sample_count": s_count,
                    "duration_seconds": round(s_count / sample_rate, 6),
                    "batch_start_sample": b_start,
                    "batch_end_sample": b_end,
                    "batch_start_seconds": round(b_start / sample_rate, 6),
                    "batch_end_seconds": round(b_end / sample_rate, 6),
                    "batch_start_timestamp": format_timestamp(b_start / sample_rate),
                    "batch_end_timestamp": format_timestamp(b_end / sample_rate),
                    "segment_wav_sha256": segment_hash_by_id[sid],
                    "relative_source_segment_path": seg["relative_path"],
                }
            )

            if s_idx < len(b_segments) - 1:
                sep_start = cursor
                sep_end = cursor + sep_total_samples
                tone_start = sep_start + lead_samples
                tone_end = tone_start + tone_samples
                chunks.append(sep_pcm)
                cursor = sep_end
                sep_samples_total += sep_total_samples

                batch_sep_entries.append(
                    {
                        "separator_index": s_idx + 1,
                        "between_segment_ids": [sid, b_segments[s_idx + 1]["segment_id"]],
                        "batch_start_sample": sep_start,
                        "batch_end_sample": sep_end,
                        "batch_start_seconds": round(sep_start / sample_rate, 6),
                        "batch_end_seconds": round(sep_end / sample_rate, 6),
                        "batch_start_timestamp": format_timestamp(sep_start / sample_rate),
                        "batch_end_timestamp": format_timestamp(sep_end / sample_rate),
                        "tone_start_sample": tone_start,
                        "tone_end_sample": tone_end,
                        "duration_seconds": round(sep_total_samples / sample_rate, 6),
                    }
                )

        with wave.open(str(batch_wav_path), "wb") as wf:
            wf.setnchannels(channels)
            wf.setsampwidth(sample_width)
            wf.setframerate(sample_rate)
            for chunk in chunks:
                wf.writeframes(chunk)

        batch_entry: dict[str, Any] = {
            "batch_id": batch_id,
            "relative_audio_path": batch_wav_name,
            "batch_audio_sha256": compute_sha256_file(batch_wav_path),
            "file_size_bytes": batch_wav_path.stat().st_size,
            "relative_prompt_path": batch_prompt_name,
            "segment_ids": [s["segment_id"] for s in b_segments],
            "segment_count": len(b_segments),
            "total_samples": cursor,
            "duration_seconds": round(cursor / sample_rate, 6),
            "duration_timestamp": format_timestamp(cursor / sample_rate),
            "speech_samples": speech_samples,
            "speech_duration_seconds": round(speech_samples / sample_rate, 6),
            "separator_count": len(batch_sep_entries),
            "separator_samples": sep_samples_total,
            "separator_duration_seconds": round(sep_samples_total / sample_rate, 6),
            "oversized_segment": is_oversized,
            "segments": batch_seg_entries,
            "separators": batch_sep_entries,
        }

        batch_prompt_path.write_text(build_batch_prompt(batch_entry), encoding="utf-8")
        batches_meta.append(batch_entry)

    validation = validate_generated_batches(
        batches=batches_meta,
        source_segments=source_segments,
        source_pcm_by_id=source_pcm_by_id,
        output_dir=output_dir,
        sample_rate=sample_rate,
        channels=channels,
        sample_width=sample_width,
        max_segments=settings["max_segments"],
        max_batch_s=settings["max_batch_seconds"],
    )

    elapsed_s = time.perf_counter() - t0
    batch_manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "source_audio_path": manifest["source_audio_path"],
        "source_sha256": manifest["source_sha256"],
        "source_manifest_path": format_path(manifest_path),
        "source_manifest_sha256": manifest_sha256,
        "sample_rate": sample_rate,
        "channels": channels,
        "sample_width_bytes": sample_width,
        "settings": settings,
        "separator_duration_seconds": round(sep_total_samples / sample_rate, 6),
        "cache_key": cache_key,
        "timestamp_scope_note": (
            "batch_start_sample/batch_end_sample and batch_start_seconds/batch_end_seconds "
            "are TEMPORARY coordinates inside each uploaded batch WAV file only. "
            "source_start_sample/source_end_sample and source_start_seconds/source_end_seconds "
            "preserve the authoritative original source audio timeline from manifest.json."
        ),
        "batch_count": len(batches_meta),
        "total_segments": len(source_segments),
        "oversized_batch_count": oversized_batch_count,
        "processing_time_seconds": round(elapsed_s, 3),
        "validation": validation,
        "batches": batches_meta,
    }

    batch_manifest_path.write_text(
        json.dumps(batch_manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    checklist_path.write_text(
        build_upload_checklist(batch_manifest, output_dir),
        encoding="utf-8",
    )

    print(f"Source: {batch_manifest['source_audio_path']} (sha256={batch_manifest['source_sha256'][:12]}...)")
    print(f"Batches created: {len(batches_meta)} (segments: {len(source_segments)}, oversized: {oversized_batch_count})")
    for b in batches_meta:
        flag = " [OVERSIZED]" if b["oversized_segment"] else ""
        print(
            f"  {b['batch_id']}: {b['segment_count']} seg(s), "
            f"total={b['duration_seconds']:.3f}s (speech={b['speech_duration_seconds']:.3f}s, "
            f"separators={b['separator_count']} x {sep_total_samples / sample_rate:.3f}s), "
            f"file={b['relative_audio_path']}{flag}"
        )
    print(f"Validation valid: {validation['valid']}")
    if validation["errors"]:
        for err in validation["errors"]:
            print(f"  Validation error: {err}", file=sys.stderr)
    print(f"Batch manifest : {batch_manifest_path}")
    print(f"Upload checklist: {checklist_path}")
    print(f"Processing time: {elapsed_s:.3f}s")
    return 0 if validation["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
