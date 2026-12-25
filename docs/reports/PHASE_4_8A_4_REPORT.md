# Phase 4.8A.4 Technical Report — Production Integration Hardening

**Date:** 2026-12-22
**Status:** **Complete (with documented global-plugin contamination & permission-callback limitations)**
**Project Root:** `<PROJECT_ROOT>`
**CLI / Auth:** `<USER_HOME>\AppData\Local\agy\bin\agy.exe` v`1.6.1` | Google OAuth (`Google AI Pro · Trial`, `g1-pro-tier`)
**Additional Expenditure:** `₹0.00` / `$0.00`

---

## 1. Root Cause & Context Isolation (Step 2)
- **Root Cause:** `structural-biology/rules/AGENTS.md` originates from the user-level global Antigravity plugin configuration (`<USER_HOME>\.gemini\config\plugins\structural-biology\rules\AGENTS.md`). It remained reported as present (`structural_biology_rule_present: true`) even when launching `agy acp --stdio --sandbox --include-default-customizations=false`.
- **Risk / Status:** Global instruction contamination is **not fully eliminated** at the plugin level (unrelated plugins were **not** modified or deleted without permission).
- **Mitigation Implemented & Verified Live:** [context_bundle.py](../../scripts/agent_integration/context_bundle.py) emits a compact, versioned bundle (`1,607` chars, `bundle_version=1.0.0`, deterministic SHA-256 `context_hash`) explicitly instructing the agent to ignore unrelated global rules. On live Turn 1 and Turn 2, the agent obeyed the distinctive marker (`THARUNS_TAKE_BUNDLE_OK`) and followed Tharun-AI-Studio rules exclusively.

## 2. Live Bug Fix Discovered During Hardening
- `agy acp` sends `session/update` notifications where `content` can be a `list` (not only a `dict`). This triggered `AttributeError: 'list' object has no attribute 'get'` in the initial probe callback, killing the stdout reader thread.
- **Fixed:** [acp_client.py](../../scripts/agent_integration/acp_client.py) now wraps `on_update(...)` in `try/except`, logging handler errors to stderr without stopping the reader thread. [demo.py](../../scripts/agent_integration/demo.py) guards `isinstance(content, dict)`.

## 3. Actual Human Approval & Execution Gate Results (Step 3)
- Ledger: `temp/phase48a4_human_approval_ledger.json` | Audit: `temp/phase48a4_audit.jsonl`
- **Historical `prop_live_001`:** Preserved in audit history and marked `unverified_historical`. Gate result: **BLOCKED** (`unverified_historical_approval_blocked`).
- **`prop_48a4_reject_02` (`6.0–8.0s`, `remove_video_audio`):** User explicitly **REJECTED** (`origin=actual_human`). Gate result: **BLOCKED** (`not_approved (status=rejected)`).
- **`prop_48a4_keep_01` (`0.0–2.0s`, `remove_video_audio`):** User explicitly **APPROVED** (`origin=actual_human`). Gate result: **AUTHORIZED & EXECUTED** synthetic JSON write (`phase48a4_approved_synthetic_result.json`, removed after check; `raw/` untouched).
- **Duplicate re-execution of `prop_48a4_keep_01`:** **BLOCKED** (`already_executed_duplicate_blocked`).
- **Persistence:** Verified by reloading `ApprovalManager` from disk before running execution gates.

## 4. Live Permission Callback Observation (Step 4)
- Probe: reading harmless isolated file `temp/_perm_probe_48a4.txt` via `agy acp --stdio --sandbox --include-default-customizations=false`.
- Result: returned `HARMLESS_PROBE_OK_48A4` (`11.20s`) with **`perm_callbacks=0`** (server auto-allows in-workspace read-only file access in `default` mode).
- Live `session/request_permission` callbacks remain **advertised/untriggered live** (verified **mocked** in `test_mock_acp.py`). Independent local enforcement in `SafeLocalExecutor` + `ApprovalManager` guarantees safety regardless of agent behavior.

## 5. Direct ACP Audio Test & Gemini Web Comparison (Steps 5–6)
- **Sample:** `cache/audio/phase4_test.wav` (`10.24s`, mono 16 kHz PCM WAV, attached via base64 `{"type": "audio", "mimeType": "audio/wav"}`, **no transcript provided**).
- **Latency:** `15.34s` | **Supported:** **Yes (`LIVE VERIFIED` for this single sample; do not generalize accuracy to all recordings yet).**
- **Decision:** **Gemini Web remains the primary transcription provider.** Native ACP audio is recorded as a promising alternative and verified supplementary creative/vocal analysis capability.

