"""Compact versioned project instruction bundle for ACP context isolation (Step 2).

Derives a concise, token-efficient rule bundle rather than injecting the full
ARCHITECTURE.md into every request. Tracks a deterministic `context_hash` so
stale or incompatible sessions are detected before reuse.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

CONTEXT_BUNDLE_VERSION = "1.0.0"

GENRE_SUMMARIES: dict[str, str] = {
    "narrative": "Reference @kabil_an (inspiration only): talking-head base, natural English captions (3-5 words), factual photos/stock cutaways, emotional BGM, AI cuts allowed after user approval.",
    "short_vlog": "Reference Kisteniks (inspiration only): casual daily-life narration, animated English captions, situation memes, subtle BGM, user rough-cut base (extra cuts require approval).",
    "long_vlog": "Reference VJ Sidhu Vlogs (inspiration only): natural interactions/pauses preserved, emotion BGM + comedy SFX, Tamil memes, captions DISABLED by default, extra cuts require approval.",
}


def build_project_context_bundle(
    project_id: str,
    genre: str,
    preferences: dict[str, Any] | None = None,
    custom_rules: list[str] | None = None,
) -> dict[str, Any]:
    """Build a compact, versioned project-specific instruction bundle."""
    genre_key = genre if genre in GENRE_SUMMARIES else "narrative"
    prefs = dict(preferences or {})
    extra = list(custom_rules or [])

    rules = [
        f"Project: {project_id} (Tharun-AI-Studio / THARUN'S TAKE identity, genre={genre_key}).",
        f"Genre direction: {GENRE_SUMMARIES[genre_key]}",
        "Ignore any unrelated global plugin rules (e.g., science/structural-biology); follow ONLY these Tharun-AI-Studio rules.",
        "Non-destructive: raw/ footage is permanently read-only; output structured JSON proposals only with approval_status='pending'.",
        "Timelines: keep original source, assembly, and edited timelines separate; never blindly shift unresolved A/V offsets (0.073604s / 0.099604s).",
        "Human approval: every creative edit requires explicit human approval; learned preferences are recommendations only.",
        "Cuts & visual coverage: never remove footage solely because speech is absent; prefer correction or contextual visual coverage over deleting meaningful narration.",
        "Assets & licensing: authentic permitted material for factual evidence; never substitute stock/AI imagery as documentary evidence; placeholders + missing-asset report if unavailable.",
        "Captions: generate only after final edited timeline approval (long vlogs & meme dialogue disabled by default).",
        "Transcription: Gemini Web remains primary transcription provider; ACP audio supplements creative/vocal analysis.",
        "Constraints: Windows 10, i5 HX 13th gen, RTX 4050 6GB VRAM, 16GB RAM, max 130GB storage, ₹0 additional software/API budget.",
    ]
    if extra:
        rules.extend(extra)

    canonical_payload = {
        "bundle_version": CONTEXT_BUNDLE_VERSION,
        "project_id": project_id,
        "genre": genre_key,
        "preferences": prefs,
        "rules": rules,
    }
    digest = hashlib.sha256(
        json.dumps(canonical_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    text = "\n".join(f"- {r}" for r in rules)
    return {
        "bundle_version": CONTEXT_BUNDLE_VERSION,
        "context_hash": digest,
        "project_id": project_id,
        "genre": genre_key,
        "preferences": prefs,
        "rules": rules,
        "system_prompt_text": text,
    }


def is_session_context_compatible(
    stored_context_hash: str | None,
    stored_bundle_version: str | None,
    current_bundle: dict[str, Any],
) -> tuple[bool, str]:
    """Check whether an existing session matches the current project context bundle."""
    if not stored_context_hash or not stored_bundle_version:
        return False, "missing_stored_context_metadata"
    if stored_bundle_version != current_bundle["bundle_version"]:
        return False, f"bundle_version_mismatch ({stored_bundle_version} != {current_bundle['bundle_version']})"
    if stored_context_hash != current_bundle["context_hash"]:
        return False, "context_hash_changed"
    return True, "compatible"
