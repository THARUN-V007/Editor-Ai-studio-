"""Single-pass streaming scene detection, motion/quality analysis, and adaptive keyframe extraction.

Steps 4.8.3, 4.8.4, 4.8.5:
- Uses PyAV sequential streaming decode with bounded memory (never loads whole video into RAM).
- Respects rotation metadata to preserve display orientation for both landscape and portrait media.
- Uses actual decoded frame presentation timestamps (PTS), never assuming `frame_index / nominal_fps`.
- Detects hard cuts and potential gradual transitions with configurable genre-aware sensitivity.
- Computes lightweight measurable visual signals (motion, zone motion, blur, exposure, contrast,
  dark/black frames, camera instability proxy). Never claims emotion recognition or action proof.
- Recommends visual correction before footage removal for quality warnings.
- Selects adaptive lightweight (~480p) keyframes and filters redundant static frames while
  protecting scene boundaries, periodic anchors, speech boundaries, and motion/reaction peaks.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import av
import cv2
import numpy as np

from . import format_timestamp


@dataclass(frozen=True)
class GenreProfile:
    name: str
    description: str
    periodic_interval_s: float
    max_retained_gap_s: float
    scene_hard_cut_threshold: float
    scene_hist_threshold: float
    gradual_window_frames: int
    gradual_luma_drift_threshold: float
    min_shot_duration_s: float
    motion_peak_threshold: float
    reaction_zone_threshold: float
    dedup_hist_corr_threshold: float
    dedup_min_gap_s: float
    shake_jitter_threshold: float


GENRE_PROFILES: dict[str, GenreProfile] = {
    "narrative": GenreProfile(
        name="narrative",
        description="Talking-head storytelling / semi-podcast (~3.5s periodic, max 5.0s gap, face/gesture zone priority).",
        periodic_interval_s=3.5,
        max_retained_gap_s=5.0,
        scene_hard_cut_threshold=34.0,
        scene_hist_threshold=0.52,
        gradual_window_frames=12,
        gradual_luma_drift_threshold=18.0,
        min_shot_duration_s=1.0,
        motion_peak_threshold=11.0,
        reaction_zone_threshold=9.5,
        dedup_hist_corr_threshold=0.985,
        dedup_min_gap_s=1.0,
        shake_jitter_threshold=6.5,
    ),
    "short_vlog": GenreProfile(
        name="short_vlog",
        description="Short-format daily-life vlog (~2.0s periodic, max 3.0s gap, higher motion/reaction sensitivity).",
        periodic_interval_s=2.0,
        max_retained_gap_s=3.0,
        scene_hard_cut_threshold=29.0,
        scene_hist_threshold=0.46,
        gradual_window_frames=10,
        gradual_luma_drift_threshold=15.0,
        min_shot_duration_s=0.6,
        motion_peak_threshold=8.0,
        reaction_zone_threshold=7.5,
        dedup_hist_corr_threshold=0.992,
        dedup_min_gap_s=0.6,
        shake_jitter_threshold=7.5,
    ),
    "long_vlog": GenreProfile(
        name="long_vlog",
        description="Long-format entertainment vlog (~4.0s periodic, max 6.0s gap, adaptive spikes for group/rapid action).",
        periodic_interval_s=4.0,
        max_retained_gap_s=6.0,
        scene_hard_cut_threshold=31.0,
        scene_hist_threshold=0.48,
        gradual_window_frames=12,
        gradual_luma_drift_threshold=16.0,
        min_shot_duration_s=0.8,
        motion_peak_threshold=10.0,
        reaction_zone_threshold=9.0,
        dedup_hist_corr_threshold=0.988,
        dedup_min_gap_s=0.9,
        shake_jitter_threshold=7.5,
    ),
}


def get_genre_profile(genre: str) -> GenreProfile:
    key = genre.strip().lower().replace("-", "_").replace(" ", "_")
    if key not in GENRE_PROFILES:
        valid = ", ".join(sorted(GENRE_PROFILES.keys()))
        raise ValueError(f"Unknown genre profile '{genre}'. Valid profiles: {valid}")
    return GENRE_PROFILES[key]


def _apply_rotation(bgr: np.ndarray, rotation_degrees: int) -> np.ndarray:
    if rotation_degrees == 90:
        return cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE)
    if rotation_degrees == 180:
        return cv2.rotate(bgr, cv2.ROTATE_180)
    if rotation_degrees == 270:
        return cv2.rotate(bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return bgr


def _resize_short_side(bgr: np.ndarray, target_short_side: int) -> np.ndarray:
    h, w = bgr.shape[:2]
    short = min(h, w)
    if short <= target_short_side:
        return bgr
    scale = target_short_side / float(short)
    new_w = max(2, int(round(w * scale / 2.0)) * 2)
    new_h = max(2, int(round(h * scale / 2.0)) * 2)
    return cv2.resize(bgr, (new_w, new_h), interpolation=cv2.INTER_AREA)


def _compute_hsv_hist(bgr: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [24, 16], [0, 180, 0, 256])
    cv2.normalize(hist, hist, alpha=1.0, norm_type=cv2.NORM_L1)
    return hist


def _compute_frame_quality(gray: np.ndarray) -> dict[str, float]:
    blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    mean_luma = float(np.mean(gray))
    std_luma = float(np.std(gray))
    clipped_hi = float(np.mean(gray >= 250) * 100.0)
    crushed_lo = float(np.mean(gray <= 8) * 100.0)
    return {
        "blur_laplacian_var": round(blur_score, 2),
        "exposure_mean_luma": round(mean_luma, 2),
        "contrast_std_luma": round(std_luma, 2),
        "clipped_highlights_pct": round(clipped_hi, 2),
        "crushed_shadows_pct": round(crushed_lo, 2),
    }


def _zone_mean_diff(diff_gray: np.ndarray) -> tuple[float, float]:
    """Return (upper_center_motion, lower_or_side_motion) as measurable pixel deltas."""
    h, w = diff_gray.shape[:2]
    # Upper-center region (potential head/face/upper-torso movement zone)
    y0, y1 = int(h * 0.08), int(h * 0.55)
    x0, x1 = int(w * 0.25), int(w * 0.75)
    upper_center = float(np.mean(diff_gray[y0:y1, x0:x1])) if (y1 > y0 and x1 > x0) else 0.0

    # Remaining region (potential hand/body gestures, background or object movement)
    mask = np.ones((h, w), dtype=bool)
    mask[y0:y1, x0:x1] = False
    outer = float(np.mean(diff_gray[mask])) if np.any(mask) else 0.0
    return upper_center, outer


def _encode_jpeg_bytes(bgr: np.ndarray, quality: int = 84) -> bytes:
    ok, buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        raise RuntimeError("Failed to encode keyframe JPEG.")
    return buf.tobytes()


def extract_highres_keyframe(
    video_path: Path,
    timestamp_s: float,
    output_path: Path,
    rotation_degrees: int = 0,
    jpeg_quality: int = 92,
) -> dict[str, Any]:
    """Extract a single full-resolution frame at/nearest to `timestamp_s` on demand."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    best_frame = None
    best_pts = None
    best_delta = float("inf")

    with av.open(str(video_path), mode="r") as container:
        if not container.streams.video:
            raise ValueError(f"No video stream found in: {video_path}")
        v_stream = container.streams.video[0]
        tb = float(v_stream.time_base)
        seek_pts = int(max(0.0, timestamp_s - 0.5) / tb)
        try:
            container.seek(seek_pts, stream=v_stream, backward=True, any_frame=False)
        except Exception:
            pass

        for frame in container.decode(video=0):
            if frame.pts is None:
                continue
            pts_s = float(frame.pts * v_stream.time_base)
            delta = abs(pts_s - timestamp_s)
            if delta < best_delta:
                best_delta = delta
                best_pts = pts_s
                best_frame = frame.to_ndarray(format="bgr24")
            elif pts_s > timestamp_s + 0.15 and best_frame is not None:
                break

    if best_frame is None or best_pts is None:
        raise RuntimeError(f"Could not decode frame near {timestamp_s:.3f}s in {video_path}")

    oriented = _apply_rotation(best_frame, rotation_degrees)
    ok, buf = cv2.imencode(".jpg", oriented, [int(cv2.IMWRITE_JPEG_QUALITY), int(jpeg_quality)])
    if not ok:
        raise RuntimeError("Failed to encode high-res JPEG.")
    output_path.write_bytes(buf.tobytes())
    h, w = oriented.shape[:2]
    return {
        "requested_timestamp_s": round(timestamp_s, 6),
        "actual_pts_seconds": round(best_pts, 6),
        "actual_timestamp": format_timestamp(best_pts),
        "width": w,
        "height": h,
        "output_path": str(output_path),
        "file_size_bytes": output_path.stat().st_size,
    }


