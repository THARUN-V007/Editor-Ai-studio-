"""Local Starlette REST API & media server for Tharun AI Studio Dashboard (Phase 4.11 Final).

Security:
- Binds strictly to 127.0.0.1 (localhost only).
- Validates Origin for state-changing requests (blocks cross-origin CSRF).
- Validates project IDs via strict regex (`^[a-zA-Z0-9_-]{1,64}$`).
- Canonical path validation inside workspace root; blocks raw/ writes.
- HTTP Range byte-streaming for MP4 preview playback (never loads full videos in RAM).
- Reuses existing Python backend modules — zero duplicate business logic.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

from agent_integration.approval_manager import ApprovalManager
from agent_studio.http_api import build_routes as build_agent_routes
from agent_studio.keys import KeyStore
from agent_studio.service import Studio
from assets.registry import AssetRegistry
from assets.remote_import import import_asset_from_url, import_uploaded_file_base64
from assets.sourcing import (
    build_search_guidance,
    get_provider_status,
    load_provider_config,
    save_provider_key,
    search_pexels,
    search_pixabay,
    search_wikimedia_commons,
    test_provider_connection,
)
from creative_director.reference_intelligence import (
    build_reference_analysis_prompt,
    ensure_style_library,
    get_trend_cache,
    validate_and_import_reference_profile,
)
from visual_editing.composition import check_face_safe_position
from visual_editing.compositor import render_visual_composite_v2
from visual_editing.incremental_preview import render_incremental_preview
from visual_editing.operation_registry import (
    OPERATION_REGISTRY,
    STATUS_LABELS,
    adapt_proposal_to_visual_op,
    annotate_semantic_duplicates,
    get_op_spec,
    get_timeline_executable_ops,
    get_visual_executable_ops,
    map_source_interval_to_edited,
)
from visual_editing.project_config import (
    build_publishing_config,
    load_project_config,
    preview_dims_for_aspect,
    save_project_publishing_config,
)
from dashboard.activity import ActivityStore
from dashboard.acp_service import ACPPromptService, fetch_live_quota, find_agy_executable
from dashboard.gemini_handoff import get_gemini_handoff_state, validate_and_import_gemini_response
from dashboard.jobs import JobManager
from dashboard.storage_service import StorageService
from timeline.engine import TimelineError, TimelineProject, build_source_entry
from timeline.history import TimelineHistory
from timeline.preview_renderer import _compute_preview_cache_key, render_draft_preview

import hashlib
import platform
from datetime import datetime, timezone

PROJECT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
HIST_FILE_RE = re.compile(r"^[a-zA-Z0-9._-]{1,128}\.mp4$")
APP_VERSION = "5B.4"
SERVER_STARTED_AT = datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _compute_file_digest(*paths: Path) -> str:
    h = hashlib.sha256()
    for p in paths:
        if p.is_file():
            h.update(p.name.encode("utf-8"))
            h.update(p.read_bytes())
    return h.hexdigest()[:12]


ASSET_HASH = _compute_file_digest(STATIC_DIR / "index.html", STATIC_DIR / "styles.css", STATIC_DIR / "app.js")
BUILD_ID = _compute_file_digest(Path(__file__), STATIC_DIR / "index.html", STATIC_DIR / "styles.css", STATIC_DIR / "app.js")

JOB_MANAGER = JobManager(REPO_ROOT / "cache" / "dashboard_jobs.json", max_concurrent_heavy=1)
ACTIVITY_STORE = ActivityStore(REPO_ROOT / "cache" / "dashboard_activity.json")
STORAGE_SVC = StorageService(REPO_ROOT, REPO_ROOT / "config" / "storage_settings.json")
ACP_SVC = ACPPromptService(REPO_ROOT)
AGENT_ROUTES = build_agent_routes(Studio(REPO_ROOT, JOB_MANAGER), KeyStore(REPO_ROOT / "config" / "agent_keys.json"))


def get_build_info() -> dict[str, Any]:
    import starlette
    import uvicorn

    return {
        "app_name": "Tharun AI Studio",
        "app_version": APP_VERSION,
        "build_id": BUILD_ID,
        "asset_hash": ASSET_HASH,
        "started_at": SERVER_STARTED_AT,
        "python_version": platform.python_version(),
        "starlette_version": getattr(starlette, "__version__", "unknown"),
        "uvicorn_version": getattr(uvicorn, "__version__", "unknown"),
        "integrations": {
            "agy_cli": find_agy_executable() is not None,
            "pexels_configured": bool(load_provider_config(REPO_ROOT).get("pexels_configured")),
            "pixabay_configured": bool(load_provider_config(REPO_ROOT).get("pixabay_configured")),
            "wikimedia_commons": True,
        },
    }


def _log_mutation(project_id: str, action: str, result: str, entity_id: str = "", revision_id: str = "", detail: str = "") -> None:
    ACTIVITY_STORE.record(project_id, action, result, entity_id=entity_id, revision_id=revision_id, detail=detail)
    print(f"[MUTATION] proj={project_id} action={action} id={entity_id or '-'} rev={revision_id or '-'} result={result} {detail}", flush=True)

_STORAGE_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_STORAGE_TTL_S = 15.0


def _validate_project_id(pid: str) -> bool:
    return bool(PROJECT_ID_RE.match(pid))


def _project_dir(pid: str) -> Path:
    return (REPO_ROOT / "projects" / pid).resolve()


def _read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


CACHE_KEY_RE = re.compile(r"^[a-fA-F0-9]{12,64}$")


def _resolve_preview_for_timeline(
    pdir: Path,
    pid: str,
    ed_tl: dict[str, Any] | None,
    src_inv: dict[str, Any] | None,
    target_short_side: int = 480,
    target_fps: int = 30,
) -> dict[str, Any]:
    """Resolve revision-specific cached preview or report explicit stale/missing state."""
    prev_dir = pdir / "timeline" / "previews"
    sources_map = {s["source_id"]: s for s in (src_inv.get("sources", []) if src_inv else [])}
    ed_dur = float(ed_tl["total_duration_seconds"]) if ed_tl else None

    expected_key = None
    if ed_tl and sources_map:
        try:
            expected_key = _compute_preview_cache_key(ed_tl, sources_map, target_short_side, target_fps, "cpu")
        except Exception:
            expected_key = None

    # 1. Exact revision-specific cached preview
    if expected_key:
        rev_mp4 = prev_dir / f"rev_{expected_key[:12]}_{target_short_side}p.mp4"
        rev_json = prev_dir / f"rev_{expected_key[:12]}_{target_short_side}p.json"
        if rev_mp4.is_file():
            meta = _read_json(rev_json)
            return {
                "available": True,
                "preview_state": "matching",
                "url": f"/api/projects/{pid}/media/preview/{expected_key[:12]}",
                "cache_key": expected_key,
                "expected_duration_seconds": float(meta.get("expected_duration_seconds", ed_dur)) if meta else ed_dur,
                "matches_current_revision": True,
                "metadata": meta,
            }

    # 2. Check legacy shared preview path for duration match (backward compatible)
    leg_mp4 = prev_dir / f"{pid}_draft_480p.mp4"
    leg_json = _read_json(prev_dir / f"{pid}_draft_480p.json")
    if leg_mp4.is_file():
        leg_dur = float(leg_json["expected_duration_seconds"]) if (leg_json and "expected_duration_seconds" in leg_json) else None
        matches = (ed_dur is not None and leg_dur is not None and abs(leg_dur - ed_dur) <= 0.1)
        leg_key = leg_json.get("cache_key") if leg_json else None
        return {
            "available": True,
            "preview_state": "matching" if matches else "stale",
            "url": f"/api/projects/{pid}/media/draft_preview",
            "cache_key": leg_key,
            "expected_duration_seconds": leg_dur,
            "matches_current_revision": matches,
            "metadata": leg_json,
        }

    # 3. Also check if any rev_* sidecar exists (stale fallback)
    return {
        "available": False,
        "preview_state": "missing",
        "url": None,
        "cache_key": None,
        "expected_duration_seconds": None,
        "matches_current_revision": False,
        "metadata": None,
    }


def _is_loopback_origin(origin: str) -> bool:
    if not origin:
        return True
    try:
        parsed = urlparse(origin)
        return parsed.scheme in ("http", "https") and parsed.hostname in ("127.0.0.1", "localhost")
    except Exception:
        return False


class LocalSecurityMiddleware(BaseHTTPMiddleware):
    """Block cross-origin state-changing requests to localhost API.

    Through a tunnel or proxy (any Host that is not this computer) only the key-protected
    agent API is reachable, never the dashboard itself, which has no login.
    """

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        in_process_test = request.client is not None and request.client.host == "testclient"
        forwarded = any(h in request.headers for h in ("x-forwarded-for", "x-forwarded-host", "forwarded", "cf-connecting-ip"))
        remote = forwarded or not _is_loopback_origin(f"http://{request.headers.get('host', '')}")
        if remote and not in_process_test and path != "/mcp" and not path.startswith("/agent/v1/"):
            return JSONResponse({"error": "Only the agent API is available remotely."}, status_code=403)
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            origin = request.headers.get("origin", "")
            if origin and not _is_loopback_origin(origin):
                await request.body()
                return JSONResponse({"error": "Cross-origin state-changing request blocked."}, status_code=403)
        return await call_next(request)


EXECUTABLE_OPS = get_timeline_executable_ops() | get_visual_executable_ops()
TIMELINE_OPS = get_timeline_executable_ops()
VISUAL_OPS = get_visual_executable_ops()
ADVISORY_OPS = frozenset(k for k, v in OPERATION_REGISTRY.items() if v.get("status") == "advisory")
EXECUTION_STATE_LABELS = STATUS_LABELS


def _stream_video_range(file_path: Path, request: Request) -> Response:
    """Serve MP4 via Starlette's native FileResponse (built-in Range/206/416/ETag & safe close)."""
    if not file_path.is_file():
        return JSONResponse({"error": "Video file not found."}, status_code=404)
    return FileResponse(
        str(file_path),
        media_type="video/mp4",
        headers={
            "Accept-Ranges": "bytes",
            "Cache-Control": "no-cache",
        },
        content_disposition_type="inline",
    )


def _load_asset_bindings(pdir: Path) -> dict[str, dict[str, Any]]:
    data = _read_json(pdir / "creative_plan" / "asset_bindings.json")
    return data if isinstance(data, dict) else {}


def _save_asset_bindings(pdir: Path, bindings: dict[str, dict[str, Any]]) -> None:
    path = pdir / "creative_plan" / "asset_bindings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(bindings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _active_visual_plan_path(pdir: Path) -> Path:
    return pdir / "visual_plan" / "visual_plan_active.json"


