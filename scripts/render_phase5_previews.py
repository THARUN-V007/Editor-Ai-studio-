"""Render Phase 5 Landscape (16:9) & Portrait (9:16 Centered) Creative Previews.

Uses `rev_0002_7217a0` (41.80s approved narrative cut) read-only without mutating
`timeline_history.json`, existing approvals, or `raw/phase4_real_test.mp4`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import av
import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.creative_director.reference_intelligence import ensure_style_library, get_trend_cache
from scripts.visual_editing.compositor import render_visual_composite
from scripts.visual_editing.visual_plan import build_phase5_narrative_draft_plan, save_visual_plan


def _extract_frame(mp4_path: Path, target_s: float) -> Image.Image:
    with av.open(str(mp4_path)) as c:
        vs = c.streams.video[0]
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


def _build_review_sheet(land_mp4: Path, port_mp4: Path, out_png: Path) -> None:
    times = [(1.8, "LowerThird 1.8s"), (18.0, "Clean Speaker 18.0s"), (26.8, "Punch-In 1.10x 26.8s"), (36.5, "QuoteReveal 36.5s")]
    cell_w, land_h, port_h = 427, 240, 427
    pad = 16
    sheet_w = pad + len(times) * (cell_w + pad)
    sheet_h = pad + 26 + land_h + pad + 26 + port_h + pad
    sheet = Image.new("RGB", (sheet_w, sheet_h), (15, 17, 22))
    draw = ImageDraw.Draw(sheet)

    for i, (t, label) in enumerate(times):
        x = pad + i * (cell_w + pad)
        draw.text((x, pad), f"16:9 · {label}", fill=(247, 239, 226))
        lf = _extract_frame(land_mp4, t).resize((cell_w, land_h), Image.Resampling.LANCZOS)
        sheet.paste(lf, (x, pad + 22))

        py = pad + 26 + land_h + pad
        draw.text((x, py), f"9:16 Centered · {label}", fill=(255, 111, 89))
        pf_raw = _extract_frame(port_mp4, t)
        pw = int(round(port_h * pf_raw.width / pf_raw.height))
        pf = pf_raw.resize((pw, port_h), Image.Resampling.LANCZOS)
        sheet.paste(pf, (x + (cell_w - pw) // 2, py + 22))

    sheet.save(out_png)


def main() -> int:
    ensure_style_library(ROOT)
    get_trend_cache(ROOT, force_refresh=False)

    pdir = ROOT / "projects" / "phase4_real_test"
    hist = json.loads((pdir / "timeline" / "timeline_history.json").read_text(encoding="utf-8"))
    rev = next(r for r in hist["revisions"] if r["revision_id"] == "rev_0002_7217a0")
    ed_tl = rev["state"]
    src_mp4 = ROOT / "raw" / "phase4_real_test.mp4"

    vplan = build_phase5_narrative_draft_plan(
        project_id="phase4_real_test",
        base_revision_id="rev_0002_7217a0",
        source_clip_id="phase4_real_test_5e8cca82",
        edited_duration_s=float(ed_tl["total_duration_seconds"]),
    )
    save_visual_plan(pdir / "visual_plan" / "visual_plan.json", vplan)

    prev_dir = pdir / "visual_plan" / "previews"
    land_mp4 = prev_dir / "phase4_real_test_visual_landscape_480p.mp4"
    port_mp4 = prev_dir / "phase4_real_test_visual_portrait_480p.mp4"

    print("[1/3] Rendering LANDSCAPE 16:9 (854x480@30fps) with real Remotion overlays...")
    r_land = render_visual_composite(
        workspace_root=ROOT,
        source_mp4=src_mp4,
        edited_timeline=ed_tl,
        visual_plan=vplan,
        output_mp4=land_mp4,
        out_w=854,
        out_h=480,
        target_fps=30,
        composition_mode="auto",
        use_remotion=True,
    )
    print(json.dumps({"landscape": {k: r_land[k] for k in ("cache_hit", "render_time_seconds", "file_size_bytes", "audio_duration_seconds", "peak_python_traced_memory_mb", "remotion_overlays", "validation")}}, indent=2))

    print("[2/3] Rendering PORTRAIT 9:16 (480x854@30fps, centered landscape)...")
    r_port = render_visual_composite(
        workspace_root=ROOT,
        source_mp4=src_mp4,
        edited_timeline=ed_tl,
        visual_plan=vplan,
        output_mp4=port_mp4,
        out_w=480,
        out_h=854,
        target_fps=30,
        composition_mode="centered_both_visuals",
        use_remotion=True,
    )
    print(json.dumps({"portrait": {k: r_port[k] for k in ("cache_hit", "render_time_seconds", "file_size_bytes", "audio_duration_seconds", "peak_python_traced_memory_mb", "composition_layout", "remotion_overlays", "validation")}}, indent=2))

    print("[3/3] Generating visual review contact sheet...")
    sheet_png = prev_dir / "phase5_review_sheet.png"
    _build_review_sheet(land_mp4, port_mp4, sheet_png)
    print(f"REVIEW_SHEET: {sheet_png} ({sheet_png.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
