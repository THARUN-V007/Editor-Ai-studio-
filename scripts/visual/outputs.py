"""Contact sheet rendering and structured visual manifest writers.

Step 4.8.6:
- Writes lightweight keyframe JPEGs and paginated timestamped contact sheets (Pillow).
- Generates consistent, versioned JSON outputs under the source-specific visual directory.
"""

from __future__ import annotations

import io
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from . import SCHEMA_VERSION, format_repo_path, write_json


def _load_font(size: int) -> ImageFont.ImageFont:
    for candidate in ("arial.ttf", "DejaVuSans.ttf", "consola.ttf"):
        try:
            return ImageFont.truetype(candidate, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def render_contact_sheets(
    keyframes: list[dict[str, Any]],
    output_dir: Path,
    sheet_size: int = 16,
    columns: int = 4,
    tile_max_w: int = 360,
    tile_max_h: int = 240,
    max_rows: int = 4,
) -> list[dict[str, Any]]:
    """Render adaptive, balanced, paginated timestamped contact sheets using Pillow.

    Phase 4.8.11:
    - Avoids isolated 1-2 frame trailing pages by distributing frames evenly across
      the minimum required page count (e.g., 13 frames -> 1 compact 4x4 sheet;
      18 frames -> 9 + 9 balanced sheets instead of 12 + 6).
    - Crops unnecessary blank rows and columns on every page.
    - Note: fewer pages improve human readability but do not automatically guarantee
      lower AI token usage.
    """
    sheets_dir = output_dir / "contact_sheets"
    sheets_dir.mkdir(parents=True, exist_ok=True)
    for old in sheets_dir.glob("sheet_*.jpg"):
        old.unlink()

    if not keyframes:
        return []

    max_per_page = max(1, min(int(sheet_size), max(1, int(columns)) * max(1, int(max_rows))))
    total_kfs = len(keyframes)
    total_pages = int(math.ceil(total_kfs / float(max_per_page)))
    # Balanced distribution across pages (no isolated 1-2 frame final page)
    base_count, remainder = divmod(total_kfs, total_pages)
    page_counts = [base_count + (1 if i < remainder else 0) for i in range(total_pages)]

    pad = 12
    caption_h = 54
    font_title = _load_font(13)
    font_sub = _load_font(11)

    sheets_meta: list[dict[str, Any]] = []
    offset = 0

    for page_idx, count in enumerate(page_counts):
        chunk = keyframes[offset : offset + count]
        offset += count

        # Choose tight columns & rows with no empty trailing columns/rows.
        actual_cols = max(1, min(int(columns), len(chunk)))
        actual_rows = int(math.ceil(len(chunk) / float(actual_cols)))

        # Adapt tile dimensions from first frame's aspect ratio to support portrait cleanly.
        first_img = Image.open(io.BytesIO(chunk[0]["_jpeg_bytes"]))
        fw, fh = first_img.size
        scale = min(tile_max_w / float(fw), tile_max_h / float(fh))
        cell_img_w = max(120, int(round(fw * scale)))
        cell_img_h = max(120, int(round(fh * scale)))
        cell_w = cell_img_w
        cell_h = cell_img_h + caption_h

        canvas_w = pad + actual_cols * (cell_w + pad)
        canvas_h = pad + actual_rows * (cell_h + pad) + 28
        canvas = Image.new("RGB", (canvas_w, canvas_h), (20, 22, 26))
        draw = ImageDraw.Draw(canvas)

        header = (
            f"Tharun-AI-Studio Visual Contact Sheet | Page {page_idx + 1}/{total_pages} "
            f"| Frames {chunk[0]['frame_id']} - {chunk[-1]['frame_id']} ({len(chunk)} frames)"
        )
        draw.text((pad, 8), header, fill=(225, 230, 240), font=font_title)

        for idx, kf in enumerate(chunk):
            r = idx // actual_cols
            c = idx % actual_cols
            x = pad + c * (cell_w + pad)
            y = 32 + pad + r * (cell_h + pad)

            img = Image.open(io.BytesIO(kf["_jpeg_bytes"])).convert("RGB")
            img.thumbnail((cell_img_w, cell_img_h), Image.Resampling.LANCZOS)
            paste_x = x + (cell_w - img.width) // 2
            paste_y = y + (cell_img_h - img.height) // 2
            draw.rectangle([x, y, x + cell_w, y + cell_h], fill=(32, 35, 42), outline=(65, 70, 82))
            canvas.paste(img, (paste_x, paste_y))

            m = kf["metrics"]
            line1 = f"{kf['frame_id']} | {kf['timestamp']} | {kf['scene_id']}"
            reason_short = ",".join(kf["selection_reasons"])
            if len(reason_short) > 42:
                reason_short = reason_short[:39] + "..."
            line2 = f"m={m['motion_score']:.1f} blur={m['blur_laplacian_var']:.0f} luma={m['exposure_mean_luma']:.0f} | {reason_short}"
            draw.text((x + 6, y + cell_img_h + 6), line1, fill=(240, 244, 250), font=font_title)
            draw.text((x + 6, y + cell_img_h + 26), line2, fill=(175, 185, 200), font=font_sub)

        sheet_name = f"sheet_{page_idx + 1:03d}.jpg"
        sheet_path = sheets_dir / sheet_name
        canvas.save(sheet_path, format="JPEG", quality=88)
        sheets_meta.append(
            {
                "sheet_id": f"sheet_{page_idx + 1:03d}",
                "relative_path": f"contact_sheets/{sheet_name}",
                "page": page_idx + 1,
                "total_pages": total_pages,
                "rows": actual_rows,
                "columns": actual_cols,
                "frame_count": len(chunk),
                "frame_ids": [k["frame_id"] for k in chunk],
                "width": canvas_w,
                "height": canvas_h,
                "file_size_bytes": sheet_path.stat().st_size,
            }
        )

    return sheets_meta


def write_visual_outputs(
    output_dir: Path,
    metadata: dict[str, Any],
    analysis_result: dict[str, Any],
    settings: dict[str, Any],
    cache_key: str,
    sheet_size: int = 12,
    speech_association: dict[str, Any] | None = None,
    processing_stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist keyframes, contact sheets, and structured JSON artifacts."""
    keyframes_dir = output_dir / "keyframes"
    keyframes_dir.mkdir(parents=True, exist_ok=True)
    for old in keyframes_dir.glob("kf_*.jpg"):
        old.unlink()

    keyframes = analysis_result["keyframes"]
    contact_sheets = render_contact_sheets(keyframes, output_dir, sheet_size=sheet_size)

    serializable_kfs: list[dict[str, Any]] = []
    for kf in keyframes:
        kf_path = output_dir / kf["relative_path"]
        kf_path.write_bytes(kf["_jpeg_bytes"])
        clean_kf = {k: v for k, v in kf.items() if not k.startswith("_")}
        clean_kf["file_size_bytes"] = kf_path.stat().st_size
        serializable_kfs.append(clean_kf)

    metadata["decoded_pts_stats"] = analysis_result["decoded_pts_stats"]

    write_json(output_dir / "scenes.json", {
        "schema_version": SCHEMA_VERSION,
        "source_clip_id": metadata["source_clip_id"],
        "scene_count": len(analysis_result["scenes"]),
        "boundary_count": len(analysis_result["scene_boundaries"]),
        "boundaries": analysis_result["scene_boundaries"],
        "scenes": analysis_result["scenes"],
    })
    write_json(output_dir / "motion_quality.json", {
        "schema_version": SCHEMA_VERSION,
        "source_clip_id": metadata["source_clip_id"],
        "motion_summary": analysis_result["motion_summary"],
        "motion_intervals": analysis_result["motion_intervals"],
        "reaction_gesture_candidates": analysis_result["reaction_gesture_candidates"],
        "quality_summary": analysis_result["quality_summary"],
        "quality_findings": analysis_result["quality_findings"],
    })
    write_json(output_dir / "keyframes.json", {
        "schema_version": SCHEMA_VERSION,
        "source_clip_id": metadata["source_clip_id"],
        "dedup_stats": analysis_result["dedup_stats"],
        "coverage_validation": analysis_result.get("coverage_validation"),
        "keyframe_count": len(serializable_kfs),
        "keyframes": serializable_kfs,
        "contact_sheets": contact_sheets,
        "contact_sheet_layout_note": "Adaptive balanced pagination crops blank rows/columns; fewer pages do not automatically guarantee lower AI token usage.",
    })
    write_json(output_dir / "inspection_candidates.json", {
        "schema_version": SCHEMA_VERSION,
        "source_clip_id": metadata["source_clip_id"],
        "candidate_count": len(analysis_result["inspection_candidates"]),
        "candidates": analysis_result["inspection_candidates"],
    })
    if speech_association is not None:
        write_json(output_dir / "speech_visual_association.json", speech_association)

    # Compute total output storage bytes for benchmarking.
    total_bytes = sum(p.stat().st_size for p in output_dir.rglob("*") if p.is_file())
    stats = dict(processing_stats or {})
    stats["output_storage_bytes"] = total_bytes
    stats["output_storage_mb"] = round(total_bytes / (1024.0 * 1024.0), 3)

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "cache_key": cache_key,
        "source_clip_id": metadata["source_clip_id"],
        "source_file_path": metadata["source_file_path"],
        "source_sha256": metadata["source_sha256"],
        "output_directory": format_repo_path(output_dir),
        "settings": settings,
        "source_metadata": metadata,
        "summary": {
            "scene_count": len(analysis_result["scenes"]),
            "scene_boundary_count": len(analysis_result["scene_boundaries"]),
            "keyframe_count": len(serializable_kfs),
            "contact_sheet_count": len(contact_sheets),
            "coverage_validation": analysis_result.get("coverage_validation"),
            "motion_interval_count": len(analysis_result["motion_intervals"]),
            "reaction_candidate_count": len(analysis_result["reaction_gesture_candidates"]),
            "quality_finding_count": len(analysis_result["quality_findings"]),
            "inspection_candidate_count": len(analysis_result["inspection_candidates"]),
            "speech_association_present": speech_association is not None,
        },
        "artifacts": {
            "scenes": "scenes.json",
            "motion_quality": "motion_quality.json",
            "keyframes": "keyframes.json",
            "inspection_candidates": "inspection_candidates.json",
            "speech_visual_association": "speech_visual_association.json" if speech_association is not None else None,
            "contact_sheets": [s["relative_path"] for s in contact_sheets],
        },
        "processing_stats": stats,
        "keyframes_preview": [
            {
                "frame_id": k["frame_id"],
                "timestamp": k["timestamp"],
                "scene_id": k["scene_id"],
                "relative_path": k["relative_path"],
            }
            for k in serializable_kfs
        ],
    }
    write_json(output_dir / "visual_manifest.json", manifest)
    return manifest
