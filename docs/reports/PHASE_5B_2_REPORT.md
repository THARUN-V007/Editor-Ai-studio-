# Tharun-AI-Studio — Phase 5B.2 Critical Integration Repair Report

**Title:** HTTP 405 Root-Cause Fix, Build Mismatch Guard, Canonical Proposal Counters, Historical Previews & Real Browser Acceptance  
**Status:** **`PHASE 5B.2 TECHNICALLY COMPLETE — AWAITING HUMAN WORKFLOW ACCEPTANCE`**  
**Scope Boundary:** Phase 6 NOT started. Zero new packages/frameworks/models installed. `₹0` additional spend.  
**Build Verified:** `app_version = "5B.2"`, `build_id = "3158a9..."`, port `8765` cleared of stale Phase 5B PID `4180`.

---

## 1. Exact Root Cause of HTTP 405

- A **stale pre-5B.1 Python server (PID `4180`, started `23/12/2026 19:48:52`)** was still listening on `127.0.0.1:8765`.
  - `GET http://127.0.0.1:8765/api/health` returned `{"phase": "5B"}`.
  - `GET http://127.0.0.1:8765/api/build` returned **`404 Not Found`**.
- Because `StaticFiles` is mounted at `/` and serves files **live from disk**, the user saw the new **5B.1** UI (`Apply Edit`, `Apply & Render`, `Pending: 0`, `Historical Previews (0)`).
- Clicking `Apply Edit` / `Apply & Render` sent `POST /api/projects/phase4_real_test/apply-approved` to the old **5B** backend, which lacked that route. The request fell through to `Mount("/", StaticFiles)`, which only accepts `GET`/`HEAD` → **`405 Method Not Allowed`**.
- All proposal counters showed `0` because the old **5B** backend did not return `proposal_summary`, and `app.js` silently fell back to `sum.* ?? 0` instead of computing counts from `projectData.proposals`.

---

## 2. Fixes Implemented in Phase 5B.2

1. **Stale Backend Detection & Visible Errors (`app.js`, `index.html`, `styles.css`):**
   - Added `EXPECTED_APP_VERSION = "5B.2"` and `#backendMismatchBanner` (fires if `/api/build` fails or version mismatches).
   - Added `#apiErrorBanner` displaying HTTP `4xx/5xx` errors (method, URL, status, detail) inside the dashboard.
2. **Canonical Single-Source-of-Truth Proposal Counters (`app.js`, `server.py`):**
   - `computeProposalCounts(projectData.proposals)` reconciles counts directly from the actual proposal array.
   - Added **`Engine N/A`** chip so `Pending (0) + Approved (3) + Applied (0) + Rejected (1) + Deferred (0) + Advisory (1) + Engine N/A (18) == 23`.
3. **All Historical Previews Discovered (`server.py`):**
   - Scans both `timeline/previews/*.mp4` and `visual_plan/previews/*.mp4` (all **6** real MP4s on `phase4_real_test`) with sidecar resolution/duration/size.
   - Added safe `GET /api/projects/{project_id}/media/historical/{filename}` (strict `^[a-zA-Z0-9._-]{1,128}\.mp4$` regex + path-containment check).
4. **Revision Safety & Unambiguous Actions (`server.py`, `app.js`, `index.html`):**
   - Renamed **`Apply & Render` → `Apply & Preview`**.
   - Added `expected_revision_id` stale-revision guard (returns HTTP `409`).
   - `Apply & Preview` refuses to render if approved edits are blocked (`HTTP 409`).
   - `revSwitcher` labels options `[ACTIVE]` vs `[HIST]`.
   - Added clearly disabled **`Export Final (Phase 10)`** button (no fake action).
5. **Final Video Export Specification Recorded:** Updated `ARCHITECTURE.md` and `.agents/rules/project-instructions.md` for Phase 10 (`Export Final Video` from original source media — never upscaling a 480p preview).
6. **Stale Server Stopped:** Terminated old PID `4180` on port `8765`.

---

## 3. Route-to-Control Verification Matrix

