# Tharun AI Studio V1 — Complete Remaining Implementation Roadmap

**Current Verified Checkpoint:** **Phase 5B.4** (Technically complete; awaiting human workflow acceptance).  
**Status Legend:** `Implemented` | `Partially Implemented` | `Planned (Not Implemented)`.

> This roadmap covers **only** completing **Tharun AI Studio V1** as a standalone local-first AI-powered video editing application with an interactive dashboard.

---

## Remaining Phase 5B.4 Validation & Hardening (`Partially Implemented`)

**Objective:** Close all technical debt and perform full real-media human workflow acceptance before starting Phase 6.

- **Existing Reusable Modules:** `dashboard/server.py`, `scripts/visual_editing/{operation_registry,compositor,incremental_preview,remotion_runner}.py`, `scripts/assets/{registry,sourcing,remote_import}.py`.
- **Remaining Tasks:**
  1. Resolve `TD-01` (render silent/black gap chunks in `incremental_preview.py`).
  2. Resolve `TD-02` (use `source_sha256` instead of filename+size in chunk cache keys).
  3. Resolve `TD-03` (multi-source `sources_map` in `api_execute_visual_plan`).
  4. Resolve `TD-04` (template source + dims + fps + asset hash in `remotion_runner.py`).
  5. Test live **Pixabay** / **Pexels** connectivity with optional user-supplied API keys.
  6. Test live **Wikimedia Commons** factual image search + safe URL download + provenance verification.
  7. Verify actual dashboard → Remotion → compositor transparent PNG overlay on a real approved graphic.
  8. Test real 1080p60 and multi-clip timelines; verify smooth mouse playhead dragging and revision consistency.
- **Definition of Done:** All `TD-01`–`TD-04` fixed with regression tests; user explicitly accepts preview/cut/zoom/asset/motion workflow.

---

## Phase 6 — Complete Intelligent Audio Engine (`Planned — Not Implemented`)

**Objective:** Deliver clean, broadcast-ready dialogue, context-aware BGM, SFX, and intelligent sidechain ducking while preserving separate tracks and deliberate pauses.

- **Existing Dependencies / Reusable Modules:** `scripts/timeline/engine.py`, `scripts/segment_audio.py`, `scripts/visual_editing/operation_registry.py` (`add_bgm`, `add_sfx` already registered as `Phase 6`), `scripts/assets/registry.py`, `pyav`, `soundfile`, `librosa`, `scipy`, `numpy`, optional `ffmpeg`.
- **Proposed New Modules:**
  - `scripts/audio/inventory.py` — audio stream inventory, channel/sample-rate normalization (`48 kHz` stereo float32 working bus), narration vs. silence detection.
  - `scripts/audio/cleanup.py` — high-pass filter, gentle spectral noise reduction (`scipy`/`librosa`), breath/room-tone handling without metallic artifacts, deliberate-pause protection.
  - `scripts/audio/loudness.py` — integrated LUFS / true-peak measurement and dialogue normalization (target `-14` to `-16 LUFS` for web/shorts, `-1.0 dBTP` ceiling).
  - `scripts/audio/mixer.py` — multi-track mixer keeping **Narration**, **BGM**, **Meme Dialogue**, and **SFX** independent; attack/release envelope ducking driven by narration RMS/VAD; fade-in/fade-out/crossfades; loop/trim music shorter than timeline; music continuity across cuts.
  - `scripts/audio/sfx_library.py` — licensed BGM/SFX sourcing metadata & local import (never downloads protected music).
  - `scripts/audio/waveform.py` — compact peak-array JSON generator for dashboard waveform rendering.
- **Required Data Structure (`audio_mix_plan.json`):** `base_revision_id`, `tracks[]` (`narration`, `bgm`, `sfx`, `supporting_media`), per-clip `gain_db`, `muted`, `fade_in_s`, `fade_out_s`, `ducking_config` (`threshold_db`, `ratio`, `attack_ms`, `release_ms`, `floor_db`), `cleanup_preset`, `target_lufs`, `mix_revision_id`.
- **Backend Endpoints (Planned):** `GET/POST /api/projects/{pid}/audio/plan`, `GET /api/projects/{pid}/audio/waveform`, `POST /api/projects/{pid}/audio/preview-ab` (before/after comparison WAV), `POST /api/projects/{pid}/audio/render-mix`.
- **Dashboard Controls:** Per-track mute/gain sliders, waveform track overlay, before/after toggle, BGM/SFX import & binding, ducking intensity slider, non-destructive mix revision history.
- **Edge Cases:** Silent clips, multiple speakers, overlapping background speech, varying input levels, missing audio stream, music shorter than timeline, mixed `44.1/48 kHz` sample rates.
- **Safety Rules:** Keep meme & B-roll audio **muted by default** unless explicitly approved; never alter original `raw/` audio; never fetch copyrighted music.
- **Acceptance Criteria:** Zero clipping (`peak <= -1.0 dBTP`), audible intelligibility improvement without robotic artifacts, smooth ducking around narration and natural pauses, `|V-A| <= 20ms`.

---

## Phase 7 — Colour Correction and Grading (`Planned — Not Implemented`)

