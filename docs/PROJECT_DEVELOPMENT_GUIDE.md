# Tharun AI Studio V1 — Complete Project Development Guide

> **Primary Developer Handover Document**  
> Captures the full architecture, phase history, technical lessons, actual API surface, test evidence, and remaining roadmap of **Tharun AI Studio V1** as preserved on GitHub.

---

## A. Project Origin and Objective

**Tharun AI Studio** was built as a local-first, zero-additional-budget AI video editing studio for the **THARUN'S TAKE** content brand on Windows.

- **Supported genres:** Narrative/storytelling & semi-podcast videos (`@kabil_an` inspiration), short daily-life vlogs (`Kisteniks` style description), and long entertainment vlogs (`VJ Sidhu Vlogs` inspiration).
- **Language challenge:** Primary narration mixes **Tamil and Tanglish** (Tamil-English code-switching), which local small Whisper models struggled to transcribe accurately.
- **Core editing principles:**
  - Speaker's face, expressions, and storytelling remain primary.
  - Non-destructive editing: `raw/` media is strictly read-only.
  - Explicit human approval required before executing creative edits.
  - Zero mandatory paid APIs or cloud rendering fees.
- **Why a dashboard architecture was initially chosen (Enhanced Plan C):** To combine prompt-driven creative planning (via Antigravity CLI/ACP) with deterministic local Python/PyAV/Remotion execution, visual timeline scrubbing, Gemini Web manual transcription handoff, and approval tracking in one standalone browser UI.

---

## B. Hardware and Environment

| Component | Development Baseline | Role |
| :--- | :--- | :--- |
| **OS** | Windows 10 / 11 | Essential (scripts use Windows paths/conventions) |
| **CPU** | Intel Core i5 13th Gen HX | Essential (decoding, segmentation, PyAV scaling) |
| **GPU** | NVIDIA RTX 4050 Laptop (6 GB VRAM) | Optional (NVENC fallback tested in Phase 4.8.10) |
| **RAM** | 16 GB | Recommended (4K decoding + Remotion render concurrency=2) |
| **Storage** | ~130 GB local editing allocation | Recommended (~1.7 GB used by venv/models/cache during V1 dev) |
| **Python** | `3.14.0` (`.venv`, `requirements-lock.txt`) | Essential (74 pinned packages) |
| **Node.js / Remotion** | Node.js + Remotion `4.0.550` (`motion-engine/`) | Optional (required only for motion-graphics template renders) |
| **FFmpeg** | External `ffmpeg.exe` on `PATH` or `~/Downloads/ffmpeg-*/` | Optional (PyAV handles core decode/encode/remux fallback) |
| **Antigravity CLI** | `agy 1.6.1` (`agy acp --stdio --sandbox`) | Optional (for live AI Creative Director prompts via Google OAuth) |

---

## C. Complete Architecture

```mermaid
flowchart TD
    subgraph Media["Read-Only Input & Analysis"]
        RAW["raw/ Source Footage"]
        SEG["segment_audio.py (Silero VAD)"]
        BAT["prepare_gemini_batches.py + validate_gemini_batches.py"]
        IMP["import_transcript.py (Source-Locked Timestamps)"]
        VIS["scripts/visual/ (Metadata, VFR, Adaptive Keyframes)"]
    end

    subgraph Intelligence["Creative Planning & Governance"]
        ACP["scripts/agent_integration/ (ACP Client, Router, QuotaGate)"]
        DIR["scripts/creative_director/ (Director, Profiles, Validator)"]
        REG["operation_registry.py (Single Source of Truth + Dedup)"]
        APP["approval_manager.py (Human Approval Ledger)"]
    end

    subgraph Execution["Deterministic Local Execution"]
        TL["scripts/timeline/ (Engine, History, Sync Verifier)"]
        AST["scripts/assets/ (Registry, Sourcing, SSRF-Safe Import)"]
        COMP["compositor.py v5.2.0 (PyAV libswscale + Moving Video)"]
        REM["remotion_runner.py + motion-engine/ (12 Templates)"]
        INC["incremental_preview.py (6s Chunk Cache + Concat)"]
    end

    subgraph UI["Local Web Dashboard (127.0.0.1:8765)"]
        API["dashboard/server.py (Starlette REST + Range Streaming)"]
        WEB["dashboard/static/ (HTML5 / CSS3 / ES6 SPA)"]
        JOBS["jobs.py (Dedup Queue) + activity.py (Mutation Log)"]
    end

    RAW --> SEG --> BAT --> IMP --> DIR
    RAW --> VIS --> DIR
    ACP --> DIR --> REG --> API
    WEB <--> API
    API --> APP
    APP --> TL --> INC
    APP --> AST --> COMP
    APP --> REM --> COMP
    COMP --> INC --> WEB
    API --> JOBS
```

**Core responsibilities:**
- **Dashboard Frontend (`dashboard/static/`):** Zero-build dark-theme SPA with 6 workspaces (`Editor`, `Transcription`, `Assets`, `References`, `Projects`, `Settings & Storage`), build-mismatch guard, visible API error banner, drag-scrub timeline with 30px `#playhead` hitbox, and user-friendly recommendation cards.
- **Dashboard Backend (`dashboard/server.py`):** Loopback-only Starlette server enforcing CSRF loopback Origin checks, regex `project_id` / preview filename validation, HTTP `Range` (`206`) streaming via `FileResponse`, and zero secret leakage.
- **Operation Capability Registry (`scripts/visual_editing/operation_registry.py`):** Single source of truth for operation metadata, friendly names, execution handlers, coordinate bases, asset requirements, semantic duplicate detection, source→edited mapping, and proposal→compositor adaptation.
- **Timeline Engine (`scripts/timeline/engine.py`):** Rational-fraction (`fractions.Fraction`) timelines separating **Original Source**, **Assembly**, and **Edited** coordinates, with ripple/gap deletion, audio mute, protected intervals, and versioned `TimelineHistory`.
- **Compositor & Incremental Cache (`compositor.py`, `incremental_preview.py`):** Native C `libswscale` scaling, smooth eased zooms, face-focused portrait crops, static/moving B-roll & meme overlays (narration preserved, asset audio muted by default), Remotion RGBA PNG-sequence compositing, and 6-second content-addressed chunk caching.
- **Asset Sourcing & Safety (`scripts/assets/`):** SHA-256 deduplicated registry (`registry.py`), Pixabay/Pexels/Wikimedia Commons search (`sourcing.py`), and SSRF-safe direct media downloader + base64 file uploader (`remote_import.py`).

---

## D. Phase-by-Phase Development History

| Phase | Objective | Key Deliverables & Verified Results |
| :--- | :--- | :--- |
| **1–3** | Environment & infra | Python 3.14 `.venv`, `motion-engine/` (Remotion 4.0.550), workspace layout, `raw/` read-only policy. |
| **4.7** | Speech segmentation & Gemini Web handoff | `segment_audio.py` (Silero VAD), `prepare_gemini_batches.py`, `validate_gemini_batches.py`, `import_transcript.py`. `11/11` segments human-approved (`₹0`). |
| **4.8 / 4.8.10 / 4.8.11** | Visual intelligence & proxy clip optimization | `scripts/visual/*`, `extract_inspection_clip.py` (`32.26s → 1.099s`), adaptive keyframe coverage gap limits (`narrative ≤5s`, `short_vlog ≤3s`, `long_vlog ≤6s`). |
| **4.8A / 4.8A.4** | Live Antigravity ACP integration & hardening | `acp_client.py`, `approval_manager.py`, `model_router.py`, `quota_manager.py`, `safe_executor.py`. Live `agy 1.6.1` verified (`14/14` suites). Known limitation: global plugin rule leakage in ACP context. |
| **4.9** | AI Creative Editing Director | `scripts/creative_director/*`, genre profiles, preference learning (soft suggestions only), conflict validator (`20/20` suites). |
| **4.10** | Non-destructive timeline execution | `scripts/timeline/*`, VFR-accurate raw PTS decoding reducing `|V-A|` discrepancy from `153.33ms` to **`0.01ms`** (`24/24` suites). |
| **4.11 / 4.11.1** | Local dashboard & timeline scrubbing | 5-tab Starlette SPA, HTTP Range `206` streaming, `b_gop15_fastdec` (`77.10ms` p95 Chrome seek), direct `#playhead` grab hitbox (`30px`, CDP verified). |
| **5 / 5A** | Visual editing, assets & Remotion templates | `scripts/assets/*`, 12 parameterized Remotion templates, `libswscale` v2 compositor (`1.99×` faster, `2.64×` lower RAM). |
| **5B** | End-to-end dashboard wizard & live ACP | 6-tab dashboard, independent publishing/composition config (`config_hash`), mandatory setup gate (`400`), live ACP `Generate AI Plan` verified (`3` pending proposals). |
| **5B.1** | Stabilization & execution transparency | `/api/build` + cache-busted HTML, canonical proposal lifecycle, `apply-approved` receipts, job dedup, `ActivityStore` (`55/55` unit + `7/7` CDP). |
| **5B.2** | HTTP 405 root-cause repair & counter sync | Root-caused `405` to stale PID `4180`, added `#backendMismatchBanner` + `#apiErrorBanner`, reconciled counters incl. `Engine N/A`, discovered all `6` historical previews (`55/55` unit + `9/9` CDP). |
| **5B.3** | Operation registry, B-roll & URL import | `operation_registry.py`, semantic duplicate detector, moving-video B-roll/PiP in `compositor.py` v5.2, SSRF-safe `remote_import.py`, friendly labels/buttons (`61/61` unit + `6/6` CDP). |
| **5B.4** | Optional assets, Pixabay & incremental cache | Fixed optional-asset `409` blocking, Pixabay adapter + Settings UI, Remotion template adapters, `incremental_preview.py` (`20.96s` cold / `0.075s` hit / `11.96s` 1-chunk), duplicate suppression (`66/66` unit + `5/5` CDP). |

---

## E. Important Technical Lessons (Confirmed Causes)

1. **Tamil/Tanglish local transcription:** Local Whisper models misrecognized code-switched Tanglish; manual Gemini Web upload/JSON import with locally locked VAD timestamps proved far more reliable at `$0`.
2. **Source A/V stream start offsets:** Mobile MP4s carried legitimate leading audio offsets (`0.073604s` / `0.099604s`). Decoding raw PTS solved sync without blindly shifting transcripts.
3. **Windows `WinError 10054`:** Harmless `asyncio` `ProactorEventLoop._call_connection_lost()` callbacks triggered when browsers abort speculative HTTP `206` Range requests during seeking/reload. Not globally suppressed; zero effect on editing mutations.
4. **HTTP `405 Method Not Allowed` (Phase 5B.2):** Caused by a stale pre-5B.1 Python server still bound to port `8765` while `StaticFiles` served updated frontend files live from disk — missing `POST` routes fell through to `StaticFiles` (`GET`/`HEAD` only). Solved with `#backendMismatchBanner` + `/api/build`.
5. **Missing visual preview `404` (Phase 5B.3):** Frontend requested `v5b_active` even when no MP4 existed for the active revision. Solved by guarding on `v5b_preview.available` and rendering a clean update prompt card.
6. **Optional missing assets blocking preview (Phase 5B.4):** Missing optional assets were mistakenly placed in `blocked_ids` instead of `waiting_for_assets`.
7. **Duplicate AI proposal accumulation:** Repeated `Generate AI Plan` calls lacked existing decision context and generated new IDs for identical operations. Solved with `annotate_semantic_duplicates()` + prompt injection + default UI duplicate hiding.
8. **PyAV lossless concat `ArgumentError` (Phase 5B.4):** Negative/non-monotonic AAC priming DTS (`-1024`) broke packet remuxing across chunks; clamping monotonically solved it (`0.075s` cache hit).

---

## F. Current Functionality Matrix

| Capability | Status | Notes |
| :--- | :--- | :--- |
| Audio segmentation & Gemini Web handoff | **User Verified** | Phase 4.7 (`11/11` segments approved) |
| Timeline cutting, trimming, undo/redo | **User Verified** | Confirmed by user after Phase 5B.2 |
| Zoom-in / zoom-out rendering quality | **User Verified** | Creatively accepted by user |
| Operation registry & duplicate detection | **Integration Tested** | `operation_registry.py` (`66/66` + CDP) |
| Optional-asset partial success | **Integration Tested** | No longer blocks preview rendering |
| Moving-video B-roll / overlay / PiP | **Unit Tested** | Verified with synthetic MP4 cutaway (narration preserved) |
| Remotion overlay rendering & caching | **Unit / Integration Tested** | 12 templates in `motion-engine/`; adapters added in 5B.4 |
| Incremental 6s preview caching | **Unit / Benchmark Tested** | `20.96s → 0.075s` hit / `11.96s` 1-chunk edit |
| SSRF-safe URL import & base64 upload | **Integration Tested** | Live external download not asserted offline |
| Wikimedia Commons search | **Implemented / Unverified Live** | No key required; offline fallback verified |
| Pixabay & Pexels API search | **Awaiting Credentials** | Settings UI & adapters built; keys not bundled |
| Live Antigravity ACP planning | **Live Verified (with caveats)** | Global plugin rule leakage remains |
| BGM / SFX / ducking / cleanup | **Deferred (Phase 6)** | Not implemented |
| Colour correction / grading | **Deferred (Phase 7)** | Not implemented |
| Animated English captions | **Deferred (Phase 8)** | Not implemented |
| Source-resolution `Export Final Video` | **Deferred (Phase 10)** | Disabled UI placeholder only |

---

## G. Folder Structure & Key Modules

- `dashboard/server.py` — Main Starlette REST API & media server (`APP_VERSION = "5B.4"`).
- `dashboard/jobs.py` — Background job queue (max 1 heavy job, `dedup_key`, cancel, `on_done`).
- `dashboard/activity.py` — Ring-buffered mutation activity log (`cache/dashboard_activity.json`).
- `dashboard/acp_service.py` — Dashboard wrapper around Antigravity ACP jobs & quota.
- `dashboard/gemini_handoff.py` — Gemini batch state & response validation importer.
- `dashboard/storage_service.py` — Cached `130 GB` storage tracker & dry-run cleanup planner.
- `dashboard/static/` — `index.html`, `styles.css`, `app.js`.
- `scripts/launch_dashboard.py` — Local launcher printing build banner & port warning.
- `scripts/segment_audio.py`, `prepare_gemini_batches.py`, `validate_gemini_batches.py`, `import_transcript.py` — Phase 4.7 audio/transcription pipeline.
- `scripts/visual/`, `analyze_video.py`, `extract_inspection_clip.py` — Phase 4.8 visual analysis.
- `scripts/agent_integration/` — ACP client, approval manager, model router, quota gate, safe executor.
- `scripts/creative_director/` — Normalizer, genre profiles, validator, preference tracker, reference intelligence.
- `scripts/timeline/` — Rational timeline engine, revision history, preview renderer, sync verifier.
- `scripts/assets/` — `registry.py`, `sourcing.py`, `remote_import.py`.
- `scripts/visual_editing/` — `operation_registry.py`, `composition.py`, `compositor.py`, `incremental_preview.py`, `remotion_runner.py`, `project_config.py`, `visual_plan.py`.
- `motion-engine/src/` — Remotion `4.0.550` root and 12 reusable templates.
- `config/` — `creator-reference-profiles.md`, `reference_style_library.json` (secrets file `local_tools.json` excluded).
- `docs/reports/` — All phase technical reports (`PHASE_4_9` through `PHASE_5B_4`).

---

## H. Registered Backend API Endpoints (`dashboard/server.py`)

| Method | Path | Purpose |
| :--- | :--- | :--- |
| `GET` | `/`, `/favicon.ico`, `/api/build`, `/api/health` | Cache-busted SPA, SVG icon, build identity & health |
| `GET` / `POST` | `/api/projects` | List / create projects |
| `GET` | `/api/projects/{pid}` | Full hydrated project payload |
| `POST` | `/api/projects/{pid}/import-media` | Reference-based media import (probed via PyAV) |
| `GET` | `/api/projects/{pid}/media/source`, `/draft_preview`, `/preview/{key}`, `/visual/{variant}`, `/historical/{filename}` | HTTP `Range` (`206`) media streaming (strict path validation) |
| `POST` | `/api/projects/{pid}/proposals/{prop_id}/decision` | Record human decision (`approved`/`rejected`/`deferred`/`pending`) |
| `POST` | `/api/projects/{pid}/proposals/group-decision` | Grouped decision update |
| `POST` | `/api/projects/{pid}/apply-approved`, `/apply-and-render` | Apply eligible timeline/visual ops (+ optional preview render) |
| `POST` | `/api/projects/{pid}/timeline/manual`, `/timeline/select-revision` | Undo/redo/cut/mute/protect & explicit revision restore |
| `GET` / `POST` | `/api/projects/{pid}/publishing` | Read/save independent publishing & composition config |
| `POST` | `/api/projects/{pid}/generate-ai-plan`, `/prompt` | Smart prompt router & live ACP planning job |
| `GET` / `POST` | `/api/projects/{pid}/visual-plan`, `/visual-ops/{op_id}`, `/execute-visual-plan` | Active visual plan, local overrides & incremental preview render |
| `GET` / `POST` | `/api/jobs`, `/api/jobs/{job_id}/cancel` | Job queue & cancellation |
| `GET` | `/api/projects/{pid}/activity`, `/api/operation-registry` | Mutation log & central capability registry |
| `GET` / `POST` | `/api/assets`, `/api/assets/import`, `/search`, `/import-url`, `/upload` | Asset registry, search, SSRF-safe URL import & base64 upload |
| `POST` | `/api/projects/{pid}/assets/bind` | Bind asset to a missing-asset proposal |
| `GET` / `POST` | `/api/providers`, `/api/providers/{provider}/key`, `/test` | Masked stock provider status, key save & test |
| `GET` / `POST` | `/api/references`, `/prompt`, `/import`, `/api/trends` | Reference profiles & 7-day trend cache |
| `GET` / `POST` | `/api/storage`, `/settings`, `/cleanup-plan`, `/api/quota` | Storage usage, dry-run cleanup & ACP quota |

Security: binds strictly to `127.0.0.1:8765`, blocks non-loopback `Origin` on state-changing requests (`403`), regex-validates IDs/filenames, and blocks raw-media writes.

---

## I. Fresh Installation & Reproduction

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
cd motion-engine && npm ci && cd ..   # optional (for Remotion renders)
Copy-Item .env.example .env            # optional (stock API keys)
.venv\Scripts\python.exe scripts\launch_dashboard.py
```

Running self-contained tests (no private footage required):
```powershell
.venv\Scripts\python.exe scripts\agent_integration\test_mock_acp.py
.venv\Scripts\python.exe scripts\agent_integration\test_hardening_48a4.py
.venv\Scripts\python.exe scripts\timeline\test_timeline.py
.venv\Scripts\python.exe scripts\visual_editing\test_phase5.py
```

Tests referencing excluded private footage (`raw/phase4_real_test.mp4`, `projects/phase4_real_test/`): `dashboard/test_dashboard.py`, `dashboard/test_phase5b*.py`, `scripts/visual_editing/test_phase5a.py`, `scripts/creative_director/test_creative_director.py`. Supply a local 1080p/4K MP4 at `raw/phase4_real_test.mp4` or adapt fixture paths to run them.

---

## J. Verified Testing & Benchmark History

- **Final local regression run (Phase 5B.4):** **`66/66` deterministic tests passed** + **`5/5` real headless Chrome CDP tests passed**.
- **Incremental preview benchmark (`12s`, `480×270`, 15fps, `2×6s` chunks):**
  - Cold full render: `20.96s` (`rendered=2, reused=0`)
  - Unchanged re-request: `0.075s` (`cache_hit=True, reused=2, rendered=0`)
  - 1-chunk zoom edit: `11.96s` (`reused=1, rendered=1`)
- **Proxy extraction (Phase 4.8.10):** `32.26s → 1.099s` (5s 480p proxy from 4K source).
- **Timeline sync (Phase 4.10):** `|V-A|` error reduced from `153.33ms` to `0.01ms`.
- **Dashboard Range streaming (Phase 4.11.1):** `77.10ms` p95 Chrome seek latency on GOP-15 preview.

---

## K. Remaining Development Roadmap (Not Implemented in V1)

1. Live Pixabay/Pexels key verification (user-supplied credentials).
2. Full Remotion end-to-end dashboard render verification on a real user-approved graphic.
3. **Phase 6:** Audio cleanup, noise reduction, BGM, contextual SFX, and automatic ducking.
4. **Phase 7:** Colour correction and grading.
5. **Phase 8:** Animated English captions (generated only after final edited timeline approval).
6. **Phase 9:** Desktop packaging / React migration (if desired) and production timeline polish.
7. **Phase 10:** Full **source-resolution `Export Final Video`** (H.264/H.265, never upscaling 480p previews) and verified post-export cloud archive/cleanup.

---

## L. Future Developer Handover

- **Best components to reuse directly:** `scripts/timeline/`, `scripts/visual_editing/operation_registry.py`, `compositor.py`, `incremental_preview.py`, `scripts/assets/`, `scripts/agent_integration/approval_manager.py`, and `motion-engine/src/templates/`.
- **Components worth refactoring if continuing V1:** Split `dashboard/server.py` (~1,800 lines) into FastAPI/Starlette routers, and move `dashboard/static/app.js` (~1,600 lines) to TypeScript/React if adding complex multi-track UI.
- **Known architectural risks:** Global Antigravity plugin rule leakage in ACP context; harmless Windows `WinError 10054` callbacks; hard dependency on local `agy` CLI for live ACP.

---

## M. V1 Development Freeze

Active development of the dashboard-based **Tharun AI Studio V1** is frozen here as a clean reference archive. The original creator intends to explore a separate, simplified prompt-driven editing workflow independently.
