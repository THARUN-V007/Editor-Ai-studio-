"""Structured creator reference profiles & weekly trend cache (Phase 5.0 / 5.7).

Separates directly observed patterns from user-described tendencies and honestly
marks inaccessible URLs (e.g. non-downloaded YouTube Shorts) as unverified.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

TREND_CACHE_TTL_S = 7 * 24 * 3600  # ~7 days (no continuous scraping)

DEFAULT_STYLE_LIBRARY: dict[str, Any] = {
    "schema_version": "1.0.0",
    "brand_identity": "THARUN'S TAKE",
    "brand_palette": {
        "midnight_navy": "#16213E",
        "coral": "#FF6F59",
        "cream": "#F7EFE2",
        "sand": "#EFE6D6",
    },
    "profiles": {
        "narrative": {
            "profile_id": "ref_a_kabil_an",
            "creator": "@kabil_an",
            "reference_url": "https://youtube.com/shorts/XZFKFR8PjRk?si=BOg2u5BsuPaIbP1B",
            "verification_status": "inaccessible_url_not_downloaded",
            "basis": "user_supplied_description_and_url_only",
            "patterns": [
                {
                    "technique": "speaker_first_base",
                    "creative_purpose": "Preserve authentic talking-head connection as primary visual base",
                    "when_to_use": "Emotional delivery, key arguments, direct-to-camera hooks",
                    "when_to_avoid": "Long static blocks describing abstract/external events",
                    "related_template": "CinematicPunchHint",
                    "evidence_type": "user_described_not_frame_verified",
                },
                {
                    "technique": "contextual_broll_and_factual_inserts",
                    "creative_purpose": "Support real-world stories and abstract ideas visually",
                    "when_to_use": "Narration references places, feelings, events, or concepts",
                    "when_to_avoid": "Distracting arbitrary stock or during sincere eye-contact payoff",
                    "related_template": "ImagePanZoom",
                    "evidence_type": "user_described_not_frame_verified",
                },
                {
                    "technique": "selective_text_emphasis_and_cards",
                    "creative_purpose": "Highlight key thesis phrases without cluttering the frame",
                    "when_to_use": "Opening hook, central pivot, takeaway statement",
                    "when_to_avoid": "Every spoken sentence (reserve dialogue captions for Phase 8)",
                    "related_template": "AnimatedTextEmphasis",
                    "evidence_type": "user_described_not_frame_verified",
                },
                {
                    "technique": "subtle_punch_in_pivot",
                    "creative_purpose": "Signal narrative turn into direct advice",
                    "when_to_use": "Key emotional call-to-action or realization",
                    "when_to_avoid": "Continuous jittery zooming on every cut",
                    "related_template": "CinematicPunchHint",
                    "evidence_type": "user_described_not_frame_verified",
                },
            ],
            "future_phase_notes": {
                "phase_6_audio": "Emotional/motivational minimal BGM with ducking underneath speech",
                "phase_7_color": "Balanced warm natural indoor lighting, clean skin tones",
                "phase_8_captions": "Natural English 3-5 word animated groups, dynamic non-obstructing placement",
            },
        },
        "short_vlog": {
            "profile_id": "ref_b_kisteniks",
            "creator": "Kisteniks",
            "reference_url": None,
            "verification_status": "user_described_no_reference_video",
            "basis": "user_supplied_description",
            "patterns": [
                {
                    "technique": "situational_reaction_graphics",
                    "creative_purpose": "Amplify casual daily-life comedic beats",
                    "when_to_use": "Awkward, surprising, or ironic moments",
                    "when_to_avoid": "Serious or sincere moments",
                    "related_template": "MemeReactionReveal",
                    "evidence_type": "user_described_not_frame_verified",
                },
                {
                    "technique": "fast_comfortable_pacing",
                    "creative_purpose": "Maintain lightness without chaotic jump-cuts",
                    "when_to_use": "Transitions between daily scenes",
                    "when_to_avoid": "Cutting off punchlines or natural reactions",
                    "related_template": "ContextualTransitionWipe",
                    "evidence_type": "user_described_not_frame_verified",
                },
            ],
            "future_phase_notes": {
                "phase_6_audio": "Subtle upbeat BGM + timed comedy SFX",
                "phase_7_color": "Clean natural daylight consistency",
                "phase_8_captions": "Natural English animated captions (meme dialogue disabled)",
            },
        },
        "long_vlog": {
            "profile_id": "ref_c_vj_sidhu",
            "creator": "VJ Sidhu Vlogs",
            "reference_url": None,
            "verification_status": "user_described_no_reference_video",
            "basis": "user_supplied_description",
            "patterns": [
                {
                    "technique": "preserve_interactions_and_pauses",
                    "creative_purpose": "Let natural group chemistry and locations breathe",
                    "when_to_use": "Conversations, travel ambience, comedic/emotional beats",
                    "when_to_avoid": "Aggressive rapid cutting or wall-to-wall graphics",
                    "related_template": "LowerThird",
                    "evidence_type": "user_described_not_frame_verified",
                },
            ],
            "future_phase_notes": {
                "phase_6_audio": "Emotion-based BGM transitions + situational comedy SFX",
                "phase_7_color": "Natural location matching",
                "phase_8_captions": "Disabled by default (manual opt-in per project)",
            },
        },
    },
}


def ensure_style_library(workspace_root: Path) -> dict[str, Any]:
    path = workspace_root / "config" / "reference_style_library.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(DEFAULT_STYLE_LIBRARY, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return dict(DEFAULT_STYLE_LIBRARY)


def get_trend_cache(workspace_root: Path, force_refresh: bool = False) -> dict[str, Any]:
    """Lightweight ~7-day cached editing-style library summary (no continuous scraping)."""
    cache_path = workspace_root / "cache" / "trend_intelligence.json"
    if not force_refresh and cache_path.is_file():
        age_s = time.time() - cache_path.stat().st_mtime
        if age_s < TREND_CACHE_TTL_S:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            data["cache_hit"] = True
            data["age_hours"] = round(age_s / 3600.0, 2)
            return data

    lib = ensure_style_library(workspace_root)
    payload = {
        "schema_version": "1.0.0",
        "refreshed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "ttl_days": 7,
        "scraping_enabled": False,
        "note": "Derived from local creator-reference profiles only. External social scraping is disabled; refresh weekly on demand or with user-supplied references.",
        "entries": [
            {
                "genre": genre,
                "creator_reference": prof["creator"],
                "verification_status": prof["verification_status"],
                "recommended_templates": sorted({p["related_template"] for p in prof["patterns"]}),
                "pattern_count": len(prof["patterns"]),
            }
            for genre, prof in lib["profiles"].items()
        ],
        "cache_hit": False,
        "age_hours": 0.0,
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def build_reference_analysis_prompt(
    reference_name: str,
    genre: str,
    reference_url: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Generate a structured Gemini Web manual reference-analysis handoff prompt."""
    url_line = f"Reference URL: {reference_url}\n" if reference_url else "Reference URL: (local clip uploaded manually)\n"
    prompt = (
        "Analyze the general editing style of this video reference for Tharun-AI-Studio "
        "(extract GENERAL techniques only — do NOT copy copyrighted graphics, branding, or exact scripts).\n"
        f"Reference Name: {reference_name}\n"
        f"Genre: {genre}\n"
        f"{url_line}"
        f"Extra Notes: {notes or 'None'}\n\n"
        "Respond with ONLY a valid JSON object matching:\n"
        "{\n"
        f'  "creator": "{reference_name}",\n'
        f'  "genre": "{genre}",\n'
        '  "verification_status": "gemini_manual_video_analysis",\n'
        '  "camera_movement_patterns": ["..."],\n'
        '  "framing_patterns": ["..."],\n'
        '  "motion_graphic_characteristics": ["..."],\n'
        '  "visual_pacing": "...",\n'
        '  "transition_patterns": ["..."],\n'
        '  "asset_placement": ["..."],\n'
        '  "emotional_editing_characteristics": ["..."],\n'
        '  "typography_preferences": "...",\n'
        '  "techniques_to_avoid": ["..."],\n'
        '  "reusable_editing_guidance": ["..."],\n'
        '  "patterns": [{"technique":"...","creative_purpose":"...","when_to_use":"...","when_to_avoid":"...","related_template":"AnimatedTextEmphasis","evidence_type":"timestamped_observation"}]\n'
        "}"
    )
    return {
        "reference_name": reference_name,
        "genre": genre,
        "reference_url": reference_url,
        "prompt_text": prompt,
        "handoff_note": "If the URL is inaccessible, upload a permitted local reference clip or contact sheet to Gemini Web, then paste the JSON response back into the Reference workspace.",
    }


