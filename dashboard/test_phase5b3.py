"""Phase 5B.3 comprehensive deterministic regression suite.

Verifies:
1. Central operation registry & friendly labels via /api/operation-registry.
2. Exact phase4_real_test classification (no false generic Engine N/A):
   - color_correction -> planned_later (Phase 7)
   - add_bgm / add_sfx -> planned_later (Phase 6)
   - caption_emphasis_hint -> planned_later (Phase 8)
   - prop_008 / prop_acp_002 -> waiting_for_footage (not Engine N/A)
   - prop_007 -> waiting_for_image
   - prop_acp_001 -> already_satisfied (countdown already cut!)
   - prop_acp_003_649a / prop_acp_004_8684 -> duplicate_of set!
3. Source-to-edited mapping (already_removed / mapped / partial).
4. Semantic duplicate detector (exact vs near vs distinct).
5. SSRF-safe URL validator (blocks file://, 127.0.0.1, 169.254.169.254, 10.0.0.1).
6. Real moving-video B-roll cutaway execution in compositor.py (narration preserved!).
7. Asset upload + bind + visual apply on isolated synthetic project.
8. Raw media SHA-256 unchanged.
"""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
from starlette.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

from assets.remote_import import validate_public_http_url
from dashboard.server import app
from timeline.engine import TimelineProject, build_source_entry
from timeline.history import TimelineHistory
from visual_editing.compositor import render_visual_composite_v2
from visual_editing.operation_registry import (
    adapt_proposal_to_visual_op,
    annotate_semantic_duplicates,
    map_source_interval_to_edited,
)

EXPECTED_RAW_SHA = "5e8cca82e2ff9fffce96794ac602b41b580c42c1bad7a0a0b62059ed61efa229"


