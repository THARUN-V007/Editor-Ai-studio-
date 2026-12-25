"""Render Phase 5A improved face-focused 9:16 preview (ONLY selected format).

Reads `rev_0002_7217a0` (41.80s) strictly read-only without mutating
`timeline_history.json`, existing approvals, or `raw/phase4_real_test.mp4`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import av
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.visual_editing.compositor import render_visual_composite_v2
from scripts.visual_editing.project_config import build_publishing_config, save_project_publishing_config


def _extract_frame(mp4_path: Path, target_s: float) -> Image.Image:
    with av.open(str(mp4_path)) as c:
        c.seek(int(max(0.0, target_s - 0.8) * av.time_base), backward=True, any_frame=False)
        best = None
        best_diff = 9999.0
        for f in c.decode(video=0):
            if f.pts is None:
                continue
            t = float(f.pts * f.time_base)
            diff = abs(t - target_s)
            if diff < best_diff:
                best_diff = diff
                best = f.to_image()
            if t > target_s + 0.3:
                break
        if best is None:
            raise RuntimeError(f"Could not extract frame at {target_s}s from {mp4_path}")
        return best


def _build_contact_sheet(mp4_path: Path, out_png: Path) -> None:
    times = [
        (0.5, "Hook Start 0.5s (1.00x)"),
        (3.0, "Push-In End 3.0s (1.07x)"),
        (12.5, "Pull-Out 12.5s (1.03x)"),
        (26.5, "Pivot Punch-In 26.5s (1.12x)"),
        (36.5, "Payoff Push-In 36.5s (1.04x)"),
        (40.5, "Clean Close 40.5s (1.00x)"),
    ]
    cw, ch, pad = 240, 427, 14
    sheet_w = pad + 3 * (cw + pad)
    sheet_h = pad + 2 * (ch + 24 + pad)
    sheet = Image.new("RGB", (sheet_w, sheet_h), (14, 16, 21))
    draw = ImageDraw.Draw(sheet)

    for idx, (t, label) in enumerate(times):
        col = idx % 3
        row = idx // 3
        x = pad + col * (cw + pad)
        y = pad + row * (ch + 24 + pad)
        draw.text((x, y), label, fill=(230, 234, 242))
        frame = _extract_frame(mp4_path, t).resize((cw, ch), Image.Resampling.LANCZOS)
        sheet.paste(frame, (x, y + 20))
    sheet.save(out_png)


def main() -> int:
    pdir = ROOT / "projects" / "phase4_real_test"
    # Persist user-selected publishing format (portrait 9:16 YouTube Shorts / Reels)
    pub = build_publishing_config(
        content_type="narrative",
        publishing_destination="youtube_shorts",
        aspect_ratio="9:16",
        width=1080,
        height=1920,
        fps=30,
        editing_intensity="adaptive",
        reference_profile_id="ref_a_kabil_an",
        custom_instructions="Speaker-first face-focused 9:16 framing. Zero forced navy bars, zero corporate lower thirds, zero quote box over face, zero draft watermark.",
    )
    save_project_publishing_config(pdir, pub)

    hist = json.loads((pdir / "timeline" / "timeline_history.json").read_text(encoding="utf-8"))
    rev = next(r for r in hist["revisions"] if r["revision_id"] == "rev_0002_7217a0")
    ed_tl = rev["state"]

    # Human-editor creative visual plan (read-only preview branch, all ops pending approval)
    vplan = {
        "schema_version": "1.1.0",
        "project_id": "phase4_real_test",
        "visual_plan_id": "vplan_phase4_real_test_p5a_9x16_v1",
        "base_revision_id": "rev_0002_7217a0",
        "publishing_destination": "youtube_shorts",
        "aspect_ratio": "9:16",
        "composition_mode": "face_focused_portrait",
        "default_anchor_x": 0.62,
        "default_anchor_y": 0.36,
        "edited_duration_seconds": float(ed_tl["total_duration_seconds"]),
        "approval_state": "draft_pending_review",
        "note": "Read-only preview branch over rev_0002_7217a0. Active timeline revision and prior approvals untouched.",
        "operations": [
            {
                "proposal_id": "vis5a_001",
                "operation_type": "smooth_push_in",
                "edited_start_seconds": 0.0,
                "edited_end_seconds": 3.2,
                "zoom_from": 1.0,
                "zoom_to": 1.07,
                "anchor_x": 0.62,
                "anchor_y": 0.36,
                "easing": "ease_in_out_cubic",
                "creative_reason": "Gentle opening push-in pulls attention straight into the speaker's hook without corporate lower thirds or branding clutter.",
                "approval_status": "pending",
            },
            {
                "proposal_id": "vis5a_002",
                "operation_type": "smooth_pull_out",
                "edited_start_seconds": 10.8,
                "edited_end_seconds": 14.8,
                "zoom_from": 1.07,
                "zoom_to": 1.0,
                "anchor_x": 0.62,
                "anchor_y": 0.36,
                "easing": "ease_in_out_cubic",
                "creative_reason": "Subtle visual breathing room on the relatable 'this is reality' turn so the edit feels natural and unhurried.",
                "approval_status": "pending",
            },
            {
                "proposal_id": "vis5a_003",
                "operation_type": "punch_in",
                "edited_start_seconds": 24.8,
                "edited_end_seconds": 28.6,
                "zoom_factor": 1.12,
                "anchor_x": 0.62,
                "anchor_y": 0.35,
                "creative_reason": "Motivated close-up emphasis right on the direct advice pivot ('please don't just stay silent').",
                "approval_status": "pending",
            },
            {
                "proposal_id": "vis5a_004",
                "operation_type": "smooth_push_in",
                "edited_start_seconds": 33.8,
                "edited_end_seconds": 38.8,
                "zoom_from": 1.0,
                "zoom_to": 1.08,
                "anchor_x": 0.62,
                "anchor_y": 0.35,
                "easing": "ease_in_out_cubic",
                "creative_reason": "Slow emotional push-in reinforcing the acceptance payoff while keeping the speaker's face 100% unobstructed (replaces rejected quote box).",
                "approval_status": "pending",
            },
        ],
    }

    vp_dir = pdir / "visual_plan"
    prev_dir = vp_dir / "previews"
    prev_dir.mkdir(parents=True, exist_ok=True)
    vplan_path = vp_dir / "visual_plan_p5a_9x16.json"
    vplan_path.write_text(json.dumps(vplan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    out_mp4 = prev_dir / "phase4_real_test_p5a_portrait_480p.mp4"
    print("Rendering ONLY selected format: Portrait 9:16 (480x854@30fps, face_focused_portrait, native C libswscale)...")
    rep = render_visual_composite_v2(
        workspace_root=ROOT,
        source_mp4=ROOT / "raw" / "phase4_real_test.mp4",
        edited_timeline=ed_tl,
        visual_plan=vplan,
        output_mp4=out_mp4,
        out_w=480,
        out_h=854,
        target_fps=30,
        composition_mode="face_focused_portrait",
        backend="cpu",
        use_remotion=False,
        force=True,
    )
    print(json.dumps({k: rep[k] for k in ("compositor_version", "backend_used", "render_time_seconds", "file_size_bytes", "audio_duration_seconds", "peak_python_traced_memory_mb", "composition_layout", "validation")}, indent=2))

    sheet_png = prev_dir / "phase5a_review_sheet.png"
    _build_contact_sheet(out_mp4, sheet_png)
    print(f"CONTACT_SHEET: {sheet_png} ({sheet_png.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
