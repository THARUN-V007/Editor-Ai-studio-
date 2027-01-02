# Tharun AI Studio V1

> **Status: Phase 5B.4 Checkpoint — Technically Complete, Awaiting Human Workflow Acceptance.**  
> Local-first, AI-assisted standalone video editing application with an interactive dashboard. Phases 6–10 are planned and **not yet implemented**.

Tharun AI Studio V1 helps creators edit **Tamil / Tanglish** narrative videos, short-form daily-life vlogs, and long-form entertainment vlogs on Windows with zero mandatory paid APIs, non-destructive timelines, and explicit human approval gates.

---

## 1. Complete V1 Product Vision

The intended complete V1 application supports:
- Project creation, multi-clip source import (`raw/` strictly read-only), and independent publishing destination, aspect ratio, resolution, FPS, and composition selection.
- Tamil/Tanglish narration (with occasional English/Hindi) via Silero VAD + manual **Gemini Web** transcription handoff.
- Landscape & portrait footage (`4K30`, `1080p30`, `1080p60`, and VFR).
- AI-assisted creative planning, prompt-based editing, manual multi-track timeline controls, smooth scrubbing, non-destructive revisions, and individual/grouped human approvals.
- Stock footage (Pixabay/Pexels/Wikimedia Commons), factual imagery, memes, overlays, and reusable **Remotion** motion graphics.
- *(Planned Phases 6–10)* Audio cleanup, BGM/SFX & intelligent ducking; colour correction & grading; animated natural English captions (generated post-timeline approval); production multi-track dashboard polish; source-resolution final export & approval-gated cloud archival (`~5 TB`).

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

## 3. Technology Stack & Hardware Recommendations

| Layer | Technology |
| :--- | :--- |
| **Backend / API** | Python `3.14` (`.venv`), Starlette `1.11.2`, Uvicorn `0.58.0` |
| **Media / Vision** | PyAV `19.1.0`, OpenCV `5.1.0`, NumPy `2.5.5`, Pillow `13.0.0`, PySceneDetect `0.7.4`, FFmpeg (optional) |
| **Audio / VAD** | `faster-whisper 1.2.1` (Silero VAD only), `soundfile`, `librosa`, `scipy` |
| **Motion Graphics** | Node.js + Remotion `4.0.550` (`motion-engine/`) |
| **Frontend** | Zero-build ES6 / HTML5 / CSS3 on `http://127.0.0.1:8765` |
| **AI / Transcription** | Antigravity CLI/ACP (Google OAuth) + Gemini Web (manual upload/JSON import) |

**Reference Development Hardware:** Windows 10/11, Intel Core i5 13th Gen HX, NVIDIA RTX 4050 Laptop GPU (6 GB VRAM), 16 GB RAM, ~130 GB local editing storage allocation.

## 4. Installation & Launch

```powershell
# 1. Create Python virtual environment & install pinned packages
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-lock.txt

# 2. (Optional) Install Remotion motion-engine Node dependencies
cd motion-engine
npm ci
cd ..

# 3. Configure optional stock API keys (NOTE: .env is NOT auto-loaded in V1!)
# Either set process environment variables (PIXABAY_API_KEY / PEXELS_API_KEY), OR
# enter keys in Dashboard -> Settings & Storage (saved to gitignored config/local_tools.json).
# Wikimedia Commons requires NO API key.

# 4. Launch dashboard (strictly loopback 127.0.0.1:8765)
.venv\Scripts\python.exe scripts\launch_dashboard.py
```

> **Configuration note:** Although `python-dotenv` is present in `requirements-lock.txt`, no Python module in V1 calls `load_dotenv()`. `.env.example` is provided as a variable reference only. Set keys via process environment variables or the dashboard **Settings & Storage** panel.

## 5. Typical Editing Workflow

