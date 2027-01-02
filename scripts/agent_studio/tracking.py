"""Following a thing through a shot: matches its picture frame after frame, and says so when it loses it."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import numpy as np

from .media import SAFE_INPUT, MediaError
from .smart import _pipe

LONGEST = 90.0
LOST = 0.5  # a match below this is a guess


def read_frames(path: Path, start: float, length: float, w: int, h: int, cancel: threading.Event | None = None) -> tuple[np.ndarray, float]:
    """(frames, frames per second), small enough to hold in memory."""
    fps = 15.0 if length <= 30 else 10.0
    sw = 384 if w >= h else 240
    sh = max(2, round(sw * h / w / 2) * 2)
    raw = _pipe(["-ss", f"{start:.4f}", "-t", f"{length:.4f}", *SAFE_INPUT, "-i", str(path), "-map", "0:v:0", "-vf", f"fps={fps:g}:start_time=0,scale={sw}:{sh}:flags=area", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"], cancel)
    frames = np.frombuffer(raw, np.uint8).reshape(-1, sh, sw, 3)
    if not len(frames):
        raise MediaError("There is no picture in that part of the shot.")
    return frames, fps


def _search(frame: np.ndarray, patch: np.ndarray, cx: float, cy: float, reach: float, sizes: tuple[float, ...], scale: float) -> tuple[float, float, float, float] | None:
    """Best (score, x, y, scale) for the patch near cx, cy."""
    import cv2

    H, W = frame.shape[:2]
    best = None
    for s in sizes:
        pw, ph = max(6, round(patch.shape[1] * scale * s)), max(6, round(patch.shape[0] * scale * s))
        if pw >= W or ph >= H:
            continue
        x0, x1 = int(max(0, cx - pw / 2 - reach)), int(min(W, cx + pw / 2 + reach + 1))
        y0, y1 = int(max(0, cy - ph / 2 - reach)), int(min(H, cy + ph / 2 + reach + 1))
        if x1 - x0 < pw or y1 - y0 < ph:
            continue
        found = cv2.matchTemplate(frame[y0:y1, x0:x1], cv2.resize(patch, (pw, ph), interpolation=cv2.INTER_AREA), cv2.TM_CCOEFF_NORMED)
        _, score, _, (mx, my) = cv2.minMaxLoc(found)
        if not np.isfinite(score):
            continue

        def sub(a: float, b: float, c: float) -> float:  # where between pixels the peak really is
            d = a - 2 * b + c
            return float(np.clip(0.5 * (a - c) / d, -0.5, 0.5)) if abs(d) > 1e-9 else 0.0
        dx = sub(found[my, mx - 1], score, found[my, mx + 1]) if 0 < mx < found.shape[1] - 1 else 0.0
        dy = sub(found[my - 1, mx], score, found[my + 1, mx]) if 0 < my < found.shape[0] - 1 else 0.0
        rank = score - 0.015 * abs(s - 1) / 0.05  # only change size for a clearly better match
        if best is None or rank > best[0]:
            best = (rank, score, x0 + mx + dx + pw / 2, y0 + my + dy + ph / 2, scale * s)
    return best[1:] if best else None


def follow(frames: np.ndarray, first: int, box: tuple[float, float, float, float], cancel: threading.Event | None = None) -> dict[int, dict[str, float]]:
    """box is x, y, w, h (0-1, top-left) on frame `first`. Returns {frame: {x, y, scale, score}} with x, y the centre, as far as it could be followed."""
    from .media import Cancelled

    H, W = frames.shape[1:3]
    x0, y0 = max(0, round(box[0] * W)), max(0, round(box[1] * H))
    x1, y1 = min(W, round((box[0] + box[2]) * W)), min(H, round((box[1] + box[3]) * H))
    if x1 - x0 < 6 or y1 - y0 < 6:
        raise MediaError("That box is too small to follow. Draw it around something at least a few percent of the picture wide.")
    master = frames[first][y0:y1, x0:x1].copy()
    if float(master.std(axis=(0, 1)).max()) < 4:
        raise MediaError("There is nothing in that box to recognise; it is one flat colour. Include an edge or some detail.")
    out = {first: {"x": (x0 + x1) / 2 / W, "y": (y0 + y1) / 2 / H, "scale": 1.0, "score": 1.0}}
    for step in (1, -1):
        cx, cy, vx, vy, scale = (x0 + x1) / 2, (y0 + y1) / 2, 0.0, 0.0, 1.0
        recent, base, misses, k = master, 1.0, 0, first + step
        while 0 <= k < len(frames):
            if cancel is not None and cancel.is_set():
                raise Cancelled("Cancelled.")
            reach = max(14.0, 0.09 * W) * (1 + misses)
            hit = _search(frames[k], master, cx + vx, cy + vy, reach, (0.95, 1.0, 1.05), scale)
            if hit is None or hit[0] < 0.75:  # it may have turned: compare with how it looked a moment ago
                late = _search(frames[k], recent, cx + vx, cy + vy, reach, (0.95, 1.0, 1.05), scale / base)
                if late and (hit is None or late[0] > hit[0] + 0.05):
                    hit = (late[0], late[1], late[2], late[3] * base)
            if hit is None or hit[0] < LOST:
                misses += 1
                vx, vy = vx * 0.7, vy * 0.7
                if misses > 5:
                    break
                k += step
                continue
            score, nx, ny, scale = hit
            scale = min(4.0, max(0.25, scale))
            vx, vy = 0.6 * vx + 0.4 * (nx - cx) / (misses + 1), 0.6 * vy + 0.4 * (ny - cy) / (misses + 1)
            cx, cy, misses = nx, ny, 0
            out[k] = {"x": cx / W, "y": cy / H, "scale": scale, "score": round(float(score), 3)}
            if score > 0.8:
                hw, hh = master.shape[1] * scale / 2, master.shape[0] * scale / 2
                a, b, c, d = round(cy - hh), round(cy + hh), round(cx - hw), round(cx + hw)
                if a >= 0 and c >= 0 and b <= H and d <= W and b - a >= 6 and d - c >= 6:
                    recent, base = frames[k][a:b, c:d].copy(), scale
            k += step
    return out


def simplify(points: list[dict[str, Any]], most: int, tolerance: float = 0.003) -> list[dict[str, Any]]:
    """Fewest points that stay within tolerance of the whole path, never more than `most`."""
    if len(points) < 3:
        return points
    rows = np.array([[p["t"], p["x"], p["y"], p.get("scale", 1.0) * 0.15] for p in points])
    if len(rows) >= 5:  # calm the last pixel of jitter
        pad = np.pad(rows[:, 1:], ((1, 1), (0, 0)), "edge")
        rows[1:-1, 1:] = ((pad[:-2] + 2 * pad[1:-1] + pad[2:]) / 4)[1:-1]
    while True:
        keep, stack = {0, len(rows) - 1}, [(0, len(rows) - 1)]
        while stack:
            a, b = stack.pop()
            if b - a < 2:
                continue
            q = ((rows[a + 1:b, 0] - rows[a, 0]) / (rows[b, 0] - rows[a, 0]))[:, None]
            off = np.abs(rows[a + 1:b, 1:] - (rows[a, 1:] + (rows[b, 1:] - rows[a, 1:]) * q)).max(1)
            if off.max() > tolerance:
                m = a + 1 + int(off.argmax())
                keep.add(m)
                stack += [(a, m), (m, b)]
        if len(keep) <= most:
            return [{**points[k], "x": float(rows[k, 1]), "y": float(rows[k, 2]), "scale": float(rows[k, 3] / 0.15)} for k in sorted(keep)]
        tolerance *= 1.4