def _load_active_visual_plan(pdir: Path, pid: str, rev_id: str) -> dict[str, Any]:
    ap = _active_visual_plan_path(pdir)
    vp = _read_json(ap)
    if isinstance(vp, dict) and isinstance(vp.get("operations"), list):
        return vp
    return {
        "visual_plan_id": f"vplan_active_{pid}",
        "base_revision_id": rev_id,
        "default_anchor_x": 0.5,
        "default_anchor_y": 0.38,
        "operations": [],
    }


def _default_search_terms(proposal: dict[str, Any]) -> str:
    params = proposal.get("parameters") or {}
    if params.get("search_query"):
        return str(params["search_query"])
    op = str(proposal.get("operation_type", ""))
    reason = str(proposal.get("creative_reason", "")).strip()
    if op == "insert_meme":
        return "funny reaction meme sticker subtle transparent"
    if "reflective" in reason.lower() or "peace" in reason.lower() or "silent" in reason.lower():
        return "person sitting alone beside window thoughtful cinematic stock footage"
    return " ".join(reason.split()[:7]) or "cinematic B-roll footage"


def _derive_execution_state(
    proposal: dict[str, Any],
    applied_op_ids: set[str],
    protected_reasons: list[str],
    applied_visual_ids: set[str],
    preview_visual_ids: set[str],
    edited_timeline: dict[str, Any] | None,
    asset_bindings: dict[str, dict[str, Any]],
) -> tuple[str, bool, str | None]:
    """Canonical lifecycle state derived exclusively from operation_registry.py."""
    op = str(proposal.get("operation_type", ""))
    pid = str(proposal.get("proposal_id", ""))
    spec = get_op_spec(op)
    handler = spec.get("handler")
    approval = str(proposal.get("approval_status") or "pending")

    if spec.get("status") == "advisory":
        return "advisory", False, None
    if spec.get("status") == "deferred":
        return "planned_later", False, f"Planned for {spec.get('phase', 'later phase')} — {spec.get('display_name')}"
    if spec.get("status") == "unsupported":
        return "unsupported", False, "Cannot apply automatically yet"

    # Already applied to timeline or active visual plan
    if pid in applied_op_ids or any(pid and pid in r for r in protected_reasons):
        return "applied", True, None
    if pid in applied_visual_ids:
        if pid in preview_visual_ids:
            return "included_in_preview", True, None
        return "applied", True, None

    if approval == "rejected":
        return "rejected", True, None
    if approval == "deferred":
        return "deferred", True, None

    # Exact duplicate across planning sessions -> never execute twice
    if proposal.get("duplicate_kind") == "exact_duplicate" and proposal.get("duplicate_of"):
        return "already_suggested", False, f"Duplicate of {proposal['duplicate_of']} — will not apply twice"

    # Check source-to-edited mapping for transcript exclusions already cut from timeline
    if handler == "transcript_metadata":
        m = map_source_interval_to_edited(
            float(proposal.get("start_seconds", 0.0)),
            float(proposal.get("end_seconds", 0.0)),
            edited_timeline,
        )
        if m["status"] == "already_removed":
            return "already_satisfied", False, "Referenced speech is already removed in this edit"
        return ("approved_awaiting_execution" if approval == "approved" else "pending_approval"), True, None

    # Asset-required visual operations
    if spec.get("requires_asset"):
        binding = asset_bindings.get(pid)
        has_asset = bool((binding and binding.get("local_path")) or (proposal.get("parameters") or {}).get("local_asset_path"))
        if not has_asset:
            kind = "waiting_for_image" if op == "insert_meme" else "waiting_for_footage"
            return kind, True, "Needs a permitted image or video asset before applying"

    if approval == "approved":
        return "approved_awaiting_execution", True, None
    return "pending_approval", True, None


