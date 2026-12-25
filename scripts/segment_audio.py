"""Local speech segmentation using Faster Whisper's Silero VAD.

Reads mono 16 kHz 16-bit PCM WAV audio, detects speech regions using
`faster_whisper.vad.get_speech_timestamps` and `VadOptions`, saves individual
non-overlapping WAV segments with exact source sample boundaries, and writes
`manifest.json` with validation results, cache metadata, and a batching plan
for future Gemini Web uploads.

No Whisper transcription models are loaded, no packages are installed, and no
network/API calls are made. Original source files are never modified.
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
from faster_whisper.vad import VadOptions, get_speech_timestamps

SCHEMA_VERSION = "1.0.0"
EXPECTED_SAMPLE_RATE = 16000
EXPECTED_CHANNELS = 1
EXPECTED_SAMPLE_WIDTH_BYTES = 2  # 16-bit signed PCM

DEFAULT_THRESHOLD = 0.5
DEFAULT_MIN_SPEECH_MS = 150
DEFAULT_MIN_SILENCE_MS = 350
DEFAULT_SPEECH_PAD_MS = 120
DEFAULT_MAX_SPEECH_S = 8.0
DEFAULT_BATCH_TARGET_S = 120.0

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SEGMENTS_ROOT = REPO_ROOT / "cache" / "segments"


def configure_console_utf8() -> None:
    """Ensure stdout/stderr handle UTF-8 cleanly on Windows."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def format_timestamp(seconds: float) -> str:
    """Format seconds as HH:MM:SS.mmm."""
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"