def validate_and_import_reference_profile(
    workspace_root: Path,
    raw_text: str,
    profile_key: str,
    reference_url: str | None = None,
) -> dict[str, Any]:
    """Validate and persist a Gemini Web reference-analysis JSON into `config/reference_style_library.json`."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        return {"valid": False, "errors": [f"Malformed JSON: line {exc.lineno}, col {exc.colno}: {exc.msg}"]}

    if not isinstance(parsed, dict):
        return {"valid": False, "errors": ["JSON response must be an object."]}

    required = ("creator", "genre", "patterns")
    errors = [f"Missing required field '{k}'." for k in required if k not in parsed]
    if "patterns" in parsed and not isinstance(parsed["patterns"], list):
        errors.append("'patterns' must be a list.")
    if errors:
        return {"valid": False, "errors": errors}

    lib = ensure_style_library(workspace_root)
    entry = {
        "profile_id": f"ref_custom_{profile_key}",
        "creator": str(parsed["creator"]),
        "reference_url": reference_url or parsed.get("reference_url"),
        "verification_status": str(parsed.get("verification_status") or "gemini_manual_video_analysis"),
        "basis": "imported_manual_analysis_json",
        "camera_movement_patterns": list(parsed.get("camera_movement_patterns") or []),
        "framing_patterns": list(parsed.get("framing_patterns") or []),
        "motion_graphic_characteristics": list(parsed.get("motion_graphic_characteristics") or []),
        "visual_pacing": str(parsed.get("visual_pacing") or ""),
        "transition_patterns": list(parsed.get("transition_patterns") or []),
        "asset_placement": list(parsed.get("asset_placement") or []),
        "emotional_editing_characteristics": list(parsed.get("emotional_editing_characteristics") or []),
        "typography_preferences": str(parsed.get("typography_preferences") or ""),
        "techniques_to_avoid": list(parsed.get("techniques_to_avoid") or []),
        "reusable_editing_guidance": list(parsed.get("reusable_editing_guidance") or []),
        "patterns": list(parsed["patterns"]),
    }
    lib.setdefault("profiles", {})[profile_key] = entry
    path = workspace_root / "config" / "reference_style_library.json"
    path.write_text(json.dumps(lib, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"valid": True, "profile_key": profile_key, "profile": entry, "errors": []}
