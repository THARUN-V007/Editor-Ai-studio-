"""The slow jobs of editing, done by measurement: finding speech, mistakes, the subject, sync and energy.

These functions only measure and suggest. service.py turns the findings into ordinary, undoable operations.
"""

from __future__ import annotations

import re
import subprocess
import threading
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import numpy as np

from .media import SAFE_INPUT, Cancelled, MediaError, ffmpeg_path

SCAN_FPS = 4
PACES = {  # shortest pause to cut, air left around speech
    "calm": (1.2, 0.5), "normal": (0.7, 0.3), "fast": (0.4, 0.16),
}
FILLERS = {"um", "umm", "uh", "uhh", "uhm", "erm", "er", "hmm", "hmmm", "mm", "mmm", "ah", "ahh", "ம்", "ம்ம்", "ம்ம்ம்", "ஆஆ"}


def _pipe(args: list[str], cancel: threading.Event | None) -> bytes:
    proc = subprocess.Popen([ffmpeg_path(), "-v", "error", "-nostdin", *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    parts = []
    try:
        while chunk := proc.stdout.read(1 << 20):
            if cancel is not None and cancel.is_set():
                raise Cancelled("Cancelled.")
            parts.append(chunk)
        if proc.wait():
            raise MediaError("FFmpeg could not decode this media.")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()
    return b"".join(parts)


def load_audio(path: Path, rate: int, cancel: threading.Event | None = None, seconds: float | None = None) -> np.ndarray:
    limit = ["-t", str(seconds)] if seconds else []
    raw = _pipe([*limit, *SAFE_INPUT, "-i", str(path), "-map", "0:a:0", "-af", "aresample=async=1:first_pts=0", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"], cancel)
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768


def find_speech(path: Path, cancel: threading.Event | None = None) -> list[list[float]]:
    """Where someone is talking, by voice detection rather than volume, so room noise is not mistaken for speech."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    audio = load_audio(path, 16000, cancel)
    found = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=250, speech_pad_ms=60))
    return [[round(s["start"] / 16000, 3), round(s["end"] / 16000, 3)] for s in found]


def scan_picture(path: Path, info: dict[str, Any], cancel: threading.Event | None = None) -> dict[str, Any]:
    """Four times a second: how much moves, how bright it is, and where the subject seems to be (0-1)."""
    w, h = 96, max(2, round(96 * info["height"] / info["width"] / 2) * 2)
    raw = _pipe([*SAFE_INPUT, "-i", str(path), "-map", "0:v:0", "-vf", f"fps={SCAN_FPS},scale={w}:{h}:flags=area", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], cancel)
    frames = np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)
    gx, gy = (np.arange(w) + 0.5) / w, (np.arange(h) + 0.5) / h
    motion, luma, xs, ys, prev = [], [], [], [], None
    for f in frames:
        rgb = f.astype(np.float32)
        r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b
        cb, cr = 128 + (b - y) * 0.539, 128 + (r - y) * 0.635
        skin = ((cb > 85) & (cb < 127) & (cr > 136) & (cr < 172) & (y > 40)).astype(np.float32)
        diff = np.zeros_like(y) if prev is None else np.abs(y - prev)
        prev = y
        moving = np.where(diff > 10, diff, 0)
        motion.append(round(float(diff.mean()) / 255, 4))
        luma.append(round(float(y.mean()) / 255, 4))
        # Skin that covers most of the frame is a wall or a sunset, not a face.
        weight = moving + (skin * 25 if 0.005 < skin.mean() < 0.45 else 0)
        total = float(weight.sum())
        if total > 40:
            xs.append(float((weight.sum(0) * gx).sum() / total))
            ys.append(float((weight.sum(1) * gy).sum() / total))
        else:
            xs.append(xs[-1] if xs else 0.5)
            ys.append(ys[-1] if ys else 0.45)
    return {"fps": SCAN_FPS, "motion": motion, "luma": luma, "x": [round(v, 3) for v in xs], "y": [round(v, 3) for v in ys]}


def _slice(scan: dict[str, Any], key: str, a: float, b: float) -> np.ndarray:
    i = int(a * SCAN_FPS)
    return np.asarray(scan[key][i:max(i + 1, int(np.ceil(b * SCAN_FPS)))] or [0.0])


def subject_points(scan: dict[str, Any], a: float, b: float) -> list[dict[str, float]]:
    """A calm camera path: hold still, and glide only when the subject has really moved."""
    i0 = int(a * SCAN_FPS)
    x, y = _slice(scan, "x", a, b), _slice(scan, "y", a, b)
    half = SCAN_FPS  # one second either side
    smooth = [(float(np.median(x[max(0, k - half):k + half + 1])), float(np.median(y[max(0, k - half):k + half + 1]))) for k in range(len(x))]
    cx, cy = smooth[0]
    points = [{"t": round(a, 3), "x": round(cx, 3), "y": round(cy, 3)}]
    for k, (nx, ny) in enumerate(smooth):
        if abs(nx - cx) > 0.08 or abs(ny - cy) > 0.15:
            t = (i0 + k) / SCAN_FPS
            start = max(points[-1]["t"] + 0.05, t - 0.4)
            points.append({"t": round(start, 3), "x": round(cx, 3), "y": round(cy, 3)})
            cx, cy = nx, ny
            points.append({"t": round(start + 0.8, 3), "x": round(cx, 3), "y": round(cy, 3)})
    return points[:200]


def dead_air(speech: list[list[float]], scan: dict[str, Any], length: float, pace: str) -> tuple[list[list[float]], list[list[float]]]:
    """(pauses to cut, pauses kept because something happens on screen). Silence alone is never enough."""
    shortest, air = PACES[pace]
    talk = np.concatenate([_slice(scan, "motion", a, b) for a, b in speech])
    busy = max(0.015, 1.5 * float(np.median(talk)))
    edges = [0.0, *[t for s in speech for t in s], length]
    cut, kept = [], []
    for k in range(0, len(edges), 2):
        a, b = edges[k], edges[k + 1]
        if b - a < shortest:
            continue
        if float(_slice(scan, "motion", a + 0.1, max(a + 0.1, b - 0.1)).max()) > busy:
            kept.append([round(a, 2), round(b, 2)])
            continue
        x = a if k == 0 else a + air / 2
        y = b if k == len(edges) - 2 else b - air / 2
        cut.append([round(x, 3), round(y, 3)])
    return cut, kept


def _norm(word: str) -> str:
    return re.sub(r"[^\w\u0b80-\u0bff]", "", word.lower())


def find_mistakes(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fillers, restarted phrases and repeated takes. Needs real word times: estimated ones would cut mid-word."""
    words = [{"n": _norm(w["text"]), **w} for s in segments for w in s.get("words") or []]
    out: list[dict[str, Any]] = []
    taken: set[int] = set()
    # Retakes: a sentence said again almost word for word straight afterwards. The last take is usually the good one.
    timed = [s for s in segments if s.get("words")]
    for a, b in zip(timed, timed[1:]):
        x, y = [_norm(w["text"]) for w in a["words"]], [_norm(w["text"]) for w in b["words"]]
        if len(x) >= 4 and b["start"] - a["end"] < 15 and SequenceMatcher(None, x, y, autojunk=False).ratio() >= 0.8:
            out.append({"kind": "retake", "start": a["words"][0]["start"], "end": b["words"][0]["start"], "text": a["text"][:80]})
            taken |= {k for k, w in enumerate(words) if a["words"][0]["start"] <= w["start"] < b["words"][0]["start"]}
    # Restarts: three or more words repeated back to back. Shorter repeats ("very very") are normal speech.
    k = 0
    while k < len(words):
        for n in range(8, 2, -1):
            first, again = words[k:k + n], words[k + n:k + 2 * n]
            if len(again) == n and k not in taken and [w["n"] for w in first] == [w["n"] for w in again]:
                out.append({"kind": "restart", "start": first[0]["start"], "end": again[0]["start"], "text": " ".join(w["text"] for w in first)})
                taken |= set(range(k, k + n))
                k += n - 1
                break
        k += 1
    for k, w in enumerate(words):
        if w["n"] in FILLERS and k not in taken:
            a = max(words[k - 1]["end"] if k else 0.0, w["start"] - 0.05)
            b = min(words[k + 1]["start"] if k + 1 < len(words) else w["end"], w["end"] + 0.05)
            if b - a >= 0.08:
                out.append({"kind": "filler", "start": a, "end": b, "text": w["text"]})
    return [{**m, "start": round(m["start"], 3), "end": round(m["end"], 3)} for m in sorted(out, key=lambda m: m["start"])]


def misplaced_words(segments: list[dict[str, Any]], speech: list[list[float]]) -> float:
    """Share of timed words that fall where nobody is speaking: a sign that the transcript's times are off."""
    words = [w for s in segments for w in s.get("words") or []]
    off = [w for w in words if not any(a - 0.15 <= (w["start"] + w["end"]) / 2 <= b + 0.15 for a, b in speech)]
    return len(off) / len(words) if words else 0.0


def merge(ranges: list[list[float]], skip: list[tuple[float, float]] = [], words: list[dict[str, Any]] = []) -> list[list[float]]:
    """Join ranges that overlap or leave only a wordless sliver between them, leaving out any that touch a protected one."""
    out: list[list[float]] = []
    for a, b in sorted(r for r in ranges if not any(r[0] < q and r[1] > p for p, q in skip)):
        sliver = bool(out) and a - out[-1][1] < 0.3 and not any(out[-1][1] <= (w["start"] + w["end"]) / 2 <= a for w in words)
        if sliver and not any(out[-1][1] < q and a > p for p, q in skip):
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def find_sync(camera: Path, sound: Path, cancel: threading.Event | None = None) -> dict[str, float]:
    """Offset such that sound_time = camera_time + offset, by matching the two recordings of the same event."""
    from scipy.signal import correlate, correlation_lags

    rate = 8000
    a, b = (load_audio(p, rate, cancel, 900) for p in (camera, sound))
    if min(len(a), len(b)) < rate:
        raise MediaError("Both recordings need at least one second of sound.")

    def spikes(x: np.ndarray) -> np.ndarray:  # attacks survive different microphones better than tone does
        hop = 8  # 1 ms
        x = x[:len(x) // hop * hop].reshape(-1, hop)
        env = np.log1p(200 * np.sqrt((x**2).mean(1)))
        env = np.convolve(env, np.ones(10) / 10, "same")
        rise = np.maximum(0, np.diff(env, prepend=env[0]))
        return (rise - rise.mean()) / (rise.std() + 1e-9)

    ea, eb = spikes(a), spikes(b)
    corr = correlate(eb, ea, method="fft")
    lags = correlation_lags(len(eb), len(ea))
    best = int(np.argmax(corr))
    away = np.abs(lags - lags[best]) > 200
    rival = float(corr[away].max()) if away.any() else 0.0
    return {"offset": round(float(lags[best]) / 1000, 3), "confidence": round(1 - max(0.0, rival) / max(1e-9, float(corr[best])), 2)}


def best_moment(scan: dict[str, Any], length: float, need: float) -> float:
    """Start of the liveliest `need` seconds, avoiding the very edges and hard shot changes."""
    motion = np.asarray(scan["motion"], dtype=float)
    motion = np.where(motion > 0.25, 0.0, motion)
    n = max(1, int(np.ceil(need * SCAN_FPS)))
    last = int((length - need) * SCAN_FPS)
    if last <= 0:
        return 0.0
    sums = np.convolve(motion, np.ones(n), "valid")[:last + 1]
    jumps = np.convolve((np.asarray(scan["motion"]) > 0.25).astype(float), np.ones(n), "valid")[:last + 1]
    return round(float(np.argmax(sums - jumps)) / SCAN_FPS, 3) if len(sums) else 0.0
