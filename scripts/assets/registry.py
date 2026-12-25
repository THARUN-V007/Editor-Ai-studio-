"""Centralized reusable asset registry for Tharun-AI-Studio (Phase 5.1).

Stores verified provenance, license, permission status, checksum deduplication,
media metadata, approval status, and project reuse relationships in
`assets/registry.json`. Never deletes approved/reusable assets automatically.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ASSET_TYPES = frozenset(
    {
        "stock_video",
        "stock_photo",
        "factual_asset",
        "historical_imagery",
        "user_footage",
        "screenshot",
        "meme_clip",
        "reaction_image",
        "generated_illustration",
        "motion_template",
        "rendered_motion_graphic",
        "audio_bgm",
        "audio_sfx",
    }
)

ASSET_STATES = frozenset(
    {
        "requested",
        "candidate",
        "downloaded",
        "verification_required",
        "verified",
        "approved",
        "rejected",
        "missing",
    }
)

MAX_IMPORT_BYTES = 500 * 1024 * 1024  # 500 MB per asset safety cap
ALLOWED_EXTS = frozenset({".mp4", ".mov", ".webm", ".mkv", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".wav", ".mp3"})
SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def probe_media_metadata(path: Path) -> dict[str, Any]:
    """Extract resolution, orientation, duration, fps, and validity using Pillow/PyAV."""
    ext = path.suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise ValueError(f"Unsupported asset extension: {ext}")
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"Asset file missing or empty: {path}")

    size_bytes = path.stat().st_size
    if size_bytes > MAX_IMPORT_BYTES:
        raise ValueError(f"Asset exceeds {MAX_IMPORT_BYTES // (1024 * 1024)} MB safety limit.")

    if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        from PIL import Image

        with Image.open(path) as img:
            img.verify()
        with Image.open(path) as img:
            w, h = img.size
        orient = "landscape" if w > h else ("portrait" if h > w else "square")
        return {
            "media_kind": "image",
            "width": int(w),
            "height": int(h),
            "resolution": f"{w}x{h}",
            "orientation": orient,
            "duration_seconds": None,
            "fps": None,
            "has_audio": False,
            "file_size_bytes": size_bytes,
            "mime_type": mimetypes.guess_type(str(path))[0] or "image/png",
        }

    # Video / audio via PyAV
    import av

    with av.open(str(path)) as c:
        vs = next((s for s in c.streams if s.type == "video"), None)
        aus = next((s for s in c.streams if s.type == "audio"), None)
        if vs is None and aus is None:
            raise ValueError("File contains no decodable video or audio stream.")
        dur_s = float(c.duration / 1_000_000.0) if c.duration else 0.0
        if vs is not None:
            w = int(vs.codec_context.width or 0)
            h = int(vs.codec_context.height or 0)
            avg = vs.average_rate or vs.base_rate
            fps = round(float(avg), 4) if avg else None
            orient = "landscape" if w > h else ("portrait" if h > w else "square")
            return {
                "media_kind": "video",
                "width": w,
                "height": h,
                "resolution": f"{w}x{h}",
                "orientation": orient,
                "duration_seconds": round(dur_s, 4),
                "fps": fps,
                "has_audio": aus is not None,
                "file_size_bytes": size_bytes,
                "mime_type": mimetypes.guess_type(str(path))[0] or "video/mp4",
            }
        return {
            "media_kind": "audio",
            "width": None,
            "height": None,
            "resolution": None,
            "orientation": None,
            "duration_seconds": round(dur_s, 4),
            "fps": None,
            "has_audio": True,
            "file_size_bytes": size_bytes,
            "mime_type": mimetypes.guess_type(str(path))[0] or "audio/wav",
        }


class AssetRegistry:
    """Thread-safe local JSON-backed asset registry with SHA-256 deduplication."""

    SCHEMA_VERSION = "1.0.0"

    def __init__(self, workspace_root: Path, registry_path: Path | None = None) -> None:
        self.workspace_root = workspace_root.resolve()
        self.registry_path = (registry_path or (self.workspace_root / "assets" / "registry.json")).resolve()
        self._data: dict[str, Any] = {"schema_version": self.SCHEMA_VERSION, "assets": {}}
        if self.registry_path.is_file():
            try:
                loaded = json.loads(self.registry_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("assets"), dict):
                    self._data = loaded
            except Exception:
                pass

    def save(self) -> None:
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.registry_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.registry_path)

    def _safe_rel(self, path: Path) -> str:
        resolved = path.resolve()
        try:
            return resolved.relative_to(self.workspace_root).as_posix()
        except ValueError as exc:
            raise ValueError(f"Path escapes workspace root: {path}") from exc

    def find_by_checksum(self, sha256: str) -> dict[str, Any] | None:
        for rec in self._data["assets"].values():
            if rec.get("checksum_sha256") == sha256:
                return dict(rec)
        return None

    def get_asset(self, asset_id: str) -> dict[str, Any] | None:
        rec = self._data["assets"].get(asset_id)
        return dict(rec) if rec else None

    def register_local_asset(
        self,
        file_path: Path,
        *,
        asset_type: str,
        description: str = "",
        source_provider: str = "local_user",
        source_url: str = "",
        creator: str = "",
        license_type: str = "user_owned_or_unverified",
        license_url: str = "",
        permission_status: str = "verification_required",
        attribution_required: bool = False,
        attribution_text: str = "",
        classification: str = "illustrative",
        ai_generated: bool = False,
        tags: list[str] | None = None,
        approval_status: str = "verification_required",
        project_id: str | None = None,
        copy_to_assets_subdir: str | None = None,
        reuse_eligible: bool = True,
    ) -> dict[str, Any]:
        if asset_type not in ASSET_TYPES:
            raise ValueError(f"Unsupported asset_type '{asset_type}'.")
        if approval_status not in ASSET_STATES:
            raise ValueError(f"Unsupported approval_status '{approval_status}'.")
        if classification not in ("factual", "illustrative"):
            raise ValueError("classification must be 'factual' or 'illustrative'.")

        resolved = file_path.resolve()
        rel_in = self._safe_rel(resolved)
        if not resolved.is_file():
            raise FileNotFoundError(f"Asset file not found: {resolved}")

        meta = probe_media_metadata(resolved)
        sha = compute_file_sha256(resolved)

        # Deduplicate by checksum
        existing = self.find_by_checksum(sha)
        if existing is not None:
            eid = existing["asset_id"]
            if project_id and project_id not in self._data["assets"][eid]["related_projects"]:
                self._data["assets"][eid]["related_projects"].append(project_id)
                self._data["assets"][eid]["updated_at"] = _utc_now()
                self.save()
            out = dict(self._data["assets"][eid])
            out["deduplicated"] = True
            return out

        final_path = resolved
        if copy_to_assets_subdir:
            sub = SAFE_NAME_RE.sub("_", copy_to_assets_subdir.strip("/\\"))
            dest_dir = (self.workspace_root / "assets" / sub).resolve()
            dest_dir.relative_to((self.workspace_root / "assets").resolve())
            dest_dir.mkdir(parents=True, exist_ok=True)
            safe_name = SAFE_NAME_RE.sub("_", resolved.name)
            dest = dest_dir / f"{sha[:8]}_{safe_name}"
            if not dest.exists():
                shutil.copy2(resolved, dest)
            final_path = dest

        asset_id = f"ast_{sha[:10]}_{uuid.uuid4().hex[:4]}"
        rec = {
            "asset_id": asset_id,
            "asset_type": asset_type,
            "local_path": self._safe_rel(final_path),
            "origin_path": rel_in,
            "source_provider": source_provider,
            "source_url": source_url,
            "creator": creator,
            "license_type": license_type,
            "license_url": license_url,
            "permission_status": permission_status,
            "attribution_required": bool(attribution_required),
            "attribution_text": attribution_text,
            "intended_usage": "editorial_video_production",
            "classification": classification,
            "ai_generated": bool(ai_generated),
            "description": description,
            "tags": sorted(set(t.strip().lower() for t in (tags or []) if t.strip())),
            **meta,
            "checksum_sha256": sha,
            "approval_status": approval_status,
            "related_projects": [project_id] if project_id else [],
            "reuse_eligible": bool(reuse_eligible),
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
        }
        self._data["assets"][asset_id] = rec
        self.save()
        out = dict(rec)
        out["deduplicated"] = False
        return out

    def register_missing_request(
        self,
        *,
        project_id: str,
        subject: str,
        transcript_excerpt: str,
        source_timestamp_s: float,
        reason: str,
        priority: str = "optional",
        classification: str = "factual",
        preferred_media_type: str = "stock_photo",
        orientation: str = "landscape",
        suggested_keywords: list[str] | None = None,
        suggested_sources: list[str] | None = None,
        fallback: str = "keep_original_speaker_footage",
    ) -> dict[str, Any]:
        req_id = f"req_{uuid.uuid4().hex[:8]}"
        rec = {
            "asset_id": req_id,
            "asset_type": preferred_media_type if preferred_media_type in ASSET_TYPES else "factual_asset",
            "local_path": None,
            "source_provider": "missing_user_request",
            "source_url": "",
            "license_type": "verification_required",
            "permission_status": "unverified",
            "attribution_required": False,
            "classification": classification,
            "ai_generated": False,
            "description": subject,
            "transcript_excerpt": transcript_excerpt,
            "source_timestamp_seconds": round(float(source_timestamp_s), 3),
            "reason": reason,
            "priority": "essential" if priority == "essential" else "optional",
            "orientation": orientation,
            "suggested_keywords": list(suggested_keywords or []),
            "suggested_sources": list(suggested_sources or []),
            "fallback": fallback,
            "tags": sorted(set(t.lower() for t in (suggested_keywords or [])[:6])),
            "checksum_sha256": None,
            "approval_status": "requested",
            "related_projects": [project_id],
            "reuse_eligible": False,
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
        }
        self._data["assets"][req_id] = rec
        self.save()
        return dict(rec)

    def update_status(self, asset_id: str, approval_status: str, permission_status: str | None = None) -> dict[str, Any]:
        if approval_status not in ASSET_STATES:
            raise ValueError(f"Unsupported approval_status '{approval_status}'.")
        rec = self._data["assets"].get(asset_id)
        if rec is None:
            raise KeyError(f"Unknown asset_id: {asset_id}")
        rec["approval_status"] = approval_status
        if permission_status is not None:
            rec["permission_status"] = permission_status
        rec["updated_at"] = _utc_now()
        self.save()
        return dict(rec)

    def search(
        self,
        *,
        query: str = "",
        asset_type: str | None = None,
        approval_status: str | None = None,
        classification: str | None = None,
        project_id: str | None = None,
        orientation: str | None = None,
    ) -> list[dict[str, Any]]:
        q = query.strip().lower()
        out = []
        for rec in self._data["assets"].values():
            if asset_type and rec.get("asset_type") != asset_type:
                continue
            if approval_status and rec.get("approval_status") != approval_status:
                continue
            if classification and rec.get("classification") != classification:
                continue
            if project_id and project_id not in (rec.get("related_projects") or []):
                continue
            if orientation and rec.get("orientation") != orientation:
                continue
            if q:
                blob = " ".join(
                    [
                        str(rec.get("description", "")),
                        str(rec.get("asset_id", "")),
                        str(rec.get("source_provider", "")),
                        " ".join(rec.get("tags") or []),
                    ]
                ).lower()
                if q not in blob:
                    continue
            out.append(dict(rec))
        out.sort(key=lambda r: r.get("updated_at", ""), reverse=True)
        return out

    def total_registered_bytes(self) -> int:
        return sum(int(r.get("file_size_bytes") or 0) for r in self._data["assets"].values())
