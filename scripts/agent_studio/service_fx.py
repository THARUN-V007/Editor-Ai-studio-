"""Creative and project tools: shapes, spoken voice-over, sound export, project bundles and the trash. Adds methods to Studio."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import uuid
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from . import document as D
from . import media as M
from .service import B, MEDIA_ROOTS, N, PID, PROJECT_RE, S, Studio, ToolError, _d, _obj, _read, _write, tool
from .service_pro import WAIT

SHAPES = ("rectangle", "rounded", "ellipse", "triangle", "star", "polygon", "heart", "arrow", "ring", "burst", "line", "gradient")
HEX = {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"}


def draw_shape(shape: str, w: int, h: int, color: str, color2: str | None, stroke: str | None, stroke_width: float, sides: int, angle: float):
    """A shape on a clear background, drawn four times too large for smooth edges."""
    import numpy as np
    from PIL import Image, ImageDraw

    k = 4 if max(w, h) <= 1024 else 2
    W, H, edge = w * k, h * k, round(stroke_width * min(w, h) * k) if stroke else 0
    i = edge // 2 + k
    ring = lambda count, inner, turn=-90.0: [(W / 2 + (W / 2 - i) * r * math.cos(a), H / 2 + (H / 2 - i) * r * math.sin(a))  # noqa: E731
                                             for j in range(count) for r, a in [(1 if j % 2 == 0 else inner, math.radians(turn + 360 * j / count))]]
    points = {"triangle": [(W / 2, i), (W - i, H - i), (i, H - i)], "star": ring(2 * max(3, sides), 0.45), "burst": ring(2 * max(12, sides), 0.82), "polygon": ring(max(3, sides), 1),
              "arrow": [(i, H * .35), (W * .6, H * .35), (W * .6, i), (W - i, H / 2), (W * .6, H - i), (W * .6, H * .65), (i, H * .65)],
              "heart": [(W / 2 + (W / 2 - i) * math.sin(t) ** 3, H * .46 - (H / 2 - i) * (13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)) / 15.5) for t in (2 * math.pi * j / 120 for j in range(120))]}.get(shape)
    mask, line = Image.new("L", (W, H), 0), Image.new("L", (W, H), 0)
    for img, is_line in ((mask, False), (line, True)):
        if is_line and not edge:
            continue
        d, box = ImageDraw.Draw(img), [i, i, W - i, H - i]
        kw = {"outline": 255, "width": edge} if is_line else {"fill": 255}
        if points:
            d.line([*points, points[0], points[1]], 255, edge, "curve") if is_line else d.polygon(points, 255)
        elif shape == "ring":
            d.ellipse(box, outline=255, width=max(k, round(min(W, H) * 0.12)))
        elif shape == "ellipse":
            d.ellipse(box, **kw)
        elif shape == "rounded":
            d.rounded_rectangle(box, min(W, H) * 0.18, **kw)
        elif shape == "gradient":
            d.rectangle([0, 0, W, H], fill=0 if is_line else 255)
        else:
            d.rectangle(box, **kw)
    rgb = lambda c: np.array([int(c[j:j + 2], 16) for j in (1, 3, 5)], float)  # noqa: E731
    a = math.radians(angle)
    y, x = np.mgrid[0:h, 0:w]
    t = ((x / max(1, w - 1) - .5) * math.cos(a) + (y / max(1, h - 1) - .5) * math.sin(a)) / (abs(math.cos(a)) + abs(math.sin(a))) + .5
    fill = Image.fromarray((rgb(color) + (rgb(color2 or color) - rgb(color)) * t[..., None]).round().astype(np.uint8))
    if edge:
        fill.paste(Image.new("RGB", (w, h), stroke), mask=line.resize((w, h), Image.LANCZOS))
    from PIL import ImageChops
    fill.putalpha(ImageChops.lighter(mask, line).resize((w, h), Image.LANCZOS))
    return fill


@tool("edit", f"Draw a shape or colour panel and place it as an overlay, e.g. an arrow to point, a panel behind a title, a gradient. Shapes: {', '.join(SHAPES)}. "
              "It is an ordinary overlay afterwards: animate_item, set_overlay_look, set_overlay_shape and add_fx all work on it. color2 makes a gradient.",
      _obj(["project_id", "shape", "start", "duration"], project_id=PID, shape=_d(S, "Shape", enum=list(SHAPES)), start=_d(N, "Timeline seconds", minimum=0), duration=_d(N, "Seconds", minimum=0.05, maximum=86400),
           x=_d(N, "Centre, 0-1", default=0.5, minimum=-1, maximum=2), y=_d(N, "Centre, 0-1", default=0.5, minimum=-1, maximum=2), width=_d(N, "Share of the frame's width", default=0.25, minimum=0.01, maximum=1),
           height=_d(N, "Share of the frame's height; square if omitted", minimum=0.005, maximum=1), color=_d(HEX, "Fill", default="#FFD84D"), color2=_d(HEX, "Second gradient colour"), angle=_d(N, "Gradient direction in degrees", default=0),
           stroke=_d(HEX, "Outline colour"), stroke_width=_d(N, "Outline, share of the smaller side", default=0.04, minimum=0.005, maximum=0.3), sides=_d({"type": "integer"}, "Polygon sides or star points", default=5, minimum=3, maximum=40),
           opacity=_d(N, "0-1", default=1, minimum=0, maximum=1), rotation=_d(N, "Degrees", default=0), layer=_d({"type": "integer"}, "Higher is in front", default=0, minimum=0, maximum=10)))
def add_shape(self, access, project_id, shape, start, duration, x=0.5, y=0.5, width=0.25, height=None, color="#FFD84D", color2=None, angle=0, stroke=None, stroke_width=0.04, sides=5, opacity=1, rotation=0, layer=0):
    _, doc = self.load(project_id)
    W, H = doc["output"]["width"], doc["output"]["height"]
    w = max(4, round(W * width / 2) * 2)
    h = max(4, round(H * height / 2) * 2) if height else w
    look = [shape, w, h, color, color2, stroke, stroke_width, sides, angle]
    path = self.root / "projects" / project_id / "media" / f"shape_{shape}_{hashlib.sha256(json.dumps(look).encode()).hexdigest()[:10]}.png"
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        draw_shape(*look).save(path)
    mid = self._register(project_id, path, access.name)["media_id"]
    res = self.apply_edits(access, project_id, [{"op": "add_overlay", "media_id": mid, "start": start, "duration": duration, "x": x, "y": y, "width": w / W, "opacity": opacity, "rotation": rotation, "layer": layer}], f"Added {shape}")
    return {"media_id": mid, **res}


SPEAK = """$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
if ($env:STUDIO_LIST) { $s.GetInstalledVoices() | Where-Object Enabled | ForEach-Object { $_.VoiceInfo.Name + '|' + $_.VoiceInfo.Culture }; exit }
if ($env:STUDIO_VOICE) { $s.SelectVoice($env:STUDIO_VOICE) }
$s.Rate = [int]$env:STUDIO_RATE; $s.SetOutputToWaveFile($env:STUDIO_OUT)
$s.Speak([IO.File]::ReadAllText($env:STUDIO_TEXT, [Text.Encoding]::UTF8)); $s.Dispose()"""


def _speak(**env: str) -> str:
    # The text travels in a file and the settings in the environment, so nothing an AI writes can become a command.
    res = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", SPEAK], env={**os.environ, **{f"STUDIO_{k}": v for k, v in env.items()}},
                         capture_output=True, text=True, errors="replace", timeout=300, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if res.returncode:
        raise ToolError(f"Windows could not speak that: {res.stderr.strip()[:300]}")
    return res.stdout


@tool("edit", "Speak a text with a voice installed in Windows, offline, and import it. Good for guide tracks and plain narration; a recorded human sounds better. Returns media_id and `voices`. Place it with add_audio role voiceover.",
      _obj(["project_id", "text"], project_id=PID, text=_d(S, "What to say", minLength=1, maxLength=8000), voice=_d(S, "A name from `voices`; the computer's default if omitted", maxLength=100),
           rate=_d({"type": "integer"}, "-10 slow to 10 fast", default=0, minimum=-10, maximum=10)))
def make_voiceover(self, access, project_id, text, voice=None, rate=0):
    if sys.platform != "win32":
        raise ToolError("Voice-over uses the voices built into Windows, so it only works there.")
    self._dir(project_id)
    voices = [dict(zip(("name", "language"), line.split("|"))) for line in _speak(LIST="1").splitlines() if "|" in line]
    if voice and voice not in {v["name"] for v in voices}:
        raise ToolError(f"No voice '{voice}'. Installed: {', '.join(v['name'] for v in voices)}.")
    folder = self.root / "projects" / project_id / "media"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"voice_{hashlib.sha256(f'{voice}|{rate}|{text}'.encode()).hexdigest()[:10]}"
    out, words = folder / f"{name}.wav", folder / f".{name}.txt"
    if not out.is_file():
        part = folder / f".{name}.part.wav"
        try:
            words.write_text(text, encoding="utf-8")
            _speak(TEXT=str(words), OUT=str(part), RATE=str(rate), VOICE=voice or "")
            part.replace(out)
        finally:
            words.unlink(missing_ok=True)
            part.unlink(missing_ok=True)
    made = self._register(project_id, out, access.name)
    if not made.get("already_imported"):
        self.apply_edits(access, project_id, [{"op": "set_media_info", "media_id": made["media_id"], "ai_generated": True, "note": text[:200]}], "Noted what it says")
    return {**made, "voices": voices}


@tool("export", "Export only the finished sound: mp3, m4a or wav, at the film's loudness. For podcasts and for checking the mix.",
      _obj(["project_id", "format"], project_id=PID, format=_d(S, "File type", enum=["mp3", "m4a", "wav"]), wait_seconds=WAIT))
def export_audio(self, access, project_id, format, wait_seconds=45):
    from .render import profile

    rev, doc = self.load(project_id)
    if not doc["clips"]:
        raise ToolError("The timeline is empty.")
    out = self.root / "output" / project_id / f"{project_id}_{rev}_{datetime.now():%Y%m%d_%H%M%S}.{format}"
    codec = {"mp3": ["-c:a", "libmp3lame", "-b:a", "256k"], "m4a": ["-c:a", "aac", "-b:a", "256k"], "wav": ["-c:a", "pcm_s24le"]}[format]

    def work(cancel, progress):
        out.parent.mkdir(parents=True, exist_ok=True)
        self._renderer(doc, profile(doc, "preview"), cancel, progress).sound(out, codec)
        return {"revision": rev, "file": out.relative_to(self.root).as_posix(), "duration": M.probe(out)["duration"], "download": f"/agent/v1/projects/{project_id}/files/exports/{out.name}"}
    return self._job(project_id, "audio", f"Sound {rev}", f"{rev}:{format}", work, wait_seconds)


# ------------------------------------------------------------ moving projects between computers
@tool("export", "Pack the whole project, edit and footage, into one .zip that another studio can open with import_bundle.", _obj(["project_id"], project_id=PID, wait_seconds=WAIT))
def export_bundle(self, access, project_id, wait_seconds=45):
    rev, doc = self.load(project_id)
    out = self.root / "output" / project_id / f"{project_id}_{rev}_{datetime.now():%Y%m%d_%H%M%S}_bundle.zip"

    def work(cancel, progress):
        find, part = self.resolve(doc), out.with_suffix(".part")
        out.parent.mkdir(parents=True, exist_ok=True)
        need = sum(find(mid).stat().st_size for mid in doc["media"])
        if shutil.disk_usage(self.root).free < need + 2 * 1024**3:
            raise M.MediaError(f"The bundle needs {need / 1e9:.1f} GB and there is not enough free space.")
        try:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
                files = {}
                for k, mid in enumerate(doc["media"]):
                    if cancel.is_set():
                        raise M.Cancelled()
                    progress("Packing", 100 * k / max(1, len(doc["media"])))
                    files[mid] = f"media/{mid}{find(mid).suffix.lower()}"
                    z.write(find(mid), files[mid])
                talk = {mid: t for mid, m in doc["media"].items() if (t := self._transcript(project_id, m))}
                z.writestr("studio_bundle.json", json.dumps({"bundle": 1, "project_id": project_id, "doc": doc, "files": files, "transcripts": talk}, ensure_ascii=False))
            part.replace(out)
        finally:
            part.unlink(missing_ok=True)
        return {"revision": rev, "file": out.relative_to(self.root).as_posix(), "size_mb": round(out.stat().st_size / 1e6, 1), "download": f"/agent/v1/projects/{project_id}/files/exports/{out.name}"}
    return self._job(project_id, "bundle", f"Bundle {rev}", rev, work, wait_seconds)


FREE_TEXT = {"code", "text", "label", "reason", "note", "licence", "source", "bin", "path"}


def check_untrusted(value: Any, key: str = "", depth: int = 0) -> None:
    """A bundle may come from a stranger, and parts of an edit end up in FFmpeg commands: allow only plain names and numbers there."""
    if depth > 12:
        raise ToolError("The bundle is not a valid edit.")
    if isinstance(value, dict):
        for k, v in value.items():
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(k)):
                raise ToolError("The bundle is not a valid edit.")
            check_untrusted(v, k, depth + 1)
    elif isinstance(value, list):
        for v in value:
            check_untrusted(v, key, depth + 1)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ToolError("The bundle is not a valid edit.")
    elif isinstance(value, str) and key not in FREE_TEXT and key != "tags":
        if not re.fullmatch(r"[\w .#-]{0,120}", value) or "\n" in value:
            raise ToolError(f"The bundle has an unexpected value in '{key}', so it was not opened.")


@tool("admin", "Open a project bundle made by export_bundle as a new project. Needs the human, because it brings in files from elsewhere.",
      _obj(["path", "new_project_id"], path=_d(S, "The .zip, inside input/, raw/ or output/"), new_project_id=PID))
def import_bundle(self, access, path, new_project_id):
    src = (self.root / path).resolve()
    if not any(src.is_relative_to((self.root / r).resolve()) for r in MEDIA_ROOTS) or src.suffix.lower() != ".zip" or not src.is_file():
        raise ToolError("Give a .zip inside input/, raw/, assets/ or output/.")
    if (self.root / "projects" / new_project_id).exists():
        raise ToolError(f"Project '{new_project_id}' already exists.")
    try:
        with zipfile.ZipFile(src) as z:
            if z.getinfo("studio_bundle.json").file_size > 50 * 1024**2:
                raise ToolError("The bundle is not a valid edit.")
            data = json.loads(z.read("studio_bundle.json"))
            doc, files = D.upgrade(data["doc"]), data["files"]
            check_untrusted(doc)
            if set(files) != set(doc["media"]) or set(D.new_document()) - set(doc):
                raise ToolError("The bundle is incomplete.")
            size = sum(z.getinfo(f).file_size for f in files.values())
            if shutil.disk_usage(self.root).free < size + 2 * 1024**3:
                raise ToolError(f"The bundle needs {size / 1e9:.1f} GB and there is not enough free space.")
            out = doc["output"]
            self.create_project(access, new_project_id, width=out["width"], height=out["height"], fps=out["fps"])
            folder = self.root / "projects" / new_project_id / "media"
            try:
                folder.mkdir(parents=True, exist_ok=True)
                from assets.registry import compute_file_sha256
                for mid, inner in files.items():
                    ext = PurePosixPath(inner).suffix.lower()
                    if ext not in M.MEDIA_EXTS:
                        raise ToolError("The bundle holds a file type that is not footage.")
                    target = folder / f"{mid}{ext}"  # the name is ours, never the archive's
                    with z.open(inner) as a, target.open("wb") as b:
                        shutil.copyfileobj(a, b, 1024 * 1024)
                    if compute_file_sha256(target) != doc["media"][mid]["sha256"]:
                        raise ToolError(f"The file for '{mid}' is damaged.")
                    keep = {k: v for k, v in doc["media"][mid].items() if k == "info"}
                    doc["media"][mid] = {"path": target.relative_to(self.root).as_posix(), "sha256": doc["media"][mid]["sha256"], **M.probe(target), **keep}
                D.layout(doc)
                with self._lock(new_project_id):
                    rev = self._commit(new_project_id, doc, f"Opened bundle {src.name}"[:200], access.name)
                for mid, segments in (data.get("transcripts") or {}).items():
                    if mid in doc["media"]:
                        self.set_transcript(access, new_project_id, mid, segments)
            except Exception:
                shutil.rmtree(self.root / "projects" / new_project_id, ignore_errors=True)  # made a moment ago by this call
                raise
    except (KeyError, TypeError, AttributeError, ValueError, zipfile.BadZipFile, M.MediaError) as exc:
        if isinstance(exc, ToolError):
            raise
        raise ToolError(f"That is not a bundle this studio can open ({type(exc).__name__}).") from None
    return {"project_id": new_project_id, "revision": rev, "media": len(doc["media"])}


# ------------------------------------------------------------ trash
def _trash(self: Studio) -> Path:
    return self.root / "output" / ".trash"


@tool("admin", "Move a project to the trash. Its exports and the original footage in raw/ are not touched, and restore_project brings it back.", _obj(["project_id"], project_id=PID))
def trash_project(self, access, project_id):
    self._dir(project_id)
    if any(j["state"] in ("queued", "running") for j in self.jobs.list_jobs(project_id)):
        raise ToolError("Something is still running in that project. Wait for it or cancel it first.")
    name = f"{project_id}__{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:4]}"
    _trash(self).mkdir(parents=True, exist_ok=True)
    (self.root / "projects" / project_id).rename(_trash(self) / name)
    return {"trashed": name}


@tool("admin", "List trashed projects, or bring one back.", _obj(trashed=_d(S, "A name from the list; only lists when omitted")))
def restore_project(self, access, trashed=None):
    names = sorted(p.name for p in _trash(self).iterdir()) if _trash(self).is_dir() else []
    if trashed is None:
        return {"trash": names}
    if trashed not in names:
        raise ToolError("Nothing by that name is in the trash.")
    pid = trashed.rsplit("__", 1)[0]
    if not PROJECT_RE.match(pid) or (self.root / "projects" / pid).exists():
        raise ToolError(f"A project called '{pid}' exists again, so this one cannot take its place.")
    (_trash(self) / trashed).rename(self.root / "projects" / pid)
    return {"project_id": pid}


def catalog(self: Studio) -> dict[str, Any]:
    """Names the Studio screen offers, straight from the engine so the two cannot differ."""
    from .effects import EFFECTS
    from .ops_fx import ENTER, LOOPS
    from .ops_pro import BLENDS
    from .graphics import FIELDS, GRAPHICS
    from .service_make import STYLES
    from .looks import BACKGROUNDS, CLIP_SHADERS, TITLES
    from .service_fun import GAGS
    from .synth import MOODS, SOUNDS

    return {"sounds": {k: v[0] for k, v in SOUNDS.items()}, "moods": {k: v["about"] for k, v in MOODS.items()}, "styles": {k: v["about"] for k, v in STYLES.items()},
            "graphics": {k: {"about": v, "fields": FIELDS.get(k, ())} for k, v in GRAPHICS.items()}, "gags": {k: v["about"] for k, v in GAGS.items()}, "titles": {k: v[0] for k, v in TITLES.items()}, "backgrounds": {k: v[0] for k, v in BACKGROUNDS.items()}, "code_effects": {k: v[0] for k, v in CLIP_SHADERS.items()}, "caption_looks": list(D.CAPTION_PRESETS),
            "fx": {k: v[0] for k, v in EFFECTS.items()}, "enter": ENTER, "loops": LOOPS, "blends": BLENDS, "transitions": D.TRANSITIONS, "animations": D.ANIMATIONS, "shapes": SHAPES}


for _fn in (catalog, add_shape, make_voiceover, export_audio, export_bundle, import_bundle, trash_project, restore_project):
    setattr(Studio, _fn.__name__, _fn)