def _load_merged_proposals(pdir: Path, pid: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    plan = _read_json(pdir / "creative_plan" / "creative_plan.json")
    acp_store = _read_json(pdir / "creative_plan" / "acp_proposals.json") or {"proposals": []}
    approvals = _read_json(pdir / "timeline" / "approvals.json")
    ed_tl = _read_json(pdir / "timeline" / "edited_timeline.json") or _read_json(pdir / "timeline" / "edited_timeline_draft.json")
    recs = approvals.get("records", {}) if approvals else {}
    bindings = _load_asset_bindings(pdir)

    hist = _read_json(pdir / "timeline" / "timeline_history.json")
    cur_rev = _revision_summary(hist)
    rev_id = cur_rev["revision_id"] if cur_rev else "baseline"
    active_vp = _load_active_visual_plan(pdir, pid, rev_id)
    applied_visual_ids = {str(o.get("proposal_id", "")) for o in active_vp.get("operations", []) if o.get("enabled", True)}

    # Check which visual ops are already rendered into the matching active preview
    cfg = load_project_config(pdir)
    cfg_hash = (cfg.get("publishing") or {}).get("config_hash", "")
    prev_sidecar = _read_json(pdir / "visual_plan" / "previews" / f"v5b_{rev_id}_{cfg_hash[:8]}.json") if (rev_id and cfg_hash) else None
    preview_visual_ids = set(prev_sidecar.get("included_proposal_ids", [])) if isinstance(prev_sidecar, dict) else set()

    applied_op_ids = {str(o.get("operation_id", "")) for o in (ed_tl.get("applied_operations", []) if ed_tl else [])}
    protected_reasons = [str(pr.get("reason", "")) for pr in (ed_tl.get("protected_intervals", []) if ed_tl else [])]

    raw_list: list[dict[str, Any]] = []
    for p in (plan.get("proposals", []) if plan else []):
        item = dict(p)
        item.setdefault("origin", "creative_director")
        raw_list.append(item)
    for p in acp_store.get("proposals", []):
        item = dict(p)
        item.setdefault("origin", "live_acp")
        raw_list.append(item)

    deduped_list = annotate_semantic_duplicates(raw_list)
    merged: list[dict[str, Any]] = []
    for item in deduped_list:
        op_type = str(item.get("operation_type", ""))
        spec = get_op_spec(op_type)
        key = f"{pid}::{item['proposal_id']}"
        if key in recs:
            item["approval_status"] = recs[key]["approval_decision"]
            item["execution_status"] = recs[key]["execution_status"]
            item["decision_origin"] = recs[key]["decision_origin"]
            item["content_hash"] = recs[key].get("content_hash")
        exec_state, engine_ok, note_msg = _derive_execution_state(
            item, applied_op_ids, protected_reasons, applied_visual_ids, preview_visual_ids, ed_tl, bindings
        )
        item["display_name"] = spec["display_name"]
        item["op_category"] = spec["category"]
        item["op_phase"] = spec["phase"]
        item["op_handler"] = spec["handler"]
        item["requires_asset"] = bool(spec.get("requires_asset", False))
        item["derived_execution_state"] = exec_state
        item["derived_execution_label"] = (
            f"Planned for {spec['phase']}" if exec_state == "planned_later" else EXECUTION_STATE_LABELS.get(exec_state, exec_state)
        )
        item["status_note"] = note_msg
        item["engine_supported"] = engine_ok
        if spec.get("requires_asset"):
            q = _default_search_terms(item)
            item["asset_binding"] = bindings.get(item["proposal_id"])
            item["asset_guidance"] = build_search_guidance(
                q,
                classification="illustrative",
                orientation="portrait" if (cfg.get("publishing") or {}).get("aspect_ratio") == "9:16" else "landscape",
            )
        merged.append(item)

    if plan is not None:
        plan = dict(plan)
        plan["proposals"] = merged
    return plan, merged


def _revision_summary(hist: dict[str, Any] | None) -> dict[str, Any] | None:
    if not hist or not hist.get("revisions"):
        return None
    revs = hist["revisions"]
    idx = int(hist.get("current_index", len(revs) - 1))
    if not (0 <= idx < len(revs)):
        return None
    cur = {k: v for k, v in revs[idx].items() if k != "state"}
    cur["revision_index"] = idx
    cur["total_revisions"] = len(revs)
    cur["can_undo"] = idx > 0
    cur["can_redo"] = idx < len(revs) - 1
    return cur


async def api_health(request: Request) -> JSONResponse:
    return JSONResponse(
        {
            "status": "ok",
            "app": "Tharun AI Studio",
            "phase": APP_VERSION,
            "build_id": BUILD_ID,
            "asset_hash": ASSET_HASH,
            "bind": "127.0.0.1:8765",
            "raw_footage_policy": "read_only_non_destructive",
            "agy_available": find_agy_executable() is not None,
            "ai_provider": "Antigravity ACP (Google OAuth)",
            "transcription_provider": "Gemini Web (manual assisted handoff)",
            "deferred_engines": [
                "automated_stock_download",
                "motion_graphics_library",
                "trend_intelligence",
                "bgm_sfx_mixing",
                "color_grading",
                "animated_captions",
                "final_export",
            ],
        }
    )


async def api_quota(request: Request) -> JSONResponse:
    refresh = request.query_params.get("refresh") == "1"
    if refresh:
        q = fetch_live_quota()
        if q.get("available"):
            ACP_SVC.quota_gate.update_from_usage(q["raw"])
    return JSONResponse({"quota": ACP_SVC.quota_gate.snapshot})


async def api_list_projects(request: Request) -> JSONResponse:
    projects_root = REPO_ROOT / "projects"
    projects_root.mkdir(parents=True, exist_ok=True)
    items = []
    for d in sorted(projects_root.iterdir()):
        if not d.is_dir() or not _validate_project_id(d.name):
            continue
        meta = _read_json(d / "project.json") or {}
        tl_edited = _read_json(d / "timeline" / "edited_timeline.json")
        tl_draft = _read_json(d / "timeline" / "edited_timeline_draft.json")
        plan = _read_json(d / "creative_plan" / "creative_plan.json")
        hist = _read_json(d / "timeline" / "timeline_history.json")
        cur_rev = _revision_summary(hist)
        status = (
            "committed_timeline"
            if tl_edited
            else ("draft_preview_ready" if tl_draft else ("awaiting_proposal_review" if plan else "created"))
        )
        items.append(
            {
                "project_id": d.name,
                "name": meta.get("name", d.name),
                "genre": meta.get("genre") or (plan.get("genre") if plan else "narrative"),
                "status": status,
                "revision_id": cur_rev["revision_id"] if cur_rev else None,
                "duration_seconds": tl_edited["total_duration_seconds"] if tl_edited else None,
                "has_plan": plan is not None,
                "has_preview": (d / "timeline" / "previews" / f"{d.name}_draft_480p.mp4").is_file(),
            }
        )
    return JSONResponse({"projects": items})


async def api_create_project(request: Request) -> JSONResponse:
    body = await request.json()
    pid = str(body.get("project_id", "")).strip()
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id (use letters, numbers, _, -; max 64 chars)."}, status_code=400)
    pdir = _project_dir(pid)
    if (pdir / "project.json").is_file():
        return JSONResponse({"error": f"Project '{pid}' already exists."}, status_code=409)
    pdir.mkdir(parents=True, exist_ok=True)
    meta = {
        "project_id": pid,
        "name": str(body.get("name", pid)).strip() or pid,
        "genre": str(body.get("genre", "narrative")),
        "editing_intensity": str(body.get("editing_intensity", "auto")),
        "output_orientation": str(body.get("output_orientation", "landscape")),
        "output_fps": int(body.get("output_fps", 30)),
        "status": "created",
    }
    (pdir / "project.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return JSONResponse({"project": meta}, status_code=201)


async def api_import_media(request: Request) -> JSONResponse:
    """Reference-based media import inside workspace root (never copies/modifies raw/)."""
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    pdir = _project_dir(pid)
    if not pdir.is_dir():
        return JSONResponse({"error": f"Project '{pid}' not found."}, status_code=404)
    body = await request.json()
    rel_path = str(body.get("source_path", "")).strip().replace("\\", "/")
    if not rel_path:
        return JSONResponse({"error": "source_path is required (relative to workspace root)."}, status_code=400)
    target = (REPO_ROOT / rel_path).resolve()
    try:
        target.relative_to(REPO_ROOT.resolve())
    except ValueError:
        return JSONResponse({"error": "Media path must remain inside workspace root."}, status_code=403)
    if not target.is_file():
        return JSONResponse({"error": f"Media file not found: {rel_path}"}, status_code=404)

    try:
        import hashlib
        import av

        h = hashlib.sha256()
        with target.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        sha = h.hexdigest()
        source_id = f"{target.stem}_{sha[:8]}"
        rel_posix = target.relative_to(REPO_ROOT.resolve()).as_posix()

        with av.open(str(target)) as container:
            v_stream = next((s for s in container.streams if s.type == "video"), None)
            if v_stream is None:
                return JSONResponse({"error": "No video stream found in media file."}, status_code=400)
            a_stream = next((s for s in container.streams if s.type == "audio"), None)
            dur_s = float(container.duration / 1_000_000.0) if container.duration else float((v_stream.duration or 0) * (v_stream.time_base or 0))
            avg_r = v_stream.average_rate or v_stream.base_rate
            base_r = v_stream.base_rate or avg_r
            fps_num = int(avg_r.numerator) if avg_r else 30
            fps_den = int(avg_r.denominator) if avg_r else 1
            is_vfr = bool(avg_r and base_r and abs(float(avg_r) - float(base_r)) > 0.05)
            v_start = float((v_stream.start_time or 0) * (v_stream.time_base or 0))
            a_start = float((a_stream.start_time or 0) * (a_stream.time_base or 0)) if a_stream else 0.0
            entry = build_source_entry(
                source_id=source_id,
                file_path=rel_posix,
                source_sha256=sha,
                duration_s=dur_s,
                width=int(v_stream.width),
                height=int(v_stream.height),
                fps_num=fps_num,
                fps_den=fps_den,
                has_audio=a_stream is not None,
                sample_rate=int(a_stream.rate) if (a_stream and a_stream.rate) else 48000,
                channels=int(a_stream.channels) if (a_stream and a_stream.channels) else 2,
                audio_offset_s=(a_start - v_start) if a_stream else 0.0,
                is_vfr=is_vfr,
                sync_status="stream_offset_probed",
            )
    except Exception as exc:
        return JSONResponse({"error": f"Failed to probe media: {exc}"}, status_code=400)

    tl_dir = pdir / "timeline"
    tl_dir.mkdir(parents=True, exist_ok=True)
    inv_path = tl_dir / "source_inventory.json"
    inv = _read_json(inv_path) or {"schema_version": "1.0.0", "project_id": pid, "source_count": 0, "sources": []}
    if any(s["source_sha256"] == entry["source_sha256"] for s in inv["sources"]):
        return JSONResponse({"status": "already_imported", "source": entry})

    inv["sources"].append(entry)
    inv["source_count"] = len(inv["sources"])
    inv_path.write_text(json.dumps(inv, indent=2) + "\n", encoding="utf-8")

    # Initialize baseline timeline if none exists
    if not (tl_dir / "edited_timeline.json").is_file():
        tp = TimelineProject(pid, output_orientation=entry.get("orientation", "landscape"))
        for s in inv["sources"]:
            tp.add_source(s)
        dicts = tp.to_dicts()
        (tl_dir / "assembly_timeline.json").write_text(json.dumps(dicts["assembly_timeline"], indent=2) + "\n", encoding="utf-8")
        (tl_dir / "edited_timeline.json").write_text(json.dumps(dicts["edited_timeline"], indent=2) + "\n", encoding="utf-8")
        hist = TimelineHistory(tl_dir / "timeline_history.json")
        hist.commit(dicts["edited_timeline"], [], reason="Initial imported source baseline.")

    return JSONResponse({"status": "imported", "source": entry}, status_code=201)


async def api_get_project(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    pdir = _project_dir(pid)
    if not pdir.is_dir():
        return JSONResponse({"error": f"Project '{pid}' not found."}, status_code=404)

    tl_dir = pdir / "timeline"
    cp_dir = pdir / "creative_plan"
    meta = _read_json(pdir / "project.json") or {"project_id": pid, "name": pid, "genre": "narrative"}
    plan, merged_proposals = _load_merged_proposals(pdir, pid)
    assets = _read_json(cp_dir / "asset_requirements.json")
    src_inv = _read_json(tl_dir / "source_inventory.json")
    asm_tl = _read_json(tl_dir / "assembly_timeline.json")
    has_committed = (tl_dir / "edited_timeline.json").is_file()
    ed_tl = _read_json(tl_dir / "edited_timeline.json") or _read_json(tl_dir / "edited_timeline_draft.json")
    hist = _read_json(tl_dir / "timeline_history.json")
    sync = _read_json(tl_dir / "sync_verification.json")
    prev_json = _read_json(tl_dir / "previews" / f"{pid}_draft_480p.json")
    prev_file = tl_dir / "previews" / f"{pid}_draft_480p.mp4"
    preview_exists = prev_file.is_file()

    cur_rev = _revision_summary(hist)
    meta = load_project_config(pdir)
    target_fps = int(meta.get("publishing", {}).get("fps") if isinstance(meta.get("publishing", {}).get("fps"), int) else meta.get("output_fps", 30))
    prev_info = _resolve_preview_for_timeline(pdir, pid, ed_tl, src_inv, target_short_side=480, target_fps=target_fps)

    # Check latest Phase 5B config-hash-keyed preview if available
    pub_cfg = meta.get("publishing") or {}
    cfg_hash = pub_cfg.get("config_hash", "")
    v5b_dir = pdir / "visual_plan" / "previews"
    active_rev_id = cur_rev["revision_id"] if cur_rev else ""
    v5b_mp4 = v5b_dir / f"v5b_{active_rev_id}_{cfg_hash[:8]}.mp4" if (active_rev_id and cfg_hash) else None
    v5b_preview = {
        "available": bool(v5b_mp4 and v5b_mp4.is_file()),
        "url": f"/api/projects/{pid}/media/visual/v5b_active" if (v5b_mp4 and v5b_mp4.is_file()) else None,
        "matches_active_revision": bool(v5b_mp4 and v5b_mp4.is_file()),
        "config_hash": cfg_hash,
        "revision_id": active_rev_id,
        "metadata": _read_json(v5b_mp4.with_suffix(".json")) if (v5b_mp4 and v5b_mp4.is_file()) else None,
    }

    revisions_list = []
    if hist and hist.get("revisions"):
        cur_idx = int(hist.get("current_index", len(hist["revisions"]) - 1))
        for i, r in enumerate(hist["revisions"]):
            revisions_list.append(
                {
                    "index": i,
                    "revision_id": r["revision_id"],
                    "duration_seconds": r.get("edited_duration_seconds"),
                    "reason": r.get("reason", ""),
                    "is_active": i == cur_idx,
                }
            )

    timeline_state = "none"
    if ed_tl:
        if cur_rev and cur_rev.get("is_draft"):
            timeline_state = "draft"
        elif has_committed:
            timeline_state = "committed"
        else:
            timeline_state = "draft"

    # Collect ALL real historical previews (read-only metadata)
    historical_previews: list[dict[str, Any]] = []
    for bucket, dpath in [
        ("timeline", pdir / "timeline" / "previews"),
        ("visual", pdir / "visual_plan" / "previews"),
    ]:
        if not dpath.is_dir():
            continue
        for fpath in sorted(dpath.glob("*.mp4")):
            sidecar = _read_json(fpath.with_suffix(".json")) or {}
            dur_s = sidecar.get("expected_duration_seconds") or sidecar.get("output_duration_seconds") or sidecar.get("duration_seconds")
            res = sidecar.get("target_resolution") or sidecar.get("output_resolution") or ""
            label = f"[{bucket}] {fpath.stem}"
            historical_previews.append({
                "label": label,
                "bucket": bucket,
                "url": f"/api/projects/{pid}/media/historical/{fpath.name}",
                "size_mb": round(fpath.stat().st_size / (1024 * 1024), 2),
                "filename": fpath.name,
                "duration_seconds": float(dur_s) if isinstance(dur_s, (int, float)) else None,
                "resolution": str(res) if res else "",
            })

    # Compute proposal lifecycle summary counts (all canonical registry states)
    prop_summary: dict[str, int] = {"total": len(merged_proposals)}
    for k in STATUS_LABELS:
        prop_summary[k] = 0
    for p in merged_proposals:
        ds = str(p.get("derived_execution_state", "pending_approval"))
        prop_summary[ds] = prop_summary.get(ds, 0) + 1
    # Convenient alias
    prop_summary["pending"] = prop_summary.get("pending_approval", 0)
    prop_summary["approved_engine_unavailable"] = prop_summary.get("unsupported", 0)

    active_vp = _load_active_visual_plan(pdir, pid, active_rev_id)

    return JSONResponse(
        {
            "meta": meta,
            "publishing": pub_cfg,
            "source_inventory": src_inv,
            "assembly_timeline": asm_tl,
            "edited_timeline": ed_tl,
            "timeline_state": timeline_state,
            "current_revision": cur_rev,
            "revisions": revisions_list,
            "creative_plan": plan or {"project_id": pid, "proposals": merged_proposals},
            "proposals": merged_proposals,
            "proposal_summary": prop_summary,
            "prompt_history": ACP_SVC.get_prompt_history(pid),
            "asset_requirements": assets,
            "sync_verification": sync,
            "preview": prev_info,
            "v5b_preview": v5b_preview,
            "active_visual_plan": active_vp,
            "historical_previews": historical_previews,
            "gemini": get_gemini_handoff_state(REPO_ROOT, pid),
            "jobs": JOB_MANAGER.list_jobs(pid),
            "activity": ACTIVITY_STORE.list_for_project(pid)[:30],
        }
    )


async def api_media_preview_key(request: Request) -> Response:
    pid = request.path_params["project_id"]
    key = request.path_params["cache_key"]
    if not _validate_project_id(pid) or not CACHE_KEY_RE.match(key):
        return JSONResponse({"error": "Invalid project_id or cache_key."}, status_code=400)
    prev_path = _project_dir(pid) / "timeline" / "previews" / f"rev_{key[:12]}_480p.mp4"
    return _stream_video_range(prev_path, request)


async def api_media(request: Request) -> Response:
    pid = request.path_params["project_id"]
    kind = request.path_params["kind"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    pdir = _project_dir(pid)
    if kind == "draft_preview":
        return _stream_video_range(pdir / "timeline" / "previews" / f"{pid}_draft_480p.mp4", request)
    if kind == "source":
        src_inv = _read_json(pdir / "timeline" / "source_inventory.json")
        if not src_inv or not src_inv.get("sources"):
            return JSONResponse({"error": "No source video registered."}, status_code=404)
        rel = src_inv["sources"][0]["source_file_path"]
        target = (REPO_ROOT / rel).resolve()
        try:
            target.relative_to(REPO_ROOT.resolve())
        except ValueError:
            return JSONResponse({"error": "Forbidden path."}, status_code=403)
        return _stream_video_range(target, request)
    return JSONResponse({"error": f"Unknown media kind '{kind}'."}, status_code=400)


async def api_proposal_decision(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    prop_id = request.path_params["proposal_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    body = await request.json()
    decision = str(body.get("decision", ""))
    note = str(body.get("note", ""))

    pdir = _project_dir(pid)
    _, merged = _load_merged_proposals(pdir, pid)
    target = next((p for p in merged if p["proposal_id"] == prop_id), None)
    if target is None:
        return JSONResponse({"error": f"Proposal '{prop_id}' not found."}, status_code=404)

    # Stale hash check if client provided expected_hash
    exp_hash = body.get("expected_hash")
    if exp_hash and target.get("content_hash") and exp_hash != target.get("content_hash"):
        return JSONResponse({"error": "Proposal changed since last load (stale hash). Refresh and retry."}, status_code=409)

    am = ApprovalManager(pdir / "timeline" / "approvals.json")
    am.register_proposal(dict(target, project_id=pid), version=int(target.get("proposal_version", 1)))
    try:
        rec = am.record_decision(pid, prop_id, decision, origin="actual_human", note=note)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    _log_mutation(pid, f"proposal_{decision}", "ok", entity_id=prop_id, detail=note or target.get("operation_type", ""))
    return JSONResponse({"record": rec, "proposal_id": prop_id, "decision": decision})


async def api_group_decision(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    body = await request.json()
    category = str(body.get("category", ""))
    decision = str(body.get("decision", ""))
    note = str(body.get("note", "grouped dashboard action"))

    pdir = _project_dir(pid)
    _, merged = _load_merged_proposals(pdir, pid)
    if not merged:
        return JSONResponse({"error": "No proposals found."}, status_code=404)
    am = ApprovalManager(pdir / "timeline" / "approvals.json")
    updated = []
    executable_count = 0
    deferred_engine_count = 0
    for p in merged:
        if category == "all_pending":
            key = f"{pid}::{p['proposal_id']}"
            existing = am._data["records"].get(key)
            if existing and existing.get("approval_decision") != "pending":
                continue
        elif p.get("category") != category:
            continue
        am.register_proposal(dict(p, project_id=pid), version=int(p.get("proposal_version", 1)))
        try:
            rec = am.record_decision(pid, p["proposal_id"], decision, origin="actual_human", note=note)
            updated.append(rec["proposal_id"])
            if p.get("engine_supported"):
                executable_count += 1
            else:
                deferred_engine_count += 1
        except Exception:
            continue
    _log_mutation(pid, f"group_{decision}", "ok", entity_id=category, detail=f"count={len(updated)} exec={executable_count}")
    return JSONResponse(
        {
            "updated_ids": updated,
            "count": len(updated),
            "executable_count": executable_count,
            "deferred_engine_count": deferred_engine_count,
        }
    )


async def api_manual_timeline_op(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    body = await request.json()
    op = str(body.get("operation", ""))
    pdir = _project_dir(pid)
    tl_dir = pdir / "timeline"
    hist = TimelineHistory(tl_dir / "timeline_history.json")

    if op == "undo":
        try:
            rev = hist.undo()
            (tl_dir / "edited_timeline.json").write_text(json.dumps(rev["state"], indent=2) + "\n", encoding="utf-8")
            return JSONResponse(
                {
                    "status": "undone",
                    "revision_id": rev["revision_id"],
                    "duration_seconds": rev["edited_duration_seconds"],
                    "edited_timeline": rev["state"],
                    "current_revision": _revision_summary(hist._data),
                }
            )
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    if op == "redo":
        try:
            rev = hist.redo()
            (tl_dir / "edited_timeline.json").write_text(json.dumps(rev["state"], indent=2) + "\n", encoding="utf-8")
            return JSONResponse(
                {
                    "status": "redone",
                    "revision_id": rev["revision_id"],
                    "duration_seconds": rev["edited_duration_seconds"],
                    "edited_timeline": rev["state"],
                    "current_revision": _revision_summary(hist._data),
                }
            )
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    src_inv = _read_json(tl_dir / "source_inventory.json")
    ed_tl = _read_json(tl_dir / "edited_timeline.json") or _read_json(tl_dir / "edited_timeline_draft.json")
    if not src_inv or not ed_tl:
        return JSONResponse({"error": "Timeline not initialized for project."}, status_code=404)

    tp = TimelineProject(pid, output_orientation=ed_tl.get("output_orientation", "landscape"))
    for s in src_inv["sources"]:
        tp.add_source(s)
    tp.edited_segments = list(ed_tl["segments"])
    tp.protected_intervals = list(ed_tl.get("protected_intervals", []))
    tp.effect_anchors = list(ed_tl.get("effect_anchors", []))
    tp.applied_operations = list(ed_tl.get("applied_operations", []))

    try:
        sid = str(body.get("source_id") or src_inv["sources"][0]["source_id"])
        start_s = float(body["start_seconds"])
        end_s = float(body["end_seconds"])
        if op == "remove":
            ripple = bool(body.get("ripple", True))
            rec = tp.remove_source_range(sid, start_s, end_s, ripple=ripple, reason=str(body.get("reason", "manual_dashboard_cut")))
        elif op == "mute":
            rec = tp.mute_source_range(sid, start_s, end_s, muted=bool(body.get("muted", True)))
        elif op == "protect":
            prot_id = tp.add_protected_interval(sid, start_s, end_s, reason=str(body.get("reason", "manual_dashboard_protect")))
            rec = {"operation_type": "protect", "protection_id": prot_id}
        else:
            return JSONResponse({"error": f"Unsupported manual operation '{op}'."}, status_code=400)
    except (TimelineError, KeyError, ValueError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)

    new_state = tp.to_dicts()["edited_timeline"]
    rev = hist.commit(new_state, [rec.get("operation_id", op)], reason=f"Dashboard manual op: {op}")
    (tl_dir / "edited_timeline.json").write_text(json.dumps(new_state, indent=2) + "\n", encoding="utf-8")
    return JSONResponse(
        {
            "status": "applied",
            "operation": rec,
            "revision_id": rev["revision_id"],
            "edited_timeline": new_state,
            "current_revision": _revision_summary(hist._data),
        }
    )


async def api_smart_prompt(request: Request) -> JSONResponse:
    """Route deterministic commands locally (0 tokens); submit creative prompts to real ACP job."""
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    pdir = _project_dir(pid)
    if not pdir.is_dir():
        return JSONResponse({"error": f"Project '{pid}' not found."}, status_code=404)

    body = await request.json()
    text = str(body.get("prompt", "")).strip()
    if not text:
        return JSONResponse({"error": "Prompt cannot be empty."}, status_code=400)
    low = text.lower()
    tl_dir = pdir / "timeline"

    # 1. Deterministic local commands (0 AI tokens)
    if low in ("undo", "undo last cut"):
        hist = TimelineHistory(tl_dir / "timeline_history.json")
        try:
            rev = hist.undo()
            (tl_dir / "edited_timeline.json").write_text(json.dumps(rev["state"], indent=2) + "\n", encoding="utf-8")
            reply = f"Undid to revision {rev['revision_id']} ({rev['edited_duration_seconds']:.3f}s)."
            return JSONResponse({"routed_to": "deterministic_local", "ai_tokens_used": 0, "reply": reply})
        except Exception as exc:
            return JSONResponse({"routed_to": "deterministic_local", "ai_tokens_used": 0, "reply": f"Cannot undo: {exc}"})

    if low in ("redo",):
        hist = TimelineHistory(tl_dir / "timeline_history.json")
        try:
            rev = hist.redo()
            (tl_dir / "edited_timeline.json").write_text(json.dumps(rev["state"], indent=2) + "\n", encoding="utf-8")
            reply = f"Redid to revision {rev['revision_id']} ({rev['edited_duration_seconds']:.3f}s)."
            return JSONResponse({"routed_to": "deterministic_local", "ai_tokens_used": 0, "reply": reply})
        except Exception as exc:
            return JSONResponse({"routed_to": "deterministic_local", "ai_tokens_used": 0, "reply": f"Cannot redo: {exc}"})

    if "duration" in low or low == "status":
        ed_tl = _read_json(tl_dir / "edited_timeline.json") or _read_json(tl_dir / "edited_timeline_draft.json")
        dur = ed_tl["total_duration_seconds"] if ed_tl else 0.0
        rev_sum = _revision_summary(_read_json(tl_dir / "timeline_history.json"))
        rid = rev_sum["revision_id"] if rev_sum else "none"
        return JSONResponse(
            {
                "routed_to": "deterministic_local",
                "ai_tokens_used": 0,
                "reply": f"Active revision {rid} · edited timeline duration: {dur:.4f}s.",
            }
        )

    # 2. Creative / natural-language prompt -> real ACP background job
    use_mock = bool(body.get("mock_acp", False))
    selected_ctx = body.get("selected_context") if isinstance(body.get("selected_context"), dict) else None

    if not use_mock and find_agy_executable() is None:
        return JSONResponse(
            {"error": "Antigravity CLI (`agy`) not found on this machine. Cannot submit live ACP prompt."},
            status_code=503,
        )

    def _run_acp(cancel_ev, update_fn):
        return ACP_SVC.run_acp_prompt_job(
            project_id=pid,
            prompt_text=text,
            selected_context=selected_ctx,
            cancel_ev=cancel_ev,
            update_fn=update_fn,
            mock_mode=use_mock,
            timeout_s=float(body.get("timeout_s", 90.0)),
        )

    job = JOB_MANAGER.submit(
        pid,
        "acp_prompt",
        f"ACP prompt: {text[:60]}",
        _run_acp,
        heavy=True,
    )
    return JSONResponse(
        {
            "routed_to": "mock_acp" if use_mock else "live_acp",
            "ai_tokens_used": None,
            "job": job,
            "reply": f"Submitted to {'Mock ACP' if use_mock else 'Live Antigravity ACP'} as background job {job['job_id']}. Pending result...",
        },
        status_code=202,
    )


async def api_prompt_history(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    return JSONResponse({"entries": ACP_SVC.get_prompt_history(pid)})


async def api_gemini_state(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    return JSONResponse(get_gemini_handoff_state(REPO_ROOT, pid))


async def api_gemini_import(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    bid = request.path_params["batch_id"]
    if not _validate_project_id(pid) or not _validate_project_id(bid):
        return JSONResponse({"error": "Invalid project_id or batch_id."}, status_code=400)
    body = await request.json()
    raw = str(body.get("response_text", ""))
    res = validate_and_import_gemini_response(REPO_ROOT, pid, bid, raw)
    return JSONResponse(res, status_code=200 if res["valid"] else 400)


async def api_trigger_preview(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    pdir = _project_dir(pid)
    tl_dir = pdir / "timeline"
    src_inv = _read_json(tl_dir / "source_inventory.json")
    ed_tl = _read_json(tl_dir / "edited_timeline.json") or _read_json(tl_dir / "edited_timeline_draft.json")
    if not src_inv or not ed_tl:
        return JSONResponse({"error": "Timeline not initialized for project."}, status_code=404)

    meta = _read_json(pdir / "project.json") or {}
    target_fps = int(meta.get("output_fps", 30))
    sources_map = {s["source_id"]: s for s in src_inv["sources"]}
    cache_key = _compute_preview_cache_key(ed_tl, sources_map, 480, target_fps, "cpu")
    out_mp4 = tl_dir / "previews" / f"rev_{cache_key[:12]}_480p.mp4"

    def _run_preview(cancel_ev, update_fn):
        update_fn(f"Rendering seek-optimized 480p preview ({cache_key[:8]})...", None)
        res = render_draft_preview(
            edited_timeline=ed_tl,
            sources=sources_map,
            output_mp4=out_mp4,
            workspace_root=REPO_ROOT,
            target_short_side=480,
            target_fps=target_fps,
            backend="cpu",
        )
        return {
            "cache_key": cache_key,
            "cache_hit": res["cache_hit"],
            "time_s": res["processing_time_seconds"],
            "size_bytes": res["file_size_bytes"],
        }

    job = JOB_MANAGER.submit(pid, "render_preview", f"Render 480p preview ({cache_key[:8]}) for {pid}", _run_preview, heavy=True)
    return JSONResponse({"job": job, "cache_key": cache_key}, status_code=202)


async def api_jobs(request: Request) -> JSONResponse:
    pid = request.query_params.get("project_id")
    return JSONResponse({"jobs": JOB_MANAGER.list_jobs(pid)})


async def api_cancel_job(request: Request) -> JSONResponse:
    job_id = request.path_params["job_id"]
    try:
        j = JOB_MANAGER.cancel(job_id)
        return JSONResponse({"job": j})
    except KeyError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)


async def api_storage(request: Request) -> JSONResponse:
    refresh = request.query_params.get("refresh") == "1"
    now = time.monotonic()
    if refresh or _STORAGE_CACHE["data"] is None or (now - _STORAGE_CACHE["ts"]) > _STORAGE_TTL_S:
        _STORAGE_CACHE["data"] = STORAGE_SVC.get_usage_summary()
        _STORAGE_CACHE["ts"] = now
    return JSONResponse(_STORAGE_CACHE["data"])


async def api_storage_settings(request: Request) -> JSONResponse:
    body = await request.json()
    saved = STORAGE_SVC.save_settings(body)
    _STORAGE_CACHE["data"] = None
    return JSONResponse({"settings": saved})


async def api_assets_list(request: Request) -> JSONResponse:
    reg = AssetRegistry(REPO_ROOT)
    q = request.query_params.get("q", "")
    atype = request.query_params.get("type") or None
    st = request.query_params.get("status") or None
    return JSONResponse(
        {
            "assets": reg.search(query=q, asset_type=atype, approval_status=st),
            "total_registered_bytes": reg.total_registered_bytes(),
            "providers": load_provider_config(REPO_ROOT),
        }
    )


async def api_assets_import(request: Request) -> JSONResponse:
    body = await request.json()
    rel = str(body.get("file_path", "")).strip().replace("\\", "/")
    if not rel:
        return JSONResponse({"error": "file_path is required."}, status_code=400)
    target = (REPO_ROOT / rel).resolve()
    try:
        target.relative_to(REPO_ROOT.resolve())
    except ValueError:
        return JSONResponse({"error": "Asset path must stay inside workspace root."}, status_code=403)
    reg = AssetRegistry(REPO_ROOT)
    try:
        rec = reg.register_local_asset(
            target,
            asset_type=str(body.get("asset_type", "stock_photo")),
            description=str(body.get("description", "")),
            source_provider=str(body.get("source_provider", "local_user")),
            source_url=str(body.get("source_url", "")),
            license_type=str(body.get("license_type", "verification_required")),
            classification=str(body.get("classification", "illustrative")),
            ai_generated=bool(body.get("ai_generated", False)),
            tags=list(body.get("tags") or []),
            project_id=body.get("project_id") or None,
        )
        return JSONResponse({"asset": rec}, status_code=200 if rec.get("deduplicated") else 201)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


async def api_trends(request: Request) -> JSONResponse:
    force = request.query_params.get("refresh") == "1"
    return JSONResponse(get_trend_cache(REPO_ROOT, force_refresh=force))


async def api_visual_plan(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    pdir = _project_dir(pid)
    hist = _read_json(pdir / "timeline" / "timeline_history.json")
    cur_rev = _revision_summary(hist)
    rev_id = cur_rev["revision_id"] if cur_rev else "baseline"
    active_vp = _load_active_visual_plan(pdir, pid, rev_id)
    prev_dir = pdir / "visual_plan" / "previews"
    land = prev_dir / f"{pid}_visual_landscape_480p.mp4"
    port = prev_dir / f"{pid}_visual_portrait_480p.mp4"
    return JSONResponse(
        {
            "visual_plan": active_vp,
            "source_file": "visual_plan_active.json",
            "previews": {
                "landscape": {
                    "available": land.is_file(),
                    "url": f"/api/projects/{pid}/media/visual/landscape" if land.is_file() else None,
                    "metadata": _read_json(land.with_suffix(".json")),
                },
                "portrait": {
                    "available": port.is_file(),
                    "url": f"/api/projects/{pid}/media/visual/portrait" if port.is_file() else None,
                    "metadata": _read_json(port.with_suffix(".json")),
                },
            },
        }
    )


async def api_media_historical(request: Request) -> Response:
    pid = request.path_params["project_id"]
    fname = request.path_params["filename"]
    if not _validate_project_id(pid) or not HIST_FILE_RE.match(fname):
        return JSONResponse({"error": "Invalid project_id or preview filename."}, status_code=400)
    pdir = _project_dir(pid)
    for dpath in (pdir / "timeline" / "previews", pdir / "visual_plan" / "previews"):
        candidate = (dpath / fname).resolve()
        try:
            candidate.relative_to(dpath.resolve())
        except ValueError:
            return JSONResponse({"error": "Forbidden preview path."}, status_code=403)
        if candidate.is_file():
            return _stream_video_range(candidate, request)
    return JSONResponse({"error": f"Historical preview '{fname}' not found."}, status_code=404)


async def api_media_visual(request: Request) -> Response:
    pid = request.path_params["project_id"]
    variant = request.path_params["variant"]
    if not _validate_project_id(pid) or variant not in ("landscape", "portrait", "v5b_active"):
        return JSONResponse({"error": "Invalid project_id or variant."}, status_code=400)
    pdir = _project_dir(pid)
    if variant == "v5b_active":
        cfg = load_project_config(pdir)
        cfg_hash = (cfg.get("publishing") or {}).get("config_hash", "")
        hist = _read_json(pdir / "timeline" / "timeline_history.json")
        cur_rev = _revision_summary(hist)
        rev_id = cur_rev["revision_id"] if cur_rev else ""
        target = pdir / "visual_plan" / "previews" / f"v5b_{rev_id}_{cfg_hash[:8]}.mp4"
    else:
        target = pdir / "visual_plan" / "previews" / f"{pid}_visual_{variant}_480p.mp4"
    return _stream_video_range(target, request)


async def api_publishing_get(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    return JSONResponse(load_project_config(_project_dir(pid)))


async def api_publishing_set(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    body = await request.json()
    try:
        pub = build_publishing_config(
            content_type=str(body.get("content_type", "narrative")),
            publishing_destination=str(body.get("publishing_destination", "youtube_shorts")),
            aspect_ratio=body.get("aspect_ratio"),
            width=body.get("width"),
            height=body.get("height"),
            fps=body.get("fps", "auto"),
            composition_mode=str(body.get("composition_mode", "preserve_original")),
            default_anchor_x=float(body.get("default_anchor_x", 0.5)),
            default_anchor_y=float(body.get("default_anchor_y", 0.38)),
            editing_intensity=str(body.get("editing_intensity", "adaptive")),
            reference_profile_id=str(body.get("reference_profile_id", "auto")),
            custom_instructions=str(body.get("custom_instructions", "")),
        )
        saved = save_project_publishing_config(_project_dir(pid), pub)
        return JSONResponse(saved)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


async def api_revisions_list(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    hist = _read_json(_project_dir(pid) / "timeline" / "timeline_history.json")
    if not hist or not hist.get("revisions"):
        return JSONResponse({"revisions": [], "current_index": -1})
    cur_idx = int(hist.get("current_index", len(hist["revisions"]) - 1))
    items = [
        {
            "index": i,
            "revision_id": r["revision_id"],
            "duration_seconds": r.get("edited_duration_seconds"),
            "reason": r.get("reason", ""),
            "is_active": i == cur_idx,
        }
        for i, r in enumerate(hist["revisions"])
    ]
    return JSONResponse({"revisions": items, "current_index": cur_idx})


async def api_select_revision(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    body = await request.json()
    target_rev = str(body.get("revision_id", "")).strip()
    tl_dir = _project_dir(pid) / "timeline"
    h_path = tl_dir / "timeline_history.json"
    hist = _read_json(h_path)
    if not hist or not hist.get("revisions"):
        return JSONResponse({"error": "No timeline history found."}, status_code=404)
    idx = next((i for i, r in enumerate(hist["revisions"]) if r["revision_id"] == target_rev), None)
    if idx is None:
        return JSONResponse({"error": f"Unknown revision_id '{target_rev}'."}, status_code=404)
    hist["current_index"] = idx
    h_path.write_text(json.dumps(hist, indent=2) + "\n", encoding="utf-8")
    (tl_dir / "edited_timeline.json").write_text(json.dumps(hist["revisions"][idx]["state"], indent=2) + "\n", encoding="utf-8")
    return JSONResponse({"status": "restored", "revision_id": target_rev, "index": idx, "duration_seconds": hist["revisions"][idx]["edited_duration_seconds"]})


async def api_generate_ai_plan(request: Request) -> JSONResponse:
    """Mandatory execution gate + live ACP creative planning consuming persisted publishing config."""
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    pdir = _project_dir(pid)
    cfg = load_project_config(pdir)
    pub = cfg.get("publishing") or {}
    if not pub.get("configured"):
        return JSONResponse(
            {"error": "Project setup incomplete. Configure publishing destination, aspect ratio, and composition mode before generating an AI Edit Plan."},
            status_code=400,
        )
    body = await request.json() if (await request.body()) else {}
    use_mock = bool(body.get("mock_acp", False))
    if not use_mock and find_agy_executable() is None:
        return JSONResponse({"error": "Antigravity CLI (agy) not found. Cannot run live ACP planning."}, status_code=503)

    tl_dir = pdir / "timeline"
    hist = _read_json(tl_dir / "timeline_history.json")
    cur_rev = _revision_summary(hist)
    ed_tl = _read_json(tl_dir / "edited_timeline.json") or _read_json(tl_dir / "edited_timeline_draft.json")
    tr_path = REPO_ROOT / "cache" / "transcripts" / "gemini" / pid / "source_transcript.json"
    tr_excerpt = ""
    if tr_path.is_file():
        tr = _read_json(tr_path) or {}
        segs = tr.get("segments", [])[:12]
        tr_excerpt = " | ".join(f"[{s.get('start_seconds',0):.1f}-{s.get('end_seconds',0):.1f}s] {s.get('english_translation','')}" for s in segs)

    ref_lib = ensure_style_library(REPO_ROOT)
    ref_id = pub.get("reference_profile_id", "none")
    ref_status = "unverified"
    for prof in ref_lib.get("profiles", {}).values():
        if prof.get("profile_id") == ref_id:
            ref_status = prof.get("verification_status", "unverified")
            break

    reg_assets = AssetRegistry(REPO_ROOT).search(project_id=pid)
    _, existing_props = _load_merged_proposals(pdir, pid)
    existing_summary = "; ".join(
        f"{x.get('operation_type')}({x.get('start_seconds')}-{x.get('end_seconds')}s:{x.get('derived_execution_state')})"
        for x in existing_props[:20]
        if not x.get("duplicate_of")
    )
    extra_instructions = str(body.get("instructions", "")).strip()
    prompt_text = (
        f"Generate a genuine, restrained, speaker-first visual edit plan for project '{pid}' "
        f"on timeline revision '{cur_rev['revision_id'] if cur_rev else 'unknown'}' "
        f"(duration={ed_tl['total_duration_seconds'] if ed_tl else 0}s).\n"
        f"ALREADY EXISTING DECISIONS (DO NOT DUPLICATE THESE):\n"
        f"- {existing_summary or 'None'}\n"
        f"USER-CONFIGURED PUBLISHING SETTINGS:\n"
        f"- Destination: {pub['publishing_destination']}\n"
        f"- Aspect ratio: {pub['aspect_ratio']} ({pub['output_resolution']['width']}x{pub['output_resolution']['height']})\n"
        f"- FPS: {pub['fps']}\n"
        f"- Composition mode: {pub['composition_mode']} (default anchor: {pub.get('default_anchor_x',0.5)}, {pub.get('default_anchor_y',0.38)})\n"
        f"- Genre / intensity: {pub['content_type']} / {pub['editing_intensity']}\n"
        f"- Reference profile: {ref_id} (status: {ref_status})\n"
        f"- Custom instructions: {pub.get('custom_instructions') or 'None'}\n"
        f"- Extra prompt: {extra_instructions or 'None'}\n"
        f"- Verified transcript excerpt: {tr_excerpt[:900] or 'None'}\n"
        f"- Available registered assets: {len(reg_assets)}\n"
        "Avoid corporate lower thirds, forced navy/coral branding, or overlays covering eyes/mouth. "
        "Return 2-4 meaningful, non-destructive proposals (emphasis_zoom, cover_visual_keep_narration, or exclude_transcription) "
        "with approval_status='pending'."
    )

    def _run(cancel_ev, update_fn):
        return ACP_SVC.run_acp_prompt_job(
            project_id=pid,
            prompt_text=prompt_text,
            selected_context={"publishing_config_hash": pub.get("config_hash"), "revision_id": cur_rev["revision_id"] if cur_rev else None},
            cancel_ev=cancel_ev,
            update_fn=update_fn,
            mock_mode=use_mock,
            timeout_s=float(body.get("timeout_s", 90.0)),
        )

    job = JOB_MANAGER.submit(pid, "acp_creative_plan", f"Generate AI Edit Plan ({pub['aspect_ratio']} · {pub['composition_mode']})", _run, heavy=True)
    return JSONResponse({"job": job, "publishing_config_hash": pub.get("config_hash"), "routed_to": "mock_acp" if use_mock else "live_acp"}, status_code=202)


async def api_update_visual_op(request: Request) -> JSONResponse:
    """Deterministic local parameter override for a visual operation (0 AI calls)."""
    pid = request.path_params["project_id"]
    op_id = request.path_params["op_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    body = await request.json()
    pdir = _project_dir(pid)
    vp_path = None
    for cand in (_active_visual_plan_path(pdir), pdir / "visual_plan" / "visual_plan.json", pdir / "visual_plan" / "visual_plan_p5a_9x16.json"):
        if cand.is_file():
            c_data = _read_json(cand) or {}
            if any(o.get("proposal_id") == op_id for o in c_data.get("operations", [])):
                vp_path = cand
                break
    if vp_path is None:
        return JSONResponse({"error": f"Operation '{op_id}' not found in any visual plan."}, status_code=404)
    vp = _read_json(vp_path)
    target = next((o for o in vp.get("operations", []) if o.get("proposal_id") == op_id), None)
    if target is None:
        return JSONResponse({"error": f"Operation '{op_id}' not found."}, status_code=404)
    for k in ("edited_start_seconds", "edited_end_seconds", "zoom_factor", "zoom_from", "zoom_to", "anchor_x", "anchor_y", "easing", "position", "enabled", "opacity"):
        if k in body:
            target[k] = body[k]
    vp_path.write_text(json.dumps(vp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return JSONResponse({"status": "updated_local", "ai_tokens_used": 0, "operation": target})


async def api_execute_visual_plan(request: Request) -> JSONResponse:
    """Canonical config-driven visual render job using persisted project.json.publishing."""
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    pdir = _project_dir(pid)
    cfg = load_project_config(pdir)
    pub = cfg.get("publishing") or {}
    if not pub.get("configured"):
        return JSONResponse({"error": "Project setup incomplete. Configure publishing & composition first."}, status_code=400)

    tl_dir = pdir / "timeline"
    src_inv = _read_json(tl_dir / "source_inventory.json")
    hist = _read_json(tl_dir / "timeline_history.json")
    ed_tl = _read_json(tl_dir / "edited_timeline.json") or _read_json(tl_dir / "edited_timeline_draft.json")
    if not src_inv or not ed_tl:
        return JSONResponse({"error": "No source media or edited timeline found."}, status_code=404)

    cur_rev = _revision_summary(hist)
    rev_id = cur_rev["revision_id"] if cur_rev else "baseline"
    src_path = (REPO_ROOT / src_inv["sources"][0]["source_file_path"]).resolve()
    out_w, out_h = preview_dims_for_aspect(pub["aspect_ratio"], short_side=480)
    target_fps = int(pub["fps"]) if isinstance(pub.get("fps"), int) else int(src_inv["sources"][0].get("fps", 30))
    cfg_hash = pub.get("config_hash", "default")
    comp_mode = str(pub.get("composition_mode", "preserve_original"))

    vp_dir = pdir / "visual_plan"
    raw_vp = _load_active_visual_plan(pdir, pid, rev_id)
    if not raw_vp.get("operations") and (vp_dir / "visual_plan.json").is_file():
        # Fall back to legacy visual_plan.json only if user has not applied any ops to active plan yet
        legacy_vp = _read_json(vp_dir / "visual_plan.json")
        if isinstance(legacy_vp, dict) and legacy_vp.get("operations"):
            raw_vp = legacy_vp
    # Keep only enabled ops
    exec_vp = dict(raw_vp)
    exec_vp["base_revision_id"] = rev_id
    exec_vp["default_anchor_x"] = float(pub.get("default_anchor_x", 0.5))
    exec_vp["default_anchor_y"] = float(pub.get("default_anchor_y", 0.38))
    enabled_ops = [o for o in raw_vp.get("operations", []) if o.get("enabled", True)]
    exec_vp["operations"] = enabled_ops
    included_ids = [str(o.get("proposal_id", "")) for o in enabled_ops if o.get("proposal_id")]

    out_mp4 = vp_dir / "previews" / f"v5b_{rev_id}_{cfg_hash[:8]}.mp4"

    raw_b = await request.body()
    body = json.loads(raw_b) if raw_b else {}
    force = bool(body.get("force_rerender", False))
    ops_sig = hashlib.sha256(json.dumps(enabled_ops, sort_keys=True).encode("utf-8")).hexdigest()[:8]
    dedup_key = None if force else f"exec_vis::{pid}::{rev_id}::{cfg_hash}::{ops_sig}"

    def _run_exec(cancel_ev, update_fn):
        update_fn(f"Checking existing preview ({out_w}x{out_h}, {len(enabled_ops)} effect(s))...", None, "checking")
        rep = render_incremental_preview(
            workspace_root=REPO_ROOT,
            source_mp4=src_path,
            edited_timeline=ed_tl,
            visual_plan=exec_vp,
            output_mp4=out_mp4,
            out_w=out_w,
            out_h=out_h,
            target_fps=target_fps,
            composition_mode=comp_mode,
            backend="cpu",
            use_remotion=True,
            force=force,
            progress_cb=update_fn,
        )
        sc_path = out_mp4.with_suffix(".json")
        if sc_path.is_file():
            sc = _read_json(sc_path) or {}
            sc["included_proposal_ids"] = included_ids
            sc["publishing_config_hash"] = cfg_hash
            sc["output_resolution"] = f"{out_w}x{out_h}"
            sc_path.write_text(json.dumps(sc, indent=2) + "\n", encoding="utf-8")
        return {
            "output_path": str(out_mp4),
            "revision_id": rev_id,
            "config_hash": cfg_hash,
            "included_proposal_ids": included_ids,
            "cache_hit": rep.get("cache_hit", False),
            "render_mode": rep.get("render_mode", "incremental"),
            "chunk_count": rep.get("chunk_count", 1),
            "reused_chunks": rep.get("reused_chunks", 0),
            "rendered_chunks": rep.get("rendered_chunks", 0),
            "render_time_s": rep.get("render_time_seconds", 0.0),
        }

    def _on_done(snap: dict[str, Any]) -> None:
        _log_mutation(pid, "render_preview", snap["state"], entity_id=snap["job_id"], revision_id=rev_id, detail=snap.get("message", ""))

    job = JOB_MANAGER.submit(pid, "execute_visual_plan", f"Render {pub['aspect_ratio']} {comp_mode} ({rev_id})", _run_exec, heavy=True, dedup_key=dedup_key, on_done=_on_done)
    if job.get("deduplicated"):
        return JSONResponse({"job": job, "deduplicated": True, "revision_id": rev_id, "config_hash": cfg_hash, "output_dims": [out_w, out_h]}, status_code=200)
    _log_mutation(pid, "render_queued", "queued", entity_id=job["job_id"], revision_id=rev_id, detail=f"{out_w}x{out_h} {comp_mode}")
    return JSONResponse({"job": job, "deduplicated": False, "revision_id": rev_id, "config_hash": cfg_hash, "output_dims": [out_w, out_h]}, status_code=202)


async def api_build_info(request: Request) -> JSONResponse:
    return JSONResponse(get_build_info())


async def api_index_html(request: Request) -> Response:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    html = html.replace('href="/styles.css"', f'href="/styles.css?v={ASSET_HASH}"')
    html = html.replace('src="/app.js"', f'src="/app.js?v={ASSET_HASH}"')
    return Response(content=html, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache, must-revalidate"})


async def api_favicon(request: Request) -> Response:
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="#16213E"/><circle cx="16" cy="16" r="8" fill="#5b8cff"/></svg>'
    return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})


async def api_activity(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    return JSONResponse({"entries": ACTIVITY_STORE.list_for_project(pid)})


def _apply_approved_timeline_ops(
    pid: str,
    only_ids: list[str] | None = None,
    expected_revision_id: str | None = None,
) -> dict[str, Any]:
    """Deterministically apply all approved, supported, unapplied timeline proposals."""
    import uuid

    req_id = f"app_{uuid.uuid4().hex[:8]}"
    pdir = _project_dir(pid)
    tl_dir = pdir / "timeline"
    src_inv = _read_json(tl_dir / "source_inventory.json")
    ed_tl = _read_json(tl_dir / "edited_timeline.json") or _read_json(tl_dir / "edited_timeline_draft.json")
    h_path = tl_dir / "timeline_history.json"
    hist = TimelineHistory(h_path)
    if not src_inv or not ed_tl:
        raise ValueError("Source inventory or edited timeline not initialized.")

    src_rev = _revision_summary(hist._data)
    src_rev_id = src_rev["revision_id"] if src_rev else "baseline"
    if expected_revision_id and expected_revision_id != src_rev_id:
        raise RuntimeError(f"Revision mismatch: expected '{expected_revision_id}', active is '{src_rev_id}'. Refresh before applying.")
    prev_dur = float(ed_tl["total_duration_seconds"])
    _, merged = _load_merged_proposals(pdir, pid)

    applied_op_ids = {str(o.get("operation_id", "")) for o in ed_tl.get("applied_operations", [])}
    prot_reasons = [str(pr.get("reason", "")) for pr in ed_tl.get("protected_intervals", [])]

    tp = TimelineProject(pid, output_orientation=ed_tl.get("output_orientation", "landscape"))
    for s in src_inv["sources"]:
        tp.add_source(s)
    tp.edited_segments = list(ed_tl["segments"])
    tp.protected_intervals = list(ed_tl.get("protected_intervals", []))
    tp.effect_anchors = list(ed_tl.get("effect_anchors", []))
    tp.applied_operations = list(ed_tl.get("applied_operations", []))

    applied_ids: list[str] = []
    skipped_ids: list[str] = []
    blocked_ids: list[dict[str, str]] = []
    waiting_for_assets: list[dict[str, Any]] = []
    default_sid = src_inv["sources"][0]["source_id"]

    # Sort cut removals descending by start_seconds so source coordinates stay valid
    only_set = set(only_ids) if only_ids else None
    approved_exec = [
        p for p in merged
        if p.get("approval_status") == "approved"
        and (only_set is None or p.get("proposal_id") in only_set)
    ]
    approved_exec.sort(key=lambda x: (0 if x.get("operation_type") in ("preserve_pause", "protect_interval") else 1, -float(x.get("start_seconds", 0.0))))

    # Timeline changes first
    timeline_changed = False
    for p in approved_exec:
        pid_op = p["proposal_id"]
        op_type = p["operation_type"]
        if op_type not in TIMELINE_OPS:
            continue
        if p.get("duplicate_kind") == "exact_duplicate":
            skipped_ids.append(pid_op)
            continue
        if pid_op in applied_op_ids or any(pid_op in r for r in prot_reasons):
            skipped_ids.append(pid_op)
            continue
        try:
            sid = str(p.get("source_clip_id") or default_sid)
            s0 = float(p["start_seconds"])
            s1 = float(p["end_seconds"])
            if op_type in ("preserve_pause", "protect_interval"):
                tp.add_protected_interval(sid, s0, s1, reason=f"{pid_op} protected interval")
                applied_ids.append(pid_op)
                timeline_changed = True
            elif op_type == "remove_video_audio":
                rec = tp.remove_source_range(sid, s0, s1, ripple=True, reason=str(p.get("creative_reason", pid_op))[:120])
                rec["operation_id"] = pid_op
                applied_ids.append(pid_op)
                timeline_changed = True
            elif op_type == "mute_audio":
                rec = tp.mute_source_range(sid, s0, s1, muted=True)
                rec["operation_id"] = pid_op
                applied_ids.append(pid_op)
                timeline_changed = True
        except Exception as exc:
            blocked_ids.append({"proposal_id": pid_op, "reason": str(exc)})

    resulting_rev_id = src_rev_id
    resulting_dur = prev_dur
    resulting_ed_tl = ed_tl
    if timeline_changed:
        new_state = tp.to_dicts()["edited_timeline"]
        rev = hist.commit(new_state, [i for i in applied_ids], reason=f"Applied approved proposals: {', '.join(applied_ids)}")
        (tl_dir / "edited_timeline.json").write_text(json.dumps(new_state, indent=2) + "\n", encoding="utf-8")
        resulting_rev_id = rev["revision_id"]
        resulting_dur = float(new_state["total_duration_seconds"])
        resulting_ed_tl = new_state

    # Visual operations (written to visual_plan_active.json with source->edited mapping!)
    bindings = _load_asset_bindings(pdir)
    active_vp = _load_active_visual_plan(pdir, pid, resulting_rev_id)
    existing_v_ids = {str(o.get("proposal_id", "")) for o in active_vp.get("operations", [])}
    visual_changed = False
    for p in approved_exec:
        pid_op = p["proposal_id"]
        op_type = p["operation_type"]
        spec = get_op_spec(op_type)
        if spec.get("handler") == "transcript_metadata":
            m = map_source_interval_to_edited(float(p.get("start_seconds", 0.0)), float(p.get("end_seconds", 0.0)), resulting_ed_tl)
            if m["status"] == "already_removed" or p.get("duplicate_kind") == "exact_duplicate":
                skipped_ids.append(pid_op)
            continue
        if op_type not in VISUAL_OPS:
            continue
        if p.get("duplicate_kind") == "exact_duplicate" or pid_op in existing_v_ids:
            skipped_ids.append(pid_op)
            continue
        binding = bindings.get(pid_op) or {}
        vop, reason = adapt_proposal_to_visual_op(
            p,
            resulting_ed_tl,
            bound_asset_path=binding.get("local_path"),
            bound_asset_kind=binding.get("media_kind"),
        )
        if vop is None:
            if reason == "missing_asset":
                is_opt = bool((p.get("parameters") or {}).get("optional", True))
                waiting_for_assets.append({
                    "proposal_id": pid_op,
                    "operation_type": op_type,
                    "optional": is_opt,
                    "reason": "Waiting for a permitted image or video asset.",
                })
            elif reason == "already_removed":
                skipped_ids.append(pid_op)
            else:
                blocked_ids.append({"proposal_id": pid_op, "reason": str(reason)})
            continue
        active_vp["operations"].append(vop)
        existing_v_ids.add(pid_op)
        applied_ids.append(pid_op)
        visual_changed = True

    if visual_changed:
        active_vp["base_revision_id"] = resulting_rev_id
        ap_path = _active_visual_plan_path(pdir)
        ap_path.parent.mkdir(parents=True, exist_ok=True)
        ap_path.write_text(json.dumps(active_vp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if applied_ids:
        am = ApprovalManager(tl_dir / "approvals.json")
        for ap_id in applied_ids:
            try:
                am.mark_executed(pid, ap_id, result_ref=resulting_rev_id)
            except KeyError:
                pass
        _log_mutation(pid, "apply_approved", "applied", entity_id=req_id, revision_id=resulting_rev_id, detail=f"{len(applied_ids)} ops ({prev_dur:.2f}s -> {resulting_dur:.2f}s, visual={visual_changed})")
    else:
        _log_mutation(pid, "apply_approved", "noop", entity_id=req_id, revision_id=src_rev_id, detail=f"skipped={len(skipped_ids)} blocked={len(blocked_ids)}")

    wait_n = len(waiting_for_assets)
    msg = (
        f"Applied {len(applied_ids)} edit(s)." if applied_ids else "All supported edits are already applied."
    ) + (f" {wait_n} supporting visual(s) are still waiting for assets." if wait_n else "")

    return {
        "request_id": req_id,
        "applied_ids": applied_ids,
        "skipped_ids": skipped_ids,
        "blocked_ids": blocked_ids,
        "waiting_for_assets": waiting_for_assets,
        "message": msg,
        "source_revision_id": src_rev_id,
        "resulting_revision_id": resulting_rev_id,
        "previous_duration_seconds": round(prev_dur, 4),
        "resulting_duration_seconds": round(resulting_dur, 4),
        "preview_status": "needs_render" if applied_ids else "unchanged",
    }


async def api_apply_approved(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    raw_b = await request.body()
    body = json.loads(raw_b) if raw_b else {}
    only_ids = body.get("proposal_ids") if isinstance(body.get("proposal_ids"), list) else None
    exp_rev = str(body.get("expected_revision_id", "")).strip() or None
    try:
        receipt = _apply_approved_timeline_ops(pid, only_ids=only_ids, expected_revision_id=exp_rev)
        return JSONResponse(receipt)
    except RuntimeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


async def api_apply_and_render(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    raw_b = await request.body()
    body = json.loads(raw_b) if raw_b else {}
    exp_rev = str(body.get("expected_revision_id", "")).strip() or None
    try:
        receipt = _apply_approved_timeline_ops(pid, expected_revision_id=exp_rev)
    except RuntimeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    # ONLY genuine execution errors/conflicts block preview rendering — NEVER optional missing assets!
    if receipt["blocked_ids"] and not receipt["applied_ids"]:
        return JSONResponse(
            {"error": "Refusing to render stale revision because approved operations failed or conflicted.", "receipt": receipt},
            status_code=409,
        )
    render_resp = await api_execute_visual_plan(request)
    render_data = json.loads(render_resp.body.decode("utf-8"))
    return JSONResponse({"receipt": receipt, **render_data}, status_code=render_resp.status_code)


async def api_references_list(request: Request) -> JSONResponse:
    return JSONResponse(ensure_style_library(REPO_ROOT))


async def api_references_prompt(request: Request) -> JSONResponse:
    body = await request.json()
    return JSONResponse(
        build_reference_analysis_prompt(
            reference_name=str(body.get("reference_name", "Custom Creator")),
            genre=str(body.get("genre", "narrative")),
            reference_url=body.get("reference_url") or None,
            notes=str(body.get("notes", "")),
        )
    )


async def api_references_import(request: Request) -> JSONResponse:
    body = await request.json()
    res = validate_and_import_reference_profile(
        REPO_ROOT,
        raw_text=str(body.get("response_text", "")),
        profile_key=str(body.get("profile_key", "custom_ref")).strip(),
        reference_url=body.get("reference_url") or None,
    )
    return JSONResponse(res, status_code=200 if res["valid"] else 400)


async def api_face_safe_check(request: Request) -> JSONResponse:
    body = await request.json()
    return JSONResponse(check_face_safe_position(str(body.get("requested_position", "center")), body.get("face_box_norm")))


async def api_operation_registry(request: Request) -> JSONResponse:
    return JSONResponse({"operations": OPERATION_REGISTRY, "status_labels": STATUS_LABELS})


async def api_assets_search(request: Request) -> JSONResponse:
    body = await request.json()
    query = str(body.get("query", "")).strip()
    classification = str(body.get("classification", "illustrative"))
    media_type = str(body.get("media_type", "videos"))
    if not query:
        return JSONResponse({"error": "Search query cannot be empty."}, status_code=400)
    results = []
    if classification == "factual":
        results.append(search_wikimedia_commons(REPO_ROOT, query, limit=5))
    else:
        results.append(search_pixabay(REPO_ROOT, query, media_type=media_type, limit=5))
        results.append(search_pexels(REPO_ROOT, query, media_type=media_type, limit=5))
        results.append(search_wikimedia_commons(REPO_ROOT, query, limit=4))
    return JSONResponse({
        "query": query,
        "providers": load_provider_config(REPO_ROOT),
        "results": results,
        "guidance": build_search_guidance(query, classification=classification),
    })


async def api_providers_list(request: Request) -> JSONResponse:
    return JSONResponse({"providers": get_provider_status(REPO_ROOT)})


async def api_provider_save_key(request: Request) -> JSONResponse:
    prov = request.path_params["provider"]
    body = await request.json()
    try:
        status = save_provider_key(REPO_ROOT, prov, str(body.get("api_key", "")))
        return JSONResponse({"ok": True, "provider": prov, "status": status, "providers": get_provider_status(REPO_ROOT)})
    except Exception as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


async def api_provider_test(request: Request) -> JSONResponse:
    prov = request.path_params["provider"]
    res = test_provider_connection(REPO_ROOT, prov)
    return JSONResponse(res, status_code=200 if res.get("ok") else 400)


async def api_assets_import_url(request: Request) -> JSONResponse:
    body = await request.json()
    url = str(body.get("url", "")).strip()
    res = import_asset_from_url(
        REPO_ROOT,
        url,
        asset_type=str(body.get("asset_type", "stock_video")),
        classification=str(body.get("classification", "illustrative")),
        description=str(body.get("description", "")),
        project_id=body.get("project_id") or None,
    )
    if res.get("ok"):
        _log_mutation(str(body.get("project_id") or "global"), "asset_import_url", "ok", entity_id=res["asset"]["asset_id"], detail=url[:80])
        return JSONResponse(res, status_code=201)
    return JSONResponse(res, status_code=400)


async def api_assets_upload(request: Request) -> JSONResponse:
    body = await request.json()
    res = import_uploaded_file_base64(
        REPO_ROOT,
        filename=str(body.get("filename", "upload.bin")),
        content_b64=str(body.get("content_base64", "")),
        asset_type=str(body.get("asset_type", "stock_video")),
        classification=str(body.get("classification", "illustrative")),
        description=str(body.get("description", "")),
        project_id=body.get("project_id") or None,
    )
    if res.get("ok"):
        _log_mutation(str(body.get("project_id") or "global"), "asset_upload", "ok", entity_id=res["asset"]["asset_id"], detail=str(body.get("filename", "")))
        return JSONResponse(res, status_code=201)
    return JSONResponse(res, status_code=400)


async def api_bind_asset(request: Request) -> JSONResponse:
    pid = request.path_params["project_id"]
    if not _validate_project_id(pid):
        return JSONResponse({"error": "Invalid project_id."}, status_code=400)
    body = await request.json()
    prop_id = str(body.get("proposal_id", "")).strip()
    asset_id = str(body.get("asset_id", "")).strip()
    if not prop_id or not asset_id:
        return JSONResponse({"error": "proposal_id and asset_id are required."}, status_code=400)
    reg = AssetRegistry(REPO_ROOT)
    ast = reg.get_asset(asset_id)
    if not ast or not ast.get("local_path"):
        return JSONResponse({"error": f"Asset '{asset_id}' not found or missing local file."}, status_code=404)
    pdir = _project_dir(pid)
    bindings = _load_asset_bindings(pdir)
    bindings[prop_id] = {
        "asset_id": asset_id,
        "local_path": ast["local_path"],
        "media_kind": ast.get("media_kind", "image"),
        "source_provider": ast.get("source_provider", "local"),
        "permission_status": ast.get("permission_status", "verification_required"),
    }
    _save_asset_bindings(pdir, bindings)
    _log_mutation(pid, "asset_bound", "ok", entity_id=prop_id, detail=f"asset={asset_id}")
    return JSONResponse({"status": "bound", "proposal_id": prop_id, "binding": bindings[prop_id]})


async def api_cleanup_plan(request: Request) -> JSONResponse:
    raw_body = await request.body()
    body = json.loads(raw_body) if raw_body else {}
    return JSONResponse(STORAGE_SVC.build_cleanup_dry_run(body.get("project_id")))


routes = [
    *AGENT_ROUTES,
    Route("/", api_index_html, methods=["GET"]),
    Route("/favicon.ico", api_favicon, methods=["GET"]),
    Route("/api/build", api_build_info, methods=["GET"]),
    Route("/api/health", api_health),
    Route("/api/projects/{project_id}/activity", api_activity, methods=["GET"]),
    Route("/api/projects/{project_id}/apply-approved", api_apply_approved, methods=["POST"]),
    Route("/api/projects/{project_id}/apply-and-render", api_apply_and_render, methods=["POST"]),
    Route("/api/quota", api_quota),
    Route("/api/projects", api_list_projects, methods=["GET"]),
    Route("/api/projects", api_create_project, methods=["POST"]),
    Route("/api/projects/{project_id}", api_get_project),
    Route("/api/projects/{project_id}/import-media", api_import_media, methods=["POST"]),
    Route("/api/projects/{project_id}/media/preview/{cache_key}", api_media_preview_key),
    Route("/api/projects/{project_id}/media/{kind}", api_media),
    Route("/api/projects/{project_id}/proposals/group-decision", api_group_decision, methods=["POST"]),
    Route("/api/projects/{project_id}/proposals/{proposal_id}/decision", api_proposal_decision, methods=["POST"]),
    Route("/api/projects/{project_id}/timeline/manual", api_manual_timeline_op, methods=["POST"]),
    Route("/api/projects/{project_id}/prompt", api_smart_prompt, methods=["POST"]),
    Route("/api/projects/{project_id}/prompt-history", api_prompt_history),
    Route("/api/projects/{project_id}/gemini", api_gemini_state),
    Route("/api/projects/{project_id}/gemini/{batch_id}/import", api_gemini_import, methods=["POST"]),
    Route("/api/projects/{project_id}/preview", api_trigger_preview, methods=["POST"]),
    Route("/api/jobs", api_jobs),
    Route("/api/jobs/{job_id}/cancel", api_cancel_job, methods=["POST"]),
    Route("/api/storage", api_storage),
    Route("/api/storage/settings", api_storage_settings, methods=["POST"]),
    Route("/api/providers", api_providers_list, methods=["GET"]),
    Route("/api/providers/{provider}/key", api_provider_save_key, methods=["POST"]),
    Route("/api/providers/{provider}/test", api_provider_test, methods=["POST"]),
    Route("/api/operation-registry", api_operation_registry, methods=["GET"]),
    Route("/api/assets", api_assets_list, methods=["GET"]),
    Route("/api/assets/import", api_assets_import, methods=["POST"]),
    Route("/api/assets/search", api_assets_search, methods=["POST"]),
    Route("/api/assets/import-url", api_assets_import_url, methods=["POST"]),
    Route("/api/assets/upload", api_assets_upload, methods=["POST"]),
    Route("/api/projects/{project_id}/assets/bind", api_bind_asset, methods=["POST"]),
    Route("/api/trends", api_trends, methods=["GET"]),
    Route("/api/projects/{project_id}/visual-plan", api_visual_plan, methods=["GET"]),
    Route("/api/projects/{project_id}/media/historical/{filename}", api_media_historical, methods=["GET"]),
    Route("/api/projects/{project_id}/media/visual/{variant}", api_media_visual, methods=["GET"]),
    Route("/api/projects/{project_id}/publishing", api_publishing_get, methods=["GET"]),
    Route("/api/projects/{project_id}/publishing", api_publishing_set, methods=["POST"]),
    Route("/api/projects/{project_id}/revisions", api_revisions_list, methods=["GET"]),
    Route("/api/projects/{project_id}/timeline/select-revision", api_select_revision, methods=["POST"]),
    Route("/api/projects/{project_id}/generate-ai-plan", api_generate_ai_plan, methods=["POST"]),
    Route("/api/projects/{project_id}/visual-ops/{op_id}", api_update_visual_op, methods=["POST"]),
    Route("/api/projects/{project_id}/execute-visual-plan", api_execute_visual_plan, methods=["POST"]),
    Route("/api/references", api_references_list, methods=["GET"]),
    Route("/api/references/prompt", api_references_prompt, methods=["POST"]),
    Route("/api/references/import", api_references_import, methods=["POST"]),
    Route("/api/visual/face-safe-check", api_face_safe_check, methods=["POST"]),
    Route("/api/storage/cleanup-plan", api_cleanup_plan, methods=["POST"]),
    Mount("/", app=StaticFiles(directory=str(STATIC_DIR), html=True), name="static"),
]

app = Starlette(
    debug=False,
    routes=routes,
    middleware=[Middleware(LocalSecurityMiddleware)],
)