| Field | Gemini Web (`gemini_manual.json`) | Live ACP Native Audio (`agy 1.6.1`) |
| :--- | :--- | :--- |
| **Tamil / Tanglish** | உங்க வாழ்க்கையில உங்களுக்கு பிடிச்ச ஏதாவது ஒரு விஷயத்தை try பண்ணனும்னு நினைச்சு, அதுக்கான முதல் step-ஐ கூட எடுத்து வைக்க முடியாம இருக்கீங்களா? அப்போ correct-ஆன இடத்துக்கு தான் வந்திருக்கீங்க. | உங்க வாழ்க்கையில உங்களுக்குப் பிடிச்ச ஏதாவது ஒரு விஷயத்தை ட்ரை பண்ணனும்னு நினைச்சு, அதுக்கான முதல் ஸ்டெப்ப கூட எடுத்து வைக்க முடியாம இருக்கீங்களா? அப்ப கரெக்டான இடத்துக்குதான் வந்துருக்கீங்க. |
| **Romanized Tanglish** | *(not requested)* | `Unga vaazhkaiyila ungalukku pudicha edhaavadhu oru vishayatha try pannanumnu nenachu, adhukkaana modha step-a kooda eduthu vaikka mudiyama irukkeengala? Appa correct-aana edathukkudhaan vandhurukkeenga.` |
| **English Translation** | Have you ever wanted to try something you love in life, but felt unable to take even the very first step toward it? Then you've come to the right place. | Have you been wanting to try something you love in your life, yet finding yourself unable to take even the first step toward it? Then you've come to the right place. |
| **Loanword Handling** | Kept `try`, `step`, `correct` in Latin script. | Transliterated to Tamil (`ட்ரை`, `ஸ்டெப்ப`, `கரெக்டான`). |
| **Vocal / Creative Notes** | None. | Detected emphasis points, brisk cadence, `~1.5s` rhetorical pause (`00:06–00:07.5`), breath/sigh, and **percussive thud/knock at `~00:07`**; recommended preserving the pause and reviewing audio cleanup/contextual B-roll rather than removing speech. |

## 6. Hardening Modules Implemented & Tested
- [context_bundle.py](../../scripts/agent_integration/context_bundle.py) — Compact versioned project rule bundle + `context_hash` session compatibility check.
- [approval_manager.py](../../scripts/agent_integration/approval_manager.py) — Persistent ledger (`approved`, `rejected`, `modify_requested`, `deferred`, `revoked`), `decision_origin`, content-hash invalidation, duplicate & cross-project blocking.
- [model_router.py](../../scripts/agent_integration/model_router.py) — Routes deterministic tasks locally; routes AI tasks by complexity/quota across `gemini-helium-{low,medium,high}` and `gemini-4-hydrogen-{low,medium,high}` with bounded escalation.
- [quota_manager.py](../../scripts/agent_integration/quota_manager.py) — Parses `agy usage --json` into `NORMAL` / `LOW` / `CRITICAL` / `EXHAUSTED` / `UNKNOWN`, gates AI calls on exhaustion while allowing approved local tasks, idempotency keys.
- [safe_executor.py](../../scripts/agent_integration/safe_executor.py) — Allowlisted read-only/synthetic ops, canonical path containment, traversal & `raw/` write blocks, atomic writes, approval gate, audit log.

## 7. Test Results Summary
- **Live ACP probe (`task-367`):** Context isolation marker `PASS`, direct WAV audio understanding `PASS` (`15.34s`), read-only probe `PASS` (`perm_callbacks=0`). Total wall time: `38.09s`.
- **Live human approval gates:** Historical unverified `BLOCKED`, rejected `BLOCKED`, actual human approved `EXECUTED` (synthetic only), duplicate `BLOCKED` — **4/4 PASS**.
- **Mocked ACP regression (`test_mock_acp.py`):** **8/8 PASS** (`0` live quota).
- **Deterministic hardening (`test_hardening_48a4.py`):** **6/6 PASS** (`0` live quota).

## 8. Quota & Resource Usage
- **Live probe quota delta (3 calls incl. WAV audio):** Weekly `87.40% → 86.78%` (`0.62%` used); 5-hour `76.98% → 74.50%` (`2.48%` used).
- **Exact per-call token counts:** Unavailable from `agy usage --json` top-level `usage` (`0` outside session).
- **Additional expenditure:** `₹0.00` / `$0.00`.

## 9. Remaining Limitations & Risks
- Global plugin rules (`structural-biology/rules/AGENTS.md`) remain visible in ACP context; not deleted without permission. Project isolation relies on explicit bundle injection and local validation/execution gates.
- Live `session/request_permission` callbacks were not triggered for read-only in-workspace access (only mock-verified).
- Native ACP audio accuracy is verified on **one** 10.24s sample only; do not generalize to long/noisy/multi-speaker recordings yet.
- Unresolved A/V sync offsets (`0.073604167s` for `phase4_real_test.mp4`, `0.099604167s` for `phase4_test.mp4`) preserved verbatim.
- Future editing engines, frontend dashboard, captions, BGM/SFX, and asset pipelines remain deferred to Phases 4.9–10.
