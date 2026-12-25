# Tharun AI Studio V1

> **Archived V1 Snapshot — Active Dashboard Development Frozen.**  
> Preserved as a documented, developer-accessible reference repository. The original creator plans to explore a simpler prompt-driven workflow separately. **Phase 6+ features are NOT implemented in V1.**

A locally hosted, human-in-the-loop AI video editing studio built for **Tamil / Tanglish** narrative videos, short vlogs, and long vlogs on Windows with zero mandatory paid APIs.

---

## 1. Main Functionality (Actually Implemented in V1)

- **Speech Segmentation & Transcription Handoff (Phase 4.7):** Silero VAD speech segmentation, batched WAV preparation for manual **Gemini Web** Tamil/Tanglish transcription + English translation, strict exact-ID JSON validation, selective retry, and local timestamp merging.
- **Adaptive Visual Intelligence (Phases 4.8 / 4.8.10 / 4.8.11):** PyAV streaming 4K metadata/VFR/scene/motion analysis, adaptive keyframe coverage with genre-aware gap limits, contact sheets, and cached 480p inspection clip extraction.
- **Antigravity CLI / ACP Integration (Phases 4.8A / 4.8A.4):** Local subprocess JSON-RPC client (`acp_client.py`), persistent per-project sessions, structured proposal validation, quota monitoring, dynamic model routing, explicit human approval ledger (`approval_manager.py`), and safe local executor.
- **AI Creative Editing Director (Phase 4.9):** Combines transcripts, visual signals, genre reference profiles, and user preferences into reviewable proposals with conflict detection.
- **Non-Destructive Timeline Engine (Phase 4.10):** Rational-arithmetic source/assembly/edited timelines, ripple/gap cuts, mute, protected intervals, versioned undo/redo/restore history, and VFR-accurate A/V offset handling.
- **Local Web Dashboard (Phases 4.11 – 5B.4):** Loopback Starlette API (`127.0.0.1:8765`) + native HTML/CSS/JS frontend featuring build-mismatch detection, canonical proposal lifecycle, semantic duplicate suppression, user-friendly labels, execution receipts, job deduplication, activity history, and stock/factual asset provider settings.
- **Visual Editing, Assets & Incremental Previews (Phases 5 – 5B.4):**
  - Central **Operation Capability Registry** (`scripts/visual_editing/operation_registry.py`).
  - Independent publishing destination, aspect ratio, and composition mode.
  - Native C `libswscale` PyAV compositor (`compositor.py` v5.2.0) supporting smooth zooms, framing crops, static image/meme overlays, **moving-video B-roll cutaways/overlays/PiP** (narration preserved, asset audio muted by default), and **Remotion** transparent PNG-sequence overlays (`motion-engine/`).
  - Content-addressed **6s incremental chunk preview cache** (`incremental_preview.py`) with lossless FFmpeg `-c copy` / PyAV packet remuxing (`20.96s` cold → `0.075s` unchanged hit → `11.96s` single-chunk edit on 12s `480×270` 15fps fixture).
  - Asset registry (`SHA-256` dedup), Wikimedia Commons (no key), Pixabay & Pexels adapters (keys user-supplied), SSRF-safe URL paste importer (`remote_import.py`), and base64 browser file upload.

## 2. System Architecture Overview

```mermaid
flowchart LR
    RAW["raw/ (Read-Only Media)"] --> AUDIO["Phase 4.7: VAD + Gemini Web Handoff"]
    RAW --> VIS["Phase 4.8: Adaptive Keyframes & Contact Sheets"]
    AUDIO --> DIR["Phase 4.9: Creative Director / Antigravity ACP"]
    VIS --> DIR
    DIR --> REG["Operation Registry + Duplicate Detector"]
    REG --> DASH["Local Dashboard (Starlette + Vanilla JS)"]
    DASH --> APPR["Human Approval Ledger"]
    APPR --> TL["Phase 4.10: Non-Destructive Timeline"]
    APPR --> VP["Visual Plan Active + Asset Bindings"]
    TL --> COMP["PyAV libswscale + Remotion Overlay Compositor"]
    VP --> COMP
    COMP --> INC["6s Incremental Preview Cache"]
```

## 3. Technology Stack & Hardware Target

| Layer | Technology |
| :--- | :--- |
| **Backend & API** | Python `3.14` (`.venv`), Starlette `1.11.2`, Uvicorn `0.58.0` |
| **Media & Vision** | PyAV `19.1.0`, OpenCV `5.1.0`, NumPy `2.5.5`, Pillow `13.0.0`, PySceneDetect `0.7.4`, FFmpeg (optional) |
| **Audio / VAD** | `faster-whisper 1.2.1` (Silero VAD only), `soundfile`, `librosa` |
| **Motion Graphics** | Node.js + **Remotion `4.0.550`** (`motion-engine/`) |
| **Frontend** | Zero-build ES6 / HTML5 / CSS3 served on `http://127.0.0.1:8765` |
| **AI / Transcription** | Antigravity CLI/ACP (Google OAuth) + Gemini Web (manual upload/JSON import) |

