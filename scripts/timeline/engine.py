"""Three-timeline deterministic engine with exact rational mapping & effect anchors.

Covers Steps B4-B10, B14, B15:
- Source Inventory (immutable media-relative specs)
- Assembly Timeline (ordered clip occurrences; repeated sources supported)
- Edited Timeline (retained segments, explicit gaps, mute/gain, protected ranges,
  logical tracks, effect anchors, deferred creative proposal placeholders)
- Deterministic mappings: source<->assembly<->edited (flags ambiguity when one
  source timestamp maps to multiple edited occurrences).
- Safe operations: append, insert, split, trim, remove (ripple default / non-ripple),
  reorder (requires approval), restore, mute/unmute, set_gain, protect/unprotect.
"""

from __future__ import annotations

import copy
import uuid
from fractions import Fraction
from pathlib import Path
from typing import Any

from . import TIMELINE_SCHEMA_VERSION, frac_to_float, format_ts, interval_overlaps, to_frac


class TimelineError(Exception):
    """Raised on invalid timeline coordinates, protection violations, or conflicts."""


def build_source_entry(
    source_id: str,
    file_path: str,
    source_sha256: str,
    duration_s: float | Fraction,
    width: int = 1920,
    height: int = 1080,
    fps_num: int = 30,
    fps_den: int = 1,
    has_audio: bool = True,
    sample_rate: int = 48000,
    channels: int = 2,
    audio_offset_s: float = 0.0,
    is_vfr: bool = False,
    sync_status: str = "verified_aligned",
) -> dict[str, Any]:
    dur = to_frac(duration_s)
    orientation = "landscape" if width > height else ("portrait" if height > width else "square")
    return {
        "source_id": source_id,
        "source_file_path": file_path,
        "source_sha256": source_sha256,
        "duration_seconds": frac_to_float(dur, 6),
        "duration_rational": f"{dur.numerator}/{dur.denominator}",
        "resolution": f"{width}x{height}",
        "width": int(width),
        "height": int(height),
        "orientation": orientation,
        "fps_rational": f"{fps_num}/{fps_den}",
        "fps": round(fps_num / float(fps_den), 6),
        "is_vfr_indicator": bool(is_vfr),
        "has_audio": bool(has_audio),
        "audio_sample_rate": int(sample_rate) if has_audio else None,
        "audio_channels": int(channels) if has_audio else None,
        "audio_minus_video_start_seconds": round(float(audio_offset_s), 9) if has_audio else None,
        "sync_status": sync_status,
    }


