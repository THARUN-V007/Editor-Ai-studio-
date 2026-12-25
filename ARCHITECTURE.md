# Tharun-AI-Studio — Architecture & Roadmap (Enhanced Plan C)

> **Status:** **Enhanced Plan C finalized** — **Phases 4.7–5B.4 TECHNICALLY COMPLETE** (`66/66` deterministic + `5/5` real Chrome CDP tests passed; optional-asset partial success, Pixabay/Pexels/Wikimedia provider settings, Remotion adapters, incremental segment-based preview cache, duplicate suppression; awaiting human workflow acceptance before **Phase 6**).
> **Budget:** Zero additional software or API spend (`$0.00`).
> **Hardware Target:** Intel i5 13th Gen HX, NVIDIA RTX 4050, 16 GB RAM, Windows 10, max **130 GB** total editing storage allocation.
> **Priorities:** Editing quality, accuracy, minimal recurring manual work, and minimal runtime AI quota consumption. (Development token consumption and development time are not primary concerns.)

Authoritative companion documents:
- Operational agent guardrails: [.agents/rules/project-instructions.md](.agents/rules/project-instructions.md)
- Creator reference profiles (`THARUN'S TAKE`): [config/creator-reference-profiles.md](config/creator-reference-profiles.md)

---

## 1. Final Architecture — Enhanced Plan C

- **Independent Locally Hosted App:** AI-first video editing application hosted locally on Windows 10.
- **Integrated Antigravity Agent:** Creative editing agent integrated via official **Antigravity CLI/ACP** capabilities, subject to **Phase 4.8A feasibility testing** (do not make direct ACP integration a compulsory dependency until validated).
- **Prompt-Based Editing Dashboard:** Natural-language editing panel inside the dashboard converting prompts into validated structured editing decisions, alongside comprehensive built-in essential and advanced manual controls.
- **Manual IDE Fallback:** Preserve manual Antigravity IDE interaction as a fallback while CLI/ACP integration is unverified or unavailable.
- **Deterministic Local Execution:** **Python, FFmpeg, and Remotion** execute approved editing decisions locally using **reusable local editing functions** (do not generate new processing code for every video).
- **Optional / Rare Finishing:** Optional CapCut or Kdenlive finishing is reserved only for rare advanced manual cases — **no mandatory external editor dependency**.
- **Separate Final Video Export Workflow (Phase 10):** Distinct from lightweight 480p previews (`Render Preview` / `Apply & Preview`), **`Export Final Video`** renders directly from **original source media** (never upscaling a 480p preview). It will support: selected publishing format & aspect ratio, user-selected resolution, source-compatible FPS or authorized conversion, H.264/H.265 (where available & validated), final applied timeline, approved visual effects, approved audio mix, approved colour grading, final captions (where enabled), output destination, progress reporting, output validation, and explicitly skipping optional editing stages.
- **Transcription Provider:** **Gemini Web** remains the assisted manual transcription provider. **No separate paid model API requirement.**
- **Permission Safeguards:** Require grouped creative approvals and preserve system tool-permission safeguards at all times.

---

## 2. Core Roles & Responsibilities

| Layer | Component | Responsibility |
| :--- | :--- | :--- |
| **Transcription & Translation** | **Gemini Web** (manual upload + structured JSON import) | Primary provider for Tamil/Tanglish transcription and English translation. |
| **Creative Direction & Analysis** | **Antigravity** (IDE / future CLI-ACP panel) | Storytelling analysis, cut recommendations, pacing, memes, BGM, SFX, supporting footage, colour grading, and converting user prompts into validated structured decisions. |
| **Local Execution & Rendering** | **Python, FFmpeg, Remotion** | Deterministic local execution of approved editing decisions, audio/video processing, captions, and export within hardware and storage limits. |

---

## 3. Media, Timeline, Sync & Transcription Policy

1. **Preserve Raw Footage:** All raw footage under `raw/` remains strictly read-only and non-destructive. Never overwrite, trim in place, or delete original files.
2. **Three Separate Timelines & Multi-Format Integrity:** Maintain distinct timelines at all times:
   - **Original Source Timeline** — exact unedited source media timestamps.
   - **Assembly Timeline** — arranged clips / rough-cut order.
   - **Edited Timeline** — final creative cuts, pacing, audio, and approved changes.
   - Support mixed resolutions, frame rates, repeated clips, and clip rearrangements without losing source identity.
   - **Never** assume source audio timestamps are automatically identical to source video timestamps.