**Reference Development Hardware:** Windows 10/11, Intel Core i5 13th Gen HX, NVIDIA RTX 4050 Laptop GPU (6 GB VRAM), 16 GB RAM, ~130 GB local editing storage allocation.

## 4. Quick Setup & Launch

```powershell
# 1. Create Python virtual environment & install pinned dependencies
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-lock.txt

# 2. (Optional) Install Remotion motion-engine Node dependencies
cd motion-engine
npm ci
cd ..

# 3. (Optional) Configure stock API keys
Copy-Item .env.example .env
# Or enter Pixabay / Pexels keys in Dashboard -> Settings & Storage (saved to ignored config/local_tools.json)

# 4. Launch the local dashboard (binds strictly to 127.0.0.1:8765)
.venv\Scripts\python.exe scripts\launch_dashboard.py
```

Open **`http://127.0.0.1:8765`**.

## 5. Typical Editing Workflow

1. Create a project and import a local video reference (`Projects` tab — `raw/` is never modified).
2. Configure publishing destination, aspect ratio, FPS, and composition mode independently.
3. Segment audio (`scripts/segment_audio.py`), prepare Gemini Web batches (`scripts/prepare_gemini_batches.py`), paste transcription JSON (`Transcription` tab), and merge timestamps (`scripts/import_transcript.py`).
4. Run **Get Editing Suggestions** (or load a Creative Director plan).
5. Review recommendations using friendly status labels; approve cuts/zooms/graphics; source or upload assets for any `Waiting for Footage / Image` items.
6. Click **Apply Changes & Update Preview** to commit non-destructive revisions and render the unified **Current Edit** preview.

## 6. Running Tests

```powershell
# Self-contained suites verified on a clean clone (no private fixtures required):
.venv\Scripts\python.exe scripts\agent_integration\test_mock_acp.py
.venv\Scripts\python.exe scripts\timeline\test_timeline.py
.venv\Scripts\python.exe scripts\visual_editing\test_phase5.py
```

> **Note on private fixtures:** Some end-to-end tests (`scripts/agent_integration/test_hardening_48a4.py`, `dashboard/test_dashboard.py`, `dashboard/test_phase5b*.py`, `scripts/visual_editing/test_phase5a.py`, `scripts/creative_director/test_creative_director.py`) reference excluded private video/cache files (`raw/phase4_real_test.mp4`, `cache/segments/phase4_real_test/manifest.json`, `projects/phase4_real_test/`). See **[docs/PROJECT_DEVELOPMENT_GUIDE.md](docs/PROJECT_DEVELOPMENT_GUIDE.md)** for full fixture details and reproduction notes.

## 7. Current Status & Known Limitations

- **Latest implemented phase:** **Phase 5B.4** (`66/66` deterministic tests + `5/5` Chrome CDP tests passed on the local dev machine prior to archiving). **Human workflow acceptance was frozen** to preserve V1 as-is.
- **Known limitations:**
  - Pixabay and Pexels API keys are **user-supplied** (not included); Wikimedia Commons requires no key.
  - Harmless Windows `ProactorEventLoop` `WinError 10054` callbacks appear in terminal logs when browsers abort speculative HTTP `206` Range requests.
  - Active dashboard development is discontinued in V1.
- **Not implemented (Deferred Roadmap):**
  - **Phase 6:** Audio cleanup, noise reduction, BGM, SFX, and automatic ducking.
  - **Phase 7:** Colour correction and grading.
  - **Phase 8:** Animated English captions (generated after final edited timeline approval).
  - **Phase 9–10:** Polish, cloud archiving, and full **source-resolution `Export Final Video`** (never upscaling 480p previews).

## 8. Documentation & License

- **Complete Developer Handover Guide:** **[docs/PROJECT_DEVELOPMENT_GUIDE.md](docs/PROJECT_DEVELOPMENT_GUIDE.md)**
- **Authoritative Architecture:** [ARCHITECTURE.md](ARCHITECTURE.md)
- **Project Status:** [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md)
- **Phase Reports:** [docs/reports/](docs/reports/)
- **Agent Rules:** [.agents/rules/project-instructions.md](.agents/rules/project-instructions.md)
- **License:** Existing repository **[LICENSE](LICENSE)** (Apache License 2.0) is preserved. Third-party dependencies retain their own respective licenses (`requirements-lock.txt`, `motion-engine/package-lock.json`, `motion-engine/skills-lock.json`). Do not redistribute third-party media or creator reference clips without permission.

## 9. Contributing

Active development on V1 is frozen. Fork or branch from `main` to experiment with Phase 6+ features, refactor the frontend, or extract standalone Python editing modules into a simpler prompt-driven workflow.
