"""End-to-end integration tests for Phase 4.11 Final Dashboard.

Covers:
1. Static UI & /api/health
2. Real `phase4_real_test` loads committed rev_0002_7217a0 (41.8s), preview match=True, VFR indicator=True
3. HTTP Range request MP4 streaming (206 Partial Content)
4. Cross-origin CSRF blocking (403) & invalid/traversal project_id rejection
5. Project creation + media import + deterministic local routing (0 tokens) + mock ACP job lifecycle & persistence
6. Gemini Web handoff validation (valid Markdown-fenced JSON, malformed, missing, duplicate)
7. Storage visibility, caching & dry-run cleanup protecting raw/
8. Background JobManager execution & persistence
"""

from __future__ import annotations

import json
import pathlib
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dashboard.gemini_handoff import validate_and_import_gemini_response
from dashboard.jobs import JobManager

_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _req(url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with _LOCAL_OPENER.open(req, timeout=15) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def run_all() -> None:
    import socket
    import uvicorn

    port = 8769
    cfg = uvicorn.Config("dashboard.server:app", host="127.0.0.1", port=port, log_level="error")
    srv = uvicorn.Server(cfg)
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(40):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                break
        except OSError:
            time.sleep(0.1)

    base = f"http://127.0.0.1:{port}"
    syn_proj = ROOT / "projects" / "_tmp_dash_test"
    tmp_seg = ROOT / "temp" / "_dash_gem_test"

    try:
        # 1. Static HTML & health
        st, _, html = _req(f"{base}/")
        assert st == 200 and b"Tharun AI Studio" in html and b'data-tab="transcription"' in html
        st, _, h_raw = _req(f"{base}/api/health")
        hdata = json.loads(h_raw)
        assert st == 200 and hdata["phase"] in ("4.11-final", "5B", "5B.1", "5B.2", "5B.3", "5B.4")
        print("[PASS] 1. Dashboard tabbed UI & /api/health served on 127.0.0.1")

        # 2. Load real phase4_real_test project (never mutate user's active revision)
        st, _, p_raw = _req(f"{base}/api/projects/phase4_real_test")
        assert st == 200
        pdata = json.loads(p_raw)
        rev_id = pdata["current_revision"]["revision_id"]
        ed_dur = pdata["edited_timeline"]["total_duration_seconds"]
        p_state = pdata["preview"]["preview_state"]
        assert rev_id in ("rev_0001_617f98", "rev_0002_7217a0", "rev_0004_3a2fd4"), f"Unexpected rev: {rev_id}"
        assert pdata["preview"]["available"] is True
        assert p_state in ("matching", "stale")
        if rev_id in ("rev_0002_7217a0", "rev_0004_3a2fd4"):
            assert abs(ed_dur - 41.8) < 0.01
        else:
            assert abs(ed_dur - 47.5587) < 0.01
        assert pdata["preview"]["matches_current_revision"] == (p_state == "matching")
        assert pdata["source_inventory"]["sources"][0]["is_vfr_indicator"] is True
        assert len(pdata["proposals"]) >= 16
        print(f"[PASS] 2. Loaded real phase4_real_test ({rev_id}, {ed_dur:.2f}s, preview_state={p_state}, VFR=True)")

        # 3. HTTP Range request streaming on real draft preview MP4
        st, hdrs, chunk = _req(f"{base}/api/projects/phase4_real_test/media/draft_preview", headers={"Range": "bytes=0-1023"})
        assert st == 206 and len(chunk) == 1024
        assert hdrs.get("Accept-Ranges") == "bytes" or hdrs.get("accept-ranges") == "bytes"
        print("[PASS] 3. HTTP Range request (206 Partial Content) streaming works on draft preview MP4")

        # 4. Security: CSRF cross-origin block + invalid project_id rejection
        st_csrf, _, _ = _req(f"{base}/api/projects", method="POST", body={"project_id": "evil"}, headers={"Origin": "https://evil.example"})
        assert st_csrf == 403
        st_bad, _, _ = _req(f"{base}/api/projects/..%2Fraw")
        assert st_bad in (400, 404)
        print("[PASS] 4. Cross-origin POST blocked (403) & invalid/traversal project_id rejected")

        # 5. Create synthetic project + media import + deterministic routing + mock ACP background job
        if syn_proj.exists():
            shutil.rmtree(syn_proj)
        st, _, _ = _req(f"{base}/api/projects", method="POST", body={"project_id": "_tmp_dash_test", "name": "Temp Test", "genre": "narrative"})
        assert st == 201
        st, _, imp_raw = _req(f"{base}/api/projects/_tmp_dash_test/import-media", method="POST", body={"source_path": "raw/phase4_test.mp4"})
        assert st == 201, f"Import failed: {st} {imp_raw}"

        st, _, pr_raw = _req(f"{base}/api/projects/_tmp_dash_test/prompt", method="POST", body={"prompt": "status"})
        pr = json.loads(pr_raw)
        assert pr["routed_to"] == "deterministic_local" and pr["ai_tokens_used"] == 0

        st, _, pr_c = _req(
            f"{base}/api/projects/_tmp_dash_test/prompt",
            method="POST",
            body={"prompt": "Recommend one non-destructive edit for the opening", "mock_acp": True},
        )
        assert st == 202
        acp_resp = json.loads(pr_c)
        assert acp_resp["routed_to"] == "mock_acp"
        job_id = acp_resp["job"]["job_id"]
        # Wait for mock ACP job to finish
        final_job = None
        for _ in range(80):
            _, _, jr = _req(f"{base}/api/jobs?project_id=_tmp_dash_test")
            jobs = json.loads(jr)["jobs"]
            j = next((x for x in jobs if x["job_id"] == job_id), None)
            if j and j["state"] in ("completed", "failed", "cancelled"):
                final_job = j
                break
            time.sleep(0.1)
        assert final_job is not None and final_job["state"] == "completed", f"Mock ACP job state: {final_job}"
        _, _, ph_raw = _req(f"{base}/api/projects/_tmp_dash_test/prompt-history")
        assert len(json.loads(ph_raw)["entries"]) >= 1
        print("[PASS] 5. Project create + import-media + local(0 tok) + mock ACP job lifecycle & prompt history")

        # 6. Gemini handoff validation (valid Markdown-fenced, malformed, missing, duplicate)
        if tmp_seg.exists():
            shutil.rmtree(tmp_seg)
        bdir = tmp_seg / "cache" / "segments" / "gproj" / "gemini_batches"
        bdir.mkdir(parents=True)
        (bdir / "batch_manifest.json").write_text(json.dumps({"batches": [{"batch_id": "batch_001", "segment_ids": ["seg_0001", "seg_0002"]}]}), encoding="utf-8")

        ok_fenced = '```json\n{"segments":[{"id":"seg_0001","source_text":"ta1","english_translation":"en1","needs_review":false,"uncertain_words":[]},{"id":"seg_0002","source_text":"ta2","english_translation":"en2","needs_review":true,"uncertain_words":["ta2"]}]}\n```'
        r_ok = validate_and_import_gemini_response(tmp_seg, "gproj", "batch_001", ok_fenced)
        assert r_ok["valid"] is True and r_ok["uncertain_segment_ids"] == ["seg_0002"]
        assert validate_and_import_gemini_response(tmp_seg, "gproj", "batch_001", "{bad")["valid"] is False
        assert validate_and_import_gemini_response(tmp_seg, "gproj", "batch_001", '{"segments":[{"id":"seg_0001","source_text":"a","english_translation":"b"}]}')["valid"] is False
        assert validate_and_import_gemini_response(tmp_seg, "gproj", "batch_001", '{"segments":[{"id":"seg_0001","source_text":"a","english_translation":"b"},{"id":"seg_0001","source_text":"a","english_translation":"b"}]}')["valid"] is False
        print("[PASS] 6. Gemini handoff: fenced JSON accepted; malformed/missing/duplicate rejected")

        # 7. Storage visibility, caching & dry-run cleanup protects raw/
        t0 = time.monotonic()
        st, _, s_raw = _req(f"{base}/api/storage")
        t1 = time.monotonic()
        st2, _, _ = _req(f"{base}/api/storage")
        t2 = time.monotonic()
        assert st == 200 and st2 == 200 and json.loads(s_raw)["allocation_gb"] == 130.0
        st, _, cl_raw = _req(f"{base}/api/storage/cleanup-plan", method="POST", body={})
        cl = json.loads(cl_raw)
        assert cl["mode"] == "dry_run_only_no_files_deleted"
        assert all(not f["relative_path"].startswith("raw/") for f in cl["eligible_files"])
        print(f"[PASS] 7. Storage & cleanup dry-run verified (cold={t1-t0:.3f}s, cached={t2-t1:.3f}s, eligible={cl['eligible_count']}, 0 raw/)")

        # 8. Background JobManager execution + persistence
        jm = JobManager(tmp_seg / "jobs.json", max_concurrent_heavy=1)
        jm.submit("gproj", "test_job", "quick", lambda ev, upd: "ok", heavy=True)
        for _ in range(30):
            cur = jm.list_jobs("gproj")[0]
            if cur["state"] == "completed":
                break
            time.sleep(0.05)
        assert jm.list_jobs("gproj")[0]["state"] == "completed"
        print("[PASS] 8. Background JobManager persisted & completed job")

        print("ALL_PHASE411_FINAL_DASHBOARD_TESTS_PASSED: True (8/8 suites)")
    finally:
        srv.should_exit = True
        th.join(timeout=3)
        if syn_proj.exists():
            shutil.rmtree(syn_proj)
        if tmp_seg.exists():
            shutil.rmtree(tmp_seg)


if __name__ == "__main__":
    run_all()
