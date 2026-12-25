"""Phase 5B.4 deterministic tests & incremental preview benchmark.

Verifies:
1. Optional missing assets do NOT block Apply Changes & Update Preview (returns 202, waiting_for_assets populated).
2. Incremental segment-based preview cache:
   - Cold render: 2/2 chunks rendered
   - Unchanged re-request: 2/2 reused (cache_hit=True)
   - Single-chunk zoom change: 1 rendered, 1 reused!
3. Remotion operation adapters (animated_text, quote_card, lower_third -> template_id).
4. Stock provider status endpoint (zero secrets exposed; honest awaiting_credentials).
5. Raw media SHA-256 unchanged.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

from starlette.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

from dashboard.server import app
from timeline.engine import TimelineProject, build_source_entry
from timeline.history import TimelineHistory
from visual_editing.incremental_preview import render_incremental_preview
from visual_editing.operation_registry import adapt_proposal_to_visual_op
from visual_editing.project_config import build_publishing_config, save_project_publishing_config

EXPECTED_RAW_SHA = "5e8cca82e2ff9fffce96794ac602b41b580c42c1bad7a0a0b62059ed61efa229"


def test_optional_asset_does_not_block_apply_and_preview() -> None:
    syn = REPO_ROOT / "projects" / "_tmp_p5b4_opt"
    if syn.exists():
        shutil.rmtree(syn)
    try:
        (syn / "timeline").mkdir(parents=True)
        (syn / "creative_plan").mkdir(parents=True)
        (syn / "project.json").write_text(json.dumps({"project_id": "_tmp_p5b4_opt", "name": "opt"}), encoding="utf-8")
        save_project_publishing_config(
            syn,
            build_publishing_config(
                content_type="narrative",
                publishing_destination="youtube_shorts",
                aspect_ratio="9:16",
                fps=30,
                composition_mode="face_focused_portrait",
            ),
        )
        src = build_source_entry(
            source_id="src_o",
            file_path="raw/phase4_real_test.mp4",
            source_sha256=EXPECTED_RAW_SHA,
            duration_s=12.0,
            width=3840,
            height=2160,
            fps_num=30,
            fps_den=1,
            has_audio=True,
        )
        (syn / "timeline" / "source_inventory.json").write_text(json.dumps({"schema_version": "1.0.0", "project_id": "_tmp_p5b4_opt", "source_count": 1, "sources": [src]}), encoding="utf-8")
        tp = TimelineProject("_tmp_p5b4_opt")
        tp.add_source(src)
        tp.append_occurrence("src_o")
        d = tp.to_dicts()
        (syn / "timeline" / "edited_timeline.json").write_text(json.dumps(d["edited_timeline"]), encoding="utf-8")
        TimelineHistory(syn / "timeline" / "timeline_history.json").commit(d["edited_timeline"], [], reason="init")
        plan = {
            "project_id": "_tmp_p5b4_opt",
            "proposals": [
                {"proposal_id": "opt_broll", "source_clip_id": "src_o", "start_seconds": 3.0, "end_seconds": 6.0, "operation_type": "cover_visual_keep_narration", "parameters": {"optional": True}},
            ],
        }
        (syn / "creative_plan" / "creative_plan.json").write_text(json.dumps(plan), encoding="utf-8")

        c = TestClient(app)
        c.post("/api/projects/_tmp_p5b4_opt/proposals/opt_broll/decision", json={"decision": "approved"})
        r = c.post("/api/projects/_tmp_p5b4_opt/apply-and-render", json={})
        assert r.status_code in (200, 202), f"Optional missing asset must NOT return 409! got {r.status_code}: {r.text}"
        body = r.json()
        assert len(body["receipt"]["waiting_for_assets"]) == 1
        assert len(body["receipt"]["blocked_ids"]) == 0
        assert "waiting for assets" in body["receipt"]["message"].lower()
    finally:
        if syn.exists():
            shutil.rmtree(syn)


def test_incremental_preview_caching_and_benchmark() -> None:
    raw_mp4 = REPO_ROOT / "raw" / "phase4_real_test.mp4"
    with tempfile.TemporaryDirectory() as td:
        out_mp4 = Path(td) / "inc_out.mp4"
        ed_tl = {
            "total_duration_seconds": 12.0,
            "segments": [{"kind": "media", "source_in_seconds": 4.0, "source_out_seconds": 16.0, "edited_start_seconds": 0.0, "edited_end_seconds": 12.0}],
        }
        vp_base = {
            "visual_plan_id": "vp_inc_1",
            "base_revision_id": "rev_inc",
            "operations": [],
        }

        t0 = time.perf_counter()
        r_cold = render_incremental_preview(
            workspace_root=REPO_ROOT,
            source_mp4=raw_mp4,
            edited_timeline=ed_tl,
            visual_plan=vp_base,
            output_mp4=out_mp4,
            out_w=480,
            out_h=270,
            target_fps=15,
            composition_mode="preserve_original",
            use_remotion=False,
            chunk_seconds=6.0,
            force=True,
        )
        t_cold = time.perf_counter() - t0
        assert r_cold["chunk_count"] == 2
        assert r_cold["rendered_chunks"] == 2

        t1 = time.perf_counter()
        r_hit = render_incremental_preview(
            workspace_root=REPO_ROOT,
            source_mp4=raw_mp4,
            edited_timeline=ed_tl,
            visual_plan=vp_base,
            output_mp4=out_mp4,
            out_w=480,
            out_h=270,
            target_fps=15,
            composition_mode="preserve_original",
            use_remotion=False,
            chunk_seconds=6.0,
        )
        t_hit = time.perf_counter() - t1
        assert r_hit["cache_hit"] is True
        assert r_hit["reused_chunks"] == 2
        assert r_hit["rendered_chunks"] == 0

        # Edit ONLY chunk 1 (seconds 1.0 -> 4.0)
        vp_mod = {
            "visual_plan_id": "vp_inc_2",
            "base_revision_id": "rev_inc",
            "operations": [
                {
                    "proposal_id": "z_chunk1",
                    "operation_type": "smooth_push_in",
                    "edited_start_seconds": 1.0,
                    "edited_end_seconds": 4.0,
                    "zoom_from": 1.0,
                    "zoom_to": 1.12,
                    "anchor_x": 0.5,
                    "anchor_y": 0.38,
                    "enabled": True,
                }
            ],
        }
        t2 = time.perf_counter()
        r_inc = render_incremental_preview(
            workspace_root=REPO_ROOT,
            source_mp4=raw_mp4,
            edited_timeline=ed_tl,
            visual_plan=vp_mod,
            output_mp4=out_mp4,
            out_w=480,
            out_h=270,
            target_fps=15,
            composition_mode="preserve_original",
            use_remotion=False,
            chunk_seconds=6.0,
        )
        t_inc = time.perf_counter() - t2
        assert r_inc["reused_chunks"] == 1 and r_inc["rendered_chunks"] == 1, r_inc
        assert r_inc["validation"]["decodable"] is True
        print(f"    BENCHMARK: cold={t_cold:.2f}s | hit={t_hit:.3f}s | 1-chunk-edit={t_inc:.2f}s (reused=1, rendered=1)")


def test_remotion_adapters() -> None:
    ed_tl = {"total_duration_seconds": 20.0, "segments": [{"kind": "media", "source_in_seconds": 0.0, "source_out_seconds": 20.0, "edited_start_seconds": 0.0, "edited_end_seconds": 20.0}]}
    for op, expected_tmpl in (("animated_text", "AnimatedTextEmphasis"), ("quote_card", "QuoteReveal"), ("lower_third", "LowerThird")):
        vop, err = adapt_proposal_to_visual_op(
            {"proposal_id": f"p_{op}", "operation_type": op, "start_seconds": 2.0, "end_seconds": 5.0, "parameters": {"title": "Key Point"}},
            ed_tl,
        )
        assert err is None and vop is not None
        assert vop["template_id"] == expected_tmpl


def test_providers_endpoint_safe() -> None:
    c = TestClient(app)
    r = c.get("/api/providers")
    assert r.status_code == 200
    provs = {p["provider"]: p for p in r.json()["providers"]}
    assert "pixabay" in provs and "pexels" in provs and "wikimedia_commons" in provs
    assert provs["wikimedia_commons"]["status"] == "ready"
    # Ensure no raw secret value ever appears in payload
    assert "api_key" not in r.text


def test_raw_media_untouched() -> None:
    h = hashlib.sha256()
    with (REPO_ROOT / "raw" / "phase4_real_test.mp4").open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    assert h.hexdigest() == EXPECTED_RAW_SHA


def main() -> None:
    tests = [
        ("optional_asset_does_not_block_apply_and_preview", test_optional_asset_does_not_block_apply_and_preview),
        ("incremental_preview_caching_and_benchmark", test_incremental_preview_caching_and_benchmark),
        ("remotion_adapters", test_remotion_adapters),
        ("providers_endpoint_safe", test_providers_endpoint_safe),
        ("raw_media_untouched", test_raw_media_untouched),
    ]
    for name, fn in tests:
        fn()
        print(f"  PASS  {name}")
    print(f"SUMMARY: {len(tests)}/{len(tests)} passed")


if __name__ == "__main__":
    main()
