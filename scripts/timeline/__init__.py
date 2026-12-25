"""Phase 4.10 — Deterministic Non-Destructive Timeline Execution Engine.

Uses exact rational (`fractions.Fraction`) arithmetic with half-open intervals
`[start, end)` to prevent accumulated floating-point drift across edits, mixed
frame rates, and repeated source occurrences. Never modifies raw/ media.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any

TIMELINE_SCHEMA_VERSION = "1.0.0"


def to_frac(val: float | int | str | Fraction) -> Fraction:
    """Convert numeric or string timestamp into an exact bounded Fraction."""
    if isinstance(val, Fraction):
        return val
    if isinstance(val, int):
        return Fraction(val, 1)
    if isinstance(val, str):
        return Fraction(val)
    return Fraction(round(float(val) * 1_000_000), 1_000_000)


def frac_to_float(val: Fraction, digits: int = 6) -> float:
    return round(float(val), digits)


def frac_to_str(val: Fraction) -> str:
    return f"{val.numerator}/{val.denominator}"


def interval_overlaps(a0: Fraction, a1: Fraction, b0: Fraction, b1: Fraction) -> bool:
    """Half-open interval overlap check for [a0, a1) and [b0, b1)."""
    return max(a0, b0) < min(a1, b1)


def merge_intervals(intervals: list[tuple[Fraction, Fraction]]) -> list[tuple[Fraction, Fraction]]:
    """Merge overlapping or adjacent half-open intervals deterministically."""
    cleaned = sorted(((s, e) for s, e in intervals if e > s), key=lambda x: (x[0], x[1]))
    if not cleaned:
        return []
    merged: list[tuple[Fraction, Fraction]] = [cleaned[0]]
    for s, e in cleaned[1:]:
        ps, pe = merged[-1]
        if s <= pe:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def format_ts(seconds: float | Fraction) -> str:
    val = float(seconds)
    total_ms = max(0, int(round(val * 1000)))
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"
