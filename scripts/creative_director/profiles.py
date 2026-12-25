"""Genre-specific creative profiles and automatic editing intensity (Steps 5 & 6).

References are broad creative inspiration for developing THARUN'S TAKE identity —
never templates to copy verbatim. Intensity settings are configurable defaults,
not rigid effect quotas.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CreativeGenreProfile:
    genre: str
    reference_name: str
    reference_url: str | None
    verification_note: str
    base_captions_enabled: bool
    meme_dialogue_captions: bool
    ai_cuts_allowed_after_approval: bool
    default_intensity: str
    goals: list[str]


GENRE_CREATIVE_PROFILES: dict[str, CreativeGenreProfile] = {
    "narrative": CreativeGenreProfile(
        genre="narrative",
        reference_name="@kabil_an",
        reference_url="https://youtube.com/shorts/XZFKFR8PjRk?si=BOg2u5BsuPaIbP1B",
        verification_note="User-provided reference URL; video contents not independently watched in Phase 4.9.",
        base_captions_enabled=True,
        meme_dialogue_captions=False,
        ai_cuts_allowed_after_approval=True,
        default_intensity="balanced",
        goals=[
            "Strong opening hook without unnecessary effects.",
            "Original speaker footage as primary visual base.",
            "Authentic photos, permitted factual footage, and stock visuals illustrating story.",
            "Contextual overlays, split-screen, PiP, and full-screen cutaways when useful.",
            "Emotional progression, selective emphasis zooms, and engaging final English captions.",
        ],
    ),
    "short_vlog": CreativeGenreProfile(
        genre="short_vlog",
        reference_name="Kisteniks",
        reference_url=None,
        verification_note="Based on user-described style; not a verified specific reference video.",
        base_captions_enabled=True,
        meme_dialogue_captions=False,
        ai_cuts_allowed_after_approval=False,
        default_intensity="high",
        goals=[
            "Compact daily-life storytelling with natural narration.",
            "Comfortable fast pacing using user rough-cut base (extra cuts require approval).",
            "Subtle BGM, relevant meme overlays, and contextual comedy SFX.",
            "Preserve interesting silent actions and engaging final English captions.",
        ],
    ),
    "long_vlog": CreativeGenreProfile(
        genre="long_vlog",
        reference_name="VJ Sidhu Vlogs",
        reference_url=None,
        verification_note="General creative reference profile based on user guidance.",
        base_captions_enabled=False,
        meme_dialogue_captions=False,
        ai_cuts_allowed_after_approval=False,
        default_intensity="low",
        goals=[
            "Natural event progression preserving meaningful interactions, reactions, and pauses.",
            "Context-sensitive BGM changes, situational comedy, Tamil memes, and purposeful SFX.",
            "Environmental sound preservation; avoid excessive rapid cuts and transitions.",
            "Captions disabled by default.",
        ],
    ),
}

INTENSITY_LEVELS: dict[str, dict[str, str]] = {
    "low": {
        "cut_frequency": "minimal_natural",
        "visual_insert_frequency": "selective",
        "zoom_usage": "rare_emphasis",
        "transition_complexity": "simple_cuts",
        "meme_frequency": "minimal",
        "sfx_frequency": "sparse",
        "bgm_energy": "subtle",
        "caption_animation_hint": "clean_minimal",
    },
    "balanced": {
        "cut_frequency": "story_driven",
        "visual_insert_frequency": "moderate_contextual",
        "zoom_usage": "selective_key_points",
        "transition_complexity": "subtle_motivated",
        "meme_frequency": "occasional_situational",
        "sfx_frequency": "moderate_purposeful",
        "bgm_energy": "adaptive_emotional",
        "caption_animation_hint": "3_5_word_groups_selective_emphasis",
    },
    "high": {
        "cut_frequency": "energetic_comfortable",
        "visual_insert_frequency": "frequent_contextual",
        "zoom_usage": "active_emphasis",
        "transition_complexity": "snappy_clean",
        "meme_frequency": "situational_comedy",
        "sfx_frequency": "active_comedic",
        "bgm_energy": "upbeat_adaptive",
        "caption_animation_hint": "dynamic_3_5_word_groups",
    },
}


def resolve_editing_intensity(
    genre: str,
    requested_intensity: str = "auto",
    motion_mean_score: float = 0.0,
    speech_density: float = 0.5,
    emotional_tone: str = "neutral",
) -> dict[str, Any]:
    """Resolve effective editing intensity while avoiding rigid effect quotas."""
    profile = GENRE_CREATIVE_PROFILES.get(genre, GENRE_CREATIVE_PROFILES["narrative"])
    req = requested_intensity.strip().lower()
    if req in INTENSITY_LEVELS:
        level = req
        reason = f"Explicit user/project override: '{req}'."
    else:
        level = profile.default_intensity
        reasons = [f"Genre default for '{profile.genre}' is '{level}'."]
        if emotional_tone in ("reflective", "serious", "emotional") and level == "high":
            level = "balanced"
            reasons.append("Softened from high to balanced to avoid overediting emotional content.")
        elif motion_mean_score >= 10.0 and profile.genre == "short_vlog":
            level = "high"
            reasons.append("High measured visual activity supports energetic pacing.")
        elif speech_density < 0.35 and profile.genre == "long_vlog":
            level = "low"
            reasons.append("Lower speech density favors natural pacing and preserving ambient moments.")
        reason = " ".join(reasons)

    return {
        "requested": req,
        "effective_level": level,
        "guidance": dict(INTENSITY_LEVELS[level]),
        "reason": reason,
        "rigid_effect_quotas": False,
    }