**Objective:** Natural, skin-tone-preserving exposure/white-balance correction and optional scene-aware creative grading across mixed lighting and clips.

- **Existing Reusable Modules:** `scripts/visual/analysis.py`, `scripts/visual_editing/operation_registry.py` (`color_correction` registered as `Phase 7`), `compositor.py`, `opencv-python`, `numpy`, `pillow`, optional FFmpeg LUT/filtergraph.
- **Proposed New Modules:**
  - `scripts/color/analyzer.py` — frame histogram, exposure/clipping stats, white-balance cast estimate, skin-tone ROI tracking (reusing approximate face anchors).
  - `scripts/color/grader.py` — deterministic exposure, contrast, shadow/highlight roll-off, white balance, saturation, and optional `.cube` 3D LUT application in linear/Rec.709-safe math.
  - `scripts/color/presets.py` — subtle creator-friendly optional presets (never mandatory stylized AI looks).
- **Required Data Structure (`color_grade_plan.json`):** `base_revision_id`, per-segment or global `exposure_ev`, `temperature`, `tint`, `contrast`, `highlights`, `shadows`, `saturation`, `lut_path`, `lut_intensity`, `enabled`, `grade_hash`.
- **Dashboard Controls:** Original-vs-graded split slider, exposure/WB/contrast/saturation sliders, per-clip match-to-reference button, manual override, enable/disable toggle, preview cache invalidation bound to `grade_hash`.
- **Edge Cases:** Indoor/outdoor transitions, mixed lighting, bright background screens/laptops, underexposed/overexposed clipped highlights, HDR→SDR tone-mapping awareness, skin-tone protection.
- **Acceptance Criteria:** Natural skin tones preserved; no crushing/clipping introduced; matched consistency across multi-clip cuts; fast cache invalidation.

---

## Phase 8 — Intelligent Animated English Captions (`Planned — Not Implemented`)

**Objective:** Generate natural, readable, dynamic English captions **strictly after** the final edited timeline is approved.

- **Existing Reusable Modules:** `scripts/segment_audio.py`, `scripts/prepare_gemini_batches.py`, `scripts/validate_gemini_batches.py`, `scripts/import_transcript.py`, `dashboard/gemini_handoff.py`, `motion-engine/`, `operation_registry.py` (`caption_emphasis_hint` registered as `Phase 8`).
- **Mandatory Workflow:**
  1. Lock approved final edited timeline revision.
  2. Extract edited narration audio track separately (excluding muted B-roll/meme audio).
  3. Prepare Gemini Web batches from the edited narration.
  4. Import Tamil/Tanglish transcription + natural English translation JSON; validate strictly.
  5. Resolve uncertain segments via manual review.
  6. Align English phrases to spoken phrase intervals (phrase rhythm — **not** Tamil phoneme lip-matching).
  7. Group into default **3–5 words** per animated card (optional single-word emphasis for key statements).
  8. Apply dynamic non-obstructing placement/size/typography (avoiding eyes, mouth, faces, and safe zones; support full-screen cutaways).
  9. Allow manual text/timing/position editing and approval.
  10. Export structured JSON + `.srt` / `.ass` + render animated Remotion caption layer for final export.
- **Genre Policy:** Narrative & short vlogs **enabled by default**; long vlogs **disabled by default** (manual opt-in); meme dialogue **excluded by default**.
- **Invalidation Rule:** Any timeline cut/trim after caption approval invalidates and selectively regenerates only affected caption ranges.
- **Acceptance Criteria:** Zero face obstruction, accurate phrase timing, natural English phrasing, reversible manual edits, cleanly rendered over both speaker and cutaway segments.

---

## Phase 9 — Complete Production Dashboard (`Planned — Not Implemented`)

**Objective:** Elevate the existing Starlette-backed SPA into a smooth, reliable standalone editing application without mandatory framework rewrites.

- **Proposed Refactors:**
  - Split `dashboard/server.py` into Starlette sub-routers (`projects`, `timeline`, `proposals`, `visual`, `audio`, `color`, `captions`, `assets`, `export`).
  - Modularize `dashboard/static/app.js` into ES modules (no build step required unless complexity genuinely demands React/TypeScript).
- **Target Full UI Surface:** Multi-track timeline (video thumbnails, audio waveforms, visual/stock/graphics/narration/BGM/SFX/caption tracks), original-vs-edited comparison view, smooth continuous left-click playhead scrubbing, independent timeline zoom + frame stepping, named checkpoints, Gemini Web handoff, Reference workspace, Asset sourcing, Motion/Audio/Colour/Caption inspectors, Storage/Provider settings, and Final Export dialog.
- **Action Terminology (Permanent):** **Approve** (authorize) · **Apply** (commit edit) · **Update Preview** (low-res draft) · **Export Final Video** (source-quality output).
- **Proposed Performance Acceptance Targets *(not yet verified benchmarks)*:**
  - Playhead visual follow: `< 16 ms` (`rAF`).
  - Scrub seek dispatch: `<= 85 ms` p95 on GOP-15 preview.
  - Zero unnecessary `<video>` reloads on approval/polling updates.
  - Stable memory over 30+ minute multi-clip sessions.
