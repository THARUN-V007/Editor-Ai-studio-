"""Measurements behind the finishing tools: colour scopes, shot matching, multicam choices and story moments."""

from __future__ import annotations

import io
import threading
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import document as D
from . import smart
from .media import SAFE_INPUT, run_ffmpeg
from .smart import _pipe


# --------------------------------------------------------------------- colour
def rgb_samples(path: Path, times: list[float], filters: list[str], cwd: Path, cancel: threading.Event | None = None) -> np.ndarray:
    """Pixels (n, 3) 0-1 of a few frames, small, after the given grade."""
    out = []
    for t in times:
        f = ["scale=160:90:flags=area:in_range=auto:out_range=tv,format=yuv420p", *filters, "format=rgb24"]
        name = cwd / "sample.rgb"
        run_ffmpeg(["-ss", f"{t:.3f}", *SAFE_INPUT, "-i", str(path), "-frames:v", "1", "-vf", ",".join(f), "-f", "rawvideo", str(name)], cwd=cwd, cancel=cancel)
        out.append(np.frombuffer(name.read_bytes(), np.uint8).reshape(-1, 3))
    return np.concatenate(out).astype(np.float32) / 255


def match_curves(source: np.ndarray, target: np.ndarray, strength: float) -> dict[str, list[list[float]]]:
    """Per-channel curves that give `source` the tones of `target`, kept gentle so noise and skin survive."""
    curves = {}
    for k, name in enumerate(("red", "green", "blue")):
        qs = (0.03, 0.15, 0.35, 0.5, 0.65, 0.85, 0.97)
        pts = [[0.0, 0.0]]
        for x, y in zip(np.quantile(source[:, k], qs), np.quantile(target[:, k], qs)):
            x, y = float(x), float(x + (y - x) * strength)
            if x - pts[-1][0] < 0.04 or x > 0.97:
                continue
            slope = (y - pts[-1][1]) / (x - pts[-1][0])
            y = pts[-1][1] + (x - pts[-1][0]) * min(3.0, max(0.25, slope))
            pts.append([round(x, 4), round(min(1.0, max(0.0, y)), 4)])
        pts.append([1.0, round(max(pts[-1][1], min(1.0, 1 + (pts[-1][1] - pts[-1][0]) * 0.5)), 4)])
        curves[name] = pts
    return curves


def difference(a: np.ndarray, b: np.ndarray) -> float:
    """How far apart two shots look: mean gap between their tone curves, 0-100."""
    qs = np.linspace(0.05, 0.95, 19)
    return round(float(np.mean([np.abs(np.quantile(a[:, k], qs) - np.quantile(b[:, k], qs)).mean() for k in range(3)])) * 100, 1)


def scope_numbers(jpeg: bytes) -> dict[str, Any]:
    from PIL import Image

    img = Image.open(io.BytesIO(jpeg)).convert("RGB")
    img.thumbnail((480, 480))
    rgb = np.asarray(img, np.float32).reshape(-1, 3)
    r, g, b = rgb.T
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    cb, cr = (b - y) * 0.539, (r - y) * 0.635
    skin = (cb > -43) & (cb < -1) & (cr > 8) & (cr < 44) & (y > 40)
    mid = (y > 60) & (y < 200)
    cast = [round(float(c[mid].mean() - y[mid].mean()) / 2.55, 1) for c in (r, g, b)] if mid.sum() > 50 else None
    out = {"luma_mean_pct": round(float(y.mean()) / 2.55, 1), "darkest_pct": round(float(np.quantile(y, 0.01)) / 2.55, 1), "brightest_pct": round(float(np.quantile(y, 0.99)) / 2.55, 1),
           "crushed_black_pct": round(float((y < 3).mean()) * 100, 1), "blown_white_pct": round(float((rgb.min(1) > 250).mean()) * 100, 1),
           "saturation_pct": round(min(100.0, float(np.hypot(cb, cr).mean()) / 1.28), 1), "midtone_rgb_offset_pct": cast}
    if 0.01 < skin.mean() < 0.6:  # the line every skin tone sits close to on a vectorscope is at about 123 degrees
        out["skin_hue_degrees"] = round(float(np.degrees(np.arctan2(cr[skin].mean(), cb[skin].mean()))), 1)
        out["skin_line_degrees"] = 123
    return out


def scope_image(jpeg: bytes, cwd: Path) -> bytes:
    """Picture, RGB parade, waveform and vectorscope in one image."""
    (cwd / "frame.jpg").write_bytes(jpeg)
    graph = ("[0:v]scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:-1:-1,setsar=1,split=4[a][b][c][d];"
             "[a]format=yuv420p[pic];"
             "[b]format=gbrp,waveform=display=parade:components=7:intensity=0.12:filter=lowpass:graticule=green:flags=numbers+dots,scale=640:360,setsar=1,format=yuv420p[par];"
             "[c]format=yuv444p,waveform=components=1:intensity=0.12:graticule=green:flags=numbers+dots,scale=640:360,setsar=1,format=yuv420p[wav];"
             "[d]format=yuv444p,vectorscope=mode=color3:graticule=color:intensity=0.1,scale=360:360,pad=640:360:-1:-1,setsar=1,format=yuv420p[vec];"
             "[pic][par]hstack[top];[wav][vec]hstack[low];[top][low]vstack")
    run_ffmpeg(["-i", "frame.jpg", "-filter_complex", graph, "-frames:v", "1", "-update", "1", "-q:v", "4", "scopes.jpg"], cwd=cwd)
    return (cwd / "scopes.jpg").read_bytes()


