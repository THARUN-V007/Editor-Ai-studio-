# Phase 4.11.1 Report — Production-Quality Timeline Interaction & Preview Synchronization

**Date:** 2026-12-23  
**Status:** **Completed** (`6/6` real Chrome CDP interactive tests + `32/32` deterministic regressions = **`38/38` passed**; `0` live AI quota; `₹0` additional spend).  
**Launch Command:** `.venv\Scripts\python.exe scripts/launch_dashboard.py` (`http://127.0.0.1:8765`)

---

## 1. Verified Root Causes
1. **Preview decoding seek tail latency:** Baseline preview (`libx264 veryfast crf=28`, `42` keyframes, `max_gap=1.030s`, no `faststart`) had **`296.00 ms`** worst-case Chrome random seek latency.
2. **Revision / preview collision:** Previews were saved to a single shared filename (`<project_id>_draft_480p.mp4`), so clicking Undo (`rev_0002` `41.80s` → `rev_0001` `47.56s`) immediately created a stale preview mismatch without switching back to a revision-specific cached MP4.
3. **Arrow navigation step:** Left/Right arrows stepped `±1.0s` instead of `±1 frame` (`1 / actualFps`), ignoring preview FPS and offering no `Shift+Arrow` second stepping.
4. **Zoom & ruler interactions:** Missing `-`/`+` zoom buttons, missing `Ctrl+Wheel` cursor-anchored zoom, missing drag-edge auto-scroll, missing ruler click-to-scrub, and overlapping penultimate/final ticks (`40s`/`41.8s`).
5. **Conflated timeline states:** Scrubbing did not cleanly separate `visualTime`, `requestedSeekTime`, and `videoEl.currentTime`, or safely pause/resume playback during drag.

---

## 2. Proxy Encoding Benchmark (Real Chrome CDP Random Seek)

Measured in isolated headless Chrome across 12 random seek targets on `phase4_real_test` (`41.8s`, `854x480@30fps`):

