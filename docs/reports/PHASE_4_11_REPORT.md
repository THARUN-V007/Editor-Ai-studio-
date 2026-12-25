# Phase 4.11 Report — Minimal Functional Local Dashboard (Finalization)

**Date:** 2026-12-23  
**Status:** **Completed (Backend, Live ACP, Regressions & UI Rectification Verified)** — Interactive Chrome screenshot verification **blocked** (Chrome remote debugging not enabled; `playwright`/`selenium` not installed).  
**Budget Impact:** `₹0` additional software/API spend (zero new packages installed; `motion-engine/` untouched).  
**Launch Command:** `.venv\Scripts\python.exe scripts/launch_dashboard.py`  
**URL:** `http://127.0.0.1:8765` (loopback only; stop with `Ctrl+C`)

---

## 1. Root Causes Identified from Screenshot Review

| # | Observed Bug | Verified Root Cause | Fix Applied |
| :--- | :--- | :--- | :--- |
| 1 | Preview `41.8s` vs timeline `0.0–47.6s` | `timeline_history.json` had `current_index: 0` (`rev_0001_617f98`, `47.5587s`) after manual Undo during user testing, overwriting `edited_timeline.json` while cached preview MP4 was from `rev_0002_7217a0` (`41.8s`). Also `app.js` labeled segments using `source_in_seconds–source_out_seconds` instead of edited range. | Restored `phase4_real_test` `current_index: 1` (`rev_0002_7217a0`, `41.8s`) while preserving all `6` revisions in history; updated UI to show edited range first + source range clearly, and added `#previewMismatchBanner`. |
| 2 | Revision showed `rev_0001_617f98` instead of `rev_0002_7217a0` | Same `current_index: 0` state in `timeline_history.json`. | Restored `current_index: 1` and synced `edited_timeline.json` to `rev_0002_7217a0`. Header now shows `rev_0002_7217a0 (2/6)` and `committed` state badge. |
| 3 | `00:00.000 / 00:00.000` despite loaded video | `app.js` only updated `#timeDisplay` inside `ontimeupdate`, ignoring `loadedmetadata`, `durationchange`, `seeked`, and `ended`. | Bound `loadedmetadata`, `durationchange`, `seeked`, `ended`, `play`, `pause` to `syncPlayheadAndTime()`. |
| 4 | Laggy/inconsistent playhead & playback resets | `updateVideoSource()` reassigned `v.src` on **every** `loadProject()` call (even approvals/job polls); playhead used ~4 Hz `ontimeupdate`; timeline DOM rebuilt unnecessarily; no drag scrubbing or seek coalescing. | Guarded `v.src` behind `loadedMediaKey` so playback never resets on unrelated updates; switched playhead to `requestAnimationFrame` only while playing; added pointer-drag scrubbing with latest-position-wins seek coalescing (`video.seeking` guard) + zoom slider + horizontal scroll. |
| 5 | Source showed `30fps` despite VFR | `source_inventory.json` had `"is_vfr_indicator": true`, which `app.js` ignored. | Displayed explicit `VFR` / `CFR` indicator in both preview metadata and Projects view. |
| 6 | Left panel overflow & cramped Gemini prompt | All workflows were packed into a 270px left column with inline `onclick="copyText(...)"` quoting risks. | Reorganized into 5 focused top-level workspaces (`Editor`, `Transcription`, `Assets`, `Projects`, `Settings & Storage`) with safe `data-*` event delegation and collapsible prompt preview. |
| 7 | `api_import_media` signature mismatch | Called `build_source_entry(target, REPO_ROOT)` without required `source_sha256` / `duration_s`. | Added PyAV (`av.open`) probing + SHA-256 hashing before calling `build_source_entry(...)` (caught by updated E2E suite 5). |
| 8 | Live ACP `Malformed JSON` / empty reply | During `session/load`, `agy acp 1.6.1` emits `user_message_chunk`, `agent_thought_chunk`, `tool_call`, etc. Collecting non-thought updates mixed echoed prompt text with `agent_message_chunk`. | Filtered `_on_update` strictly to `utype == "agent_message_chunk"` and cleared `chunks` right before `client.prompt(...)`. |