- **Verification:** Real automated browser interaction tests + explicit human usability sign-off.

---

## Phase 10 — Final Export, Cloud Archival & Production Reliability (`Planned — Not Implemented`)

**Objective:** Render post-ready final videos directly from **original source media** (never upscaling 480p previews) and safely manage local storage (`130 GB` cap) with `~5 TB` cloud archival.

- **Proposed New Modules:**
  - `scripts/export/final_exporter.py` — full source-resolution pipeline combining approved timeline, multi-source media, visual effects, Remotion graphics (at target resolution), approved audio mix, colour grade, and enabled captions.
  - `scripts/export/validator.py` — verifies duration, frame cadence, codec, resolution, loudness, `|V-A|` sync, and full decodability before marking export complete.
  - `scripts/storage/archiver.py` — provider-independent archive manifest, checksum verification, space-recovery estimator, and approval-gated cleanup executor.
- **Supported Export Options:** Landscape/portrait, `1080p` / `4K` (where source & hardware permit), `30fps` / `60fps`, VFR-safe normalization, H.264 & optional H.265, GPU encoding (`h264_nvenc`/`hevc_nvenc`) with automatic CPU fallback, progress reporting, cancellation, stale-revision guard, and optional-effect skip confirmation.
- **Cleanup & Archive Safety Rules:**
  - Never delete `raw/`, essential project metadata, source code, or verified final outputs.
  - Require verified final export + checksummed archive + explicit inventory-bound human approval before removing any temporary artifact.
- **End-to-End Representative Matrix:** Narrative talking-head, short vlog, long multi-clip vlog, landscape→portrait, native portrait, `1080p60`, `4K30`, VFR, missing media, interrupted render, insufficient storage, quota exhaustion, optional stock failure, stale approval, and project restore after restart.

---

## Consolidated Testing, Failure-Recovery & Acceptance Matrix

> **Note:** All tests and numeric thresholds below are **proposed future acceptance criteria**, not claimed as implemented or executed.

| Phase | Required Deterministic & Integration Tests | Failure / Recovery & Human Acceptance |
| :--- | :--- | :--- |
| **5B.4 Validation** | Incremental cache invalidation (`source_sha256`), media-gap preservation (`TD-01`), multi-source rendering (`TD-03`), actual Remotion PNG overlay execution, asset availability/failure handling, active revision vs. preview consistency. | Optional missing assets never block valid preview; smooth continuous mouse playhead dragging verified by human reviewer. |
| **6 — Audio** | Silent/missing audio, multi-speaker & overlapping dialogue, music shorter than timeline, mixed sample rates (`44.1/48 kHz`), voice level shifts, deliberate pause preservation, ducking attack/release, BGM continuity across cuts, clipping/gain ceiling (`<= -1.0 dBTP`), missing SFX, mix revision restore. | Graceful fallback when SFX/BGM missing; zero robotic cleanup artifacts; audible intelligibility accepted by human review. |
| **7 — Colour** | Mixed lighting, natural skin tones, bright laptop/background screens, underexposed footage, already-clipped highlights, multi-clip consistency, HDR/SDR awareness, grade change invalidating affected previews, manual grade restore. | Never crushes shadows/highlights beyond source limits; natural look verified in original-vs-graded comparison. |
| **8 — Captions** | Tamil/Tanglish → natural English, uncertain transcription review, phrase-level timing, animated 3–5 word groups, single-word emphasis, platform safe areas (no face obstruction), full-screen cutaway captioning, long-vlog/meme defaults (off), timeline change invalidation, missing fonts/render failure, manual text/timing edits. | Missing font fails visibly without corrupting export; phrase rhythm and readability accepted by human review. |
| **9 — Dashboard** | Continuous left-click `#playhead` dragging, frame-by-frame stepping, zoom & horizontal scrolling, multi-track controls, rapid seeking, undo/redo/revision restore, approval vs. apply vs. render states, job completion/errors, stale frontend/backend mismatch, reload persistence, multi-project isolation. | Proposed targets *(unverified)*: `<16ms` rAF playhead, `<=85ms` p95 seek on GOP-15 preview, zero reload on polling; human usability sign-off required. |
| **10 — Final Export** | Source-resolution rendering (never upscaling 480p), mixed `30/60fps`, VFR, multi-clip, landscape/portrait, approved effects/audio/grade/captions included, interrupted render, unavailable GPU encoding + CPU fallback, insufficient storage, stale approvals, optional vs. essential assets, output decodability/sync, cloud archive interruption + checksum verify, cleanup approval & protected files. | Zero raw/project metadata deletion without explicit inventory-bound approval; checksummed archive verified before local cleanup. |

**Multi-Output Production Target (Flexible):** Where footage supports it, V1 aims to handle **~4–5 short-form edits + 1 long-form edit** per cycle (typical raw footage `5–15 min`, plus longer vlogs), reusing validated transcripts/visual analysis and permitted asset caches while keeping independent timelines, approvals, and verified final exports within `130 GB` local / `~5 TB` cloud / `₹0` mandatory paid API constraints.

