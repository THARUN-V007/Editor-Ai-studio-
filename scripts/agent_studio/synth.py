"""Sound effects and background music made from scratch with arithmetic: no samples, no model, no licence to check."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import numpy as np

SR = 48000


def _t(seconds: float) -> np.ndarray:
    return np.arange(max(1, int(seconds * SR))) / SR


def _sweep(f0: float, f1: float, seconds: float, curve: float = 1.0) -> np.ndarray:
    """A sine gliding from f0 to f1."""
    t = _t(seconds)
    f = f0 * (f1 / f0) ** ((t / seconds) ** curve)
    return np.sin(2 * np.pi * np.cumsum(f) / SR)


def _band(seconds: float, centre: Callable[[np.ndarray], np.ndarray], width: float, seed: int = 1) -> np.ndarray:
    """Noise whose pitch follows centre(progress 0-1); width is in octaves."""
    from scipy.signal import istft, stft

    count = len(_t(seconds))
    f, t, z = stft(np.random.default_rng(seed).standard_normal(count + 4096), SR, nperseg=1024)
    mid = np.maximum(20.0, centre(np.clip(t / seconds, 0, 1)))
    z *= np.exp(-0.5 * (np.log2(np.maximum(f, 1)[:, None] / mid) / width) ** 2)
    return _peak(istft(z, SR, nperseg=1024)[1][:count])


def _peak(x: np.ndarray, top: float = 1.0) -> np.ndarray:
    return x * (top / max(1e-9, float(np.abs(x).max())))


def _decay(seconds: float, half: float) -> np.ndarray:
    return 0.5 ** (_t(seconds) / half)


def _put(out: np.ndarray, x: np.ndarray, at: float, gain: float = 1.0) -> None:
    i = int(at * SR)
    if 0 <= i < len(out):
        part = x[:len(out) - i]
        out[i:i + len(part)] += part * gain


def _room(x: np.ndarray, seconds: float, wet: float, seed: int = 5) -> np.ndarray:
    """Reverb, different on each side so it sounds wide. Takes one or two channels, returns two."""
    from scipy.signal import fftconvolve

    x = np.stack([x, x], 1) if x.ndim == 1 else x
    rng, t = np.random.default_rng(seed), _t(seconds)
    tail = rng.standard_normal((len(t), 2)) * (10 ** (-3 * t / seconds))[:, None]
    tail = np.cumsum(tail, 0) * 0.02 + tail * 0.3  # darker than plain noise
    tail -= tail.mean(0)
    tail /= np.sqrt((tail**2).sum(0))
    return x + np.stack([fftconvolve(x[:, c], tail[:, c])[:len(x)] for c in (0, 1)], 1) * wet


def _partials(f: float, seconds: float, levels: list[float], half: float, spread: float = 0.0) -> np.ndarray:
    t, out = _t(seconds), 0.0
    for h, level in enumerate(levels, 1):
        if f * h < SR * 0.42:
            out = out + level * np.sin(2 * np.pi * f * h * (1 + spread * h * h) * t) * 0.5 ** (t * h**0.7 / half)
    return out


# --------------------------------------------------------------------- sound effects
def _whoosh(d, low=300, high=5000):
    p = _t(d) / d
    return _band(d, lambda q: low * (high / low) ** np.sin(np.pi * q), 0.8) * np.sin(np.pi * p) ** 2.2


def _impact(d, depth=42):
    out = _sweep(depth * 4, depth, d, 0.25) * _decay(d, d * 0.16)
    _put(out, _band(min(d, 0.5), lambda q: 1800 * (1 - q) + 200, 1.4) * _decay(min(d, 0.5), 0.05), 0, 0.7)
    return np.tanh(out * 1.8)


def _bell(d, notes, gap=0.0):
    out = np.zeros(len(_t(d)))
    for k, f in enumerate(notes):
        _put(out, _partials(f, max(0.05, d - k * gap), [1, 0.35, 0.22, 0.1, 0.06], d * 0.22, 0.0007), k * gap)
    return out


def _clicks(d, rate, centre, seed=3, steady=False):
    rng, out, at = np.random.default_rng(seed), np.zeros(len(_t(d))), 0.01
    ticks = [_band(0.03, lambda q, f=centre * rng.uniform(0.75, 1.3): np.full_like(q, f), 0.7, seed + k) * _decay(0.03, 0.004) for k in range(12)]
    while at < d - 0.03:
        _put(out, ticks[rng.integers(12)], at, rng.uniform(0.5, 1))
        at += 1 / rate if steady else rng.uniform(0.5, 1.6) / rate
    return out


def _glitch(d):
    rng, out = np.random.default_rng(4), np.zeros(len(_t(d)))
    at = 0.0
    while at < d:
        n = rng.uniform(0.015, 0.07)
        x = np.sign(np.sin(2 * np.pi * rng.choice([90, 180, 440, 1200, 3100]) * _t(n))) if rng.random() < 0.6 else rng.standard_normal(len(_t(n)))
        _put(out, x * rng.uniform(0.2, 0.8), at)
        at += n * rng.choice([1, 1, 2])
    return out


def _heartbeat(d):
    out, thump = np.zeros(len(_t(d))), _sweep(90, 42, 0.22, 0.5) * _decay(0.22, 0.05)
    for k in range(int(d / 0.9) + 1):
        _put(out, thump, k * 0.9)
        _put(out, thump, k * 0.9 + 0.26, 0.7)
    return out


def _steady(d, centre, width, wobble=0.25, seed=2):
    t = _t(d)
    return _band(d, lambda q: np.full_like(q, centre), width, seed) * (1 - wobble + wobble * np.sin(2 * np.pi * t * 0.31) * np.sin(2 * np.pi * t * 0.13))


# name: (what it is, usual seconds, maker, reverb share)
def _buzz(f: np.ndarray | float, d: float, bright: float = 12) -> np.ndarray:
    """A brassy or reedy tone: many harmonics that follow f."""
    phase = 2 * np.pi * np.cumsum(np.broadcast_to(f, len(_t(d)))) / SR
    return sum(np.sin(phase * h) * np.exp(-h / bright * 2.2) for h in range(1, 15))


def _gate(d: float, rise: float = 0.01, fall: float = 0.04) -> np.ndarray:
    t = _t(d)
    return np.clip(np.minimum(t / rise, (d - t) / fall), 0, 1)


def _crickets(d):
    t = _t(d)
    chirp = (np.sin(2 * np.pi * 27 * t) > 0) * ((t % 1.1) < 0.42) * np.sin(np.pi * np.clip((t % 1.1) / 0.42, 0, 1))
    return np.sin(2 * np.pi * 4300 * t) * chirp + 0.35 * np.sin(2 * np.pi * 3650 * t) * (np.sin(2 * np.pi * 21 * t) > 0) * ((t % 1.7) < 0.5)


def _scratch(d):
    out = np.zeros(len(_t(d)))
    for at, f0, f1, size in ((0, 500, 4200, 0.16), (0.17, 3600, 350, 0.3), (0.48, 900, 160, 0.3)):
        if at < d:
            _put(out, _band(size, lambda q, a=f0, b=f1: a * (b / a) ** q, 0.35) * _gate(size) + 0.3 * _sweep(f0 * 0.6, f1 * 0.6, size) * _gate(size), at)
    return out


def _airhorn(d):
    out = np.zeros(len(_t(d)))
    for at, size in ((0, 0.16), (0.2, 0.16), (0.4, d - 0.4)):
        if size > 0.05:
            drop = 1 - 0.06 * np.clip((_t(size) - size + 0.25) / 0.25, 0, 1)
            _put(out, np.tanh(1.4 * (_buzz(466 * drop, size, 16) + _buzz(588 * drop, size, 16))) * _gate(size, 0.012, 0.05), at)
    return out


def _trombone(d):
    out, each = np.zeros(len(_t(d))), d / 5.5
    for k, note in enumerate((58, 57, 56, 55)):
        size = each * (2.5 if k == 3 else 0.92)
        t = _t(size)
        f = 440 * 2 ** ((note - 69) / 12) * (1 + (0.022 if k == 3 else 0.006) * np.sin(2 * np.pi * 5.6 * t) * np.clip(t / 0.25, 0, 1)) * (1 - 0.04 * (t / size) ** 3)
        _put(out, _buzz(f, size, 7) * _gate(size, 0.04, 0.1), k * each)
    return out


def _rimshot(d):
    out = np.zeros(len(_t(d)))
    for at, f in ((0, 190), (0.16, 150)):
        _put(out, _sweep(f * 1.4, f, 0.16, 0.4) * _decay(0.16, 0.03) + 0.4 * _band(0.16, lambda q: 2500 + 0 * q, 1) * _decay(0.16, 0.015), at)
    if d > 0.5:
        _put(out, _band(d - 0.45, lambda q: 7500 + 0 * q, 0.7, 4) * _decay(d - 0.45, 0.16), 0.45, 0.8)
    return out


def _applause(d):
    rng, out = np.random.default_rng(8), np.zeros(len(_t(d)))
    claps = [_band(0.045, lambda q, f=f: f + 0 * q, 0.9, int(f)) * _decay(0.045, 0.006) for f in (900, 1150, 1400, 1750, 2100, 1250)]
    for at in rng.uniform(0, d, int(110 * d)):
        _put(out, claps[rng.integers(6)], at, rng.uniform(0.2, 1))
    return out * np.minimum(1, np.minimum(_t(d) / 0.5, (d - _t(d)) / min(1.2, d / 2)))


def _dun(d):
    out = np.zeros(len(_t(d)))
    for at, root, size in ((0, 51, 0.32), (0.36, 49, 0.32), (0.72, 45, d - 0.72)):
        if size > 0.05:
            for step in (0, 6, 12, 15):
                f = 440 * 2 ** ((root + step - 69) / 12)
                _put(out, _buzz(f * (1 + 0.004 * np.sin(2 * np.pi * 5 * _t(size))), size, 9) * _decay(size, size * 0.45) * _gate(size, 0.008), at)
    return out


SOUNDS: dict[str, tuple[str, float, Callable[[float], np.ndarray], float]] = {
    "whoosh": ("something flies past; for transitions", 0.6, _whoosh, 0.15),
    "swish": ("short light whoosh; for titles sliding in", 0.28, lambda d: _whoosh(d, 1500, 9000), 0.05),
    "riser": ("tension climbing to a reveal", 3.0, lambda d: (0.6 * _band(d, lambda q: 200 * 40**q, 0.6) + 0.4 * _sweep(110, 880, d)) * (_t(d) / d) ** 2, 0.3),
    "downer": ("energy falling away", 1.8, lambda d: (0.5 * _band(d, lambda q: 7000 * 0.02**q, 0.7) + 0.5 * _sweep(600, 50, d)) * (1 - _t(d) / d), 0.3),
    "impact": ("deep hit; for a big reveal or title", 1.6, _impact, 0.35),
    "boom": ("long sub drop", 2.5, lambda d: np.tanh(2 * _sweep(95, 28, d, 0.5) * _decay(d, d * 0.3)), 0.2),
    "pop": ("bubble pop; for things appearing", 0.14, lambda d: _sweep(320, 1100, d, 0.6) * _decay(d, 0.025), 0),
    "click": ("mouse click", 0.06, lambda d: _clicks(d, 1 / d, 3200), 0),
    "tick": ("one clock tick", 0.08, lambda d: _partials(2100, d, [1, 0.5, 0.3], 0.008), 0),
    "ding": ("single bell; for a fact or a point", 1.4, lambda d: _bell(d, [1318.5]), 0.15),
    "success": ("rising chime; for something done right", 1.3, lambda d: _bell(d, [783.99, 987.77, 1174.66, 1567.98], 0.08), 0.2),
    "error": ("low double buzz; for something wrong", 0.45, lambda d: np.tanh(3 * _sweep(150, 148, d)) * ((_t(d) / d % 0.5) < 0.38), 0),
    "coin": ("game coin", 0.5, lambda d: _bell(d, [987.77, 1318.5], 0.07), 0),
    "sparkle": ("magic dust", 1.6, lambda d: _bell(d, [2093 * 2 ** (k / 12) for k in (0, 4, 7, 12, 9, 16, 14, 19, 24)], 0.07), 0.4),
    "glitch": ("digital stutter", 0.5, _glitch, 0),
    "typing": ("keyboard; for text being typed", 2.0, lambda d: _clicks(d, 9, 2600), 0.03),
    "clock": ("steady ticking; for waiting or pressure", 4.0, lambda d: _clicks(d, 2, 3000, steady=True), 0.1),
    "heartbeat": ("for suspense", 3.6, _heartbeat, 0.1),
    "shutter": ("camera", 0.22, lambda d: _clicks(d, 11, 2400, 8, True), 0.05),
    "tape_stop": ("machine slowing to a stop", 1.0, lambda d: np.tanh(2 * _sweep(420, 25, d, 1.5)) * np.linspace(1, 0.2, len(_t(d))), 0),
    "laser": ("toy laser", 0.35, lambda d: _sweep(2600, 180, d, 0.6) * _decay(d, 0.1), 0.1),
    "drum_roll": ("before a result", 2.5, lambda d: _clicks(d, 26, 420) * (0.35 + 0.65 * _t(d) / d), 0.2),
    "rain": ("steady rain", 10.0, lambda d: 0.6 * _steady(d, 5200, 1.1, 0.08) + 0.35 * _clicks(d, 40, 5000), 0.1),
    "wind": ("slow wind", 10.0, lambda d: _steady(d, 420, 0.55, 0.45), 0.2),
    "waves": ("sea rolling in", 12.0, lambda d: _steady(d, 1100, 1.6, 0) * (0.25 + 0.75 * np.sin(np.pi * _t(d) / 6) ** 4), 0.1),
    "vinyl": ("record crackle under nostalgic pictures", 8.0, lambda d: 0.5 * _clicks(d, 14, 3600) + 0.12 * _steady(d, 2500, 1.5, 0), 0),
    "crickets": ("nobody laughed; for an awkward silence", 3.0, _crickets, 0.1),
    "record_scratch": ("needle ripped off a record; everything stops", 0.8, _scratch, 0.03),
    "airhorn": ("three blasts; for hype", 1.5, _airhorn, 0.15),
    "boing": ("rubber spring; for something silly", 0.8, lambda d: np.sin(2 * np.pi * np.cumsum(170 + 190 * _t(d) / d + 75 * np.exp(-3 * _t(d)) * np.sin(2 * np.pi * 17 * _t(d))) / SR) * _decay(d, d * 0.28), 0.03),
    "sad_trombone": ("wah wah wah waaah; for a failure", 3.0, _trombone, 0.12),
    "rimshot": ("ba-dum tss; after a bad joke", 1.3, _rimshot, 0.1),
    "bleep": ("censor tone", 0.5, lambda d: np.sin(2 * np.pi * 1000 * _t(d)), 0),
    "applause": ("a crowd clapping", 3.5, _applause, 0.2),
    "slide_whistle": ("something falling, cartoon style", 1.0, lambda d: _sweep(1900, 380, d) * (1 + 0.15 * np.sin(2 * np.pi * 7 * _t(d))) * _gate(d, 0.03, 0.08), 0.05),
    "quack": ("a duck", 0.3, lambda d: _band(d, lambda q: 1150 - 300 * q, 0.5) * 0.25 + _buzz(310 - 90 * _t(d) / d, d, 22) * _gate(d, 0.015, 0.12) * 0.25, 0),
    "dun_dun_dun": ("dramatic sting; for mock suspense", 2.6, _dun, 0.3),
    "magic": ("upward shimmer; for a transformation", 1.4, lambda d: _bell(d, [1046.5 * 2 ** (k / 6) for k in range(12)], 0.06), 0.4),
}


def make_sound(kind: str, seconds: float | None = None, pitch: float = 0) -> np.ndarray:
    """Stereo samples between -1 and 1. pitch is in semitones."""
    _, usual, maker, wet = SOUNDS[kind]
    length = seconds or usual
    ratio = 2 ** (pitch / 12)
    x = np.asarray(maker(length * ratio), float)
    if pitch:
        x = np.interp(np.arange(int(length * SR)) * ratio, np.arange(len(x)), x, right=0.0)
    x = np.concatenate([x, np.zeros(int(0.6 * wet * 3 * SR))]) if wet else x
    x = _room(x, 0.4 + wet * 3, wet) if wet else np.stack([x, x], 1)
    edge = min(len(x) // 4, int(0.004 * SR))
    x[:edge] *= np.linspace(0, 1, edge)[:, None]
    x[-edge:] *= np.linspace(1, 0, edge)[:, None]
    return _peak(x, 0.7)


# --------------------------------------------------------------------- music
MAJOR, MINOR, DORIAN = (0, 2, 4, 5, 7, 9, 11), (0, 2, 3, 5, 7, 8, 10), (0, 2, 3, 5, 7, 9, 10)
# chords are scale steps; drums name a pattern; lead is the instrument of the tune
MOODS: dict[str, dict[str, Any]] = {
    "upbeat": {"about": "bright and quick, for vlogs and product clips", "bpm": 118, "scale": MAJOR, "root": 48, "chords": (0, 4, 5, 3), "drums": "four", "bed": "pluck", "lead": "bell", "swing": 0},
    "corporate": {"about": "clean and hopeful, for explainers", "bpm": 104, "scale": MAJOR, "root": 50, "chords": (0, 5, 3, 4), "drums": "soft", "bed": "piano", "lead": "pluck", "swing": 0},
    "happy": {"about": "playful, for family and food", "bpm": 126, "scale": MAJOR, "root": 53, "chords": (0, 3, 4, 3), "drums": "clap", "bed": "pluck", "lead": "pluck", "swing": 0.12},
    "lofi": {"about": "relaxed beat, for study, talk and slow days", "bpm": 78, "scale": DORIAN, "root": 50, "chords": (0, 3, 6, 4), "drums": "lazy", "bed": "keys", "lead": "keys", "swing": 0.18, "sevenths": True},
    "calm": {"about": "soft piano and air, for stories and nature", "bpm": 70, "scale": MAJOR, "root": 48, "chords": (0, 5, 3, 0), "drums": None, "bed": "piano", "lead": "piano", "swing": 0},
    "ambient": {"about": "slow clouds of sound, stays out of the way", "bpm": 60, "scale": MAJOR, "root": 45, "chords": (0, 3, 5, 3), "drums": None, "bed": None, "lead": None, "swing": 0},
    "cinematic": {"about": "slow build with weight, for trailers and openings", "bpm": 84, "scale": MINOR, "root": 45, "chords": (0, 5, 2, 6), "drums": "epic", "bed": "strings", "lead": "piano", "swing": 0},
    "epic": {"about": "large and driving, for sport and big moments", "bpm": 132, "scale": MINOR, "root": 45, "chords": (0, 5, 6, 0), "drums": "epic", "bed": "strings", "lead": "brass", "swing": 0},
    "tense": {"about": "pulsing and uneasy, for mystery and problems", "bpm": 100, "scale": MINOR, "root": 43, "chords": (0, 0, 5, 0), "drums": "pulse", "bed": "strings", "lead": None, "swing": 0},
    "sad": {"about": "sparse piano, for loss and reflection", "bpm": 64, "scale": MINOR, "root": 45, "chords": (0, 5, 3, 4), "drums": None, "bed": "piano", "lead": "piano", "swing": 0},
    "hiphop": {"about": "heavy beat, for street and fashion", "bpm": 88, "scale": MINOR, "root": 43, "chords": (0, 0, 5, 6), "drums": "trap", "bed": "keys", "lead": "bell", "swing": 0.08},
    "synthwave": {"about": "eighties drive, for tech and night scenes", "bpm": 108, "scale": MINOR, "root": 45, "chords": (0, 5, 2, 6), "drums": "four", "bed": "arp", "lead": "brass", "swing": 0},
    "kuthu": {"about": "fast Tamil street beat with thavil-like drums, for hero entries, dance and festivals", "bpm": 150, "scale": MINOR, "root": 45, "chords": (0, 0, 5, 6), "drums": "kuthu", "bed": "pluck", "lead": "brass", "swing": 0},
}
# sixteen steps to a bar: kick, snare, hat
DRUMS = {
    "four": ("x...x...x...x...", "....x.......x...", "..x...x...x...x."), "soft": ("x.......x.x.....", "....x.......x...", "x.x.x.x.x.x.x.x."),
    "clap": ("x...x...x...x...", "....x.......x..x", "..x...x...x...x."), "lazy": ("x......x..x.....", "....x.......x...", "x.x.x.x.x.x.x.xx"),
    "epic": ("x.....x.x.....x.", "........x.......", "................"), "pulse": ("x...............", "................", "x.x.x.x.x.x.x.x."),
    "kuthu": ("x..x..x.x..x..x.", "..x..x....x..x.x", "x.xxx.xxx.xxx.xx"),
    "trap": ("x......x..x.....", "........x.......", "x.x.xxx.x.x.x.xx"),
}


def _hz(note: float) -> float:
    return 440 * 2 ** ((note - 69) / 12)


@lru_cache(maxsize=800)
def _play(instrument: str, note: int, seconds: float) -> np.ndarray:
    f, t = _hz(note), _t(seconds)
    if instrument == "piano":
        x = _partials(f, seconds, [1, 0.5, 0.28, 0.16, 0.09, 0.05], 0.9 * (262 / f) ** 0.4, 0.0002)
    elif instrument == "pluck":
        x = _partials(f, seconds, [1, 0.6, 0.45, 0.3, 0.2, 0.12, 0.08], 0.22)
    elif instrument == "bell":
        x = _partials(f, seconds, [1, 0.1, 0.35, 0.05, 0.16], 0.5, 0.001)
    elif instrument == "keys":  # soft electric piano with a slow tremble
        x = np.sin(2 * np.pi * f * t + 1.1 * np.sin(2 * np.pi * f * t) * 0.5 ** (t / 0.35)) * 0.5 ** (t / 0.9) * (1 + 0.12 * np.sin(2 * np.pi * 4.6 * t))
    elif instrument == "arp":
        x = _partials(f, seconds, [1 / h for h in range(1, 12)], 0.12)
    else:  # held sounds: pad, strings, brass, bass
        top = {"pad": 6, "strings": 14, "brass": 16, "bass": 4}[instrument]
        roll = {"pad": 2.0, "strings": 1.25, "brass": 1.1, "bass": 1.4}[instrument]
        x = np.zeros(len(t))
        for shift in ((0.0,) if instrument == "bass" else (-0.004, 0.0, 0.0035)):
            for h in range(1, top + 1):
                if f * h < 15000:
                    x += h**-roll * np.sin(2 * np.pi * f * (1 + shift) * h * t + h * 1.7 + shift * 900)
        rise = min(seconds / 3, {"pad": 0.7, "strings": 0.18, "brass": 0.05, "bass": 0.01}[instrument])
        x *= np.clip(t / rise, 0, 1)
    edge = np.clip((seconds - t) / min(0.08, seconds / 4), 0, 1) * np.clip(t / 0.003, 0, 1)
    return _peak(x) * edge


@lru_cache(maxsize=8)
def _drum(kind: str) -> np.ndarray:
    if kind == "kick":
        return np.tanh(1.6 * _sweep(150, 46, 0.35, 0.35) * _decay(0.35, 0.09))
    if kind == "taiko":
        return _peak(np.tanh(2 * _sweep(130, 52, 1.1, 0.3) * _decay(1.1, 0.2)) + 0.3 * np.pad(_band(0.2, lambda q: 700 - 400 * q, 0.9) * _decay(0.2, 0.03), (0, len(_t(1.1)) - len(_t(0.2)))))
    if kind == "thavil":  # a tight skin: a short bend down and a slap
        return _peak(_sweep(420, 210, 0.2, 0.3) * _decay(0.2, 0.05) + 0.45 * _band(0.2, lambda q: np.full_like(q, 1900), 1.1) * _decay(0.2, 0.018))
    if kind == "snare":
        return _peak(_band(0.24, lambda q: np.full_like(q, 2800), 1.3) * _decay(0.24, 0.045) + 0.5 * _sweep(230, 170, 0.24) * _decay(0.24, 0.03))
    return _band(0.07, lambda q: np.full_like(q, 9500), 0.5) * _decay(0.07, 0.012)


def make_song(mood: str, seconds: float, bpm: float | None = None, energy: float = 0.6, seed: int = 1) -> tuple[np.ndarray, dict[str, Any]]:
    """A piece that fills `seconds` exactly and ends on its last chord. Returns stereo samples and its beats and sections."""
    m, rng = MOODS[mood], np.random.default_rng([seed, *mood.encode()])
    tail = min(3.0, seconds * 0.2)
    bars = max(1, round((seconds - tail) * (bpm or m["bpm"]) / 240))
    bar = (seconds - tail) / bars  # the tempo bends a little so the last bar ends where the film does
    step = bar / 16
    tracks = {k: np.zeros(len(_t(seconds + 0.01))) for k in ("pad", "bed", "bass", "lead", "drums")}

    def level(k: int) -> tuple[str, float]:
        """Which part of the piece bar k belongs to, and how full it is."""
        p = k / bars
        if bars < 6:
            return "main", 0.9
        if p < 0.15:
            return "intro", 0.35
        if p < 0.3:
            return "build", 0.65
        if bars >= 16 and 0.58 <= p < 0.7:
            return "break", 0.4
        if p >= 0.92 and bars >= 12:
            return "outro", 0.45
        return "main", 1.0

    def pitch(degree: int, octave: int = 0) -> int:
        return m["root"] + 12 * (octave + degree // 7) + m["scale"][degree % 7]

    motif = [(int(s), int(d)) for s, d in zip(sorted(rng.choice(16, size=5, replace=False)), rng.choice([0, 1, 2, 4, 5, 7], size=5))]
    sections: list[dict[str, Any]] = []
    for k in range(bars):
        name, full = level(k)
        if not sections or sections[-1]["name"] != name:
            sections.append({"name": name, "start": round(k * bar, 3)})
        at, chord = k * bar, m["chords"][k % len(m["chords"])]
        notes = [chord, chord + 2, chord + 4] + ([chord + 6] if m.get("sevenths") else [])
        for d in notes:
            _put(tracks["pad"], _play("pad", pitch(d, 1), round(bar * 1.12, 3)), at, 0.33)
            if m["bed"] == "strings" and full > 0.5:
                _put(tracks["bed"], _play("strings", pitch(d, 1), round(bar, 3)), at, 0.16)
        if m["bed"] == "strings" and full > 0.6:  # short driving strokes
            for s in range(0, 16, 2):
                _put(tracks["bed"], _play("strings", pitch(chord, 1), round(step * 1.3, 3)), at + s * step, 0.34 if s % 8 == 0 else 0.2)
        elif m["bed"] and m["bed"] != "strings":
            order = {"piano": (0, 2, 1, 2, 3, 2, 1, 2), "pluck": (0, 1, 2, 1, 3, 2, 1, 2), "arp": (0, 1, 2, 3) * 4, "keys": (0,)}[m["bed"]]
            if m["bed"] == "keys":
                for s in (0, 7) if full > 0.5 else (0,):
                    for d in notes:
                        _put(tracks["bed"], _play("keys", pitch(d, 1), round(step * 8, 3)), at + s * step, 0.3)
            else:
                every = 16 // len(order)
                for j, i in enumerate(order):
                    if full < 0.5 and j % 2:
                        continue
                    _put(tracks["bed"], _play(m["bed"], pitch(chord + 2 * i if i < 3 else chord + 7, 1), round(step * every * 2.5, 3)), at + (j * every + (m["swing"] * every if j % 2 else 0)) * step, 0.3 if j % 4 == 0 else 0.22)
        if full > 0.5:
            driving = m["drums"] in ("four", "pulse", "epic")
            for s in (range(0, 16, 2) if driving and energy > 0.4 else (0, 10)):
                _put(tracks["bass"], _play("bass", pitch(chord, -1), round(step * (1.8 if driving else 5), 3)), at + s * step, 0.5)
        if m["lead"] and name == "main" and (k // 2) % 2 == 0:
            for s, d in motif[: 3 + round(2 * energy)]:
                shift = int(rng.choice([0, 0, 0, 1, -1]))
                _put(tracks["lead"], _play(m["lead"], pitch(chord + d + shift, 2), round(step * 5, 3)), at + (s + m["swing"] * (s % 2)) * step, 0.3)
        if m["drums"] and (full > 0.6 or (m["drums"] == "pulse" and full > 0.3)):
            kick, snare, hat = DRUMS[m["drums"]]
            big = "taiko" if m["drums"] == "epic" else "kick"
            for s in range(16):
                late = m["swing"] * step * (s % 2)
                if kick[s] == "x":
                    _put(tracks["drums"], _drum(big), at + s * step, 0.9)
                if snare[s] == "x" and full > 0.6:
                    _put(tracks["drums"], _drum("taiko" if big == "taiko" else "thavil" if m["drums"] == "kuthu" else "snare"), at + s * step + late, 0.55)
                if hat[s] == "x" and energy > 0.25:
                    _put(tracks["drums"], _drum("hat"), at + s * step + late, 0.16 * (1 if s % 4 == 0 else 0.6))
            following = level(k + 1)[0] if k + 1 < bars else "end"
            if following != name:  # a fill leads into the next part
                for s in range(8 if energy > 0.5 else 12, 16):
                    _put(tracks["drums"], _drum("taiko" if big == "taiko" else "snare"), at + s * step, 0.15 + 0.03 * s)
    end, last = bars * bar, m["chords"][0]
    for d in (last, last + 2, last + 4, last + 7):
        _put(tracks["pad"], _play("pad", pitch(d, 1), round(tail, 3)), end, 0.33)
        _put(tracks["bed"], _play("piano" if m["bed"] in (None, "strings", "arp") else m["bed"], pitch(d, 1), round(tail, 3)), end, 0.3)
    if m["drums"]:
        _put(tracks["drums"], _drum("taiko" if m["drums"] == "epic" else "kick"), end, 0.9)
    gain = {"pad": 0.5, "bed": 0.8, "bass": 0.55, "lead": 0.65, "drums": 0.45 + 0.5 * energy}
    wide = np.zeros((len(tracks["pad"]), 2))
    for name, x in tracks.items():
        pan = {"bed": 0.42, "lead": 0.58}.get(name, 0.5)
        wide += np.stack([x * (1 - pan), x * pan], 1) * 2 * gain[name] * (0.25 if name in ("drums", "bass") else 1)
    wide = _room(wide, 1.8 if m["drums"] else 2.8, 0.22 if m["drums"] else 0.4)
    wide += np.stack([tracks["drums"] * gain["drums"] + tracks["bass"] * gain["bass"]] * 2, 1) * 0.75
    fade = int(min(tail * 0.6, 1.5) * SR)
    wide = wide[:len(_t(seconds))]
    wide[-fade:] *= np.linspace(1, 0, fade)[:, None] ** 1.5
    wide = np.tanh(_peak(wide, 1.4)) * 0.8
    beats = [round(k * bar / 4, 3) for k in range(bars * 4 + 1)]
    return wide, {"bpm": round(240 / bar, 2), "beats": beats, "bars": [round(k * bar, 3) for k in range(bars + 1)], "sections": sections}


def save_wav(path: Path, x: np.ndarray) -> None:
    import wave

    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
