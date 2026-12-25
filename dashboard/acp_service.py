"""Live Antigravity ACP integration service for Tharun AI Studio Dashboard (Phase 4.11).

Reuses existing hardened modules from `scripts/agent_integration/`:
- ACPClient (stdio JSON-RPC 2.0, restricted permission handler, never skips permissions)
- build_project_context_bundle / is_session_context_compatible
- route_task (dynamic model selection)
- QuotaGate (agy usage --json parsing, idempotency, exhaustion blocking)
- ProjectSessionStore (per-project session isolation, zero secrets)
- validate_proposals_payload (strict schema/bounds/protected-interval validation)
- ApprovalManager (registers validated proposals strictly as 'pending')

Never executes editing operations or modifies raw/ media automatically.
"""

from __future__ import annotations

import os
import json
import re
import shutil
import subprocess
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

from agent_integration.acp_client import (
    ACPAuthRequiredError,
    ACPClient,
    ACPError,
    ACPQuotaExhaustedError,
    ACPSessionError,
    ACPTimeoutError,
)
from agent_integration.approval_manager import ApprovalManager
from agent_integration.context_bundle import (
    build_project_context_bundle,
    is_session_context_compatible,
)
from agent_integration.model_router import route_task
from agent_integration.proposal_validator import ALLOWED_OPERATIONS, validate_proposals_payload
from agent_integration.quota_manager import QuotaGate
from agent_integration.session_store import ProjectSessionStore


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def find_agy_executable() -> str | None:
    """Resolve `agy` executable portably without hardcoded machine usernames.

    Precedence:
    1. `THARUN_STUDIO_AGY_EXE` environment variable (if set and exists)
    2. `config/local_tools.json` key `"agy_exe"` (if configured and exists)
    3. System `PATH` lookup via `shutil.which("agy")`
    4. User-relative default install location (`~/AppData/Local/agy/bin/agy.exe` or `~/.local/bin/agy`)
    """
    env_override = os.environ.get("THARUN_STUDIO_AGY_EXE", "").strip()
    if env_override and Path(env_override).is_file():
        return str(Path(env_override))

    cfg_path = REPO_ROOT / "config" / "local_tools.json"
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg_exe = str(cfg.get("agy_exe", "")).strip()
            if cfg_exe and Path(cfg_exe).is_file():
                return str(Path(cfg_exe))
        except Exception:
            pass

    which = shutil.which("agy")
    if which:
        return which

    for candidate in (
        Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe",
        Path.home() / ".local" / "bin" / "agy",
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def fetch_live_quota(agy_exe: str | None = None, timeout_s: float = 10.0) -> dict[str, Any]:
    """Query `agy usage --json` safely; returns error dict if unavailable."""
    exe = agy_exe or find_agy_executable()
    if not exe:
        return {"available": False, "error": "agy executable not found"}
    try:
        proc = subprocess.run(
            [exe, "usage", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
        if proc.returncode != 0:
            return {"available": False, "error": (proc.stderr or proc.stdout).strip()[:240]}
        data = json.loads(proc.stdout)
        return {"available": True, "raw": data}
    except Exception as exc:
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}


def _extract_json_object(text: str) -> str:
    """Extract the first JSON object from plain or Markdown-fenced model text."""
    s = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", s, re.IGNORECASE)
    if fence:
        return fence.group(1).strip()
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end > start:
        return s[start : end + 1]
    return s


def _load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


class ACPPromptService:
    """Coordinates live (or mock) Antigravity ACP prompt jobs for dashboard projects."""

    def __init__(self, workspace_root: Path) -> None:
        self.workspace_root = workspace_root.resolve()
        self.session_store = ProjectSessionStore(self.workspace_root / "cache" / "acp_sessions.json")
        self.quota_gate = QuotaGate(self.workspace_root / "cache" / "acp_quota_state.json")
        self._lock = threading.Lock()
        self._in_flight_keys: set[str] = set()

    def get_prompt_history(self, project_id: str) -> list[dict[str, Any]]:
        path = self.workspace_root / "projects" / project_id / "creative_plan" / "prompt_history.json"
        data = _load_json(path, {"entries": []})
        return list(data.get("entries", []))

    def get_acp_proposals(self, project_id: str) -> list[dict[str, Any]]:
        path = self.workspace_root / "projects" / project_id / "creative_plan" / "acp_proposals.json"
        data = _load_json(path, {"proposals": []})
        return list(data.get("proposals", []))

    def append_prompt_entry(self, project_id: str, entry: dict[str, Any]) -> None:
        path = self.workspace_root / "projects" / project_id / "creative_plan" / "prompt_history.json"
        with self._lock:
            data = _load_json(path, {"schema_version": "1.0.0", "project_id": project_id, "entries": []})
            data["entries"].append(entry)
            data["entries"] = data["entries"][-100:]
            _save_json_atomic(path, data)

    def _build_known_clips(self, project_id: str) -> dict[str, dict[str, Any]]:
        tl_dir = self.workspace_root / "projects" / project_id / "timeline"
        inv = _load_json(tl_dir / "source_inventory.json", None)
        ed = _load_json(tl_dir / "edited_timeline.json", None) or _load_json(tl_dir / "edited_timeline_draft.json", None)
        prot_by_clip: dict[str, list[dict[str, float]]] = {}
        if ed:
            for pi in ed.get("protected_intervals", []) or []:
                sid = pi.get("source_id")
                if sid:
                    prot_by_clip.setdefault(sid, []).append(
                        {
                            "start_seconds": float(pi.get("source_start_seconds", pi.get("start_seconds", 0.0))),
                            "end_seconds": float(pi.get("source_end_seconds", pi.get("end_seconds", 0.0))),
                        }
                    )
        known: dict[str, dict[str, Any]] = {}
        if inv and inv.get("sources"):
            for s in inv["sources"]:
                sid = s["source_id"]
                known[sid] = {
                    "duration_seconds": float(s["duration_seconds"]),
                    "protected_intervals": prot_by_clip.get(sid, []),
                }
        return known

    def run_acp_prompt_job(
        self,
        project_id: str,
        prompt_text: str,
        selected_context: dict[str, Any] | None,
        cancel_ev: threading.Event,
        update_fn: Callable[[str, float | None], None],
        *,
        mock_mode: bool = False,
        agy_exe: str | None = None,
        timeout_s: float = 90.0,
    ) -> dict[str, Any]:
        """Execute a single validated ACP creative request and persist pending proposals."""
        req_id = f"acp_{uuid.uuid4().hex[:10]}"
        dedup_key = f"{project_id}::{prompt_text.strip().lower()}"
        with self._lock:
            if dedup_key in self._in_flight_keys:
                raise RuntimeError("An identical ACP prompt is already running for this project.")
            self._in_flight_keys.add(dedup_key)

        try:
            pdir = self.workspace_root / "projects" / project_id
            meta = _load_json(pdir / "project.json", {"project_id": project_id, "genre": "narrative"})
            genre = str(meta.get("genre", "narrative"))
            known_clips = self._build_known_clips(project_id)
            if not known_clips:
                raise RuntimeError("No source clips registered in project timeline/source_inventory.json.")

            # Quota check (skip live CLI call in mock mode)
            quota_before = None
            if not mock_mode:
                update_fn("Checking Antigravity quota...", None)
                q_res = fetch_live_quota(agy_exe)
                if q_res.get("available"):
                    self.quota_gate.update_from_usage(q_res["raw"])
                    quota_before = self.quota_gate.snapshot

            allowed, q_reason = self.quota_gate.can_submit_ai_request(req_id, essential=False)
            if not allowed and not mock_mode:
                raise ACPQuotaExhaustedError(f"AI request blocked by quota gate: {q_reason}")

            route = route_task(
                task_type="creative_proposal",
                complexity="medium",
                quota_state=self.quota_gate.snapshot.get("quota_state", "UNKNOWN"),
            )

            bundle = build_project_context_bundle(project_id=project_id, genre=genre)
            primary_clip_id = next(iter(known_clips.keys()))
            clip_info = known_clips[primary_clip_id]

            # Resolve ACP executable
            if mock_mode:
                mock_script = str(Path(__file__).resolve().parent.parent / "scripts" / "agent_integration" / "mock_acp_server.py")
                cmd = [sys.executable, mock_script]
            else:
                exe = agy_exe or find_agy_executable()
                if not exe:
                    raise ACPError("Antigravity CLI (`agy`) not found. Verify installation.")
                cmd = [exe, "acp", "--stdio", "--sandbox", "--include-default-customizations=false"]

            chunks: list[str] = []
            seen_update_types: list[str] = []

            def _on_update(params: dict[str, Any]) -> None:
                upd = params.get("update", {}) if isinstance(params.get("update"), dict) else params
                utype = str(upd.get("sessionUpdate") or upd.get("type") or "unknown")
                if len(seen_update_types) < 20 and utype not in seen_update_types:
                    seen_update_types.append(utype)
                if utype != "agent_message_chunk":
                    return
                content = upd.get("content")
                if isinstance(content, str) and content:
                    chunks.append(content)
                elif isinstance(content, dict) and content.get("type") == "text":
                    txt = content.get("text", "")
                    if txt:
                        chunks.append(txt)
                elif isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and part.get("type") == "text":
                            txt = part.get("text", "")
                            if txt:
                                chunks.append(txt)
                        elif isinstance(part, str) and part:
                            chunks.append(part)
                elif isinstance(upd.get("text"), str) and upd.get("text"):
                    chunks.append(upd["text"])

            update_fn("Starting Antigravity ACP session...", None)
            client = ACPClient(
                command=cmd,
                cwd=str(self.workspace_root),
                request_timeout_s=timeout_s,
                on_update=_on_update,
            )
            session_id = None
            reused_session = False
            try:
                client.start()
                client.initialize(client_name="tharun-ai-studio-dashboard", client_version="4.11.1")

                # Session reuse with context compatibility check
                proj_sess = self.session_store.get_project(project_id)
                stored_sid = proj_sess.get("session_id")
                compat, _ = is_session_context_compatible(
                    proj_sess.get("context_hash"),
                    proj_sess.get("bundle_version"),
                    bundle,
                )
                if stored_sid and compat and client.server_capabilities.get("loadSession", False):
                    try:
                        client.load_session(stored_sid, cwd=str(self.workspace_root))
                        session_id = stored_sid
                        reused_session = True
                    except ACPSessionError:
                        session_id = None

                if not session_id:
                    session_id = client.new_session(cwd=str(self.workspace_root))
                    proj_sess = self.session_store.get_project(project_id)
                    proj_sess["context_hash"] = bundle["context_hash"]
                    proj_sess["bundle_version"] = bundle["bundle_version"]
                    self.session_store.bind_session(project_id, session_id, genre=genre)

                if cancel_ev.is_set():
                    client.cancel(session_id)
                    return {"cancelled": True, "session_id": session_id}

                ctx_note = json.dumps(selected_context or {}, ensure_ascii=False)
                allowed_ops = ", ".join(sorted(ALLOWED_OPERATIONS))
                structured_prompt = (
                    f"{bundle['system_prompt_text']}\n\n"
                    f"AVAILABLE CLIP:\n"
                    f"- project_id: {project_id}\n"
                    f"- source_clip_id: {primary_clip_id}\n"
                    f"- duration_seconds: {clip_info['duration_seconds']}\n"
                    f"- protected_intervals: {json.dumps(clip_info['protected_intervals'])}\n"
                    f"- selected_context: {ctx_note}\n\n"
                    f"USER REQUEST:\n{prompt_text}\n\n"
                    "OUTPUT RULES (STRICT):\n"
                    "Do NOT call any tools or read any files. Respond IMMEDIATELY with ONLY a single valid JSON object (no prose outside JSON) matching:\n"
                    '{"proposals":[{"proposal_id":"prop_acp_001","project_id":"' + project_id + '",'
                    '"source_clip_id":"' + primary_clip_id + '",'
                    '"start_seconds":0.0,"end_seconds":3.0,'
                    '"operation_type":"<one of allowed>",'
                    '"parameters":{},'
                    '"creative_reason":"concise reason",'
                    '"approval_status":"pending"}]}\n'
                    f"Allowed operation_type values: {allowed_ops}.\n"
                    "Do NOT execute any edits. Always set approval_status to \"pending\"."
                )

                # Start cancel watcher thread
                stop_watch = threading.Event()

                def _watch_cancel() -> None:
                    while not stop_watch.is_set():
                        if cancel_ev.wait(0.25):
                            try:
                                client.cancel(session_id)
                            except Exception:
                                pass
                            return

                watcher = threading.Thread(target=_watch_cancel, daemon=True)
                watcher.start()
                try:
                    chunks.clear()
                    update_fn(f"Waiting for ACP response ({route.model_id or 'default'})...", None)
                    prompt_res = client.prompt(
                        session_id,
                        [{"type": "text", "text": structured_prompt}],
                        timeout_s=timeout_s,
                    )
                finally:
                    stop_watch.set()

                if cancel_ev.is_set():
                    return {"cancelled": True, "session_id": session_id}

                raw_reply = "".join(chunks).strip()
                if not raw_reply and isinstance(prompt_res, dict):
                    raw_reply = json.dumps(prompt_res)

                update_fn("Validating structured proposals...", None)
                json_candidate = _extract_json_object(raw_reply)
                val = validate_proposals_payload(json_candidate, expected_project_id=project_id, known_clips=known_clips)

                if not mock_mode:
                    self.quota_gate.record_submitted(req_id)

                quota_after = None
                if not mock_mode:
                    q_after = fetch_live_quota(agy_exe)
                    if q_after.get("available"):
                        self.quota_gate.update_from_usage(q_after["raw"])
                        quota_after = self.quota_gate.snapshot

                # Persist accepted proposals separately (never mutates committed timeline or creative_plan.json)
                accepted = val.get("accepted", [])
                saved_ids: list[str] = []
                if accepted:
                    acp_path = pdir / "creative_plan" / "acp_proposals.json"
                    acp_store = _load_json(acp_path, {"schema_version": "1.0.0", "project_id": project_id, "proposals": []})
                    existing_ids = {p.get("proposal_id") for p in acp_store["proposals"]}
                    am = ApprovalManager(pdir / "timeline" / "approvals.json")
                    for prop in accepted:
                        orig_id = prop["proposal_id"]
                        if orig_id in existing_ids:
                            orig_id = f"{orig_id}_{uuid.uuid4().hex[:4]}"
                            prop["proposal_id"] = orig_id
                        existing_ids.add(orig_id)
                        prop["category"] = prop.get("category") or "acp_live"
                        prop["origin"] = "mock_acp" if mock_mode else "live_acp"
                        prop["session_id"] = session_id
                        prop["created_at"] = _utc_now()
                        prop["proposal_version"] = 1
                        prop["approval_status"] = "pending"
                        acp_store["proposals"].append(prop)
                        am.register_proposal(dict(prop, project_id=project_id), version=1)
                        saved_ids.append(orig_id)
                    _save_json_atomic(acp_path, acp_store)

                entry = {
                    "request_id": req_id,
                    "created_at": _utc_now(),
                    "prompt": prompt_text,
                    "routed_to": "mock_acp" if mock_mode else "live_acp",
                    "model_selected": route.model_id,
                    "session_id": session_id,
                    "reused_session": reused_session,
                    "valid": val["valid"],
                    "accepted_proposal_ids": saved_ids,
                    "validation_errors": val.get("errors", []),
                    "raw_reply_excerpt": raw_reply[:1500],
                    "seen_update_types": seen_update_types,
                    "quota_before_min_frac": quota_before.get("min_remaining_fraction") if quota_before else None,
                    "quota_after_min_frac": quota_after.get("min_remaining_fraction") if quota_after else None,
                }
                self.append_prompt_entry(project_id, entry)
                return entry
            except (ACPAuthRequiredError, ACPQuotaExhaustedError, ACPTimeoutError, ACPError) as exc:
                self.append_prompt_entry(
                    project_id,
                    {
                        "request_id": req_id,
                        "created_at": _utc_now(),
                        "prompt": prompt_text,
                        "routed_to": "mock_acp" if mock_mode else "live_acp",
                        "error": f"{type(exc).__name__}: {exc}",
                        "valid": False,
                        "accepted_proposal_ids": [],
                    },
                )
                raise
            finally:
                client.close()
        finally:
            with self._lock:
                self._in_flight_keys.discard(dedup_key)
