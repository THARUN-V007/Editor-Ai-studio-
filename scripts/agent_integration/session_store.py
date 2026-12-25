"""Local project-to-session persistence store (Step 4.8A.9).

Stores ONLY project-to-session mappings, proposal history, and human approval
decisions. Never stores authentication secrets, tokens, or cookies.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class ProjectSessionStore:
    """Persists separate agent session mappings and local approval state per project."""

    def __init__(self, store_path: Path) -> None:
        self.store_path = store_path
        self._data: dict[str, Any] = {"schema_version": "1.0.0", "projects": {}}
        if self.store_path.is_file():
            self._data = json.loads(self.store_path.read_text(encoding="utf-8"))

    def save(self) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.store_path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def get_project(self, project_id: str) -> dict[str, Any]:
        return self._data["projects"].setdefault(
            project_id,
            {
                "project_id": project_id,
                "session_id": None,
                "genre": "narrative",
                "proposals": [],
                "decisions": [],
                "updated_at": _utc_now(),
            },
        )

    def bind_session(self, project_id: str, session_id: str, genre: str = "narrative") -> None:
        proj = self.get_project(project_id)
        proj["session_id"] = session_id
        proj["genre"] = genre
        proj["updated_at"] = _utc_now()
        self.save()

    def record_proposals(self, project_id: str, proposals: list[dict[str, Any]]) -> None:
        proj = self.get_project(project_id)
        proj["proposals"] = list(proposals)
        proj["updated_at"] = _utc_now()
        self.save()

    def record_decision(self, project_id: str, proposal_id: str, decision: str, note: str = "") -> None:
        if decision not in ("approved", "rejected", "modify_requested"):
            raise ValueError(f"Invalid decision: {decision}")
        proj = self.get_project(project_id)
        proj["decisions"].append(
            {
                "proposal_id": proposal_id,
                "decision": decision,
                "note": note,
                "recorded_at": _utc_now(),
            }
        )
        for prop in proj["proposals"]:
            if prop.get("proposal_id") == proposal_id:
                prop["approval_status"] = decision
        proj["updated_at"] = _utc_now()
        self.save()