| Variant | Encode Time | Size | Keyframes | Max KF Gap | Avg Seek | **p95 / Max Seek** |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline_existing` | n/a | `2.473 MB` | `42` | `1.030s` | `54.32 ms` | `296.00 ms` |
| **`b_gop15_fastdec` (SELECTED)** | `13.75s` | **`4.347 MB`** | `84` | `0.498s` | **`31.96 ms`** | **`77.10 ms`** |
| `c_gop6_ultra` | `11.23s` | `12.846 MB` | `210` | `0.199s` | `40.28 ms` | `83.20 ms` |
| `d_intra_g1` | `10.12s` | `21.776 MB` | `1259` | `0.033s` | `48.06 ms` | `128.40 ms` |
| `e_nvenc_gop15` | `9.51s` | `6.378 MB` | `84` | `0.498s` | `73.50 ms` | `168.60 ms` |

**Selection rationale:** `b_gop15_fastdec` (`libx264 veryfast crf=26 tune=fastdecode bf=0 g=15 +faststart`) beat **both** all-intra (`21.8 MB` range I/O penalty) and NVENC (`168.6 ms` max) with **3.8× lower worst-case seek latency** (`296ms → 77.1ms`, well under `150ms` target) at only **`4.35 MB`**. Final export quality is completely unaffected.

---

## 3. Implemented Fixes
- **`scripts/timeline/preview_renderer.py` (`4.11.1`):** Adopted `b_gop15_fastdec` (`gop_size=15`, `max_b_frames=0`, `tune=fastdecode`, `movflags=+faststart`) while preserving rational PTS sync (`video_tb = Fraction(1, 90000)`).
- **`dashboard/server.py`:** Added revision-specific preview resolution (`_resolve_preview_for_timeline`, `previews/rev_<cache_key[:12]>_480p.mp4`), explicit `preview_state` (`"matching"` | `"stale"` | `"missing"`), and `GET /api/projects/{pid}/media/preview/{cache_key}` (regex-validated). Legacy shared preview stays read-only compatible.
- **`dashboard/static/{index.html,styles.css,app.js}`:**
  - Separated `visualTime`, `requestedSeekTime`, and `videoEl.currentTime`.
  - Added `←`/`→` **frame-step** (`1 / getActiveFps()`, e.g. `0.0333s` @ 30fps) and `Shift+←`/`→` (`±1.0s`); disabled inside inputs/textareas/selects/`contenteditable`.
  - Added `-`/`+` zoom buttons, `Fit (1.0x)`, **`Ctrl+Wheel` cursor-anchored zoom**, **auto-scroll** near viewport edges during drag, **ruler scrubbing**, safe pause/resume during drag, millisecond In/Out (`step="0.001"`), active FPS badge, and tick collision guard.
  - Preserved `SEEK_THROTTLE_MS=45`, `video.seeking` guard, latest-wins final seek on release, zero DOM rebuilds, zero API calls, and zero `video.src` reloads during dragging.

---

## 4. Real Interactive Chrome CDP Test Results (`6/6` PASSED)
Tested via `websockets` + installed Chrome (isolated temp `--user-data-dir`, zero new packages installed):
1. **Click-to-seek (`25%`):** `cur=11.89s`, `playhead=28.4217%` (`375ms` incl. settle).
2. **Continuous forward + reverse drag (35 `mouseMoved` events):** `final_cur=14.268s`, `ph=34.1061%`, **`sameSrc=True`**, **`api_calls_during_drag=0`**.
3. **Zoom `1x/2x/4x/8x` + scroll:** `948px → 1896px (sl=95) → 3792px (sl=664) → 7584px (sl=1801)`.
4. **Frame navigation:** `ArrowRight=0.0333s` (~1 frame @30fps), `Shift+ArrowRight=1.0000s`.
5. **Focus isolation in `#promptInput`:** `paused=True`, `dt=0.0s`.
6. **Layout & console:** `overflow 1366x768=False`, `1920x1080=False`, **`console_errors=0`**.

---

## 5. Regression & Data Integrity Results (`32/32` PASSED)
- `dashboard/test_dashboard.py`: **`8/8`** (honestly reports `rev_0001_617f98`, `47.56s`, `preview_state=stale` — user's active revision was NOT silently overwritten!).
- `scripts/timeline/test_timeline.py`: **`4/4`**.
- `scripts/creative_director/test_creative_director.py`: **`6/6`**.
- `scripts/agent_integration/test_mock_acp.py`: **`8/8`**.
- `scripts/agent_integration/test_hardening_48a4.py`: **`6/6`**.
- **Raw media, approvals, history, transcripts, ACP, Remotion:** Preserved intact.

---

## 6. Remaining Limitations & Honest Classification
- **Implemented & Automated-Tested:** GOP-15 proxy encoding, revision-keyed cache route, CDP mouse/drag/zoom/keyboard/focus tests, tick collision guard, stale preview state.
- **Human Verification Needed:** Subjective feel of mouse scrubbing & playback smoothness in your own browser on `http://127.0.0.1:8765`, and clicking **Render 480p** once if you want a matching `rev_0001_617f98` (`47.56s`) preview alongside the existing `rev_0002_7217a0` (`41.80s`) preview.
- **Known OS Behavior:** Windows `ProactorEventLoop` still logs harmless `WinError 10054` when browsers cancel in-flight HTTP `206` requests (intentionally not globally suppressed).

---

## 7. Files Changed
- `scripts/timeline/preview_renderer.py`
- `dashboard/server.py`
- `dashboard/test_dashboard.py`
- `dashboard/static/index.html`, `dashboard/static/styles.css`, `dashboard/static/app.js`
- `ARCHITECTURE.md`, `docs/PROJECT_STATUS.md`, `.agents/rules/project-instructions.md`
- `docs/reports/PHASE_4_11_1_REPORT.md`