---

## 2. Live ACP Integration & Acceptance Test Evidence

- **Module:** `dashboard/acp_service.py` reuses `ACPClient`, `build_project_context_bundle`, `is_session_context_compatible`, `route_task`, `QuotaGate`, `ProjectSessionStore`, `validate_proposals_payload`, and `ApprovalManager`.
- **Disposable Test Project:** `_live_acp_test` (removed cleanly after test; `phase4_real_test` untouched).
- **Prompt:** `"Analyze the opening five seconds and recommend one useful non-destructive editing change. Do not execute any edits."`
- **Live Result (`task-671`, `22s`):**
  - `routed_to`: `live_acp`
  - `model_selected`: `gemini-helium-medium`
  - `session_id`: `d997bb75-b4e8-402b-8837-f084ce2436be` (**`reused_session: true`**)
  - `valid`: **`true`**, `validation_errors`: **`[]`**
  - `accepted_proposal_ids`: **`["prop_acp_001"]`** (`exclude_transcription`, `0.0–3.0s`, `approval_status: "pending"`, `origin: "live_acp"`, `parameters: {"preserve_media": true, "preserve_av_offset": true, "reason_code": "opening_preroll_countdown"}`)
  - **Quota (`agy usage --json`):** `0.746869 → 0.746442` (`≈0.043%` consumed on that call).
  - **`PERSISTENCE_RELOAD_CHECK: PASS`** (new `ACPPromptService` instance reloaded both prompt history and persisted pending proposal).
  - Zero editing operations executed automatically.

*(Note: During initial debugging of `acp_service.py`, two earlier live calls `task-647` and `task-662` failed validation cleanly without persisting invalid proposals — leading directly to the `agent_message_chunk` fix. Combined quota delta across debugging + final pass: `0.750089 → 0.746442` ≈ `0.36%`.)*

---

## 3. Performance Before vs. After

| Metric | Before | After |
| :--- | :--- | :--- |
| `/api/storage` cold scan | `>10s` (TimeoutError) | **`0.255s`** (`os.scandir` + pruned `os.walk`) |
| `/api/storage` cached read | N/A | **`0.012s`** (15s TTL cache) |
| Playhead update driver | `ontimeupdate` (~4 Hz) | **`requestAnimationFrame`** (only while playing) |
| Video element resets on approve/poll | Every `loadProject()` call | **0** (`loadedMediaKey` guard) |
| Job polling | Manual refresh / timeout | Bounded `1.5s` polling; **auto-stops when idle** |
| Timeline scrubbing | Click-only | Pointer-drag + latest-wins `video.seeking` coalescing |
| Stale async response protection | None | `loadToken` guard discards outdated fetches |

---

## 4. Test & Verification Results

- **Dashboard E2E (`dashboard/test_dashboard.py` — `8/8` PASSED):** tabbed UI & `/api/health` (`phase: "4.11-final"`), real `phase4_real_test` (`rev_0002_7217a0`, `41.8s`, `preview match=True`, `VFR=True`), HTTP `Range` (`206`), CSRF `403` + traversal block, project create + `import-media` + deterministic local (`0` tokens) + mock ACP job lifecycle & prompt history, Gemini handoff validation, storage cold/cached + dry-run (`eligible=85`, `0 raw/`), `JobManager` persistence.
- **Regressions (`24/24` PASSED, `0` live AI quota):** `test_timeline.py` (`4/4`), `test_creative_director.py` (`6/6`), `test_mock_acp.py` (`8/8`), `test_hardening_48a4.py` (`6/6`).
- **Syntax (`py_compile`):** All 6 Python dashboard/launcher modules exited `0`.
- **Total Deterministic Suites:** **`32/32` passed** + **1 live ACP acceptance test passed**.
- **Raw Footage Integrity:** `raw/phase4_real_test.mp4` SHA-256 = `5e8cca82e2ff9fffce96794ac602b41b580c42c1bad7a0a0b62059ed61efa229` (unchanged).
- **Automated Interactive Browser Test:** **Blocked** — `browser` subagent could not connect to Chrome (`DevToolsActivePort` missing at `<USER_HOME>\AppData\Local\Google\Chrome\User Data\DevToolsActivePort`). Neither `playwright` nor `selenium` is installed in `.venv`. HTTP/API tests are **not** claimed as visual browser verification.

