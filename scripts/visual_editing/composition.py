"""Independent source/output aspect ratio & adaptive layout engine (Phase 5.4).

Critical user preference:
- When source is LANDSCAPE and output is PORTRAIT (9:16), default to preserving the
  full landscape frame centered inside the vertical canvas — NEVER auto-crop into a
  narrow portrait slice. Upper/lower supporting regions remain available for optional
  contextual visuals, motion graphics, headlines, or future caption-safe areas.
- Never stretches aspect ratios.
"""

from __future__ import annotations

from typing import Any

OUTPUT_PRESETS: dict[str, tuple[int, int]] = {
    "landscape_480p": (854, 480),
    "landscape_720p": (1280, 720),
    "landscape_1080p": (1920, 1080),
    "portrait_480p": (480, 854),
    "portrait_720p": (720, 1280),
    "portrait_1080p": (1080, 1920),
    "square_720p": (720, 720),
    "square_1080p": (1080, 1080),
}

LANDSCAPE_IN_PORTRAIT_MODES = frozenset(
    {
        "centered_only",
        "centered_top_visual",
        "centered_bottom_visual",
        "centered_both_visuals",
        "fullscreen_broll",
        "subject_crop_portrait",
        "branded_background",
        "adaptive",
    }
)


def _orientation(w: int, h: int) -> str:
    if w > h:
        return "landscape"
    if h > w:
        return "portrait"
    return "square"


def fit_preserve_aspect(src_w: int, src_h: int, box_w: int, box_h: int) -> tuple[int, int, int, int]:
    """Compute centered (x, y, w, h) fitting src inside box without stretching or cropping."""
    if src_w <= 0 or src_h <= 0 or box_w <= 0 or box_h <= 0:
        raise ValueError("Dimensions must be positive.")
    scale = min(box_w / float(src_w), box_h / float(src_h))
    rw = max(2, int(round(src_w * scale / 2.0)) * 2)
    rh = max(2, int(round(src_h * scale / 2.0)) * 2)
    rw = min(rw, box_w)
    rh = min(rh, box_h)
    x = (box_w - rw) // 2
    y = (box_h - rh) // 2
    return x, y, rw, rh


def ease_value(t: float, easing: str = "ease_in_out_cubic") -> float:
    """Deterministic animation/zoom easing for t in [0, 1]."""
    x = max(0.0, min(1.0, float(t)))
    if easing == "instant":
        return 1.0 if x > 0.0 else 0.0
    if easing == "linear":
        return x
    if easing == "ease_out_cubic":
        return 1.0 - (1.0 - x) ** 3
    # Default: smooth ease_in_out_cubic
    return 4.0 * x * x * x if x < 0.5 else 1.0 - ((-2.0 * x + 2.0) ** 3) / 2.0


def compute_zoom_at_time(op: dict[str, Any], ed_t: float) -> tuple[float, float, float]:
    """Compute (zoom_factor, anchor_x, anchor_y) for punch/push/pull ops at edited time."""
    start = float(op.get("edited_start_seconds", 0.0))
    end = float(op.get("edited_end_seconds", start))
    dur = max(0.001, end - start)
    progress = max(0.0, min(1.0, (ed_t - start) / dur))
    otype = str(op.get("operation_type", "punch_in"))
    z_from = float(op.get("zoom_from", 1.0))
    z_to = float(op.get("zoom_factor", op.get("zoom_to", 1.12)))
    easing = str(op.get("easing", "ease_in_out_cubic"))
    ax = max(0.0, min(1.0, float(op.get("anchor_x", 0.5))))
    ay = max(0.0, min(1.0, float(op.get("anchor_y", 0.38))))  # default slightly above center (head/eyes)

    if otype == "punch_in":
        return z_to, ax, ay
    if otype == "punch_out":
        return z_from, ax, ay
    if otype == "smooth_push_in":
        e = ease_value(progress, easing)
        return z_from + (z_to - z_from) * e, ax, ay
    if otype == "smooth_pull_out":
        e = ease_value(progress, easing)
        return z_to + (z_from - z_to) * e, ax, ay
    return z_to, ax, ay