3. **Separate Audio Tracks:** Keep **Narration**, **BGM**, **Meme dialogue**, and **SFX** tracks independent.
4. **Source A/V Stream Offsets (Handled in Phase 4.10):** Legitimate source container audio stream start offsets were measured at **`0.073604167`s** (`phase4_real_test.mp4`) and **`0.099604167`s** (`phase4_test.mp4`). Existing transcripts were preserved untouched; `scripts/timeline/preview_renderer.py` decodes raw presentation timestamps, reducing measured video/audio duration discrepancy from `153.33ms` to approximately **`0.01ms`** on the verified test (human review accepted perceptual sync). Note: `0.01ms` applies to that verified test — not a universal guarantee for all footage or future renderers. Standard AAC encoder padding remains a separate codec concern; multi-clip, VFR, and real `1080p60` validation remain required.
5. **Visual Analysis Input:** Use **timestamped keyframes** as the primary visual analysis input. Request targeted video segments only when keyframes are insufficient.
6. **Transcription Policy, Review Status & Reuse:**
   - Local Python controls timestamps and audio segmentation; batch speech segments for Gemini Web and cache successful responses.
   - Do **not** treat VAD segment boundaries as exact word-level timestamps.
   - Show problematic or uncertain segments for manual review before preparing retries; never auto-retranscribe solely because Gemini flags uncertainty.
   - Support individual segment playback, direct human approval of correct AI-flagged entries, and manual corrections without unnecessary Gemini requests. Retranscribe only user-approved problematic segments.
   - Maintain correction history and human verification records alongside original provider responses.
   - **Three Distinct Review Statuses:** Distinguish (a) **original Gemini uncertainty**, (b) **human verification status**, and (c) **effective unresolved review status**.
   - Downstream analysis **must consume effective human-reviewed status**, not solely Gemini's original `needs_review` flag.
   - **Known Limitation (`phase4_real_test`):** `cache/transcripts/gemini/phase4_real_test/source_transcript.txt` displays `[NEEDS REVIEW]` for human-approved `seg_0011` because `scripts/import_transcript.py` reflects Gemini's preserved original `needs_review: true` flag. Authoritative human approval (`approved_by_user: true`, `requires_retry: 0`) lives in `cache/segments/phase4_real_test/gemini_batches/validation_state.json`.
   - Human verification resolves AI uncertainty only; it must **never** bypass structural validation errors (missing/duplicate/unknown IDs or invalid timestamps).
   - Reuse previously approved transcription wherever reliable; reanalyze only changed or uncertain speech.

---

## 4. Creative Direction, Supporting Assets & Editing Controls

### Creator Reference Profiles (`THARUN'S TAKE`)
Use [config/creator-reference-profiles.md](config/creator-reference-profiles.md) for genre-aware creative direction:
- **Reference A — `@kabil_an`:** Narrative, storytelling, and semi-podcast videos (`https://youtube.com/shorts/XZFKFR8PjRk?si=BOg2u5BsuPaIbP1B`).
- **Reference B — `Kisteniks`:** Short-format daily-life vlogs (user-described style, not a verified reference video).
- **Reference C — `VJ Sidhu Vlogs`:** Long-format entertainment vlogs.
- Always develop the distinct **`THARUN'S TAKE`** identity. Maintain separate genre-aware preferences as **recommendations only**, requesting project-specific approval for each video.

### Supporting Asset Requirements (Core System Capability)
Supported asset categories:
- Free licensed stock footage and images
- Authentic photographs of real people, locations, and events
- Relevant verified news references
- Supporting real-world video footage (where reuse is permitted)
- Meme and reaction templates
- User-provided local assets
- Clearly identified AI-generated illustrative visuals (only where available within `$0` budget)

Every proposed asset **must** record:
- Creative reason & related speech/visual context
- Source clip ID & source timestamp
- Intended edited timeline placement & recommended duration
- Overlay / cutaway mode
- Source reference, licensing status & approval status

