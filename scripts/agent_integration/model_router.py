"""Dynamic AI model routing foundation based on task complexity & quota (Step 8).

Uses officially discovered `agy models` IDs. Does not assume unmeasured pricing
differences; logs selection rationale, validation outcome, and bounded escalation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DETERMINISTIC_TASKS = frozenset(
    {
        "timestamp_conversion",
        "json_schema_validation",
        "file_hashing",
        "crop_calculation",
        "manifest_merging",
        "cache_lookup",
        "timeline_arithmetic",
    }
)


@dataclass(frozen=True)
class ModelRouteDecision:
    use_ai: bool
    model_id: str | None
    thinking_level: str | None
    task_complexity: str
    reason: str
    escalated_from: str | None = None


def route_task(
    task_type: str,
    complexity: str,
    quota_state: str,
    available_models: list[str] | None = None,
    previous_failed_model: str | None = None,
    escalation_reason: str | None = None,
) -> ModelRouteDecision:
    """Choose whether to run locally or select an appropriate ACP model/effort."""
    if task_type in DETERMINISTIC_TASKS or complexity == "deterministic_local":
        return ModelRouteDecision(
            use_ai=False,
            model_id=None,
            thinking_level=None,
            task_complexity="deterministic_local",
            reason=f"Task '{task_type}' is deterministic and handled locally in Python without AI.",
        )

    if quota_state == "EXHAUSTED":
        return ModelRouteDecision(
            use_ai=False,
            model_id=None,
            thinking_level=None,
            task_complexity=complexity,
            reason="Quota is EXHAUSTED; pausing AI request and preserving state.",
        )

    avail = set(available_models or [
        "gemini-helium-low",
        "gemini-helium-medium",
        "gemini-helium-high",
        "gemini-helium-xhigh",
        "gemini-4-hydrogen-low",
        "gemini-4-hydrogen-medium",
        "gemini-4-hydrogen-high",
        "gemini-4-hydrogen-xhigh",
    ])

    def _pick(candidates: list[str]) -> str:
        for c in candidates:
            if c in avail:
                return c
        return sorted(avail)[0] if avail else "gemini-helium-medium"

    # Bounded escalation after validation failure or ambiguity.
    if previous_failed_model is not None:
        if previous_failed_model.endswith("-low"):
            nxt = _pick(["gemini-helium-medium", "gemini-4-hydrogen-medium", "gemini-helium-high"])
            lvl = "medium"
        elif previous_failed_model.endswith("-medium"):
            nxt = _pick(["gemini-helium-high", "gemini-4-hydrogen-high"])
            lvl = "high"
        else:
            return ModelRouteDecision(
                use_ai=False,
                model_id=None,
                thinking_level=None,
                task_complexity=complexity,
                reason="Escalation cap reached; stop automatic retries and request human review.",
                escalated_from=previous_failed_model,
            )
        return ModelRouteDecision(
            use_ai=True,
            model_id=nxt,
            thinking_level=lvl,
            task_complexity=complexity,
            reason=escalation_reason or f"Escalated from {previous_failed_model} after inadequate output.",
            escalated_from=previous_failed_model,
        )

    if complexity == "low":
        chosen = _pick(["gemini-helium-low", "gemini-4-hydrogen-low"])
        return ModelRouteDecision(True, chosen, "low", "low", "Low-complexity structured update; conservative thinking level.")

    if complexity == "high":
        if quota_state == "CRITICAL":
            chosen = _pick(["gemini-helium-medium", "gemini-4-hydrogen-medium"])
            return ModelRouteDecision(True, chosen, "medium", "high", "High-complexity task throttled to medium while quota is CRITICAL.")
        chosen = _pick(["gemini-helium-high", "gemini-4-hydrogen-high"])
        return ModelRouteDecision(True, chosen, "high", "high", "High-complexity narrative/ambiguous decision.")

    # Default: medium
    if quota_state in ("CRITICAL", "LOW"):
        chosen = _pick(["gemini-helium-low", "gemini-helium-medium"])
        lvl = "low" if chosen.endswith("-low") else "medium"
        return ModelRouteDecision(True, chosen, lvl, "medium", f"Medium task conserved under quota_state={quota_state}.")
    chosen = _pick(["gemini-helium-medium", "gemini-4-hydrogen-medium"])
    return ModelRouteDecision(True, chosen, "medium", "medium", "Standard medium-complexity editing/analysis task.")
