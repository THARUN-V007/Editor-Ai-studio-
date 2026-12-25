"""Quota-aware state management & exhaustion recovery foundation (Step 9).

Parses `agy usage --json` output without inventing token counts. Classifies quota
state into NORMAL, LOW, CRITICAL, EXHAUSTED, or UNKNOWN (conservative). Blocks
new AI requests when EXHAUSTED while allowing approved local deterministic tasks
to continue. Deduplicates requests via idempotency keys.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

STATE_NORMAL = "NORMAL"
STATE_LOW = "LOW"
STATE_CRITICAL = "CRITICAL"
STATE_EXHAUSTED = "EXHAUSTED"
STATE_UNKNOWN = "UNKNOWN"


def classify_quota_fraction(min_remaining: float | None) -> str:
    if min_remaining is None:
        return STATE_UNKNOWN
    if min_remaining <= 0.0:
        return STATE_EXHAUSTED
    if min_remaining < 0.10:
        return STATE_CRITICAL
    if min_remaining < 0.30:
        return STATE_LOW
    return STATE_NORMAL


def parse_agy_usage_json(raw_json_or_dict: str | dict[str, Any]) -> dict[str, Any]:
    """Parse official `agy usage --json` payload into normalized quota snapshot."""
    try:
        data = json.loads(raw_json_or_dict) if isinstance(raw_json_or_dict, str) else raw_json_or_dict
    except Exception:
        return {"quota_state": STATE_UNKNOWN, "min_remaining_fraction": None, "buckets": [], "error": "unparseable_usage_json"}

    if not isinstance(data, dict) or data.get("status") != "SUCCESS":
        return {"quota_state": STATE_UNKNOWN, "min_remaining_fraction": None, "buckets": [], "error": "usage_status_not_success"}

    buckets: list[dict[str, Any]] = []
    fractions: list[float] = []
    for group in data.get("command", {}).get("data", {}).get("groups", []) or []:
        gname = group.get("name", "unknown")
        for b in group.get("buckets", []) or []:
            frac = b.get("remaining_fraction")
            if isinstance(frac, (int, float)):
                fractions.append(float(frac))
            buckets.append(
                {
                    "group": gname,
                    "id": b.get("id"),
                    "window": b.get("window"),
                    "remaining_fraction": float(frac) if isinstance(frac, (int, float)) else None,
                    "reset_time": b.get("reset_time"),
                }
            )

    min_frac = min(fractions) if fractions else None
    return {
        "quota_state": classify_quota_fraction(min_frac),
        "min_remaining_fraction": round(min_frac, 6) if min_frac is not None else None,
        "buckets": buckets,
        "exact_tokens_available": False,
        "error": None,
    }


class QuotaGate:
    """Tracks quota state, idempotent requests, and pause/resume checkpoints."""

    def __init__(self, state_path: Path | None = None) -> None:
        self.state_path = state_path
        self.snapshot: dict[str, Any] = {"quota_state": STATE_UNKNOWN, "min_remaining_fraction": None, "buckets": []}
        self.submitted_request_ids: set[str] = set()
        self.pending_requests: list[dict[str, Any]] = []
        if state_path is not None and state_path.is_file():
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            self.snapshot = saved.get("snapshot", self.snapshot)
            self.submitted_request_ids = set(saved.get("submitted_request_ids", []))
            self.pending_requests = list(saved.get("pending_requests", []))

    def save(self) -> None:
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps(
                {
                    "snapshot": self.snapshot,
                    "submitted_request_ids": sorted(self.submitted_request_ids),
                    "pending_requests": self.pending_requests,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    def update_from_usage(self, raw_json_or_dict: str | dict[str, Any]) -> str:
        self.snapshot = parse_agy_usage_json(raw_json_or_dict)
        self.save()
        return self.snapshot["quota_state"]

    def can_submit_ai_request(self, request_id: str, essential: bool = False) -> tuple[bool, str]:
        if request_id in self.submitted_request_ids:
            return False, "duplicate_request_blocked"
        state = self.snapshot.get("quota_state", STATE_UNKNOWN)
        if state == STATE_EXHAUSTED:
            return False, "quota_exhausted_pause_ai_continue_local"
        if state == STATE_CRITICAL and not essential:
            return False, "quota_critical_defer_nonessential"
        return True, f"permitted (quota_state={state})"

    def record_submitted(self, request_id: str) -> None:
        self.submitted_request_ids.add(request_id)
        self.pending_requests = [r for r in self.pending_requests if r.get("request_id") != request_id]
        self.save()

    def defer_request(self, request_id: str, project_id: str, reason: str) -> None:
        if not any(r.get("request_id") == request_id for r in self.pending_requests):
            self.pending_requests.append({"request_id": request_id, "project_id": project_id, "reason": reason})
            self.save()

    def can_continue_local_task(self) -> bool:
        """Approved deterministic local tasks remain permitted even when AI quota is EXHAUSTED."""
        return True