Asset rules:
- Preserve original narrator footage as the base unless an approved cutaway is appropriate.
- Use authentic factual material for real-world evidence. **Never** substitute unrelated stock or generated imagery as factual documentary evidence.
- For unavailable or restricted essential material, continue editing with **marked placeholders** and emit a **consolidated missing asset report** (required visual content, intended timestamp, suggested sources, search terms, licensing considerations).
- Licensed generic stock replacements are permitted **only** for non-essential illustrative footage.
- Do **not** automatically download assets without appropriate permission.

### Manual Editing & Non-Destructive Requirements (Phases 4.9, 4.10 & Dashboard)
- Manual editing available **before AI analysis**, **during editing**, **after AI editing**, and **before final rendering**.
- Accept instructions referencing **original individual source clip timestamps** or **current edited timeline timestamps**, requiring **explicit timeline selection**, a **stable source clip/instance ID**, and binding edited-timeline edits to a **specific edit version**.
- Support multiple timestamp-based edits in one operation: remove video+audio, mute audio only, exclude dialogue from transcription/analysis, protect footage, unlock protected footage, restore excluded footage, trim clip boundaries, manual editing tempo controls, and optional voice isolation (only when explicitly requested and supported).
- Default to **ripple deletion** (with optional **preserve-gap** mode).
- Non-destructive versioned editing decisions supporting **undo, redo, and restore**.
- Validate timestamps, source duration, overlapping instructions, protected regions, and invalid ranges before applying.
- Recalculate dependent captions, overlays, SFX, BGM, and timeline-linked elements after approved changes; selectively reanalyze only affected portions.

### Background Voice Handling & Protected Footage
- **Silero VAD detects speech, not speaker identity.** Never assume every voice belongs to the primary narrator.
- Allow keep, mute, remove, exclude from transcription, or optional voice isolation for flagged background dialogue; notify the user and request a decision when background speech overlaps primary narration.
- Do **not** promise unimplemented automatic speaker identification/voice isolation or auto-install diarization/separation models.
- Protected source intervals or clip instances must **never** receive AI-recommended cuts until manually unlocked. Learned preferences must never override protected intervals or explicit manual instructions.

### Automated Editing, Intelligent Visual Coverage & Caption Policy
- Recommend and locally execute: storytelling cuts and hooks, inter-clip speech gap detection and approved removal, stock footage, factual photos/news references, situation-specific memes, emotional BGM, automatic audio ducking, comedy/emotional SFX, zooms/transitions, colour correction/grading, dynamic English captions, and automated rendering/export.
- **Holistic Cut Analysis:** Analyse speech, visuals, context, and creative value before recommending cuts. **Absence of speech must never be the sole reason for removing footage** — preserve meaningful silent actions, comedy reactions, and intentional dramatic pauses.
- **Intelligent Visual Coverage (Deferred to Phases 4.9, 5 & 8):** When original narration is meaningful but the visible footage is unsuitable (e.g., brief unwanted expressions, distracting gestures/background activity, unsuitable framing, poor visual continuity, visually weak shots), Antigravity should recommend covering the relevant interval with contextual supporting content (full-screen stock footage/illustrations, authentic factual photographs, permitted news footage, contextual memes, or partial/PiP overlays) while preserving the original narration:
  - Assess visual issues together with speech, story context, and creative intent; never auto-classify neutral expressions, natural gestures, deliberate pauses, or looking away as defects.
  - Preserve meaningful emotional expressions and comedic reactions.
  - Prefer technical correction first; if insufficient, recommend partial coverage or a full-screen cutaway before removing meaningful narration.
  - Preserve original narration audio throughout covered intervals unless the user explicitly approves an audio edit; keep cutaway duration limited to the relevant contextual interval.
  - Choose visuals based on narration and situation (never arbitrary stock); use authentic permitted material for factual stories; clearly distinguish AI-generated illustrative visuals from documentary evidence.
  - If essential assets are unavailable, use a marked placeholder and record it in the missing asset report. Require user approval before executing creative coverage decisions.
- **Captions (Phase 8):** Generate **only after** the final edited timeline is approved, from the edited narration track — **including over full-screen cutaways where appropriate**.
  - Because original narration is predominantly **Tamil/Tanglish** while final captions are **natural English translations**, English caption words do **not** need one-to-one correspondence with Tamil lip movements or individual spoken words.
  - Caption sync requirement: match the relevant spoken phrase, preserve intended meaning, maintain natural reading rhythm, avoid confusing early/late captions, and respect final edited timeline timing. (Audio/video lip sync remains a separate technical accuracy requirement; never treat temporary acceptance of small imperceptible diffs as justification for avoidable bugs.)
  - Narrative & short vlogs: natural English captions (shortened when necessary).
  - Long vlogs & inserted meme dialogue: **disabled by default**.
  - Default animated groups: **3–5 words** (optional single-word animation for important statements).
  - Dynamic positioning, font, size, colour, timing, and animation avoiding important visuals, with full manual customization.