# --------------------------------------------------------------------- sound
def levels(path: Path, cancel: threading.Event | None = None, rate: int = 10) -> np.ndarray:
    """Loudness in dB, `rate` times a second."""
    x = smart.load_audio(path, 8000, cancel)
    hop = 8000 // rate
    x = x[:len(x) // hop * hop].reshape(-1, hop)
    return 20 * np.log10(np.sqrt((x**2).mean(1)) + 1e-5)


def peaks(path: Path, count: int) -> list[int]:
    """Waveform heights 0-100 for drawing."""
    x = np.abs(smart.load_audio(path, 8000))
    if not len(x):
        return []
    edges = np.linspace(0, len(x), min(count, max(1, len(x) // 80)) + 1).astype(int)
    top = np.array([x[a:max(a + 1, b)].max() for a, b in zip(edges, edges[1:])])
    return [int(v) for v in np.minimum(100, np.sqrt(top) * 100)]


def choose_angles(tracks: list[np.ndarray], min_shot: float, reaction_every: float | None, rate: int = 10) -> tuple[list[tuple[float, int]], bool]:
    """(cut times and camera per shot, whether the microphones could tell the speakers apart). tracks: levels per camera on shared time."""
    n = min(len(t) for t in tracks)
    grid = np.stack([t[:n] for t in tracks])
    floor, loud = np.quantile(grid, 0.1, axis=1, keepdims=True), np.quantile(grid, 0.95, axis=1, keepdims=True)
    score = (grid - floor) / np.maximum(6.0, loud - floor)
    width = max(1, int(rate * 0.8))
    smooth = np.stack([np.convolve(s, np.ones(width) / width, "same") for s in score])
    lead = np.sort(smooth, axis=0)
    told_apart = bool(np.mean(lead[-1] - (lead[-2] if len(tracks) > 1 else 0) > 0.15) > 0.3)
    shots: list[tuple[float, int]] = []
    if told_apart:
        now, since = int(smooth[:, :width * 2].mean(1).argmax()), 0
        shots.append((0.0, now))
        for k in range(n):
            best = int(smooth[:, k].argmax())
            if best != now and smooth[best, k] - smooth[now, k] > 0.15 and k - since >= min_shot * rate:
                now, since = best, k
                shots.append((max(0.0, k / rate - 0.2), now))  # cut a touch early, as an editor would
    else:  # the same sound everywhere: change angle at pauses
        mix = grid.max(0)
        quiet = mix < np.quantile(mix, 0.25)
        shots, since, now = [(0.0, 0)], 0, 0
        for k in range(1, n):
            if (k - since >= max(min_shot, 4) * rate and quiet[k]) or k - since >= 15 * rate:
                now, since = (now + 1) % len(tracks), k
                shots.append((k / rate, now))
    if reaction_every and len(tracks) > 1:  # show the listener during a long answer
        out = []
        for (a, cam), b in zip(shots, [s[0] for s in shots[1:]] + [n / rate]):
            out.append((a, cam))
            t = a + reaction_every
            while t + 1.8 + min_shot < b:
                out += [(t, (cam + 1) % len(tracks)), (t + 1.8, cam)]
                t += 1.8 + reaction_every
        shots = out
    return shots, told_apart


def find_moments(speech: list[list[float]], scan: dict[str, Any] | None, level: np.ndarray | None, length: float, rate: int = 10) -> list[dict[str, Any]]:
    """Moments an editor would want to look at: reactions, laughs, emphasis and held beats. They are leads, not decisions."""
    found = []
    edges = [0.0, *[t for s in speech for t in s], length]
    gaps = [(edges[k], edges[k + 1]) for k in range(0, len(edges), 2) if edges[k + 1] - edges[k] >= 0.4]
    talk = np.concatenate([level[int(a * rate):int(b * rate) + 1] for a, b in speech]) if level is not None and speech else None
    usual = float(np.median(talk)) if talk is not None and len(talk) else -30.0
    motion = np.asarray(scan["motion"]) if scan else np.zeros(1)
    calm = max(0.01, float(np.median(motion)) * 2)
    for a, b in gaps:
        sound = level[int(a * rate):max(int(a * rate) + 1, int(b * rate))] if level is not None else np.array([-90.0])
        top = float(sound.max()) if len(sound) else -90.0
        move = float(smart._slice(scan, "motion", a, b).max()) if scan else 0.0
        middle = a > 0.05 and b < length - 0.05
        if top > usual - 6 and b - a >= 0.5:
            found.append({"kind": "laugh, applause or noise", "start": a, "end": b, "strength": round(min(1.0, (top - usual + 12) / 18), 2)})
        elif move > calm and middle:
            found.append({"kind": "silent reaction", "start": a, "end": b, "strength": round(min(1.0, move / (calm * 4)), 2)})
        elif middle and 0.6 <= b - a <= 3:
            found.append({"kind": "held beat", "start": a, "end": b, "strength": 0.3})
    if talk is not None and len(talk):
        bar = float(np.quantile(talk, 0.97))
        for a, b in speech:
            part = level[int(a * rate):int(b * rate) + 1]
            if len(part) and part.max() >= bar and part.max() > usual + 5:
                t = a + int(part.argmax()) / rate
                found.append({"kind": "emphasis", "start": max(0.0, t - 0.5), "end": min(length, t + 0.7), "strength": round(min(1.0, float(part.max() - usual) / 15), 2)})
    return [{**m, "start": round(m["start"], 2), "end": round(m["end"], 2)} for m in sorted(found, key=lambda m: -m["strength"])]


# --------------------------------------------------------------------- story
def script_words(doc: dict[str, Any], transcript: Callable[[str], Any]) -> list[dict[str, Any]]:
    """Every spoken word of the current cut, in order, with its timeline times."""
    out = []
    for row in D.layout(doc):
        c = row["clip"]
        if c["kind"] != "media" or c["muted"] or c["reverse"]:
            continue
        for seg in transcript(c["media_id"]) or []:
            for w in D._words_of(seg):
                if c["in"] <= (w["start"] + w["end"]) / 2 < c["out"]:
                    out.append({"text": w["text"], "start": row["start"] + max(0.0, D._local_at(c, w["start"])), "end": min(row["end"], row["start"] + D._local_at(c, w["end"])),
                                "clip": c["id"], "timed": bool(seg.get("words"))})
    return sorted(out, key=lambda w: w["start"])


def story_notes(doc: dict[str, Any]) -> list[str]:
    """Things a careful editor would question. They may all be deliberate."""
    notes, rows = [], D.layout(doc)
    covers = [(o["start"], o["start"] + o["duration"]) for o in doc["overlays"] if o["fullscreen"]]

    def framing(c: dict[str, Any], last: bool) -> tuple[float, float]:
        z = c.get("zoom") or []
        return (z[-1 if last else 0]["scale"], z[-1 if last else 0]["x"]) if z else (1.0, 0.5)

    for a, b in zip(rows, rows[1:]):
        x, y = a["clip"], b["clip"]
        if x["kind"] != "media" or y["kind"] != "media" or b["overlap"] or any(s <= b["start"] + 0.01 and e > b["start"] + 0.01 for s, e in covers):
            continue
        if x["media_id"] == y["media_id"]:
            skip = abs(y["in"] - x["out"])
            (za, xa), (zb, xb) = framing(x, True), framing(y, False)
            if 0.05 < skip < 20 and abs(za - zb) < 0.07 and abs(xa - xb) < 0.15 and x["speed"] == y["speed"]:
                notes.append(f"Jump cut at {b['start']:.2f}s: the same shot skips {skip:.1f}s with the same framing. Cover it with B-roll, punch in, or keep it if the jump is the style.")
        else:
            sides = [doc["media"][c["media_id"]].get("info", {}).get("side") for c in (x, y)]
            if set(sides) == {"left", "right"}:
                notes.append(f"The cut at {b['start']:.2f}s crosses the 180-degree line, so people will seem to swap direction. Put a neutral shot between them.")
    marks = {m["id"]: m for m in doc["markers"]}
    for m in doc["markers"]:
        if m["kind"] == "payoff":
            setup = marks.get(m.get("link") or "")
            if m.get("link") and setup is None:
                notes.append(f"The payoff \"{m['label']}\" at {m['start']:.1f}s has lost its setup: that footage was cut.")
            elif setup and setup["start"] >= m["start"]:
                notes.append(f"The payoff \"{m['label']}\" at {m['start']:.1f}s now comes before its setup at {setup['start']:.1f}s.")
        if m["kind"] == "setup" and not any(q.get("link") == m["id"] for q in doc["markers"]):
            notes.append(f"The setup \"{m['label']}\" at {m['start']:.1f}s is never paid off.")
    used = {c.get("media_id") for c in doc["clips"]} | {i["media_id"] for i in doc["overlays"] + doc["audio"]}
    for mid in sorted(u for u in used if u):
        info = doc["media"][mid].get("info", {})
        if info.get("source") and not info.get("licence"):
            notes.append(f"{mid} came from {info['source'][:120]} and has no licence noted. Check it may be used, then record it with set_media_info.")
        if (info.get("licence") or "").upper().startswith("CC BY"):
            notes.append(f"{mid} must be credited ({info['licence'][:120]}). get_credits writes the lines to paste under the video.")
        if info.get("ai_generated"):
            notes.append(f"{mid} is AI-generated. Compare its look with view_scopes or match_color, and disclose it where the platform asks.")
    return notes