def _group_intervals(
    samples: list[dict[str, Any]],
    predicate,
    min_duration_s: float = 0.25,
    max_gap_s: float = 0.5,
) -> list[dict[str, Any]]:
    """Group consecutive/nearby sample points matching `predicate` into time intervals."""
    intervals: list[dict[str, Any]] = []
    cur_start: float | None = None
    cur_end: float | None = None
    cur_peak_val = 0.0
    cur_peak_ts = 0.0
    cur_count = 0

    for s in samples:
        matched, score = predicate(s)
        pts = float(s["pts_seconds"])
        if matched:
            if cur_start is None:
                cur_start = pts
                cur_end = pts
                cur_peak_val = score
                cur_peak_ts = pts
                cur_count = 1
            elif (pts - cur_end) <= max_gap_s:
                cur_end = pts
                cur_count += 1
                if score > cur_peak_val:
                    cur_peak_val = score
                    cur_peak_ts = pts
            else:
                if (cur_end - cur_start) >= min_duration_s or cur_count >= 1:
                    intervals.append(
                        {
                            "start_seconds": round(cur_start, 6),
                            "end_seconds": round(cur_end, 6),
                            "start_timestamp": format_timestamp(cur_start),
                            "end_timestamp": format_timestamp(cur_end),
                            "duration_seconds": round(max(0.0, cur_end - cur_start), 6),
                            "peak_score": round(cur_peak_val, 3),
                            "peak_seconds": round(cur_peak_ts, 6),
                            "sample_count": cur_count,
                        }
                    )
                cur_start = pts
                cur_end = pts
                cur_peak_val = score
                cur_peak_ts = pts
                cur_count = 1

    if cur_start is not None and cur_end is not None:
        if (cur_end - cur_start) >= min_duration_s or cur_count >= 1:
            intervals.append(
                {
                    "start_seconds": round(cur_start, 6),
                    "end_seconds": round(cur_end, 6),
                    "start_timestamp": format_timestamp(cur_start),
                    "end_timestamp": format_timestamp(cur_end),
                    "duration_seconds": round(max(0.0, cur_end - cur_start), 6),
                    "peak_score": round(cur_peak_val, 3),
                    "peak_seconds": round(cur_peak_ts, 6),
                    "sample_count": cur_count,
                }
            )
    return intervals