| Control | Method | Backend Endpoint | Status |
| :--- | :--- | :--- | :--- |
| Generate AI Plan | `POST` | `/api/projects/{pid}/generate-ai-plan` | Verified |
| Approve / Reject / Defer / Undo Approval | `POST` | `/api/projects/{pid}/proposals/{prop_id}/decision` | Verified (CDP + unit) |
| Apply Edit | `POST` | `/api/projects/{pid}/apply-approved` (`proposal_ids`, `expected_revision_id`) | Verified (CDP + unit) |
| Apply Approved | `POST` | `/api/projects/{pid}/apply-approved` (`expected_revision_id`) | Verified (CDP + unit) |
| Render Preview | `POST` | `/api/projects/{pid}/execute-visual-plan` | Verified (dedup + unit) |
| Apply & Preview | `POST` | `/api/projects/{pid}/apply-and-render` | Verified (CDP real render!) |
| Restore Revision | `POST` | `/api/projects/{pid}/timeline/select-revision` | Verified |
| Undo / Redo / Manual Cut / Mute / Protect | `POST` | `/api/projects/{pid}/timeline/manual` | Verified |
| Visual Inspector Save | `POST` | `/api/projects/{pid}/visual-ops/{op_id}` | Verified |
| Save Publishing Config | `POST` | `/api/projects/{pid}/publishing` | Verified |
| Import Reference | `POST` | `/api/references/import` | Verified |
| Import Asset | `POST` | `/api/assets/import` | Verified |
| Historical Previews | `GET` | `/api/projects/{pid}/media/historical/{filename}` | Verified (`206`, traversal blocked) |
| Export Final (Phase 10) | — | Disabled UI placeholder (scheduled Phase 10) | Honest placeholder |

---

## 4. Verification Evidence

### A. Deterministic Tests — `55/55 PASSED`
- `dashboard/test_phase5b1.py` (with new 5B.2 counter/historical/traversal/stale-rev assertions): **5/5**
- `test_phase5b.py`: **7/7**, `test_dashboard.py`: **8/8**, `test_phase5a.py`: **6/6**, `test_phase5.py`: **5/5**, `test_timeline.py`: **4/4**, `test_creative_director.py`: **6/6**, `test_mock_acp.py`: **8/8**, `test_hardening_48a4.py`: **6/6**.

### B. Real Headless Chrome CDP Acceptance Test — `9/9 PASSED`
1. Build badge `5B.2 · 3158a9` & `#backendMismatchBanner` hidden.
2. `phase4_real_test`: counters reconciled (`23/23`), `Historical Previews (6)`, button label **`Apply & Preview`**.
3. Screenshot saved: \docs/reports/screenshots/editor_5b2_1366x768.png\ *(Historical local artifact — intentionally excluded from the public repository)*.
4. Fixture `_tmp_cdp_5b2`: clicked `Approve` on `prop_cut_cdp` → `Approved: 1`, `Apply Edit` shown.
5. Clicked `Apply Edit` → **no HTTP 405**; receipt `app_9e743ce3 · rev_0001_78805f → rev_0002_21154f (12.00s → 10.00s)`.
6. Approved `prop_prot_cdp` (`preserve_pause`) & clicked **`Apply & Preview`** → receipt `app_9d193745 · rev_0002_21154f → rev_0003_a2e3d6 (10.00s → 10.00s)` (protected pause NOT cut!), real `480x854` `face_focused_portrait` preview job `job_e1b30e97` completed.
7. Reload persisted `Applied: 2`.
8. Duplicate `Apply Approved` returned `Applied: 0`, `skipped: 2`.
9. Stale `expected_revision_id` visibly displayed in `#apiErrorBanner` (`HTTP 409`).

### C. Raw Media & Active Project Preservation
- `raw/phase4_real_test.mp4` SHA-256 unchanged (`5e8cca82e2ff9fffce96794ac602b41b580c42c1bad7a0a0b62059ed61efa229`).
- `phase4_real_test` active revision untouched (`rev_0001_617f98 (1/6)`, `47.56s`).
