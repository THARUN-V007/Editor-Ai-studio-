"""Source video metadata extraction using PyAV (FFmpeg libraries).

Step 4.8.2:
- Extracts stable clip ID, SHA-256, video/audio stream metadata, codec, colour space,
  rotation/display orientation, frame rates, time bases, stream start times, and
  audio-vs-video start offset.
- Detects constant vs. variable frame rate indicators without assuming
  `frame_index / nominal_fps` is exact.
- Preserves raw stream timestamps and never modifies source media.
"""

from __future__ import annotations

import shutil
import struct
import subprocess
from pathlib import Path
from typing import Any

import av

from . import SCHEMA_VERSION, compute_sha256_file, format_repo_path, format_timestamp, make_source_clip_id


def _extract_rotation_degrees(video_stream: Any) -> int:
    """Extract display rotation metadata in degrees (0, 90, 180, 270) if present."""
    # 1. Check stream metadata tag ('rotate')
    metadata = getattr(video_stream, "metadata", None) or {}
    rotate_tag = metadata.get("rotate")
    if rotate_tag is not None:
        try:
            angle = int(round(float(rotate_tag))) % 360
            if angle in (0, 90, 180, 270):
                return angle
        except (TypeError, ValueError):
            pass

    # 2. Check display matrix side data if exposed by PyAV
    for sd in getattr(video_stream, "side_data", None) or []:
        sd_type = str(getattr(sd, "type", "")).lower()
        if "displaymatrix" in sd_type or "display_matrix" in sd_type:
            raw_bytes = bytes(sd) if hasattr(sd, "__bytes__") else b""
            if len(raw_bytes) >= 36:
                # 3x3 matrix of int32 fixed-point (16.16)
                import math
                a = struct.unpack_from("<i", raw_bytes, 0)[0] / 65536.0
                b = struct.unpack_from("<i", raw_bytes, 4)[0] / 65536.0
                angle = int(round(-math.degrees(math.atan2(b, a)))) % 360
                if angle in (0, 90, 180, 270):
                    return angle
    return 0


