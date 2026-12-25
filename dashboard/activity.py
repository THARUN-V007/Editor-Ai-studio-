"""Compact user-visible editing activity history store (Phase 5B.1)."""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class ActivityStore:
    """Thread-safe ring-buffered activity log persisted to JSON."""

    def __init__(self, path: Path, max_entries: int = 120) -> None:
        self.path = path
        self.max_entries = max_entries
        self._lock = threading.Lock()
        self._items: list[dict[str, Any]] = []
        if self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self._items = list(data.get("entries", []))[-max_entries:]
            except Exception:
                self._items = []

    def record(
        self,
        project_id: str,
        action: str,
        result: str,
        *,
        entity_id: str = "",
        revision_id: str = "",
        detail: str = "",
    ) -> dict[str, Any]:
        entry = {
            "id": f"act_{uuid.uuid4().hex[:8]}",
            "timestamp": _utc_now(),
            "project_id": project_id,
            "action": action,
            "entity_id": entity_id,
            "result": result,
            "revision_id": revision_id,
            "detail": detail[:240],
        }
        with self._lock:
            self._items.append(entry)
            self._items = self._items[-self.max_entries :]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"entries": self._items}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp.replace(self.path)
        return entry

    def list_for_project(self, project_id: str, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock:
            vals = [e for e in self._items if e.get("project_id") == project_id]
        vals.reverse()
        return vals[:limit]