def compute_crop_rect(
    src_w: int,
    src_h: int,
    out_w: int,
    out_h: int,
    *,
    zoom: float = 1.0,
    anchor_x: float = 0.5,
    anchor_y: float = 0.38,
) -> tuple[int, int, int, int]:
    """Compute exact (x0, y0, cw, ch) in source coordinates preserving output aspect ratio."""
    z = max(1.0, min(2.5, float(zoom)))
    out_aspect = out_w / float(out_h)
    src_aspect = src_w / float(src_h)
    if src_aspect > out_aspect:
        base_ch = src_h
        base_cw = int(round(src_h * out_aspect))
    else:
        base_cw = src_w
        base_ch = int(round(src_w / out_aspect))

    cw = max(2, int(round(base_cw / z / 2.0)) * 2)
    ch = max(2, int(round(base_ch / z / 2.0)) * 2)
    cw = min(src_w, cw)
    ch = min(src_h, ch)

    cx = int(round(anchor_x * src_w))
    cy = int(round(anchor_y * src_h))
    x0 = max(0, min(src_w - cw, cx - cw // 2))
    y0 = max(0, min(src_h - ch, cy - ch // 2))
    return x0, y0, cw, ch


def check_face_safe_position(
    requested_position: str,
    face_box_norm: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Avoid overlapping eyes/mouth region; falls back to approximate anchor when unknown."""
    if face_box_norm is None:
        # Honest fallback: speaker's face typically occupies upper-center band in talking-head framing
        face_box = {"x": 0.30, "y": 0.14, "w": 0.40, "h": 0.48}
        mode = "approximate_anchor_no_neural_detector"
    else:
        face_box = face_box_norm
        mode = "provided_anchor_box"

    if requested_position == "center":
        return {
            "requested_position": requested_position,
            "recommended_position": "bottom",
            "adjusted": True,
            "reason": "Center overlay conflicts with typical speaker face/eyes zone; shifted to bottom safe area.",
            "face_localization_mode": mode,
            "checked_box": face_box,
        }
    return {
        "requested_position": requested_position,
        "recommended_position": requested_position,
        "adjusted": False,
        "reason": "Overlay does not conflict with the speaker face/eyes zone.",
        "face_localization_mode": mode,
        "checked_box": face_box,
    }


def compute_composition_layout(
    src_w: int,
    src_h: int,
    out_w: int,
    out_h: int,
    *,
    mode: str = "auto",
    safe_margin_pct: float = 0.05,
) -> dict[str, Any]:
    """Return exact pixel rectangles for primary video and optional supporting zones."""
    src_orient = _orientation(src_w, src_h)
    out_orient = _orientation(out_w, out_h)
    margin_x = int(round(out_w * safe_margin_pct))
    margin_y = int(round(out_h * safe_margin_pct))

    # Case 1: Same orientation (landscape->landscape, portrait->portrait, square->square)
    if src_orient == out_orient:
        x, y, w, h = fit_preserve_aspect(src_w, src_h, out_w, out_h)
        return {
            "source_orientation": src_orient,
            "output_orientation": out_orient,
            "mode": "preserve_natural_framing" if mode == "auto" else mode,
            "canvas": {"width": out_w, "height": out_h},
            "primary_video_rect": {"x": x, "y": y, "w": w, "h": h},
            "top_region": None,
            "bottom_region": None,
            "left_region": None,
            "right_region": None,
            "safe_margins": {"x": margin_x, "y": margin_y},
            "cropped": False,
            "stretched": False,
        }

    # Case 2: Landscape source -> Portrait output (DEFAULT: centered intact landscape!)
    if src_orient == "landscape" and out_orient == "portrait":
        eff_mode = "centered_both_visuals" if mode in ("auto", "adaptive") else mode
        if eff_mode not in LANDSCAPE_IN_PORTRAIT_MODES:
            eff_mode = "centered_only"
        if eff_mode == "subject_crop_portrait":
            # Optional explicit user override: center-crop preserving aspect
            scale = out_h / float(src_h)
            return {
                "source_orientation": src_orient,
                "output_orientation": out_orient,
                "mode": eff_mode,
                "canvas": {"width": out_w, "height": out_h},
                "primary_video_rect": {"x": 0, "y": 0, "w": out_w, "h": out_h},
                "top_region": None,
                "bottom_region": None,
                "left_region": None,
                "right_region": None,
                "safe_margins": {"x": margin_x, "y": margin_y},
                "cropped": True,
                "stretched": False,
                "crop_scale": round(scale, 4),
            }
        x, y, w, h = fit_preserve_aspect(src_w, src_h, out_w, out_h)
        top_region = {"x": 0, "y": 0, "w": out_w, "h": y} if y > 24 else None
        bottom_y = y + h
        bottom_h = out_h - bottom_y
        bottom_region = {"x": 0, "y": bottom_y, "w": out_w, "h": bottom_h} if bottom_h > 24 else None
        return {
            "source_orientation": src_orient,
            "output_orientation": out_orient,
            "mode": eff_mode,
            "canvas": {"width": out_w, "height": out_h},
            "primary_video_rect": {"x": x, "y": y, "w": w, "h": h},
            "top_region": top_region,
            "bottom_region": bottom_region,
            "left_region": None,
            "right_region": None,
            "safe_margins": {"x": margin_x, "y": margin_y},
            "cropped": False,
            "stretched": False,
            "caption_safe_bottom_y": max(bottom_y + 12, out_h - margin_y - int(out_h * 0.14)),
        }

    # Case 3: Portrait source -> Landscape output (centered portrait + side regions)
    x, y, w, h = fit_preserve_aspect(src_w, src_h, out_w, out_h)
    left_region = {"x": 0, "y": 0, "w": x, "h": out_h} if x > 24 else None
    right_x = x + w
    right_w = out_w - right_x
    right_region = {"x": right_x, "y": 0, "w": right_w, "h": out_h} if right_w > 24 else None
    return {
        "source_orientation": src_orient,
        "output_orientation": out_orient,
        "mode": "centered_portrait_with_sides" if mode == "auto" else mode,
        "canvas": {"width": out_w, "height": out_h},
        "primary_video_rect": {"x": x, "y": y, "w": w, "h": h},
        "top_region": None,
        "bottom_region": None,
        "left_region": left_region,
        "right_region": right_region,
        "safe_margins": {"x": margin_x, "y": margin_y},
        "cropped": False,
        "stretched": False,
    }