---

## 5. Quality Verification & Runtime Optimization

Design for reusable local execution functions, cached analysis, selective AI reanalysis, quota monitoring, and minimal repeated processing.

### Runtime Telemetry
Track where available: runtime AI usage, manual interaction time, processing time, cache reuse, correction frequency, and rendering time.

### Quality Verification Checks
Distinguish **automated technical checks** from **creative judgments requiring user review**:
1. Cut boundary accuracy
2. Source and edited timeline consistency
3. Audio/video synchronization
4. Narration intelligibility indicators
5. Audio clipping
6. BGM ducking
7. Caption readability and synchronization
8. Factual asset provenance
9. Missing footage and overlays
10. Output decoding and render integrity

---

## 6. Phase Roadmap (Finalized Streamlined Stack)

### Final Primary Technology Stack
1. **Google Antigravity / ACP** — Creative intelligence, story understanding, natural-language editing, structured proposals.
2. **Gemini Web** — Primary Tanglish transcription and English translation provider.
3. **ACP Native Audio** — Supplementary vocal/creative analysis (possible future alternative only after representative testing).
4. **Python** — Deterministic automation, validation, timeline math, local execution, project state.
5. **FFmpeg / PyAV** — Media processing, cutting, audio processing, encoding, rendering.
6. **OpenCV** — Visual analysis.
7. **Remotion** — Primary programmable motion graphics, visual composition, animated caption engine.
8. **React** — Standalone personal editing dashboard.
9. **Local Project Storage** — Timeline history, approvals, preferences, cached analysis, asset libraries (`130 GB` max).
10. **CapCut** — Rare independent manual editing fallback (no direct integration).

### Removed from Mandatory Roadmap (Deferred Alternatives Only)
- Mandatory HyperFrames (`https://github.com/heygen-com/hyperframes` — optional comparison only if Remotion hits a genuine limitation).
- Mandatory standalone Reanimate phase (`https://github.com/NiazMorshed2007/reanimate` — optional Phase 5 evaluation for motion principles; check WSL compatibility).
- Haskell Reanimate library, extra local Whisper/Indic models, Blender/After Effects integration, unnecessary MCP servers/plugins, local generative video models, continuous social-media scraping, redundant permanent render engines, cloud rendering, direct CapCut integration, advanced speaker diarization without demonstrated need, regenerating all motion graphics per video.

### Reusable Motion Graphics Library & Lightweight Trend Intelligence (Phase 5)
- **Motion Pipeline:** Reference → Motion analysis → Structured motion spec → Remotion implementation → Validation & preview → User approval → Reusable parameterized template (template ID/version, engine, param schema, timing, preview, provenance, rights, approval).
- **Trend Intelligence:** Refresh ~every 7 days or on demand from permitted creator/platform/user-submitted sources. Record date, provenance, genre relevance, evidence, confidence, and template links. Cache across projects; no continuous scraping; never infer causation from view counts alone.

### Permanent Production Requirements (Phases 4.10–10)
- Export verification, real creative benchmarks (narrative/short/long vlog), asset library (provenance/licensing/hash/dedup), selective rerendering (retain full-render option), crash recovery, 130 GB storage management, and end-to-end performance/quota benchmarking.

### Completed Phases
| Phase | Scope | Status |
| :--- | :--- | :--- |
| **Phase 1–3** | Environment, Python/FFmpeg, Remotion rendering | Completed |
| **Phase 4.1–4.6** | Audio processing and transcription evaluation | Completed |
| **Phase 4.7** | Gemini Web batching, transcription, selective retry, human verification, source timestamp merge | Completed (`11/11` approved, `$0`) |
| **Phase 4.8 / 4.8.10 / 4.8.11** | Visual intelligence, `1.099s` inspection clip optimization, max-gap coverage & balanced contact sheets | Completed |
| **Phase 4.8A / 4.8A.4** | Live `agy 1.6.1` ACP verification, production hardening, audio test, explicit human approvals | Completed |
| **Phase 4.9** | AI Creative Editing Director & structured recommendations (`plan_phase4_real_test_v1`, 16 pending proposals, 0 conflicts) | Completed |

