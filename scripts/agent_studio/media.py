"""FFmpeg process handling, media probing, and the analysis an AI needs to see and hear footage."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
from collections import deque
from pathlib import Path
from typing import Any, Callable

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mts", ".m2ts"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}
LUT_EXTS = {".cube"}
MEDIA_EXTS = VIDEO_EXTS | IMAGE_EXTS | AUDIO_EXTS | LUT_EXTS

# Real media containers only: a playlist renamed to .mp4 must not make FFmpeg open other files or URLs.
SAFE_INPUT = ["-protocol_whitelist", "file,pipe", "-format_whitelist",
              "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts,mp3,wav,w64,flac,ogg,aac,image2,png_pipe,jpeg_pipe,webp_pipe,bmp_pipe"]


class MediaError(RuntimeError):
    """A media file or FFmpeg step failed."""


class Cancelled(RuntimeError):
    """The job was cancelled."""


def ffmpeg_path(tool: str = "ffmpeg") -> str:
    found = shutil.which("ffmpeg")
    if not found:  # imported only when needed: this module loads OpenCV
        from visual_editing.incremental_preview import _find_ffmpeg

        found = _find_ffmpeg()
    if not found:
        raise MediaError("FFmpeg is not installed or not on PATH. Install it (e.g. `winget install Gyan.FFmpeg`) and restart.")
    if tool == "ffmpeg":
        return found
    p = Path(found)
    return str(p.with_name(tool + p.suffix))


def run_ffmpeg(args: list[str], *, cwd: Path | None = None, cancel: threading.Event | None = None,
               on_time: Callable[[float], None] | None = None) -> str:
    """Run ffmpeg, reporting output seconds to on_time. Returns the end of its log."""
    cmd = [ffmpeg_path(), "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", *args]
    proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    log: deque[str] = deque(maxlen=6000)
    reader = threading.Thread(target=lambda: log.extend(proc.stderr), daemon=True)
    reader.start()
    done = threading.Event()

    def watch() -> None:
        while not done.wait(0.2):
            if cancel is not None and cancel.is_set():
                proc.kill()
                return

    threading.Thread(target=watch, daemon=True).start()
    try:
        for line in proc.stdout:
            if on_time and line.startswith("out_time_us="):
                value = line.split("=", 1)[1].strip()
                if value.lstrip("-").isdigit():
                    on_time(max(0.0, int(value) / 1e6))
        proc.wait()
    finally:
        done.set()
        if proc.poll() is None:
            proc.kill()
    reader.join(timeout=5)
    proc.stdout.close()
    proc.stderr.close()
    text = "".join(log)
    if cancel is not None and cancel.is_set():
        raise Cancelled("Cancelled.")
    if proc.returncode != 0:
        raise MediaError(f"FFmpeg failed (exit {proc.returncode}): {text[-900:].strip()}")
    return text


def probe(path: Path) -> dict[str, Any]:
    """Kind, display size (after rotation), frame rate, duration, sound and HDR flag."""
    ext = path.suffix.lower()
    if ext in LUT_EXTS:
        if "LUT_3D_SIZE" not in path.read_text(encoding="utf-8", errors="replace")[:20000]:
            raise MediaError("Not a 3D .cube LUT.")
        return {"kind": "lut", "duration": 0.0, "has_audio": False}
    out = subprocess.run([ffmpeg_path("ffprobe"), "-v", "error", *SAFE_INPUT, "-show_format", "-show_streams", "-of", "json", str(path)],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                         stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if out.returncode != 0:
        raise MediaError(f"Cannot read {path.name}: {out.stderr.strip()[-300:]}")
    info = json.loads(out.stdout)
    streams = info.get("streams", [])
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    video = next((s for s in streams if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    dur = float(info.get("format", {}).get("duration") or 0)
    if ext in IMAGE_EXTS and video:
        from PIL import Image

        try:  # ffprobe accepts any bytes in a file named .png
            with Image.open(path) as img:
                img.verify()
        except Exception:
            raise MediaError(f"{path.name} is not a valid image.") from None
        return {"kind": "image", "width": video["width"], "height": video["height"], "duration": 0.0, "has_audio": False}
    if video and ext not in AUDIO_EXTS:
        w, h = video["width"], video["height"]
        rot = next((abs(int(d.get("rotation", 0))) for d in video.get("side_data_list", []) if "rotation" in d), 0)
        if rot % 180 == 90:
            w, h = h, w
        num, den = (video.get("avg_frame_rate") or "0/1").split("/")
        fps = float(num) / float(den) if float(den or 0) else 0.0
        if dur <= 0:
            raise MediaError(f"{path.name} has no readable duration.")
        return {"kind": "video", "width": w, "height": h, "fps": round(fps, 3), "duration": round(float(video.get("duration") or dur), 3),
                "has_audio": audio is not None, "hdr": video.get("color_transfer") in ("smpte2084", "arib-std-b67"),
                "codec": video.get("codec_name")}
    if audio:
        return {"kind": "audio", "duration": round(dur, 3), "has_audio": True}
    raise MediaError(f"{path.name} has no usable video or audio.")


def grab_frame(path: Path, t: float, width: int, still: bool = False) -> bytes:
    """One frame as JPEG bytes."""
    seek = [] if still else ["-ss", f"{max(0.0, t):.3f}"]
    out = subprocess.run([ffmpeg_path(), "-v", "error", "-nostdin", *seek, *SAFE_INPUT, "-i", str(path), "-frames:v", "1",
                          "-vf", f"scale='min({width},iw)':-2", "-q:v", "4", "-f", "mjpeg", "-"],
                         capture_output=True, timeout=60, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if out.returncode != 0 or not out.stdout:
        raise MediaError(f"No frame at {t}s in {path.name}. {out.stderr.decode('utf-8', 'replace')[-200:]}")
    return out.stdout


def _floats(pattern: str, text: str) -> list[float]:
    return [float(x) for x in re.findall(pattern, text)]


def parse_loudness(log: str) -> dict[str, float]:
    """Integrated loudness and true peak from an ebur128=peak=true summary."""
    tail = log[log.rfind("Integrated loudness"):]
    i, peak = _floats(r"I:\s+(-?[\d.]+) LUFS", tail), _floats(r"Peak:\s+(-?[\d.]+) dBFS", tail)
    return {"integrated_lufs": i[0] if i else -70.0, "true_peak_db": max(peak) if peak else -70.0}


def measure_loudness(path: Path, cancel: threading.Event | None = None) -> dict[str, float]:
    return parse_loudness(run_ffmpeg([*SAFE_INPUT, "-i", str(path), "-map", "0:a:0", "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"], cancel=cancel))


def analyze(path: Path, info: dict[str, Any], *, silence_db: float, min_silence: float,
            cancel: threading.Event | None = None, progress: Callable[[str, float | None], None] = lambda m, p: None) -> dict[str, Any]:
    """Pauses, shot changes, loudness, beats and exposure for one media item."""
    result: dict[str, Any] = {"duration": info["duration"], "settings": {"silence_db": silence_db, "min_silence": min_silence}}
    if info["has_audio"]:
        progress("Listening for pauses and loudness", 5)
        log = run_ffmpeg([*SAFE_INPUT, "-i", str(path), "-map", "0:a:0", "-af",
                          f"silencedetect=noise={silence_db}dB:d={min_silence},ebur128=peak=true:framelog=quiet", "-f", "null", "-"], cancel=cancel)
        starts, ends = _floats(r"silence_start: (-?[\d.]+)", log), _floats(r"silence_end: (-?[\d.]+)", log)
        ends += [info["duration"]] * (len(starts) - len(ends))
        result["pauses"] = [[round(max(0.0, a), 3), round(b, 3)] for a, b in zip(starts, ends)]
        result["loudness"] = parse_loudness(log)
    if info["kind"] == "audio":
        progress("Finding the beat", 50)
        import librosa

        y, sr = librosa.load(str(path), sr=22050, mono=True, duration=600)
        tempo, beats = librosa.beat.beat_track(y=y, sr=sr, units="time")
        result["tempo_bpm"] = round(float(getattr(tempo, "flat", [tempo])[0]), 1)
        result["beats"] = [round(float(b), 3) for b in beats]
    if info["kind"] == "video":
        progress("Finding shot changes", 40)
        log = run_ffmpeg([*SAFE_INPUT, "-i", str(path), "-map", "0:v:0", "-vf",
                          "scale=320:-2,scdet=threshold=10,signalstats,metadata=mode=print:key=lavfi.signalstats.YAVG",
                          "-f", "null", "-"], cancel=cancel, on_time=lambda t: progress("Finding shot changes", 40 + 55 * min(1, t / info["duration"])))
        result["shot_changes"] = [round(x, 3) for x in _floats(r"lavfi\.scd\.time: ([\d.]+)", log)]
        luma = _floats(r"YAVG=([\d.]+)", log)
        if luma:
            mean = sum(luma) / len(luma) / 255
            result["brightness"] = {"mean": round(mean, 3), "note": "dark" if mean < 0.25 else "bright" if mean > 0.7 else "normal"}
    return result