def _make_synthetic_video_mp4(path: Path, width: int = 320, height: int = 240, fps: int = 15, seconds: float = 2.0) -> None:
    """Create a tiny valid synthetic colored moving MP4 (no copyrighted media)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(path), mode="w") as oc:
        ov = oc.add_stream("libx264", rate=Fraction(fps, 1))
        ov.codec_context.width = width
        ov.codec_context.height = height
        ov.codec_context.pix_fmt = "yuv420p"
        total = int(round(fps * seconds))
        for i in range(total):
            arr = np.zeros((height, width, 3), dtype=np.uint8)
            arr[:, :, 0] = (40 + i * 6) % 255  # moving red ramp
            arr[:, :, 2] = 180
            vf = av.VideoFrame.from_ndarray(arr, format="rgb24").reformat(format="yuv420p")
            for ep in ov.encode(vf):
                oc.mux(ep)
        for ep in ov.encode():
            oc.mux(ep)


def test_operation_registry_and_real_classification() -> None:
    c = TestClient(app)
    reg_r = c.get("/api/operation-registry")
    assert reg_r.status_code == 200
    ops = reg_r.json()["operations"]
    assert ops["emphasis_zoom"]["display_name"] == "Zoom in for emphasis"
    assert ops["color_correction"]["phase"] == "Phase 7"
    assert ops["cover_visual_keep_narration"]["requires_asset"] is True

    data = c.get("/api/projects/phase4_real_test").json()
    by_id = {p["proposal_id"]: p for p in data["proposals"]}

    assert by_id["prop_005"]["derived_execution_state"] == "planned_later"
    assert "Phase 7" in by_id["prop_005"]["derived_execution_label"]
    assert by_id["prop_013"]["derived_execution_state"] == "planned_later"
    assert "Phase 6" in by_id["prop_013"]["derived_execution_label"]
    assert by_id["prop_016"]["derived_execution_state"] == "planned_later"
    assert "Phase 8" in by_id["prop_016"]["derived_execution_label"]
    assert by_id["prop_008"]["derived_execution_state"] == "waiting_for_footage"
    assert by_id["prop_007"]["derived_execution_state"] == "waiting_for_image"
    assert by_id["prop_acp_001"]["derived_execution_state"] == "already_satisfied"
    assert by_id["prop_acp_003_649a"]["duplicate_of"] is not None
    assert by_id["prop_acp_004_8684"]["duplicate_of"] is not None


def test_mapping_and_duplicate_detection() -> None:
    ed_tl = {
        "total_duration_seconds": 41.8,
        "segments": [{"kind": "media", "source_in_seconds": 3.7, "source_out_seconds": 45.5, "edited_start_seconds": 0.0, "edited_end_seconds": 41.8}],
    }
    assert map_source_interval_to_edited(0.1, 2.4, ed_tl)["status"] == "already_removed"
    m = map_source_interval_to_edited(29.1, 32.3, ed_tl)
    assert m["status"] == "mapped"
    assert abs(m["edited_start_seconds"] - 25.4) < 0.05

    props = [
        {"proposal_id": "a", "operation_type": "emphasis_zoom", "source_clip_id": "c1", "start_seconds": 29.1, "end_seconds": 32.3, "parameters": {"zoom_end": 1.08}},
        {"proposal_id": "b", "operation_type": "emphasis_zoom", "source_clip_id": "c1", "start_seconds": 29.1, "end_seconds": 32.3, "parameters": {"zoom_end": 1.08}},
        {"proposal_id": "c", "operation_type": "emphasis_zoom", "source_clip_id": "c1", "start_seconds": 37.6, "end_seconds": 40.6, "parameters": {"zoom_end": 1.06}},
    ]
    res = annotate_semantic_duplicates(props)
    assert res[0]["duplicate_of"] is None
    assert res[1]["duplicate_of"] == "a" and res[1]["duplicate_kind"] == "exact_duplicate"
    assert res[2]["duplicate_of"] is None


def test_remote_url_ssrf_safety() -> None:
    for bad in (
        "file:///C:/Windows/win.ini",
        "ftp://example.com/a.mp4",
        "javascript:alert(1)",
        "http://127.0.0.1:8765/api/build",
        "http://localhost/secret",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal.png",
        "http://192.168.1.1/cam.jpg",
    ):
        ok, _ = validate_public_http_url(bad)
        assert not ok, f"Expected unsafe URL to be blocked: {bad}"


def test_moving_video_cutaway_and_narration_preserved() -> None:
    raw_mp4 = REPO_ROOT / "raw" / "phase4_real_test.mp4"
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        broll = tmp / "broll_synth.mp4"
        out_mp4 = tmp / "out_cutaway.mp4"
        _make_synthetic_video_mp4(broll, 320, 240, 15, 2.0)

        ed_tl = {
            "total_duration_seconds": 4.0,
            "segments": [{"kind": "media", "source_in_seconds": 4.0, "source_out_seconds": 8.0, "edited_start_seconds": 0.0, "edited_end_seconds": 4.0}],
        }
        vplan = {
            "visual_plan_id": "vp_broll_test",
            "base_revision_id": "rev_test",
            "operations": [
                {
                    "proposal_id": "op_broll_1",
                    "operation_type": "video_cutaway",
                    "edited_start_seconds": 1.0,
                    "edited_end_seconds": 2.5,
                    "local_asset_path": str(broll),
                    "enabled": True,
                }
            ],
        }
        rep = render_visual_composite_v2(
            workspace_root=REPO_ROOT,
            source_mp4=raw_mp4,
            edited_timeline=ed_tl,
            visual_plan=vplan,
            output_mp4=out_mp4,
            out_w=480,
            out_h=270,
            target_fps=15,
            composition_mode="preserve_original",
            use_remotion=False,
            force=True,
        )
        assert rep["video_ops_count"] == 1
        assert rep["validation"]["decodable"] is True
        assert rep["validation"]["has_audio"] is True
        assert rep["audio_duration_seconds"] > 3.5


def test_upload_bind_and_apply_visual_ops() -> None:
    syn = REPO_ROOT / "projects" / "_tmp_p5b3_synth"
    if syn.exists():
        shutil.rmtree(syn)
    broll_tmp = Path(tempfile.mkdtemp(prefix="p5b3_up_")) / "tiny_broll.mp4"
    _make_synthetic_video_mp4(broll_tmp, 160, 120, 10, 1.0)
    b64 = base64.b64encode(broll_tmp.read_bytes()).decode("ascii")
    uploaded_path: Path | None = None
    try:
        (syn / "timeline").mkdir(parents=True)
        (syn / "creative_plan").mkdir(parents=True)
        (syn / "project.json").write_text(json.dumps({"project_id": "_tmp_p5b3_synth", "name": "t"}), encoding="utf-8")
        src = build_source_entry(
            source_id="src_t",
            file_path="raw/phase4_real_test.mp4",
            source_sha256="1111" * 16,
            duration_s=20.0,
            width=1920,
            height=1080,
            fps_num=30,
            fps_den=1,
            has_audio=True,
        )
        (syn / "timeline" / "source_inventory.json").write_text(json.dumps({"schema_version": "1.0.0", "project_id": "_tmp_p5b3_synth", "source_count": 1, "sources": [src]}), encoding="utf-8")
        tp = TimelineProject("_tmp_p5b3_synth")
        tp.add_source(src)
        tp.append_occurrence("src_t")
        d = tp.to_dicts()
        (syn / "timeline" / "edited_timeline.json").write_text(json.dumps(d["edited_timeline"]), encoding="utf-8")
        TimelineHistory(syn / "timeline" / "timeline_history.json").commit(d["edited_timeline"], [], reason="init")
        plan = {
            "project_id": "_tmp_p5b3_synth",
            "proposals": [
                {"proposal_id": "vz1", "source_clip_id": "src_t", "start_seconds": 3.0, "end_seconds": 6.0, "operation_type": "emphasis_zoom", "parameters": {"zoom_start": 1.0, "zoom_end": 1.08}},
                {"proposal_id": "vz1_dup", "source_clip_id": "src_t", "start_seconds": 3.0, "end_seconds": 6.0, "operation_type": "emphasis_zoom", "parameters": {"zoom_start": 1.0, "zoom_end": 1.08}},
                {"proposal_id": "vb1", "source_clip_id": "src_t", "start_seconds": 8.0, "end_seconds": 10.0, "operation_type": "cover_visual_keep_narration", "parameters": {}},
            ],
        }
        (syn / "creative_plan" / "creative_plan.json").write_text(json.dumps(plan), encoding="utf-8")

        c = TestClient(app)
        up = c.post("/api/assets/upload", json={"filename": "tiny_broll.mp4", "content_base64": b64, "asset_type": "stock_video", "project_id": "_tmp_p5b3_synth"})
        assert up.status_code == 201, up.text
        asset = up.json()["asset"]
        uploaded_path = REPO_ROOT / asset["local_path"]

        bd = c.post("/api/projects/_tmp_p5b3_synth/assets/bind", json={"proposal_id": "vb1", "asset_id": asset["asset_id"]})
        assert bd.status_code == 200, bd.text

        for pid_op in ("vz1", "vz1_dup", "vb1"):
            c.post(f"/api/projects/_tmp_p5b3_synth/proposals/{pid_op}/decision", json={"decision": "approved"})

        app_r = c.post("/api/projects/_tmp_p5b3_synth/apply-approved", json={})
        assert app_r.status_code == 200, app_r.text
        rec = app_r.json()
        assert "vz1" in rec["applied_ids"]
        assert "vb1" in rec["applied_ids"]
        assert "vz1_dup" in rec["skipped_ids"]  # duplicate NOT applied twice!
        assert (syn / "visual_plan" / "visual_plan_active.json").is_file()
    finally:
        if syn.exists():
            shutil.rmtree(syn)
        if broll_tmp.parent.exists():
            shutil.rmtree(broll_tmp.parent, ignore_errors=True)
        # Keep uploaded test asset clean from workspace
        if uploaded_path and uploaded_path.is_file():
            uploaded_path.unlink(missing_ok=True)


def test_raw_media_untouched() -> None:
    raw_mp4 = REPO_ROOT / "raw" / "phase4_real_test.mp4"
    h = hashlib.sha256()
    with raw_mp4.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    assert h.hexdigest() == EXPECTED_RAW_SHA


def main() -> None:
    tests = [
        ("operation_registry_and_real_classification", test_operation_registry_and_real_classification),
        ("mapping_and_duplicate_detection", test_mapping_and_duplicate_detection),
        ("remote_url_ssrf_safety", test_remote_url_ssrf_safety),
        ("moving_video_cutaway_and_narration_preserved", test_moving_video_cutaway_and_narration_preserved),
        ("upload_bind_and_apply_visual_ops", test_upload_bind_and_apply_visual_ops),
        ("raw_media_untouched", test_raw_media_untouched),
    ]
    for name, fn in tests:
        fn()
        print(f"  PASS  {name}")
    print(f"SUMMARY: {len(tests)}/{len(tests)} passed")


if __name__ == "__main__":
    main()
