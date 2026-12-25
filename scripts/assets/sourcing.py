"""Provider-independent visual asset sourcing, meme tags & factual guards (Phase 5.2).

Supported official providers:
- Pexels (API key required via PEXELS_API_KEY env or config/local_tools.json)
- Wikimedia Commons (no API key required; authentic historical/factual imagery)
- Pixabay (optional secondary; API key via PIXABAY_API_KEY env or config/local_tools.json)

Never embeds secrets in source code, never exposes keys in responses, never invents
URLs, and never falsely marks unverified assets as approved for commercial reuse.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

MEME_SEMANTIC_TAGS = frozenset(
    {
        "surprise",
        "confusion",
        "awkward_silence",
        "comic_disbelief",
        "sarcasm",
        "frustration",
        "celebration",
        "exaggerated_reaction",
        "embarrassment",
        "playful_disappointment",
    }
)

FACTUAL_KEYWORDS = (
    "president", "minister", "government", "election", "court", "news", "incident",
    "history", "historical", "battle", "treaty", "company", "ceo", "launch", "india",
    "tamil nadu", "chennai", "world cup", "olympics", "nasa", "isro", "documentary",
)


def load_provider_config(workspace_root: Path) -> dict[str, Any]:
    """Check key presence safely without returning secret values."""
    cfg_path = workspace_root / "config" / "local_tools.json"
    cfg: dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    return {
        "pexels_configured": bool(os.environ.get("PEXELS_API_KEY") or cfg.get("pexels_api_key")),
        "pixabay_configured": bool(os.environ.get("PIXABAY_API_KEY") or cfg.get("pixabay_api_key")),
        "wikimedia_configured": True,  # Official public API requires no key
    }


def _get_secret(workspace_root: Path, env_name: str, cfg_key: str) -> str:
    val = os.environ.get(env_name, "").strip()
    if val:
        return val
    cfg_path = workspace_root / "config" / "local_tools.json"
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            return str(cfg.get(cfg_key, "")).strip()
        except Exception:
            return ""
    return ""


def classify_factual_vs_illustrative(transcript_excerpt: str) -> str:
    low = transcript_excerpt.lower()
    if any(k in low for k in FACTUAL_KEYWORDS):
        return "factual"
    return "illustrative"


def build_search_guidance(query: str, classification: str = "illustrative", orientation: str = "landscape") -> dict[str, Any]:
    q_enc = urllib.parse.quote_plus(query)
    if classification == "factual":
        pages = {
            "wikimedia_commons": f"https://commons.wikimedia.org/w/index.php?search={q_enc}&title=Special:MediaSearch&type=image",
        }
        note = "Prioritize authentic, license-verified imagery (CC0 / CC-BY / Public Domain). Do not substitute unrelated stock as factual evidence."
    else:
        pages = {
            "pexels": f"https://www.pexels.com/search/videos/{q_enc}/" if orientation == "landscape" else f"https://www.pexels.com/search/{q_enc}/",
            "pixabay": f"https://pixabay.com/videos/search/{q_enc}/",
        }
        note = "Free licensed stock permitted for illustrative B-roll. Verify license page before marking approved."
    return {
        "query": query,
        "classification": classification,
        "orientation": orientation,
        "candidate_search_pages": pages,
        "licensing_note": note,
        "manual_import_hint": "Download chosen asset locally and import via Assets tab or AssetRegistry.register_local_asset().",
    }


def _cache_file(workspace_root: Path, provider: str, query: str) -> Path:
    h = hashlib.sha256(f"{provider}::{query.strip().lower()}".encode("utf-8")).hexdigest()[:16]
    return workspace_root / "cache" / "asset_search" / f"{provider}_{h}.json"


def search_wikimedia_commons(
    workspace_root: Path,
    query: str,
    limit: int = 5,
    timeout_s: float = 8.0,
) -> dict[str, Any]:
    """Query official Wikimedia Commons MediaWiki API (no key needed). Cached 24h."""
    cf = _cache_file(workspace_root, "wikimedia", query)
    if cf.is_file() and (time.time() - cf.stat().st_mtime) < 86400:
        try:
            data = json.loads(cf.read_text(encoding="utf-8"))
            data["cache_hit"] = True
            return data
        except Exception:
            pass

    params = urllib.parse.urlencode(
        {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrnamespace": "6",
            "gsrsearch": query,
            "gsrlimit": str(max(1, min(10, limit))),
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
        }
    )
    url = f"https://commons.wikimedia.org/w/api.php?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": "TharunAIStudio/5.0 (local editorial tool)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        pages = list((payload.get("query", {}) or {}).get("pages", {}).values())
        candidates = []
        for pg in pages:
            ii = (pg.get("imageinfo") or [{}])[0]
            ext = ii.get("extmetadata") or {}
            lic = (ext.get("LicenseShortName") or {}).get("value", "verification_required")
            candidates.append(
                {
                    "title": pg.get("title", ""),
                    "provider": "wikimedia_commons",
                    "url": ii.get("url", ""),
                    "description_url": ii.get("descriptionurl", ""),
                    "width": ii.get("width"),
                    "height": ii.get("height"),
                    "mime": ii.get("mime"),
                    "license_type": lic,
                    "permission_status": "verification_required",
                    "classification": "factual",
                }
            )
        out = {"provider": "wikimedia_commons", "query": query, "ok": True, "cache_hit": False, "candidates": candidates}
        cf.parent.mkdir(parents=True, exist_ok=True)
        cf.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return out
    except Exception as exc:
        return {
            "provider": "wikimedia_commons",
            "query": query,
            "ok": False,
            "cache_hit": False,
            "error": f"{type(exc).__name__}: {exc}",
            "candidates": [],
            "fallback": build_search_guidance(query, classification="factual"),
        }


def search_pexels(
    workspace_root: Path,
    query: str,
    media_type: str = "videos",
    limit: int = 5,
    timeout_s: float = 8.0,
) -> dict[str, Any]:
    """Search official Pexels API if key is configured; otherwise return manual guidance."""
    key = _get_secret(workspace_root, "PEXELS_API_KEY", "pexels_api_key")
    if not key:
        return {
            "provider": "pexels",
            "query": query,
            "ok": False,
            "configured": False,
            "error": "PEXELS_API_KEY not configured (free key at https://www.pexels.com/api/).",
            "candidates": [],
            "fallback": build_search_guidance(query, classification="illustrative"),
        }
    cf = _cache_file(workspace_root, f"pexels_{media_type}", query)
    if cf.is_file() and (time.time() - cf.stat().st_mtime) < 86400:
        try:
            data = json.loads(cf.read_text(encoding="utf-8"))
            data["cache_hit"] = True
            return data
        except Exception:
            pass
    endpoint = "https://api.pexels.com/videos/search" if media_type == "videos" else "https://api.pexels.com/v1/search"
    url = f"{endpoint}?{urllib.parse.urlencode({'query': query, 'per_page': max(1, min(10, limit))})}"
    req = urllib.request.Request(url, headers={"Authorization": key, "User-Agent": "TharunAIStudio/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        items = payload.get("videos" if media_type == "videos" else "photos", [])
        candidates = [
            {
                "provider": "pexels",
                "source_url": it.get("url", ""),
                "creator": (it.get("user") or {}).get("name", "") if media_type == "videos" else it.get("photographer", ""),
                "width": it.get("width"),
                "height": it.get("height"),
                "duration_seconds": it.get("duration") if media_type == "videos" else None,
                "license_type": "Pexels License",
                "license_url": "https://www.pexels.com/license/",
                "permission_status": "verification_required",
                "classification": "illustrative",
            }
            for it in items
        ]
        out = {"provider": "pexels", "query": query, "ok": True, "configured": True, "cache_hit": False, "candidates": candidates}
        cf.parent.mkdir(parents=True, exist_ok=True)
        cf.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return out
    except Exception as exc:
        return {
            "provider": "pexels",
            "query": query,
            "ok": False,
            "configured": True,
            "error": f"{type(exc).__name__}: {exc}",
            "candidates": [],
            "fallback": build_search_guidance(query, classification="illustrative"),
        }


def save_provider_key(workspace_root: Path, provider: str, api_key: str) -> dict[str, Any]:
    """Persist API key strictly server-side in ignored config/local_tools.json."""
    prov = provider.strip().lower()
    if prov not in ("pixabay", "pexels"):
        raise ValueError(f"Unsupported key provider '{provider}'.")
    key_name = f"{prov}_api_key"
    cfg_path = workspace_root / "config" / "local_tools.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg: dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    clean = api_key.strip()
    if clean:
        cfg[key_name] = clean
    else:
        cfg.pop(key_name, None)
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return load_provider_config(workspace_root)


def get_provider_status(workspace_root: Path) -> list[dict[str, Any]]:
    """Return safe, masked status metadata for all stock/factual providers."""
    px_ok = bool(_get_secret(workspace_root, "PIXABAY_API_KEY", "pixabay_api_key"))
    pe_ok = bool(_get_secret(workspace_root, "PEXELS_API_KEY", "pexels_api_key"))
    return [
        {
            "provider": "pixabay",
            "display_name": "Pixabay (Primary Stock)",
            "role": "illustrative_stock",
            "configured": px_ok,
            "requires_key": True,
            "status": "configured" if px_ok else "awaiting_credentials",
            "docs_url": "https://pixabay.com/api/docs/",
            "note": "Free key required. 24h search caching enabled; images & videos supported.",
        },
        {
            "provider": "pexels",
            "display_name": "Pexels (Secondary Stock)",
            "role": "illustrative_stock",
            "configured": pe_ok,
            "requires_key": True,
            "status": "configured" if pe_ok else "awaiting_credentials",
            "docs_url": "https://www.pexels.com/api/documentation/",
            "note": "New key issuance may be paused; awaiting credentials unless key already held.",
        },
        {
            "provider": "wikimedia_commons",
            "display_name": "Wikimedia Commons (Factual)",
            "role": "factual_imagery",
            "configured": True,
            "requires_key": False,
            "status": "ready",
            "docs_url": "https://commons.wikimedia.org/wiki/Commons:API",
            "note": "No key required. Verify per-file licence and attribution before publishing.",
        },
    ]


def search_pixabay(
    workspace_root: Path,
    query: str,
    media_type: str = "videos",
    orientation: str = "all",
    safesearch: bool = True,
    limit: int = 5,
    timeout_s: float = 8.0,
) -> dict[str, Any]:
    """Query official Pixabay REST API (24h cached, rate-limit safe, no mass downloads)."""
    key = _get_secret(workspace_root, "PIXABAY_API_KEY", "pixabay_api_key")
    if not key:
        return {
            "provider": "pixabay",
            "query": query,
            "ok": False,
            "configured": False,
            "error": "PIXABAY_API_KEY not configured (free key at https://pixabay.com/api/docs/).",
            "candidates": [],
            "fallback": build_search_guidance(query, classification="illustrative"),
        }
    cf = _cache_file(workspace_root, f"pixabay_{media_type}_{orientation}", query)
    if cf.is_file() and (time.time() - cf.stat().st_mtime) < 86400:
        try:
            data = json.loads(cf.read_text(encoding="utf-8"))
            data["cache_hit"] = True
            return data
        except Exception:
            pass
    base = "https://pixabay.com/api/videos/" if media_type == "videos" else "https://pixabay.com/api/"
    params: dict[str, str] = {
        "key": key,
        "q": query,
        "per_page": str(max(3, min(10, limit))),
        "safesearch": "true" if safesearch else "false",
    }
    if orientation in ("horizontal", "vertical") and media_type != "videos":
        params["orientation"] = orientation
    url = f"{base}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "TharunAIStudio/5B.4 (local editorial tool)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            rate_rem = resp.headers.get("X-RateLimit-Remaining")
            payload = json.loads(resp.read().decode("utf-8"))
        hits = payload.get("hits", [])
        candidates = []
        for h in hits:
            if media_type == "videos":
                vids = h.get("videos") or {}
                med = vids.get("medium") or vids.get("small") or {}
                candidates.append({
                    "provider": "pixabay",
                    "title": h.get("tags", query),
                    "url": med.get("url", ""),
                    "source_url": h.get("pageURL", ""),
                    "creator": h.get("user", ""),
                    "width": med.get("width"),
                    "height": med.get("height"),
                    "duration_seconds": h.get("duration"),
                    "license_type": "Pixabay Content License",
                    "permission_status": "verification_required",
                    "classification": "illustrative",
                })
            else:
                candidates.append({
                    "provider": "pixabay",
                    "title": h.get("tags", query),
                    "url": h.get("largeImageURL") or h.get("webformatURL", ""),
                    "source_url": h.get("pageURL", ""),
                    "creator": h.get("user", ""),
                    "width": h.get("imageWidth"),
                    "height": h.get("imageHeight"),
                    "duration_seconds": None,
                    "license_type": "Pixabay Content License",
                    "permission_status": "verification_required",
                    "classification": "illustrative",
                })
        out = {
            "provider": "pixabay",
            "query": query,
            "ok": True,
            "configured": True,
            "cache_hit": False,
            "rate_limit_remaining": rate_rem,
            "candidates": candidates,
        }
        cf.parent.mkdir(parents=True, exist_ok=True)
        cf.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return out
    except Exception as exc:
        return {
            "provider": "pixabay",
            "query": query,
            "ok": False,
            "configured": True,
            "error": f"{type(exc).__name__}: {exc}",
            "candidates": [],
            "fallback": build_search_guidance(query, classification="illustrative"),
        }


def test_provider_connection(workspace_root: Path, provider: str) -> dict[str, Any]:
    """Run a lightweight connectivity check without returning secrets."""
    prov = provider.strip().lower()
    if prov == "pixabay":
        r = search_pixabay(workspace_root, "nature", media_type="images", limit=3)
        return {"provider": "pixabay", "ok": bool(r.get("ok")), "configured": r.get("configured", False), "error": r.get("error"), "rate_limit_remaining": r.get("rate_limit_remaining")}
    if prov == "pexels":
        r = search_pexels(workspace_root, "nature", media_type="photos", limit=3)
        return {"provider": "pexels", "ok": bool(r.get("ok")), "configured": r.get("configured", False), "error": r.get("error")}
    if prov == "wikimedia_commons":
        r = search_wikimedia_commons(workspace_root, "Chennai", limit=1)
        return {"provider": "wikimedia_commons", "ok": bool(r.get("ok")), "configured": True, "error": r.get("error")}
    return {"provider": prov, "ok": False, "error": f"Unknown provider '{prov}'."}


def build_generated_visual_prompt(
    subject: str,
    mood: str,
    aspect_ratio: str = "16:9",
    style: str = "minimal editorial illustration, clean composition, high contrast, no text or watermarks",
) -> dict[str, Any]:
    """Build a structured manual/web AI-image prompt (zero local SD/ComfyUI install)."""
    return {
        "subject": subject,
        "mood": mood,
        "aspect_ratio": aspect_ratio,
        "prompt": f"{subject}. Mood: {mood}. Style: {style}. Aspect ratio: {aspect_ratio}.",
        "classification": "illustrative",
        "ai_generated": True,
        "warning": "Generated visuals are strictly illustrative — never present as authentic documentary evidence.",
        "handoff_steps": [
            "Generate image in your preferred free web tool (e.g., Gemini Web / authorized free generator).",
            "Download locally and import via Assets tab with ai_generated=true and classification='illustrative'.",
        ],
    }
