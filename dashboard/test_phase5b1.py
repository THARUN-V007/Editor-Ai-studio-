"""Phase 5B.1 focused deterministic regression suite.

Tests:
1. Build identity endpoint (/api/build), cache-busted HTML (/?v=<asset_hash>), /favicon.ico.
2. Advisory op classification (keep_opening != engine N/A).
3. Approval -> undo approval -> re-approve -> apply-approved receipt -> idempotent skip -> block undo after execution.
4. Activity log recording for mutations.
5. JobManager active-workload deduplication.
6. Non-destructive raw footage SHA-256 preservation.

Runs entirely on an isolated temporary project (deleted on teardown).
Zero mutation of phase4_real_test or raw/.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

from starlette.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dashboard.jobs import JobManager
from dashboard.server import ASSET_HASH, BUILD_ID, app
from timeline.engine import TimelineProject, build_source_entry
from timeline.history import TimelineHistory

EXPECTED_RAW_SHA = "5e8cca82e2ff9fffce96794ac602b41b580c42c1bad7a0a0b62059ed61efa229"
SYNTH_PID = "_tmp_p5b1_synth"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def test_build_and_assets() -> None:
    c = TestClient(app)
    r = c.get("/api/build")
    assert r.status_code == 200, r.text
    info = r.json()
    assert info["app_version"] == "5B.4"
    assert info["build_id"] == BUILD_ID
    assert info["asset_hash"] == ASSET_HASH
    assert info["started_at"]
    assert "integrations" in info

    h = c.get("/")
    assert h.status_code == 200
    assert f"/styles.css?v={ASSET_HASH}" in h.text
    assert f"/app.js?v={ASSET_HASH}" in h.text
    assert "no-cache" in h.headers.get("cache-control", "")

    fav = c.get("/favicon.ico")
    assert fav.status_code == 200
    assert "svg" in fav.headers.get("content-type", "")


def test_advisory_op_classification() -> None:
    c = TestClient(app)
    r = c.get("/api/projects/phase4_real_test")
    assert r.status_code == 200
    data = r.json()
    keep = [p for p in data["proposals"] if p.get("operation_type") == "keep_opening"]
    assert keep, "Expected keep_opening proposal in phase4_real_test"
    for p in keep:
        assert p["derived_execution_state"] == "advisory", f"Wrong state: {p['derived_execution_state']}"
    assert "proposal_summary" in data
    ps = data["proposal_summary"]
    assert ps["total"] == len(data["proposals"])
    sum_all = sum(v for k, v in ps.items() if k not in ("total", "pending", "approved_engine_unavailable"))
    assert sum_all == ps["total"] == len(data["proposals"]), f"Counter mismatch: {ps} vs {len(data['proposals'])}"
    assert "historical_previews" in data
    assert len(data["historical_previews"]) >= 6, f"Expected >=6 historical previews, got {len(data['historical_previews'])}"
    # Verify historical endpoint serves valid file and blocks traversal
    sample_url = data["historical_previews"][0]["url"]
    assert c.get(sample_url, headers={"Range": "bytes=0-1023"}).status_code == 206
    assert c.get("/api/projects/phase4_real_test/media/historical/..%2F..%2Fraw%2Fphase4_real_test.mp4").status_code in (400, 404)
    assert "activity" in data


def test_lifecycle_apply_undo_and_activity() -> None:
    pdir = REPO_ROOT / "projects" / SYNTH_PID
    if pdir.exists():
        shutil.rmtree(pdir)
    try:
        tl_dir = pdir / "timeline"
        cp_dir = pdir / "creative_plan"
        tl_dir.mkdir(parents=True)
        cp_dir.mkdir(parents=True)
        (pdir / "project.json").write_text(
            json.dumps({"project_id": SYNTH_PID, "name": SYNTH_PID, "genre": "narrative"}),
            encoding="utf-8",
        )
        src = build_source_entry(
            source_id="src_synth",
            file_path="raw/phase4_real_test.mp4",
            source_sha256="deadbeef" * 8,
            duration_s=20.0,
            width=1920,
            height=1080,
            fps_num=30,
            fps_den=1,
            has_audio=True,
        )
        (tl_dir / "source_inventory.json").write_text(
            json.dumps({"schema_version": "1.0.0", "project_id": SYNTH_PID, "source_count": 1, "sources": [src]}, indent=2),
            encoding="utf-8",
        )
        tp = TimelineProject(SYNTH_PID)
        tp.add_source(src)
        tp.append_occurrence("src_synth")
        dicts = tp.to_dicts()
        (tl_dir / "edited_timeline.json").write_text(json.dumps(dicts["edited_timeline"], indent=2), encoding="utf-8")
        TimelineHistory(tl_dir / "timeline_history.json").commit(dicts["edited_timeline"], [], reason="init")

        plan = {
            "project_id": SYNTH_PID,
            "proposals": [
                {
                    "proposal_id": "prop_cut_1",
                    "source_clip_id": "src_synth",
                    "start_seconds": 5.0,
                    "end_seconds": 8.0,
                    "operation_type": "remove_video_audio",
                    "category": "cut",
                    "creative_reason": "Remove dead air",
                    "parameters": {},
                },
                {
                    "proposal_id": "prop_adv_1",
                    "source_clip_id": "src_synth",
                    "start_seconds": 0.0,
                    "end_seconds": 2.0,
                    "operation_type": "keep_opening",
                    "category": "structure",
                    "creative_reason": "Strong opening",
                    "parameters": {},
                },
            ],
        }
        (cp_dir / "creative_plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")

        c = TestClient(app)
        # 1. Approve -> awaiting execution
        r1 = c.post(f"/api/projects/{SYNTH_PID}/proposals/prop_cut_1/decision", json={"decision": "approved"})
        assert r1.status_code == 200, r1.text
        proj = c.get(f"/api/projects/{SYNTH_PID}").json()
        p1 = next(p for p in proj["proposals"] if p["proposal_id"] == "prop_cut_1")
        assert p1["derived_execution_state"] == "approved_awaiting_execution"

        # 2. Undo approval -> back to pending_approval
        r2 = c.post(f"/api/projects/{SYNTH_PID}/proposals/prop_cut_1/decision", json={"decision": "pending"})
        assert r2.status_code == 200, r2.text
        proj = c.get(f"/api/projects/{SYNTH_PID}").json()
        p1 = next(p for p in proj["proposals"] if p["proposal_id"] == "prop_cut_1")
        assert p1["derived_execution_state"] == "pending_approval"

        # 3b. Stale expected_revision_id blocked (HTTP 409)
        r_stale = c.post(f"/api/projects/{SYNTH_PID}/apply-approved", json={"expected_revision_id": "rev_stale_0000"})
        assert r_stale.status_code == 409, f"Expected 409 on stale rev, got {r_stale.status_code}"

        # 3c. Re-approve and apply -> new revision & receipt
        c.post(f"/api/projects/{SYNTH_PID}/proposals/prop_cut_1/decision", json={"decision": "approved"})
        r_app = c.post(f"/api/projects/{SYNTH_PID}/apply-approved", json={})
        assert r_app.status_code == 200, r_app.text
        rec = r_app.json()
        assert rec["applied_ids"] == ["prop_cut_1"], rec
        assert rec["previous_duration_seconds"] == 20.0
        assert abs(rec["resulting_duration_seconds"] - 17.0) < 0.01
        assert rec["preview_status"] == "needs_render"
        assert rec["resulting_revision_id"] != rec["source_revision_id"]

        # 4. Duplicate apply is idempotent
        r_dup = c.post(f"/api/projects/{SYNTH_PID}/apply-approved", json={})
        assert r_dup.status_code == 200
        assert r_dup.json()["applied_ids"] == []
        assert "prop_cut_1" in r_dup.json()["skipped_ids"]

        # 4b. Undoing approval on already-executed proposal is blocked (HTTP 400)
        r_undo_exec = c.post(f"/api/projects/{SYNTH_PID}/proposals/prop_cut_1/decision", json={"decision": "pending"})
        assert r_undo_exec.status_code == 400, f"Expected 400, got {r_undo_exec.status_code}: {r_undo_exec.text}"

        # 5. Activity log recorded mutations
        act = c.get(f"/api/projects/{SYNTH_PID}/activity").json()["entries"]
        actions = [a["action"] for a in act]
        assert "proposal_approved" in actions
        assert "proposal_pending" in actions
        assert "apply_approved" in actions

    finally:
        if pdir.exists():
            shutil.rmtree(pdir)


def test_job_deduplication() -> None:
    with tempfile.TemporaryDirectory() as td:
        jm = JobManager(Path(td) / "jobs.json", max_concurrent_heavy=1)
        gate = threading.Event()

        def _slow(cancel_ev, update_fn):
            update_fn("Working...", 10.0, "rendering")
            gate.wait(timeout=3.0)
            return {"ok": True}

        try:
            j1 = jm.submit("p1", "render", "First", _slow, heavy=True, dedup_key="k_same")
            j2 = jm.submit("p1", "render", "Duplicate", _slow, heavy=True, dedup_key="k_same")
            assert j1["job_id"] == j2["job_id"], f"Expected dedup! {j1} vs {j2}"
            assert j2.get("deduplicated") is True
        finally:
            gate.set()
        final_state = None
        for _ in range(40):
            found = next((j for j in jm.list_jobs("p1") if j["job_id"] == j1["job_id"]), None)
            if found and found["state"] in ("completed", "failed"):
                final_state = found["state"]
                break
            time.sleep(0.05)
        assert final_state == "completed", f"Unexpected final_state={final_state}"


def test_raw_media_untouched() -> None:
    raw_mp4 = REPO_ROOT / "raw" / "phase4_real_test.mp4"
    assert raw_mp4.is_file()
    assert _sha256(raw_mp4) == EXPECTED_RAW_SHA


def main() -> None:
    tests = [
        ("build_and_assets", test_build_and_assets),
        ("advisory_op_classification", test_advisory_op_classification),
        ("lifecycle_apply_undo_and_activity", test_lifecycle_apply_undo_and_activity),
        ("job_deduplication", test_job_deduplication),
        ("raw_media_untouched", test_raw_media_untouched),
    ]
    for name, fn in tests:
        fn()
        print(f"  PASS  {name}")
    print(f"SUMMARY: {len(tests)}/{len(tests)} passed")


if __name__ == "__main__":
    main()
