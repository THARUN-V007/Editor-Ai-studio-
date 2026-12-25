"""Optimized Hybrid PyAV (native C libswscale) + Remotion visual compositor (Phase 5A).

Major upgrades over Phase 5.0:
- Uses native C-level `libswscale` (`frame.reformat`) for 4K downscaling instead of PIL resize.
- Removes mandatory Navy/Coral/Draft labels from portrait compositions (uses clean
  blurred/darkened source-matched backdrop for centered landscape, or full-screen
  face-focused 9:16 crop directly from original 4K footage).
- Supports instant `punch_in`/`punch_out` AND smooth eased `smooth_push_in`/`smooth_pull_out`
  with configurable `(anchor_x, anchor_y)`.
- Supports real lawful image overlays/cutaways while preserving original narration.
- Supports optional `backend="nvenc"` (RTX 4050) with automatic CPU `libx264` fallback.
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
from PIL import Image, ImageFilter

from .composition import compute_composition_layout, compute_crop_rect, compute_zoom_at_time
from .remotion_runner import render_remotion_template_png_seq

COMPOSITOR_VERSION = "5.2.0"


def _fit_cover_rgb(src_rgb: np.ndarray, target_w: int, target_h: int) -> np.ndarray:
    """Aspect-ratio-preserving center-crop + resize (cover mode) to fill target_w x target_h."""
    sh, sw = src_rgb.shape[:2]
    if sw == target_w and sh == target_h:
        return src_rgb.copy()
    scale = max(target_w / float(max(1, sw)), target_h / float(max(1, sh)))
    cw = max(1, min(sw, int(round(target_w / scale))))
    ch = max(1, min(sh, int(round(target_h / scale))))
    x0 = (sw - cw) // 2
    y0 = (sh - ch) // 2
    return _crop_and_resize_np(src_rgb, x0, y0, cw, ch, target_w, target_h)


def _load_video_asset_clip(path: Path, target_w: int, target_h: int, max_duration_s: float, target_fps: int) -> list[np.ndarray]:
    """Decode bounded RGB frames for a moving-video cutaway/overlay (asset audio muted)."""
    frames: list[np.ndarray] = []
    max_frames = max(1, min(600, int(round(max_duration_s * target_fps)) + 2))
    with av.open(str(path), mode="r") as vc:
        vs = next((s for s in vc.streams if s.type == "video"), None)
        if vs is None:
            return frames
        last_t = -1.0
        step = 1.0 / float(max(1, target_fps))
        for f in vc.decode(video=0):
            ft = float(f.pts * f.time_base) if (f.pts is not None and f.time_base is not None) else (len(frames) * step)
            if last_t >= 0.0 and (ft - last_t) < (step * 0.75):
                continue
            last_t = ft
            rgb = f.reformat(format="rgb24").to_ndarray()
            frames.append(_fit_cover_rgb(rgb, target_w, target_h))
            if len(frames) >= max_frames:
                break
    return frames


def _alpha_composite_rgba_onto_rgb(base_rgb: np.ndarray, overlay_rgba: np.ndarray, x: int = 0, y: int = 0) -> np.ndarray:
    if not base_rgb.flags.writeable:
        base_rgb = base_rgb.copy()
    bh, bw, _ = base_rgb.shape
    oh, ow, _ = overlay_rgba.shape
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(bw, x + ow), min(bh, y + oh)
    if x1 <= x0 or y1 <= y0:
        return base_rgb
    ox0, oy0 = x0 - x, y0 - y
    ov = overlay_rgba[oy0 : oy0 + (y1 - y0), ox0 : ox0 + (x1 - x0)]
    alpha = ov[:, :, 3:4].astype(np.float32) / 255.0
    dst = base_rgb[y0:y1, x0:x1].astype(np.float32)
    src = ov[:, :, :3].astype(np.float32)
    base_rgb[y0:y1, x0:x1] = np.clip(src * alpha + dst * (1.0 - alpha), 0, 255).astype(np.uint8)
    return base_rgb


def _build_clean_blurred_backdrop(src_rgb: np.ndarray, out_w: int, out_h: int) -> np.ndarray:
    """Subtle blurred & darkened source-matched background — zero corporate labels/borders."""
    pil = Image.fromarray(src_rgb).resize((out_w, out_h), Image.Resampling.BILINEAR)
    blurred = pil.filter(ImageFilter.GaussianBlur(radius=22))
    arr = np.asarray(blurred, dtype=np.float32) * 0.42
    return np.clip(arr, 0, 255).astype(np.uint8)


def _crop_and_resize_np(src_rgb: np.ndarray, x0: int, y0: int, cw: int, ch: int, out_w: int, out_h: int) -> np.ndarray:
    crop = src_rgb[y0 : y0 + ch, x0 : x0 + cw]
    if crop.shape[1] == out_w and crop.shape[0] == out_h:
        return crop.copy()
    return np.asarray(Image.fromarray(crop).resize((out_w, out_h), Image.Resampling.BILINEAR), dtype=np.uint8)


def _load_overlay_frames(seq_paths: list[str], target_w: int, target_h: int) -> list[np.ndarray]:
    loaded = []
    for p in seq_paths:
        with Image.open(p) as im:
            rgba = im.convert("RGBA")
            if rgba.size != (target_w, target_h):
                rgba = rgba.resize((target_w, target_h), Image.Resampling.LANCZOS)
            loaded.append(np.asarray(rgba, dtype=np.uint8))
    return loaded


def _validate_output_mp4(path: Path) -> dict[str, Any]:
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError(f"Composite MP4 missing or empty: {path}")
    frames = 0
    with av.open(str(path), mode="r") as c:
        vs = c.streams.video[0]
        w, h = int(vs.codec_context.width or 0), int(vs.codec_context.height or 0)
        has_audio = bool(c.streams.audio)
        dur = float(c.duration) / float(av.time_base) if c.duration else 0.0
        for _ in c.decode(video=0):
            frames += 1
    if frames < 1:
        raise RuntimeError("Composite MP4 decoded 0 frames.")
    return {
        "decodable": True,
        "decoded_frames": frames,
        "width": w,
        "height": h,
        "has_audio": has_audio,
        "container_duration_seconds": round(dur, 4),
    }


def render_visual_composite_v2(
    *,
    workspace_root: Path,
    source_mp4: Path,
    edited_timeline: dict[str, Any],
    visual_plan: dict[str, Any],
    output_mp4: Path,
    out_w: int = 480,
    out_h: int = 854,
    target_fps: int = 30,
    composition_mode: str = "face_focused_portrait",
    backend: str = "cpu",
    use_remotion: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """Fast native-libswscale compositor supporting smooth zoom, face-focused crop & overlays."""
    sidecar = output_mp4.with_suffix(".json")
    cache_payload = {
        "version": COMPOSITOR_VERSION,
        "source_name": source_mp4.name,
        "source_size": source_mp4.stat().st_size,
        "base_revision_id": visual_plan.get("base_revision_id"),
        "visual_plan_id": visual_plan.get("visual_plan_id"),
        "operations": visual_plan.get("operations", []),
        "out_w": out_w,
        "out_h": out_h,
        "target_fps": target_fps,
        "composition_mode": composition_mode,
        "backend": backend,
        "use_remotion": use_remotion,
    }
    cache_key = hashlib.sha256(json.dumps(cache_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    if not force and output_mp4.is_file() and sidecar.is_file():
        try:
            sc = json.loads(sidecar.read_text(encoding="utf-8"))
            if sc.get("cache_key") == cache_key:
                _validate_output_mp4(output_mp4)
                sc["cache_hit"] = True
                return sc
        except Exception:
            pass

    zoom_ops = [
        op for op in visual_plan.get("operations", [])
        if op.get("operation_type") in ("punch_in", "punch_out", "smooth_push_in", "smooth_pull_out")
    ]
    image_ops = [
        op for op in visual_plan.get("operations", [])
        if op.get("operation_type") in ("image_overlay", "fullscreen_cutaway") and op.get("local_asset_path")
    ]
    loaded_images: list[dict[str, Any]] = []
    for iop in image_ops:
        ap = (workspace_root / str(iop["local_asset_path"])).resolve()
        if ap.is_file():
            with Image.open(ap) as im:
                if iop["operation_type"] == "fullscreen_cutaway":
                    arr = np.asarray(im.convert("RGB").resize((out_w, out_h), Image.Resampling.BILINEAR), dtype=np.uint8)
                else:
                    ow = int(iop.get("overlay_w", int(out_w * 0.72)))
                    oh = int(iop.get("overlay_h", int(ow * im.height / max(1, im.width))))
                    arr = np.asarray(im.convert("RGBA").resize((ow, oh), Image.Resampling.LANCZOS), dtype=np.uint8)
                loaded_images.append({
                    "type": iop["operation_type"],
                    "start_s": float(iop["edited_start_seconds"]),
                    "end_s": float(iop["edited_end_seconds"]),
                    "arr": arr,
                })

    loaded_videos: list[dict[str, Any]] = []
    for vop in visual_plan.get("operations", []):
        vtype = vop.get("operation_type")
        if vtype in ("video_cutaway", "video_overlay", "pip_overlay") and vop.get("local_asset_path"):
            ap = (workspace_root / str(vop["local_asset_path"])).resolve()
            if ap.is_file():
                s0 = float(vop["edited_start_seconds"])
                s1 = float(vop["edited_end_seconds"])
                dur = max(0.2, s1 - s0)
                if vtype == "video_cutaway":
                    tw, th = out_w, out_h
                elif vtype == "pip_overlay":
                    tw = max(120, int(out_w * 0.36) // 2 * 2)
                    th = max(90, int(tw * 9 / 16) // 2 * 2)
                else:
                    tw = max(120, int(out_w * 0.42) // 2 * 2)
                    th = max(90, int(tw * 0.75) // 2 * 2)
                vframes = _load_video_asset_clip(ap, tw, th, dur, target_fps)
                if vframes:
                    loaded_videos.append({
                        "type": vtype,
                        "start_s": s0,
                        "end_s": s1,
                        "position": str(vop.get("position") or "top_left"),
                        "frames": vframes,
                        "w": tw,
                        "h": th,
                    })

    overlay_tracks: list[dict[str, Any]] = []
    remotion_stats: list[dict[str, Any]] = []
    for op in visual_plan.get("operations", []):
        if op.get("template_id") and use_remotion:
            ow = out_w
            oh = max(160, int(out_h * 0.28)) if out_h > out_w else out_h
            rmeta = render_remotion_template_png_seq(
                workspace_root,
                str(op["template_id"]),
                dict(op.get("template_props") or {}),
                concurrency=2,
            )
            remotion_stats.append({
                "proposal_id": op["proposal_id"],
                "template_id": op["template_id"],
                "cache_hit": rmeta["cache_hit"],
                "frame_count": rmeta["frame_count"],
                "render_time_s": rmeta.get("render_time_seconds", 0.0),
            })
            overlay_tracks.append({
                "proposal_id": op["proposal_id"],
                "start_s": float(op["edited_start_seconds"]),
                "end_s": float(op["edited_end_seconds"]),
                "position": str(op.get("position") or "bottom"),
                "frames": _load_overlay_frames(rmeta["frames"], ow, oh),
                "w": ow,
                "h": oh,
            })

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = output_mp4.with_suffix(".tmp.mp4")
    if tmp_mp4.exists():
        tmp_mp4.unlink()

    tracemalloc.start()
    t0 = time.perf_counter()
    sample_rate = 48000
    video_tb = Fraction(1, 90000)
    fallback_reason: str | None = None
    used_backend = "libx264"

    def _encode_pass(codec_name: str, codec_opts: dict[str, str]) -> tuple[int, int, dict[str, Any] | None]:
        frames_written = 0
        audio_samples = 0
        layout_info: dict[str, Any] | None = None
        cached_blur_bg: np.ndarray | None = None

        with av.open(str(tmp_mp4), mode="w", options={"movflags": "+faststart"}) as oc:
            ov = oc.add_stream(codec_name, rate=Fraction(target_fps, 1))
            ov.codec_context.width = out_w
            ov.codec_context.height = out_h
            ov.codec_context.pix_fmt = "yuv420p"
            ov.codec_context.time_base = video_tb
            ov.codec_context.gop_size = 15
            ov.codec_context.max_b_frames = 0
            ov.codec_context.options = dict(codec_opts)
            oa = oc.add_stream("aac", rate=sample_rate)
            oa.codec_context.layout = "stereo"
            resampler = av.audio.resampler.AudioResampler(format="fltp", layout="stereo", rate=sample_rate)

            edited_v_offset_s = 0.0
            last_v_pts = -1
            for seg in edited_timeline["segments"]:
                if seg["kind"] != "media":
                    continue
                s_in = float(seg["source_in_seconds"])
                s_out = float(seg["source_out_seconds"])
                seg_dur = s_out - s_in

                with av.open(str(source_mp4), mode="r") as ic:
                    vs = ic.streams.video[0]
                    aus = ic.streams.audio[0] if ic.streams.audio else None
                    src_w, src_h = int(vs.codec_context.width), int(vs.codec_context.height)
                    is_portrait_crop = (out_h > out_w and src_w > src_h and composition_mode in ("face_focused_portrait", "subject_crop_portrait"))
                    is_centered_in_portrait = (out_h > out_w and src_w > src_h and not is_portrait_crop)
                    eff_mode = "subject_crop_portrait" if is_portrait_crop else ("centered_only" if is_centered_in_portrait else "auto")
                    layout_info = compute_composition_layout(src_w, src_h, out_w, out_h, mode=eff_mode)
                    vr = layout_info["primary_video_rect"]

                    # Precompute fast native C libswscale target size
                    fast_w = min(src_w, out_w * 2) if zoom_ops else vr["w"]
                    fast_h = int(round(src_h * fast_w / float(src_w) / 2.0)) * 2 if zoom_ops else vr["h"]
                    if is_portrait_crop and not zoom_ops:
                        # Scale so height matches out_h, crop width in C/NumPy cleanly
                        fast_h = out_h
                        fast_w = max(out_w, int(round(src_w * out_h / float(src_h) / 2.0)) * 2)

                    ic.seek(int(max(0.0, s_in - 1.5) * av.time_base), backward=True, any_frame=False)
                    streams = [vs] + ([aus] if aus else [])
                    for pkt in ic.demux(streams):
                        if pkt.pts is not None:
                            if float(pkt.pts * pkt.stream.time_base) > s_out + 0.6:
                                break
                        for f in pkt.decode():
                            if f.pts is None:
                                continue
                            f_s = float(f.pts * f.time_base)
                            if f_s < s_in or f_s >= s_out:
                                continue
                            if pkt.stream.type == "video":
                                ed_t = edited_v_offset_s + (f_s - s_in)

                                # Native C libswscale downscale (MUCH faster than 4K PIL resize!)
                                rf = f.reformat(width=fast_w, height=fast_h, format="rgb24")
                                base_arr = rf.to_ndarray()

                                # Determine active zoom / framing anchor (uses plan default anchor outside zoom ops)
                                zoom = 1.0
                                ax = float(visual_plan.get("default_anchor_x", 0.5))
                                ay = float(visual_plan.get("default_anchor_y", 0.38))
                                for zo in zoom_ops:
                                    if float(zo["edited_start_seconds"]) <= ed_t < float(zo["edited_end_seconds"]):
                                        zoom, ax, ay = compute_zoom_at_time(zo, ed_t)
                                        break

                                if is_portrait_crop:
                                    x0, y0, cw, ch = compute_crop_rect(fast_w, fast_h, out_w, out_h, zoom=zoom, anchor_x=ax, anchor_y=ay)
                                    canvas = _crop_and_resize_np(base_arr, x0, y0, cw, ch, out_w, out_h)
                                elif is_centered_in_portrait:
                                    if cached_blur_bg is None:
                                        cached_blur_bg = _build_clean_blurred_backdrop(base_arr, out_w, out_h)
                                    canvas = cached_blur_bg.copy()
                                    if zoom > 1.001:
                                        x0, y0, cw, ch = compute_crop_rect(fast_w, fast_h, vr["w"], vr["h"], zoom=zoom, anchor_x=ax, anchor_y=ay)
                                        fg = _crop_and_resize_np(base_arr, x0, y0, cw, ch, vr["w"], vr["h"])
                                    else:
                                        fg = base_arr if (fast_w == vr["w"] and fast_h == vr["h"]) else _crop_and_resize_np(base_arr, 0, 0, fast_w, fast_h, vr["w"], vr["h"])
                                    canvas[vr["y"] : vr["y"] + vr["h"], vr["x"] : vr["x"] + vr["w"]] = fg
                                else:
                                    if zoom > 1.001:
                                        x0, y0, cw, ch = compute_crop_rect(fast_w, fast_h, out_w, out_h, zoom=zoom, anchor_x=ax, anchor_y=ay)
                                        canvas = _crop_and_resize_np(base_arr, x0, y0, cw, ch, out_w, out_h)
                                    else:
                                        canvas = base_arr if (fast_w == out_w and fast_h == out_h) else _crop_and_resize_np(base_arr, 0, 0, fast_w, fast_h, out_w, out_h)

                                # Lawful image overlays / full-screen cutaways
                                for io in loaded_images:
                                    if io["start_s"] <= ed_t < io["end_s"]:
                                        if io["type"] == "fullscreen_cutaway":
                                            canvas = io["arr"].copy()
                                        else:
                                            oh, ow = io["arr"].shape[:2]
                                            canvas = _alpha_composite_rgba_onto_rgb(canvas, io["arr"], (out_w - ow) // 2, int(out_h * 0.08))

                                # Lawful moving-video cutaways / overlays / PiP (asset audio muted, narration preserved)
                                for vo in loaded_videos:
                                    if vo["start_s"] <= ed_t < vo["end_s"]:
                                        vidx = int((ed_t - vo["start_s"]) * target_fps) % len(vo["frames"])
                                        vf_rgb = vo["frames"][vidx]
                                        if vo["type"] == "video_cutaway":
                                            canvas = vf_rgb.copy()
                                        else:
                                            vw, vh = vo["w"], vo["h"]
                                            pos = vo["position"]
                                            px = 14 if "left" in pos else (out_w - vw - 14 if "right" in pos else (out_w - vw) // 2)
                                            py = 18 if "top" in pos else (out_h - vh - 24 if "bottom" in pos else int(out_h * 0.12))
                                            px = max(0, min(out_w - vw, px))
                                            py = max(0, min(out_h - vh, py))
                                            canvas[py : py + vh, px : px + vw] = vf_rgb

                                # Remotion motion graphic overlays
                                for ovt in overlay_tracks:
                                    if ovt["start_s"] <= ed_t < ovt["end_s"]:
                                        ridx = max(0, min(len(ovt["frames"]) - 1, int((ed_t - ovt["start_s"]) * target_fps)))
                                        ov_x = (out_w - ovt["w"]) // 2
                                        ov_y = (out_h - ovt["h"] - 24) if ovt["position"] == "bottom" else (24 if ovt["position"] == "top" else (out_h - ovt["h"]) // 2)
                                        canvas = _alpha_composite_rgba_onto_rgb(canvas, ovt["frames"][ridx], ov_x, ov_y)

                                vf = av.VideoFrame.from_ndarray(canvas, format="rgb24").reformat(format="yuv420p")
                                pts_ticks = max(last_v_pts + 1, int(round(ed_t * 90000)))
                                last_v_pts = pts_ticks
                                vf.pts = pts_ticks
                                vf.time_base = video_tb
                                for ep in ov.encode(vf):
                                    oc.mux(ep)
                                frames_written += 1
                            elif pkt.stream.type == "audio" and aus is not None:
                                for rf in resampler.resample(f):
                                    rf.pts = audio_samples
                                    rf.time_base = Fraction(1, sample_rate)
                                    audio_samples += rf.samples
                                    for ep in oa.encode(rf):
                                        oc.mux(ep)
                edited_v_offset_s += seg_dur

            for ep in ov.encode():
                oc.mux(ep)
            for ep in oa.encode():
                oc.mux(ep)
        return frames_written, audio_samples, layout_info

    cpu_opts = {"preset": "veryfast", "crf": "26", "tune": "fastdecode", "bf": "0", "sc_threshold": "0"}
    if backend == "nvenc":
        try:
            used_backend = "h264_nvenc"
            frames_written, audio_samples, layout_info = _encode_pass(
                "h264_nvenc", {"preset": "p1", "cq": "28", "bf": "0", "g": "15"}
            )
        except Exception as exc:
            fallback_reason = f"NVENC failed ({type(exc).__name__}: {exc}); fell back to libx264 CPU."
            used_backend = "libx264"
            if tmp_mp4.exists():
                tmp_mp4.unlink()
            frames_written, audio_samples, layout_info = _encode_pass("libx264", cpu_opts)
    else:
        frames_written, audio_samples, layout_info = _encode_pass("libx264", cpu_opts)

    dt = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    val = _validate_output_mp4(tmp_mp4)
    tmp_mp4.replace(output_mp4)

    report = {
        "compositor_version": COMPOSITOR_VERSION,
        "cache_key": cache_key,
        "cache_hit": False,
        "backend_used": used_backend,
        "fallback_reason": fallback_reason,
        "output_path": str(output_mp4),
        "base_revision_id": visual_plan.get("base_revision_id"),
        "visual_plan_id": visual_plan.get("visual_plan_id"),
        "composition_mode": composition_mode,
        "composition_layout": layout_info,
        "remotion_overlays": remotion_stats,
        "zoom_ops_count": len(zoom_ops),
        "image_ops_count": len(loaded_images),
        "video_ops_count": len(loaded_videos),
        "video_frames_written": frames_written,
        "audio_samples_written": audio_samples,
        "audio_duration_seconds": round(audio_samples / float(sample_rate), 4),
        "file_size_bytes": output_mp4.stat().st_size,
        "render_time_seconds": round(dt, 3),
        "peak_python_traced_memory_mb": round(peak / (1024.0 * 1024.0), 3),
        "validation": val,
    }
    sidecar.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