### Active Roadmap
| Phase | Scope |
| :--- | :--- |
| **Phase 4.10** | Non-destructive timeline execution, A/V sync verification, and manual editing | **Completed** (`24/24` suites, VFR PTS fixed `|V-A|=0.01ms`, `rev_0002_7217a0` committed) |
| **Phase 4.11** | Minimal functional local dashboard (`http://127.0.0.1:8765`, 5-tab workspace, live ACP prompt job integration, Range streaming, Gemini handoff, rAF timeline + drag scrubbing, 130 GB storage & dry-run cleanup) | **Finalized** (`8/8` dashboard + `24/24` regressions + `1/1` live ACP acceptance) |
| **Phase 4.11.1** | Production-quality timeline interaction & preview sync (`b_gop15_fastdec` `77.1ms` p95 seek, revision-keyed preview cache, frame-step arrows, `Ctrl+Wheel` zoom, auto-scroll drag, real Chrome CDP tests) | **Finalized** (`6/6` real Chrome CDP + `32/32` regressions = `38/38` passed) |
| **Phase 5** | Stock/factual assets, memes, overlays, reusable Remotion motion templates, lightweight ~7-day trend intelligence, hybrid PyAV+Remotion compositor | **Completed** (`37/37` suites, `EXIT_TSC=0`; creative style rejected & superseded by 5A) |
| **Phase 5A** | Human-editor creative quality, face-focused adaptive `9:16`, eased push/pull/punch zooms, project publishing config, reference Gemini handoff, native C `libswscale` v2 compositor (`1.99×` faster) | **Superseded by 5B integration** (audit gaps closed) |
| **Phase 5B** | End-to-end dashboard-driven editing workflow: independent `composition_mode` + `config_hash` wizard, `References` & `Inspector` tabs, revision switcher, live ACP `Generate AI Plan`, config-driven `Execute Render` | **TECHNICALLY COMPLETE — AWAITING HUMAN CREATIVE ACCEPTANCE** (`50/50` suites + live ACP) |
| **Phase 5** | Stock/factual assets, memes, overlays, reusable Remotion motion templates, lightweight ~7-day trend intelligence *(optional focused evaluations: Reanimate, HyperFrames)* |
| **Phase 6** | BGM, SFX, audio cleanup, intelligent ducking and mixing |
| **Phase 7** | Automatic color correction, grading and visual quality |
| **Phase 8** | English animated captions from finalized edited timeline |
| **Phase 9** | Complete dashboard integration (refinements, assets, trends, preferences, recovery, storage) |
| **Phase 10** | Representative end-to-end testing, production optimization, export verification and final acceptance |

### Phase 4.8 & 4.8.10 Verified Visual Intelligence Notes
- **GPU & Media Stack Verified:** NVIDIA GeForce RTX 4050 Laptop GPU (Driver `621.47`, `6141 MiB` VRAM total / `5920 MiB` free), PyAV `19.1.0` (with embedded FFmpeg `libavcodec 63`, `libswscale 10`, `h264_nvenc`, `h264_cuvid`, `scale_cuda`). Real `h264_nvenc` encode verified operational.
- **Inspection Clip Optimization (`scripts/extract_inspection_clip.py` v4.8.10):**
  - Replaced per-frame 4K BGR24 NumPy/OpenCV round-trips with native C `libswscale` (`frame.reformat`) + early demux stop after `clip_end_s + 0.5s`.
  - **Selected default (`auto`):** `pyav_libswscale_libx264_veryfast` — reduced `raw/phase4_real_test.mp4` (`9.0s–14.0s`, `480p`, `151` frames, audio included) from **`32.260s` → `1.099s` (`29.35×` speedup)** with `0.053 MB` peak Python traced memory and `229 KB` output size.
  - **Optional GPU backend (`--backend nvenc` / `nvenc_p1`):** Verified (`2.766s` for `nvenc_p1`, `583 KB` output; session init overhead makes CPU faster for short ~5s clips). Automatically falls back to CPU if GPU init fails.
  - **Caching & Atomic Writes:** Deterministic SHA-256 cache key (source hash, interval, context, resolution, backend, version); validates MP4 decodability before reusing or atomically replacing outputs.
