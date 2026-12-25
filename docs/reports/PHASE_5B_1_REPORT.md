# Tharun-AI-Studio — Phase 5B.1 Technical Report

**Title:** Dashboard Stabilization, Execution Transparency, Build Verification & Media Connection Reliability  
**Status:** **`PHASE 5B.1 TECHNICALLY COMPLETE — AWAITING HUMAN WORKFLOW ACCEPTANCE`**  
**Scope Boundary:** Phase 6 NOT started. Zero new packages/frameworks/AI models installed. `₹0` additional spend.  
**Build Verified:** `app_version = "5B.1"`, `build_id = "1c486d..."` (content-hashed), `asset_hash` injected into `/` HTML.

---

## 1. Root Causes Confirmed by Audit

| Symptom | Confirmed Root Cause | Fix Applied |
| :--- | :--- | :--- |
| Running build / stale UI unclear | No runtime build endpoint; static `/styles.css` & `/app.js` lacked cache-busting query strings; `/favicon.ico` returned `404`. | Added `GET /api/build`, `ASSET_HASH`/`BUILD_ID` SHA-256 digests, dynamic `GET /` injecting `?v=<ASSET_HASH>` with `Cache-Control: no-cache, must-revalidate`, SVG `/favicon.ico` (`200 OK`), topbar `#buildBadge`, and Settings build card. |
| Redundant `Approve` / `Reject` / `Defer` buttons after approval | `renderProposals()` unconditionally rendered all three buttons regardless of `derived_execution_state`. | Canonical lifecycle buttons: `pending_approval` → `Approve \| Reject \| Defer`; `approved_awaiting_execution` → `Apply Edit \| Undo Approval`; `applied` → `View in Timeline`; `rejected`/`deferred` → `Reconsider`; `advisory` → `Jump to Segment`. In-flight buttons disable during mutations. |
| Approved proposals stuck in `awaiting exec` | No explicit dashboard endpoint to apply approved timeline operations separately from rendering. | Added `POST /api/projects/{pid}/apply-approved` (accepting optional `proposal_ids`) and `POST /api/projects/{pid}/apply-and-render`, returning structured execution receipts (`request_id`, `applied_ids`, `skipped_ids`, `blocked_ids`, `source_revision_id`, `resulting_revision_id`, duration delta, `preview_status`). Marks executed proposals via `ApprovalManager.mark_executed()`. |
| `keep_opening` showed `engine N/A` | `keep_opening` was absent from `EXECUTABLE_OPS` and lacked an advisory classification. | Added `ADVISORY_OPS = frozenset({"keep_opening"})` classified as `advisory` (`Advisory Guidance`). |
| Duplicate render jobs (`9` identical in `cache/dashboard_jobs.json`) | `JobManager.submit()` had no active-workload deduplication. | Added `dedup_key` & `find_active_by_dedup_key()` in `dashboard/jobs.py`; `api_execute_visual_plan` deduplicates on `exec_vis::{pid}::{rev_id}::{cfg_hash}` (bypassable with `force_rerender=true`). |
| Mutations invisible in server logs & Jobs tab | Approval/apply/render mutations were not logged in a structured persistent ring buffer. | Created `dashboard/activity.py` (`ActivityStore`, `cache/dashboard_activity.json`), `GET /api/projects/{pid}/activity`, `[MUTATION]` stdout logs, and `Recent Activity` list inside the Jobs tab. |
| `WinError 10054` in terminal | Harmless Windows Python `asyncio` `ProactorEventLoop._call_connection_lost()` callback when Chrome aborts speculative HTTP `206` Range connections on seek/reload/switch. | **Not globally suppressed.** Confirmed zero impact on editing mutations (`[MUTATION]` logs and persisted state verified intact). |
| Missing `body` parse bug in `api_execute_visual_plan` | Pre-resume draft referenced `body.get("force_rerender")` before parsing `raw_b`. | Fixed to `raw_b = await request.body(); body = json.loads(raw_b) if raw_b else {}`. |

---

## 2. Files Created / Modified

- **Created:**
  - `dashboard/activity.py` — Thread-safe persistent mutation activity ring buffer.
  - `dashboard/test_phase5b1.py` — 5-suite deterministic Phase 5B.1 regression test.
  - `docs/reports/screenshots/editor_5b1_1366x768.png` — Real headless Chrome screenshot at `1366×768`.
  - `docs/reports/PHASE_5B_1_REPORT.md` — This report.