def _ratio_to_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _get_optional_ffprobe_version() -> str | None:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        r = subprocess.run([ffprobe, "-version"], capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and r.stdout:
            return r.stdout.splitlines()[0].strip()
    except Exception:
        pass
    return None


def inspect_source_video(video_path: Path) -> dict[str, Any]:
    """Inspect source video metadata cleanly via PyAV without loading frames into RAM."""
    resolved = video_path.resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Input video not found: {resolved}")
    if not resolved.is_file():
        raise ValueError(f"Input path is not a file: {resolved}")

    source_sha256 = compute_sha256_file(resolved)
    source_clip_id = make_source_clip_id(resolved, source_sha256)
    file_size = resolved.stat().st_size

    with av.open(str(resolved), mode="r") as container:
        if not container.streams.video:
            raise ValueError(f"No video stream found in: {resolved}")

        v_stream = container.streams.video[0]
        v_ctx = v_stream.codec_context
        container_dur_s = (
            float(container.duration) / float(av.time_base)
            if container.duration is not None
            else None
        )

        coded_w = int(v_ctx.width or 0)
        coded_h = int(v_ctx.height or 0)
        rotation_deg = _extract_rotation_degrees(v_stream)
        if rotation_deg in (90, 270):
            display_w, display_h = coded_h, coded_w
        else:
            display_w, display_h = coded_w, coded_h

        if display_w > display_h:
            orientation = "landscape"
        elif display_h > display_w:
            orientation = "portrait"
        else:
            orientation = "square"

        v_start_s = (
            float(v_stream.start_time * v_stream.time_base)
            if (v_stream.start_time is not None and v_stream.time_base is not None)
            else 0.0
        )
        v_dur_s = (
            float(v_stream.duration * v_stream.time_base)
            if (v_stream.duration is not None and v_stream.time_base is not None)
            else container_dur_s
        )
        avg_fps = _ratio_to_float(v_stream.average_rate)
        base_fps = _ratio_to_float(v_stream.base_rate)

        fps_diff = (
            abs(avg_fps - base_fps)
            if (avg_fps is not None and base_fps is not None)
            else None
        )
        # Flag VFR indicator if avg_fps differs noticeably from base_fps (>0.01 fps)
        is_vfr_indicator = bool(fps_diff is not None and fps_diff > 0.01)

        video_info: dict[str, Any] = {
            "stream_index": int(v_stream.index),
            "codec": v_ctx.name,
            "profile": getattr(v_ctx, "profile", None),
            "pix_fmt": getattr(v_ctx, "pix_fmt", None),
            "coded_width": coded_w,
            "coded_height": coded_h,
            "rotation_degrees": rotation_deg,
            "display_width": display_w,
            "display_height": display_h,
            "display_orientation": orientation,
            "aspect_ratio": round(display_w / display_h, 4) if display_h > 0 else None,
            "time_base": str(v_stream.time_base),
            "start_time_seconds": round(v_start_s, 9),
            "duration_seconds": round(v_dur_s, 6) if v_dur_s is not None else None,
            "duration_timestamp": format_timestamp(v_dur_s) if v_dur_s is not None else None,
            "frames_header_count": int(v_stream.frames) if v_stream.frames else None,
            "average_fps_rational": str(v_stream.average_rate) if v_stream.average_rate is not None else None,
            "average_fps": round(avg_fps, 6) if avg_fps is not None else None,
            "base_fps_rational": str(v_stream.base_rate) if v_stream.base_rate is not None else None,
            "base_fps": round(base_fps, 6) if base_fps is not None else None,
            "fps_difference": round(fps_diff, 6) if fps_diff is not None else None,
            "is_vfr_indicator": is_vfr_indicator,
            "frame_rate_mode_note": (
                "Variable frame rate indicator (average_fps != base_fps); decoded frame PTS used."
                if is_vfr_indicator
                else "Constant frame rate indicator (nominal matches average); decoded frame PTS still used."
            ),
            "color_space": str(getattr(v_ctx, "colorspace", None)) if getattr(v_ctx, "colorspace", None) is not None else None,
            "color_primaries": str(getattr(v_ctx, "color_primaries", None)) if getattr(v_ctx, "color_primaries", None) is not None else None,
            "color_trc": str(getattr(v_ctx, "color_trc", None)) if getattr(v_ctx, "color_trc", None) is not None else None,
            "color_range": str(getattr(v_ctx, "color_range", None)) if getattr(v_ctx, "color_range", None) is not None else None,
            "stream_metadata": dict(getattr(v_stream, "metadata", None) or {}),
        }

        audio_info: dict[str, Any] | None = None
        av_offset_s: float | None = None
        if container.streams.audio:
            a_stream = container.streams.audio[0]
            a_ctx = a_stream.codec_context
            a_start_s = (
                float(a_stream.start_time * a_stream.time_base)
                if (a_stream.start_time is not None and a_stream.time_base is not None)
                else 0.0
            )
            a_dur_s = (
                float(a_stream.duration * a_stream.time_base)
                if (a_stream.duration is not None and a_stream.time_base is not None)
                else container_dur_s
            )
            av_offset_s = a_start_s - v_start_s
            audio_info = {
                "stream_index": int(a_stream.index),
                "codec": a_ctx.name,
                "sample_rate": int(a_ctx.sample_rate) if a_ctx.sample_rate else None,
                "channels": int(a_ctx.channels) if a_ctx.channels else None,
                "channel_layout": str(getattr(a_ctx, "layout", None).name) if getattr(a_ctx, "layout", None) is not None else None,
                "time_base": str(a_stream.time_base),
                "start_time_seconds": round(a_start_s, 9),
                "duration_seconds": round(a_dur_s, 6) if a_dur_s is not None else None,
                "duration_timestamp": format_timestamp(a_dur_s) if a_dur_s is not None else None,
                "stream_metadata": dict(getattr(a_stream, "metadata", None) or {}),
            }

        return {
            "schema_version": SCHEMA_VERSION,
            "source_clip_id": source_clip_id,
            "source_file_path": format_repo_path(resolved),
            "source_sha256": source_sha256,
            "file_size_bytes": file_size,
            "container_format": container.format.name,
            "container_duration_seconds": round(container_dur_s, 6) if container_dur_s is not None else None,
            "container_duration_timestamp": format_timestamp(container_dur_s) if container_dur_s is not None else None,
            "inspector_backend": f"PyAV {av.__version__}",
            "ffprobe_on_path": _get_optional_ffprobe_version(),
            "video_stream": video_info,
            "audio_stream": audio_info,
            "audio_minus_video_start_seconds": round(av_offset_s, 9) if av_offset_s is not None else None,
            "sync_note": (
                f"Observed audio stream start offset relative to video: {av_offset_s:.6f}s. "
                "Preserved verbatim; do NOT blindly shift existing Phase 4.7 WAV timestamps."
                if av_offset_s is not None and abs(av_offset_s) > 1e-6
                else "No audio/video stream start offset detected."
            ),
            "decoded_pts_stats": None,  # populated after streaming decode pass
        }