1. Create a project (`Projects` tab) and import a read-only local media reference.
2. Select publishing destination, aspect ratio, FPS, and composition mode independently.
3. Segment audio (`scripts/segment_audio.py`), prepare Gemini Web batches (`scripts/prepare_gemini_batches.py`), import JSON (`Transcription` tab), and merge timestamps (`scripts/import_transcript.py`).
4. Click **Get Editing Suggestions** (or load a Creative Director plan).
5. Review friendly cards; **Approve** desired edits; search, paste URL, or upload assets for `Waiting for Footage / Image` items.
6. Click **Apply Changes & Update Preview** to commit non-destructive revisions and render the unified **Current Edit** preview.

## 6. Test Execution & Fixture Classification

```powershell
# Self-contained suites (verified passing on a clean clone):
.venv\Scripts\python.exe scripts\agent_integration\test_mock_acp.py     # 8/8
.venv\Scripts\python.exe scripts\timeline\test_timeline.py              # 4/4
.venv\Scripts\python.exe scripts\visual_editing\test_phase5.py          # 5/5
```

Tests requiring excluded private development fixtures (`raw/phase4_real_test.mp4`, `cache/segments/phase4_real_test/manifest.json`, `projects/phase4_real_test/`) are documented in **[docs/PROJECT_DEVELOPMENT_GUIDE.md](docs/PROJECT_DEVELOPMENT_GUIDE.md)**.

## 7. Implementation Status & Roadmap

- **Current Checkpoint:** **Phase 5B.4** — technically complete, awaiting human workflow acceptance (`66/66` deterministic + `5/5` Chrome CDP tests passed on the local development machine prior to publication).
- **Planned (Not Implemented):**
  - **Remaining Phase 5B.4 validation** (`TD-01`–`TD-04`, live stock APIs, real Remotion overlay check)
  - **Phase 6:** Intelligent audio engine (cleanup, BGM, SFX, ducking)
  - **Phase 7:** Colour correction and grading
  - **Phase 8:** Animated English captions (post-timeline approval)
  - **Phase 9:** Production multi-track dashboard polish
  - **Phase 10:** Source-resolution `Export Final Video` & approval-gated cloud archival

## 8. Key Documentation

- **Master Developer Handover Guide:** [docs/PROJECT_DEVELOPMENT_GUIDE.md](docs/PROJECT_DEVELOPMENT_GUIDE.md)
- **Complete Remaining Roadmap (Phases 5B.4–10):** [docs/V1_IMPLEMENTATION_ROADMAP.md](docs/V1_IMPLEMENTATION_ROADMAP.md)
- **Technical Debt & Known Risks:** [docs/V1_TECHNICAL_DEBT.md](docs/V1_TECHNICAL_DEBT.md)
- **Current Checkpoint Status:** [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md)
- **Architecture Specification:** [ARCHITECTURE.md](ARCHITECTURE.md)
- **Permanent Rules & Creative Standards:** [.agents/rules/project-instructions.md](.agents/rules/project-instructions.md)
- **Historical Phase Reports:** [docs/reports/](docs/reports/)
- **Final Publication & Hygiene Audit:** [docs/V1_PUBLICATION_REPORT.md](docs/V1_PUBLICATION_REPORT.md)
- **Creator Reference Profiles:** [config/creator-reference-profiles.md](config/creator-reference-profiles.md)
- **AI Access (MCP + REST API for external AI editors):** [docs/AI_AGENT_ACCESS.md](docs/AI_AGENT_ACCESS.md)

## 9. License & Contributing

**Contributors:** [THARUN-V007](https://github.com/THARUN-V007) (owner), [vincenzo-afk](https://github.com/vincenzo-afk) (collaborator)

Licensed under the existing repository **[LICENSE](LICENSE)** (Apache License 2.0). Third-party packages retain their own licenses (`requirements-lock.txt`, `motion-engine/package-lock.json`, `motion-engine/skills-lock.json`). Do not redistribute third-party media or creator reference clips without permission.

To contribute or continue V1, start with [docs/V1_IMPLEMENTATION_ROADMAP.md](docs/V1_IMPLEMENTATION_ROADMAP.md) and [docs/V1_TECHNICAL_DEBT.md](docs/V1_TECHNICAL_DEBT.md).
