# Tharun AI Studio V1 — Technical Debt, Known Risks & Remediation Plan

All items below were verified directly against the current V1 codebase at checkpoint **Phase 5B.4**. None are silently marked resolved.

---

## High-Priority Risks

### TD-01 — Incremental Preview Skips Non-Media Gap Segments
- **File:** `scripts/visual_editing/incremental_preview.py` (`_build_chunks`)
- **Verified Behavior:** Line `if seg.get("kind") != "media": continue` skips `"gap"` segments when constructing preview chunks. For timelines containing non-ripple preserve-gap deletions, chunk durations and downstream edited timestamps will drift out of sync with `edited_timeline.json`.
- **Recommended Fix:** Emit explicit black/silent gap chunks (matching `target_fps`, `out_w × out_h`, `48 kHz` stereo silence) in `_build_chunks()` using the segment's exact `duration_seconds`.
- **Regression Test:** Add a mixed media+gap+media timeline test verifying `|preview_duration - edited_timeline.total_duration_seconds| <= 0.05s` and accurate post-gap zoom alignment.

### TD-02 — Weak Incremental Chunk Cache Identity (Filename + Size Only)
- **File:** `scripts/visual_editing/incremental_preview.py` (`render_incremental_preview`) and `scripts/visual_editing/compositor.py`
- **Verified Behavior:** Cache keys hash `source_mp4.name` and `source_mp4.stat().st_size` rather than the source SHA-256 content digest from `source_inventory.json`. Two different files with identical name and byte length would collide.
- **Recommended Fix:** Pass `source_sha256` from `source_inventory.json` (fallback: compute SHA-256 once per file mtime/size) into both chunk keys and `compositor.py` cache keys.
- **Regression Test:** Replace file content with same-size bytes and verify cache invalidates cleanly.

### TD-03 — Single-Source Assumption in Dashboard Visual Execution
- **File:** `dashboard/server.py` (`api_execute_visual_plan`)
- **Verified Behavior:** `src_path = (REPO_ROOT / src_inv["sources"][0]["source_file_path"]).resolve()` always reads only `sources[0]`. Multi-clip timelines (e.g., long vlogs with 2+ source files) will fail to decode segments referencing `sources[1:]`.
- **Recommended Fix:** Pass the full `sources_map = {s["source_id"]: s for s in src_inv["sources"]}` into `render_incremental_preview()` and `render_visual_composite_v2()`, opening the correct source per segment (`seg["source_id"]`).
- **Regression Test:** 2-source mixed 1080p30 + 1080p60 project rendered end-to-end via `/execute-visual-plan`.

### TD-04 — Motion Render Cache Key Dependency Strength
- **File:** `scripts/visual_editing/remotion_runner.py`
- **Verified Behavior:** `key_payload` hashes `composition_id`, `props`, and static string `"version": "5.0.0"`. It does not include template TSX source hash, output dimensions, FPS, duration, or referenced asset SHA-256.
- **Recommended Fix:** Include SHA-256 of `motion-engine/src/templates/MotionTemplates.tsx`, `theme.ts`, output `width/height/fps/durationInFrames`, and any embedded asset SHA-256 in `key_payload`.
- **Regression Test:** Modify template props/dimensions or source hash and verify cache miss triggers clean regeneration.

---

## Medium-Priority Risks

### TD-05 — Incremental Benchmark Scope Limitation
- **Context:** Measured timings (`20.96s` cold / `0.075s` unchanged hit / `11.96s` 1-chunk edit) were collected on a **12-second `480×270` 15fps fixture** (`2 × 6s` chunks). They must **not** be generalized to 15–30 minute 4K30/1080p60 vlogs.
- **Recommended Action:** Benchmark a 5-minute multi-clip 1080p60 project and a 60s 4K30 portrait project in Phase 5B.4 validation and Phase 9/10.

### TD-06 — Creator Reference Intelligence Not Frame-Verified
- **File:** `config/reference_style_library.json`
- **Verified Behavior:** `@kabil_an` URL is honestly marked `inaccessible_url_not_downloaded`. `Kisteniks` and `VJ Sidhu Vlogs` are based on user descriptions only.
- **Recommended Action:** Import user-supplied permitted local reference clips and run frame-level keyframe + pacing inspection before treating style rules as verified observations.

### TD-07 — Weekly Trend Cache vs. Live Trend Discovery
- **File:** `scripts/creative_director/reference_intelligence.py`
- **Verified Behavior:** Implements a 7-day cached JSON container rather than live, evidence-based external trend retrieval.
- **Recommended Action:** Integrate permitted RSS/API trend sources (or structured user-curated Gemini Web handoff) while retaining the 7-day reuse cache.

### TD-08 — Automated Browser Tests ≠ Human UX / Creative Acceptance
- **Context:** Headless Chrome CDP tests verify DOM mutations, build identity, and zero `404`/`405` errors, but cannot substitute for human feel of continuous mouse scrubbing, audio/video perception, or creative pacing quality.
- **Recommended Action:** Require explicit human sign-off checklist after automated checks for every remaining phase.

---

## Additional Known Issues & Limitations

### TD-09 — `.env` Files Are Not Automatically Loaded
- **Verified Behavior:** Although `python-dotenv` appears in `requirements-lock.txt`, no Python module calls `load_dotenv()`. Configuration is currently read strictly from process `os.environ` (`PIXABAY_API_KEY`, `PEXELS_API_KEY`, `THARUN_STUDIO_AGY_EXE`) or `config/local_tools.json` (via Dashboard → Settings & Storage).
- **Recommended Fix:** Either call `load_dotenv(REPO_ROOT / ".env")` at startup in `scripts/launch_dashboard.py` and `dashboard/server.py` (when desired), or remove unused `python-dotenv` dependency docs.

### TD-10 — Windows `ProactorEventLoop` `WinError 10054` Callbacks
- **Context:** Harmless `ConnectionResetError: [WinError 10054]` tracebacks appear when Chrome cancels speculative HTTP `206` Range requests during rapid seeking or page reload. Do **not** globally suppress `ConnectionResetError`; keep narrow client-disconnect diagnostics.

### TD-11 — Global Plugin Rule Leakage in Live ACP Sessions
- **Context:** Unrelated global IDE plugin instructions (e.g., `structural-biology/rules/AGENTS.md`) have appeared in live ACP context despite workspace scoping. Mitigated via explicit context bundles and local approval/execution gates; plugin files remain untouched.

### TD-12 — Test Suite Coupling to Private Local Fixtures
- **Context:** Only 3 suites (`test_mock_acp.py`, `test_timeline.py`, `test_phase5.py`) run cleanly on a bare clone without private files. The remaining suites depend on excluded `raw/phase4_real_test.mp4`, `cache/segments/phase4_real_test/manifest.json`, or `projects/phase4_real_test/`.
- **Recommended Fix:** Add a shared `tests/fixtures_factory.py` generating tiny deterministic synthetic MP4/WAV/manifest fixtures in `tmp_path` and enable GitHub Actions CI.

### TD-13 — `dashboard/server.py` and `dashboard/static/app.js` Size
- **Context:** `server.py` (~92 KB) and `app.js` (~78 KB) combine all routes and UI views in single files. Works cleanly today, but splitting into Starlette sub-routers and ES modules is recommended before implementing Phases 6–10.
