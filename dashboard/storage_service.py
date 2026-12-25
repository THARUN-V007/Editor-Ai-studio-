"""Storage visibility, provider-independent archive settings & approval-based cleanup planner (Steps 13 & 14).

Never deletes raw footage, committed timelines, approval history, transcripts,
shared assets, templates, or other projects. Phase 4.11 exposes dry-run cleanup
planning only — real post-final-export cleanup executes only after Phase 10 export
verification and explicit inventory-bound human approval.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

PROTECTED_TOP_DIRS = frozenset({"raw", "assets", "models", ".venv", "config", "docs", "scripts", "motion-engine", ".agents"})
ELIGIBLE_TEMP_PATTERNS = (
    "cache/audio/",
    "cache/segments/",
    "cache/analysis/",
    "temp/",
)
ELIGIBLE_EXTS = frozenset({".tmp", ".wav", ".mp4", ".jpg"})


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    stack = [str(path)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                        elif entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                    except OSError:
                        pass
        except OSError:
            pass
    return total


class StorageService:
    """Tracks 130 GB local allocation, cloud archive config (~5 TB available), and dry-run cleanup."""

    def __init__(self, workspace_root: Path, settings_path: Path) -> None:
        self.workspace_root = workspace_root.resolve()
        self.settings_path = settings_path
        self.settings: dict[str, Any] = {
            "local_allocation_gb": 130.0,
            "warning_threshold_pct": 85.0,
            "cloud_available_note": "~5 TB available (provider not yet configured)",
            "archive_destination": "",
            "cloud_provider": "unconfigured",
            "remote_sync_status": "remote_verification_unavailable",
        }
        if self.settings_path.is_file():
            try:
                self.settings.update(json.loads(self.settings_path.read_text(encoding="utf-8")))
            except Exception:
                pass

    def save_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        for k in ("local_allocation_gb", "warning_threshold_pct", "archive_destination", "cloud_provider"):
            if k in updates:
                self.settings[k] = updates[k]
        self.settings["remote_sync_status"] = (
            "remote_upload_pending_provider_unverified"
            if self.settings.get("archive_destination")
            else "remote_verification_unavailable"
        )
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        self.settings_path.write_text(json.dumps(self.settings, indent=2) + "\n", encoding="utf-8")
        return dict(self.settings)

    def get_usage_summary(self) -> dict[str, Any]:
        buckets = {}
        for name in ("raw", "cache", "projects", "output", "assets", "models", "temp", "motion-engine"):
            buckets[name] = round(_dir_size_bytes(self.workspace_root / name) / (1024.0 * 1024.0), 2)
        total_mb = round(sum(buckets.values()), 2)
        alloc_mb = float(self.settings["local_allocation_gb"]) * 1024.0
        pct = round((total_mb / alloc_mb) * 100.0, 2) if alloc_mb > 0 else 0.0
        return {
            "buckets_mb": buckets,
            "total_mb": total_mb,
            "allocation_gb": self.settings["local_allocation_gb"],
            "used_pct": pct,
            "warning": pct >= float(self.settings["warning_threshold_pct"]),
            "settings": dict(self.settings),
        }

    def build_cleanup_dry_run(self, project_id: str | None = None) -> dict[str, Any]:
        """Classify eligible temporary files vs. protected files without deleting anything."""
        eligible: list[dict[str, Any]] = []
        protected_count = 0
        skip_top = frozenset({".venv", "motion-engine", ".git"})

        for dirpath, dirnames, filenames in os.walk(self.workspace_root):
            rel_dir = Path(dirpath).relative_to(self.workspace_root)
            if rel_dir.parts == ():
                dirnames[:] = sorted(d for d in dirnames if d not in skip_top)
            else:
                dirnames.sort()

            for fname in sorted(filenames):
                f = Path(dirpath) / fname
                rel = f.relative_to(self.workspace_root).as_posix()
                top = rel.split("/", 1)[0]
                if top in PROTECTED_TOP_DIRS:
                    protected_count += 1
                    continue

                is_project_preview = rel.startswith("projects/") and "/previews/" in rel and rel.endswith((".mp4", ".tmp"))
                is_temp_cache = any(rel.startswith(pref) for pref in ELIGIBLE_TEMP_PATTERNS) and f.suffix.lower() in ELIGIBLE_EXTS
                matches_proj = (project_id in rel) if project_id else True

                if (is_project_preview or is_temp_cache) and matches_proj:
                    try:
                        sz = f.stat().st_size
                    except OSError:
                        continue
                    eligible.append({"relative_path": rel, "size_bytes": sz, "category": "preview" if is_project_preview else "cache_temp"})
                else:
                    protected_count += 1

        eligible.sort(key=lambda e: e["relative_path"])

        reclaim_bytes = sum(e["size_bytes"] for e in eligible)
        inv_hash = hashlib.sha256(
            json.dumps(eligible, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return {
            "mode": "dry_run_only_no_files_deleted",
            "project_filter": project_id,
            "eligible_count": len(eligible),
            "protected_count": protected_count,
            "estimated_reclaim_mb": round(reclaim_bytes / (1024.0 * 1024.0), 3),
            "inventory_hash": inv_hash,
            "eligible_files": eligible[:100],
            "policy_note": "Actual deletion requires final export verification and explicit inventory-bound human approval.",
        }
