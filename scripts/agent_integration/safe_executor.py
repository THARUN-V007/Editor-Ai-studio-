"""Deterministic local execution boundary with path & approval enforcement (Step 10).

Enforces:
- Allowlisted structured operations only (no arbitrary model shell commands).
- Canonical path containment inside workspace root; rejects path traversal.
- Hard block on writing/modifying anything under raw/.
- Independent ApprovalManager authorization check before mutating operations.
- Atomic writes and audit logging.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .approval_manager import ApprovalManager

ALLOWED_LOCAL_OPS = frozenset({"inspect_json", "compute_sha256", "probe_duration", "write_synthetic_output"})


class ExecutionSecurityError(Exception):
    """Raised when an execution violates path, raw-media, or approval boundaries."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class SafeLocalExecutor:
    """Executes only validated, allowlisted local operations."""

    def __init__(self, workspace_root: Path, approval_manager: ApprovalManager, audit_path: Path | None = None) -> None:
        self.workspace_root = workspace_root.resolve()
        self.raw_root = (self.workspace_root / "raw").resolve()
        self.approval_manager = approval_manager
        self.audit_path = audit_path
        self.audit_log: list[dict[str, Any]] = []

    def resolve_safe_path(self, rel_or_abs: str | Path, for_write: bool = False) -> Path:
        p = Path(rel_or_abs)
        target = (self.workspace_root / p).resolve() if not p.is_absolute() else p.resolve()
        try:
            target.relative_to(self.workspace_root)
        except ValueError as exc:
            raise ExecutionSecurityError(f"Path traversal blocked (outside workspace): {rel_or_abs}") from exc
        if for_write:
            try:
                target.relative_to(self.raw_root)
                raise ExecutionSecurityError(f"Write to raw/ media is strictly prohibited: {target}")
            except ValueError:
                pass
        return target

    def _audit(self, entry: dict[str, Any]) -> None:
        entry = {"at": _utc_now(), **entry}
        self.audit_log.append(entry)
        if self.audit_path is not None:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def execute_read_only(self, operation: str, target_path: str | Path) -> dict[str, Any]:
        if operation not in ("inspect_json", "compute_sha256", "probe_duration"):
            raise ExecutionSecurityError(f"Operation '{operation}' is not an allowed read-only op.")
        safe = self.resolve_safe_path(target_path, for_write=False)
        if not safe.is_file():
            raise FileNotFoundError(f"File not found: {safe}")

        if operation == "compute_sha256":
            digest = hashlib.sha256()
            with safe.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(chunk)
            res = {"operation": operation, "path": str(safe), "sha256": digest.hexdigest()}
        elif operation == "inspect_json":
            data = json.loads(safe.read_text(encoding="utf-8"))
            res = {"operation": operation, "path": str(safe), "top_level_keys": sorted(data.keys()) if isinstance(data, dict) else type(data).__name__}
        else:
            import av
            with av.open(str(safe), mode="r") as c:
                dur = float(c.duration) / float(av.time_base) if c.duration is not None else None
            res = {"operation": operation, "path": str(safe), "duration_seconds": round(dur, 6) if dur is not None else None}

        self._audit({"op": operation, "path": str(safe), "status": "ok"})
        return res

    def execute_authorized_synthetic_write(
        self,
        project_id: str,
        proposal: dict[str, Any],
        output_path: str | Path,
        content: dict[str, Any],
        allow_synthetic_test: bool = False,
    ) -> dict[str, Any]:
        ok, reason = self.approval_manager.can_execute(
            project_id=project_id,
            proposal=proposal,
            allow_synthetic_test=allow_synthetic_test,
        )
        if not ok:
            self._audit({"op": "write_synthetic_output", "project_id": project_id, "proposal_id": proposal.get("proposal_id"), "status": "blocked", "reason": reason})
            raise ExecutionSecurityError(f"Execution blocked by approval gate: {reason}")

        safe = self.resolve_safe_path(output_path, for_write=True)
        safe.parent.mkdir(parents=True, exist_ok=True)
        tmp = safe.with_suffix(safe.suffix + ".tmp")
        tmp.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(safe)
        self.approval_manager.mark_executed(project_id, str(proposal["proposal_id"]), result_ref=str(safe))
        self._audit({"op": "write_synthetic_output", "project_id": project_id, "proposal_id": proposal.get("proposal_id"), "status": "executed", "path": str(safe)})
        return {"status": "executed", "path": str(safe)}