---

## 5. Files Changed

- **Created:** `dashboard/acp_service.py` (live/mock ACP job integration reusing `scripts/agent_integration/`).
- **Updated:** `dashboard/server.py`, `dashboard/storage_service.py`, `dashboard/test_dashboard.py`, `dashboard/static/{index.html,styles.css,app.js}`, `projects/phase4_real_test/timeline/{timeline_history.json,edited_timeline.json}` (restored `current_index: 1` → `rev_0002_7217a0`, all 6 revisions preserved), `ARCHITECTURE.md`, `docs/PROJECT_STATUS.md`, `.agents/rules/project-instructions.md`, `docs/reports/PHASE_4_11_REPORT.md`.

---

## 6. Stabilization Addendum (2026-12-23)

### A. Python Import Diagnostics (Root Cause & Fix)
- **Root Cause:** All 7 `agent_integration.*` imports resolved at runtime under `.venv\Scripts\python.exe` (`ALL_7_IMPORTS_OK`, `ACP_SERVICE_IMPORT_OK`), but there was no `pyrightconfig.json` or `.vscode/settings.json` declaring `scripts/` as a static-analysis import root.
- **Fix:** Added portable workspace-relative [pyrightconfig.json](../../pyrightconfig.json) (`extraPaths: ["scripts"]`, `venv: ".venv"`) and \.vscode/settings.json\ *(Historical local artifact — intentionally excluded from the public repository)* (`python.defaultInterpreterPath`, `python.analysis.extraPaths`). Zero `type: ignore` hacks, zero duplicate modules, zero diagnostic suppression.
- **Runtime Portability:** Replaced hardcoded `DEFAULT_AGY_PATH` in `dashboard/acp_service.py` with `find_agy_executable()` checking `THARUN_STUDIO_AGY_EXE`, optional `config/local_tools.json`, `PATH`, and `Path.home()`-relative default install paths.

### B. Operation Semantics Check (`prop_acp_001`)
- `exclude_transcription` is listed in `ALLOWED_OPERATIONS` and **excluded** from `CUT_LIKE_OPERATIONS` (`frozenset({"remove_video_audio"})`). It is an analysis/transcription-stage metadata directive (preserving video/audio intact), not a timeline cut. `scripts/timeline/engine.py` does not implement it as a timeline mutation op.

### C. Git / Source Control Finding
- Root `Tharun-AI-Studio/` is **not** a git repository (`fatal: not a git repository`). The IDE's ~526 source-control changes originate from the nested **`motion-engine/.git`** repo (`Test-Path motion-engine/.git` = `True`). Added a clean root [.gitignore](../../.gitignore) for reproducible generated artifacts without touching `motion-engine/.git` or deleting any files.

### D. Isolated Headless Chrome Verification (Screenshots Captured)
- Ran `chrome.exe --headless=new` with an isolated temporary `--user-data-dir` (zero user profile touched) against `http://127.0.0.1:8767/`.
- **Screenshots:** `docs/reports/screenshots/editor_1366x768.png` (`87,455` B), `docs/reports/screenshots/editor_1920x1080.png` (`120,592` B).
- **Hydrated DOM Verified:** `#revBadge` = `rev_0002_7217a0 (2/6)`, `#stateBadge` = `committed`, `#tlDurationBadge` = `41.80s`, `#tlSourceDurationNote` = `Source: 47.56s`, `#timeDisplay` = `00:00.000 / 00:41.800`, `#propCount` = `16`, `#previewMismatchBanner` = `hidden`, `batch_001` & `VFR` hydrated.
- **Visual Review (`editor_1366x768.png`):** Clean 5-tab dark layout, zero horizontal overflow, readable proposals with collapsible details. Minor cosmetic notes: `0s` ruler tick slightly clipped at left edge; default bright OS scrollbar in proposals pane.

