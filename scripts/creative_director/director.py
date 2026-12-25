"""AI Creative Editing Director orchestrator (Phase 4.9).

Reuses existing Phase 4.8A / 4.8A.4 modules:
- agent_integration.acp_client.ACPClient
- agent_integration.context_bundle.build_project_context_bundle
- agent_integration.model_router.route_task
- agent_integration.quota_manager.QuotaGate
- agent_integration.approval_manager.compute_proposal_hash

Supports ONE compact live ACP creative-planning call (attaching existing contact
sheet when available) OR deterministic offline mocked generation for tests.
Never executes edits, renders media, or downloads external assets.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from agent_integration.acp_client import ACPClient
from agent_integration.approval_manager import compute_proposal_hash
from agent_integration.context_bundle import build_project_context_bundle
from agent_integration.model_router import route_task
from agent_integration.quota_manager import QuotaGate

from . import PLAN_SCHEMA_VERSION
from .plan_validator import validate_creative_plan

DEFAULT_AGY_EXE = r"<USER_HOME>\AppData\Local\agy\bin\agy.exe"


def _extract_json(text: str) -> dict[str, Any]:
    s = text.strip()
    if "```json" in s:
        s = s.split("```json", 1)[1].split("```", 1)[0].strip()
    elif "```" in s:
        s = s.split("```", 1)[1].split("```", 1)[0].strip()
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(s[start : end + 1])
    return json.loads(s)


def build_compact_prompt(normalized_input: dict[str, Any], bundle: dict[str, Any]) -> str:
    """Build a token-efficient prompt containing only necessary structured evidence."""
    clips_compact = []
    for c in normalized_input["clips"]:
        clips_compact.append(
            {
                "source_clip_id": c["source_clip_id"],
                "duration_seconds": c["duration_seconds"],
                "resolution": c["resolution"],
                "orientation": c["orientation"],
                "sync_status": c["sync_status"],
                "audio_minus_video_start_seconds": c["audio_minus_video_start_seconds"],
                "protected_intervals": c["protected_intervals"],
                "manual_exclusions": c["manual_exclusions"],
                "scenes": [
                    {"scene_id": s["scene_id"], "start": s["start_seconds"], "end": s["end_seconds"]}
                    for s in c["scenes"]
                ],
                "transcript": [
                    {
                        "id": t["segment_id"],
                        "start": t["start_seconds"],
                        "end": t["end_seconds"],
                        "ta": t["source_text"],
                        "en": t["english_translation"],
                        "human_approved": t["human_approved"],
                        "effective_unresolved": t["effective_unresolved_review"],
                    }
                    for t in c["transcript_segments"]
                ],
            }
        )

    return (
        f"AUTHORITATIVE PROJECT RULES:\n{bundle['system_prompt_text']}\n\n"
        "TASK: You are the Phase 4.9 AI Creative Editing Director. Do NOT call tools, edit files, or execute cuts.\n"
        "Analyze the attached contact sheet (if provided) and the compact project evidence below.\n"
        "Ground every recommendation strictly in real evidence. Do NOT force unnecessary effects.\n"
        "All proposals MUST have approval_status='pending'. Never fabricate URLs.\n"
        "Allowed categories: hook, cut, visual_coverage, supporting_asset, meme, bgm, sfx, zoom_transition, color_correction, caption_preference, cross_clip_merge.\n"
        "Allowed operation_type: keep_opening, remove_video_audio, mute_audio, exclude_transcription, reorder_teaser, cover_visual_keep_narration, insert_supporting_asset, insert_meme, add_bgm, add_sfx, emphasis_zoom, reframe, transition, color_correction, caption_emphasis_hint, merge_clips, preserve_pause.\n\n"
        f"PROJECT EVIDENCE:\n{json.dumps({'project_id': normalized_input['project_id'], 'genre': normalized_input['genre'], 'editing_intensity': normalized_input['editing_intensity'], 'clips': clips_compact}, ensure_ascii=False)}\n\n"
        "Return ONLY valid JSON matching:\n"
        '{"overall_strategy":"...","story_map":[{"section_id":"sec_01","source_clip_ids":["..."],"start_seconds":0.0,"end_seconds":2.4,"purpose":"...","summary":"...","importance":"high|medium|low","uncertainty":"..."}],'
        '"proposals":[{"proposal_id":"prop_001","category":"cut","operation_type":"remove_video_audio","source_clip_id":"...","start_seconds":0.0,"end_seconds":2.5,"timing_precision":"estimated_vad_region","related_section_id":"sec_01","transcript_refs":["seg_0001"],"creative_reason":"...","evidence":"...","priority":"high|medium|low","dependencies":[],"asset_request_ids":[],"parameters":{},"approval_status":"pending"}],'
        '"asset_requirements":[{"asset_request_id":"asset_001","proposal_id":"prop_003","source_clip_id":"...","start_seconds":0.0,"end_seconds":4.0,"asset_category":"stock_video","visual_description":"...","story_purpose":"...","placement_mode":"fullscreen|overlay|pip","orientation":"landscape|portrait","priority":"optional|essential","search_keywords":["..."],"suggested_sources":"Pexels / Pixabay (verify license)","required_rights":"free_licensed_commercial_ok","fallback":"keep_original_speaker_footage"}]}'
    )


def build_offline_mock_plan(normalized_input: dict[str, Any]) -> dict[str, Any]:
    """Deterministic offline plan for unit/edge-case tests (zero live AI quota)."""
    first_clip = normalized_input["clips"][0]
    cid = first_clip["source_clip_id"]
    dur = float(first_clip["duration_seconds"])
    return {
        "schema_version": PLAN_SCHEMA_VERSION,
        "project_id": normalized_input["project_id"],
        "plan_id": f"plan_{normalized_input['project_id']}_v1",
        "plan_version": 1,
        "genre": normalized_input["genre"],
        "editing_intensity": normalized_input["editing_intensity"],
        "output_orientation": normalized_input["output_orientation"],
        "overall_strategy": "Offline mocked creative plan for deterministic validation.",
        "story_map": [
            {
                "section_id": "sec_01",
                "source_clip_ids": [cid],
                "start_seconds": 0.0,
                "end_seconds": min(dur, 3.0),
                "purpose": "opening",
                "summary": "Opening setup.",
                "importance": "high",
                "uncertainty": "mocked",
            }
        ],
        "proposals": [
            {
                "proposal_id": "prop_001",
                "proposal_version": 1,
                "category": "bgm",
                "operation_type": "add_bgm",
                "source_clip_id": cid,
                "start_seconds": 0.0,
                "end_seconds": min(dur, 10.0),
                "timing_precision": "estimated_creative_range",
                "related_section_id": "sec_01",
                "creative_reason": "Subtle background mood under narration.",
                "evidence": "mocked",
                "priority": "medium",
                "dependencies": [],
                "asset_request_ids": ["asset_001"],
                "parameters": {"mood": "subtle_emotional", "duck_under_speech": True},
                "approval_status": "pending",
            }
        ],
        "asset_requirements": [
            {
                "asset_request_id": "asset_001",
                "proposal_id": "prop_001",
                "source_clip_id": cid,
                "start_seconds": 0.0,
                "end_seconds": min(dur, 10.0),
                "asset_category": "bgm_track",
                "visual_description": "Subtle warm ambient instrumental track.",
                "story_purpose": "Support emotional continuity.",
                "placement_mode": "audio_bed",
                "orientation": "n/a",
                "priority": "optional",
                "search_keywords": ["subtle emotional piano ambient", "no copyright storytelling bgm"],
                "suggested_sources": "YouTube Audio Library / Pixabay Music (verify license)",
                "required_rights": "free_licensed_commercial_ok",
                "fallback": "no_bgm_keep_clean_narration",
            }
        ],
        "revision_history": [],
    }


def generate_creative_plan(
    normalized_input: dict[str, Any],
    mode: str = "live",
    agy_exe: str = DEFAULT_AGY_EXE,
    workspace_root: Path | None = None,
    quota_gate: QuotaGate | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Generate and validate a creative plan (live ACP or offline mocked)."""
    root = (workspace_root or Path(__file__).resolve().parent.parent.parent).resolve()
    bundle = build_project_context_bundle(
        project_id=normalized_input["project_id"],
        genre=normalized_input["genre"],
        preferences=normalized_input.get("effective_preferences"),
        custom_rules=normalized_input.get("user_instructions"),
    )
    q_state = quota_gate.snapshot.get("quota_state", "UNKNOWN") if quota_gate else "UNKNOWN"
    route = route_task("creative_plan_generation", "medium", q_state)

    if mode == "mock":
        plan = build_offline_mock_plan(normalized_input)
        usage_info = {
            "mode": "mock",
            "route": route.__dict__,
            "context_bundle_hash": bundle["context_hash"],
            "attached_images": [],
            "live_calls": 0,
            "exact_tokens_available": False,
        }
    else:
        if quota_gate is not None:
            ok, reason = quota_gate.can_submit_ai_request(f"plan::{normalized_input['project_id']}::{bundle['context_hash'][:8]}", essential=True)
            if not ok:
                raise RuntimeError(f"Quota gate blocked live planning: {reason}")

        prompt_text = build_compact_prompt(normalized_input, bundle)
        blocks: list[dict[str, Any]] = []
        attached_images: list[str] = []

        # Attach first contact sheet from primary clip if available (selective multimodal context)
        for clip in normalized_input["clips"]:
            sheets = clip.get("contact_sheets", [])
            if sheets and Path(sheets[0]).is_file():
                b64 = base64.b64encode(Path(sheets[0]).read_bytes()).decode("ascii")
                blocks.append({"type": "image", "mimeType": "image/jpeg", "data": b64})
                attached_images.append(sheets[0])
                break
        blocks.append({"type": "text", "text": prompt_text})

        msg_chunks: list[str] = []

        def on_update(params: dict[str, Any]) -> None:
            upd = params.get("update", {}) or {}
            utype = upd.get("sessionUpdate") or upd.get("type")
            if utype == "agent_thought_chunk":
                return
            content = upd.get("content")
            if isinstance(content, dict) and content.get("type") == "text":
                msg_chunks.append(str(content.get("text", "")))

        client = ACPClient(
            command=[agy_exe, "acp", "--stdio", "--sandbox"],
            cwd=str(root),
            request_timeout_s=120.0,
            on_update=on_update,
        )
        try:
            client.start()
            init = client.initialize()
            sid = client.new_session(cwd=str(root))
            res = client.prompt(sid, blocks, timeout_s=120.0)
            raw_reply = "".join(msg_chunks)
            parsed = _extract_json(raw_reply)
        finally:
            client.close()

        proposals = parsed.get("proposals", [])
        for p in proposals:
            p.setdefault("proposal_version", 1)
            p["approval_status"] = "pending"  # Enforce safety invariant
            p["content_hash"] = compute_proposal_hash(dict(p, project_id=normalized_input["project_id"]))

        plan = {
            "schema_version": PLAN_SCHEMA_VERSION,
            "project_id": normalized_input["project_id"],
            "plan_id": f"plan_{normalized_input['project_id']}_v1",
            "plan_version": 1,
            "genre": normalized_input["genre"],
            "editing_intensity": normalized_input["editing_intensity"],
            "output_orientation": normalized_input["output_orientation"],
            "overall_strategy": parsed.get("overall_strategy", ""),
            "story_map": parsed.get("story_map", []),
            "proposals": proposals,
            "asset_requirements": parsed.get("asset_requirements", []),
            "revision_history": [],
        }
        usage_info = {
            "mode": "live_acp",
            "server_info": init.get("agentInfo"),
            "session_id": sid,
            "stop_reason": res.get("stopReason"),
            "route": route.__dict__,
            "context_bundle_hash": bundle["context_hash"],
            "attached_images": attached_images,
            "live_calls": 1,
            "exact_tokens_available": False,
        }

    # Ensure every proposal carries content_hash & pending status
    for p in plan.get("proposals", []):
        p.setdefault("proposal_version", 1)
        p["approval_status"] = "pending"
        p["content_hash"] = compute_proposal_hash(dict(p, project_id=normalized_input["project_id"]))

    validation = validate_creative_plan(plan, normalized_input)
    return plan, validation, usage_info
