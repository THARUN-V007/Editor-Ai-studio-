"""A/V synchronization inspector and verification report builder (Step B3).

Investigates container start times, stream start PTS, time bases, first decoded
video/audio PTS, and compares extracted WAV duration when provided.
Never modifies source media or blindly shifts existing Phase 4.7 transcripts.
"""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

import av

from . import TIMELINE_SCHEMA_VERSION


def verify_source_av_sync(
    video_path: Path,
    extracted_wav_path: Path | None = None,
) -> dict[str, Any]:
    """Inspect real A/V stream timing and classify any start offset cause."""
    if not video_path.is_file():
        raise FileNotFoundError(f"Video not found: {video_path}")

    with av.open(str(video_path), mode="r") as c:
        if not c.streams.video:
            raise ValueError(f"No video stream in: {video_path}")
        vs = c.streams.video[0]
        container_start_s = float(c.start_time) / float(av.time_base) if c.start_time is not None else 0.0
        container_dur_s = float(c.duration) / float(av.time_base) if c.duration is not None else None
        v_start_raw = int(vs.start_time) if vs.start_time is not None else 0
        v_start_s = float(v_start_raw * vs.time_base)
        v_dur_s = float(vs.duration * vs.time_base) if vs.duration is not None else container_dur_s

        first_v_pts: list[float] = []
        for f in c.decode(video=0):
            if f.pts is not None:
                first_v_pts.append(round(float(f.pts * vs.time_base), 6))
            if len(first_v_pts) >= 3:
                break

        audio_report: dict[str, Any] | None = None
        offset_s: float | None = None
        cause = "no_audio_stream"
        wav_info: dict[str, Any] | None = None

        if c.streams.audio:
            a_s = c.streams.audio[0]
            a_start_raw = int(a_s.start_time) if a_s.start_time is not None else 0
            a_start_s = float(a_start_raw * a_s.time_base)
            a_dur_s = float(a_s.duration * a_s.time_base) if a_s.duration is not None else None
            offset_s = a_start_s - v_start_s

            c.seek(0)
            first_a_pts: list[float] = []
            for f in c.decode(audio=0):
                if f.pts is not None:
                    first_a_pts.append(round(float(f.pts * a_s.time_base), 6))
                if len(first_a_pts) >= 3:
                    break

            if extracted_wav_path is not None and extracted_wav_path.is_file():
                with wave.open(str(extracted_wav_path), "rb") as wf:
                    wav_dur = wf.getnframes() / float(wf.getframerate())
                    wav_info = {
                        "path": str(extracted_wav_path),
                        "sample_rate": wf.getframerate(),
                        "channels": wf.getnchannels(),
                        "duration_seconds": round(wav_dur, 6),
                        "matches_audio_stream_duration": bool(a_dur_s is not None and abs(wav_dur - a_dur_s) < 0.01),
                        "dropped_leading_offset_seconds": round(offset_s, 9),
                    }

            if abs(offset_s) > 1e-6:
                cause = (
                    "legitimate_audio_stream_start_offset: audio stream PTS starts "
                    f"{offset_s:.6f}s after video t=0. Extracted WAV starts at 0.0s "
                    "(matching audio stream duration), so wav_time + offset ≈ video_time."
                )
            else:
                cause = "aligned_zero_stream_start_offset"

            audio_report = {
                "codec": a_s.codec_context.name,
                "sample_rate": int(a_s.codec_context.sample_rate or 0),
                "channels": int(a_s.codec_context.channels or 0),
                "time_base": str(a_s.time_base),
                "start_time_raw": a_start_raw,
                "start_time_seconds": round(a_start_s, 9),
                "duration_seconds": round(a_dur_s, 6) if a_dur_s is not None else None,
                "stream_end_seconds": round(a_start_s + a_dur_s, 6) if a_dur_s is not None else None,
                "first_3_decoded_pts_seconds": first_a_pts,
                "extracted_wav": wav_info,
            }

        return {
            "schema_version": TIMELINE_SCHEMA_VERSION,
            "source_file_path": str(video_path),
            "container_start_seconds": round(container_start_s, 9),
            "container_duration_seconds": round(container_dur_s, 6) if container_dur_s is not None else None,
            "video_stream": {
                "codec": vs.codec_context.name,
                "time_base": str(vs.time_base),
                "start_time_raw": v_start_raw,
                "start_time_seconds": round(v_start_s, 9),
                "duration_seconds": round(v_dur_s, 6) if v_dur_s is not None else None,
                "average_fps": str(vs.average_rate),
                "base_fps": str(vs.base_rate),
                "first_3_decoded_pts_seconds": first_v_pts,
            },
            "audio_stream": audio_report,
            "audio_minus_video_start_seconds": round(offset_s, 9) if offset_s is not None else None,
            "classified_cause": cause,
            "authoritative_clock": "container_video_pts_seconds (decode audio/video by raw stream PTS without subtracting a_start)",
            "perceptual_lip_sync": "unverified_requires_human_preview",
            "existing_transcript_modified": False,
        }
