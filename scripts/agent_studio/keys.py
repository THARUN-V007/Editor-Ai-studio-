"""API keys for external AIs. Only a hash is stored; the key itself is shown once, at creation."""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from filelock import FileLock

SCOPES = {
    "read": "See projects, footage, timelines and analysis",
    "edit": "Create projects, import media and edit timelines (always undoable)",
    "render": "Render low-resolution previews",
    "export": "Export final full-quality videos",
    "admin": "Unlock protected footage",
}
DEFAULT_SCOPES = ("read", "edit", "render", "export")


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


class KeyStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = FileLock(str(path) + ".lock", timeout=10)

    def _load(self) -> list[dict[str, Any]]:
        return json.loads(self.path.read_text(encoding="utf-8"))["keys"] if self.path.is_file() else []

    def _save(self, keys: list[dict[str, Any]]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"keys": keys}, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.path)

    def create(self, name: str, scopes: list[str] | None = None, projects: list[str] | None = None, days: int | None = None) -> tuple[str, dict[str, Any]]:
        """projects limits the key to those project ids; days makes it expire."""
        name = str(name or "").strip()[:60]
        scopes = list(scopes or DEFAULT_SCOPES)
        if not name:
            raise ValueError("Give the key a name, e.g. the AI that will use it.")
        if not set(scopes) <= set(SCOPES):
            raise ValueError(f"Unknown scope. Valid: {', '.join(SCOPES)}.")
        if days is not None and not 1 <= int(days) <= 3650:
            raise ValueError("Expiry must be 1 to 3650 days.")
        secret = "studio_" + secrets.token_urlsafe(32)
        rec = {"id": "key_" + secrets.token_hex(4), "name": name, "hash": hashlib.sha256(secret.encode()).hexdigest(), "hint": secret[-4:],
               "scopes": scopes, "projects": list(projects) if projects else None, "created_at": _now().isoformat(),
               "expires_at": (_now() + timedelta(days=int(days))).isoformat() if days else None, "last_used_at": None, "revoked": False}
        with self._lock:
            self._save([*self._load(), rec])
        return secret, self._public(rec)

    @staticmethod
    def _public(rec: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in rec.items() if k != "hash"}

    def list(self) -> list[dict[str, Any]]:
        return [self._public(k) for k in self._load()]

    def revoke(self, key_id: str) -> bool:
        with self._lock:
            keys = self._load()
            hit = next((k for k in keys if k["id"] == key_id), None)
            if hit:
                hit["revoked"] = True
                self._save(keys)
        return hit is not None

    def verify(self, secret: str) -> dict[str, Any] | None:
        digest = hashlib.sha256(secret.encode()).hexdigest()
        rec = next((k for k in self._load() if secrets.compare_digest(k["hash"], digest)), None)
        if rec is None or rec["revoked"]:
            return None
        if rec["expires_at"] and datetime.fromisoformat(rec["expires_at"]) < _now():
            return None
        last = rec["last_used_at"]
        if last is None or _now() - datetime.fromisoformat(last) > timedelta(minutes=5):
            with self._lock:
                keys = self._load()
                for k in keys:
                    if k["id"] == rec["id"]:
                        k["last_used_at"] = _now().isoformat()
                self._save(keys)
        return self._public(rec)
