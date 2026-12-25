"""Cached Remotion motion-graphics renderer (`motion-engine/`) for Phase 5.5/5.6.

Renders parameterized templates to alpha-channel PNG sequences cached under
`cache/motion_renders/<sha256[:16]>/` with bounded concurrency=2.
Never regenerates unchanged template renders.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path
from typing import Any


def render_remotion_template_png_seq(
    workspace_root: Path,
    composition_id: str,
    props: dict[str, Any],
    *,
    concurrency: int = 2,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    """Render a registered Remotion composition to a cached RGBA PNG sequence."""
    motion_dir = workspace_root / "motion-engine"
    if not (motion_dir / "package.json").is_file():
        raise FileNotFoundError(f"motion-engine not found at {motion_dir}")

    key_payload = {"composition_id": composition_id, "props": props, "version": "5.0.0"}
    cache_key = hashlib.sha256(json.dumps(key_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]
    out_dir = workspace_root / "cache" / "motion_renders" / cache_key
    meta_path = out_dir / "render_meta.json"

    if meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        frames = sorted(out_dir.glob("element-*.png"))
        if frames and len(frames) >= int(meta.get("frame_count", 1)):
            meta["cache_hit"] = True
            meta["frames"] = [str(f) for f in frames]
            return meta

    out_dir.mkdir(parents=True, exist_ok=True)
    props_file = out_dir / "props.json"
    props_file.write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")

    # Invoke local Remotion CLI via npx.cmd (no network install)
    cmd = [
        "npx.cmd",
        "remotion",
        "render",
        composition_id,
        str(out_dir),
        "--sequence",
        "--image-format=png",
        "--transparent",
        f"--props={props_file}",
        f"--concurrency={max(1, min(4, int(concurrency)))}",
    ]
    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=str(motion_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
    )
    dt = time.perf_counter() - t0
    if proc.returncode != 0:
        raise RuntimeError(
            f"Remotion render failed ({composition_id}, rc={proc.returncode}): "
            f"{(proc.stderr or proc.stdout)[-600:]}"
        )

    frames = sorted(out_dir.glob("element-*.png"))
    if not frames:
        raise RuntimeError(f"Remotion produced 0 PNG frames for {composition_id} in {out_dir}")

    meta = {
        "cache_key": cache_key,
        "composition_id": composition_id,
        "props": props,
        "frame_count": len(frames),
        "render_time_seconds": round(dt, 3),
        "output_dir": str(out_dir),
        "cache_hit": False,
        "frames": [str(f) for f in frames],
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta
