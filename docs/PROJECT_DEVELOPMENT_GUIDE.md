# Tharun AI Studio V1 — Master Project Development Guide

> **Authoritative Developer Handover Document for Tharun AI Studio V1.**  
> Companion documents: [V1_IMPLEMENTATION_ROADMAP.md](V1_IMPLEMENTATION_ROADMAP.md) · [V1_TECHNICAL_DEBT.md](V1_TECHNICAL_DEBT.md) · [PROJECT_STATUS.md](PROJECT_STATUS.md) · [ARCHITECTURE.md](../ARCHITECTURE.md)

---

## A. Project Origin, Vision & Permanent Requirements

**Tharun AI Studio V1** is a local-first, AI-assisted standalone video editing application with an interactive dashboard built for the **THARUN'S TAKE** content brand on Windows.

- **Supported Content:** Narrative/storytelling & semi-podcast videos (`@kabil_an` inspiration), short daily-life vlogs (`Kisteniks` description), and long entertainment vlogs (`VJ Sidhu Vlogs` inspiration).
- **Language:** Tamil/Tanglish narration (with occasional English/Hindi), transcribed via Silero VAD + manual **Gemini Web** upload/JSON import.
- **Media Formats & Project Size:** Typical raw footage **5–15 minutes** (longer vlogs & multi-clip projects supported); landscape & portrait input; `4K30`, `1080p30`, `1080p60`, and VFR mobile MP4s.
- **Content Production Target (Flexible):** Target **~4–5 short-form videos + 1 long-form video** per editing cycle where story quality permits — not a mandatory quota and distinct from exporting multiple aspect ratios. Each output has its own approved timeline, publishing config, composition, captions (where enabled), and export validation.
- **Batch & Multi-Output Design:** Reuse validated transcripts/visual analysis and permitted asset caches across related outputs; maintain independent timelines/approvals; avoid duplicated AI calls; queue renders within `130 GB` local storage / `16 GB` RAM / `RTX 4050` limits; preserve project isolation and track verified outputs.
- **Zero-Additional-Budget Constraint:** No mandatory paid APIs or cloud rendering fees.
- **Permanent Creative Rules:**
  - Speaker's face, expressions, personality, and storytelling remain primary.
  - Naturally human-directed pacing; no mandatory brand backgrounds, repetitive text boxes, forced lower thirds, or fixed effect quotas.
  - Motivated zooms/reframes/cutaways preserving story meaning, emotional pauses, and good original backgrounds.
  - Cover unsuitable visual moments with contextual full-screen visuals while keeping meaningful narration intact.
- **Creator References & Trend Intelligence:**
  - `@kabil_an` URL is honestly recorded as `inaccessible_url_not_downloaded` (never claimed watched).
  - `Kisteniks` and `VJ Sidhu Vlogs` are based on user descriptions only.
  - Trend cache refreshes approximately every **7 days** (or user-requested), reusing cached findings without continuous scraping.
- **Publishing & Composition:** Always ask **publishing destination** first, then **composition mode** independently (preserve original, centered landscape in portrait, face-focused portrait, split layout, AI-adaptive, custom). Never stretch or crop faces; never auto-render all aspect ratios.
- **Assets & Factual Integrity:** Search permitted providers (`Pixabay`, `Pexels`, `Wikimedia Commons`), track provenance/licensing, strictly separate factual evidence from illustrative visuals, allow URL paste & local upload, and never let optional missing assets block valid previews.

### End-to-End V1 User Journey

```mermaid
flowchart LR
    OPEN["Open Local Dashboard"] --> PROJ["Create Project & Import Media (raw/ RO)"]
    PROJ --> PUB["Choose Destination & Composition"]
    PUB --> TR["Segment Audio & Gemini Web Transcription"]
    TR --> PLAN["AI Creative Planning (Antigravity ACP)"]
    PLAN --> REV["Human Review & Asset Sourcing"]
    REV --> APPLY["Apply Approved Edits (Non-Destructive)"]
    APPLY --> PREV["Unified Current Edit Preview (Incremental)"]
    PREV --> POLISH["Phases 6-8 (Planned): Audio, Color, Captions"]
    POLISH --> EXP["Phase 10 (Planned): Source-Res Final Export"]
```

---

## B. Hardware & Environment

| Component | Baseline | Essential / Optional |
| :--- | :--- | :--- |
| **OS** | Windows 10 / 11 | Essential |
| **CPU** | Intel Core i5 13th Gen HX | Essential |
| **GPU** | NVIDIA RTX 4050 Laptop (6 GB VRAM) | Optional (NVENC fallback) |
| **RAM** | 16 GB | Recommended |
| **Storage** | ~130 GB local allocation (`~5 TB` cloud archive planned) | Recommended |
| **Python** | `3.14.0` (`.venv`, 74 pinned packages in `requirements-lock.txt`) | Essential |
| **Node.js / Remotion** | Remotion `4.0.550` (`motion-engine/`) | Optional (motion graphics) |
| **FFmpeg** | `ffmpeg.exe` on `PATH` or `~/Downloads/ffmpeg-*/` | Optional (PyAV fallback) |
| **Antigravity CLI** | `agy 1.6.1` (`agy acp --stdio --sandbox`) | Optional (live ACP prompts) |

---

## C. Complete Architecture & Module Responsibilities

```mermaid
flowchart TD
    RAW["raw/ Read-Only Media"] --> SEG["segment_audio.py + Gemini Web Batching"]
    RAW --> VIS["scripts/visual/ (Metadata, VFR, Adaptive Keyframes)"]
    SEG --> DIR["scripts/creative_director/ + Antigravity ACP"]
    VIS --> DIR
    DIR --> REG["operation_registry.py (Single Source of Truth)"]
    REG --> API["dashboard/server.py (Starlette REST + 206 Range)"]
    WEB["dashboard/static/ (Zero-Build SPA)"] <--> API
    API --> APPR["approval_manager.py (Human Ledger)"]
    APPR --> TL["scripts/timeline/ (Rational Engine + History)"]
    APPR --> AST["scripts/assets/ (Registry, Sourcing, SSRF Import)"]
    APPR --> REM["remotion_runner.py + motion-engine/ (12 Templates)"]
    TL --> COMP["compositor.py v5.2.0 (PyAV libswscale + Video B-Roll)"]
    AST --> COMP
    REM --> COMP
    COMP --> INC["incremental_preview.py (6s Chunk Cache)"]
    INC --> WEB
```

Key directories:
- `dashboard/` — `server.py`, `jobs.py`, `activity.py`, `acp_service.py`, `gemini_handoff.py`, `storage_service.py`, `static/{index.html,styles.css,app.js}`.
- `scripts/launch_dashboard.py` — Local launcher printing build ID & port conflict warning.
- `scripts/segment_audio.py`, `prepare_gemini_batches.py`, `validate_gemini_batches.py`, `import_transcript.py` — Phase 4.7 transcription pipeline.
- `scripts/visual/`, `analyze_video.py`, `extract_inspection_clip.py` — Phase 4.8 visual intelligence.
- `scripts/agent_integration/` — ACP client, approval manager, context bundle, model router, quota gate, safe executor, session store.
- `scripts/creative_director/` — Director, normalizer, validator, genre profiles, preference tracker, reference intelligence.
- `scripts/timeline/` — Rational timeline engine, versioned history, preview renderer, sync verifier.
- `scripts/assets/` — `registry.py`, `sourcing.py`, `remote_import.py`.
- `scripts/visual_editing/` — `operation_registry.py`, `composition.py`, `compositor.py`, `incremental_preview.py`, `remotion_runner.py`, `project_config.py`, `visual_plan.py`.
- `motion-engine/src/` — Remotion `4.0.550` root & 12 parameterized templates.

---

## D. Toolchain Responsibility Matrix

| Tool | Purpose | Status | Essential? | Fallback | Cost |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Python 3.14** | Core orchestration, API, validation | Implemented | Essential | — | ₹0 |
| **PyAV 19.1.0** | Decode/encode, `libswscale`, packet concat | Implemented | Essential | FFmpeg CLI | ₹0 |
| **FFmpeg** | Fast concat / proxy acceleration | Optional | Optional | PyAV | ₹0 |
| **OpenCV / NumPy / Pillow** | Frame stats, masks, image overlays | Implemented | Essential | — | ₹0 |
| **Silero VAD (`faster-whisper`)** | Speech segmentation (no ASR model loaded) | Implemented | Essential | Manual bounds | ₹0 |
| **Gemini Web** | Primary Tamil/Tanglish transcription | User Verified | Essential | Manual JSON | ₹0 |
| **Antigravity CLI / ACP** | Live AI Creative Director prompts | Live Verified | Optional | Manual IDE | Existing plan |
| **Starlette / Uvicorn** | Local REST & Range server (`127.0.0.1:8765`) | Implemented | Essential | — | ₹0 |
| **Native HTML/CSS/JS** | Dashboard SPA (zero build step) | Implemented | Essential | — | ₹0 |
| **Remotion 4.0.550** | Transparent motion-graphic PNG sequences | Unit/Int Tested | Optional | PyAV zooms | ₹0 |
| **Pixabay / Pexels** | Illustrative stock search | Awaiting Keys | Optional | Manual URL/upload | ₹0 free tier |
| **Wikimedia Commons** | Factual imagery (no key) | Implemented | Optional | Manual URL/upload | ₹0 |
| **Reanimate / HyperFrames** | Evaluation candidates only | Not Installed | Optional Eval | Remotion/PyAV | — |