### E. Final Integrity & Regression Check
- **Real project `phase4_real_test`:** `rev_0002_7217a0` (`idx: 1/6`), `41.8s`, `prot: 1`, `3` approved / `13` pending, `raw/phase4_real_test.mp4` SHA-256 = `5e8cca82e2ff9fffce96794ac602b41b580c42c1bad7a0a0b62059ed61efa229` (unchanged).
- **Regressions:** **`32/32` passed** (`8/8` dashboard with storage `cold=0.223s` / `cached=0.001s`, `4/4` timeline, `6/6` creative_director, `8/8` mock_acp, `6/6` hardening_48a4).

### F. Timeline Interaction & Streaming Fix Addendum (2026-12-23)
- **WinError 10054 Root Cause:** Reproduced directly with Chrome headless cancelling in-flight HTTP `206` requests during page shutdown (`_ProactorBasePipeTransport._call_connection_lost` → `self._sock.shutdown`). Confirmed harmless Windows `asyncio` `ProactorEventLoop` client-disconnect noise — **not** globally suppressed and **not** a streaming defect.
- **Media Streaming:** Replaced custom `StreamingResponse` generator with Starlette's native `FileResponse` (built-in `Range`/`206`/`416`/`ETag`/`Accept-Ranges: bytes` + safe file-handle closing). Stress check: **`10/10` rapid `206` requests in `0.068s`** (`6.8ms` avg); invalid Range → **`416`**.
- **Timeline Zoom & Scrubbing:** Replaced percentage width with pixel-based `.tl-inner` sizing + **Fit (`1.0x`)** button (`1.0x–8.0x`), preserving playhead viewport anchor on zoom; fixed clipped `0s` and end ruler ticks (`.tl-tick.first` / `.tl-tick.last`); cached `scrubRect` on `pointerdown` (zero reflow per move), `rAF` visual updates, `85ms` seek throttling + `video.seeking` guard, and precise final seek on `pointerup`/`pointercancel`.
- **Anti-Reload Guard:** Keyed `loadedMediaKey` by `project_id + mediaMode + (preview.cache_key || revision_id)` so approvals/polling never reload unchanged video.
- **Approval vs. Execution Status:** Added derived `derived_execution_state` (`applied`, `approved_awaiting_execution`, `approved_engine_unavailable`, `pending_approval`, `rejected`, `deferred`) without altering existing audit history. On `phase4_real_test`: `prop_001`/`prop_003`/`prop_004` show **`applied`** (`engine_ok=True`); user-approved deferred ops (e.g., `prop_005`, `prop_013`) show **`approved_engine_unavailable` (`engine N/A`)**.
- **Layout Polish:** Dark-themed scrollbars (`scrollbar-color`, `::-webkit-scrollbar`), taller `72px` timeline track, wrapping right-panel toolbar.
- **Screenshot Verified:** \docs/reports/screenshots/editor_1366x768_fixed.png\ *(Historical local artifact — intentionally excluded from the public repository)* (`91,349` B) + DOM verified `tlFitBtn`, `tl-tick first/last`, `applied`, and `deferred engine` badges.
- **Regressions:** **`32/32` passed** (`8/8` dashboard, `4/4` timeline, `6/6` creative_director, `8/8` mock_acp, `6/6` hardening_48a4).

### G. Remaining Limitations
1. Harmless `WinError 10054` logs still appear on Windows `ProactorEventLoop` when a browser aborts an in-flight Range request (left unsuppressed per policy).
2. Live CDP automated pointer-drag event playback remains deferred (DevTools remote debugging disabled; Playwright/Selenium not installed); headless Chrome verified DOM + layout rendering.
3. Global plugin rule leakage (`structural-biology/rules/AGENTS.md`) remains mitigated by `context_bundle.py`.
4. Phase 5–10 engines remain deferred.