- **Source A/V Stream Offsets (Handled in Phase 4.10):** `0.073604167s` (`phase4_real_test.mp4`) and `0.099604167s` (`phase4_test.mp4`) are legitimate container stream offsets preserved verbatim (never blindly shifted). Raw-PTS decoding reduced the verified test's `|V-A|` discrepancy from `153.33ms` to `~0.01ms` (not a universal guarantee; AAC padding and multi-clip/VFR/1080p60 validation remain separate).

### Expected Project Size, Production Target & Batch/Multi-Output Production
- **Expected Footage:** Typical raw footage **5–15 minutes** (longer vlogs and multi-clip projects also supported); `4K30`, `1080p30`, `1080p60`, and VFR mobile video; both portrait and landscape input.
- **Content Production Target (Flexible):** Target **~4–5 short-form videos + 1 long-form video** per editing cycle where footage and story quality warrant — never a mandatory quota and never auto-exporting unnecessary aspect ratios. Each output maintains its own approved timeline, publishing settings, composition, captions (where enabled), and export validation.
- **Future Multi-Output / Batch Reuse:** Reuse validated transcripts/visual analysis, share permitted asset caches across related outputs, keep independent output timelines/approvals, avoid duplicated AI processing, queue renders within hardware/storage constraints (`i5 13th Gen HX`, `RTX 4050`, `16 GB RAM`, `130 GB` local / `~5 TB` cloud, `₹0` mandatory paid APIs), preserve project isolation, and track verified final outputs.

### Phase 4.8A.4 — Production Integration Hardening *(Finalized Decisions)*
1. **Transcription Split:** **Gemini Web** remains the primary transcription and translation provider. **ACP native audio** (`promptCapabilities.audio=true`, live verified on `phase4_test.wav` in `15.34s` with accurate Tamil/Tanglish/English + vocal/pause/noise observations) supplements creative and vocal analysis and is evaluated as a future alternative.
2. **Dynamic AI Model Selection (`model_router.py`):** Deterministic operations run locally without AI; AI tasks route across `gemini-helium-{low,medium,high}` / `gemini-4-hydrogen-{low,medium,high}` based on task complexity, quality requirements, and quota state, with bounded escalation.
3. **Quota Exhaustion Handling (`quota_manager.py`):** Tracks `NORMAL`, `LOW`, `CRITICAL`, `EXHAUSTED`, and `UNKNOWN` (conservative) via `agy usage --json`. When `EXHAUSTED`, stop new AI requests, save project state and pending proposals, and continue approved deterministic local tasks.
4. **Explicit Human Approval (`approval_manager.py`):** Historical uncertain approvals (e.g., `prop_live_001`) remain preserved as `unverified_historical` and **cannot authorize execution**. Modified proposals invalidate prior approval hashes; creative approval remains separate from ACP tool permissions.
5. **Context Bundle & Isolation (`context_bundle.py`):** Inject compact versioned project rule bundles with deterministic `context_hash` checks before reusing sessions. Global plugin rules (`structural-biology/rules/AGENTS.md`) still loaded even with `--include-default-customizations=false`; explicit bundle rules override behavior.
6. **Safe Deterministic Execution (`safe_executor.py`):** Allowlisted operations only, canonical workspace containment, path traversal & `raw/` write blocks, atomic writes, independent `ApprovalManager.can_execute(...)` gate, and audit log.
7. **Live Permission Observation:** In-workspace read-only file reads auto-allowed in `default` mode (`perm_callbacks=0`); local execution boundary enforces safety independently.

