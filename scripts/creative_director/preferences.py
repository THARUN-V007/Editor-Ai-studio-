"""Lightweight preference-learning foundation (Step 18).

Stores global, genre-specific, and project-specific preferences separately from
individual project approval decisions. Learned preferences are recommendations
only — never automatic approvals for future operations.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class PreferenceStore:
    """Editable preference profile with evidence-backed learning."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._data: dict[str, Any] = {
            "schema_version": "1.0.0",
            "global": {},
            "genres": {"narrative": {}, "short_vlog": {}, "long_vlog": {}},
            "projects": {},
            "evidence_log": [],
        }
        if self.path.is_file():
            self._data = json.loads(self.path.read_text(encoding="utf-8"))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def get_effective_preferences(self, genre: str, project_id: str) -> dict[str, Any]:
        merged = dict(self._data.get("global", {}))
        merged.update(self._data.get("genres", {}).get(genre, {}))
        merged.update(self._data.get("projects", {}).get(project_id, {}))
        return {
            "effective": merged,
            "auto_approve_enabled": False,  # Permanent safety invariant
            "note": "Learned preferences are recommendations only, never automatic approvals.",
        }

    def set_explicit_preference(
        self,
        scope: str,
        key: str,
        value: Any,
        scope_id: str | None = None,
        reason: str = "explicit_user_setting",
    ) -> None:
        if scope == "global":
            self._data["global"][key] = value
        elif scope == "genre" and scope_id:
            self._data["genres"].setdefault(scope_id, {})[key] = value
        elif scope == "project" and scope_id:
            self._data["projects"].setdefault(scope_id, {})[key] = value
        else:
            raise ValueError(f"Invalid scope '{scope}' / scope_id '{scope_id}'.")
        self._data["evidence_log"].append(
            {"at": _utc_now(), "event": "explicit_preference", "scope": scope, "scope_id": scope_id, "key": key, "value": value, "reason": reason}
        )
        self.save()

    def record_feedback(
        self,
        genre: str,
        project_id: str,
        operation_type: str,
        decision: str,
        context_note: str = "",
    ) -> None:
        """Record decision evidence without aggressively promoting a single decision to a global rule."""
        self._data["evidence_log"].append(
            {
                "at": _utc_now(),
                "event": "proposal_feedback",
                "genre": genre,
                "project_id": project_id,
                "operation_type": operation_type,
                "decision": decision,
                "context_note": context_note,
            }
        )
        # Require >= 2 consistent genre signals before suggesting a soft genre preference.
        matching = [
            e for e in self._data["evidence_log"]
            if e.get("event") == "proposal_feedback"
            and e.get("genre") == genre
            and e.get("operation_type") == operation_type
            and e.get("decision") == decision
        ]
        if len(matching) >= 2 and decision in ("approved", "rejected"):
            pref_key = f"tendency_{operation_type}"
            self._data["genres"].setdefault(genre, {})[pref_key] = (
                "frequently_approved_recommendation" if decision == "approved" else "frequently_rejected_caution"
            )
        self.save()
