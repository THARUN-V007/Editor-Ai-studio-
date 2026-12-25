# Tharun-AI-Studio — Project Status

**Architecture:** Enhanced Plan C (local-first AI editing app + Antigravity ACP + Python/FFmpeg/PyAV/Remotion; `₹0` additional budget; max `130 GB` storage).
**Authoritative Spec:** [ARCHITECTURE.md](ARCHITECTURE.md) | **Rules:** [project-instructions.md](.agents/rules/project-instructions.md) | **Profiles:** [creator-reference-profiles.md](config/creator-reference-profiles.md)

## Phase Progress
- **Completed:** Phases `1`–`5`, `5B`–`5B.3`, **`5B.4`** (**TECHNICALLY COMPLETE — AWAITING HUMAN WORKFLOW ACCEPTANCE** — optional missing assets never block `Apply Changes & Update Preview`, Pixabay primary adapter + Settings provider UI (`config/local_tools.json` gitignored), Remotion adapters (`AnimatedTextEmphasis`, `QuoteReveal`, `LowerThird`), content-addressed incremental preview cache (`20.96s` cold / `0.075s` hit / `11.96s` 1-chunk edit), duplicate suppression in prompt & active queue (`27` active / `16` hidden), **`66/66` deterministic + `5/5` Chrome CDP tests passed**).
- **Next Phase:** **Phase 6** — BGM, SFX, audio cleanup, intelligent ducking and mixing *(hold until user reviews & accepts Phase 5B.4)*.
- **Remaining:** `6`, `7`, `8`, `9`, `10`.

## Verified Capabilities
- **Transcription (Phase 4.7):** Silero VAD segmentation, batched Gemini Web manual upload/review/selective retry, exact-ID merge (`11/11` approved, `$0`).
- **Visual Intelligence (Phase 4.8 / 4.8.10 / 4.8.11):** PyAV streaming 4K metadata/VFR/scene/motion/quality, adaptive 480p keyframes meeting gap limits (`narrative <=5s`, `short_vlog <=3s`, `long_vlog <=6s`), balanced contact sheets, `1.099s` proxy clip extractor with caching & NVENC fallback.
- **Agent Integration (Phase 4.8A / 4.8A.4):** Live `agy.exe 1.6.1 acp --stdio --sandbox`, Google OAuth (`Google AI Pro · Trial`), `session/new`, `session/load` resumption, image (`sheet_001.jpg`) + audio (`phase4_test.wav`) understanding, `agy usage --json` quota tracking, compact context bundle, explicit human approval ledger, dynamic model router, quota gate, and safe local executor.
- **Local Dashboard (Phase 4.11 Final + Interaction Fix):** `scripts/launch_dashboard.py` serves `dashboard/server.py` (`Starlette 1.11.2`, loopback `http://127.0.0.1:8765`), 5-tab dark-theme SPA, native `FileResponse` HTTP `Range` (`10/10` in `0.068s`, `416` invalid), pixel-based zoom (`1.0x–8.0x` + Fit), cached-rect `rAF` drag scrubbing + `85ms` seek throttle, `cache_key`-stable anti-reload guard, distinct approval vs. derived execution states (`applied` / `awaiting exec` / `engine N/A`), dark scrollbars, edge-aligned ruler ticks, live ACP job service, Gemini handoff, cached `130 GB` storage tracker (`0.001s` cached), and dry-run cleanup (`0 raw/`).

## Active Blockers & Known Limitations
- **Global Plugin Rule Leakage:** `structural-biology/rules/AGENTS.md` still appears in ACP context even with `--include-default-customizations=false` (mitigated via explicit context bundle + local execution gates; plugin untouched).
- **Live Permission Callbacks:** In-workspace reads auto-allow (`perm_callbacks=0`); permission callbacks are mock-verified only.
- **Source A/V Offsets (Root-Caused in Phase 4.10):** Legitimate MP4 audio stream start offsets (`0.073604167s` for `phase4_real_test.mp4`, `0.099604167s` for `phase4_test.mp4`). Handled by raw PTS decoding in `preview_renderer.py` v4.10.1 (`|V-A|=0.01ms`) without modifying Phase 4.7 transcripts.
- **Dashboard Visual Browser Check:** **Headless Chrome verified** (`editor_1366x768.png`, `editor_1920x1080.png`, hydrated DOM confirmed `rev_0002_7217a0 (2/6)`, `committed`, `41.80s`, `00:00.000 / 00:41.800`, `16` proposals, `VFR`, `batch_001`). Live CDP click/scrub automation deferred (no Playwright/Selenium; DevTools remote debugging disabled).
- **Dashboard Frontend:** Uses native ES6/HTML5/CSS3 (zero new npm installs) rather than a new React/Vite toolchain; REST API is React-ready for Phase 9 if desired.
- **Transcript Limitation:** `source_transcript.txt` still displays `[NEEDS REVIEW]` on human-approved `seg_0011`; downstream must consume effective human-reviewed status from `validation_state.json`.
- **ACP Audio Scope:** Verified on one 10.24s sample only; Gemini Web remains primary transcription provider.

## Key Permanent Decisions
- Gemini Web = primary transcription; ACP audio = supplementary creative/vocal analysis.
- Dynamic model selection (`model_router.py`); deterministic tasks run locally without AI.
- On quota exhaustion: stop AI calls, preserve state/pending proposals, continue approved local tasks (`quota_manager.py`).
- Explicit human approval required per creative edit; unverified historical & synthetic-test approvals blocked from production (`approval_manager.py`).
- **Storage & Post-Export Cleanup:** Local editing storage allocation stays **`130 GB`**; **`~5 TB`** cloud storage is available (provider unconfigured, configurable via `config/storage_settings.json`). Delete temporary editing files only after verified final export (Phase 10) and explicit inventory-bound human approval.
- Full reports stored under `docs/reports/PHASE_<number>_REPORT.md`; end-of-phase chat uses compact `CHATGPT REVIEW SUMMARY`.

## Latest Report
- [PHASE_5B_4_REPORT.md](docs/reports/PHASE_5B_4_REPORT.md) (prev: [PHASE_5B_3_REPORT.md](docs/reports/PHASE_5B_3_REPORT.md))