---

## E. Phase-by-Phase Development History (Summary)

| Phase | Highlights |
| :--- | :--- |
| **1–3** | Python 3.14 `.venv`, `motion-engine/` Remotion `4.0.550`, read-only `raw/` policy. |
| **4.7** | VAD segmentation + batched Gemini Web manual handoff + strict merge (`11/11` approved). |
| **4.8 / 4.8.10 / 4.8.11** | Adaptive keyframes, gap limits (`5s`/`3s`/`6s`), proxy extraction (`32.26s → 1.099s`). |
| **4.8A / 4.8A.4** | Live `agy 1.6.1` ACP integration, approvals, routing, quota gate (`14/14` suites). |
| **4.9** | Creative Director, genre profiles, conflict checks (`20/20` suites). |
| **4.10** | Rational non-destructive timeline, VFR raw-PTS sync (`|V-A|`: `153.33ms → 0.01ms`). |
| **4.11 / 4.11.1** | 5-tab dashboard, HTTP `206` Range streaming, `30px` `#playhead` hitbox (`77.10ms` p95 seek). |
| **5 / 5A** | Asset registry, 12 Remotion templates, `libswscale` v2 compositor (`1.99×` faster). |
| **5B** | 6-tab dashboard, independent publishing/composition config, live ACP `Generate AI Plan`. |
| **5B.1–5B.2** | `/api/build`, mismatch guard, HTTP `405` stale-PID root-cause fix, canonical counters, receipts. |
| **5B.3** | Central `operation_registry.py`, duplicate detection, moving-video B-roll, SSRF-safe URL import. |
| **5B.4** | Optional-asset partial success, Pixabay adapter + Settings UI, Remotion adapters, 6s incremental cache (`20.96s → 0.075s` hit / `11.96s` 1-chunk), duplicate suppression. |

Full historical evidence resides in [docs/reports/](reports/).

---

## F. Current Functionality Classification (7-Level Scale)

| Feature | Classification |
| :--- | :--- |
| Audio segmentation & Gemini Web handoff (4.7) | **1. Implemented and human-verified** |
| Timeline cutting, trimming, undo/redo (4.10/5B.2) | **1. Implemented and human-verified** |
| Zoom-in / zoom-out rendering quality (5A/5B.2) | **1. Implemented and human-verified** |
| Live Antigravity ACP planning (4.8A/5B) | **2. Implemented and live integration-tested** |
| Operation registry, duplicate suppression, receipts (5B.3/5B.4) | **3. Implemented and deterministic-test verified** |
| Moving-video B-roll / PiP / overlay compositing (5B.3) | **3. Implemented and deterministic-test verified** |
| Incremental 6s chunk preview cache (5B.4) | **3. Implemented and deterministic-test verified** *(see `TD-01`–`TD-05`)* |
| Remotion overlay adapters (`AnimatedTextEmphasis`, `QuoteReveal`, `LowerThird`) | **3. Implemented and deterministic-test verified** |
| Pixabay & Pexels stock API search | **4. Implemented but awaiting configuration** |
| Wikimedia Commons live search & SSRF URL import | **5. Implemented but partially verified** *(live net unverified offline)* |
| Creator reference frame verification & live trends | **6. Known defective or incomplete** *(see `TD-06`, `TD-07`)* |
| Multi-clip visual execution & gap chunking | **6. Known defective or incomplete** *(see `TD-01`, `TD-03`)* |
| Phase 6 (Audio), 7 (Colour), 8 (Captions), 9 (Prod UI), 10 (Final Export) | **7. Planned but not implemented** |

---

## G. Registered Backend API Endpoints (`dashboard/server.py`)

