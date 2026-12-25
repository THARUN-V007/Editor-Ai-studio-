"""Lightweight managed background job tracker with deduplication, cancellation & persistence (Phase 5B.1).

Limits concurrency for media-heavy tasks (16 GB RAM / RTX 4050). Prevents
duplicate active jobs sharing the same `dedup_key`. Never fabricates progress
percentages; uses `progress_pct=None` (indeterminate) with truthful `stage`.
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class JobManager:
    """Thread-safe local job queue with dedup, cooperative cancellation, and persisted log."""

    def __init__(self, store_path: Path, max_concurrent_heavy: int = 1) -> None:
        self.store_path = store_path
        self._lock = threading.Lock()
        self._sem = threading.Semaphore(max(1, max_concurrent_heavy))
        self._cancel_flags: dict[str, threading.Event] = {}
        self._jobs: dict[str, dict[str, Any]] = {}
        if self.store_path.is_file():
            try:
                saved = json.loads(self.store_path.read_text(encoding="utf-8"))
                self._jobs = saved.get("jobs", {})
                for j in self._jobs.values():
                    if j.get("state") in ("waiting", "running"):
                        j["state"] = "failed"
                        j["stage"] = "failed"
                        j["message"] = "Interrupted by server restart; trigger manually to resume."
                self._save_unlocked()
            except Exception:
                self._jobs = {}

    def _save_unlocked(self) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"jobs": self._jobs}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.store_path)

    def list_jobs(self, project_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            vals = list(self._jobs.values())
        if project_id:
            vals = [j for j in vals if j.get("project_id") == project_id]
        vals.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return vals[:50]

    def find_active_by_dedup_key(self, dedup_key: str) -> dict[str, Any] | None:
        with self._lock:
            for j in self._jobs.values():
                if j.get("dedup_key") == dedup_key and j.get("state") in ("waiting", "running"):
                    return dict(j)
        return None

    def submit(
        self,
        project_id: str,
        job_type: str,
        description: str,
        fn: Callable[[threading.Event, Callable[[str, float | None], None]], Any],
        heavy: bool = True,
        dedup_key: str | None = None,
        on_done: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        # Prevent duplicate active work for identical requests
        if dedup_key:
            existing = self.find_active_by_dedup_key(dedup_key)
            if existing is not None:
                existing["deduplicated"] = True
                return existing

        job_id = f"job_{uuid.uuid4().hex[:8]}"
        cancel_ev = threading.Event()
        job = {
            "job_id": job_id,
            "project_id": project_id,
            "job_type": job_type,
            "description": description,
            "dedup_key": dedup_key,
            "state": "waiting",
            "stage": "queued",
            "progress_pct": None,
            "message": "Queued",
            "error": None,
            "result": None,
            "deduplicated": False,
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
        }
        with self._lock:
            self._jobs[job_id] = job
            self._cancel_flags[job_id] = cancel_ev
            self._save_unlocked()

        def _update(msg: str, pct: float | None = None, stage: str | None = None) -> None:
            with self._lock:
                j = self._jobs.get(job_id)
                if j is None:
                    return
                j["message"] = msg
                j["progress_pct"] = pct
                if stage:
                    j["stage"] = stage
                j["updated_at"] = _utc_now()
                self._save_unlocked()

        def _runner() -> None:
            acquired = False
            try:
                if heavy:
                    self._sem.acquire()
                    acquired = True
                if cancel_ev.is_set():
                    with self._lock:
                        self._jobs[job_id]["state"] = "cancelled"
                        self._jobs[job_id]["stage"] = "cancelled"
                        self._jobs[job_id]["message"] = "Cancelled before start."
                        self._jobs[job_id]["updated_at"] = _utc_now()
                        self._save_unlocked()
                    return
                with self._lock:
                    self._jobs[job_id]["state"] = "running"
                    self._jobs[job_id]["stage"] = "preparing"
                    self._jobs[job_id]["message"] = "Running..."
                    self._jobs[job_id]["updated_at"] = _utc_now()
                    self._save_unlocked()
                res = fn(cancel_ev, _update)
                with self._lock:
                    if cancel_ev.is_set():
                        self._jobs[job_id]["state"] = "cancelled"
                        self._jobs[job_id]["stage"] = "cancelled"
                        self._jobs[job_id]["message"] = "Cancelled."
                    else:
                        self._jobs[job_id]["state"] = "completed"
                        self._jobs[job_id]["stage"] = "completed"
                        self._jobs[job_id]["message"] = "Completed."
                        self._jobs[job_id]["result"] = res
                    self._jobs[job_id]["updated_at"] = _utc_now()
                    snap = dict(self._jobs[job_id])
                    self._save_unlocked()
                if on_done is not None:
                    try:
                        on_done(snap)
                    except Exception:
                        pass
            except Exception as exc:
                with self._lock:
                    self._jobs[job_id]["state"] = "failed"
                    self._jobs[job_id]["stage"] = "failed"
                    self._jobs[job_id]["error"] = f"{type(exc).__name__}: {exc}"
                    self._jobs[job_id]["message"] = f"Failed: {exc}"
                    self._jobs[job_id]["updated_at"] = _utc_now()
                    snap = dict(self._jobs[job_id])
                    self._save_unlocked()
                if on_done is not None:
                    try:
                        on_done(snap)
                    except Exception:
                        pass
            finally:
                if acquired:
                    self._sem.release()

        threading.Thread(target=_runner, daemon=True).start()
        return dict(job)

    def cancel(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            j = self._jobs.get(job_id)
            if j is None:
                raise KeyError(f"Unknown job: {job_id}")
            ev = self._cancel_flags.get(job_id)
            if ev is not None:
                ev.set()
            if j["state"] in ("waiting", "running"):
                j["message"] = "Cancellation requested..."
                j["updated_at"] = _utc_now()
                self._save_unlocked()
            return dict(j)