### Phase 4.8A — Antigravity CLI/ACP Integration Feasibility *(VERIFIED LIVE)*
- **CLI & Auth Verified:** Updated `<USER_HOME>\AppData\Local\agy\bin\agy.exe` from `1.1.27` → **`1.6.1`**. Authenticated via Google OAuth (`agy login --status`: `Signed in (Google OAuth).`), tier **`Google AI Pro · Trial` (`g1-pro-tier`)**.
- **Models & Quota Visibility:** 8 models live (`gemini-helium-{low,medium,high,xhigh}`, `gemini-4-hydrogen-{low,medium,high,xhigh}`). `agy usage --json` reports weekly + 5-hour buckets and reset timestamps (e.g., before → after 3 live ACP calls: weekly `89.37% → 88.97%`, 5-hour `84.87% → 83.28%`).
- **Live ACP Server Capabilities (`agy acp --stdio --sandbox`):** `loadSession: true`, `promptCapabilities: {image: true, audio: true, embeddedContext: true}`, `sessionCapabilities: {resume, close, load, list, additionalDirectories, fork}`, `mcpCapabilities: {http: true}`, `_meta.antigravity: {tier, systemPrompt.append, autoReview, turnUsage}`.
- **Live Tests Passed:** `initialize`, `session/new`, valid structured proposal (`prop_live_001`), full subprocess restart + `session/load` remembering `prop_live_001` and returning `prop_live_002` (`cover_visual_keep_narration`), dual-project distinct sessions, and native base64 image analysis of `sheet_001.jpg` (accurately identified 15 frames, 4×4 grid, "Ocean Tides" hoodie, purple astronaut laptop wallpaper, and `kf_0006` timestamp `00:00:17.668`).
- **Important Compatibility Finding:** Workspace `.agents/rules/project-instructions.md` was **not** auto-loaded into `agy acp --stdio` context. Future dashboard integration must explicitly pass concise project instructions (e.g., via `_meta.antigravity.systemPrompt.append` or initial session prompt).
- **Local POC & Regressions (`scripts/agent_integration/`):** `8/8` offline mocked ACP suites pass; refuses `--dangerously-skip-permissions`; zero secrets stored.
- **Fallback:** Manual **Antigravity IDE** workflow remains preserved; **Gemini Web** remains the fallback for full video understanding until direct ACP audio/video attachment is separately live-tested.

### Phase 4.11 — Local Dashboard, Live ACP, Gemini Handoff & Storage/Archive Policy *(Finalized)*
- **Localhost Dashboard (`dashboard/`, `scripts/launch_dashboard.py`):** Starlette `1.11.2` + Uvicorn `0.58.0` bound strictly to `http://127.0.0.1:8765`, CSRF origin guard, regex `project_id` validation, HTTP `Range` (`206 Partial Content`) MP4 streaming, 5 focused workspaces (`Editor`, `Transcription`, `Assets`, `Projects`, `Settings & Storage`). Uses a zero-install ES6/HTML5/CSS3 dark-theme SPA (React-ready over the typed REST API) with `rAF` playhead, drag scrubbing with seek coalescing, `loadedMediaKey` anti-reset guard, `loadToken` stale-response guard, and bounded auto-stopping job polling.
- **Live ACP Prompt Integration (`dashboard/acp_service.py`):** Full dashboard -> background job -> `agy acp --stdio --sandbox` -> `agent_message_chunk` extraction -> strict `validate_proposals_payload` -> persisted pending proposal + prompt history workflow reusing `scripts/agent_integration/`. Live acceptance test passed on `_live_acp_test` (`prop_acp_001`, `reused_session=true`, `valid=true`, `≈0.043%` quota delta).
- **Dashboard-Assisted Gemini Web Handoff (`dashboard/gemini_handoff.py`):** Batch status, prompt inspection, Markdown-fence-tolerant JSON response import, and strict validation (rejects malformed JSON, missing, duplicate, and unknown segment IDs; preserves uncertainty flags).
- **Storage, Cloud Archive & Post-Export Cleanup (`dashboard/storage_service.py`):** Local editing allocation remains **`130 GB`** (`os.scandir`/`os.walk` with directory pruning). User has **`~5 TB`** cloud storage available (provider unconfigured; configurable provider-independent archive destination in `config/storage_settings.json`). Phase 4.11 provides **dry-run cleanup planning only** with an inventory SHA-256 hash; actual deletion of temporary files requires verified final export (Phase 10) and explicit inventory-bound human approval. `raw/`, `assets/`, `models/`, `.venv/`, `config/`, `docs/`, `scripts/`, `motion-engine/`, and `.agents/` are strictly protected.

