"""Content-addressed incremental segment-based preview renderer (Phase 5B.4).

Slices the edited timeline into short fixed-size chunks, keys each chunk ONLY by
the source media, composition settings, and overlapping visual operations, reuses
unaffected cached chunk MP4s, renders only changed chunks via `render_visual_composite_v2`,
and concatenates them cleanly via FFmpeg `-c copy` (falls back to full render if
concat is unavailable or fails).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from .compositor import COMPOSITOR_VERSION, _validate_output_mp4, render_visual_composite_v2


def _find_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    for cand in sorted((Path.home() / "Downloads").glob("ffmpeg-*/ffmpeg-*/bin/ffmpeg.exe")):
        if cand.is_file():
            return str(cand)
    return None


def _build_chunks(edited_timeline: dict[str, Any], chunk_seconds: float = 6.0) -> list[dict[str, Any]]:
    """Split media segments into fixed-size chunks preserving exact source/edited mapping."""
    chunks: list[dict[str, Any]] = []
    for seg in edited_timeline.get("segments", []):
        if seg.get("kind") != "media":
            continue
        s_in = float(seg["source_in_seconds"])
        s_out = float(seg["source_out_seconds"])
        e_in = float(seg["edited_start_seconds"])
        cursor = 0.0
        seg_dur = s_out - s_in
        while cursor < seg_dur - 0.02:
            step = min(chunk_seconds, seg_dur - cursor)
            chunks.append({
                "source_in_seconds": round(s_in + cursor, 4),
                "source_out_seconds": round(s_in + cursor + step, 4),
                "edited_start_seconds": round(e_in + cursor, 4),
                "edited_end_seconds": round(e_in + cursor + step, 4),
                "duration_seconds": round(step, 4),
            })
            cursor += step
    return chunks


def _ops_overlapping_chunk(ops: list[dict[str, Any]], c_start: float, c_end: float) -> list[dict[str, Any]]:
    """Shift overlapping ops into chunk-local time while keeping original global duration/progress."""
    local_ops: list[dict[str, Any]] = []
    for op in ops:
        if not op.get("enabled", True):
            continue
        o0 = float(op.get("edited_start_seconds", 0.0))
        o1 = float(op.get("edited_end_seconds", o0))
        if o1 <= c_start or o0 >= c_end:
            continue
        lop = dict(op)
        lop["edited_start_seconds"] = round(o0 - c_start, 4)
        lop["edited_end_seconds"] = round(o1 - c_start, 4)
        local_ops.append(lop)
    return local_ops


def _concat_chunks_pyav(chunk_files: list[Path], out_mp4: Path) -> None:
    """Lossless packet-level MP4 concatenation via PyAV (zero re-encode, works offline/sandboxed)."""
    import av
    from fractions import Fraction

    with av.open(str(chunk_files[0]), mode="r") as ic0:
        in_v0 = ic0.streams.video[0]
        in_a0 = ic0.streams.audio[0] if ic0.streams.audio else None
        v_tb = in_v0.time_base
        a_tb = in_a0.time_base if in_a0 else None
        with av.open(str(out_mp4), mode="w", options={"movflags": "+faststart"}) as oc:
            ov = oc.add_stream_from_template(in_v0)
            oa = oc.add_stream_from_template(in_a0) if in_a0 else None
            v_off = 0
            a_off = 0
            last_v_dts = -1
            last_a_dts = -1
            for cpath in chunk_files:
                with av.open(str(cpath), mode="r") as ic:
                    max_v = v_off
                    max_a = a_off
                    for pkt in ic.demux():
                        if pkt.dts is None:
                            continue
                        if pkt.stream.type == "video":
                            dts = max(last_v_dts + 1, pkt.dts + v_off)
                            pts = max(dts, (pkt.pts if pkt.pts is not None else pkt.dts) + v_off)
                            pkt.dts = dts
                            pkt.pts = pts
                            last_v_dts = dts
                            dur = pkt.duration if (pkt.duration and pkt.duration > 0) else int(round(float(Fraction(1, 30)) / float(v_tb)))
                            max_v = max(max_v, dts + dur)
                            pkt.stream = ov
                            oc.mux(pkt)
                        elif pkt.stream.type == "audio" and oa is not None and a_tb is not None:
                            dts = max(last_a_dts + 1, pkt.dts + a_off)
                            pts = max(dts, (pkt.pts if pkt.pts is not None else pkt.dts) + a_off)
                            pkt.dts = dts
                            pkt.pts = pts
                            last_a_dts = dts
                            dur = pkt.duration if (pkt.duration and pkt.duration > 0) else 1024
                            max_a = max(max_a, dts + dur)
                            pkt.stream = oa
                            oc.mux(pkt)
                    v_off = max_v
                    a_off = max_a


def render_incremental_preview(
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
    chunk_seconds: float = 6.0,
    force: bool = False,
    progress_cb=None,
) -> dict[str, Any]:
    """Incrementally render only changed preview chunks and concat cleanly."""
    ffmpeg_exe = _find_ffmpeg()
    chunks = _build_chunks(edited_timeline, chunk_seconds=chunk_seconds)
    if len(chunks) <= 1:
        rep = render_visual_composite_v2(
            workspace_root=workspace_root,
            source_mp4=source_mp4,
            edited_timeline=edited_timeline,
            visual_plan=visual_plan,
            output_mp4=output_mp4,
            out_w=out_w,
            out_h=out_h,
            target_fps=target_fps,
            composition_mode=composition_mode,
            backend=backend,
            use_remotion=use_remotion,
            force=force,
        )
        rep["render_mode"] = "full_fallback"
        rep["chunk_count"] = len(chunks)
        rep["reused_chunks"] = 0
        rep["rendered_chunks"] = 0 if rep.get("cache_hit") else len(chunks)
        return rep

    t0 = time.perf_counter()
    cache_dir = workspace_root / "cache" / "preview_segments"
    cache_dir.mkdir(parents=True, exist_ok=True)
    ops = [o for o in visual_plan.get("operations", []) if o.get("enabled", True)]

    chunk_files: list[Path] = []
    reused = 0
    rendered = 0
    for idx, ch in enumerate(chunks):
        c_ops = _ops_overlapping_chunk(ops, ch["edited_start_seconds"], ch["edited_end_seconds"])
        key_payload = {
            "v": COMPOSITOR_VERSION,
            "src_name": source_mp4.name,
            "src_size": source_mp4.stat().st_size,
            "seg": [ch["source_in_seconds"], ch["source_out_seconds"]],
            "out": [out_w, out_h, target_fps, composition_mode, backend],
            "anchor": [visual_plan.get("default_anchor_x", 0.5), visual_plan.get("default_anchor_y", 0.38)],
            "ops": c_ops,
        }
        c_hash = hashlib.sha256(json.dumps(key_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]
        c_mp4 = cache_dir / f"seg_{c_hash}.mp4"
        c_json = c_mp4.with_suffix(".json")

        if not force and c_mp4.is_file() and c_json.is_file() and c_mp4.stat().st_size > 0:
            reused += 1
            chunk_files.append(c_mp4)
            continue

        if progress_cb:
            progress_cb(f"Rendering changed section {idx + 1}/{len(chunks)}...", None, "rendering")

        c_tl = {
            "total_duration_seconds": ch["duration_seconds"],
            "segments": [{
                "kind": "media",
                "source_in_seconds": ch["source_in_seconds"],
                "source_out_seconds": ch["source_out_seconds"],
                "edited_start_seconds": 0.0,
                "edited_end_seconds": ch["duration_seconds"],
            }],
        }
        c_vp = {
            "visual_plan_id": f"chunk_{c_hash}",
            "base_revision_id": visual_plan.get("base_revision_id"),
            "default_anchor_x": visual_plan.get("default_anchor_x", 0.5),
            "default_anchor_y": visual_plan.get("default_anchor_y", 0.38),
            "operations": c_ops,
        }
        render_visual_composite_v2(
            workspace_root=workspace_root,
            source_mp4=source_mp4,
            edited_timeline=c_tl,
            visual_plan=c_vp,
            output_mp4=c_mp4,
            out_w=out_w,
            out_h=out_h,
            target_fps=target_fps,
            composition_mode=composition_mode,
            backend=backend,
            use_remotion=use_remotion,
            force=force,
        )
        rendered += 1
        chunk_files.append(c_mp4)

    # Whole-preview composite key
    full_sig = hashlib.sha256(",".join(p.name for p in chunk_files).encode("utf-8")).hexdigest()
    sidecar = output_mp4.with_suffix(".json")
    if not force and rendered == 0 and output_mp4.is_file() and sidecar.is_file():
        sc = json.loads(sidecar.read_text(encoding="utf-8"))
        if sc.get("incremental_sig") == full_sig:
            sc["cache_hit"] = True
            sc["reused_chunks"] = reused
            sc["rendered_chunks"] = 0
            return sc

    if progress_cb:
        progress_cb("Combining preview...", None, "combining")

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = output_mp4.with_suffix(".inc.tmp.mp4")
    if tmp_out.exists():
        tmp_out.unlink()

    concat_ok = False
    if ffmpeg_exe:
        concat_list = cache_dir / f"concat_{full_sig[:12]}.txt"
        lines = [f"file '{p.as_posix()}'" for p in chunk_files]
        concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8")
        proc = subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-f", "concat",
                "-safe", "0",
                "-i", str(concat_list),
                "-c", "copy",
                "-movflags", "+faststart",
                str(tmp_out),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        concat_list.unlink(missing_ok=True)
        concat_ok = proc.returncode == 0
        if not concat_ok:
            tmp_out.unlink(missing_ok=True)

    if not concat_ok:
        try:
            _concat_chunks_pyav(chunk_files, tmp_out)
            concat_ok = True
        except Exception:
            tmp_out.unlink(missing_ok=True)
            concat_ok = False

    if not concat_ok:
        # Safe full-render fallback if concat fails
        rep = render_visual_composite_v2(
            workspace_root=workspace_root,
            source_mp4=source_mp4,
            edited_timeline=edited_timeline,
            visual_plan=visual_plan,
            output_mp4=output_mp4,
            out_w=out_w,
            out_h=out_h,
            target_fps=target_fps,
            composition_mode=composition_mode,
            backend=backend,
            use_remotion=use_remotion,
            force=True,
        )
        rep["render_mode"] = "full_fallback_after_concat_error"
        rep["chunk_count"] = len(chunks)
        rep["reused_chunks"] = reused
        rep["rendered_chunks"] = rendered
        return rep

    val = _validate_output_mp4(tmp_out)
    tmp_out.replace(output_mp4)
    dt = time.perf_counter() - t0
    report = {
        "compositor_version": COMPOSITOR_VERSION,
        "render_mode": "incremental",
        "incremental_sig": full_sig,
        "cache_key": full_sig,
        "cache_hit": rendered == 0,
        "chunk_count": len(chunks),
        "reused_chunks": reused,
        "rendered_chunks": rendered,
        "output_path": str(output_mp4),
        "base_revision_id": visual_plan.get("base_revision_id"),
        "composition_mode": composition_mode,
        "file_size_bytes": output_mp4.stat().st_size,
        "render_time_seconds": round(dt, 3),
        "validation": val,
    }
    sidecar.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