- **Modified:**
  - `scripts/agent_integration/approval_manager.py` — Added `"pending"` to `VALID_DECISIONS` (enables `Undo Approval` & `Reconsider`); blocks reset/revoke on already-executed proposals.
  - `scripts/launch_dashboard.py` — Startup banner with `app_version`, `build_id`, `asset_hash`, and occupied-port warning.
  - `dashboard/jobs.py` — Added `dedup_key`, `find_active_by_dedup_key()`, `stage`, and `on_done` callback.
  - `dashboard/server.py` — Added `/api/build`, dynamic cache-busted `/`, `/favicon.ico`, `/api/projects/{pid}/activity`, `/api/projects/{pid}/apply-approved`, `/api/projects/{pid}/apply-and-render`, `ADVISORY_OPS`, `dedup_key` wiring, `proposal_summary`, `historical_previews`, `ApprovalManager.mark_executed()` sync, `[MUTATION]` logs, and `body` parse fix.
  - `dashboard/static/index.html`, `styles.css`, `app.js` — Dynamic `#buildBadge`, `#liveJobBar`, simplified preview switcher (`Edited Preview`, `Original Source`, `Visual Preview`, `Historical Previews`), clickable `#timelineMarkers`, `#execSummaryBar`, 4 action buttons (`Generate AI Plan`, `Apply Approved`, `Render Preview`, `Apply & Render`), `#execReceiptBox`, canonical proposal lifecycle cards, `#activityList`, and Settings build info card.
  - `dashboard/test_dashboard.py` & `dashboard/test_phase5b.py` — Updated phase/badge assertions for `5B.1` / `#buildBadge`.

---

## 3. Verification Results

### A. Deterministic Tests — `55/55 PASSED`
- `dashboard/test_phase5b1.py`: **5/5** (`build_and_assets`, `advisory_op_classification`, `lifecycle_apply_undo_and_activity`, `job_deduplication`, `raw_media_untouched`)
- `dashboard/test_phase5b.py`: **7/7**
- `dashboard/test_dashboard.py`: **8/8**
- `scripts/visual_editing/test_phase5a.py`: **6/6**
- `scripts/visual_editing/test_phase5.py`: **5/5**
- `scripts/timeline/test_timeline.py`: **4/4**
- `scripts/creative_director/test_creative_director.py`: **6/6**
- `scripts/agent_integration/test_mock_acp.py`: **8/8**
- `scripts/agent_integration/test_hardening_48a4.py`: **6/6**

### B. Real Headless Chrome CDP Workflow Test — `7/7 PASSED`
Executed in an isolated temp Chrome profile against an ephemeral `127.0.0.1` server (zero mutation to `phase4_real_test` or `raw/`):
1. Dynamic build badge verified: `5B.1 · 1c486d`
2. `phase4_real_test` `keep_opening` rendered as **`Advisory Guidance`** (no `engine N/A`)
3. Screenshot saved: `docs/reports/screenshots/editor_5b1_1366x768.png`
4. Isolated fixture `_tmp_cdp_5b1`: clicking `Approve` removed `Approve` button and showed `Apply Edit` + `Undo Approval`
5. Full page reload preserved approved state (`Apply Edit` present, `Approve` absent)
6. Clicking `Apply Edit` displayed receipt: `Receipt app_65628800 · rev_0001_961520 → rev_0002_a15a23 (20.00s → 17.00s)` (`Applied: 1`)
7. Jobs tab displayed **2** `Recent Activity` items; **0** console errors

### C. Raw Media & Active Project Preservation
- `raw/phase4_real_test.mp4` SHA-256 unchanged: `5e8cca82e2ff9fffce96794ac602b41b580c42c1bad7a0a0b62059ed61efa229`
- `phase4_real_test` active revision untouched: `rev_0001_617f98 (1/6)`, `47.56s`, matching `854x480` preview.

---

## 4. Known Minor Observation / Next Steps
- On `phase4_real_test`, the Execution Summary Bar shows `Pending: 0 · Approved: 3 · Applied: 0 · Rejected: 1 · Deferred: 0 · Advisory: 1` while `Proposals` badge is `23` because **18** proposals have `derived_execution_state = approved_engine_unavailable` (future Phase 6–8 engines). Adding an explicit `Engine N/A` chip can be considered in a future polish pass.
- **Holding before Phase 6** until the user restarts the dashboard, manually tests the stabilized 5B.1 workflow, and explicitly accepts it.