### Phase 5A — Creative Editing Quality & Aesthetic Rules *(Finalized Principles)*
- **Experienced Human-Editor Mindset:** Speaker's face, expressions, personality, and storytelling are the primary visual content. Authenticity and engagement take priority over template consistency. Technical test completion does **not** establish creative acceptance.
- **Branding Palette Is Optional:** Midnight Navy (`#16213E`), Coral (`#FF6F59`), Cream (`#F7EFE2`), and Sand (`#EFE6D6`) are an **optional preset**, never a mandatory theme. Avoid corporate lower thirds, forced large quote boxes, permanent channel branding, navy empty regions, or decorative draft labels inside footage.
- **Project Publishing Config Required:** Before rendering creative plans, confirm content type, publishing destination, aspect ratio, resolution, FPS, editing intensity, and reference profile. **Render only the selected publishing format** unless the user explicitly asks for additional versions.
- **Adaptive Composition & Smooth Camera Work:** Support centered-landscape (clean/blurred/contextual backdrop — never permanent empty navy bars), face-focused full-screen portrait crop from high-res source, contextual split-screen, fullscreen B-roll, and return-to-speaker. Support instant punch-in/out and smooth eased push-in/pull-out with configurable anchors and honest localization status.
- **Face-Safe Graphics & Honest References:** Reposition/resize/omit overlays that conflict with eyes/mouth/expressions. Never claim to have analyzed inaccessible URLs; support manual local reference clips and Gemini Web reference-analysis JSON import.

---

## 7. Permanent Reporting & Token Optimization Policy

Applies to **all future development phases**:
1. **Detailed Local Report:** Store complete technical details, test evidence, benchmarks, file changes, limitations, and acceptance checks in `docs/reports/PHASE_<number>_REPORT.md`.
2. **Concise Status Tracker:** Maintain [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) with completed/current/remaining phases, verified capabilities, blockers, permanent decisions, and deferred requirements (no unnecessary duplicates).
3. **Compact Chat Summary:** End every phase in chat with a **`CHATGPT REVIEW SUMMARY`** (~300–600 words, sections A–K: status, implemented capabilities, test results, performance/quota, critical findings, remaining limitations, files changed, architecture changes, user decisions required, recommended next phase, full report path). Never omit exact errors or failures, and clearly distinguish *implemented*, *mock tested*, *live verified*, *advertised/untested*, *unsupported*, and *deferred*.

---

## 8. Hardware, Storage & Preserved Workspace Inventory

- **System:** Intel i5 13th Gen HX | RTX 4050 | 16 GB RAM | Windows 10 (PowerShell 5.1) | Max **130 GB** editing storage | **`$0`** additional software/API budget.

| Path | Current Size (approx.) | Role / Status |
| :--- | ---: | :--- |
| `scripts/segment_audio.py` | — | Phase 4.7.3 Silero VAD speech segmentation (`manifest.json`). Completed & preserved. |
| `scripts/prepare_gemini_batches.py` | — | Phase 4.7.9 Gemini Web audio batch preparation (`batch_manifest.json`, prompts, checklist). Completed & preserved. |
| `scripts/validate_gemini_batches.py` | — | Phase 4.7.10 batch validation, human review state, selective retry & consolidation. Completed & preserved. |
| `scripts/import_transcript.py` | — | Phase 4.7.5/4.7.6 exact-ID transcript import & source timestamp merge. Completed & preserved. |
| `scripts/transcribe.py` | — | Legacy local `faster-whisper` transcription utility (`local_files_only=True`). Preserved. |
| `motion-engine/` | ~481 MB | Remotion 4.0.550 + React 19.3.1 + TypeScript 5.9.3 project. Preserved working component. |
| `.venv/` | ~3.03 GB | Python 3.14.0 virtual environment pinned in `requirements-lock.txt`. Preserved. |
| `models/` | ~464 MB | Local Hugging Face cache (`Systran/faster-whisper-small`). Do not download additional models. |
| `raw/` | ~68 MB | Original source footage. Read-only / non-destructive. |
| `cache/` | — | Intermediate artifacts (`audio/`, `segments/`, `transcripts/`, `analysis/`). |
| `config/` | — | Canonical configuration & [creator-reference-profiles.md](config/creator-reference-profiles.md). |
| `output/` | ~0.5 MB | Rendered outputs (e.g., `StudioTest.mp4`). |
| `assets/` | — | `fonts/`, `generated/`, `logos/`, `luts/`, `music/`, `sfx/`, `stock/`. |
| `.agents/rules/`, `.agents/skills/` | — | Project-level Antigravity agent rules and skills. |
