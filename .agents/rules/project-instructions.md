# Tharun-AI-Studio — Project Agent Instructions (Enhanced Plan C)

Follow these rules in every task within this workspace. Authoritative references:
- Architecture & roadmap: [ARCHITECTURE.md](../../ARCHITECTURE.md)
- Creator reference profiles (`THARUN'S TAKE`): [config/creator-reference-profiles.md](../../config/creator-reference-profiles.md)

## 1. Current Status & Scope Discipline
- **Enhanced Plan C** is finalized. **Phases 1–5B.4 are TECHNICALLY COMPLETE — AWAITING HUMAN WORKFLOW ACCEPTANCE** (optional-asset partial success, Pixabay/Pexels/Wikimedia settings, Remotion adapters, incremental preview cache, duplicate suppression, `66/66` deterministic + `5/5` Chrome CDP tests passed, `₹0` additional spend).
- **Next phase:** **Phase 6** (do **not** start Phase 6 until the user reviews Phase 5B.4 and explicitly approves).
- **Final Export (Phase 10):** Never describe a 480p preview as a final export; `Export Final Video` must render directly from original source media.
- Prioritize editing quality, accuracy, minimal recurring manual work, and minimal runtime AI quota consumption.
- **Do not install** additional packages, local AI/ML models (including diarization/voice separation), plugins, MCP servers, or paid tools. Additional software/API budget is `$0`, max editing storage is **130 GB**.

## 2. Preserve Existing Working Components
- Inspect existing files before making changes; avoid duplicating docs or scripts.
- Do not modify working components unless explicitly asked (`scripts/segment_audio.py`, `scripts/prepare_gemini_batches.py`, `scripts/validate_gemini_batches.py`, `scripts/import_transcript.py`, `scripts/transcribe.py`, `motion-engine/`, `.venv/`, `requirements-lock.txt`, `models/`).
- Treat `raw/` footage as strictly **read-only and non-destructive**. Local editing storage allocation is **130 GB**; **~5 TB** cloud archive is available (provider-independent, unconfigured). Delete temporary files **only** after verified final export and explicit inventory-bound human approval.
- **Human-Editor Quality Rule (Phase 5A):** Speaker's face, expressions, and storytelling are primary. Midnight Navy/Coral/Cream/Sand is an **optional preset, never mandatory** — avoid corporate lower thirds, forced quote boxes, permanent branding, or draft labels inside rendered footage. Always confirm publishing format before rendering and **render only the selected format**. Never claim technical tests equal creative acceptance, and never claim to have watched inaccessible reference URLs.
- **Interactive editor features must pass real interaction tests, not merely backend tests and screenshots** (e.g., isolated Chrome CDP mouse/drag/zoom/keyboard/focus verification).
- Keep the local dashboard (`dashboard/server.py`, `scripts/launch_dashboard.py`) bound strictly to `http://127.0.0.1:8765` with CSRF origin checks and regex `project_id` validation.

## 3. Architecture & Provider Roles (Enhanced Plan C)
- Independent locally hosted editing app with **Python, FFmpeg, and Remotion** as deterministic local execution engines using **reusable local functions** (do not generate new processing code per video).
- **Antigravity** handles creative editing decisions and prompt-to-structured-decision conversion inside the future dashboard AI panel (CLI/ACP subject to **Phase 4.8A** feasibility; keep manual IDE workflow as fallback).
- Direct post-ready video export from the app; CapCut/Kdenlive optional only in rare advanced cases.
- **Gemini Web** remains the primary transcription and translation provider (no separate paid model API). **ACP native audio** supplements creative/vocal analysis (emphasis, pace, pauses, noise) and does not replace Gemini Web transcription.
- Use **dynamic AI model selection** (`scripts/agent_integration/model_router.py`): run deterministic work locally without AI; route AI tasks by complexity, accuracy, and quota state with bounded escalation.
- On **quota exhaustion**, stop new AI requests, preserve state/pending proposals, and continue approved deterministic local operations only (`quota_manager.py`).
- Require **explicit human approval** for every creative proposal (`approval_manager.py`); unverified historical or synthetic-test approvals cannot authorize production execution. Never use `--dangerously-skip-permissions`.

