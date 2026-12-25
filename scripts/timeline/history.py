"""Lightweight versioned timeline revision history with undo/redo & checkpoints (Step B13).

Stores compact JSON snapshots of timeline state (never duplicates full-resolution
media). Uses atomic temp-file writes for recoverable commits.
"""

from __future__ import annotations

import copy
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


class TimelineHistory:
    """Undo/redo, named checkpoints, diffs, and recoverable commits."""

    def __init__(self, history_path: Path) -> None:
        self.history_path = history_path
        self._data: dict[str, Any] = {
            "schema_version": "1.0.0",
            "current_index": -1,
            "revisions": [],
            "checkpoints": {},
        }
        if self.history_path.is_file():
            self._data = json.loads(self.history_path.read_text(encoding="utf-8"))

    def save(self) -> None:
        _atomic_write_json(self.history_path, self._data)

    @property
    def current_revision(self) -> dict[str, Any] | None:
        idx = int(self._data["current_index"])
        revs = self._data["revisions"]
        if 0 <= idx < len(revs):
            return revs[idx]
        return None

    def commit(
        self,
        edited_snapshot: dict[str, Any],
        operation_ids: list[str],
        reason: str,
        approval_refs: list[str] | None = None,
        source_hashes: dict[str, str] | None = None,
        is_draft: bool = False,
    ) -> dict[str, Any]:
        # Discard redo branch when committing a new revision from an earlier point.
        idx = int(self._data["current_index"])
        if idx < len(self._data["revisions"]) - 1:
            self._data["revisions"] = self._data["revisions"][: idx + 1]

        parent_id = self._data["revisions"][-1]["revision_id"] if self._data["revisions"] else None
        rev_num = len(self._data["revisions"]) + 1
        rev_id = f"rev_{rev_num:04d}_{uuid.uuid4().hex[:6]}"
        entry = {
            "revision_id": rev_id,
            "parent_revision_id": parent_id,
            "created_at": _utc_now(),
            "is_draft": is_draft,
            "reason": reason,
            "operation_ids": list(operation_ids),
            "approval_refs": list(approval_refs or []),
            "source_hashes": dict(source_hashes or {}),
            "edited_duration_seconds": edited_snapshot.get("total_duration_seconds", 0.0),
            "state": copy.deepcopy(edited_snapshot),
        }
        self._data["revisions"].append(entry)
        self._data["current_index"] = len(self._data["revisions"]) - 1
        self.save()
        return entry

    def undo(self) -> dict[str, Any]:
        idx = int(self._data["current_index"])
        if idx <= 0:
            raise RuntimeError("Nothing to undo (already at initial revision).")
        self._data["current_index"] = idx - 1
        self.save()
        return copy.deepcopy(self._data["revisions"][idx - 1])

    def redo(self) -> dict[str, Any]:
        idx = int(self._data["current_index"])
        if idx >= len(self._data["revisions"]) - 1:
            raise RuntimeError("Nothing to redo (already at latest revision).")
        self._data["current_index"] = idx + 1
        self.save()
        return copy.deepcopy(self._data["revisions"][idx + 1])

    def create_checkpoint(self, name: str) -> str:
        cur = self.current_revision
        if cur is None:
            raise RuntimeError("No revision available to checkpoint.")
        self._data["checkpoints"][name] = cur["revision_id"]
        self.save()
        return cur["revision_id"]

    def restore_checkpoint(self, name: str) -> dict[str, Any]:
        rev_id = self._data["checkpoints"].get(name)
        if not rev_id:
            raise KeyError(f"Unknown checkpoint: {name}")
        for idx, rev in enumerate(self._data["revisions"]):
            if rev["revision_id"] == rev_id:
                self._data["current_index"] = idx
                self.save()
                return copy.deepcopy(rev)
        raise KeyError(f"Checkpoint revision missing: {rev_id}")

    def diff_latest(self) -> dict[str, Any]:
        idx = int(self._data["current_index"])
        if idx <= 0:
            return {"changed": False, "note": "At initial revision."}
        prev = self._data["revisions"][idx - 1]
        cur = self._data["revisions"][idx]
        return {
            "changed": True,
            "from_revision": prev["revision_id"],
            "to_revision": cur["revision_id"],
            "from_duration_seconds": prev["edited_duration_seconds"],
            "to_duration_seconds": cur["edited_duration_seconds"],
            "duration_delta_seconds": round(
                float(cur["edited_duration_seconds"]) - float(prev["edited_duration_seconds"]), 6
            ),
            "operation_ids": cur["operation_ids"],
            "reason": cur["reason"],
        }
