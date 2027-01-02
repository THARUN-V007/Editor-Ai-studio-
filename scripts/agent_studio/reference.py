"""How a finished video was edited, measured: pace, camera, colour, captions, music and sound. Numbers only; nothing of the video itself is kept."""

from __future__ import annotations

import re
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import finishing as F
from . import media as M
from . import smart

FPS, W, H, LONGEST = 5, 160, 90, 900.0  # the first fifteen minutes say how it is cut


def _frames(path: Path, seconds: float, cancel: threading.Event | None) -> np.ndarray:
    raw = smart._pipe(["-t", f"{seconds:.3f}", *M.SAFE_INPUT, "-i", str(path), "-map", "0:v:0", "-vf", f"fps={FPS},scale={W}:{H}:flags=area", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], cancel)
    return np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)


def _histogram(frame: np.ndarray) -> np.ndarray:
    """Coarse colours of a frame: nearly the same before and after a punch-in, different in another scene."""
    bins = (frame // 43).astype(int)
    h = np.bincount((bins[..., 0] * 36 + bins[..., 1] * 6 + bins[..., 2]).ravel(), minlength=216).astype(float)
    return h / h.sum()


def _captions(path: Path, times: list[float], cancel: threading.Event | None = None) -> dict[str, Any] | None:
    """Where outlined, bright lettering keeps coming back. Needs the full picture, so only some moments are looked at."""
    import cv2

    def lines(t: float) -> list[tuple[float, float]]:
        img = cv2.imdecode(np.frombuffer(M.grab_frame(path, t, 640), np.uint8), cv2.IMREAD_COLOR)
        h, w = img.shape[:2]
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        bright = ((hsv[..., 2] > 215) & ((hsv[..., 1] < 45) | (hsv[..., 1] > 130))).astype(np.uint8)
        dark = (hsv[..., 2] < 70).astype(np.uint8)
        edge = bright & cv2.dilate(dark, np.ones((5, 5), np.uint8))  # letters are bright right beside their dark outline or box
        # Letters grow together into words and words into lines, in any script.
        count, _, stats, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx(edge, cv2.MORPH_CLOSE, np.ones((3, max(5, w // 32)), np.uint8)))
        found = []
        for x, y, wide, tall, _ in stats[1:]:
            ink = float(edge[y:y + tall, x:x + wide].mean())
            if 0.014 * h < tall < 0.16 * h and wide > 2.5 * tall and 0.15 < ink < 0.9 and abs((x + wide / 2) / w - 0.5) < 0.05:  # captions are centred; labels and menus seldom are
                found.append(((y + tall / 2) / h, tall / h))
        return found
    with ThreadPoolExecutor(3) as pool:
        seen = list(pool.map(lines, times))
    if cancel is not None and cancel.is_set():
        raise M.Cancelled("Cancelled.")
    # The height where such lines come back in most moments.
    votes = [(sum(any(abs(q[0] - y) < 0.05 for q in rows) for rows in seen), y) for y in np.arange(0.06, 0.97, 0.02)]
    most = max(v[0] for v in votes)
    if most < max(3, 0.25 * len(times)):
        return None  # lettering here and there is signs and titles, not captions
    middle = float(np.median([y for v, y in votes if v == most]))
    near = [q for rows in seen for q in rows if abs(q[0] - middle) < 0.05]
    return {"y": round(float(np.median([q[0] for q in near])), 2), "letter_height": round(float(np.median([q[1] for q in near])), 3), "seen_in": f"{most} of {len(times)} moments"}


def _cuts(scores: list[tuple[float, float]], length: float) -> list[float]:
    """Jumps of the whole picture. Dark or flat films jump by little, so a cut is known by standing alone: movement, zooms and flashes lift the frames beside them too."""
    out: list[float] = []
    for t, v in scores:
        beside = sorted((q for s, q in scores if 0 < abs(s - t) < 0.25), reverse=True)
        alone = v >= 2.5 and (not beside or v >= 3 * beside[0]) or v >= 8 and sum(q > 0.5 * v for q in beside) < 2
        if alone and 0.1 < t < length - 0.1 and (not out or t - out[-1] > 0.12):
            out.append(t)
    return out


def study(path: Path, info: dict[str, Any], cancel: threading.Event | None = None, progress: Callable[[str, float | None], None] = lambda m, p=None: None) -> dict[str, Any]:
    length = min(info["duration"], LONGEST)
    if length < 3:
        raise M.MediaError("The reference is too short. Use one of at least three seconds.")
    progress("Watching the reference", 5)
    log = M.run_ffmpeg(["-t", f"{length:.3f}", *M.SAFE_INPUT, "-i", str(path), "-map", "0:v:0", "-vf", "scale=320:-2,scdet=threshold=0.5", "-f", "null", "-"], cancel=cancel, on_time=lambda t: progress("Finding its cuts", 5 + 35 * min(1, t / length)))
    progress("Reading its pictures", 42)
    frames = _frames(path, length, cancel)
    if not len(frames):
        raise M.MediaError("The reference has no readable picture.")
    cuts = _cuts([(float(t), float(v)) for v, t in re.findall(r"lavfi\.scd\.score: ([\d.]+), lavfi\.scd\.time: ([\d.]+)", log)], length)
    jumps, fresh = 0, [0.0]
    for t in cuts:
        a, b = (frames[int(np.clip(round(x * FPS), 0, len(frames) - 1))] for x in (t - 0.3, t + 0.3))
        if np.minimum(_histogram(a), _histogram(b)).sum() > 0.72:
            jumps += 1  # the same place from nearer, or a piece of speech taken out
        else:
            fresh.append(t)
    shots = np.diff([0.0, *cuts, length])
    grey = frames.astype(np.float32) @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    motion = np.abs(np.diff(grey, axis=0)).mean(axis=(1, 2)) / 255 if len(grey) > 1 else np.zeros(1)
    still = motion[motion < 0.12]
    some = frames[:: max(1, len(frames) // 60)].astype(np.float32) / 255
    top, low = some.max(axis=-1), some.min(axis=-1)
    rgb = some.reshape(-1, 3)
    quarter = length / 4
    out: dict[str, Any] = {
        "seconds_studied": round(length, 1), "shape": f"{info['width']}x{info['height']}", "fps": info.get("fps"),
        "pace": {"cuts_per_minute": round(len(cuts) / length * 60, 1), "typical_shot": round(float(np.median(shots)), 2), "longest_shot": round(float(shots.max()), 1),
                 "first_cut": round(cuts[0], 2) if cuts else None, "cuts_in_first_10s": sum(t <= 10 for t in cuts), "by_quarter": [round(sum(k * quarter <= t < (k + 1) * quarter for t in cuts) / quarter * 60, 1) for k in range(4)],
                 "punch_in_or_jump_share": round(jumps / len(cuts), 2) if cuts else 0, "new_picture_every": round(length / len(fresh), 1)},
        "picture": {"brightness": round(float(grey.mean()) / 255, 2), "contrast": round(float(np.std(some.mean(axis=-1))), 2), "saturation": round(float(((top - low) / np.maximum(top, 0.04)).mean()), 2),
                    "warmth": round(float(rgb[:, 0].mean() - rgb[:, 2].mean()), 3), "movement": round(float(np.median(still)) if len(still) else 0, 4)},
    }
    progress("Looking for captions", 60)
    if info["kind"] == "video":
        out["captions"] = _captions(path, [length * (k + 0.5) / 24 for k in range(24)], cancel)
    if info["has_audio"]:
        progress("Listening to it", 72)
        y = smart.load_audio(path, 16000, cancel, length)
        hop = 800  # 50 ms
        level = 20 * np.log10(np.sqrt(np.maximum(1e-12, (y[:len(y) // hop * hop].reshape(-1, hop) ** 2).mean(axis=1))) + 1e-9)
        talk = [s for s in smart.find_speech(path, cancel) if s[0] < length]
        said = np.zeros(len(level), bool)
        for a, b in talk:
            said[int(a * 20):int(np.ceil(min(b, length) * 20))] = True
        share = float(said.mean()) if len(said) else 0.0
        sound: dict[str, Any] = {"speech_share": round(share, 2), **{"loudness_lufs": M.measure_loudness(path, cancel)["integrated_lufs"]}}
        gaps = level[~said]
        speech = float(np.median(level[said])) if said.any() else None
        # A bed that is still there when nobody talks is music (or a noisy street; the tempo below helps to tell).
        bed = float(np.median(gaps)) if len(gaps) > 20 else None
        sound["music"] = bool(bed is not None and bed > -45 and (speech is None or bed > speech - 32))
        if sound["music"]:
            if speech is not None:
                sound["music_below_speech_db"] = round(speech - bed, 1)
            import librosa

            progress("Finding its beat", 84)
            part = librosa.resample(y[: 16000 * 240], orig_sr=16000, target_sr=22050)
            tempo, beats = librosa.beat.beat_track(y=part, sr=22050, units="time")
            bpm = float(np.atleast_1d(tempo)[0])
            if len(beats) > 8 and bpm > 0:
                sound["tempo_bpm"] = round(bpm)
                near = [t for t in cuts if t < 240]
                on = sum(np.abs(beats - t).min() < 0.1 for t in near) / len(near) if near else 0
                luck = min(1.0, 0.2 * bpm / 60)
                sound["cuts_on_beat"] = bool(len(near) >= 6 and on > luck + 0.2)
        if cuts:  # a hit is a jump in level right at the cut, compared with half a second before
            rise = [float(level[int(t * 20):int(t * 20) + 4].max() - np.median(level[max(0, int(t * 20) - 12):max(1, int(t * 20) - 2)])) for t in cuts if 1 < t < length - 0.5 and int(t * 20) + 4 < len(level)]
            sound["hits_on_cuts_share"] = round(float(np.mean([r > 9 for r in rise])), 2) if rise else 0
        out["sound"] = sound
    progress("Keeping its colours", 92)
    with tempfile.TemporaryDirectory() as tmp:
        times = [length * k for k in (0.08, 0.2, 0.32, 0.44, 0.56, 0.68, 0.8, 0.92)]
        rgb = F.rgb_samples(path, times, [], Path(tmp), cancel)
    qs = np.linspace(0, 1, 101)
    out["tones"] = [[round(float(v), 4) for v in np.quantile(rgb[:, k], qs)] for k in range(3)]  # enough to match colours, useless as a picture
    return out


def words(r: dict[str, Any]) -> list[str]:
    """The style in plain sentences, for the AI that directs."""
    p, v, s, c = r["pace"], r["picture"], r.get("sound") or {}, r.get("captions")
    speed = "very fast" if p["cuts_per_minute"] > 35 else "fast" if p["cuts_per_minute"] > 18 else "medium" if p["cuts_per_minute"] > 7 else "calm"
    out = [f"{speed} cutting: a cut every {60 / p['cuts_per_minute']:.1f}s on average" if p["cuts_per_minute"] else "one continuous shot"]
    if p["cuts_per_minute"]:
        out.append(f"{round(p['punch_in_or_jump_share'] * 100)}% of cuts stay in the same place (punch-ins or tightened speech); a new picture comes every {p['new_picture_every']}s")
        q = p["by_quarter"]
        if q[0] > 1.5 * max(0.1, sum(q[1:]) / 3):
            out.append("it opens much faster than it goes on")
        elif q[3] > 1.5 * max(0.1, sum(q[:3]) / 3):
            out.append("it speeds up towards the end")
    out.append(f"picture: {'dark' if v['brightness'] < 0.3 else 'bright' if v['brightness'] > 0.55 else 'medium bright'}, {'muted' if v['saturation'] < 0.25 else 'strong' if v['saturation'] > 0.5 else 'natural'} colours, {'warm' if v['warmth'] > 0.04 else 'cool' if v['warmth'] < -0.04 else 'neutral'}")
    out.append(f"captions at height {c['y']}" if c else "no steady captions found")
    if s:
        out.append(("music runs underneath" + (f", about {s['music_below_speech_db']:.0f} dB below the voice" if "music_below_speech_db" in s else "") + (f", {s['tempo_bpm']} bpm" if "tempo_bpm" in s else "") + (", and the cuts follow its beat" if s.get("cuts_on_beat") else "")) if s["music"] else "little or no music")
        if s.get("hits_on_cuts_share", 0) > 0.25:
            out.append("sound effects sit on many of the cuts")
        out.append(f"someone speaks {round(s['speech_share'] * 100)}% of the time")
    return out
