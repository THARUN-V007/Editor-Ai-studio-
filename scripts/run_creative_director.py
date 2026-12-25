"""CLI entry point for Phase 4.9 AI Creative Editing Director.

Example (real narrative clip via live ACP):
    .venv\\Scripts\\python.exe scripts/run_creative_director.py \
        --project phase4_real_test --genre narrative \
        --clip-id phase4_real_test_5e8cca82 \
        --visual-manifest cache/analysis/phase4_real_test/visual/visual_manifest.json \
        --transcript cache/transcripts/gemini/phase4_real_test/source_transcript.json \
        --validation-state cache/segments/phase4_real_test/gemini_batches/validation_state.json

Example (mocked, zero live quota):
    .venv\\Scripts\\python.exe scripts/run_creative_director.py --mock ...
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from creative_director.director import DEFAULT_AGY_EXE, generate_creative_plan
from creative_director.normalizer import build_normalized_clip, build_normalized_project_input
from creative_director.preferences import PreferenceStore
from creative_director.renderer import write_review_artifacts

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 4.9 AI Creative Editing Director.")
    parser.add_argument("--project", required=True, help="Project ID.")
    parser.add_argument("--genre", choices=("narrative", "short_vlog", "long_vlog"), default="narrative")
    parser.add_argument("--intensity", choices=("auto", "low", "balanced", "high"), default="auto")
    parser.add_argument("--clip-id", required=True, help="Stable source clip ID.")
    parser.add_argument("--visual-manifest", type=Path, default=None)
    parser.add_argument("--transcript", type=Path, default=None)
    parser.add_argument("--validation-state", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--mock", action="store_true", help="Use offline deterministic mocked plan.")
    parser.add_argument("--agy-exe", default=DEFAULT_AGY_EXE)
    args = parser.parse_args()

    out_dir = (
        args.output_dir.resolve()
        if args.output_dir is not None
        else (REPO_ROOT / "projects" / args.project / "creative_plan").resolve()
    )
    pref_store = PreferenceStore(REPO_ROOT / "config" / "editing_preferences.json")
    prefs = pref_store.get_effective_preferences(args.genre, args.project)

    clip = build_normalized_clip(
        source_clip_id=args.clip_id,
        visual_manifest_path=args.visual_manifest.resolve() if args.visual_manifest else None,
        transcript_path=args.transcript.resolve() if args.transcript else None,
        validation_state_path=args.validation_state.resolve() if args.validation_state else None,
    )
    norm_input = build_normalized_project_input(
        project_id=args.project,
        genre=args.genre,
        clips=[clip],
        requested_intensity=args.intensity,
        output_orientation=clip.get("orientation") if clip.get("orientation") in ("landscape", "portrait") else "landscape",
        preferences=prefs["effective"],
    )

    t0 = time.perf_counter()
    try:
        plan, validation, usage = generate_creative_plan(
            normalized_input=norm_input,
            mode="mock" if args.mock else "live",
            agy_exe=args.agy_exe,
            workspace_root=REPO_ROOT,
        )
    except Exception as exc:
        print(f"Creative Director error: {exc}", file=sys.stderr)
        return 1

    usage["elapsed_seconds"] = round(time.perf_counter() - t0, 2)
    paths = write_review_artifacts(out_dir, plan, validation, usage)

    print(
        f"Plan generated: {plan['plan_id']} | mode={usage['mode']} | "
        f"story_sections={len(plan.get('story_map', []))} | "
        f"proposals={len(plan.get('proposals', []))} | "
        f"assets={len(plan.get('asset_requirements', []))} | "
        f"valid={validation['valid']} | warnings={len(validation['warnings'])} | "
        f"conflicts={len(validation['conflicts'])} | time={usage['elapsed_seconds']}s"
    )
    print(f"Review markdown: {paths['creative_plan_review_md']}")
    print(f"Plan JSON      : {paths['creative_plan_json']}")
    return 0 if validation["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
