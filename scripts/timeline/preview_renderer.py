"""Non-destructive draft preview MP4 renderer with caching & A/V sync preservation.

Covers Steps B11 & B12:
- Renders `edited_timeline` segments sequentially via PyAV (`libswscale` zero-copy
  `yuv420p` + `libx264 veryfast` / optional `h264_nvenc` fallback).
- Decodes audio & video by raw container PTS (`frame.pts * stream.time_base`) so
  legitimate stream start offsets (e.g., `0.073604s`) remain aligned without
  blind shifting.
- Supports mixed resolutions/FPS/portrait, no-audio sources, explicit black+silence
  non-ripple gaps, and audio-only muted segments.
- Deterministic SHA-256 caching + atomic `.tmp.mp4` validation-before-replace.
"""

from __future__ import annotations

import hashlib
import json
import time
import tracemalloc
from fractions import Fraction
from pathlib import Path
from typing import Any

import av
import numpy as np

from . import frac_to_float, to_frac

PREVIEW_IMPL_VERSION = "4.11.1"


def _compute_preview_cache_key(
    edited_timeline: dict[str, Any],
    sources: dict[str, dict[str, Any]],
    target_short_side: int,
    target_fps: int,
    backend: str,
) -> str:
    canonical_segs = [
        (
            {
                "kind": "gap",
                "duration_rational": s["duration_rational"],
                "placeholder": s.get("placeholder"),
            }
            if s["kind"] == "gap"
            else {
                "kind": "media",
                "source_id": s["source_id"],
                "source_in": s["source_in"],
                "source_out": s["source_out"],
                "audio_muted": bool(s.get("audio_muted", False)),
                "audio_gain_db": float(s.get("audio_gain_db", 0.0)),
            }
        )
        for s in edited_timeline["segments"]
    ]
    payload = {
        "impl": PREVIEW_IMPL_VERSION,
        "segments": canonical_segs,
        "hashes": {sid: s["source_sha256"] for sid, s in sorted(sources.items())},
        "target_short_side": int(target_short_side),
        "target_fps": int(target_fps),
        "backend": backend,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _target_dims(orientation: str, short_side: int) -> tuple[int, int]:
    short = max(120, int(short_side))
    long = max(2, int(round(short * 16.0 / 9.0 / 2.0)) * 2)
    short = (short // 2) * 2
    return (short, long) if orientation == "portrait" else (long, short)


def _validate_preview_mp4(path: Path) -> dict[str, Any]:
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError(f"Preview MP4 missing or empty: {path}")
    frames = 0
    has_audio = False
    with av.open(str(path), mode="r") as c:
        if not c.streams.video:
            raise RuntimeError("Preview MP4 missing video stream.")
        vs = c.streams.video[0]
        w, h = int(vs.codec_context.width or 0), int(vs.codec_context.height or 0)
        has_audio = bool(c.streams.audio)
        dur = float(c.duration) / float(av.time_base) if c.duration else 0.0
        for _ in c.decode(video=0):
            frames += 1
    if frames < 1:
        raise RuntimeError("Preview MP4 decoded 0 video frames.")
    return {"decodable": True, "decoded_frames": frames, "width": w, "height": h, "has_audio": has_audio, "container_duration_seconds": round(dur, 4)}


def render_draft_preview(
    edited_timeline: dict[str, Any],
    sources: dict[str, dict[str, Any]],
    output_mp4: Path,
    workspace_root: Path,
    target_short_side: int = 480,
    target_fps: int = 30,
    backend: str = "cpu",
    force: bool = False,
) -> dict[str, Any]:
    """Render edited_timeline into a cached, validated draft preview MP4."""
    sidecar_path = output_mp4.with_suffix(".json")
    cache_key = _compute_preview_cache_key(edited_timeline, sources, target_short_side, target_fps, backend)

    if not force and output_mp4.is_file() and sidecar_path.is_file():
        try:
            sc = json.loads(sidecar_path.read_text(encoding="utf-8"))
            if sc.get("cache_key") == cache_key:
                _validate_preview_mp4(output_mp4)
                sc["cache_hit"] = True
                return sc
        except Exception:
            pass

    target_w, target_h = _target_dims(edited_timeline.get("output_orientation", "landscape"), target_short_side)
    sample_rate = 48000
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = output_mp4.with_suffix(".tmp.mp4")
    if tmp_mp4.exists():
        tmp_mp4.unlink()

    enc_name = "h264_nvenc" if backend == "nvenc" else "libx264"
    enc_opts = (
        {"preset": "p1", "cq": "28", "bf": "0", "g": "15"}
        if backend == "nvenc"
        else {"preset": "veryfast", "crf": "26", "tune": "fastdecode", "bf": "0", "sc_threshold": "0"}
    )

    tracemalloc.start()
    t0 = time.perf_counter()
    v_cursor = 0
    a_samples_written = 0
    black_arr = np.zeros((target_h, target_w, 3), dtype=np.uint8)
    fallback_reason: str | None = None

    def _run_encode(codec_name: str, codec_opts: dict[str, str]) -> tuple[int, int]:
        nonlocal v_cursor, a_samples_written
        v_cursor = 0
        a_samples_written = 0
        last_v_pts_ticks = -1
        video_tb = Fraction(1, 90000)
        edited_v_offset_s = 0.0
        with av.open(str(tmp_mp4), mode="w", options={"movflags": "+faststart"}) as oc:
            ov = oc.add_stream(codec_name, rate=Fraction(target_fps, 1))
            ov.codec_context.width = target_w
            ov.codec_context.height = target_h
            ov.codec_context.pix_fmt = "yuv420p"
            ov.codec_context.time_base = video_tb
            ov.codec_context.gop_size = 15
            ov.codec_context.max_b_frames = 0
            ov.codec_context.options = dict(codec_opts)

            oa = oc.add_stream("aac", rate=sample_rate)
            oa.codec_context.layout = "stereo"
            resampler = av.audio.resampler.AudioResampler(format="fltp", layout="stereo", rate=sample_rate)

            def _emit_silence(num_samples: int) -> None:
                nonlocal a_samples_written
                rem = max(0, num_samples)
                chunk = 1024
                while rem > 0:
                    n = min(chunk, rem)
                    z = np.zeros((2, n), dtype=np.float32)
                    af = av.AudioFrame.from_ndarray(z, format="fltp", layout="stereo")
                    af.sample_rate = sample_rate
                    af.pts = a_samples_written
                    af.time_base = Fraction(1, sample_rate)
                    for p in oa.encode(af):
                        oc.mux(p)
                    a_samples_written += n
                    rem -= n

            for seg in edited_timeline["segments"]:
                if seg["kind"] == "gap":
                    dur_s = float(to_frac(seg["duration_rational"]))
                    n_frames = max(1, int(round(dur_s * target_fps)))
                    for g_i in range(n_frames):
                        vf = av.VideoFrame.from_ndarray(black_arr, format="bgr24").reformat(format="yuv420p")
                        pts_ticks = int(round((edited_v_offset_s + g_i / float(target_fps)) * 90000))
                        if pts_ticks <= last_v_pts_ticks:
                            pts_ticks = last_v_pts_ticks + 1
                        last_v_pts_ticks = pts_ticks
                        vf.pts = pts_ticks
                        vf.time_base = video_tb
                        for p in ov.encode(vf):
                            oc.mux(p)
                        v_cursor += 1
                    edited_v_offset_s += dur_s
                    _emit_silence(int(round(dur_s * sample_rate)))
                    continue

                src = sources[seg["source_id"]]
                src_path = Path(src["source_file_path"])
                if not src_path.is_absolute():
                    src_path = (workspace_root / src_path).resolve()
                si = float(to_frac(seg["source_in"]))
                so = float(to_frac(seg["source_out"]))
                muted = bool(seg.get("audio_muted", False))
                seg_dur_s = max(0.0, so - si)
                target_seg_samples = int(round(seg_dur_s * sample_rate))
                seg_start_audio_samples = a_samples_written

                with av.open(str(src_path), mode="r") as ic:
                    iv = ic.streams.video[0]
                    iv.codec_context.thread_type = "AUTO"
                    v_tb = float(iv.time_base)
                    seek_pts = int(max(0.0, si - 1.0) / v_tb)
                    try:
                        ic.seek(seek_pts, stream=iv, backward=True, any_frame=False)
                    except Exception:
                        pass

                    ia = ic.streams.audio[0] if (ic.streams.audio and not muted) else None
                    demux_streams = [iv] + ([ia] if ia is not None else [])
                    early_stop = so + 0.4
                    v_done = False
                    a_done = ia is None

                    for pkt in ic.demux(*demux_streams):
                        if pkt.dts is None:
                            continue
                        for fr in pkt.decode():
                            if isinstance(fr, av.VideoFrame):
                                if fr.pts is None:
                                    continue
                                pts_s = float(fr.pts * iv.time_base)
                                if pts_s < si:
                                    continue
                                if pts_s >= so:
                                    if pts_s > early_stop:
                                        v_done = True
                                    continue
                                rf = fr.reformat(width=target_w, height=target_h, format="yuv420p")
                                # Preserve true edited presentation timestamp (prevents VFR stretch like 30.11fps -> 30fps!)
                                pts_ticks = int(round((edited_v_offset_s + (pts_s - si)) * 90000))
                                if pts_ticks <= last_v_pts_ticks:
                                    pts_ticks = last_v_pts_ticks + 1
                                last_v_pts_ticks = pts_ticks
                                rf.pts = pts_ticks
                                rf.time_base = video_tb
                                for p in ov.encode(rf):
                                    oc.mux(p)
                                v_cursor += 1
                            elif isinstance(fr, av.AudioFrame) and ia is not None:
                                if fr.pts is None:
                                    continue
                                a_pts = float(fr.pts * ia.time_base)
                                if a_pts < si:
                                    continue
                                if a_pts >= so:
                                    if a_pts > early_stop:
                                        a_done = True
                                    continue
                                # Pad leading silence if audio stream legitimately starts after si (e.g. 0.073604s offset)
                                if a_samples_written == seg_start_audio_samples and (a_pts - si) > 0.01:
                                    _emit_silence(int(round((a_pts - si) * sample_rate)))
                                for r_fr in resampler.resample(fr):
                                    r_fr.pts = a_samples_written
                                    r_fr.time_base = Fraction(1, sample_rate)
                                    for p in oa.encode(r_fr):
                                        oc.mux(p)
                                    a_samples_written += int(r_fr.samples)
                        if v_done and a_done:
                            break

                # Pad any remaining silence (e.g. muted, no-audio, or audio ends 0.06s before video)
                written_here = a_samples_written - seg_start_audio_samples
                if written_here < target_seg_samples:
                    _emit_silence(target_seg_samples - written_here)
                edited_v_offset_s += seg_dur_s

            for p in ov.encode():
                oc.mux(p)
            for p in oa.encode():
                oc.mux(p)
        return v_cursor, a_samples_written

    try:
        _run_encode(enc_name, enc_opts)
        used_backend = enc_name
    except Exception as exc:
        if enc_name == "h264_nvenc":
            fallback_reason = f"h264_nvenc failed ({type(exc).__name__}: {exc}); fell back to libx264"
            if tmp_mp4.exists():
                tmp_mp4.unlink()
            _run_encode("libx264", {"preset": "veryfast", "crf": "28"})
            used_backend = "libx264"
        else:
            tracemalloc.stop()
            raise

    validation = _validate_preview_mp4(tmp_mp4)
    tmp_mp4.replace(output_mp4)
    elapsed_s = time.perf_counter() - t0
    _, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    sidecar = {
        "impl_version": PREVIEW_IMPL_VERSION,
        "cache_key": cache_key,
        "cache_hit": False,
        "output_path": str(output_mp4),
        "backend_used": used_backend,
        "fallback_reason": fallback_reason,
        "target_resolution": f"{target_w}x{target_h}",
        "target_fps": target_fps,
        "expected_duration_seconds": edited_timeline["total_duration_seconds"],
        "video_frames_written": v_cursor,
        "audio_samples_written": a_samples_written,
        "audio_duration_seconds": round(a_samples_written / float(sample_rate), 4),
        "file_size_bytes": output_mp4.stat().st_size,
        "processing_time_seconds": round(elapsed_s, 3),
        "peak_python_traced_memory_mb": round(peak_mem / (1024.0 * 1024.0), 3),
        "validation": validation,
    }
    sidecar_path.write_text(json.dumps(sidecar, indent=2) + "\n", encoding="utf-8")
    return sidecar
