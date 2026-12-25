"""Prepare short targeted local inspection video clips (Phase 4.8.10 optimized).

Optimizations over the initial Phase 4.8.8 implementation:
- Eliminates per-frame 4K BGR24 NumPy/OpenCV round-trips using native C `libswscale`
  (`frame.reformat(width, height, format='yuv420p')`) for 0-degree media.
- Stops demuxing early once video and audio pass `clip_end_s + 0.5s` instead of
  scanning to EOF.
- Supports selectable backends (`auto`, `cpu`, `cpu_ultrafast`, `nvenc`, `nvenc_p1`)
  with graceful fallback from NVENC to CPU if GPU initialization fails.
- Adds deterministic SHA-256 caching and validates cached MP4 + sidecar before reuse.
- Uses atomic temp-file writes so existing valid clips are never overwritten unless
  the replacement passes decodability validation.
- Fixes PyAV 19 deprecation warnings (`stream.codec_context.*`).

Uses PyAV (embedded FFmpeg libraries) only. Never uploads clips to any cloud AI,
never modifies source media, and never blindly shifts unresolved A/V offsets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import tracemalloc
from fractions import Fraction
from pathlib import Path
from typing import Any

import av
import cv2
import numpy as np

# Ensure sibling package imports work when invoked directly.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from visual import SCHEMA_VERSION, format_repo_path, format_timestamp, write_json
from visual.metadata import inspect_source_video

IMPLEMENTATION_VERSION = "4.8.10"
BACKEND_CHOICES = ("auto", "cpu", "cpu_ultrafast", "nvenc", "nvenc_p1")

_BACKEND_SPECS: dict[str, tuple[str, dict[str, str], str]] = {
    "cpu": ("libx264", {"preset": "veryfast", "crf": "28"}, "pyav_libswscale_libx264_veryfast"),
    "cpu_ultrafast": ("libx264", {"preset": "ultrafast", "crf": "28"}, "pyav_libswscale_libx264_ultrafast"),
    "nvenc": ("h264_nvenc", {"preset": "p4", "cq": "28"}, "pyav_libswscale_h264_nvenc_p4"),
    "nvenc_p1": ("h264_nvenc", {"preset": "p1", "cq": "28"}, "pyav_libswscale_h264_nvenc_p1"),
}


def _apply_rotation(bgr: np.ndarray, rotation_degrees: int) -> np.ndarray:
    if rotation_degrees == 90:
        return cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE)
    if rotation_degrees == 180:
        return cv2.rotate(bgr, cv2.ROTATE_180)
    if rotation_degrees == 270:
        return cv2.rotate(bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return bgr


def _compute_proxy_size(display_w: int, display_h: int, max_short_side: int) -> tuple[int, int]:
    short = min(display_w, display_h)
    if short <= max_short_side:
        return max(2, (display_w // 2) * 2), max(2, (display_h // 2) * 2)
    scale = max_short_side / float(short)
    pw = max(2, int(round(display_w * scale / 2.0)) * 2)
    ph = max(2, int(round(display_h * scale / 2.0)) * 2)
    return pw, ph


def compute_cache_key(
    source_sha256: str,
    start_s: float,
    end_s: float,
    context_before_s: float,
    context_after_s: float,
    max_short_side: int,
    requested_backend: str,
) -> str:
    payload = {
        "impl_version": IMPLEMENTATION_VERSION,
        "schema_version": SCHEMA_VERSION,
        "source_sha256": source_sha256,
        "start_s": round(float(start_s), 6),
        "end_s": round(float(end_s), 6),
        "context_before_s": round(float(context_before_s), 6),
        "context_after_s": round(float(context_after_s), 6),
        "max_short_side": int(max_short_side),
        "requested_backend": requested_backend,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate_mp4_output(mp4_path: Path, expected_min_frames: int = 1) -> dict[str, Any]:
    """Quick decodability and stream validation of an extracted inspection MP4."""
    if not mp4_path.is_file() or mp4_path.stat().st_size == 0:
        raise RuntimeError(f"Output MP4 missing or empty: {mp4_path}")
    decoded_v = 0
    first_pts = None
    last_pts = None
    has_audio = False
    w = h = 0
    with av.open(str(mp4_path), mode="r") as c:
        if not c.streams.video:
            raise RuntimeError(f"No video stream in extracted MP4: {mp4_path}")
        vs = c.streams.video[0]
        w = int(vs.codec_context.width or 0)
        h = int(vs.codec_context.height or 0)
        has_audio = bool(c.streams.audio)
        for frame in c.decode(video=0):
            if frame.pts is not None:
                pts_s = float(frame.pts * vs.time_base)
                if first_pts is None:
                    first_pts = pts_s
                last_pts = pts_s
            decoded_v += 1
    if decoded_v < expected_min_frames:
        raise RuntimeError(
            f"Decoded video frame count ({decoded_v}) below expected minimum ({expected_min_frames})."
        )
    return {
        "decodable": True,
        "decoded_video_frames": decoded_v,
        "width": w,
        "height": h,
        "has_audio": has_audio,
        "output_duration_seconds": round(max(0.0, (last_pts - first_pts)), 6) if (first_pts is not None and last_pts is not None) else 0.0,
    }


def _try_load_cache(output_mp4: Path, sidecar_path: Path, expected_cache_key: str) -> dict[str, Any] | None:
    if not (output_mp4.is_file() and sidecar_path.is_file()):
        return None
    try:
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if sidecar.get("cache_key") != expected_cache_key:
        return None
    try:
        _validate_mp4_output(output_mp4, expected_min_frames=1)
    except Exception:
        return None
    sidecar["cache_hit"] = True
    sidecar["sidecar_path"] = str(sidecar_path)
    return sidecar


def _resolve_backend_order(requested: str) -> list[str]:
    if requested == "auto":
        # Measured on raw/phase4_real_test.mp4 (9–14s 4K→480p):
        # cpu (libx264 veryfast + libswscale) was fastest (4.276s vs 4.483s nvenc_p1 / 5.348s nvenc_p4)
        # and produced the smallest proxy file (229 KB vs 492–583 KB).
        return ["cpu"]
    if requested in ("nvenc", "nvenc_p1"):
        return [requested, "cpu"]
    return [requested]


def _extract_with_backend(
    video_path: Path,
    temp_mp4: Path,
    metadata: dict[str, Any],
    clip_start_s: float,
    clip_end_s: float,
    target_w: int,
    target_h: int,
    backend_key: str,
) -> dict[str, Any]:
    encoder_name, enc_opts, backend_label = _BACKEND_SPECS[backend_key]
    v_meta = metadata["video_stream"]
    rotation_deg = int(v_meta["rotation_degrees"])
    nominal_fps = float(v_meta["base_fps"] or v_meta["average_fps"] or 30.0)
    out_fps = (
        Fraction(int(round(nominal_fps)), 1)
        if abs(nominal_fps - round(nominal_fps)) < 0.05
        else Fraction(30, 1)
    )

    first_video_src_pts: float | None = None
    last_video_src_pts: float | None = None
    first_audio_src_pts: float | None = None
    last_audio_src_pts: float | None = None
    written_video_frames = 0
    audio_included = False
    audio_frames_written = 0
    monotonic_pts_ok = True
    prev_v_pts: float | None = None

    with av.open(str(video_path), mode="r") as in_c, av.open(str(temp_mp4), mode="w") as out_c:
        in_v = in_c.streams.video[0]
        in_v.codec_context.thread_type = "AUTO"
        v_tb = float(in_v.time_base)
        v_start_raw = float(in_v.start_time * in_v.time_base) if in_v.start_time is not None else 0.0

        out_v = out_c.add_stream(encoder_name, rate=out_fps)
        out_v.codec_context.width = target_w
        out_v.codec_context.height = target_h
        out_v.codec_context.pix_fmt = "yuv420p"
        out_v.codec_context.options = dict(enc_opts)

        in_a = in_c.streams.audio[0] if in_c.streams.audio else None
        out_a = None
        resampler = None
        if in_a is not None:
            sr = int(in_a.codec_context.sample_rate or 48000)
            out_a = out_c.add_stream("aac", rate=sr)
            out_a.codec_context.layout = "stereo" if (in_a.codec_context.channels or 1) >= 2 else "mono"
            resampler = av.audio.resampler.AudioResampler(
                format="fltp",
                layout=out_a.codec_context.layout.name,
                rate=sr,
            )
            audio_included = True

        # Efficient input seeking: jump to nearest keyframe shortly before clip_start_s.
        seek_target = int(max(0.0, clip_start_s + v_start_raw - 1.0) / v_tb)
        try:
            in_c.seek(seek_target, stream=in_v, backward=True, any_frame=False)
        except Exception:
            pass

        v_done = False
        a_done = in_a is None
        early_stop_s = clip_end_s + 0.5
        demux_streams = [in_v] + ([in_a] if in_a is not None else [])

        for packet in in_c.demux(*demux_streams):
            if packet.dts is None:
                continue
            for frame in packet.decode():
                if isinstance(frame, av.VideoFrame):
                    if frame.pts is None:
                        continue
                    pts_s = max(0.0, float(frame.pts * in_v.time_base) - v_start_raw)
                    if pts_s < clip_start_s:
                        continue
                    if pts_s > clip_end_s:
                        if pts_s > early_stop_s:
                            v_done = True
                        continue
                    if prev_v_pts is not None and pts_s < prev_v_pts - 1e-6:
                        monotonic_pts_ok = False
                    prev_v_pts = pts_s
                    if first_video_src_pts is None:
                        first_video_src_pts = pts_s
                    last_video_src_pts = pts_s

                    if rotation_deg in (90, 180, 270):
                        bgr = _apply_rotation(frame.to_ndarray(format="bgr24"), rotation_deg)
                        if bgr.shape[1] != target_w or bgr.shape[0] != target_h:
                            bgr = cv2.resize(bgr, (target_w, target_h), interpolation=cv2.INTER_AREA)
                        out_frame = av.VideoFrame.from_ndarray(bgr, format="bgr24").reformat(format="yuv420p")
                    else:
                        # Zero-copy native C libswscale path (fast!).
                        out_frame = frame.reformat(width=target_w, height=target_h, format="yuv420p")

                    out_frame.pts = written_video_frames
                    for pkt in out_v.encode(out_frame):
                        out_c.mux(pkt)
                    written_video_frames += 1

                elif isinstance(frame, av.AudioFrame) and in_a is not None and out_a is not None and resampler is not None:
                    if frame.pts is None:
                        continue
                    a_pts_s = float(frame.pts * in_a.time_base) - v_start_raw
                    if a_pts_s < clip_start_s:
                        continue
                    if a_pts_s > clip_end_s:
                        if a_pts_s > early_stop_s:
                            a_done = True
                        continue
                    if first_audio_src_pts is None:
                        first_audio_src_pts = a_pts_s
                    last_audio_src_pts = a_pts_s
                    for r_frame in resampler.resample(frame):
                        for pkt in out_a.encode(r_frame):
                            out_c.mux(pkt)
                        audio_frames_written += 1

            if v_done and a_done:
                break

        # Flush encoders
        for pkt in out_v.encode():
            out_c.mux(pkt)
        if out_a is not None:
            for pkt in out_a.encode():
                out_c.mux(pkt)

    validation = _validate_mp4_output(temp_mp4, expected_min_frames=1)
    return {
        "selected_backend": backend_label,
        "encoder": encoder_name,
        "encoder_options": enc_opts,
        "proxy_video_frames": written_video_frames,
        "audio_included": audio_included and audio_frames_written > 0,
        "audio_frames_written": audio_frames_written,
        "first_video_src_pts": first_video_src_pts,
        "last_video_src_pts": last_video_src_pts,
        "first_audio_src_pts": first_audio_src_pts,
        "last_audio_src_pts": last_audio_src_pts,
        "monotonic_pts_ok": monotonic_pts_ok,
        "validation": validation,
        "out_fps": float(out_fps),
    }


def create_inspection_clip(
    video_path: Path,
    start_s: float,
    end_s: float,
    output_mp4: Path,
    context_before_s: float = 1.0,
    context_after_s: float = 1.0,
    max_short_side: int = 480,
    backend: str = "auto",
    force: bool = False,
) -> dict[str, Any]:
    """Create a lightweight local MP4 inspection clip with caching and fallback."""
    if start_s < 0:
        raise ValueError(f"start_s ({start_s}) must be >= 0.")
    if end_s <= start_s:
        raise ValueError(f"end_s ({end_s}) must be greater than start_s ({start_s}).")
    if max_short_side < 64:
        raise ValueError(f"max_short_side ({max_short_side}) must be >= 64.")
    if backend not in BACKEND_CHOICES:
        raise ValueError(f"Unknown backend '{backend}'. Choices: {BACKEND_CHOICES}")

    metadata = inspect_source_video(video_path)
    v_meta = metadata["video_stream"]
    source_dur = float(v_meta["duration_seconds"] or metadata["container_duration_seconds"] or 0.0)
    if start_s >= source_dur and source_dur > 0:
        raise ValueError(f"start_s ({start_s}) is beyond source duration ({source_dur:.3f}s).")

    sidecar_path = output_mp4.with_suffix(".json")
    cache_key = compute_cache_key(
        source_sha256=metadata["source_sha256"],
        start_s=start_s,
        end_s=end_s,
        context_before_s=context_before_s,
        context_after_s=context_after_s,
        max_short_side=max_short_side,
        requested_backend=backend,
    )

    if not force:
        cached = _try_load_cache(output_mp4, sidecar_path, cache_key)
        if cached is not None:
            return cached

    target_w, target_h = _compute_proxy_size(
        int(v_meta["display_width"]),
        int(v_meta["display_height"]),
        max_short_side=max_short_side,
    )
    clip_start_s = max(0.0, start_s - max(0.0, context_before_s))
    clip_end_s = min(source_dur, end_s + max(0.0, context_after_s)) if source_dur > 0 else (end_s + max(0.0, context_after_s))
    if clip_end_s <= clip_start_s:
        raise ValueError(f"Effective clip interval [{clip_start_s}, {clip_end_s}] is empty.")

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    temp_mp4 = output_mp4.with_suffix(".tmp.mp4")

    tracemalloc.start()
    t0 = time.perf_counter()
    backend_order = _resolve_backend_order(backend)
    fallback_reason: str | None = None
    result: dict[str, Any] | None = None
    last_err: Exception | None = None

    for idx, b_key in enumerate(backend_order):
        try:
            if temp_mp4.exists():
                temp_mp4.unlink()
            result = _extract_with_backend(
                video_path=video_path,
                temp_mp4=temp_mp4,
                metadata=metadata,
                clip_start_s=clip_start_s,
                clip_end_s=clip_end_s,
                target_w=target_w,
                target_h=target_h,
                backend_key=b_key,
            )
            break
        except Exception as exc:
            last_err = exc
            if idx < len(backend_order) - 1:
                fallback_reason = f"{b_key} failed ({type(exc).__name__}: {exc}); fell back to {backend_order[idx + 1]}"
            if temp_mp4.exists():
                temp_mp4.unlink()

    elapsed_s = time.perf_counter() - t0
    _, peak_mem_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    if result is None:
        raise RuntimeError(f"All extraction backends failed: {last_err}")

    # Atomic replace only after temp file passed validation.
    temp_mp4.replace(output_mp4)

    actual_start = result["first_video_src_pts"] if result["first_video_src_pts"] is not None else clip_start_s
    actual_end = result["last_video_src_pts"] if result["last_video_src_pts"] is not None else clip_end_s

    sidecar: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "implementation_version": IMPLEMENTATION_VERSION,
        "cache_key": cache_key,
        "cache_hit": False,
        "source_clip_id": metadata["source_clip_id"],
        "source_file_path": metadata["source_file_path"],
        "source_sha256": metadata["source_sha256"],
        "proxy_file_path": format_repo_path(output_mp4),
        "proxy_resolution": f"{target_w}x{target_h}",
        "proxy_fps": result["out_fps"],
        "proxy_video_frames": result["proxy_video_frames"],
        "audio_included": result["audio_included"],
        "requested_backend": backend,
        "selected_backend": result["selected_backend"],
        "encoder": result["encoder"],
        "encoder_options": result["encoder_options"],
        "fallback_reason": fallback_reason,
        "requested_source_interval": {
            "start_seconds": round(start_s, 6),
            "end_seconds": round(end_s, 6),
            "start_timestamp": format_timestamp(start_s),
            "end_timestamp": format_timestamp(end_s),
        },
        "context_padding": {
            "before_seconds": round(context_before_s, 6),
            "after_seconds": round(context_after_s, 6),
        },
        "actual_source_interval": {
            "start_seconds": round(actual_start, 6),
            "end_seconds": round(actual_end, 6),
            "start_timestamp": format_timestamp(actual_start),
            "end_timestamp": format_timestamp(actual_end),
            "duration_seconds": round(max(0.0, actual_end - actual_start), 6),
        },
        "audio_source_interval": (
            {
                "start_seconds": round(result["first_audio_src_pts"], 6),
                "end_seconds": round(result["last_audio_src_pts"], 6),
            }
            if (result["first_audio_src_pts"] is not None and result["last_audio_src_pts"] is not None)
            else None
        ),
        "time_mapping": {
            "formula": "source_seconds ≈ actual_source_start_seconds + proxy_seconds",
            "actual_source_start_seconds": round(actual_start, 6),
            "audio_minus_video_start_seconds": metadata.get("audio_minus_video_start_seconds"),
            "sync_note": "Observed source audio stream start offset is preserved verbatim, NOT shifted.",
        },
        "validation": {
            **result["validation"],
            "monotonic_pts_ok": result["monotonic_pts_ok"],
            "orientation": v_meta["display_orientation"],
        },
        "file_size_bytes": output_mp4.stat().st_size,
        "processing_time_seconds": round(elapsed_s, 3),
        "peak_python_traced_memory_mb": round(peak_mem_bytes / (1024.0 * 1024.0), 3),
        "local_only": True,
    }
    write_json(sidecar_path, sidecar)
    sidecar["sidecar_path"] = str(sidecar_path)
    return sidecar


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract a short local proxy inspection MP4 with caching, GPU/CPU selection, and source timestamp mapping."
    )
    parser.add_argument("--input", type=Path, required=True, help="Source video path.")
    parser.add_argument("--start", type=float, required=True, help="Requested source start time (seconds).")
    parser.add_argument("--end", type=float, required=True, help="Requested source end time (seconds).")
    parser.add_argument("--output", type=Path, required=True, help="Output proxy MP4 path.")
    parser.add_argument("--context-before", type=float, default=1.0, help="Context before start (seconds, default: 1.0).")
    parser.add_argument("--context-after", type=float, default=1.0, help="Context after end (seconds, default: 1.0).")
    parser.add_argument("--max-height", type=int, default=480, help="Max short-side proxy resolution (e.g., 480, 720, 1080; default: 480).")
    parser.add_argument(
        "--backend",
        choices=BACKEND_CHOICES,
        default="auto",
        help="Encoding backend selection (default: auto).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore cached clip and re-extract.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        res = create_inspection_clip(
            video_path=args.input.resolve(),
            start_s=args.start,
            end_s=args.end,
            output_mp4=args.output.resolve(),
            context_before_s=args.context_before,
            context_after_s=args.context_after,
            max_short_side=args.max_height,
            backend=args.backend,
            force=args.force,
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if res.get("cache_hit"):
        print(
            f"Cache hit: reusing {res['proxy_file_path']} "
            f"({res['proxy_resolution']}, backend={res['selected_backend']}, {res['file_size_bytes']} bytes)"
        )
    else:
        fb = f" | fallback: {res['fallback_reason']}" if res.get("fallback_reason") else ""
        print(
            f"Inspection clip created: {res['proxy_file_path']} "
            f"({res['proxy_resolution']}, {res['proxy_video_frames']} frames, "
            f"audio={res['audio_included']}, backend={res['selected_backend']}, "
            f"{res['file_size_bytes']} bytes, {res['processing_time_seconds']:.3f}s, "
            f"mem={res['peak_python_traced_memory_mb']:.2f} MB){fb}"
        )
    print(
        f"Source interval: {res['actual_source_interval']['start_timestamp']} --> "
        f"{res['actual_source_interval']['end_timestamp']} "
        f"(decodable={res['validation']['decodable']}, monotonic_pts={res['validation']['monotonic_pts_ok']})"
    )
    print(f"Mapping sidecar: {res['sidecar_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
