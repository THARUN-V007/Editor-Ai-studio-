"""Primary CLI entry point for Phase 4.8 local visual intelligence.

Usage:
    python scripts/analyze_video.py --input raw/phase4_real_test.mp4 --genre narrative
    python scripts/analyze_video.py --input raw/phase4_real_test.mp4 --genre narrative \
        --transcript cache/transcripts/gemini/phase4_real_test/source_transcript.json \
        --validation-state cache/segments/phase4_real_test/gemini_batches/validation_state.json

Outputs are stored under cache/analysis/<stem>/visual/ (or --output-dir).
Uses deterministic caching to avoid regenerating unchanged analysis.
No cloud API calls, no package/model downloads, no creative cut execution.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import tracemalloc
from dataclasses import asdict
from pathlib import Path
from typing import Any

# Ensure local sibling package `visual` resolves cleanly.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from visual import SCHEMA_VERSION, compute_sha256_file
from visual.analysis import (
    GENRE_PROFILES,
    analyze_video_stream,
    extract_highres_keyframe,
    get_genre_profile,
)
from visual.association import (
    build_speech_visual_association,
    load_speech_segments_with_effective_status,
)
from visual.metadata import inspect_source_video
from visual.outputs import write_visual_outputs

REPO_ROOT = Path(__file__).resolve().parent.parent


def configure_console_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def compute_cache_key(
    source_sha256: str,
    settings: dict[str, Any],
    transcript_sha256: str | None,
    validation_state_sha256: str | None,
) -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "source_sha256": source_sha256,
        "settings": settings,
        "transcript_sha256": transcript_sha256,
        "validation_state_sha256": validation_state_sha256,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def try_load_cached_manifest(output_dir: Path, expected_cache_key: str) -> dict[str, Any] | None:
    manifest_path = output_dir / "visual_manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        cached = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if cached.get("cache_key") != expected_cache_key:
        return None
    # Confirm key artifacts exist on disk.
    for key in ("scenes", "motion_quality", "keyframes", "inspection_candidates"):
        rel = cached.get("artifacts", {}).get(key)
        if not rel or not (output_dir / rel).is_file():
            return None
    for sheet_rel in cached.get("artifacts", {}).get("contact_sheets", []):
        if not (output_dir / sheet_rel).is_file():
            return None
    return cached


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run local Phase 4.8 visual intelligence analysis (metadata, scenes, motion, quality, adaptive keyframes, contact sheets)."
    )
    parser.add_argument("--input", type=Path, required=True, help="Path to source video file.")
    parser.add_argument(
        "--genre",
        choices=sorted(GENRE_PROFILES.keys()),
        default="narrative",
        help="Genre analysis profile (default: narrative).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory (default: cache/analysis/<video_stem>/visual).",
    )
    parser.add_argument(
        "--transcript",
        type=Path,
        default=None,
        help="Optional Phase 4.7 source_transcript.json for speech-visual association.",
    )
    parser.add_argument(
        "--validation-state",
        type=Path,
        default=None,
        help="Optional Phase 4.7 validation_state.json providing effective human review status.",
    )
    parser.add_argument(
        "--target-height",
        type=int,
        default=480,
        help="Lightweight keyframe short-side resolution (default: 480).",
    )
    parser.add_argument(
        "--sheet-size",
        type=int,
        default=16,
        help="Maximum frames per adaptive contact sheet (default: 16).",
    )
    parser.add_argument(
        "--max-gap-s",
        type=float,
        default=None,
        help="Optional override for maximum retained keyframe gap in seconds.",
    )
    parser.add_argument(
        "--sample-step-s",
        type=float,
        default=0.2,
        help="Minimum interval between analyzed frames in seconds (default: 0.2).",
    )
    parser.add_argument(
        "--extract-highres-ts",
        type=float,
        default=None,
        help="Optional single timestamp (seconds) to extract a full-resolution frame on demand.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore cached analysis and regenerate outputs.",
    )
    return parser.parse_args()


def main() -> int:
    configure_console_utf8()
    args = parse_args()

    video_path = args.input.resolve()
    if not video_path.exists():
        print(f"Error: Input video not found: {video_path}", file=sys.stderr)
        return 1

    output_dir = (
        args.output_dir.resolve()
        if args.output_dir is not None
        else (REPO_ROOT / "cache" / "analysis" / video_path.stem / "visual").resolve()
    )
    profile = get_genre_profile(args.genre)

    # On-demand high-res single frame extraction shortcut
    if args.extract_highres_ts is not None:
        try:
            meta = inspect_source_video(video_path)
            out_path = output_dir / "highres" / f"hr_{args.extract_highres_ts:.3f}s.jpg"
            res = extract_highres_keyframe(
                video_path=video_path,
                timestamp_s=args.extract_highres_ts,
                output_path=out_path,
                rotation_degrees=int(meta["video_stream"]["rotation_degrees"]),
            )
            print(f"High-res frame saved: {res['output_path']} ({res['width']}x{res['height']}, PTS={res['actual_timestamp']})")
            return 0
        except Exception as exc:
            print(f"Error extracting high-res frame: {exc}", file=sys.stderr)
            return 1

    try:
        metadata = inspect_source_video(video_path)
    except Exception as exc:
        print(f"Error inspecting source video {video_path}: {exc}", file=sys.stderr)
        return 1

    transcript_sha = compute_sha256_file(args.transcript.resolve()) if (args.transcript and args.transcript.is_file()) else None
    val_state_sha = compute_sha256_file(args.validation_state.resolve()) if (args.validation_state and args.validation_state.is_file()) else None

    settings = {
        "genre": profile.name,
        "profile": asdict(profile),
        "target_short_side": int(args.target_height),
        "sheet_size": int(args.sheet_size),
        "analysis_sample_step_s": float(args.sample_step_s),
        "max_gap_override_s": float(args.max_gap_s) if args.max_gap_s is not None else None,
    }
    cache_key = compute_cache_key(
        source_sha256=metadata["source_sha256"],
        settings=settings,
        transcript_sha256=transcript_sha,
        validation_state_sha256=val_state_sha,
    )

    if not args.force:
        cached = try_load_cached_manifest(output_dir, cache_key)
        if cached is not None:
            s = cached["summary"]
            print(f"Cache hit: reusing visual analysis at {output_dir / 'visual_manifest.json'}")
            print(
                f"Clip: {cached['source_clip_id']} | genre={profile.name} | "
                f"scenes={s['scene_count']} | keyframes={s['keyframe_count']} | "
                f"sheets={s['contact_sheet_count']} | inspection_candidates={s['inspection_candidate_count']}"
            )
            return 0

    transcript_meta = None
    speech_segments = None
    if args.transcript is not None:
        try:
            transcript_meta, speech_segments = load_speech_segments_with_effective_status(
                transcript_path=args.transcript.resolve(),
                validation_state_path=args.validation_state.resolve() if args.validation_state else None,
            )
        except Exception as exc:
            print(f"Error loading transcript {args.transcript}: {exc}", file=sys.stderr)
            return 1

    tracemalloc.start()
    t0 = time.perf_counter()
    try:
        analysis_result = analyze_video_stream(
            video_path=video_path,
            metadata=metadata,
            profile=profile,
            target_short_side=int(args.target_height),
            speech_segments=speech_segments,
            analysis_sample_step_s=float(args.sample_step_s),
            max_gap_override_s=args.max_gap_s,
        )
    except Exception as exc:
        tracemalloc.stop()
        print(f"Error analyzing video {video_path}: {exc}", file=sys.stderr)
        return 1

    speech_association = None
    if transcript_meta is not None and speech_segments is not None:
        speech_association = build_speech_visual_association(
            metadata=metadata,
            analysis_result=analysis_result,
            transcript_meta=transcript_meta,
            speech_segments=speech_segments,
        )

    elapsed_s = time.perf_counter() - t0
    _, peak_mem_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    processing_stats = {
        "processing_time_seconds": round(elapsed_s, 3),
        "peak_python_traced_memory_mb": round(peak_mem_bytes / (1024.0 * 1024.0), 3),
        "decoded_frame_count": analysis_result["decoded_pts_stats"]["decoded_frame_count"],
        "analyzed_frame_count": analysis_result["decoded_pts_stats"]["analyzed_frame_count"],
        "dedup_stats": analysis_result["dedup_stats"],
    }

    manifest = write_visual_outputs(
        output_dir=output_dir,
        metadata=metadata,
        analysis_result=analysis_result,
        settings=settings,
        cache_key=cache_key,
        sheet_size=int(args.sheet_size),
        speech_association=speech_association,
        processing_stats=processing_stats,
    )

    s = manifest["summary"]
    st = manifest["processing_stats"]
    v = manifest["source_metadata"]["video_stream"]
    print(f"Clip: {manifest['source_clip_id']} ({v['display_width']}x{v['display_height']} {v['display_orientation']}, dur={v['duration_seconds']}s, vfr={v['is_vfr_indicator']})")
    print(f"Genre: {profile.name} | Scenes: {s['scene_count']} (boundaries: {s['scene_boundary_count']})")
    cv = analysis_result.get("coverage_validation", {})
    print(f"Keyframes: {s['keyframe_count']} (filtered redundant: {analysis_result['dedup_stats']['filtered_redundant']}, recovered coverage: {analysis_result['dedup_stats'].get('coverage_recovered', 0)}) | Contact sheets: {s['contact_sheet_count']}")
    print(f"Coverage: max_gap={cv.get('max_total_gap_seconds')}s (limit={cv.get('max_allowed_gap_seconds')}s, lead={cv.get('lead_gap_seconds')}s, trail={cv.get('trail_gap_seconds')}s, within_limit={cv.get('within_limit')})")
    print(f"Motion intervals: {s['motion_interval_count']} | Reaction/gesture candidates: {s['reaction_candidate_count']} | Quality findings: {s['quality_finding_count']}")
    print(f"Inspection candidates: {s['inspection_candidate_count']} | Speech association: {s['speech_association_present']}")
    print(f"Time: {st['processing_time_seconds']:.2f}s | Peak Python mem: {st['peak_python_traced_memory_mb']:.2f} MB | Storage: {st['output_storage_mb']:.3f} MB")
    print(f"Manifest: {output_dir / 'visual_manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
