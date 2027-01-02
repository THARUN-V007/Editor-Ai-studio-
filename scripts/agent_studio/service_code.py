"""Tools that let an AI draw anything by writing code: animations, shaders over footage, backgrounds, titles and its own templates. Adds methods to Studio."""

from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import re
import tempfile
from pathlib import Path
from typing import Any

from . import coded
from . import document as D
from . import looks as L
from . import media as M
from .render import Renderer, profile
from .service import B, I, N, PID, S, Studio, ToolError, _d, _obj, _read, _sheet, _write, tool
from .service_fx import HEX
from .service_make import OWN, _apply, _made
from .service_pro import WAIT

COLORS = {"type": "array", "items": HEX, "minItems": 1, "maxItems": 3}
PARAMS = {"type": "object", "maxProperties": 40}
NAME_RE = re.compile(r"[a-z0-9_]{1,40}")
MAX_FRAMES = 1800


def _fps(doc: dict[str, Any]) -> float:
    return min(30.0, float(D.fps_fraction(doc["output"]["fps"])))


def _even(v: float) -> int:
    return max(16, round(v / 2) * 2)


def _over(png: bytes) -> bytes:
    """A see-through picture shown on a neutral checkerboard, as JPEG."""
    from PIL import Image

    img = Image.open(io.BytesIO(png)).convert("RGBA")
    board = Image.new("RGBA", (max(2, img.width // 16), max(2, img.height // 16)), "#4a5160")
    board.putdata([(74, 81, 96, 255) if (k % board.width + k // board.width) % 2 else (92, 100, 117, 255) for k in range(board.width * board.height)])
    board = board.resize(img.size, Image.NEAREST)
    board.alpha_composite(img)
    board.thumbnail((640, 640))
    out = io.BytesIO()
    board.convert("RGB").save(out, "JPEG", quality=86)
    return out.getvalue()


def _pictures(self: Studio, pid: str, ids: list[str] | None, longest: int) -> dict[str, str]:
    """Project pictures as data addresses, no larger than they will be drawn."""
    from PIL import Image

    out = {}
    for mid in ids or []:
        _, path = self._media(pid, mid, "image")
        with Image.open(path) as img:
            img = img.convert("RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB")
            img.thumbnail((longest, longest))
            buf = io.BytesIO()
            img.save(buf, "PNG" if img.mode == "RGBA" else "JPEG", **({} if img.mode == "RGBA" else {"quality": 92}))
        out[mid] = f"data:image/{'png' if img.mode == 'RGBA' else 'jpeg'};base64," + base64.b64encode(buf.getvalue()).decode()
    return out


def _film(self: Studio, pid: str, author: str, name: str, page: str, w: int, h: int, seconds: float, fps: float, *, clear: bool = True, params: dict[str, Any] | None = None,
          media: dict[str, str] | None = None, tags: list[str] | None = None, licence: str | None = OWN, cancel: Any = None, progress: Any = lambda m, p=None: None) -> tuple[str, list[str]]:
    """Film a page once and add it to the project."""
    if round(seconds * fps) > MAX_FRAMES:
        raise ToolError(f"At most {MAX_FRAMES / fps:.0f} seconds at a time.")
    told: list[str] = []
    recipe = [2, page, w, h, round(seconds, 4), fps, clear, params, {k: hashlib.sha256(v.encode()).hexdigest() for k, v in (media or {}).items()}]
    path = _made(self, pid, name, "mov" if clear else "mp4", recipe, lambda p: told.extend(coded.film_page(page, p, w, h, seconds, fps, clear, params=params, media=media, cancel=cancel, progress=progress)))
    return _keep(self, pid, author, path, tags or ["animation"], licence), told


def _keep(self: Studio, pid: str, author: str, path: Path, tags: list[str], licence: str | None = OWN) -> str:
    res = self._register(pid, path, author)
    if not res.get("already_imported"):
        with self._lock(pid):
            _, doc = self.load(pid)
            doc["media"][res["media_id"]]["info"] = {"tags": tags, **({"licence": licence} if licence else {})}
            self._commit(pid, doc, f"Made {tags[-1].replace('_', ' ')}", author)
    return res["media_id"]


def _still(self: Studio, doc: dict[str, Any], t: float) -> bytes:
    """The finished main track at time t as PNG: framing, colour and everything hidden are as in the film."""
    rows = D.layout(doc)
    row = next((r for r in reversed(rows) if r["start"] <= t < r["end"] - 1e-6), None)
    if row is None:
        raise ToolError(f"There is no picture at {t:.2f}s.")
    c, local = copy.deepcopy(row["clip"]), t - row["start"]
    if local > 0.02:
        c = D._cut_clip(c, D._src_at(c, local))[1]
    if c["kind"] == "media":
        span = min(c["out"] - c["in"], 0.2 * c["speed"])
        c.update({"in": c["out"] - span} if c["reverse"] else {"out": c["in"] + span})
    else:
        c["out"] = c["in"] + 0.2
    c.update(transition=None, fade_in=0, fade_out=0, muted=True, stabilize=False, smooth_slowmo=False, audio_from=None)
    with tempfile.TemporaryDirectory() as tmp:
        one = Renderer({**D.new_document(**{k: doc["output"][k] for k in ("width", "height", "fps")}), "output": doc["output"], "media": doc["media"], "clips": [c]},
                       resolve=self.resolve(doc), cache_dir=Path(tmp) / "cache", prof=profile(doc, "export"))
        M.run_ffmpeg(["-i", str(one.segment(one.rows[0])), "-frames:v", "1", "-vf", "scale=in_color_matrix=bt709:in_range=tv:out_range=pc,format=rgb24", "still.png"], cwd=Path(tmp))
        return (Path(tmp) / "still.png").read_bytes()


def _saved(self: Studio, name: str) -> dict[str, Any] | None:
    return _read(self.root / "assets" / "agent_templates" / f"{name}.json") if NAME_RE.fullmatch(name) else None


def _with_sheet(res: dict[str, Any], box: dict[str, bytes]) -> dict[str, Any]:
    return {**res, "_jpeg": box["sheet"]} if res.get("state") == "completed" and "sheet" in box else res


PLACE = {"x": _d(N, "Centre, 0-1", default=0.5, minimum=-1, maximum=2), "y": _d(N, "Centre, 0-1", default=0.5, minimum=-1, maximum=2), "layer": _d(I, "Higher is in front", default=6, minimum=0, maximum=100)}


# ------------------------------------------------------------ code
@tool("edit", "WRITE CODE, GET AN ANIMATION. Anything a browser can draw becomes part of the film: HTML, CSS animation, SVG, canvas, WebGL. Give a page body in `html` (or a `template`). It is filmed frame by frame on a steady clock, so it never stutters, and is see-through wherever you draw nothing. "
      "In the page: studio.width, height, duration, fps, time, progress, params (your `params`), and studio.media[media_id] is an address for each picture in media_ids. Define window.draw(t, p) to draw by time; CSS animations, requestAnimationFrame and timers also work. Same code, same film: Math.random is fixed. "
      "There is no network, no files and no libraries: write everything inline. Emoji and all languages draw correctly. Use test=true first: it shows frames and code errors and changes nothing.",
      _obj(["project_id", "duration"], project_id=PID, html=_d(S, "Body of the page, with its own <style> and <script>", maxLength=400000), template=_d(S, "Name from list_templates, instead of html"), params=_d(PARAMS, "Your own values, read as studio.params"),
           duration=_d(N, "Seconds", minimum=0.1, maximum=60), media_ids={"type": "array", "items": S, "maxItems": 12, "description": "Pictures of this project the code may use"},
           width=_d(N, "Share of the frame's width; 1 is full", default=1, minimum=0.03, maximum=1), height=_d(N, "Share of the frame's height", default=1, minimum=0.03, maximum=1), transparent=_d(B, "False is faster when it covers everything", default=True),
           place=_d(S, "overlay: over the film at `start`; clip: part of the main track; none: only make it", enum=["overlay", "clip", "none"], default="overlay"), start=_d(N, "Timeline seconds, for an overlay", default=0, minimum=0), index=_d(I, "Position on the main track, for a clip; the end if omitted", minimum=0),
           test=_d(B, "Only show frames and errors", default=False), test_times={"type": "array", "items": N, "minItems": 1, "maxItems": 8, "description": "Seconds to show when testing"}, **PLACE, wait_seconds=WAIT))
def make_animation(self, access, project_id, duration, html=None, template=None, params=None, media_ids=None, width=1, height=1, transparent=True, place="overlay", start=0, index=None, test=False, test_times=None, x=0.5, y=0.5, layer=6, wait_seconds=45):
    if bool(html) == bool(template):
        raise ToolError("Give either html or a template name.")
    if template:
        saved = _saved(self, template)
        html = saved["code"] if saved and saved["kind"] == "animation" else L.STARTERS[template][1] if template in L.STARTERS else None
        if html is None:
            raise ToolError(f"No animation template '{template}'. See list_templates.")
        params = {**((saved or {}).get("params") or {}), **(params or {})}
    if len(json.dumps(params or {})) > 200000:
        raise ToolError("params are too large.")
    _, doc = self.load(project_id)
    out, fps = doc["output"], _fps(doc)
    w, h = _even(width * out["width"]), _even(height * out["height"])
    media = _pictures(self, project_id, media_ids, max(w, h))
    key = hashlib.sha256(json.dumps([html, params, media_ids, duration, w, h, transparent, place, start, index, test, test_times, x, y, layer]).encode()).hexdigest()[:16]
    box: dict[str, bytes] = {}

    def work(cancel, progress):
        if test:
            frames, told = coded.try_page(html, w, h, duration, fps, test_times or [duration * q for q in (0.05, 0.25, 0.5, 0.95)], params=params, media=media, cancel=cancel)
            box["sheet"] = _sheet([(f"{t:.2f}s", _over(png)) for t, png in frames])
            return {"tested": True, "size": [w, h], "problems": told, "next": "Fix the problems, then run it again." if told else "Looks wrong? Change the code. Looks right? Run it with test=false."}
        mid, told = _film(self, project_id, access.name, f"code_{template or 'animation'}", html, w, h, duration, fps, clear=transparent, params=params, media=media, tags=["coded", template or "animation"], cancel=cancel, progress=progress)
        res = _put(self, project_id, access, mid, place, start, index, duration, x, y, width, layer, "Added a coded animation")
        return {"media_id": mid, **res, **({"problems": told} if told else {})}
    return _with_sheet(self._job(project_id, "animation", "Coded animation", key, work, wait_seconds), box)


def _put(self: Studio, pid: str, access: Any, mid: str, place: str, start: float, index: int | None, duration: float, x: float, y: float, width: float, layer: int, note: str, keep_size: bool = False, **more: Any) -> dict[str, Any]:
    if place == "none":
        return {"revision": self.load(pid)[0]}
    if place == "clip":
        kind = self.load(pid)[1]["media"][mid]["kind"]
        res = _apply(self, pid, access, [{"op": "add_clip", "media_id": mid, **({"duration": duration} if kind == "image" else {}), **({"index": index} if index is not None else {})}], note)
        return {"clip_id": res["results"][0]["clip_id"], "revision": res["revision"]}
    full = width >= 1 and x == y == 0.5 and not keep_size
    res = _apply(self, pid, access, [{"op": "add_overlay", "media_id": mid, "start": start, "duration": duration, "layer": layer, **({"fullscreen": True, "fade_in": 0, "fade_out": 0} if full else {"x": x, "y": y, "width": width}), **more}], note)
    return {"item_id": res["results"][0]["item_id"], "revision": res["revision"]}


@tool("edit", "CODE YOUR OWN EFFECT. Runs GLSL over a clip, so you can invent looks no editor has. Define vec4 effect(vec2 uv), uv 0-1 from the bottom left. look(uv) reads the film. Also there: time and progress (0-1) since the effect's start, duration, amount, resolution, color1-color3, random(vec2), noise(vec2), clouds(vec2), blend3(t). "
      "Example: vec4 effect(vec2 uv){ return look(uv + amount * .03 * sin(uv.yx * 20. + time * 4.)); }. Or use a preset: " + "; ".join(f"{k}: {v[0]}" for k, v in L.CLIP_SHADERS.items()) +
      ". It is compiled first and three moments come back as pictures; a fault is reported with its line and nothing changes. Anything hidden on the clip stays hidden. Take it off with remove_fx name=code.",
      _obj(["project_id"], project_id=PID, code=_d(S, "GLSL with vec4 effect(vec2 uv)", maxLength=30000), preset=_d(S, "A preset, or a shader saved with save_template"), clip_id=_d(S, "Which clip"), time=_d(N, "Or the clip at this timeline second", minimum=0),
           amount=_d(N, "0-1", default=0.5, minimum=0, maximum=1), colors=_d(COLORS, "color1, color2, color3"), start=_d(N, "Seconds from the clip's start", minimum=0), end=_d(N, "Seconds from the clip's start", minimum=0), test=_d(B, "Only show it", default=False), wait_seconds=WAIT))
def code_effect(self, access, project_id, code=None, preset=None, clip_id=None, time=None, amount=0.5, colors=None, start=None, end=None, test=False, wait_seconds=45):
    if bool(code) == bool(preset):
        raise ToolError("Give either code or a preset.")
    if preset:
        saved = _saved(self, preset)
        code = L.CLIP_SHADERS[preset][1] if preset in L.CLIP_SHADERS else saved["code"] if saved and saved["kind"] == "effect" else None
        if code is None:
            raise ToolError(f"No effect '{preset}'. There are: {', '.join(L.CLIP_SHADERS)}, and what save_template kept.")
    _, doc = self.load(project_id)
    row = next((r for r in reversed(D.layout(doc)) if (r["clip"]["id"] == clip_id if clip_id else time is not None and r["start"] <= time < r["end"])), None)
    if row is None:
        raise ToolError("Say which clip: clip_id, or a time on the timeline.")
    length = row["end"] - row["start"]
    a, b = start or 0.0, min(length, end if end is not None else length)
    if b - a < 0.03:
        raise ToolError(f"start and end must leave some time inside the clip, which is {length:.2f}s long.")
    box: dict[str, bytes] = {}

    def work(cancel, progress):
        from PIL import Image

        progress("Trying the effect", 20)
        with Image.open(io.BytesIO(_still(self, doc, min(row["end"] - 0.05, row["start"] + (a + b) / 2)))) as img:
            img.thumbnail((960, 960))
            buf = io.BytesIO()
            img.convert("RGB").save(buf, "JPEG", quality=93)
            size = img.size
        pic, shots = base64.b64encode(buf.getvalue()).decode(), []
        with coded.Page(*size, cancel) as page:
            coded._shader_page(page, code, b - a, 30, {"amount": amount, "colors": colors or []})
            for q in (0.1, 0.5, 0.9):
                shots.append((f"{q:.0%} through", base64.b64decode(page.js(f"window.__film({json.dumps([pic])}, {(b - a) * q}, 30)")[0])))
        box["sheet"] = _sheet([("before", buf.getvalue()), *shots])
        if test:
            return {"tested": True, "note": "Shown on one still picture of the clip."}
        res = _apply(self, project_id, access, [{"op": "add_code_fx", "target_id": row["clip"]["id"], "code": code, "amount": amount, **({"colors": colors} if colors else {}), **({"start": a} if a else {}), **({"end": b} if end is not None else {})}], f"Coded effect{': ' + preset if preset else ''}")
        return {"clip_id": row["clip"]["id"], "revision": res["revision"]}
    return _with_sheet(self._job(project_id, "code_effect", "Coded effect", hashlib.sha256(json.dumps([code, row["clip"]["id"], amount, colors, a, b, test]).encode()).hexdigest()[:16], work, wait_seconds), box)


@tool("edit", "MAKE A MOVING BACKGROUND, gradient or full-screen look: " + "; ".join(f"{k}: {v[0]}" for k, v in L.BACKGROUNDS.items()) +
      ". Use it as a clip to put titles, graphics or split-screen items on, or as an overlay with a blend mode to tint footage. Or give your own GLSL in `code`: vec4 effect(vec2 uv), with the helpers listed in code_effect (there is no film to read).",
      _obj(["project_id", "duration"], project_id=PID, kind=_d(S, "Which one", enum=list(L.BACKGROUNDS)), code=_d(S, "Your own GLSL instead", maxLength=30000), colors=_d(COLORS, "Up to three; its usual ones if omitted"), duration=_d(N, "Seconds", minimum=0.2, maximum=60),
           place=_d(S, "clip, overlay or none", enum=["clip", "overlay", "none"], default="clip"), index=_d(I, "For a clip: position on the main track; the end if omitted", minimum=0), start=_d(N, "For an overlay", default=0, minimum=0),
           blend=_d(S, "For an overlay", enum=["normal", "screen", "multiply", "overlay", "softlight"], default="normal"), opacity=_d(N, "For an overlay", default=1, minimum=0, maximum=1), layer=_d(I, "For an overlay", default=0, minimum=0, maximum=100), wait_seconds=WAIT))
def make_background(self, access, project_id, duration, kind=None, code=None, colors=None, place="clip", index=None, start=0, blend="normal", opacity=1, layer=0, wait_seconds=45):
    if bool(kind) == bool(code):
        raise ToolError("Give either kind or code.")
    _, doc = self.load(project_id)
    usual, glsl = L.BACKGROUNDS[kind][1:] if kind else (("#5B2BE0", "#E0457B", "#FFB36B"), code)
    tones = [*(colors or []), *usual[len(colors or []):]]
    k = min(1.0, 1280 / max(doc["output"]["width"], doc["output"]["height"]))  # soft pictures look the same drawn a little smaller, and take half the time
    w, h, fps = _even(doc["output"]["width"] * k), _even(doc["output"]["height"] * k), _fps(doc)

    def work(cancel, progress):
        path = _made(self, project_id, f"background_{kind or 'coded'}", "mp4", [glsl, w, h, duration, fps, tones], lambda p: coded.film_shader(glsl, p, w, h, duration, fps, {"colors": tones}, cancel=cancel, progress=progress))
        mid = _keep(self, project_id, access.name, path, ["background", kind or "coded"])
        res = _put(self, project_id, access, mid, place, start, index, min(duration, self.load(project_id)[1]["media"][mid]["duration"]), 0.5, 0.5, 1, layer, f"Added {kind or 'coded'} background", opacity=opacity)
        if place == "overlay" and blend != "normal":
            res["revision"] = _apply(self, project_id, access, [{"op": "set_overlay_look", "item_id": res["item_id"], "blend": blend}], "Blended background")["revision"]
        return {"media_id": mid, "colors": tones, **res}
    return self._job(project_id, "background", kind or "coded background", hashlib.sha256(json.dumps([glsl, tones, duration, place, index, start, blend, opacity, layer]).encode()).hexdigest()[:16], work, wait_seconds)


@tool("edit", "MAKE A DESIGNED TITLE: real gradients, metal, neon, fire, each letter moving on its own. Works in every language, Tamil included. Styles: " + "; ".join(f"{k}: {v[0]}" for k, v in L.TITLES.items()) +
      ". move is how the letters arrive, loop what they do afterwards. Use add_text for plain titles and captions: those stay editable as text.",
      _obj(["project_id", "text", "start", "duration"], project_id=PID, text=_d(S, "One to four short lines", minLength=1, maxLength=160), style=_d(S, "Look", enum=list(L.TITLES), default="gradient"), move=_d(S, "Arrival", enum=list(L.MOVES), default="pop"),
           by=_d(S, "What moves on its own", enum=["letter", "word", "all"], default="letter"), loop=_d(S, "Afterwards", enum=["none", "wave", "jitter", "bounce", "pulse"], default="none"), colors=_d(COLORS, "Main, second and third colour"),
           start=_d(N, "Timeline seconds", minimum=0), duration=_d(N, "Seconds", minimum=0.4, maximum=60), width=_d(N, "Share of the frame's width it may fill", default=0.8, minimum=0.05, maximum=1), height=_d(N, "Share of the frame's height it may fill", default=0.3, minimum=0.03, maximum=1),
           align=_d(S, "Lines", enum=["left", "center", "right"], default="center"), leave=_d(B, "Fade away at the end", default=True), **PLACE, wait_seconds=WAIT))
def make_title(self, access, project_id, text, start, duration, style="gradient", move="pop", by="letter", loop="none", colors=None, width=0.8, height=0.3, align="center", leave=True, x=0.5, y=0.5, layer=6, wait_seconds=45):
    if not text.strip() or text.count("\n") > 3:
        raise ToolError("Give one to four lines of text.")
    _, doc = self.load(project_id)
    tones = [*(colors or []), *("#FFD84D", "#FF4D8D", "#4DA3FF")[len(colors or []):]]
    w, h = _even(width * doc["output"]["width"]), _even(height * doc["output"]["height"])
    page = L.title_page(text.strip(), style, move, tones, by, loop, align, leave)

    def work(cancel, progress):
        mid, told = _film(self, project_id, access.name, f"title_{style}", page, w, h, duration, _fps(doc), tags=["title", style], cancel=cancel, progress=progress)
        return {"media_id": mid, **_put(self, project_id, access, mid, "overlay", start, None, duration, x, y, width, layer, f"Title: {text.strip()[:60]}", keep_size=True, fade_in=0, fade_out=0), **({"problems": told} if told else {})}
    return self._job(project_id, "title", f"{style} title", hashlib.sha256(json.dumps([page, start, duration, w, h, x, y, layer]).encode()).hexdigest()[:16], work, wait_seconds)


# ------------------------------------------------------------ templates
@tool("edit", "SAVE YOUR CODE AS A TEMPLATE to use again in any project: an animation (HTML using studio.params for what changes) or an effect (GLSL). Saving under the same name replaces it only with replace=true.",
      _obj(["name", "kind", "code", "about"], name=_d(S, "a-z, 0-9 and _"), kind=_d(S, "What it is", enum=["animation", "effect"]), code=_d(S, "The code", maxLength=400000), about=_d(S, "One line: what it does and which params it takes", maxLength=300), params=_d(PARAMS, "Usual values"), replace=B))
def save_template(self, access, name, kind, code, about, params=None, replace=False):
    if not NAME_RE.fullmatch(name) or name in L.STARTERS or name in L.CLIP_SHADERS:
        raise ToolError("Choose another name, using a-z, 0-9 and _ (40 at most).")
    if kind == "effect":
        coded.shader_source(code)
    folder = self.root / "assets" / "agent_templates"
    if (folder / f"{name}.json").exists() and not replace:
        raise ToolError(f"'{name}' exists already. Pass replace=true to overwrite it.")
    if sum(1 for _ in folder.glob("*.json")) >= 500:
        raise ToolError("There are 500 templates already.")
    _write(folder / f"{name}.json", {"kind": kind, "about": about, "params": params or {}, "code": code, "by": access.name})
    return {"saved": name, "use": f"make_animation template={name}" if kind == "animation" else f"code_effect preset={name}"}


@tool("read", "Templates for make_animation and presets for code_effect: the built-in ones and those saved by AIs. Give a name to read its code and learn from it.", _obj(name=_d(S, "Show this one's code")))
def list_templates(self, access, name=None):
    if name:
        if name in L.STARTERS:
            return {"name": name, "kind": "animation", "about": L.STARTERS[name][0], "code": L.STARTERS[name][1]}
        if name in L.CLIP_SHADERS:
            return {"name": name, "kind": "effect", "about": L.CLIP_SHADERS[name][0], "code": L.CLIP_SHADERS[name][1]}
        if saved := _saved(self, name):
            return {"name": name, **saved}
        raise ToolError(f"No template '{name}'.")
    mine = [(p.stem, _read(p)) for p in sorted((self.root / "assets" / "agent_templates").glob("*.json"))]
    return {"animations": {k: v[0] for k, v in L.STARTERS.items()}, "effects": {k: v[0] for k, v in L.CLIP_SHADERS.items()},
            "saved": [{"name": k, "kind": v["kind"], "about": v["about"], "params": v["params"], "by": v.get("by")} for k, v in mine]}


for _fn in (make_animation, code_effect, make_background, make_title, save_template, list_templates):
    setattr(Studio, _fn.__name__, _fn)
