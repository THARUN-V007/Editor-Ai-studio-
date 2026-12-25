"""Project publishing configuration schema, validation & stable hash (Phase 5B).

Publishing destination, output aspect ratio, composition mode, genre, creative
intensity, and reference profile are strictly INDEPENDENT settings.
Selecting portrait output NEVER auto-selects face-focused cropping.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

CONTENT_TYPES = frozenset({"narrative", "short_vlog", "long_vlog", "custom"})
PUBLISHING_DESTINATIONS = frozenset(
    {
        "instagram_reels",
        "youtube_shorts",
        "youtube_landscape",
        "multiple_platforms",
        "square_social",
        "custom",
    }
)
DESTINATION_DEFAULTS: dict[str, tuple[str, int, int]] = {
    "instagram_reels": ("9:16", 1080, 1920),
    "youtube_shorts": ("9:16", 1080, 1920),
    "youtube_landscape": ("16:9", 1920, 1080),
    "square_social": ("1:1", 1080, 1080),
}
ASPECT_RATIOS = frozenset({"preserve_original", "9:16", "16:9", "1:1", "custom"})
COMPOSITION_MODES = frozenset(
    {
        "preserve_original",
        "centered_landscape",
        "face_focused_portrait",
        "split_layout",
        "ai_adaptive",
        "custom",
    }
)
EDITING_INTENSITIES = frozenset({"adaptive", "minimal", "balanced", "dynamic", "custom"})


def preview_dims_for_aspect(aspect_ratio: str, short_side: int = 480) -> tuple[int, int]:
    """Return even (width, height) review-preview dimensions matching output aspect ratio."""
    s = max(240, (int(short_side) // 2) * 2)
    long = max(2, int(round(s * 16.0 / 9.0 / 2.0)) * 2)
    if aspect_ratio == "9:16":
        return s, long
    if aspect_ratio == "1:1":
        return s, s
    return long, s


def compute_config_hash(pub_cfg: dict[str, Any]) -> str:
    canonical = {
        k: pub_cfg.get(k)
        for k in (
            "content_type",
            "publishing_destination",
            "aspect_ratio",
            "output_resolution",
            "fps",
            "composition_mode",
            "default_anchor_x",
            "default_anchor_y",
            "editing_intensity",
            "reference_profile_id",
            "custom_instructions",
        )
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]


def build_publishing_config(
    *,
    content_type: str,
    publishing_destination: str,
    aspect_ratio: str | None = None,
    width: int | None = None,
    height: int | None = None,
    fps: int | str = "auto",
    composition_mode: str = "preserve_original",
    default_anchor_x: float = 0.5,
    default_anchor_y: float = 0.38,
    editing_intensity: str = "adaptive",
    reference_profile_id: str = "auto",
    custom_instructions: str = "",
) -> dict[str, Any]:
    if content_type not in CONTENT_TYPES:
        raise ValueError(f"Unsupported content_type '{content_type}'. Allowed: {sorted(CONTENT_TYPES)}")
    if publishing_destination not in PUBLISHING_DESTINATIONS:
        raise ValueError(f"Unsupported publishing_destination '{publishing_destination}'.")
    if composition_mode not in COMPOSITION_MODES:
        raise ValueError(f"Unsupported composition_mode '{composition_mode}'. Allowed: {sorted(COMPOSITION_MODES)}")
    if editing_intensity not in EDITING_INTENSITIES:
        raise ValueError(f"Unsupported editing_intensity '{editing_intensity}'.")

    recommended_ar = None
    if publishing_destination in DESTINATION_DEFAULTS:
        d_ar, d_w, d_h = DESTINATION_DEFAULTS[publishing_destination]
        recommended_ar = d_ar
        eff_ar = aspect_ratio or d_ar
        eff_w = int(width or d_w)
        eff_h = int(height or d_h)
    else:
        eff_ar = aspect_ratio or "16:9"
        eff_w = int(width or 1920)
        eff_h = int(height or 1080)

    if eff_ar not in ASPECT_RATIOS:
        raise ValueError(f"Unsupported aspect_ratio '{eff_ar}'.")
    if eff_w <= 0 or eff_h <= 0:
        raise ValueError("Output dimensions must be positive integers.")
    if fps != "auto" and int(fps) not in (24, 25, 30, 50, 60):
        raise ValueError("fps must be 'auto' or one of 24, 25, 30, 50, 60.")

    ax = max(0.0, min(1.0, float(default_anchor_x)))
    ay = max(0.0, min(1.0, float(default_anchor_y)))

    eff_ref = reference_profile_id
    if eff_ref == "auto":
        eff_ref = {
            "narrative": "ref_a_kabil_an",
            "short_vlog": "ref_b_kisteniks",
            "long_vlog": "ref_c_vj_sidhu",
        }.get(content_type, "none")

    warnings: list[str] = []
    if recommended_ar and eff_ar not in (recommended_ar, "preserve_original"):
        warnings.append(
            f"Selected aspect ratio '{eff_ar}' differs from '{publishing_destination}' recommended '{recommended_ar}'."
        )

    cfg = {
        "configured": True,
        "schema_version": "1.1.0",
        "content_type": content_type,
        "publishing_destination": publishing_destination,
        "aspect_ratio": eff_ar,
        "output_resolution": {"width": eff_w, "height": eff_h},
        "fps": fps if fps == "auto" else int(fps),
        "composition_mode": composition_mode,
        "default_anchor_x": round(ax, 3),
        "default_anchor_y": round(ay, 3),
        "editing_intensity": editing_intensity,
        "reference_profile_id": eff_ref,
        "custom_instructions": custom_instructions.strip(),
        "compatibility_warnings": warnings,
    }
    cfg["config_hash"] = compute_config_hash(cfg)
    return cfg


def load_project_config(project_dir: Path) -> dict[str, Any]:
    path = project_dir / "project.json"
    if not path.is_file():
        return {"project_id": project_dir.name, "publishing": {"configured": False}}
    data = json.loads(path.read_text(encoding="utf-8"))
    pub = data.get("publishing")
    if not isinstance(pub, dict):
        data["publishing"] = {"configured": False}
    elif pub.get("configured"):
        pub.setdefault("composition_mode", "preserve_original")
        pub.setdefault("default_anchor_x", 0.5)
        pub.setdefault("default_anchor_y", 0.38)
        pub["config_hash"] = compute_config_hash(pub)
    return data


def save_project_publishing_config(project_dir: Path, pub_cfg: dict[str, Any]) -> dict[str, Any]:
    path = project_dir / "project.json"
    project_dir.mkdir(parents=True, exist_ok=True)
    data = load_project_config(project_dir)
    cfg = dict(pub_cfg)
    cfg["config_hash"] = compute_config_hash(cfg)
    data["publishing"] = cfg
    data["genre"] = cfg["content_type"] if cfg["content_type"] != "custom" else data.get("genre", "narrative")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data