def compute_sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Compute SHA-256 hex digest of a file without modifying it."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def compute_cache_key(source_sha256: str, settings: dict[str, Any]) -> str:
    """Compute deterministic cache key from source hash, settings, and schema."""
    payload = {
        "schema_version": SCHEMA_VERSION,
        "source_sha256": source_sha256,
        "settings": settings,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def read_mono_16k_pcm_wav(wav_path: Path) -> tuple[np.ndarray, bytes, dict[str, int]]:
    """Read and strictly validate a mono 16 kHz 16-bit PCM WAV file.

    Returns:
        (audio_float32, raw_pcm_bytes, audio_info)
    """
    if not wav_path.exists():
        raise FileNotFoundError(f"Source audio file not found: {wav_path}")
    if not wav_path.is_file():
        raise ValueError(f"Source audio path is not a file: {wav_path}")

    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sample_width = wf.getsampwidth()
        sample_rate = wf.getframerate()
        comp_type = wf.getcomptype()
        total_samples = wf.getnframes()

        if comp_type != "NONE":
            raise ValueError(
                f"Unsupported WAV compression '{comp_type}'. Expected uncompressed PCM ('NONE')."
            )
        if channels != EXPECTED_CHANNELS:
            raise ValueError(
                f"Expected mono ({EXPECTED_CHANNELS} channel) WAV, got {channels} channels."
            )
        if sample_rate != EXPECTED_SAMPLE_RATE:
            raise ValueError(
                f"Expected {EXPECTED_SAMPLE_RATE} Hz WAV, got {sample_rate} Hz."
            )
        if sample_width != EXPECTED_SAMPLE_WIDTH_BYTES:
            raise ValueError(
                f"Expected 16-bit PCM ({EXPECTED_SAMPLE_WIDTH_BYTES} bytes/sample), "
                f"got {sample_width} bytes/sample."
            )

        raw_pcm = wf.readframes(total_samples)

    expected_bytes = total_samples * EXPECTED_CHANNELS * EXPECTED_SAMPLE_WIDTH_BYTES
    if len(raw_pcm) != expected_bytes:
        raise ValueError(
            f"WAV frame byte count mismatch: expected {expected_bytes} bytes, got {len(raw_pcm)}."
        )

    if total_samples == 0:
        audio_float32 = np.empty(0, dtype=np.float32)
    else:
        pcm_int16 = np.frombuffer(raw_pcm, dtype="<i2")
        audio_float32 = pcm_int16.astype(np.float32) / 32768.0

    info = {
        "channels": channels,
        "sample_width_bytes": sample_width,
        "sample_rate": sample_rate,
        "total_samples": total_samples,
    }
    return audio_float32, raw_pcm, info


def write_pcm_wav_slice(
    out_path: Path,
    raw_pcm: bytes,
    start_sample: int,
    end_sample: int,
    sample_rate: int = EXPECTED_SAMPLE_RATE,
) -> int:
    """Write an exact sample-accurate slice of mono 16-bit PCM WAV bytes."""
    byte_start = start_sample * EXPECTED_SAMPLE_WIDTH_BYTES
    byte_end = end_sample * EXPECTED_SAMPLE_WIDTH_BYTES
    slice_bytes = raw_pcm[byte_start:byte_end]

    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(EXPECTED_CHANNELS)
        wf.setsampwidth(EXPECTED_SAMPLE_WIDTH_BYTES)
        wf.setframerate(sample_rate)
        wf.writeframes(slice_bytes)

    return out_path.stat().st_size


def detect_speech_regions(
    audio: np.ndarray,
    sample_rate: int,
    threshold: float,
    min_speech_duration_ms: int,
    min_silence_duration_ms: int,
    speech_pad_ms: int,
    max_speech_duration_s: float,
) -> list[dict[str, Any]]:
    """Detect speech regions using Silero VAD, preferring natural pause splits.

    First detects natural speech regions separated by `min_silence_duration_ms`
    (with `max_speech_duration_s=inf`). Any natural region exceeding
    `max_speech_duration_s` is subdivided using `get_speech_timestamps` with
    `max_speech_duration_s` enabled so internal pauses (>= ~98 ms) are used
    before any forced split. Forced splits (zero internal gap) are explicitly
    flagged.
    """
    total_samples = int(audio.shape[0])
    if total_samples == 0:
        return []

    # Check if audio is completely silent (all zero or negligible amplitude).
    peak_amp = float(np.max(np.abs(audio)))
    if peak_amp < 1e-6:
        return []

    natural_options = VadOptions(
        threshold=threshold,
        min_speech_duration_ms=min_speech_duration_ms,
        min_silence_duration_ms=min_silence_duration_ms,
        speech_pad_ms=speech_pad_ms,
        max_speech_duration_s=float("inf"),
    )
    natural_regions = get_speech_timestamps(
        audio,
        vad_options=natural_options,
        sampling_rate=sample_rate,
    )
    if not natural_regions:
        return []

    max_speech_samples = (
        int(round(max_speech_duration_s * sample_rate))
        if np.isfinite(max_speech_duration_s)
        else total_samples
    )
    pad_samples = int(round(sample_rate * speech_pad_ms / 1000.0))

    final_regions: list[dict[str, Any]] = []
    for region in natural_regions:
        orig_start = max(0, int(region["start"]))
        orig_end = min(total_samples, int(region["end"]))
        if orig_end <= orig_start:
            continue

        if (orig_end - orig_start) <= max_speech_samples:
            final_regions.append(
                {
                    "start_sample": orig_start,
                    "end_sample": orig_end,
                    "forced_split_start": False,
                    "forced_split_end": False,
                    "forced_split": False,
                    "split_reason": "natural_silence",
                }
            )
            continue

        # Region exceeds target max duration: subdivide using VadOptions.
        # Pass speech_pad_ms=0 so we can accurately inspect whether consecutive
        # sub-chunks have a real internal pause (>0 gap) or a forced cut (0 gap).
        sub_audio = audio[orig_start:orig_end]
        effective_max_s = max(0.5, max_speech_duration_s)
        split_options = VadOptions(
            threshold=threshold,
            min_speech_duration_ms=min_speech_duration_ms,
            min_silence_duration_ms=min_silence_duration_ms,
            speech_pad_ms=0,
            max_speech_duration_s=effective_max_s,
        )
        sub_regions = get_speech_timestamps(
            sub_audio,
            vad_options=split_options,
            sampling_rate=sample_rate,
        )

        # Fallback safeguard: if VAD returned nothing or a single oversized
        # region, split evenly/at max_speech_samples and flag as forced.
        if not sub_regions:
            cur = orig_start
            while cur < orig_end:
                nxt = min(orig_end, cur + max_speech_samples)
                is_first = cur == orig_start
                is_last = nxt == orig_end
                final_regions.append(
                    {
                        "start_sample": cur,
                        "end_sample": nxt,
                        "forced_split_start": not is_first,
                        "forced_split_end": not is_last,
                        "forced_split": (not is_first) or (not is_last),
                        "split_reason": "forced_max_duration",
                    }
                )
                cur = nxt
            continue

        # Normalize sub-region coordinates into original source sample indices.
        abs_subs: list[dict[str, int]] = []
        for sub in sub_regions:
            s = max(orig_start, min(orig_end, orig_start + int(sub["start"])))
            e = max(orig_start, min(orig_end, orig_start + int(sub["end"])))
            if e > s:
                abs_subs.append({"start": s, "end": e})

        if not abs_subs:
            continue

        # Check gaps before applying padding inside [orig_start, orig_end].
        sub_forced_after: list[bool] = []
        sub_split_reason: list[str] = []
        for idx, sub in enumerate(abs_subs):
            if idx == len(abs_subs) - 1:
                sub_forced_after.append(False)
                sub_split_reason.append("internal_pause" if len(abs_subs) > 1 else "natural_silence")
            else:
                gap = abs_subs[idx + 1]["start"] - sub["end"]
                if gap <= 0:
                    sub_forced_after.append(True)
                    sub_split_reason.append("forced_max_duration")
                else:
                    sub_forced_after.append(False)
                    sub_split_reason.append("internal_pause")

        # Apply padding symmetrically inside [orig_start, orig_end] without overlap.
        padded_subs: list[list[int]] = [[sub["start"], sub["end"]] for sub in abs_subs]
        for idx in range(len(padded_subs)):
            if idx == 0:
                padded_subs[idx][0] = max(orig_start, padded_subs[idx][0] - pad_samples)
            if idx == len(padded_subs) - 1:
                padded_subs[idx][1] = min(orig_end, padded_subs[idx][1] + pad_samples)
            else:
                gap = padded_subs[idx + 1][0] - padded_subs[idx][1]
                if gap <= 0:
                    # Forced contiguous split: leave exact boundary untouched.
                    continue
                if gap < 2 * pad_samples:
                    half = gap // 2
                    padded_subs[idx][1] += half
                    padded_subs[idx + 1][0] -= half
                else:
                    padded_subs[idx][1] += pad_samples
                    padded_subs[idx + 1][0] -= pad_samples

        for idx, (s, e) in enumerate(padded_subs):
            forced_start = idx > 0 and sub_forced_after[idx - 1]
            forced_end = sub_forced_after[idx]
            final_regions.append(
                {
                    "start_sample": int(s),
                    "end_sample": int(e),
                    "forced_split_start": forced_start,
                    "forced_split_end": forced_end,
                    "forced_split": forced_start or forced_end,
                    "split_reason": (
                        "forced_max_duration"
                        if (forced_start or forced_end)
                        else sub_split_reason[idx]
                    ),
                }
            )

    if len(final_regions) == 1 and final_regions[0]["split_reason"] == "natural_silence":
        final_regions[0]["split_reason"] = "single_region"

    return final_regions


def build_batching_plan(
    segments: list[dict[str, Any]],
    batch_target_seconds: float,
) -> dict[str, Any]:
    """Group consecutive speech segment IDs into Gemini Web upload batches.

    This plan is metadata only: no merged batch WAV files are rendered during
    Phase 4.7.3. It keeps future Gemini Web uploads manageable for long footage.
    """
    batches: list[dict[str, Any]] = []
    current_ids: list[str] = []
    current_speech_s = 0.0
    batch_start_sample: int | None = None
    batch_end_sample: int | None = None

    for seg in segments:
        seg_dur = float(seg["duration_seconds"])
        if current_ids and (current_speech_s + seg_dur) > batch_target_seconds:
            batches.append(
                {
                    "batch_id": f"batch_{len(batches) + 1:03d}",
                    "segment_ids": current_ids,
                    "segment_count": len(current_ids),
                    "start_sample": batch_start_sample,
                    "end_sample": batch_end_sample,
                    "source_span_seconds": round(
                        (batch_end_sample - batch_start_sample) / EXPECTED_SAMPLE_RATE, 6
                    )
                    if (batch_start_sample is not None and batch_end_sample is not None)
                    else 0.0,
                    "total_speech_seconds": round(current_speech_s, 6),
                }
            )
            current_ids = []
            current_speech_s = 0.0
            batch_start_sample = None
            batch_end_sample = None

        if batch_start_sample is None:
            batch_start_sample = int(seg["start_sample"])
        batch_end_sample = int(seg["end_sample"])
        current_ids.append(seg["segment_id"])
        current_speech_s += seg_dur

    if current_ids and batch_start_sample is not None and batch_end_sample is not None:
        batches.append(
            {
                "batch_id": f"batch_{len(batches) + 1:03d}",
                "segment_ids": current_ids,
                "segment_count": len(current_ids),
                "start_sample": batch_start_sample,
                "end_sample": batch_end_sample,
                "source_span_seconds": round(
                    (batch_end_sample - batch_start_sample) / EXPECTED_SAMPLE_RATE, 6
                ),
                "total_speech_seconds": round(current_speech_s, 6),
            }
        )

    return {
        "batch_target_seconds": batch_target_seconds,
        "batch_count": len(batches),
        "batches": batches,
    }


def validate_segments(
    segments: list[dict[str, Any]],
    total_samples: int,
    sample_rate: int,
    output_dir: Path,
) -> dict[str, Any]:
    """Validate ordering, duration, non-overlap, source bounds, IDs, and files."""
    errors: list[str] = []
    seen_ids: set[str] = set()
    prev_end_sample: int | None = None
    prev_start_sample: int | None = None

    for seg in segments:
        sid = seg.get("segment_id", "<missing>")
        start = seg.get("start_sample")
        end = seg.get("end_sample")
        sample_count = seg.get("sample_count")
        rel_path = seg.get("relative_path")

        if sid in seen_ids:
            errors.append(f"Duplicate segment_id: {sid}")
        seen_ids.add(sid)

        if not isinstance(start, int) or not isinstance(end, int):
            errors.append(f"{sid}: start_sample and end_sample must be integers.")
            continue

        if start < 0 or end > total_samples:
            errors.append(
                f"{sid}: out of source bounds [{start}, {end}) vs [0, {total_samples})."
            )
        if end <= start:
            errors.append(f"{sid}: non-positive duration ({start} >= {end}).")
        if sample_count != (end - start):
            errors.append(
                f"{sid}: sample_count mismatch ({sample_count} != {end - start})."
            )
        if prev_start_sample is not None and start < prev_start_sample:
            errors.append(
                f"{sid}: segments out of order (start {start} < previous start {prev_start_sample})."
            )
        if prev_end_sample is not None and start < prev_end_sample:
            errors.append(
                f"{sid}: overlap detected (start {start} < previous end {prev_end_sample})."
            )

        expected_duration = (end - start) / sample_rate
        if abs(float(seg.get("duration_seconds", -1.0)) - expected_duration) > 1e-5:
            errors.append(f"{sid}: duration_seconds mismatch with sample bounds.")

        if rel_path:
            seg_file = output_dir / rel_path
            if not seg_file.is_file():
                errors.append(f"{sid}: missing segment WAV file: {seg_file}")
            else:
                with wave.open(str(seg_file), "rb") as wf:
                    if wf.getnframes() != (end - start):
                        errors.append(
                            f"{sid}: WAV frame count {wf.getnframes()} != expected {end - start}."
                        )
                    if wf.getframerate() != sample_rate or wf.getnchannels() != EXPECTED_CHANNELS:
                        errors.append(f"{sid}: unexpected WAV format in {seg_file}.")

        prev_start_sample = start
        prev_end_sample = end

    return {
        "valid": len(errors) == 0,
        "checks": {
            "unique_ids": not any("Duplicate" in e for e in errors),
            "source_bounds": not any("out of source bounds" in e for e in errors),
            "positive_duration": not any("non-positive duration" in e for e in errors),
            "ordering": not any("out of order" in e for e in errors),
            "non_overlap": not any("overlap detected" in e for e in errors),
            "files_and_frames": not any("WAV" in e or "missing segment" in e for e in errors),
        },
        "errors": errors,
    }


def try_load_cached_manifest(
    manifest_path: Path,
    expected_cache_key: str,
    output_dir: Path,
) -> dict[str, Any] | None:
    """Return cached manifest if cache key matches and all segment files exist."""
    if not manifest_path.is_file():
        return None
    try:
        cached = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return None

    if cached.get("cache_key") != expected_cache_key:
        return None
    if not cached.get("validation", {}).get("valid", False):
        return None

    for seg in cached.get("segments", []):
        rel_path = seg.get("relative_path")
        if not rel_path or not (output_dir / rel_path).is_file():
            return None

    return cached


def format_source_path(wav_path: Path) -> str:
    """Format source path relative to repo root when inside it, else absolute."""
    try:
        return wav_path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return wav_path.resolve().as_posix()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Segment mono 16 kHz PCM WAV audio locally using Faster Whisper's "
            "Silero VAD without loading any Whisper transcription model."
        )
    )
    parser.add_argument(
        "audio_path",
        type=Path,
        help="Path to input mono 16 kHz 16-bit PCM WAV file.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help=(
            "Output directory for segments and manifest.json "
            "(default: cache/segments/<audio_stem>/)."
        ),
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD,
        help=f"Silero VAD speech probability threshold (default: {DEFAULT_THRESHOLD}).",
    )
    parser.add_argument(
        "--min-speech-ms",
        type=int,
        default=DEFAULT_MIN_SPEECH_MS,
        help=f"Minimum speech duration in ms (default: {DEFAULT_MIN_SPEECH_MS}).",
    )
    parser.add_argument(
        "--min-silence-ms",
        type=int,
        default=DEFAULT_MIN_SILENCE_MS,
        help=f"Minimum silence duration to split speech in ms (default: {DEFAULT_MIN_SILENCE_MS}).",
    )
    parser.add_argument(
        "--speech-pad-ms",
        type=int,
        default=DEFAULT_SPEECH_PAD_MS,
        help=f"Padding added to each side of a speech segment in ms (default: {DEFAULT_SPEECH_PAD_MS}).",
    )
    parser.add_argument(
        "--max-speech-s",
        type=float,
        default=DEFAULT_MAX_SPEECH_S,
        help=(
            "Target maximum speech segment duration in seconds "
            f"(default: {DEFAULT_MAX_SPEECH_S}). Splits prefer internal pauses; "
            "forced cuts are flagged."
        ),
    )
    parser.add_argument(
        "--batch-target-s",
        type=float,
        default=DEFAULT_BATCH_TARGET_S,
        help=(
            "Target cumulative speech duration in seconds per batch in manifest.json "
            f"for future Gemini Web uploads (default: {DEFAULT_BATCH_TARGET_S})."
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore cached manifest and regenerate segments.",
    )
    return parser.parse_args()


def main() -> int:
    configure_console_utf8()
    args = parse_args()

    if not (0.0 < args.threshold < 1.0):
        print(f"Error: --threshold must be between 0 and 1 (got {args.threshold}).", file=sys.stderr)
        return 1
    if args.min_speech_ms < 0:
        print(f"Error: --min-speech-ms must be >= 0 (got {args.min_speech_ms}).", file=sys.stderr)
        return 1
    if args.min_silence_ms < 0:
        print(f"Error: --min-silence-ms must be >= 0 (got {args.min_silence_ms}).", file=sys.stderr)
        return 1
    if args.speech_pad_ms < 0:
        print(f"Error: --speech-pad-ms must be >= 0 (got {args.speech_pad_ms}).", file=sys.stderr)
        return 1
    if args.max_speech_s <= 0:
        print(f"Error: --max-speech-s must be > 0 (got {args.max_speech_s}).", file=sys.stderr)
        return 1
    if args.batch_target_s <= 0:
        print(f"Error: --batch-target-s must be > 0 (got {args.batch_target_s}).", file=sys.stderr)
        return 1

    audio_path = args.audio_path.resolve()
    if not audio_path.exists():
        print(f"Error: Input audio file not found: {audio_path}", file=sys.stderr)
        return 1

    output_dir = (
        args.output_dir.resolve()
        if args.output_dir is not None
        else (DEFAULT_SEGMENTS_ROOT / audio_path.stem).resolve()
    )
    manifest_path = output_dir / "manifest.json"
    segments_dir = output_dir / "segments"

    settings = {
        "vad_backend": "faster_whisper.vad.SileroVAD",
        "threshold": float(args.threshold),
        "min_speech_duration_ms": int(args.min_speech_ms),
        "min_silence_duration_ms": int(args.min_silence_ms),
        "speech_pad_ms": int(args.speech_pad_ms),
        "max_speech_duration_s": float(args.max_speech_s),
        "batch_target_seconds": float(args.batch_target_s),
    }

    source_sha256 = compute_sha256_file(audio_path)
    cache_key = compute_cache_key(source_sha256, settings)

    if not args.force:
        cached = try_load_cached_manifest(manifest_path, cache_key, output_dir)
        if cached is not None:
            print(f"Cache hit: reusing existing manifest at {manifest_path}")
            print(f"Source: {cached['source_audio_path']} (sha256={source_sha256[:12]}...)")
            print(
                f"Segments: {cached['segment_count']} "
                f"(forced splits: {cached['forced_split_count']}, "
                f"silent/empty: {cached['is_silent_or_empty']}, "
                f"valid: {cached['validation']['valid']})"
            )
            return 0

    t0 = time.perf_counter()
    try:
        audio_float32, raw_pcm, audio_info = read_mono_16k_pcm_wav(audio_path)
    except Exception as exc:
        print(f"Error: Failed to read WAV {audio_path}: {exc}", file=sys.stderr)
        return 1

    sample_rate = audio_info["sample_rate"]
    total_samples = audio_info["total_samples"]
    duration_seconds = total_samples / sample_rate

    regions = detect_speech_regions(
        audio=audio_float32,
        sample_rate=sample_rate,
        threshold=settings["threshold"],
        min_speech_duration_ms=settings["min_speech_duration_ms"],
        min_silence_duration_ms=settings["min_silence_duration_ms"],
        speech_pad_ms=settings["speech_pad_ms"],
        max_speech_duration_s=settings["max_speech_duration_s"],
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    # Remove stale segment WAVs only inside our managed segments/ subdirectory.
    if segments_dir.is_dir():
        for old_wav in segments_dir.glob("seg_*.wav"):
            old_wav.unlink()
    segments_dir.mkdir(parents=True, exist_ok=True)

    segments_meta: list[dict[str, Any]] = []
    prev_end_sample = 0
    total_speech_samples = 0
    forced_split_count = 0

    for idx, region in enumerate(regions, start=1):
        start_sample = int(region["start_sample"])
        end_sample = int(region["end_sample"])
        sample_count = end_sample - start_sample
        start_s = start_sample / sample_rate
        end_s = end_sample / sample_rate
        dur_s = sample_count / sample_rate
        gap_before_s = (start_sample - prev_end_sample) / sample_rate

        segment_id = f"seg_{idx:04d}"
        rel_path = f"segments/{segment_id}.wav"
        seg_path = output_dir / rel_path
        file_size = write_pcm_wav_slice(
            out_path=seg_path,
            raw_pcm=raw_pcm,
            start_sample=start_sample,
            end_sample=end_sample,
            sample_rate=sample_rate,
        )

        is_forced = bool(region["forced_split"])
        if is_forced:
            forced_split_count += 1

        segments_meta.append(
            {
                "segment_id": segment_id,
                "start_sample": start_sample,
                "end_sample": end_sample,
                "sample_count": sample_count,
                "start_seconds": round(start_s, 6),
                "end_seconds": round(end_s, 6),
                "duration_seconds": round(dur_s, 6),
                "start_timestamp": format_timestamp(start_s),
                "end_timestamp": format_timestamp(end_s),
                "silence_gap_before_seconds": round(gap_before_s, 6),
                "boundary_type": "vad_estimated_with_padding",
                "forced_split": is_forced,
                "forced_split_start": bool(region["forced_split_start"]),
                "forced_split_end": bool(region["forced_split_end"]),
                "split_reason": region["split_reason"],
                "relative_path": rel_path,
                "file_size_bytes": file_size,
            }
        )

        total_speech_samples += sample_count
        prev_end_sample = end_sample

    validation = validate_segments(
        segments=segments_meta,
        total_samples=total_samples,
        sample_rate=sample_rate,
        output_dir=output_dir,
    )
    batching_plan = build_batching_plan(
        segments=segments_meta,
        batch_target_seconds=settings["batch_target_seconds"],
    )

    is_silent_or_empty = len(segments_meta) == 0
    silence_message: str | None = None
    if total_samples == 0:
        silence_message = "Input audio is empty (0 samples). No speech segments created."
    elif is_silent_or_empty:
        silence_message = (
            "No speech detected (input appears silent or below VAD threshold). "
            "No speech segments created."
        )

    elapsed_s = time.perf_counter() - t0
    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "source_audio_path": format_source_path(audio_path),
        "source_sha256": source_sha256,
        "cache_key": cache_key,
        "sample_rate": sample_rate,
        "channels": audio_info["channels"],
        "sample_width_bytes": audio_info["sample_width_bytes"],
        "total_samples": total_samples,
        "duration_seconds": round(duration_seconds, 6),
        "duration_timestamp": format_timestamp(duration_seconds),
        "settings": settings,
        "boundary_precision_note": (
            "start_sample and end_sample are exact PCM sample indices for each saved WAV slice "
            "relative to the original source audio. However, where speech starts and ends is "
            "estimated by Silero VAD (512-sample / 32 ms window) with configured padding; "
            "these are NOT exact word timestamps."
        ),
        "is_silent_or_empty": is_silent_or_empty,
        "status_message": silence_message,
        "segment_count": len(segments_meta),
        "forced_split_count": forced_split_count,
        "total_speech_samples": total_speech_samples,
        "total_speech_duration_seconds": round(total_speech_samples / sample_rate, 6),
        "total_silence_gap_seconds": round(
            (total_samples - total_speech_samples) / sample_rate, 6
        ),
        "processing_time_seconds": round(elapsed_s, 3),
        "validation": validation,
        "batching_plan": batching_plan,
        "segments": segments_meta,
    }

    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print(f"Source: {manifest['source_audio_path']} (sha256={source_sha256[:12]}...)")
    print(
        f"Audio: {sample_rate} Hz, mono, 16-bit PCM, "
        f"{total_samples} samples ({duration_seconds:.3f}s)"
    )
    if silence_message:
        print(f"Notice: {silence_message}")
    print(
        f"Segments created: {len(segments_meta)} "
        f"(forced splits: {forced_split_count}, "
        f"batches planned: {batching_plan['batch_count']})"
    )
    for seg in segments_meta:
        flag = " [FORCED SPLIT]" if seg["forced_split"] else ""
        print(
            f"  {seg['segment_id']}: samples [{seg['start_sample']}, {seg['end_sample']}) "
            f"({seg['start_timestamp']} --> {seg['end_timestamp']}, "
            f"{seg['duration_seconds']:.3f}s, reason={seg['split_reason']}){flag}"
        )
    print(f"Validation valid: {validation['valid']}")
    if validation["errors"]:
        for err in validation["errors"]:
            print(f"  Validation error: {err}", file=sys.stderr)
    print(f"Manifest: {manifest_path}")
    print(f"Processing time: {elapsed_s:.3f}s")

    return 0 if validation["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
