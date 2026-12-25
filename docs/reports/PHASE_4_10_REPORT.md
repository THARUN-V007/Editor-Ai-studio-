# Phase 4.10 Technical Report — Architecture Update & Non-Destructive Timeline Execution

**Date:** 2026-12-22
**Status:** **Complete (VFR PTS bug fixed to `|V-A|=0.01 ms`, human approvals committed as `rev_0002_7217a0`)**
**Project Root:** `<PROJECT_ROOT>`
**Additional Expenditure:** `₹0.00` / `$0.00`

---

## 1. Task A — Finalized Streamlined Architecture & Roadmap
- Updated [ARCHITECTURE.md](../../ARCHITECTURE.md) with the 10-component final stack (Antigravity/ACP, Gemini Web, ACP audio supplementary, Python, FFmpeg/PyAV, OpenCV, Remotion, React, local storage `130 GB`, CapCut rare manual fallback).
- Removed mandatory HyperFrames, standalone Reanimate phase, Haskell Reanimate, extra local Whisper/Indic models, Blender/AE, unnecessary MCPs, local generative video, continuous scraping, cloud rendering, and direct CapCut integration (kept as deferred/optional).
- Added permanent **Reusable Motion Graphics Library** pipeline, **~7-day Lightweight Trend Intelligence**, and **Production Requirements** (export verification, real creative benchmarks, asset library, selective rerendering, crash recovery, storage management, telemetry).
- Updated active roadmap: **Phase 4.10** → **Phase 4.11 (Minimal Functional React Dashboard)** → **Phase 5** → **6** → **7** → **8** → **9** → **10**.

## 2. Step B3 — Root-Cause A/V Synchronization Verification
| Source File | Container Start | Video Start / Dur | Audio Start (raw / s) | Audio Stream Dur | Extracted WAV Dur | First 3 Video PTS | First 3 Audio PTS |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `raw/phase4_real_test.mp4` | `0.0s` | `0.0s` / `47.5587s` | `3533/48000` (`0.073604167s`) | `47.424s` | `47.424s` | `[0.0, 0.033211, 0.066422]` | `[0.073604, 0.094937, 0.116271]` |
| `raw/phase4_test.mp4` | `0.0s` | `0.0s` / `10.395156s` | `4781/48000` (`0.099604167s`) | `10.240s` | `10.240s` | `[0.0, 0.033211, 0.066422]` | `[0.099604, 0.120938, 0.142271]` |

- **Root Cause Verified:** Legitimate mobile MP4 audio stream start timing (`3533/48000s` and `4781/48000s`). Phase 4.7 WAV extraction dropped the leading offset, so `wav_time + offset ≈ video_time`.
- **Fix in Preview Renderer:** Decodes audio/video by **raw container PTS** (without subtracting `a_start`) and pads leading/trailing silence precisely.
- **Unmodified:** Existing Phase 4.7 transcript files were **not** shifted. Perceptual lip sync remains labeled `unverified_requires_human_preview`.

## 3. Modules Implemented (`scripts/timeline/`)
- [__init__.py](../../scripts/timeline/__init__.py) — Exact `fractions.Fraction` helpers, half-open `[start, end)` overlap/merge math.
- [sync_verifier.py](../../scripts/timeline/sync_verifier.py) — Stream PTS / WAV offset verifier (`sync_verification.json`).
- [engine.py](../../scripts/timeline/engine.py) — Three versioned timelines (`source_inventory`, `assembly_timeline`, `edited_timeline`), repeated occurrence support, ambiguity detection, ripple/non-ripple removal, audio-only mute, protected intervals, logical tracks, and effect anchor remapping/partial-trim/orphaning.
- [history.py](../../scripts/timeline/history.py) — Undo, redo, named checkpoints, diffs, and atomic JSON commits.
- [preview_renderer.py](../../scripts/timeline/preview_renderer.py) — PyAV `libswscale` + `libx264 veryfast` (optional `h264_nvenc` fallback) draft preview renderer with deterministic content-based cache key, explicit black+silence gaps, audio mute, and atomic validation-before-replace.
- [run_timeline_phase410.py](../../scripts/run_timeline_phase410.py) — Generates real `phase4_real_test` artifacts + draft preview MP4 without auto-approving any proposal.