## 4. Timelines, Sync, Transcription & Review Status
- Maintain separate **original source**, **assembly**, and **edited** timelines. Support mixed resolutions, frame rates, repeated clips, and rearrangements without losing source identity. Never assume source audio timestamps equal source video timestamps.
- **Source A/V Stream Offsets (Handled in Phase 4.10):** `0.073604167s` (`phase4_real_test.mp4`) and `0.099604167s` (`phase4_test.mp4`) are legitimate container offsets; existing transcripts are preserved untouched and `preview_renderer.py` uses raw PTS (`153.33ms → ~0.01ms` on the verified test; not a universal guarantee). Never blindly shift existing timestamps; validate multi-clip, VFR, and `1080p60` projects separately.
- Do **not** treat VAD boundaries as exact word-level timestamps.
- Keep **narration**, **BGM**, **meme dialogue**, and **SFX** tracks separate.
- Use **timestamped keyframes** first; request targeted video segments only when keyframes are insufficient.
- Cache successful transcription responses; show uncertain segments for manual review before retries; support playback, direct approval of correct AI-flagged entries, and manual corrections without unnecessary Gemini calls.
- Distinguish **original Gemini uncertainty**, **human verification status**, and **effective unresolved review status**. Downstream analysis must consume **effective human-reviewed status** (do not treat `seg_0011`'s `[NEEDS REVIEW]` display in `source_transcript.txt` as unresolved).
- Human verification must never bypass structural errors (missing/duplicate/unknown IDs or invalid timestamps).

## 5. Creative Editing, Assets, Manual Controls & Safety
- Follow [config/creator-reference-profiles.md](../../config/creator-reference-profiles.md) as general creative direction to build the distinct **`THARUN'S TAKE`** identity. Request project-specific approval for each video; learned preferences are recommendations only.
- Analyse speech, visuals, context, and creative value before recommending cuts. **Absence of speech must never be the sole reason for removing footage.** Preserve meaningful silent actions, comedy reactions, and dramatic pauses.
- Every proposed supporting asset must include creative reason, speech/visual context, source clip ID, source timestamp, edited placement, duration, overlay/cutaway mode, source reference, licensing status, and approval status. Never substitute stock/generated visuals as factual documentary evidence. Do not auto-download assets without permission. Use marked placeholders + a consolidated missing asset report for unavailable essential material.
- Support manual timestamp-based editing at any stage with explicit timeline selection, stable clip/instance IDs, edit-version binding, ripple deletion default (optional preserve-gap), undo/redo/restore, pre-apply validation, dependent recalculation, and selective reanalysis.
- **Background Voices:** Silero VAD detects speech, not speaker identity. Notify the user on overlapping background speech and offer keep/mute/remove/exclude/optional voice isolation. Do not promise unimplemented diarization/isolation.
- **Protected Footage:** Protected intervals/instances must never receive AI-recommended cuts until manually unlocked. Preferences never override protected intervals or manual instructions.

## 6. Captions, Quality & Runtime Checks (Deferred Phases)
- Generate captions only **after** the final edited timeline is approved (Phase 8), from the edited narration track. Narrative & short vlogs: natural English (3–5 word animated groups, optional single-word emphasis, dynamic non-obstructing styling + manual overrides). English caption words do **not** need 1:1 Tamil lip-movement matching — align by spoken phrase, meaning, and reading rhythm; keep A/V lip sync as a separate technical accuracy requirement. Long vlogs & meme dialogue: **disabled by default**.
- Track runtime telemetry (AI usage, manual time, processing/render time, cache reuse, correction frequency) and distinguish automated technical quality checks from creative judgments requiring user review.

## 7. Permanent Reporting & Token Optimization Policy
- Store full technical phase reports locally at `docs/reports/PHASE_<number>_REPORT.md` and keep [docs/PROJECT_STATUS.md](../../docs/PROJECT_STATUS.md) up to date.
- End every phase in chat with a compact **`CHATGPT REVIEW SUMMARY`** (~300–600 words, sections A–K) instead of repeating full architecture, completed reports, code, or large logs. Never hide failures; label status accurately (*implemented / mock tested / live verified / advertised-untested / unsupported / deferred*).