Verified directly against `routes = [...]` in `dashboard/server.py`:
- **System:** `GET /`, `GET /favicon.ico`, `GET /api/build`, `GET /api/health`, `GET /api/quota`, `GET /api/operation-registry`
- **Projects:** `GET/POST /api/projects`, `GET /api/projects/{pid}`, `POST /api/projects/{pid}/import-media`, `GET/POST /api/projects/{pid}/publishing`
- **Media:** `GET /api/projects/{pid}/media/{kind}`, `/media/preview/{cache_key}`, `/media/visual/{variant}`, `/media/historical/{filename}`
- **Proposals & Execution:** `POST /api/projects/{pid}/proposals/{proposal_id}/decision`, `/proposals/group-decision`, `/apply-approved`, `/apply-and-render`, `/generate-ai-plan`, `/prompt`, `GET /prompt-history`
- **Timeline & Visual Plan:** `POST /api/projects/{pid}/timeline/manual`, `/timeline/select-revision`, `GET /revisions`, `GET /visual-plan`, `POST /visual-ops/{op_id}`, `POST /execute-visual-plan`, `POST /preview`
- **Jobs & Activity:** `GET /api/jobs`, `POST /api/jobs/{job_id}/cancel`, `GET /api/projects/{pid}/activity`
- **Gemini Handoff:** `GET /api/projects/{pid}/gemini`, `POST /api/projects/{pid}/gemini/{batch_id}/import`
- **Assets & Providers:** `GET /api/assets`, `POST /api/assets/import`, `/search`, `/import-url`, `/upload`, `POST /api/projects/{pid}/assets/bind`, `GET /api/providers`, `POST /api/providers/{provider}/key`, `/test`
- **References, Storage & Helpers:** `GET /api/references`, `POST /api/references/prompt`, `/import`, `GET /api/trends`, `POST /api/visual/face-safe-check`, `GET /api/storage`, `POST /api/storage/settings`, `/cleanup-plan`

Security: Strictly loopback (`127.0.0.1:8765`), blocks cross-origin state-changing requests (`403`), regex-validates IDs/filenames, blocks `raw/` writes.

---

## H. Reproducibility & Test Classification

> **Important:** `.env` files are **not** automatically loaded in V1 (`load_dotenv()` is not called). Supply keys via process environment variables (`PIXABAY_API_KEY`, `PEXELS_API_KEY`, `THARUN_STUDIO_AGY_EXE`) or **Dashboard → Settings & Storage** (`config/local_tools.json`).

| Test Suite | Category | Clean-Clone Result |
| :--- | :--- | :--- |
| `scripts/agent_integration/test_mock_acp.py` | Self-contained | **8/8 PASSED** |
| `scripts/timeline/test_timeline.py` | Self-contained | **4/4 PASSED** |
| `scripts/visual_editing/test_phase5.py` | Self-contained | **5/5 PASSED** |
| `scripts/agent_integration/test_hardening_48a4.py` | Needs private cache (`manifest.json`) | Fails at test 3 without fixture |
| `dashboard/test_dashboard.py`, `test_phase5b*.py` | Needs private `raw/` & `projects/phase4_real_test/` | Requires exact fixtures |
| `scripts/visual_editing/test_phase5a.py` | Needs private `raw/phase4_real_test.mp4` | Requires fixture |
| `scripts/creative_director/test_creative_director.py` | Needs private `phase4_real_test` artifacts | Requires fixture |

**Historical full local dev-machine verification (Phase 5B.4):** `66/66` deterministic tests + `5/5` real headless Chrome CDP tests passed prior to publication.

**Recommended Future GitHub Actions CI:** Add a synthetic fixture generator (`tests/fixtures_factory.py`) producing 3-second dummy MP4/WAV/manifest files, then run `py_compile` + all deterministic suites on every push to `main`.

---

## I. Important Technical Lessons

1. **Tamil/Tanglish ASR:** Local Whisper misrecognized Tanglish; manual Gemini Web upload/JSON import with locked VAD timestamps solved accuracy at `₹0`.
2. **A/V stream start offsets (Handled in Phase 4.10):** Mobile MP4s carried legitimate container audio offsets (`0.073604167s` on `phase4_real_test.mp4`, `0.099604167s` on `phase4_test.mp4`). Raw-PTS decoding reduced the verified test's `|V-A|` discrepancy from `153.33ms` to `~0.01ms` (accepted perceptually by human review; **not** a universal guarantee for all footage or future renderers; AAC padding remains a separate codec concern).
3. **HTTP `405` stale backend (5B.2):** `StaticFiles` served updated frontend live from disk while an old Python server PID lacked new `POST` routes. Solved via `/api/build` + `#backendMismatchBanner`.
4. **Missing preview `404` (5B.3):** Frontend requested `v5b_active` unconditionally. Fixed by checking `v5b_preview.available`.
5. **Optional-asset `409` blocking (5B.4):** Separated `waiting_for_assets` from `blocked_ids`.
6. **PyAV packet concat:** Clamping AAC priming DTS (`-1024`) monotonically fixed `ArgumentError` in lossless chunk remuxing.

---

## J. Next Steps for Future Developers

Start with **[docs/V1_IMPLEMENTATION_ROADMAP.md](V1_IMPLEMENTATION_ROADMAP.md)** and fix `TD-01`–`TD-04` in **[docs/V1_TECHNICAL_DEBT.md](V1_TECHNICAL_DEBT.md)** before beginning **Phase 6**.