def analyze_video_stream(
    video_path: Path,
    metadata: dict[str, Any],
    profile: GenreProfile,
    target_short_side: int = 480,
    speech_segments: list[dict[str, Any]] | None = None,
    analysis_sample_step_s: float = 0.2,
    max_gap_override_s: float | None = None,
) -> dict[str, Any]:
    """Run single-pass streaming visual analysis on `video_path`.

    Returns dict containing:
    - decoded_pts_stats
    - scenes
    - motion_summary & motion_intervals
    - quality_findings
    - reaction_gesture_candidates
    - inspection_candidates
    - keyframes (with `_jpeg_bytes` attached for writing out)
    - processing_stats
    """
    v_meta = metadata["video_stream"]
    rotation_deg = int(v_meta["rotation_degrees"])
    source_clip_id = metadata["source_clip_id"]
    video_start_s = float(v_meta["start_time_seconds"])

    # Pre-collect speech boundary anchor timestamps (normalized video coordinates kept separate/provisional).
    speech_anchors: list[tuple[float, str]] = []
    if speech_segments:
        for seg in speech_segments:
            sid = seg.get("segment_id", "")
            speech_anchors.append((float(seg["start_seconds"]), f"speech_start:{sid}"))
    speech_anchors.sort(key=lambda x: x[0])
    speech_anchor_idx = 0

    prev_pts: float | None = None
    first_pts: float | None = None
    last_pts: float | None = None
    decoded_frame_count = 0
    analyzed_frame_count = 0
    pts_deltas: list[float] = []

    prev_analysis_gray: np.ndarray | None = None
    prev_analysis_hist: np.ndarray | None = None
    prev_sample_pts: float | None = None
    prev_luma_window: list[tuple[float, float]] = []  # (pts, mean_luma)
    prev_shift_vec: tuple[float, float] = (0.0, 0.0)

    next_periodic_pts = 0.0
    last_scene_cut_pts = -999.0
    last_motion_peak_pts = -999.0
    last_reaction_pts = -999.0
    last_gradual_pts = -999.0

    samples: list[dict[str, Any]] = []
    scene_boundaries: list[dict[str, Any]] = []
    raw_candidates: list[dict[str, Any]] = []
    # Lightweight pool sampled ~every 1.0s solely for max-gap coverage recovery.
    coverage_pool: list[dict[str, Any]] = []
    next_pool_pts = 0.0
    max_allowed_gap_s = float(max_gap_override_s if max_gap_override_s is not None else profile.max_retained_gap_s)

    with av.open(str(video_path), mode="r") as container:
        v_stream = container.streams.video[0]
        v_stream.thread_type = "AUTO"
        tb = float(v_stream.time_base)

        for frame in container.decode(video=0):
            decoded_frame_count += 1
            if frame.pts is None:
                continue
            raw_pts_s = float(frame.pts) * tb
            pts_s = max(0.0, raw_pts_s - video_start_s)

            if first_pts is None:
                first_pts = pts_s
            if prev_pts is not None:
                dt = pts_s - prev_pts
                if dt > 0:
                    pts_deltas.append(dt)
            prev_pts = pts_s
            last_pts = pts_s

            # Sub-sample frames at ~analysis_sample_step_s for speed while keeping exact decoded PTS.
            is_first = analyzed_frame_count == 0
            if not is_first and prev_sample_pts is not None and (pts_s - prev_sample_pts) < analysis_sample_step_s:
                continue

            analyzed_frame_count += 1
            bgr_full = frame.to_ndarray(format="bgr24")
            bgr_rot = _apply_rotation(bgr_full, rotation_deg)
            small_bgr = _resize_short_side(bgr_rot, 180)
            small_gray = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2GRAY)
            hist = _compute_hsv_hist(small_bgr)
            quality = _compute_frame_quality(small_gray)

            motion_score = 0.0
            upper_motion = 0.0
            outer_motion = 0.0
            hist_bhat = 0.0
            hist_corr = 1.0
            shake_score = 0.0

            if prev_analysis_gray is not None and prev_analysis_hist is not None:
                diff = cv2.absdiff(small_gray, prev_analysis_gray)
                motion_score = float(np.mean(diff))
                upper_motion, outer_motion = _zone_mean_diff(diff)
                hist_bhat = float(cv2.compareHist(prev_analysis_hist, hist, cv2.HISTCMP_BHATTACHARYYA))
                hist_corr = float(cv2.compareHist(prev_analysis_hist, hist, cv2.HISTCMP_CORREL))

                # Lightweight camera instability proxy via phase correlation shift reversal
                try:
                    shift, response = cv2.phaseCorrelate(
                        prev_analysis_gray.astype(np.float32),
                        small_gray.astype(np.float32),
                    )
                    if response > 0.15:
                        dx, dy = float(shift[0]), float(shift[1])
                        pdx, pdy = prev_shift_vec
                        # High jitter = large magnitude shift reversing direction
                        jitter = float(np.hypot(dx - pdx, dy - pdy))
                        shake_score = jitter
                        prev_shift_vec = (dx, dy)
                    else:
                        prev_shift_vec = (0.0, 0.0)
                except Exception:
                    prev_shift_vec = (0.0, 0.0)

            # Gradual transition / fade drift check over sliding window
            prev_luma_window.append((pts_s, quality["exposure_mean_luma"]))
            if len(prev_luma_window) > profile.gradual_window_frames:
                prev_luma_window.pop(0)

            reasons: list[str] = []
            if is_first:
                reasons.append("shot_start")

            # Scene boundary detection (hard cut)
            is_hard_cut = (
                not is_first
                and (pts_s - last_scene_cut_pts) >= profile.min_shot_duration_s
                and (
                    hist_bhat >= profile.scene_hist_threshold
                    or (motion_score >= profile.scene_hard_cut_threshold and hist_bhat >= profile.scene_hist_threshold * 0.65)
                )
            )
            if is_hard_cut:
                conf = min(0.99, round(0.5 * (hist_bhat / max(0.01, profile.scene_hist_threshold)) + 0.5 * min(1.0, motion_score / max(1.0, profile.scene_hard_cut_threshold)), 3))
                scene_boundaries.append(
                    {
                        "boundary_type": "hard_cut",
                        "pts_seconds": round(pts_s, 6),
                        "timestamp": format_timestamp(pts_s),
                        "confidence": conf,
                        "evidence": {
                            "hist_bhattacharyya": round(hist_bhat, 4),
                            "mean_abs_diff": round(motion_score, 3),
                        },
                        "boundary_status": "candidate_only_not_approved_cut",
                    }
                )
                reasons.append("scene_boundary_hard_cut")
                last_scene_cut_pts = pts_s

            # Potential gradual transition (sustained luma drift across window)
            if (
                not is_hard_cut
                and len(prev_luma_window) == profile.gradual_window_frames
                and (pts_s - last_gradual_pts) >= max(2.0, profile.min_shot_duration_s * 2.0)
                and (pts_s - last_scene_cut_pts) >= profile.min_shot_duration_s
            ):
                luma_drift = abs(prev_luma_window[-1][1] - prev_luma_window[0][1])
                if luma_drift >= profile.gradual_luma_drift_threshold and hist_bhat >= 0.25:
                    scene_boundaries.append(
                        {
                            "boundary_type": "potential_gradual_transition",
                            "pts_seconds": round(pts_s, 6),
                            "timestamp": format_timestamp(pts_s),
                            "confidence": round(min(0.85, luma_drift / 60.0 + hist_bhat * 0.4), 3),
                            "evidence": {
                                "window_luma_drift": round(luma_drift, 2),
                                "hist_bhattacharyya": round(hist_bhat, 4),
                            },
                            "boundary_status": "candidate_only_not_approved_cut",
                        }
                    )
                    reasons.append("scene_boundary_gradual")
                    last_gradual_pts = pts_s

            # Periodic anchor
            if pts_s >= next_periodic_pts:
                reasons.append("periodic_sample")
                next_periodic_pts = pts_s + profile.periodic_interval_s

            # Speech boundary anchor
            while speech_anchor_idx < len(speech_anchors) and speech_anchors[speech_anchor_idx][0] <= pts_s + (analysis_sample_step_s * 0.6):
                anchor_ts, anchor_label = speech_anchors[speech_anchor_idx]
                if abs(pts_s - anchor_ts) <= analysis_sample_step_s * 1.5:
                    reasons.append(anchor_label)
                speech_anchor_idx += 1

            # Motion peak candidate
            if (
                not is_first
                and not is_hard_cut
                and motion_score >= profile.motion_peak_threshold
                and (pts_s - last_motion_peak_pts) >= 1.2
            ):
                reasons.append("motion_peak")
                last_motion_peak_pts = pts_s

            # Potential head/face or gesture motion candidate (pixel-change proxy ONLY)
            if (
                not is_first
                and not is_hard_cut
                and (upper_motion >= profile.reaction_zone_threshold or outer_motion >= profile.reaction_zone_threshold * 1.15)
                and (pts_s - last_reaction_pts) >= 1.5
            ):
                reasons.append("potential_expression_or_gesture_change")
                last_reaction_pts = pts_s

            sample_entry = {
                "pts_seconds": round(pts_s, 6),
                "raw_pts_seconds": round(raw_pts_s, 6),
                "timestamp": format_timestamp(pts_s),
                "motion_score": round(motion_score, 3),
                "upper_center_motion": round(upper_motion, 3),
                "outer_zone_motion": round(outer_motion, 3),
                "hist_bhattacharyya": round(hist_bhat, 4),
                "hist_correlation": round(hist_corr, 4),
                "shake_jitter_score": round(shake_score, 3),
                **quality,
            }
            samples.append(sample_entry)

            if reasons:
                kf_bgr = _resize_short_side(bgr_rot, target_short_side)
                kf_h, kf_w = kf_bgr.shape[:2]
                cand_obj = {
                    "pts_seconds": round(pts_s, 6),
                    "raw_pts_seconds": round(raw_pts_s, 6),
                    "timestamp": format_timestamp(pts_s),
                    "width": kf_w,
                    "height": kf_h,
                    "selection_reasons": list(reasons),
                    "hist": hist.copy(),
                    "metrics": {
                        "motion_score": round(motion_score, 3),
                        "upper_center_motion": round(upper_motion, 3),
                        "outer_zone_motion": round(outer_motion, 3),
                        "shake_jitter_score": round(shake_score, 3),
                        **quality,
                    },
                    "_jpeg_bytes": _encode_jpeg_bytes(kf_bgr, quality=84),
                }
                raw_candidates.append(cand_obj)
                coverage_pool.append(cand_obj)
                next_pool_pts = pts_s + 0.8
            elif pts_s >= next_pool_pts:
                kf_bgr = _resize_short_side(bgr_rot, target_short_side)
                kf_h, kf_w = kf_bgr.shape[:2]
                coverage_pool.append(
                    {
                        "pts_seconds": round(pts_s, 6),
                        "raw_pts_seconds": round(raw_pts_s, 6),
                        "timestamp": format_timestamp(pts_s),
                        "width": kf_w,
                        "height": kf_h,
                        "selection_reasons": [],
                        "hist": hist.copy(),
                        "metrics": {
                            "motion_score": round(motion_score, 3),
                            "upper_center_motion": round(upper_motion, 3),
                            "outer_zone_motion": round(outer_motion, 3),
                            "shake_jitter_score": round(shake_score, 3),
                            **quality,
                        },
                        "_jpeg_bytes": _encode_jpeg_bytes(kf_bgr, quality=84),
                    }
                )
                next_pool_pts = pts_s + 0.8

            prev_analysis_gray = small_gray
            prev_analysis_hist = hist
            prev_sample_pts = pts_s

    duration_s = float(last_pts if last_pts is not None else (v_meta["duration_seconds"] or 0.0))
    if pts_deltas:
        arr = np.array(pts_deltas, dtype=np.float64)
        decoded_pts_stats = {
            "decoded_frame_count": decoded_frame_count,
            "analyzed_frame_count": analyzed_frame_count,
            "first_pts_seconds": round(first_pts or 0.0, 6),
            "last_pts_seconds": round(last_pts or 0.0, 6),
            "min_frame_interval_s": round(float(np.min(arr)), 6),
            "max_frame_interval_s": round(float(np.max(arr)), 6),
            "median_frame_interval_s": round(float(np.median(arr)), 6),
            "std_frame_interval_s": round(float(np.std(arr)), 6),
            "effective_fps_from_pts": round(float(1.0 / np.mean(arr)), 6) if float(np.mean(arr)) > 0 else None,
        }
    else:
        decoded_pts_stats = {
            "decoded_frame_count": decoded_frame_count,
            "analyzed_frame_count": analyzed_frame_count,
            "first_pts_seconds": round(first_pts or 0.0, 6),
            "last_pts_seconds": round(last_pts or 0.0, 6),
        }

    # Build contiguous scenes list from detected boundaries.
    hard_cuts = [b for b in scene_boundaries if b["boundary_type"] == "hard_cut"]
    scenes: list[dict[str, Any]] = []
    scene_start = 0.0
    for idx, b in enumerate(hard_cuts, start=1):
        cut_pts = float(b["pts_seconds"])
        scenes.append(
            {
                "scene_id": f"scene_{idx:03d}",
                "start_seconds": round(scene_start, 6),
                "end_seconds": round(cut_pts, 6),
                "start_timestamp": format_timestamp(scene_start),
                "end_timestamp": format_timestamp(cut_pts),
                "duration_seconds": round(max(0.0, cut_pts - scene_start), 6),
                "end_boundary_type": b["boundary_type"],
                "end_boundary_confidence": b["confidence"],
                "boundary_status": "candidate_only_not_approved_cut",
            }
        )
        scene_start = cut_pts

    scenes.append(
        {
            "scene_id": f"scene_{len(hard_cuts) + 1:03d}",
            "start_seconds": round(scene_start, 6),
            "end_seconds": round(duration_s, 6),
            "start_timestamp": format_timestamp(scene_start),
            "end_timestamp": format_timestamp(duration_s),
            "duration_seconds": round(max(0.0, duration_s - scene_start), 6),
            "end_boundary_type": "end_of_clip",
            "end_boundary_confidence": 1.0,
            "boundary_status": "candidate_only_not_approved_cut",
        }
    )

    def _find_scene_id(ts: float) -> str:
        for sc in scenes:
            if sc["start_seconds"] <= ts <= sc["end_seconds"] + 1e-6:
                return sc["scene_id"]
        return scenes[-1]["scene_id"] if scenes else "scene_001"

    # Adaptive redundant-frame filtering while protecting boundaries, speech anchors, and motion/reaction peaks.
    protected_prefixes = (
        "shot_start",
        "scene_boundary_",
        "speech_start:",
        "motion_peak",
        "potential_expression_or_gesture_change",
    )
    retained: list[dict[str, Any]] = []
    filtered_out_count = 0
    for cand in raw_candidates:
        is_protected = any(
            any(r.startswith(p) for p in protected_prefixes) for r in cand["selection_reasons"]
        )
        if retained:
            prev_kf = retained[-1]
            dt = cand["pts_seconds"] - prev_kf["pts_seconds"]
            corr = float(cv2.compareHist(prev_kf["_hist"], cand["hist"], cv2.HISTCMP_CORREL))
            # Ordinary redundant frames are filtered; reaction/boundary peaks stay unless nearly identical (<0.996).
            if not is_protected and (
                dt < profile.dedup_min_gap_s
                or (corr >= profile.dedup_hist_corr_threshold and dt < (profile.periodic_interval_s * 1.4))
            ):
                filtered_out_count += 1
                continue
            if is_protected and any(r in ("potential_expression_or_gesture_change", "motion_peak") for r in cand["selection_reasons"]):
                if not any(r.startswith(("shot_start", "scene_boundary_", "speech_start:")) for r in cand["selection_reasons"]):
                    if corr >= 0.997 and dt < 0.4:
                        filtered_out_count += 1
                        continue

        retained.append(
            {
                "pts_seconds": cand["pts_seconds"],
                "raw_pts_seconds": cand["raw_pts_seconds"],
                "timestamp": cand["timestamp"],
                "width": cand["width"],
                "height": cand["height"],
                "selection_reasons": list(cand["selection_reasons"]),
                "metrics": cand["metrics"],
                "_jpeg_bytes": cand["_jpeg_bytes"],
                "_hist": cand["hist"],
            }
        )

    # Phase 4.8.11: Temporal coverage enforcement pass (start, inter-keyframe, end).
    def _candidate_info_score(c: dict[str, Any], target_mid: float, span: float) -> float:
        m = c["metrics"]
        # Favor sharpness, non-dark exposure, movement/reaction signal, and proximity to interval midpoint.
        sharp = min(1.0, m["blur_laplacian_var"] / 500.0)
        motion = min(1.5, (m["motion_score"] + m["upper_center_motion"]) / 15.0)
        dark_pen = -2.0 if m["exposure_mean_luma"] < 18.0 else 0.0
        dist_pen = abs(c["pts_seconds"] - target_mid) / max(0.5, span)
        return sharp + motion + dark_pen - 0.6 * dist_pen

    def _pick_best_in_window(win_start: float, win_end: float, prefer_edge: str | None = None) -> dict[str, Any] | None:
        used_pts = {round(k["pts_seconds"], 6) for k in retained}
        opts = [
            c for c in coverage_pool
            if (win_start + 1e-4) < c["pts_seconds"] < (win_end - 1e-4)
            and round(c["pts_seconds"], 6) not in used_pts
        ]
        if not opts:
            return None
        if prefer_edge == "end":
            return max(opts, key=lambda c: c["pts_seconds"] + 0.01 * min(50.0, c["metrics"]["blur_laplacian_var"]))
        if prefer_edge == "start":
            return min(opts, key=lambda c: c["pts_seconds"] - 0.005 * min(50.0, c["metrics"]["blur_laplacian_var"]))
        mid = 0.5 * (win_start + win_end)
        span = max(0.5, win_end - win_start)
        return max(opts, key=lambda c: _candidate_info_score(c, mid, span))

    coverage_recovered_count = 0
    coverage_limitations: list[dict[str, Any]] = []
    max_iters = max(4, int(duration_s / max(0.5, max_allowed_gap_s)) + 8)

    for _ in range(max_iters):
        retained.sort(key=lambda k: k["pts_seconds"])
        inserted = False

        if not retained:
            pick = _pick_best_in_window(-1e-3, duration_s + 1e-3, prefer_edge="start")
            if pick is not None:
                retained.append({
                    **pick,
                    "selection_reasons": list(dict.fromkeys(list(pick["selection_reasons"]) + ["source_start_coverage"])),
                })
                coverage_recovered_count += 1
                inserted = True
            else:
                coverage_limitations.append({"region": "full_source", "gap_seconds": round(duration_s, 3), "reason": "no_decoded_candidate_frame"})
                break
            continue

        # 1. Leading gap: [0.0, retained[0]]
        lead_gap = retained[0]["pts_seconds"]
        if lead_gap > max_allowed_gap_s + 1e-3:
            pick = _pick_best_in_window(-1e-3, retained[0]["pts_seconds"], prefer_edge="start")
            if pick is not None:
                retained.append({
                    **pick,
                    "selection_reasons": list(dict.fromkeys(list(pick["selection_reasons"]) + ["source_start_coverage"])),
                })
                coverage_recovered_count += 1
                inserted = True
            else:
                coverage_limitations.append({"region": "source_start", "start_seconds": 0.0, "end_seconds": retained[0]["pts_seconds"], "gap_seconds": round(lead_gap, 3), "reason": "no_candidate_frame_in_interval"})

        # 2. Inter-keyframe gaps
        if not inserted:
            for i in range(len(retained) - 1):
                g_start = retained[i]["pts_seconds"]
                g_end = retained[i + 1]["pts_seconds"]
                gap = g_end - g_start
                if gap > max_allowed_gap_s + 1e-3:
                    pick = _pick_best_in_window(g_start, g_end)
                    if pick is not None:
                        retained.append({
                            **pick,
                            "selection_reasons": list(dict.fromkeys(list(pick["selection_reasons"]) + ["maximum_gap_coverage"])),
                        })
                        coverage_recovered_count += 1
                        inserted = True
                        break
                    else:
                        msg = {"region": "inter_keyframe", "start_seconds": g_start, "end_seconds": g_end, "gap_seconds": round(gap, 3), "reason": "no_candidate_frame_in_interval"}
                        if msg not in coverage_limitations:
                            coverage_limitations.append(msg)

        # 3. Trailing gap: [retained[-1], duration_s]
        if not inserted:
            trail_gap = duration_s - retained[-1]["pts_seconds"]
            if trail_gap > max_allowed_gap_s + 1e-3:
                pick = _pick_best_in_window(retained[-1]["pts_seconds"], duration_s + 1e-3, prefer_edge="end")
                if pick is not None:
                    retained.append({
                        **pick,
                        "selection_reasons": list(dict.fromkeys(list(pick["selection_reasons"]) + ["source_end_coverage"])),
                    })
                    coverage_recovered_count += 1
                    inserted = True
                else:
                    msg = {"region": "source_end", "start_seconds": retained[-1]["pts_seconds"], "end_seconds": round(duration_s, 6), "gap_seconds": round(trail_gap, 3), "reason": "no_candidate_frame_in_interval"}
                    if msg not in coverage_limitations:
                        coverage_limitations.append(msg)

        if not inserted:
            break

    retained.sort(key=lambda k: k["pts_seconds"])
    filtered_keyframes: list[dict[str, Any]] = []
    for idx, kf in enumerate(retained, start=1):
        kf_id = f"kf_{idx:04d}"
        filtered_keyframes.append(
            {
                "frame_id": kf_id,
                "source_clip_id": source_clip_id,
                "pts_seconds": kf["pts_seconds"],
                "raw_pts_seconds": kf["raw_pts_seconds"],
                "timestamp": kf["timestamp"],
                "scene_id": _find_scene_id(kf["pts_seconds"]),
                "width": kf["width"],
                "height": kf["height"],
                "selection_reasons": kf["selection_reasons"],
                "metrics": kf["metrics"],
                "relative_path": f"keyframes/{kf_id}.jpg",
                "_jpeg_bytes": kf["_jpeg_bytes"],
            }
        )

    # Final coverage validation metrics
    pts_list = [k["pts_seconds"] for k in filtered_keyframes]
    lead_gap_final = pts_list[0] if pts_list else duration_s
    trail_gap_final = max(0.0, duration_s - pts_list[-1]) if pts_list else duration_s
    inter_gaps = [pts_list[i + 1] - pts_list[i] for i in range(len(pts_list) - 1)]
    max_inter_gap_final = max(inter_gaps) if inter_gaps else 0.0
    max_total_gap_final = max([lead_gap_final, trail_gap_final] + inter_gaps) if pts_list else duration_s
    coverage_validation = {
        "max_allowed_gap_seconds": round(max_allowed_gap_s, 3),
        "lead_gap_seconds": round(lead_gap_final, 3),
        "trail_gap_seconds": round(trail_gap_final, 3),
        "max_inter_gap_seconds": round(max_inter_gap_final, 3),
        "max_total_gap_seconds": round(max_total_gap_final, 3),
        "within_limit": bool(max_total_gap_final <= max_allowed_gap_s + 1e-2),
        "coverage_recovered_count": coverage_recovered_count,
        "coverage_limitations": coverage_limitations,
    }

    # Build interval summaries (strictly measurable visual signals).
    motion_intervals = _group_intervals(
        samples,
        lambda s: (s["motion_score"] >= profile.motion_peak_threshold, s["motion_score"]),
        min_duration_s=0.2,
        max_gap_s=0.6,
    )
    reaction_candidates = _group_intervals(
        samples,
        lambda s: (
            s["upper_center_motion"] >= profile.reaction_zone_threshold
            or s["outer_zone_motion"] >= profile.reaction_zone_threshold * 1.15,
            max(s["upper_center_motion"], s["outer_zone_motion"]),
        ),
        min_duration_s=0.2,
        max_gap_s=0.6,
    )
    for rc in reaction_candidates:
        rc["signal_type"] = "measurable_pixel_motion_in_upper_center_or_outer_zone"
        rc["semantic_claim"] = "none — candidate only for future Antigravity interpretation (not emotion recognition)"

    # Visual quality findings (recommend correction first, NEVER remove footage).
    blur_vals = [s["blur_laplacian_var"] for s in samples] or [0.0]
    median_blur = float(np.median(blur_vals))
    blur_thresh = min(45.0, median_blur * 0.45) if median_blur > 0 else 30.0

    quality_findings: list[dict[str, Any]] = []
    for label, pred in [
        ("potential_blur", lambda s: (s["blur_laplacian_var"] < blur_thresh, max(0.0, blur_thresh - s["blur_laplacian_var"]))),
        ("dark_or_black_frame", lambda s: (s["exposure_mean_luma"] < 18.0, 255.0 - s["exposure_mean_luma"])),
        ("underexposed", lambda s: (18.0 <= s["exposure_mean_luma"] < 55.0, 55.0 - s["exposure_mean_luma"])),
        ("overexposed_or_clipped", lambda s: (s["exposure_mean_luma"] > 215.0 or s["clipped_highlights_pct"] > 12.0, s["clipped_highlights_pct"])),
        ("low_contrast", lambda s: (s["contrast_std_luma"] < 22.0, 22.0 - s["contrast_std_luma"])),
        ("potential_camera_shake", lambda s: (s["shake_jitter_score"] >= profile.shake_jitter_threshold, s["shake_jitter_score"])),
    ]:
        ivs = _group_intervals(samples, pred, min_duration_s=0.2, max_gap_s=0.5)
        for iv in ivs:
            quality_findings.append(
                {
                    "issue_type": label,
                    **iv,
                    "recommendation": "review_correction_first",
                    "auto_remove_permitted": False,
                }
            )

    # Targeted inspection candidates: intervals with rapid motion, gradual transitions, or severe quality signals.
    inspection_candidates: list[dict[str, Any]] = []
    for iv in motion_intervals:
        if iv["peak_score"] >= profile.motion_peak_threshold * 1.4 or iv["duration_seconds"] >= 1.0:
            inspection_candidates.append(
                {
                    "candidate_id": f"insp_{len(inspection_candidates) + 1:03d}",
                    "reason": "high_motion_or_rapid_visual_change",
                    "start_seconds": iv["start_seconds"],
                    "end_seconds": iv["end_seconds"],
                    "start_timestamp": iv["start_timestamp"],
                    "end_timestamp": iv["end_timestamp"],
                    "peak_score": iv["peak_score"],
                    "recommended_context_before_s": 1.0,
                    "recommended_context_after_s": 1.0,
                }
            )
    for b in scene_boundaries:
        if b["boundary_type"] == "potential_gradual_transition":
            ts = float(b["pts_seconds"])
            inspection_candidates.append(
                {
                    "candidate_id": f"insp_{len(inspection_candidates) + 1:03d}",
                    "reason": "potential_gradual_transition",
                    "start_seconds": round(max(0.0, ts - 0.8), 6),
                    "end_seconds": round(min(duration_s, ts + 0.8), 6),
                    "start_timestamp": format_timestamp(max(0.0, ts - 0.8)),
                    "end_timestamp": format_timestamp(min(duration_s, ts + 0.8)),
                    "peak_score": b["confidence"],
                    "recommended_context_before_s": 0.5,
                    "recommended_context_after_s": 0.5,
                }
            )

    motion_scores = [s["motion_score"] for s in samples] or [0.0]
    return {
        "decoded_pts_stats": decoded_pts_stats,
        "scenes": scenes,
        "scene_boundaries": scene_boundaries,
        "motion_summary": {
            "mean_motion_score": round(float(np.mean(motion_scores)), 3),
            "max_motion_score": round(float(np.max(motion_scores)), 3),
            "median_motion_score": round(float(np.median(motion_scores)), 3),
            "motion_interval_count": len(motion_intervals),
            "reaction_candidate_count": len(reaction_candidates),
            "note": (
                "No pretrained face/pose/emotion model is bundled or downloaded. "
                "Zone motion scores represent measurable pixel differences only."
            ),
        },
        "motion_intervals": motion_intervals,
        "reaction_gesture_candidates": reaction_candidates,
        "quality_summary": {
            "median_blur_laplacian_var": round(median_blur, 2),
            "blur_warning_threshold": round(blur_thresh, 2),
            "finding_count": len(quality_findings),
            "policy": "recommend_correction_first_never_auto_remove",
        },
        "quality_findings": quality_findings,
        "inspection_candidates": inspection_candidates,
        "keyframes": filtered_keyframes,
        "samples": samples,
        "dedup_stats": {
            "raw_candidates": len(raw_candidates),
            "retained_keyframes": len(filtered_keyframes),
            "filtered_redundant": filtered_out_count,
            "coverage_recovered": coverage_recovered_count,
        },
        "coverage_validation": coverage_validation,
    }
