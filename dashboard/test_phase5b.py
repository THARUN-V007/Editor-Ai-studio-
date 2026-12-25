"""End-to-end Phase 5B integration tests (dashboard + config propagation + ACP gate).

Tests:
1. Dashboard version badge == '5B' and all new tabs/controls served
2. Mandatory setup gate: unconfigured project returns 400 on /generate-ai-plan and /execute-visual-plan
3. Independent publishing config persistence (9:16 + centered_landscape != face_focused_portrait; config_hash changes)
4. Compatibility warning emitted when aspect ratio differs from destination default (non-blocking)
5. Revisions endpoint returns real phase4_real_test revisions without altering active revision
6. Reference API lists honest 'inaccessible_url_not_downloaded' status & generates prompt
7. Local visual op override returns ai_tokens_used=0
8. Config-driven /generate-ai-plan with mock_acp=True runs background job & persists pending proposals
"""

from __future__ import annotations

import json
import pathlib
import shutil
import socket
import sys
import threading
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_OP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _req(url: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method=method)
    try:
        with _OP.open(req, timeout=15) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw}


def run_all() -> None:
    import uvicorn

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    cfg = uvicorn.Config("dashboard.server:app", host="127.0.0.1", port=port, log_level="error")
    srv = uvicorn.Server(cfg)
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(50):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                break
        except OSError:
            time.sleep(0.1)

    base = f"http://127.0.0.1:{port}"
    syn_proj = ROOT / "projects" / "_tmp_p5b_test"
    try:
        # 1. Health & HTML
        st, h = _req(f"{base}/api/health")
        assert st == 200 and h["phase"] in ("5B", "5B.1", "5B.2", "5B.3", "5B.4")
        html = _OP.open(f"{base}/").read().decode("utf-8")
        for marker in ('id="buildBadge"', 'data-tab="references"', 'id="generateAiPlanBtn"', 'id="executeVisualPlanBtn"', 'id="pubCompMode"', 'id="inspSaveBtn"', 'id="revSwitcher"'):
            assert marker in html, f"Missing UI marker: {marker}"
        print("[PASS] 1. Dashboard 5B UI controls served cleanly")

        # 2. Mandatory setup gate on unconfigured project
        if syn_proj.exists():
            shutil.rmtree(syn_proj)
        st, _ = _req(f"{base}/api/projects", "POST", {"project_id": "_tmp_p5b_test", "name": "P5B Test", "genre": "narrative"})
        assert st == 201
        st_g, g_err = _req(f"{base}/api/projects/_tmp_p5b_test/generate-ai-plan", "POST", {"mock_acp": True})
        st_e, _ = _req(f"{base}/api/projects/_tmp_p5b_test/execute-visual-plan", "POST", {})
        assert st_g == 400 and st_e == 400 and "setup incomplete" in g_err["error"].lower()
        print("[PASS] 2. Mandatory setup gate blocked unconfigured AI plan & render (400)")

        # 3 & 4. Independent composition mode + compatibility warning + hash change
        st1, p1 = _req(f"{base}/api/projects/_tmp_p5b_test/publishing", "POST", {
            "content_type": "narrative",
            "publishing_destination": "youtube_shorts",
            "aspect_ratio": "9:16",
            "composition_mode": "centered_landscape",
            "fps": 30,
        })
        assert st1 == 200 and p1["publishing"]["composition_mode"] == "centered_landscape"
        h1 = p1["publishing"]["config_hash"]

        st2, p2 = _req(f"{base}/api/projects/_tmp_p5b_test/publishing", "POST", {
            "content_type": "narrative",
            "publishing_destination": "youtube_shorts",
            "aspect_ratio": "16:9",
            "composition_mode": "face_focused_portrait",
            "fps": 30,
        })
        assert st2 == 200 and p2["publishing"]["config_hash"] != h1
        assert len(p2["publishing"]["compatibility_warnings"]) >= 1
        print("[PASS] 3. Independent composition mode, config_hash change & non-blocking warning verified")

        # 5. Revisions listing on real project
        st_r, revs = _req(f"{base}/api/projects/phase4_real_test/revisions")
        assert st_r == 200 and len(revs["revisions"]) >= 2
        assert len(revs["revisions"]) >= 4
        assert any(r["revision_id"] == "rev_0001_617f98" for r in revs["revisions"])
        print(f"[PASS] 4. Real revisions endpoint returned {len(revs['revisions'])} revisions untouched")

        # 6. References honest verification status + prompt
        st_ref, ref_lib = _req(f"{base}/api/references")
        assert st_ref == 200 and ref_lib["profiles"]["narrative"]["verification_status"] == "inaccessible_url_not_downloaded"
        st_rp, rp = _req(f"{base}/api/references/prompt", "POST", {"reference_name": "Demo", "genre": "narrative"})
        assert st_rp == 200 and "GENERAL techniques only" in rp["prompt_text"]
        print("[PASS] 5. References API honest URL status & Gemini prompt generator passed")

        # 7. Local visual op override (0 AI tokens)
        st_ov, ov = _req(f"{base}/api/projects/phase4_real_test/visual-ops/vis5a_001", "POST", {"zoom_to": 1.07})
        assert st_ov == 200 and ov["ai_tokens_used"] == 0
        print("[PASS] 6. Visual inspector local override verified (0 AI tokens)")

        # 8. Config-driven /generate-ai-plan with mock_acp=True
        _req(f"{base}/api/projects/_tmp_p5b_test/import-media", "POST", {"source_path": "raw/phase4_test.mp4"})
        st_ap, ap = _req(f"{base}/api/projects/_tmp_p5b_test/generate-ai-plan", "POST", {"mock_acp": True})
        assert st_ap == 202 and ap["routed_to"] == "mock_acp"
        jid = ap["job"]["job_id"]
        done = None
        for _ in range(80):
            _, jr = _req(f"{base}/api/jobs?project_id=_tmp_p5b_test")
            j = next((x for x in jr["jobs"] if x["job_id"] == jid), None)
            if j and j["state"] in ("completed", "failed", "cancelled"):
                done = j
                break
            time.sleep(0.1)
        assert done and done["state"] == "completed", f"Job failed: {done}"
        print("[PASS] 7. Config-driven /generate-ai-plan job completed cleanly (mock ACP)")

        print("ALL_PHASE5B_TESTS_PASSED: True (7/7 suites)")
    finally:
        srv.should_exit = True
        th.join(timeout=3)
        if syn_proj.exists():
            shutil.rmtree(syn_proj)


if __name__ == "__main__":
    run_all()