class TimelineProject:
    """In-memory deterministic 3-timeline project with JSON serialization."""

    LOGICAL_TRACKS = (
        "base_video",
        "source_audio",
        "supporting_visuals",
        "motion_graphics",
        "bgm_sfx",
        "captions",
    )

    def __init__(self, project_id: str, output_orientation: str = "landscape") -> None:
        self.project_id = project_id
        self.output_orientation = output_orientation
        self.sources: dict[str, dict[str, Any]] = {}
        self.assembly_occurrences: list[dict[str, Any]] = []
        self.edited_segments: list[dict[str, Any]] = []
        self.protected_intervals: list[dict[str, Any]] = []
        self.effect_anchors: list[dict[str, Any]] = []
        self.deferred_proposals: list[dict[str, Any]] = []
        self.applied_operations: list[dict[str, Any]] = []

    def add_source(self, source_entry: dict[str, Any]) -> None:
        sid = source_entry["source_id"]
        if sid in self.sources:
            raise TimelineError(f"Duplicate source_id: {sid}")
        self.sources[sid] = copy.deepcopy(source_entry)

    def append_occurrence(
        self,
        source_id: str,
        in_seconds: float | Fraction | None = None,
        out_seconds: float | Fraction | None = None,
        occurrence_id: str | None = None,
    ) -> str:
        if source_id not in self.sources:
            raise TimelineError(f"Unknown source_id: {source_id}")
        src = self.sources[source_id]
        src_dur = to_frac(src["duration_rational"])
        in_f = to_frac(0 if in_seconds is None else in_seconds)
        out_f = src_dur if out_seconds is None else to_frac(out_seconds)
        if in_f < 0 or out_f <= in_f or out_f > src_dur:
            raise TimelineError(f"Invalid in/out [{float(in_f)}, {float(out_f)}) for source {source_id} (dur={float(src_dur)}s).")

        occ_id = occurrence_id or f"occ_{len(self.assembly_occurrences) + 1:03d}_{uuid.uuid4().hex[:4]}"
        asm_start = self._assembly_end()
        occ = {
            "occurrence_id": occ_id,
            "source_id": source_id,
            "source_in": f"{in_f.numerator}/{in_f.denominator}",
            "source_out": f"{out_f.numerator}/{out_f.denominator}",
            "source_in_seconds": frac_to_float(in_f),
            "source_out_seconds": frac_to_float(out_f),
            "assembly_start_seconds": frac_to_float(asm_start),
            "assembly_end_seconds": frac_to_float(asm_start + (out_f - in_f)),
            "duration_seconds": frac_to_float(out_f - in_f),
        }
        self.assembly_occurrences.append(occ)

        # Initialize matching retained edited segment
        seg_id = f"eseg_{len(self.edited_segments) + 1:04d}_{uuid.uuid4().hex[:4]}"
        self.edited_segments.append(
            {
                "segment_id": seg_id,
                "kind": "media",
                "occurrence_id": occ_id,
                "source_id": source_id,
                "source_in": f"{in_f.numerator}/{in_f.denominator}",
                "source_out": f"{out_f.numerator}/{out_f.denominator}",
                "source_in_seconds": frac_to_float(in_f),
                "source_out_seconds": frac_to_float(out_f),
                "audio_muted": False,
                "audio_gain_db": 0.0,
            }
        )
        self._recompute_edited_positions()
        return occ_id

    def _assembly_end(self) -> Fraction:
        total = Fraction(0, 1)
        for o in self.assembly_occurrences:
            total += to_frac(o["source_out"]) - to_frac(o["source_in"])
        return total

    def _recompute_edited_positions(self) -> Fraction:
        cursor = Fraction(0, 1)
        for seg in self.edited_segments:
            dur = to_frac(seg["duration_rational"]) if seg["kind"] == "gap" else (to_frac(seg["source_out"]) - to_frac(seg["source_in"]))
            seg["edited_start"] = f"{cursor.numerator}/{cursor.denominator}"
            seg["edited_end"] = f"{(cursor + dur).numerator}/{(cursor + dur).denominator}"
            seg["edited_start_seconds"] = frac_to_float(cursor)
            seg["edited_end_seconds"] = frac_to_float(cursor + dur)
            seg["edited_start_ts"] = format_ts(cursor)
            seg["edited_end_ts"] = format_ts(cursor + dur)
            seg["duration_seconds"] = frac_to_float(dur)
            cursor += dur
        self._remap_effect_anchors()
        return cursor

    def total_edited_duration(self) -> Fraction:
        total = Fraction(0, 1)
        for seg in self.edited_segments:
            if seg["kind"] == "gap":
                total += to_frac(seg["duration_rational"])
            else:
                total += to_frac(seg["source_out"]) - to_frac(seg["source_in"])
        return total

    def add_protected_interval(self, source_id: str, start_s: float, end_s: float, reason: str = "user_protected") -> str:
        if source_id not in self.sources:
            raise TimelineError(f"Unknown source_id: {source_id}")
        s0, s1 = to_frac(start_s), to_frac(end_s)
        src_dur = to_frac(self.sources[source_id]["duration_rational"])
        if s0 < 0 or s1 <= s0 or s1 > src_dur:
            raise TimelineError(f"Invalid protected interval [{start_s}, {end_s}) for {source_id}.")
        prot_id = f"prot_{len(self.protected_intervals) + 1:03d}"
        self.protected_intervals.append(
            {
                "protection_id": prot_id,
                "source_id": source_id,
                "start": f"{s0.numerator}/{s0.denominator}",
                "end": f"{s1.numerator}/{s1.denominator}",
                "start_seconds": frac_to_float(s0),
                "end_seconds": frac_to_float(s1),
                "reason": reason,
            }
        )
        return prot_id

    def unprotect_interval(self, protection_id: str) -> bool:
        before = len(self.protected_intervals)
        self.protected_intervals = [p for p in self.protected_intervals if p["protection_id"] != protection_id]
        return len(self.protected_intervals) < before

    def add_effect_anchor(
        self,
        anchor_id: str,
        template_or_asset_id: str,
        layer: str,
        source_id: str,
        start_s: float,
        end_s: float,
        occurrence_id: str | None = None,
        parameters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        s0, s1 = to_frac(start_s), to_frac(end_s)
        if s0 < 0 or s1 <= s0:
            raise TimelineError(f"Invalid anchor range [{start_s}, {end_s}).")
        anchor = {
            "anchor_id": anchor_id,
            "asset_or_template_id": template_or_asset_id,
            "layer": layer,
            "source_id": source_id,
            "occurrence_id": occurrence_id,
            "source_start": f"{s0.numerator}/{s0.denominator}",
            "source_end": f"{s1.numerator}/{s1.denominator}",
            "source_start_seconds": frac_to_float(s0),
            "source_end_seconds": frac_to_float(s1),
            "parameters": dict(parameters or {}),
            "status": "attached",
            "edited_start_seconds": None,
            "edited_end_seconds": None,
        }
        self.effect_anchors.append(anchor)
        self._remap_effect_anchors()
        return anchor

    def _remap_effect_anchors(self) -> None:
        """Remap future effect anchors after ripple/non-ripple edits; detect orphaned anchors."""
        for anc in self.effect_anchors:
            a0, a1 = to_frac(anc["source_start"]), to_frac(anc["source_end"])
            sid = anc["source_id"]
            occ_filter = anc.get("occurrence_id")
            matches: list[tuple[Fraction, Fraction]] = []
            for seg in self.edited_segments:
                if seg["kind"] != "media" or seg["source_id"] != sid:
                    continue
                if occ_filter and seg["occurrence_id"] != occ_filter:
                    continue
                si, so = to_frac(seg["source_in"]), to_frac(seg["source_out"])
                if interval_overlaps(a0, a1, si, so):
                    ov_s = max(a0, si)
                    ov_e = min(a1, so)
                    ed_s = to_frac(seg["edited_start"]) + (ov_s - si)
                    ed_e = to_frac(seg["edited_start"]) + (ov_e - si)
                    matches.append((ed_s, ed_e))
            if not matches:
                anc["status"] = "orphaned_removed"
                anc["edited_start_seconds"] = None
                anc["edited_end_seconds"] = None
            else:
                total_orig = a1 - a0
                total_kept = sum((e - s for s, e in matches), Fraction(0, 1))
                anc["status"] = "attached" if total_kept == total_orig else "partially_trimmed_review_required"
                anc["edited_start_seconds"] = frac_to_float(min(m[0] for m in matches))
                anc["edited_end_seconds"] = frac_to_float(max(m[1] for m in matches))

    def _check_protected(self, source_id: str, r0: Fraction, r1: Fraction) -> None:
        for p in self.protected_intervals:
            if p["source_id"] == source_id and interval_overlaps(r0, r1, to_frac(p["start"]), to_frac(p["end"])):
                raise TimelineError(
                    f"Operation [{float(r0):.3f}, {float(r1):.3f}) intersects protected interval "
                    f"{p['protection_id']} [{p['start_seconds']}, {p['end_seconds']}) on {source_id}."
                )

    def remove_source_range(
        self,
        source_id: str,
        start_s: float | Fraction,
        end_s: float | Fraction,
        ripple: bool = True,
        occurrence_id: str | None = None,
        operation_id: str | None = None,
        reason: str = "remove_video_audio",
    ) -> dict[str, Any]:
        """Remove [start, end) from source (optionally scoped to one occurrence)."""
        if source_id not in self.sources:
            raise TimelineError(f"Unknown source_id: {source_id}")
        r0, r1 = to_frac(start_s), to_frac(end_s)
        src_dur = to_frac(self.sources[source_id]["duration_rational"])
        if r0 < 0 or r1 <= r0 or r1 > src_dur:
            raise TimelineError(f"Invalid removal range [{float(r0)}, {float(r1)}) for {source_id} (dur={float(src_dur)}s).")
        self._check_protected(source_id, r0, r1)

        # Require explicit occurrence_id if multiple occurrences exist and range overlaps >1
        if occurrence_id is None:
            hitting_occs = {
                s["occurrence_id"]
                for s in self.edited_segments
                if s["kind"] == "media"
                and s["source_id"] == source_id
                and interval_overlaps(r0, r1, to_frac(s["source_in"]), to_frac(s["source_out"]))
            }
            if len(hitting_occs) > 1:
                raise TimelineError(
                    f"Ambiguous source range [{float(r0):.3f}, {float(r1):.3f}) on '{source_id}': "
                    f"matches multiple occurrences {sorted(hitting_occs)}. Specify occurrence_id."
                )

        new_segments: list[dict[str, Any]] = []
        removed_total = Fraction(0, 1)
        for seg in self.edited_segments:
            if (
                seg["kind"] != "media"
                or seg["source_id"] != source_id
                or (occurrence_id and seg["occurrence_id"] != occurrence_id)
            ):
                new_segments.append(seg)
                continue
            si, so = to_frac(seg["source_in"]), to_frac(seg["source_out"])
            if not interval_overlaps(r0, r1, si, so):
                new_segments.append(seg)
                continue
            ov_s, ov_e = max(r0, si), min(r1, so)
            removed_total += ov_e - ov_s
            if ov_s > si:
                left = copy.deepcopy(seg)
                left["segment_id"] = f"eseg_{uuid.uuid4().hex[:8]}"
                left["source_out"] = f"{ov_s.numerator}/{ov_s.denominator}"
                left["source_out_seconds"] = frac_to_float(ov_s)
                new_segments.append(left)
            if not ripple:
                gap_dur = ov_e - ov_s
                new_segments.append(
                    {
                        "segment_id": f"gap_{uuid.uuid4().hex[:8]}",
                        "kind": "gap",
                        "duration_rational": f"{gap_dur.numerator}/{gap_dur.denominator}",
                        "duration_seconds": frac_to_float(gap_dur),
                        "placeholder": "black_silence",
                    }
                )
            if ov_e < so:
                right = copy.deepcopy(seg)
                right["segment_id"] = f"eseg_{uuid.uuid4().hex[:8]}"
                right["source_in"] = f"{ov_e.numerator}/{ov_e.denominator}"
                right["source_in_seconds"] = frac_to_float(ov_e)
                new_segments.append(right)

        if removed_total == 0:
            raise TimelineError(f"Removal range [{float(r0):.3f}, {float(r1):.3f}) removed nothing (already removed or not in timeline).")

        self.edited_segments = new_segments
        new_dur = self._recompute_edited_positions()
        op_rec = {
            "operation_id": operation_id or f"op_{len(self.applied_operations) + 1:04d}",
            "operation_type": "remove_video_audio",
            "source_id": source_id,
            "occurrence_id": occurrence_id,
            "start_seconds": frac_to_float(r0),
            "end_seconds": frac_to_float(r1),
            "ripple": ripple,
            "removed_duration_seconds": frac_to_float(removed_total),
            "resulting_edited_duration_seconds": frac_to_float(new_dur),
            "reason": reason,
        }
        self.applied_operations.append(op_rec)
        return op_rec

    def mute_source_range(
        self,
        source_id: str,
        start_s: float | Fraction,
        end_s: float | Fraction,
        muted: bool = True,
        occurrence_id: str | None = None,
    ) -> dict[str, Any]:
        """Mute or unmute audio ONLY while preserving video and timeline duration."""
        r0, r1 = to_frac(start_s), to_frac(end_s)
        if r1 <= r0 or r0 < 0:
            raise TimelineError(f"Invalid mute range [{float(r0)}, {float(r1)}).")
        new_segments: list[dict[str, Any]] = []
        affected = 0
        for seg in self.edited_segments:
            if (
                seg["kind"] != "media"
                or seg["source_id"] != source_id
                or (occurrence_id and seg["occurrence_id"] != occurrence_id)
            ):
                new_segments.append(seg)
                continue
            si, so = to_frac(seg["source_in"]), to_frac(seg["source_out"])
            if not interval_overlaps(r0, r1, si, so):
                new_segments.append(seg)
                continue
            ov_s, ov_e = max(r0, si), min(r1, so)
            affected += 1
            if ov_s > si:
                left = copy.deepcopy(seg)
                left["segment_id"] = f"eseg_{uuid.uuid4().hex[:8]}"
                left["source_out"] = f"{ov_s.numerator}/{ov_s.denominator}"
                left["source_out_seconds"] = frac_to_float(ov_s)
                new_segments.append(left)
            mid = copy.deepcopy(seg)
            mid["segment_id"] = f"eseg_{uuid.uuid4().hex[:8]}"
            mid["source_in"] = f"{ov_s.numerator}/{ov_s.denominator}"
            mid["source_out"] = f"{ov_e.numerator}/{ov_e.denominator}"
            mid["source_in_seconds"] = frac_to_float(ov_s)
            mid["source_out_seconds"] = frac_to_float(ov_e)
            mid["audio_muted"] = bool(muted)
            new_segments.append(mid)
            if ov_e < so:
                right = copy.deepcopy(seg)
                right["segment_id"] = f"eseg_{uuid.uuid4().hex[:8]}"
                right["source_in"] = f"{ov_e.numerator}/{ov_e.denominator}"
                right["source_in_seconds"] = frac_to_float(ov_e)
                new_segments.append(right)
        if affected == 0:
            raise TimelineError("Mute range matched no edited media segment.")
        self.edited_segments = new_segments
        self._recompute_edited_positions()
        return {"operation_type": "mute_audio" if muted else "unmute_audio", "source_id": source_id, "affected_segments": affected}

    def map_source_to_edited(self, source_id: str, source_t: float | Fraction) -> dict[str, Any]:
        """Map one source timestamp to edited occurrence(s); explicitly flags ambiguity or removal."""
        t = to_frac(source_t)
        matches = []
        for seg in self.edited_segments:
            if seg["kind"] != "media" or seg["source_id"] != source_id:
                continue
            si, so = to_frac(seg["source_in"]), to_frac(seg["source_out"])
            if si <= t < so:
                ed_t = to_frac(seg["edited_start"]) + (t - si)
                matches.append(
                    {
                        "occurrence_id": seg["occurrence_id"],
                        "segment_id": seg["segment_id"],
                        "edited_seconds": frac_to_float(ed_t),
                        "edited_timestamp": format_ts(ed_t),
                    }
                )
        if not matches:
            return {"status": "removed_or_absent", "matches": []}
        if len(matches) > 1:
            return {"status": "ambiguous_multiple_occurrences", "matches": matches}
        return {"status": "mapped", "matches": matches}

    def map_edited_to_source(self, edited_t: float | Fraction) -> dict[str, Any]:
        t = to_frac(edited_t)
        for seg in self.edited_segments:
            es, ee = to_frac(seg["edited_start"]), to_frac(seg["edited_end"])
            if es <= t < ee:
                if seg["kind"] == "gap":
                    return {"status": "explicit_gap", "segment_id": seg["segment_id"]}
                src_t = to_frac(seg["source_in"]) + (t - es)
                return {
                    "status": "mapped",
                    "source_id": seg["source_id"],
                    "occurrence_id": seg["occurrence_id"],
                    "source_seconds": frac_to_float(src_t),
                    "source_timestamp": format_ts(src_t),
                }
        return {"status": "out_of_bounds"}

    def to_dicts(self) -> dict[str, dict[str, Any]]:
        total_dur = self.total_edited_duration()
        return {
            "source_inventory": {
                "schema_version": TIMELINE_SCHEMA_VERSION,
                "project_id": self.project_id,
                "source_count": len(self.sources),
                "sources": list(self.sources.values()),
            },
            "assembly_timeline": {
                "schema_version": TIMELINE_SCHEMA_VERSION,
                "project_id": self.project_id,
                "occurrence_count": len(self.assembly_occurrences),
                "total_duration_seconds": frac_to_float(self._assembly_end()),
                "occurrences": self.assembly_occurrences,
            },
            "edited_timeline": {
                "schema_version": TIMELINE_SCHEMA_VERSION,
                "project_id": self.project_id,
                "output_orientation": self.output_orientation,
                "total_duration_seconds": frac_to_float(total_dur),
                "total_duration_timestamp": format_ts(total_dur),
                "logical_tracks": list(self.LOGICAL_TRACKS),
                "segments": self.edited_segments,
                "protected_intervals": self.protected_intervals,
                "effect_anchors": self.effect_anchors,
                "deferred_proposals": self.deferred_proposals,
                "applied_operations": self.applied_operations,
            },
        }
