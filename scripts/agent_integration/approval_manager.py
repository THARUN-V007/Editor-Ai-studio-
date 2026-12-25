"""Reusable human approval state machine & execution authorization gate (Step 3).

Separates creative approval from tool permissions. Never deletes historical audit
entries. Prevents unverified, pending, rejected, deferred, revoked, stale/modified,
cross-project, or already-executed proposals from authorizing execution.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VALID_DECISIONS = frozenset({"pending", "approved", "rejected", "modify_requested", "deferred", "revoked"})
VALID_ORIGINS = frozenset({"actual_human", "synthetic_test", "unverified_historical"})


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def compute_proposal_hash(proposal: dict[str, Any]) -> str:
    """Deterministic SHA-256 over immutable creative proposal fields."""
    core = {
        "project_id": proposal.get("project_id"),
        "source_clip_id": proposal.get("source_clip_id"),
        "start_seconds": proposal.get("start_seconds"),
        "end_seconds": proposal.get("end_seconds"),
        "operation_type": proposal.get("operation_type"),
        "parameters": proposal.get("parameters", {}),
        "creative_reason": proposal.get("creative_reason", ""),
    }
    canonical = json.dumps(core, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ApprovalManager:
    """Persistent approval ledger reusable by the future dashboard."""

    def __init__(self, ledger_path: Path) -> None:
        self.ledger_path = ledger_path
        self._data: dict[str, Any] = {"schema_version": "1.0.0", "records": {}, "audit_log": []}
        if self.ledger_path.is_file():
            self._data = json.loads(self.ledger_path.read_text(encoding="utf-8"))

    def save(self) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        self.ledger_path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    @staticmethod
    def _key(project_id: str, proposal_id: str) -> str:
        return f"{project_id}::{proposal_id}"

    def register_proposal(self, proposal: dict[str, Any], version: int = 1) -> dict[str, Any]:
        pid = str(proposal["proposal_id"])
        proj = str(proposal["project_id"])
        key = self._key(proj, pid)
        content_hash = compute_proposal_hash(proposal)
        existing = self._data["records"].get(key)

        if existing is not None and existing["proposal_content_hash"] != content_hash:
            # Proposal content changed -> invalidate any prior approval!
            rec = {
                "project_id": proj,
                "proposal_id": pid,
                "proposal_version": int(existing["proposal_version"]) + 1,
                "proposal_content_hash": content_hash,
                "approval_decision": "pending",
                "decision_timestamp": None,
                "decision_origin": None,
                "execution_status": "not_executed",
                "note": "invalidated_due_to_content_modification",
            }
            self._data["audit_log"].append({"event": "proposal_modified_approval_invalidated", "at": _utc_now(), **rec})
        elif existing is not None:
            return existing
        else:
            rec = {
                "project_id": proj,
                "proposal_id": pid,
                "proposal_version": int(version),
                "proposal_content_hash": content_hash,
                "approval_decision": "pending",
                "decision_timestamp": None,
                "decision_origin": None,
                "execution_status": "not_executed",
                "note": "",
            }
            self._data["audit_log"].append({"event": "proposal_registered", "at": _utc_now(), **rec})

        self._data["records"][key] = rec
        self.save()
        return rec

    def record_decision(
        self,
        project_id: str,
        proposal_id: str,
        decision: str,
        origin: str = "actual_human",
        note: str = "",
    ) -> dict[str, Any]:
        if decision not in VALID_DECISIONS:
            raise ValueError(f"Invalid decision '{decision}'. Allowed: {sorted(VALID_DECISIONS)}")
        if origin not in VALID_ORIGINS:
            raise ValueError(f"Invalid origin '{origin}'. Allowed: {sorted(VALID_ORIGINS)}")
        key = self._key(project_id, proposal_id)
        rec = self._data["records"].get(key)
        if rec is None:
            raise KeyError(f"Proposal not registered: {key}")
        if rec["execution_status"] == "executed" and decision in ("revoked", "pending"):
            raise RuntimeError(f"Cannot reset or revoke approval for already-executed proposal: {key}")

        rec["approval_decision"] = decision
        rec["decision_timestamp"] = None if decision == "pending" else _utc_now()
        rec["decision_origin"] = None if decision == "pending" else origin
        rec["note"] = note
        self._data["audit_log"].append({"event": f"decision_{decision}", "at": _utc_now(), **rec})
        self.save()
        return rec

    def mark_historical_unverified(self, project_id: str, proposal_id: str, reason: str = "") -> dict[str, Any]:
        key = self._key(project_id, proposal_id)
        rec = self._data["records"].get(key)
        if rec is None:
            raise KeyError(f"Proposal not registered: {key}")
        rec["decision_origin"] = "unverified_historical"
        rec["note"] = reason or "Historical approval could not be personally confirmed; cannot authorize execution."
        self._data["audit_log"].append({"event": "marked_unverified_historical", "at": _utc_now(), **rec})
        self.save()
        return rec

    def can_execute(
        self,
        project_id: str,
        proposal: dict[str, Any],
        allow_synthetic_test: bool = False,
    ) -> tuple[bool, str]:
        """Independent authorization check before any deterministic execution."""
        if proposal.get("project_id") != project_id:
            return False, "cross_project_mismatch"
        pid = str(proposal.get("proposal_id", ""))
        key = self._key(project_id, pid)
        rec = self._data["records"].get(key)
        if rec is None:
            return False, "proposal_not_registered"
        if rec["execution_status"] == "executed":
            return False, "already_executed_duplicate_blocked"
        if rec["approval_decision"] != "approved":
            return False, f"not_approved (status={rec['approval_decision']})"
        if rec["proposal_content_hash"] != compute_proposal_hash(proposal):
            return False, "proposal_content_hash_mismatch_modified_after_approval"
        if rec["decision_origin"] == "unverified_historical":
            return False, "unverified_historical_approval_blocked"
        if rec["decision_origin"] == "synthetic_test" and not allow_synthetic_test:
            return False, "synthetic_test_approval_cannot_authorize_production_execution"
        return True, "authorized"

    def mark_executed(self, project_id: str, proposal_id: str, result_ref: str = "") -> None:
        key = self._key(project_id, proposal_id)
        rec = self._data["records"].get(key)
        if rec is None:
            raise KeyError(f"Proposal not registered: {key}")
        rec["execution_status"] = "executed"
        self._data["audit_log"].append(
            {"event": "executed", "at": _utc_now(), "project_id": project_id, "proposal_id": proposal_id, "result_ref": result_ref}
        )
        self.save()