## 4. Final Timing Verification & Human Approval Commit (`phase4_real_test`)
- **Output Timing Discrepancy Root Cause:** Source `raw/phase4_real_test.mp4` is VFR at `~30.110 fps` (`32220000/1070071`), so the `41.800s` retained span contains `1,259` real frames. Previously assigning `rf.pts = v_cursor` at `30/1` CFR stretched video to `41.9667s` (`|V-A| = 153.33 ms`).
- **Deterministic Fix (`preview_renderer.py` v4.10.1):** Switched video encoder `time_base` to `1/90000` and preserved each frame's true edited PTS (`pts_ticks = round((edited_v_offset_s + (pts_s - si)) * 90000)`). Zero frames dropped.
- **After Fix Measurements:**
  - Container duration: `41.833033s`
  - Video stream: `1,259` frames, `stream_dur = 41.813344s`, `first = 0.019689s`, `last = 41.799700s`, `tb = 1/90000`
  - Audio stream: `2,007,040` samples (`1,960 × 1,024`), `stream_dur = 41.813333s`, `first = 0.000000s`, `last = 41.792000s` (`+13.33 ms` standard trailing AAC 1024-sample frame padding vs `41.800s`)
  - **`|Video - Audio|`:** **`0.01 ms`** (down from **`153.33 ms`**!)
- **Performance:** `6.371s` cold render | `2,472,789 B` (`2.36 MB`) | `1.225 MB` peak Python mem | `cache_hit=True` on rerun.
- **Human Approvals Committed (`origin=actual_human`):**
  - `prop_001` (`0.000–3.700s` remove, ripple) — **APPROVED & EXECUTED**
  - `prop_003` (`45.500–47.5587s` remove, ripple) — **APPROVED & EXECUTED**
  - `prop_004` (`19.128–20.264s` reflective pause) — **PRESERVED & APPROVED**
  - Remaining **13** Phase 4.9 proposals remain **`pending`**.
- **Committed Revision:** **`rev_0002_7217a0`** (`projects/phase4_real_test/timeline/edited_timeline.json`, `approvals.json`, `timeline_history.json`). Duplicate execution verified **blocked**.
- **Raw SHA-256 Preserved:** `True`.
- **Preview File:** \projects/phase4_real_test/timeline/previews/phase4_real_test_draft_480p.mp4\ *(Historical local artifact — intentionally excluded from the public repository)*

## 5. Artifacts Generated (`projects/phase4_real_test/timeline/`)
- `source_inventory.json`, `assembly_timeline.json`, `edited_timeline_draft.json`, `timeline_mapping.json`, `timeline_history.json`, `timeline_review.md`, `sync_verification.json`, `previews/phase4_real_test_draft_480p.mp4`, `previews/phase4_real_test_draft_480p.json`.

## 6. Test & Regression Results (24 / 24 PASS, `0` Live Quota)
- `test_timeline.py`: **4/4 PASS** (repeated-source ambiguity, protected block/ripple/non-ripple/mute/anchors/orphans, undo/redo/checkpoint/diff, mixed 30/60fps no-audio gap preview `0.095s` + cache hit).
- `test_creative_director.py`: **6/6 PASS**.
- `test_mock_acp.py`: **8/8 PASS**.
- `test_hardening_48a4.py`: **6/6 PASS**.

## 7. Known Bug Fixes & Remaining Limitations
- Fixed two bugs caught during testing: (1) non-deterministic UUIDs in preview cache key, (2) explicit `time_base` on video/audio frames in PyAV MP4 muxer for mixed 30/60fps clips.
- Real-world 1080p60 footage has not been tested (synthetic 30/60fps fixture verified only).
- Perceptual lip sync requires human review of the draft preview MP4.
- All 16 creative proposals for `phase4_real_test` remain **`pending`**; deferred ops (BGM/SFX, stock/memes, zoom, grading, captions) are stored as anchors/metadata only.
