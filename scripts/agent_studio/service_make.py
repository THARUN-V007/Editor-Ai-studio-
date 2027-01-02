"""Making things: sound effects, music, animated graphics, styles, split screens, tracking, beat effects, Shorts, thumbnails, GIFs. Adds methods to Studio."""

from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from . import document as D
from . import finishing as F
from . import graphics as G
from . import media as M
from . import smart, synth, tracking
from .render import Renderer, build_ass, profile
from .service import B, FORMATS, I, N, PID, S, Studio, ToolError, _d, _obj, _read, _sheet, _write, tool
from .service_fx import HEX
from .service_pro import WAIT, _words

OWN = "Made in this studio from scratch; free to use"


def _made(self: Studio, pid: str, name: str, ext: str, recipe: Any, make: Any) -> Path:
    """A generated file, made once: the same recipe always gives the same file."""
    self._dir(pid)
    out = self.root / "projects" / pid / "media" / f"{name}_{hashlib.sha256(json.dumps(recipe, sort_keys=True).encode()).hexdigest()[:10]}.{ext}"
    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        part = out.with_name(f".{uuid.uuid4().hex[:8]}.part.{ext}")
        try:
            make(part)
            part.replace(out)
        finally:
            part.unlink(missing_ok=True)
    return out


def _sound(self: Studio, pid: str, author: str, kind: str, seconds: float | None = None, pitch: float = 0) -> str:
    path = _made(self, pid, f"sound_{kind}", "wav", [kind, seconds, pitch], lambda p: synth.save_wav(p, synth.make_sound(kind, seconds, pitch)))
    return self._register(pid, path, author)["media_id"]


def _song(self: Studio, pid: str, author: str, mood: str, seconds: float, bpm: float | None, energy: float, seed: int) -> tuple[str, dict[str, Any]]:
    recipe, info = [mood, round(seconds, 3), bpm, energy, seed], {}

    def make(part: Path) -> None:
        x, made = synth.make_song(mood, seconds, bpm, energy, seed)
        synth.save_wav(part, x)
        info.update(made)
    path = _made(self, pid, f"music_{mood}", "wav", recipe, make)
    res = self._register(pid, path, author)
    m = self.load(pid)[1]["media"][res["media_id"]]
    # The beats are known exactly, so nothing has to listen for them later.
    told = self._cached(pid, m, "song1", lambda: info or synth.make_song(mood, seconds, bpm, energy, seed)[1])
    self._cached(pid, m, "beats1", lambda: {"duration": m["duration"], "beats": told["beats"], "tempo_bpm": told["bpm"]})
    return res["media_id"], told


def _apply(self: Studio, pid: str, access: Any, ops: list[dict[str, Any]], summary: str) -> dict[str, Any]:
    return self.apply_edits(access, pid, ops, summary)


def _run(self: Studio, pid: str, doc: dict[str, Any], ops: list[dict[str, Any]], access: Any) -> dict[str, Any]:
    for k in range(0, len(ops), 500):
        doc = D.apply_operations(doc, ops[k:k + 500], transcript=lambda mid: self._transcript(pid, doc["media"][mid]), admin="admin" in access.scopes)[0]
    return doc


# ------------------------------------------------------------ sound and music
@tool("edit", "MAKE A SOUND EFFECT from scratch, offline and free of licences, and place it when `start` is given. Kinds: " + "; ".join(f"{k}: {v[0]}" for k, v in synth.SOUNDS.items()) +
      ". Put a whoosh so that its middle is on the cut, a riser so that it ends on the reveal, and an impact exactly on it.",
      _obj(["project_id", "kind"], project_id=PID, kind=_d(S, "Which sound", enum=list(synth.SOUNDS)), seconds=_d(N, "Length; the usual one if omitted", minimum=0.05, maximum=120),
           pitch=_d(N, "Semitones up or down", default=0, minimum=-24, maximum=24), start=_d(N, "Timeline seconds", minimum=0), volume_db=_d(N, "Level when placed", default=-8, minimum=-60, maximum=12)))
def make_sound(self, access, project_id, kind, seconds=None, pitch=0, start=None, volume_db=-8):
    mid = _sound(self, project_id, access.name, kind, seconds, pitch)
    ops = [{"op": "set_media_info", "media_id": mid, "licence": OWN, "tags": ["sound effect", kind]}]
    if start is not None:
        ops.append({"op": "add_audio", "media_id": mid, "role": "sfx", "start": start, "volume_db": volume_db})
    res = _apply(self, project_id, access, ops, f"Made sound: {kind}")
    return {"media_id": mid, "duration": self.load(project_id)[1]["media"][mid]["duration"], **res}


@tool("edit", "MAKE BACKGROUND MUSIC from scratch, offline and free of licences: it is composed to the exact length, with an intro, build, main part and a real ending. Moods: " +
      "; ".join(f"{k}: {v['about']}" for k, v in synth.MOODS.items()) + ". Returns its beats, bars and sections so you can cut to them. It is simple electronic music, not a recording; change `seed` for another tune.",
      _obj(["project_id", "mood"], project_id=PID, mood=_d(S, "Mood", enum=list(synth.MOODS)), seconds=_d(N, "Length; the whole edit if omitted", minimum=5, maximum=900), bpm=_d(N, "Tempo", minimum=50, maximum=180),
           energy=_d(N, "0 sparse to 1 full", default=0.6, minimum=0, maximum=1), seed=_d(I, "Another number, another tune", default=1, minimum=1, maximum=9999), place=_d(B, "Put it under the edit, dipping under speech", default=True),
           start=_d(N, "Timeline seconds", default=0, minimum=0), volume_db=_d(N, "Level when placed", default=-16, minimum=-60, maximum=6), wait_seconds=WAIT))
def make_music(self, access, project_id, mood, seconds=None, bpm=None, energy=0.6, seed=1, place=True, start=0, volume_db=-16, wait_seconds=45):
    length = seconds or D.duration(self.load(project_id)[1]) - start
    if length < 5:
        raise ToolError("Say how many seconds of music you need (at least 5); the timeline is too short to tell.")
    length = min(900.0, length)

    def work(cancel, progress):
        progress(f"Composing {mood} music", 20)
        mid, told = _song(self, project_id, access.name, mood, length, bpm, energy, seed)
        ops = [{"op": "set_media_info", "media_id": mid, "licence": OWN, "tags": ["music", mood]}]
        if place:
            ops.append({"op": "add_audio", "media_id": mid, "role": "bgm", "start": start, "volume_db": volume_db, "loop": False, "fade_in": 0, "fade_out": 0})
        res = _apply(self, project_id, access, ops, f"Made {mood} music")
        return {"media_id": mid, "duration": round(length, 2), "bpm": told["bpm"], "sections": told["sections"], "bars": told["bars"][:200], "beats": told["beats"][:400], "revision": res["revision"]}
    return self._job(project_id, "music", f"{mood} music", f"{mood}:{length}:{bpm}:{energy}:{seed}:{start}", work, wait_seconds)


# ------------------------------------------------------------ animated graphics
NEEDS = {"bar_chart": "items", "line_chart": "items", "donut_chart": "items", "checklist": "items", "chat": "items", "code": "text", "lower_third": "title", "quote": "text", "button": "text"}


@tool("edit", "MAKE AN ANIMATED GRAPHIC and place it over the film: charts that grow, counters, chats, typed code, lower thirds, confetti. It is see-through and becomes an ordinary overlay you can move, animate, shape or add effects to. Kinds: " +
      "; ".join(f"{k}: {v}" for k, v in G.GRAPHICS.items()) + ". Use only true numbers the human or the footage gave you. Latin, Greek and Cyrillic letters only; use add_text for other scripts.",
      _obj(["project_id", "kind", "start", "duration"], project_id=PID, kind=_d(S, "Which graphic", enum=list(G.GRAPHICS)), start=_d(N, "Timeline seconds", minimum=0), duration=_d(N, "Seconds", minimum=0.5, maximum=60),
           title=_d(S, "See the kind", maxLength=200), text=_d(S, "See the kind", maxLength=2000), value=_d(N, "Number to reach", default=100), from_value=_d(N, "Number to start from", default=0),
           prefix=_d(S, "Before numbers", maxLength=10), suffix=_d(S, "After numbers", maxLength=10), decimals=_d(I, "Digits after the point", default=0, minimum=0, maximum=4),
           items={"type": "array", "minItems": 1, "maxItems": 24, "description": "Rows, points, lines or messages", "items": {"type": "object", "additionalProperties": False, "required": ["label"],
                  "properties": {"label": {"type": "string", "maxLength": 300}, "value": {"type": "number"}, "color": HEX, "me": {"type": "boolean"}}}},
           x=_d(N, "Centre, 0-1", default=0.5, minimum=-1, maximum=2), y=_d(N, "Centre, 0-1", default=0.5, minimum=-1, maximum=2), width=_d(N, "Share of the frame's width", minimum=0.05, maximum=1), height=_d(N, "Share of the frame's height", minimum=0.05, maximum=1),
           color=_d(HEX, "Main colour", default="#FFD84D"), text_color=_d(HEX, "Text", default="#FFFFFF"), panel=_d(HEX, "Panel behind it", default="#14181F"), panel_opacity=_d(N, "0 for no panel", default=0.86, minimum=0, maximum=1),
           fade_out=_d(N, "Seconds to fade away at the end", default=0.3, minimum=0, maximum=5), layer=_d(I, "Higher is in front", default=5, minimum=0, maximum=100), wait_seconds=WAIT))
def make_graphic(self, access, project_id, kind, start, duration, title="", text="", value=100, from_value=0, prefix="", suffix="", decimals=0, items=None, x=0.5, y=0.5, width=None, height=None,
                 color="#FFD84D", text_color="#FFFFFF", panel="#14181F", panel_opacity=0.86, fade_out=0.3, layer=5, wait_seconds=45):
    rows = [dict(i) for i in items or []]
    need = NEEDS.get(kind)
    if need and not {"items": rows, "text": text.strip(), "title": title.strip()}[need]:
        raise ToolError(f"{kind} needs `{need}`. It is {G.GRAPHICS[kind]}.")
    if kind.endswith("_chart"):
        if any("value" not in i for i in rows) or (kind == "line_chart" and len(rows) < 2):
            raise ToolError(f"{kind} needs a value for every item" + (", and at least two items." if kind == "line_chart" else "."))
        if kind != "line_chart" and min(i["value"] for i in rows) < 0:
            raise ToolError(f"{kind} cannot show negative numbers. Use line_chart.")
    if kind.startswith("progress") and not 0 <= value <= 100:
        raise ToolError("progress value is a percentage, 0 to 100.")
    if kind == "countdown" and duration < 1:
        raise ToolError("countdown needs at least one second.")
    if G.unsupported(" ".join([title, text, prefix, suffix, *(i["label"] for i in rows)])):
        raise ToolError("These graphics can only draw Latin, Greek and Cyrillic letters correctly. Use add_text for this language.")
    _, doc = self.load(project_id)
    out, full = doc["output"], kind in ("confetti", "sparks", "snow")
    tall = out["height"] > out["width"]
    gw, gh = G.SIZES[kind]
    if tall and not full:  # the same graphic, as large as an upright frame allows
        shape = gw * 1920 / (gh * 1080)
        gw = min(0.9, gw * 1.7)
        gh = gw * out["width"] / out["height"] / shape
    w, h = (max(16, round(v / 2) * 2) for v in ((width or gw) * out["width"], (height or gh) * out["height"]))
    share, tall_share = w / out["width"], h / out["height"]
    if full and w > 1100:  # soft little pieces look the same drawn at half size, four times as fast
        w, h = round(w / 4) * 2, round(h / 4) * 2
    look = dict(title=title, text=text, value=value, from_value=from_value, prefix=prefix, suffix=suffix, decimals=decimals, items=rows, color=color, text_color=text_color, panel=panel if panel_opacity else None, panel_opacity=panel_opacity)
    fps = min(30.0, float(out["fps"]))

    def work(cancel, progress):
        path = _made(self, project_id, f"graphic_{kind}", "mov", [kind, w, h, duration, fps, look], lambda p: G.save(G.Graphic(kind, w, h, duration, **look), fps, p, cancel, progress))
        mid = self._register(project_id, path, access.name)["media_id"]
        res = _apply(self, project_id, access, [{"op": "set_media_info", "media_id": mid, "licence": OWN, "tags": ["graphic", kind]},
                                                {"op": "add_overlay", "media_id": mid, "start": start, "duration": duration, "x": x, "y": y, "width": share, "fade_out": fade_out, "layer": layer}], f"Made {kind.replace('_', ' ')}")
        return {"media_id": mid, "item_id": res["results"][-1]["item_id"], "revision": res["revision"], "width": round(share, 4), "height": round(tall_share, 4)}
    return self._job(project_id, "graphic", kind, hashlib.sha256(json.dumps([kind, w, h, start, duration, x, y, look]).encode()).hexdigest()[:16], work, wait_seconds)


# ------------------------------------------------------------ following things
@tool("edit", "FOLLOW something that moves. Draw a box round it at one moment; it is tracked forwards and backwards through that clip. action attach: an overlay or title (item_id) travels with it, e.g. a name over a person or an arrow on a ball; the box is on the finished picture at timeline `time`, as in view_timeline_frames. "
      "action hide: covers it with blur, pixels or black, e.g. a face or number plate; action keep_framed: the crop follows it. For those two the box is on the SOURCE picture as in view_media_frames, and `time` is still timeline seconds. It matches appearance, not identity: read `followed` and `lost`, and always look at the frames, above all before trusting it to hide someone.",
      _obj(["project_id", "time", "box", "action"], project_id=PID, time=_d(N, "Timeline seconds", minimum=0), box=_d({"type": "array", "items": N, "minItems": 4, "maxItems": 4}, "[x, y, w, h], 0-1, top-left corner"),
           action=_d(S, "What to do", enum=["attach", "hide", "keep_framed"]), item_id=_d(S, "For attach: the overlay or title"), offset=_d({"type": "array", "items": N, "minItems": 2, "maxItems": 2}, "For attach: where the item's centre sits from the object's centre, e.g. [0, -0.15] for above"),
           follow_size=_d(B, "For attach: grow and shrink with it", default=False), style=_d(S, "For hide", enum=["blur", "pixelate", "solid"], default="blur"), margin=_d(N, "For hide: how much larger than the box", default=0.25, minimum=0, maximum=2), wait_seconds=WAIT))
def track_object(self, access, project_id, time, box, action, item_id=None, offset=(0, 0), follow_size=False, style="blur", margin=0.25, wait_seconds=45):
    base, doc = self.load(project_id)
    if min(box) < 0 or box[2] <= 0 or box[3] <= 0 or box[0] + box[2] > 1.001 or box[1] + box[3] > 1.001:
        raise ToolError("box is [x, y, w, h] with everything between 0 and 1 and inside the picture.")
    row = next((r for r in reversed(D.layout(doc)) if r["start"] <= time < r["end"]), None)
    if row is None:
        raise ToolError("Nothing is on the main track at that time.")
    c = row["clip"]
    if c["kind"] != "media":
        raise ToolError("That clip is a still or a colour card; nothing moves in it.")
    length = row["end"] - row["start"]
    if length > tracking.LONGEST:
        raise ToolError(f"That clip is {length:.0f}s long; tracking covers {tracking.LONGEST:.0f}s. Split it first (split_clip).")
    item = None
    if action == "attach":
        track, _, item = D._find_item(doc, item_id or "")
        if track not in ("overlays", "texts") or item.get("fullscreen"):
            raise ToolError("attach needs an overlay (not fullscreen) or a title.")
    elif c["stabilize"] and action == "hide":
        raise ToolError("Turn stabilising off for this clip first: it moves the picture after the cover is placed.")

    def work(cancel, progress):
        progress("Reading the shot", 5)
        m = doc["media"][c["media_id"]]
        if action == "attach":  # follow it on the finished picture, zooms and crops included
            r = self._renderer(doc, profile(doc, "preview"), cancel, lambda *_: None)
            path, a, w, h, span, here = r.segment(next(x for x in r.rows if x["clip"]["id"] == c["id"])), 0.0, r.W, r.H, length, time - row["start"]
        else:
            path, a, w, h, span, here = self.resolve(doc)(c["media_id"]), c["in"], m["width"], m["height"], c["out"] - c["in"], D._src_at(c, time - row["start"]) - c["in"]
        if span > tracking.LONGEST:
            raise ToolError("That clip plays more than 90s of footage. Split it first (split_clip).")
        frames, fps = tracking.read_frames(path, a, span, w, h, cancel)
        first = min(len(frames) - 1, max(0, round(here * fps)))
        progress("Following", 30)
        found = tracking.follow(frames, first, tuple(box), cancel)
        seen = [{"t": k / fps, **found[k]} for k in sorted(found)]
        begin, end = seen[0]["t"], min(span, seen[-1]["t"] + 1 / fps)
        if end - begin < 0.3:
            raise ToolError("It was lost at once. Draw the box tightly round something with clear detail, at a moment when it is sharp.")
        whole = begin <= 0.15 and end >= span - 0.25
        local = (lambda t: t) if action == "attach" else (lambda t: D._local_at(c, c["in"] + t))
        edges = sorted((local(begin), local(end)))
        report = {"followed": [round(row["start"] + edges[0], 2), round(row["start"] + edges[1], 2)], "confidence": round(sum(q["score"] for q in seen) / len(seen), 2)}
        if not whole:
            report["lost"] = "It could not be followed outside that range: it left the picture, was covered, or changed too much."
        if action == "attach":
            old_end = item["end"] if "end" in item and item.get("end") is not None else item["start"] + item["duration"]
            s, e = max(item["start"], row["start"] + begin), min(old_end, row["start"] + end)
            if e - s < 0.2:
                raise ToolError(f"The item is on screen from {item['start']}s to {old_end}s, but the object was only followed from {report['followed'][0]}s to {report['followed'][1]}s.")
            path_ = [q for q in seen if s - 0.15 <= row["start"] + q["t"] <= e + 0.15]
            size0, dx, dy = found[first]["scale"], *offset
            keys = []
            for q in tracking.simplify(path_, 58):
                k = q["scale"] / size0 if follow_size else 1.0
                keys.append({"t": round(max(0.0, row["start"] + q["t"] - s), 3), "x": min(2, max(-1, q["x"] + dx * k)), "y": min(2, max(-1, q["y"] + dy * k)), "scale": k, "opacity": item.get("opacity", 1.0), "rotation": item.get("rotation", 0.0), "ease": "linear"})
            text = "duration" not in item
            move = {"op": "update_item", "item_id": item["id"], "start": round(s, 3), **({"end": round(e, 3)} if text else {"duration": round(e - s, 3)})}
            if not text and s > item["start"] and doc["media"][item["media_id"]]["kind"] == "video":
                move["in"] = round(item["in"] + (s - item["start"]) * item["speed"], 3)
            ops = [move, {"op": "set_keyframes", "item_id": item["id"], "keyframes": keys}]
            if s > item["start"] + 0.05 or e < old_end - 0.05:
                report["note"] = f"The item now shows only from {s:.2f}s to {e:.2f}s, while the object can be followed."
        elif action == "keep_framed":
            ops = [{"op": "set_focus_track", "clip_id": c["id"], "points": [{"t": round(c["in"] + q["t"], 3), "x": min(1, max(0, q["x"])), "y": min(1, max(0, q["y"]))} for q in tracking.simplify(seen, 58, 0.02)]}]
            if c["fit"] != "cover":
                report["note"] = "Set fit to cover, or there is no crop to move."
        else:
            big = max(q["scale"] for q in seen) * (1 + margin)
            bw, bh = min(1.0, box[2] * big), min(1.0, box[3] * big)
            points = [{"t": round(c["in"] + q["t"], 3), "x": round(q["x"], 4), "y": round(q["y"], 4)} for q in tracking.simplify(seen, 58)]
            ops = [{"op": "blur_region", "clip_id": c["id"], "x": min(1 - bw, max(0, box[0])), "y": min(1 - bh, max(0, box[1])), "w": bw, "h": bh, "start": max(0, edges[0] - 0.05) if edges[0] > 0.15 else 0,
                    **({"end": edges[1] + 0.1} if edges[1] < length - 0.25 else {}), "style": style, "path": points}]
            if not whole:
                report["warning"] = "NOT HIDDEN outside that range. Look there, and cover the rest with another track_object or a blur_region."
        rev = self._commit_over(project_id, base, _run(self, project_id, doc, ops, access), {"attach": "Attached an item to a moving object", "hide": "Hid a moving object", "keep_framed": "Kept an object in frame"}[action], access.name)
        return {"revision": rev, **report, "next": "render_preview, then look at frames from the start, middle and end of that range."}
    return self._job(project_id, "track", "Follow an object", f"{base}:{time}:{box}:{action}:{item_id}", work, wait_seconds)


# ------------------------------------------------------------ split screens
LAYOUTS = {
    "side_by_side": [(0, 0, .5, 1), (.5, 0, .5, 1)], "stacked": [(0, 0, 1, .5), (0, .5, 1, .5)], "three_columns": [(k / 3, 0, 1 / 3, 1) for k in range(3)], "three_rows": [(0, k / 3, 1, 1 / 3) for k in range(3)],
    "grid_4": [(k % 2 / 2, k // 2 / 2, .5, .5) for k in range(4)], "grid_6": [(k % 3 / 3, k // 3 / 2, 1 / 3, .5) for k in range(6)], "grid_9": [(k % 3 / 3, k // 3 / 3, 1 / 3, 1 / 3) for k in range(9)],
    "big_left": [(0, 0, .66, 1), (.66, 0, .34, .5), (.66, .5, .34, .5)], "big_top": [(0, 0, 1, .62), (0, .62, .5, .38), (.5, .62, .5, .38)], "filmstrip": [(k / 5, .2, .2, .6) for k in range(5)],
}


@tool("edit", "SPLIT SCREEN: several shots at once, each cropped to its cell, for comparisons, reactions, phone calls and collages. Cells fill left to right, top to bottom. Layouts: " + ", ".join(f"{k} ({len(v)})" for k, v in LAYOUTS.items()) + ". It covers the main track for that time; each cell stays an ordinary overlay.",
      _obj(["project_id", "layout", "start", "duration", "cells"], project_id=PID, layout=_d(S, "Arrangement", enum=list(LAYOUTS)), start=_d(N, "Timeline seconds", minimum=0), duration=_d(N, "Seconds", minimum=0.2, maximum=600),
           cells={"type": "array", "minItems": 2, "maxItems": 9, "items": _obj(["media_id"], **{"media_id": S, "in": _d(N, "Source seconds to start from", minimum=0), "focus_x": _d(N, "What stays in the cell, 0-1", minimum=0, maximum=1),
                  "focus_y": _d(N, "0-1", minimum=0, maximum=1), "sound": _d(B, "Hear this one"), "label": _d(S, "Caption in the cell", maxLength=60)})},
           gap=_d(N, "Space between cells, share of the frame's width", default=0.008, minimum=0, maximum=0.1), background=_d(HEX, "Colour of the gaps", default="#101418"), enter=_d(S, "How the cells arrive", enum=["none", "fade", "pop", "slide"], default="slide")))
def split_screen(self, access, project_id, layout, start, duration, cells, gap=0.008, background="#101418", enter="slide"):
    base, doc = self.load(project_id)
    rects = LAYOUTS[layout]
    if len(cells) != len(rects):
        raise ToolError(f"{layout} has {len(rects)} cells; you gave {len(cells)}.")
    W, H = doc["output"]["width"], doc["output"]["height"]
    for cell in cells:
        m = D._media(doc, cell["media_id"], "video", "image")
        if m["kind"] == "video" and m["duration"] - cell.get("in", 0) < duration - 0.05:
            raise ToolError(f"{cell['media_id']} has only {max(0, m['duration'] - cell.get('in', 0)):.1f}s from there; the split screen lasts {duration}s.")

    from PIL import Image
    path = _made(self, project_id, "backdrop", "png", [background], lambda p: Image.new("RGB", (64, 64), background).save(p))
    back = self._register(project_id, path, access.name)["media_id"]
    base, doc = self.load(project_id)
    top = max([o["layer"] for o in doc["overlays"] if o["start"] < start + duration and o["start"] + o["duration"] > start], default=-1) + 1
    ops: list[dict[str, Any]] = [{"op": "add_overlay", "media_id": back, "start": start, "duration": duration, "fullscreen": True, "layer": min(99, top)}]
    gx, gy = gap, gap * W / H
    for cell, (x, y, w, h) in zip(cells, rects):
        # Half a gap on inner edges and a whole one at the frame, so all gaps look equal.
        a, b = x + (gx if x < 1e-6 else gx / 2), y + (gy if y < 1e-6 else gy / 2)
        w, h = x + w - (gx if x + w > 1 - 1e-6 else gx / 2) - a, y + h - (gy if y + h > 1 - 1e-6 else gy / 2) - b
        ops.append({"op": "add_overlay", "media_id": cell["media_id"], "start": start, "duration": duration, "in": cell.get("in", 0), "x": a + w / 2, "y": b + h / 2, "width": w, "layer": min(100, top + 1), "muted": not cell.get("sound", False)})
    doc = _run(self, project_id, doc, ops, access)
    more, ids = [], []
    for k, (cell, op) in enumerate(zip(cells, ops[1:])):
        it, m = doc["overlays"][k - len(cells)], doc["media"][cell["media_id"]]
        x, y, w, h = rects[k]
        ids.append(it["id"])
        cw, ch = op["width"] * W, (h - (gy if y < 1e-6 else gy / 2) - (gy if y + h > 1 - 1e-6 else gy / 2)) * H
        have, want = m["width"] / m["height"], cw / ch
        fx, fy = cell.get("focus_x", 0.5), cell.get("focus_y", 0.5)
        if have > want * 1.001:
            cut = min(0.94, 1 - want / have)
            left = min(cut, max(0.0, fx - (1 - cut) / 2))
            more.append({"op": "set_overlay_shape", "item_id": it["id"], "crop_left": min(0.9, left), "crop_right": min(0.9, max(0.0, cut - left))})
        elif have < want * 0.999:
            cut = min(0.94, 1 - have / want)
            above = min(cut, max(0.0, fy - (1 - cut) / 2))
            more.append({"op": "set_overlay_shape", "item_id": it["id"], "crop_top": min(0.9, above), "crop_bottom": min(0.9, max(0.0, cut - above))})
        if enter != "none":
            way = enter if enter != "slide" else "slide_right" if x + w / 2 < 0.45 else "slide_left" if x + w / 2 > 0.55 else "slide_down" if y + h / 2 < 0.45 else "slide_up"
            more.append({"op": "animate_item", "item_id": it["id"], "enter": way, "seconds": min(0.5, duration / 4)})
        if cell.get("label"):
            more.append({"op": "add_text", "text": cell["label"], "start": start, "end": start + duration, "preset": "callout", "size": 0.035, "x": op["x"], "y": min(0.97, y + h - 0.07), "animation": "fade"})
    if more:
        doc = _run(self, project_id, doc, more, access)
    return {"revision": self._commit_over(project_id, base, doc, f"Split screen, {layout.replace('_', ' ')}", access.name), "item_ids": ids}


# ------------------------------------------------------------ whole styles
STYLES: dict[str, dict[str, Any]] = {
    "clean": {"about": "bright, simple, modern; safe for business and teaching", "color": {"preset": "natural", "exposure": 0.05}, "join": ("fade", 0.35), "zoom": "push", "captions": "minimal", "music": "corporate", "sfx": {}},
    "cinematic": {"about": "film look: wide black bars, teal shadows and warm skin, slow moves", "color": {"preset": "cinematic"}, "grade": {"lift": [-0.03, 0.0, 0.04], "gain": [0.05, 0.01, -0.04]}, "join": ("fadeblack", 0.6), "zoom": "push",
                  "captions": "elegant", "music": "cinematic", "sfx": {"join": "boom"}, "bars": True},
    "hype": {"about": "fast and loud: punch-ins, whooshes, big captions", "color": {"preset": "vivid", "contrast": 1.12}, "join": ("whip", 0.25), "zoom": "punch", "captions": "impact", "music": "epic", "sfx": {"join": "whoosh", "title": "impact"}},
    "vlog": {"about": "warm and friendly", "color": {"preset": "warm"}, "join": ("slideleft", 0.3), "zoom": "punch", "captions": "classic", "music": "upbeat", "sfx": {"join": "swish", "title": "pop"}},
    "documentary": {"about": "calm and serious: slow push on every shot", "color": {"preset": "natural", "saturation": 0.92}, "join": ("dissolve", 0.6), "zoom": "push", "captions": "minimal", "music": "calm", "sfx": {}},
    "retro": {"about": "worn video tape of the eighties", "color": {"preset": "warm", "saturation": 0.85}, "fx": [("vhs", 0.3)], "join": ("glitch", 0.3), "zoom": None, "captions": "typewriter", "music": "synthwave", "sfx": {"join": "glitch"}},
    "noir": {"about": "black and white, hard light", "color": {"preset": "none", "saturation": 0, "contrast": 1.3, "shadows": -0.06}, "fx": [("spotlight", 0.25)], "join": ("fadeblack", 0.7), "zoom": "push", "captions": "elegant", "music": "tense", "sfx": {}},
    "dreamy": {"about": "soft glow and drifting light, for weddings and memories", "color": {"preset": "warm", "contrast": 0.94, "highlights": 0.03}, "fx": [("glow", 0.35), ("light_leak", 0.25)], "join": ("light_leak", 0.7), "zoom": "push", "captions": "elegant", "music": "ambient", "sfx": {}},
    "neon": {"about": "night, tech and games: cold colour and glitches", "color": {"preset": "cool", "saturation": 1.25, "contrast": 1.12}, "grade": {"lift": [0.02, -0.02, 0.06]}, "join": ("chromatic", 0.25), "zoom": "punch", "captions": "neon", "music": "synthwave", "sfx": {"join": "glitch", "title": "riser"}},
    "mass": {"about": "South Indian hero film: hard contrast, teal shadows, punch-ins, booms and a kuthu beat", "color": {"preset": "cinematic", "contrast": 1.18, "saturation": 1.12}, "grade": {"lift": [-0.03, 0.0, 0.05], "gain": [0.06, 0.01, -0.03]}, "join": ("whip", 0.25), "zoom": "punch", "captions": "tamil", "music": "kuthu", "sfx": {"join": "boom", "title": "impact"}},
    "troll": {"about": "Tamil comedy and troll channel: bright, quick, bouncing, pops on every title", "color": {"preset": "vivid"}, "join": ("slideleft", 0.2), "zoom": "punch", "captions": "tamil", "music": "happy", "sfx": {"join": "swish", "title": "pop"}},
    "playful": {"about": "bouncy and colourful, for children, food and jokes", "color": {"preset": "vivid"}, "join": ("circleopen", 0.35), "zoom": "punch", "captions": "karaoke", "music": "happy", "sfx": {"join": "pop", "title": "sparkle"}},
}
BARS = 0.115


def _strip_style(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Operations that take an earlier style off again, leaving everything a person or AI did by hand."""
    ops: list[dict[str, Any]] = [{"op": "delete_item", "item_id": i["id"]} for t in ("overlays", "audio") for i in doc[t] if i.get("made_by") == "style"]
    for c in doc["clips"]:
        s = c.get("styled") or {}
        ops += [{"op": "remove_fx", "target_id": c["id"], "name": name} for name in dict.fromkeys(s.get("fx", []))]
        if s.get("zoom") and c["zoom"] == s["zoom"]:
            ops.append({"op": "set_zoom", "clip_id": c["id"], "keyframes": []})
        if s.get("join") and (c.get("transition") or {}).get("type") == s["join"]:
            ops.append({"op": "set_transition", "clip_id": c["id"], "duration": 0})
        if s.get("color"):
            ops.append({"op": "set_color", "clip_id": c["id"]})
    return ops


@tool("edit", "GIVE THE WHOLE EDIT A STYLE in one call: colour, camera moves, transitions between scenes, effects, caption look, music and sound effects that belong together. The cut itself is kept: transitions go only where footage changes and nobody is speaking, and your own zooms, effects and music stay. Calling it again replaces the earlier style; style none takes it off. Styles: " +
      "; ".join(f"{k}: {v['about']}" for k, v in STYLES.items()) + ". Then refine by hand.",
      _obj(["project_id", "style"], project_id=PID, style=_d(S, "Style", enum=[*STYLES, "none"]), music=_d(B, "Compose music if there is none", default=True), sound_effects=_d(B, "Whooshes and hits", default=True),
           camera=_d(B, "Slow pushes and punch-ins", default=True), color=_d(B, "Replace the colour grade", default=True), transitions=_d(B, "Transitions between scenes", default=True), wait_seconds=WAIT))
def apply_style(self, access, project_id, style, music=True, sound_effects=True, camera=True, color=True, transitions=True, wait_seconds=45):
    base, start = self.load(project_id)
    if not start["clips"]:
        raise ToolError("The timeline is empty. Cut first, then choose a style.")

    def work(cancel, progress):
        nonlocal base
        look = STYLES.get(style, {})
        doc = start
        old = _strip_style(doc)
        doc = _run(self, project_id, doc, old, access) if old else copy.deepcopy(doc)
        for c in doc["clips"]:
            c.pop("styled", None)
        done: dict[str, Any] = {}
        if style == "none":
            if not old:
                raise ToolError("No style is applied.")
            return {"revision": self._commit_over(project_id, base, doc, "Took the style off", access.name)}
        styled: dict[str, dict[str, Any]] = {c["id"]: {} for c in doc["clips"]}
        real = {c["id"] for c in doc["clips"] if c["kind"] != "solid"}

        # Transitions come first: they shorten the film, and everything else is placed on the result.
        joins = []
        if transitions:
            kind, length = look["join"]
            for a, b in zip(doc["clips"], doc["clips"][1:]):
                if b["transition"] or not {a["id"], b["id"]} <= real or (a.get("media_id") == b.get("media_id") and a["kind"] == b["kind"] == "media") or a.get("audio_lag") or b.get("audio_lead"):
                    continue
                rows = {r["clip"]["id"]: r for r in D.layout(doc)}
                cut = rows[b["id"]]["start"]
                if min(rows[a["id"]]["end"] - rows[a["id"]]["start"], rows[b["id"]]["end"] - cut) < 3 * length:
                    continue
                if any(w["start"] < cut + length and w["end"] > cut - length for w in _words(self, project_id, doc)):
                    done["kept_hard_cuts"] = done.get("kept_hard_cuts", 0) + 1  # someone is speaking: an overlap would swallow words
                    continue
                doc = _run(self, project_id, doc, [{"op": "set_transition", "clip_id": b["id"], "type": kind, "duration": length}], access)
                styled[b["id"]]["join"] = kind
                joins.append(b["id"])
        rows, words, ops = D.layout(doc), _words(self, project_id, doc), []
        starts = [w["start"] for k, w in enumerate(words) if k == 0 or words[k - 1]["text"][-1:] in ".?!" or w["start"] - words[k - 1]["end"] > 0.6]
        wider = False
        for k, r in enumerate(rows):
            c = r["clip"]
            if c["id"] not in real:
                continue
            progress("Styling", 10 + 40 * k / len(rows))
            if color:
                ops.append({"op": "set_color", "clip_id": c["id"], **look["color"]})
                if look.get("grade"):
                    ops.append({"op": "set_grade", "target_id": c["id"], **look["grade"]})
                styled[c["id"]]["color"] = True
            for name, amount in look.get("fx", []):
                if len(c.get("fx", [])) < 6 and not any(f["name"] == name for f in c.get("fx", [])):
                    ops.append({"op": "add_fx", "target_id": c["id"], "name": name, "amount": amount})
                    styled[c["id"]].setdefault("fx", []).append(name)
            length = r["end"] - r["start"]
            if camera and look["zoom"] and not c["zoom"] and length >= 1.5:
                x = 0.5
                if c["kind"] == "media" and not c.get("track"):
                    scan = self._scan(project_id, doc, c["media_id"], cancel)
                    x = round(float(smart.np.median(smart._slice(scan, "x", c["in"], c["out"]))), 3)
                inside = [t - r["start"] for t in starts if r["start"] + 2 <= t <= r["end"] - 1] if look["zoom"] == "punch" else []
                keys: list[dict[str, Any]] = []
                if inside:  # change size at the start of a sentence, like a second camera
                    near, last = False, 0.0
                    keys = [{"t": 0, "scale": 1, "x": x, "y": 0.42, "ease": "hold"}]
                    for t in inside[:55]:
                        if t - last >= 3.5:
                            near, last = not near, t
                            keys.append({"t": round(t, 3), "scale": 1.16 if near else 1.0, "x": x, "y": 0.42, "ease": "hold"})
                else:
                    a, b = (1.0, 1.08) if k % 2 == 0 else (1.08, 1.0)
                    before_ = rows[k - 1]["clip"] if k else {}
                    jump = before_.get("media_id") == c.get("media_id") and not wider
                    if jump:  # the same shot goes on: a closer frame hides the jump
                        a, b = a + 0.16, b + 0.16
                    wider = jump
                    keys = [{"t": 0, "scale": a, "x": x, "y": 0.45, "ease": "linear"}, {"t": round(length, 3), "scale": b, "x": x, "y": 0.45, "ease": "linear"}]
                if len(keys) > 1:
                    ops.append({"op": "set_zoom", "clip_id": c["id"], "keyframes": keys})
                    styled[c["id"]]["zoom"] = True
        if doc["captions"]:
            ops.append({"op": "set_caption_style", "preset": look["captions"]})
        before = {i["id"] for t in ("overlays", "audio") for i in doc[t]}
        total, made = D.duration(doc), []
        if sound_effects:
            for what, times in (("join", [r["start"] + r["overlap"] / 2 / float(D.fps_fraction(doc["output"]["fps"])) for r in rows if r["clip"]["id"] in joins]), ("title", sorted({t["start"] for t in doc["texts"]})[:20])):
                kind = look["sfx"].get(what)
                if kind and times:
                    mid = _sound(self, project_id, access.name, kind)
                    peak = {"whoosh": 0.3, "swish": 0.14, "riser": 3.0}.get(kind, 0.0)  # where the loud part is
                    made += [{"op": "add_audio", "media_id": mid, "role": "sfx", "start": round(max(0, t - peak), 3), "volume_db": -12} for t in times if t >= peak or kind != "riser"]
        out = doc["output"]
        if music and total >= 5 and not any(a["role"] == "bgm" for a in doc["audio"]):
            progress(f"Composing {look['music']} music", 55)
            mid, told = _song(self, project_id, access.name, look["music"], min(900.0, total), None, 0.6, 1)
            made.append({"op": "add_audio", "media_id": mid, "role": "bgm", "volume_db": -18 if words else -6, "loop": False, "fade_in": 0, "fade_out": 0})
            done["music"] = {"media_id": mid, "bpm": told["bpm"], "sections": told["sections"]}
        if look.get("bars") and out["width"] > out["height"]:
            from PIL import Image
            path = _made(self, project_id, "bar", "png", [out["width"], out["height"]], lambda p: Image.new("RGB", (out["width"], round(out["height"] * BARS / 2) * 2), "#000000").save(p))
            mid = self._register(project_id, path, access.name)["media_id"]
            made += [{"op": "add_overlay", "media_id": mid, "start": 0, "duration": total, "x": 0.5, "y": y, "width": 1, "layer": 90} for y in (BARS / 2, 1 - BARS / 2)]
        now, latest = self.load(project_id)
        if {k: v for k, v in latest.items() if k != "media"} != {k: v for k, v in start.items() if k != "media"}:
            raise ToolError("Someone edited the project meanwhile; nothing was overwritten. Run this again.")
        doc["media"], base = latest["media"], now  # the sounds made above are in it
        doc = _run(self, project_id, doc, ops + made, access)
        for t in ("overlays", "audio"):
            for i in doc[t]:
                if i["id"] not in before:
                    i["made_by"] = "style"
        for c in doc["clips"]:
            if s := styled.get(c["id"]):
                c["styled"] = {**s, **({"zoom": c["zoom"]} if s.get("zoom") else {})}
        done.update(transitions=len(joins), camera_moves=sum(1 for s in styled.values() if s.get("zoom")), sound_effects=sum(1 for o in made if o.get("role") == "sfx"))
        rev = self._commit_over(project_id, base, doc, f"Style: {style}", access.name)
        return {"revision": rev, "duration": D.duration(doc), **done, "next": "render_preview, look at every join and title, then refine."}
    return self._job(project_id, "style", f"{style} style", f"{base}:{style}", work, wait_seconds)


# ------------------------------------------------------------ with the music
@tool("edit", "MAKE THE PICTURE DANCE to music already on the timeline. cuts: nudges existing cuts onto the nearest beat without changing the film's length, never through a spoken word. hit: something on the beat: pulse (the picture bumps), flash (a blink of light) or shake. every: 1 each beat, 4 once a bar.",
      _obj(["project_id"], project_id=PID, cuts=_d(B, "Move cuts onto beats", default=True), hit=_d(S, "On each beat", enum=["none", "pulse", "flash", "shake"], default="none"), every=_d(I, "Beats between hits", default=4, minimum=1, maximum=32),
           amount=_d(N, "0-1", default=0.5, minimum=0.05, maximum=1), start=_d(N, "Only from here, timeline seconds", default=0, minimum=0), end=_d(N, "Only until here", minimum=0), audio_item_id=_d(S, "Which music; the first if omitted"), wait_seconds=WAIT))
def sync_to_beat(self, access, project_id, cuts=True, hit="none", every=4, amount=0.5, start=0, end=None, audio_item_id=None, wait_seconds=45):
    base, doc0 = self.load(project_id)
    item = next((a for a in doc0["audio"] if (a["id"] == audio_item_id if audio_item_id else a["role"] == "bgm")), None)
    if item is None:
        raise ToolError("There is no music on the timeline. Add some with make_music or add_audio role bgm.")

    def work(cancel, progress):
        doc, m = doc0, doc0["media"][item["media_id"]]
        progress("Finding the beat", 5)
        path = self.resolve(doc)(item["media_id"])
        if m["kind"] != "audio":
            raise ToolError("The music must be a sound file.")
        heard = self._cached(project_id, m, "beats1", lambda: M.analyze(path, m, silence_db=-50, min_silence=1, cancel=cancel))
        total = D.duration(doc)
        stop = min(x for x in (total, end, item["end"]) if x is not None)
        beats = [item["start"] + b - item["in"] for b in heard["beats"] if b >= item["in"] - 1e-6]
        if len(beats) < 4:
            raise ToolError("No steady beat was found in this music.")
        words, moved, left = _words(self, project_id, doc), 0, 0
        fps = float(D.fps_fraction(doc["output"]["fps"]))
        if cuts:
            for c in list(doc["clips"][1:]):
                at = next(r["start"] for r in D.layout(doc) if r["clip"]["id"] == c["id"])
                if not start <= at <= stop or c["transition"]:
                    continue
                goal = min(beats, key=lambda b: abs(b - at))
                gap = goal - at
                if abs(gap) < 0.6 / fps:
                    continue
                if abs(gap) > 0.45 or any(w["start"] < max(at, goal) + 0.03 and w["end"] > min(at, goal) - 0.03 for w in words):
                    left += 1
                    continue
                try:
                    doc = _run(self, project_id, doc, [{"op": "roll_edit", "clip_id": c["id"], "delta": gap}], access)
                    moved += 1
                except D.EditError:  # no spare footage on that side, or it is locked
                    left += 1
        hits = [b for b in beats[::every] if start <= b < stop - 0.1]
        ops, skipped = [], 0
        if hit in ("pulse", "shake"):
            for r in D.layout(doc):
                c, mine = r["clip"], [b - r["start"] for b in hits if r["start"] - 1e-6 <= b < r["end"] - 0.1]
                if not mine or c["kind"] == "solid":
                    continue
                if c["zoom"]:
                    skipped += 1
                    continue
                keys, size = [], 1 + 0.16 * amount
                per = 2 if hit == "pulse" else 5
                if len(mine) * per > 56:
                    raise ToolError(f"Too many hits in one clip ({len(mine)}). Use a larger `every`, or a shorter range.")
                for j, t in enumerate(mine):
                    room = min((mine[j + 1] if j + 1 < len(mine) else r["end"] - r["start"]) - t, 0.45)
                    if hit == "pulse":
                        keys += [{"t": t, "scale": size, "ease": "ease_out"}, {"t": t + room * 0.9, "scale": 1, "ease": "hold"}]
                    else:
                        keys += [{"t": t + room * 0.22 * q, "scale": size, "x": 0.5 + dx * amount, "y": 0.5 + dy * amount, "ease": "linear"} for q, (dx, dy) in enumerate(((.5, -.4), (-.5, .3), (.3, .5), (-.2, -.3)))]
                        keys.append({"t": t + room * 0.9, "scale": 1, "ease": "hold"})
                if mine[0] > 0.02:
                    keys.insert(0, {"t": 0, "scale": 1, "ease": "hold"})
                ops.append({"op": "set_zoom", "clip_id": c["id"], "keyframes": [{**k, "t": round(k["t"], 3)} for k in keys]})
        if hit == "flash" and hits:
            from PIL import Image
            white = self._register(project_id, _made(self, project_id, "flash", "png", ["white"], lambda p: Image.new("RGB", (64, 64), "#FFFFFF").save(p)), access.name)["media_id"]
            now, latest = self.load(project_id)
            if {k: v for k, v in latest.items() if k != "media"} != {k: v for k, v in doc0.items() if k != "media"}:
                raise ToolError("Someone edited the project meanwhile; nothing was overwritten. Run this again.")
            doc = {**doc, "media": latest["media"]}
            for t in hits[:400]:
                length = min(0.22, stop - t)
                ops.append({"op": "add_overlay", "media_id": white, "start": round(t, 3), "duration": round(length, 3), "fullscreen": True, "opacity": round(0.15 + 0.6 * amount, 2), "fade_out": round(length * 0.95, 3), "layer": 80})
        else:
            now = base
        if not moved and not ops:
            raise ToolError("Nothing to change: no cut could move to a beat" + ("." if hit == "none" else ", and every clip already has a zoom of its own."))
        doc = _run(self, project_id, doc, ops, access) if ops else doc
        rev = self._commit_over(project_id, now, doc, "Synced to the beat", access.name)
        return {"revision": rev, "tempo_bpm": heard["tempo_bpm"], "cuts_moved": moved, "cuts_left": left, "hits": len(hits) if hit != "none" else 0, **({"note": f"{skipped} clips kept their own zoom."} if skipped else {})}
    return self._job(project_id, "beat", "Sync to the beat", f"{base}:{cuts}:{hit}:{every}", work, wait_seconds)


# ------------------------------------------------------------ words that jump out
@tool("edit", "POP KEY WORDS: shows chosen words or phrases large on screen at the moment they are spoken (kinetic typography). Give phrases exactly as in the script. Choose few: numbers, names, the point of a sentence.",
      _obj(["project_id", "phrases"], project_id=PID, phrases={"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 80}, "minItems": 1, "maxItems": 40}, color=_d(HEX, "Text colour", default="#FFD84D"),
           size=_d(N, "Share of the frame's height", default=0.11, minimum=0.02, maximum=0.4), x=_d(N, "0-1", default=0.5, minimum=0, maximum=1), y=_d(N, "0-1", default=0.3, minimum=0, maximum=1), hold=_d(N, "Seconds after the last word", default=0.7, minimum=0.1, maximum=5),
           all=_d(B, "Every time it is said, not only the first", default=False), sound=_d(S, "With each", enum=["none", "pop", "click", "ding", "impact"], default="none")))
def pop_words(self, access, project_id, phrases, color="#FFD84D", size=0.11, x=0.5, y=0.3, hold=0.7, all=False, sound="none"):
    _, doc = self.load(project_id)
    words, total = _words(self, project_id, doc), D.duration(doc)
    if not words:
        raise ToolError("There is no transcript for this cut. Use transcribe_media or set_transcript first.")
    plain, ops, missing, last = [smart._norm(w["text"]) for w in words], [], [], -1.0
    found = []
    for phrase in phrases:
        want = [q for q in (smart._norm(p) for p in phrase.split()) if q]
        at = [k for k in range(len(plain) - len(want) + 1) if plain[k:k + len(want)] == want] if want else []
        if not at:
            missing.append(phrase)
        found += [(words[k]["start"], words[k + len(want) - 1]["end"], phrase) for k in (at if all else at[:1])]
    if not found:
        raise ToolError(f"Nobody says {', '.join(map(repr, missing))} in this cut. Read it with get_script.")
    mid = _sound(self, project_id, access.name, sound) if sound != "none" else None
    found.sort()
    wide = doc["output"]["width"] / doc["output"]["height"]
    for k, (a, b, phrase) in enumerate(found):
        if a < last:
            continue
        until = min(total, b + hold, found[k + 1][0] if k + 1 < len(found) and found[k + 1][0] > a + 0.3 else 1e9)
        if until - a < 0.15:
            continue
        ops.append({"op": "add_text", "text": phrase.upper(), "start": round(a, 3), "end": round(until, 3), "x": x, "y": y, "size": round(max(0.01, min(size, 1.5 * wide / max(1, len(phrase)))), 4), "color": color, "stroke_width": 0.006, "animation": "pop"})
        if mid:
            ops.append({"op": "add_audio", "media_id": mid, "role": "sfx", "start": round(a, 3), "volume_db": -12})
        last = until - 1e-6
    res = _apply(self, project_id, access, ops, "Popped key words")
    return {**res, "shown": sum(1 for o in ops if o["op"] == "add_text"), **({"not_said": missing} if missing else {})}


# ------------------------------------------------------------ short videos
HOOKS = {"how", "why", "what", "secret", "mistake", "never", "always", "best", "worst", "stop", "nobody", "everyone", "truth", "imagine", "problem", "first", "free", "money", "crazy", "actually", "biggest", "wrong", "ever", "surprising", "because"}


def short_ideas(words: list[dict[str, Any]], low: float, high: float) -> list[dict[str, Any]]:
    """Runs of whole sentences that could stand alone, best first, without overlaps. Leads for a person or AI to judge."""
    sentences, run = [], []
    for k, w in enumerate(words):
        run.append(w)
        if k == len(words) - 1 or w["text"][-1:] in ".?!" or words[k + 1]["start"] - w["end"] > 0.9:
            sentences.append(run)
            run = []
    ideas = []
    for i in range(len(sentences)):
        for j in range(i, len(sentences)):
            a, b = sentences[i][0]["start"], sentences[j][-1]["end"]
            if b - a > high:
                break
            if b - a < low:
                continue
            said = [w for s in sentences[i:j + 1] for w in s]
            hook = [smart._norm(w["text"]) for w in sentences[i][:14]]
            score = 2 * min(2, sum(h in HOOKS for h in hook)) + 1.5 * any("?" in w["text"] for w in sentences[i]) + 1.0 * any(re.search(r"\d", w["text"]) for w in said)
            score += min(3.5, len(said) / (b - a)) + (0.8 if said[-1]["text"][-1:] in ".?!" else -1)
            score -= 0.5 * sum(max(0, y["start"] - x["end"] - 1) for x, y in zip(said, said[1:])) + (1.5 if hook and hook[0] in ("and", "but", "so", "or", "then", "it", "they", "that") else 0)
            ideas.append({"start": round(a, 2), "end": round(b, 2), "score": round(score, 2), "text": " ".join(w["text"] for w in said)})
    best: list[dict[str, Any]] = []
    for idea in sorted(ideas, key=lambda q: -q["score"]):
        if all(idea["end"] <= b["start"] or idea["start"] >= b["end"] for b in best):
            best.append(idea)
    return best


@tool("edit", "CUT SHORTS out of a long edit: each becomes its own new project, reframed on the subject, with large captions. Without `ranges` it only SUGGESTS passages of whole sentences with their text and creates nothing: read them, choose what stands on its own and opens strongly, then call again with ranges. The long edit is untouched.",
      _obj(["project_id"], project_id=PID, ranges={"type": "array", "minItems": 1, "maxItems": 10, "items": _obj(["start", "end"], start=_d(N, "Timeline seconds", minimum=0), end=_d(N, "Timeline seconds", minimum=0), title=_d(S, "Headline kept on top", maxLength=120))},
           format=_d(S, "Shape", enum=list(FORMATS), default="vertical"), min_seconds=_d(N, "For suggestions", default=15, minimum=3, maximum=180), max_seconds=_d(N, "For suggestions", default=59, minimum=5, maximum=600),
           caption_look=_d(S, "Captions", enum=list(D.CAPTION_PRESETS), default="impact"), wait_seconds=WAIT))
def make_shorts(self, access, project_id, ranges=None, format="vertical", min_seconds=15, max_seconds=59, caption_look="impact", wait_seconds=45):
    rev, doc = self.load(project_id)
    total = D.duration(doc)
    if not doc["clips"]:
        raise ToolError("The timeline is empty.")
    if not ranges:
        words = _words(self, project_id, doc)
        if not words:
            raise ToolError("Suggestions need a transcript (transcribe_media or set_transcript). Or choose the ranges yourself.")
        ideas = short_ideas(words, min_seconds, max_seconds)[:8]
        return {"revision": rev, "suggestions": ideas, "next": "Nothing was made yet. Call again with the ranges you choose." if ideas else "No run of whole sentences has that length. Change min_seconds and max_seconds."}
    for r in ranges:
        if not r["start"] + 1 <= r["end"] <= total + 0.05:
            raise ToolError(f"A short must last at least a second and lie inside the edit (0 to {total}s).")
    if access.projects is not None:
        raise ToolError("This API key is limited to certain projects, so it cannot make new ones.")

    def work(cancel, progress):
        made, W, H = [], *FORMATS[format]
        for k, r in enumerate(ranges):
            progress(f"Short {k + 1} of {len(ranges)}", 100 * k / len(ranges))
            d = copy.deepcopy(doc)
            guard, d["protected"], d["locks"] = d["protected"], [], []  # the copy may be cut; the promise belongs to the original
            a, b = r["start"], min(total, r["end"])
            had = bool(d["captions"])
            ops = [{"op": "remove_range", "start": b, "end": total}] if b < total - 0.05 else []
            ops += [{"op": "remove_range", "start": 0, "end": a}] if a > 0.05 else []
            old = d["output"]
            shrink = min(1.0, ((W / H) / (old["width"] / old["height"])) ** 0.5)
            d = _run(self, project_id, d, [*ops, {"op": "set_output", "width": W, "height": H}], access)
            d["protected"] = guard
            for t in d["texts"]:
                t["size"] = round(max(0.01, t["size"] * shrink), 4)
            if more := self._follow_ops(project_id, d, d["clips"], cancel):
                d = _run(self, project_id, d, more, access)
            upright = H > W
            style = {"op": "set_caption_style", "preset": caption_look, "y": 0.72 if upright else 0.84}
            if upright:
                style["size"] = round(0.62 * D.CAPTION_PRESETS[caption_look].get("size", 0.055), 4)
            said = any(self._transcript(project_id, d["media"][c["media_id"]]) for c in d["clips"] if c["kind"] == "media")
            ops = [style] if said or had else []
            ops += [{"op": "generate_captions", "words_per_card": 3 if upright else 5}] if said else []
            if r.get("title"):
                ops.append({"op": "add_text", "text": r["title"], "start": 0, "end": D.duration(d), "preset": "callout", "y": 0.13, "size": 0.034 if upright else 0.06, "animation": "none"})
            d = _run(self, project_id, d, ops, access) if ops else d
            n = 1
            while True:
                pid = f"{project_id[:52]}_short{n}"
                try:
                    self.create_project(access, pid, width=W, height=H, fps=old["fps"])
                    break
                except ToolError:
                    n += 1
                    if n > 500:
                        raise
            for m in d["media"].values():
                src = self._dir(project_id) / "transcripts" / f"{m['sha256'][:16]}.json"
                if src.is_file():
                    _write(self._dir(pid) / "transcripts" / src.name, _read(src))
            with self._lock(pid):
                self._commit(pid, d, f"Short from {project_id}, {a:g}-{b:g}s", access.name)
            made.append({"project_id": pid, "duration": D.duration(d), "from": [a, b]})
        return {"shorts": made, "next": "render_preview each one and look at the framing."}
    return self._job(project_id, "shorts", "Make Shorts", f"{rev}:{json.dumps(ranges)}:{format}", work, wait_seconds)


# ------------------------------------------------------------ pictures to share
def _rate(jpeg: bytes) -> float:
    """How good a frame is as a still: sharp, well lit, colourful, with a person if there is one."""
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    img = cv2.resize(img, (320, max(2, round(320 * img.shape[0] / img.shape[1]))), interpolation=cv2.INTER_AREA)
    grey, hsv, ycc = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.cvtColor(img, cv2.COLOR_BGR2HSV), cv2.cvtColor(img, cv2.COLOR_BGR2YCrCb)
    light, skin = float(grey.mean()) / 255, float(((ycc[..., 1] > 136) & (ycc[..., 1] < 172) & (ycc[..., 2] > 85) & (ycc[..., 2] < 127) & (ycc[..., 0] > 40)).mean())
    return (min(1.5, float(cv2.Laplacian(grey, cv2.CV_64F).var()) / 400) + 1.2 * float(grey.std()) / 64 + 0.6 * float(hsv[..., 1].mean()) / 128 - 3 * abs(light - 0.5) + (0.8 if 0.02 < skin < 0.45 else 0))


@tool("export", "MAKE A THUMBNAIL: the sharpest, best-lit frame (or the one at `time`), graded up, with a few large words beside the subject. Without `text` and `time` it also shows other good frames to choose from. Saved as JPG in the exports. Keep the words few and true to the video.",
      _obj(["project_id"], project_id=PID, time=_d(N, "Timeline seconds", minimum=0), text=_d(S, "Up to about 5 words; new lines allowed", maxLength=80), side=_d(S, "Where the words go", enum=["auto", "left", "right", "center"], default="auto"),
           color=_d(HEX, "Colour of the last line", default="#FFE600"), punch=_d(N, "How strongly to boost colour and contrast, 0-1", default=0.5, minimum=0, maximum=1), zoom=_d(N, "Crop in on the subject", default=1, minimum=1, maximum=3)))
def make_thumbnail(self, access, project_id, time=None, text=None, side="auto", color="#FFE600", punch=0.5, zoom=1):
    rev, doc = self.load(project_id)
    rows, total, find = D.layout(doc), D.duration(doc), self.resolve(doc)

    def spot(t: float) -> tuple[dict[str, Any], float] | None:
        r = next((r for r in reversed(rows) if r["start"] <= t < r["end"]), None)
        if r is None or r["clip"]["kind"] == "solid":
            return None
        c = r["clip"]
        return c, 0.0 if c["kind"] == "image" else c["at"] if c["kind"] == "freeze" else min(D._src_at(c, t - r["start"]), doc["media"][c["media_id"]]["duration"] - 0.1)
    times = [time] if time is not None else [total * (k + 0.5) / 20 for k in range(20)]
    seen = []
    for t in times:
        if at := spot(t):
            jpeg = M.grab_frame(find(at[0]["media_id"]), at[1], 480, at[0]["kind"] == "image")
            seen.append((_rate(jpeg), t, at, jpeg))
    if not seen:
        raise ToolError("There is no footage at that time." if time is not None else "The timeline has no footage.")
    seen.sort(key=lambda q: -q[0])
    _, t, (c, src), _ = seen[0]
    m, out = doc["media"][c["media_id"]], doc["output"]
    k = 1280 / max(out["width"], out["height"]) if max(out["width"], out["height"]) < 1280 else min(1.0, 1920 / max(out["width"], out["height"]))
    W, H = round(out["width"] * k / 2) * 2, round(out["height"] * k / 2) * 2
    x, y = c["focus_x"], c["focus_y"]
    if m["kind"] == "video":
        scan = self._scan(project_id, doc, c["media_id"])
        x, y = float(smart._slice(scan, "x", src, src + 0.25)[0]), float(smart._slice(scan, "y", src, src + 0.25)[0])
    if side == "auto":
        side = "left" if x > 0.56 else "right" if x < 0.44 else "center"
    # The frame comes from the renderer, not the raw footage: what was blurred or graded in the edit must be so here too.
    still = copy.deepcopy(c)
    if c["kind"] == "media":
        row = next(r for r in rows if r["clip"]["id"] == c["id"])
        D._shift_local(still, max(0.0, t - row["start"]))
        still.update({"in": src, "out": min(m["duration"], src + 0.2 * c["speed"]), "reverse": False, "stabilize": False, "smooth_slowmo": False})
        for g in still["blur_regions"]:
            g["start"] = max(0.0, g["start"])
    still.update(transition=None, zoom=[], track=[], fit="cover", focus_x=min(1, max(0, x)), focus_y=min(1, max(0, y)), fade_in=0, fade_out=0, muted=True)
    small = {**D.new_document(W, H, out["fps"]), "media": doc["media"], "clips": [still]}
    chain = [f"scale=iw*{zoom:.3f}:ih*{zoom:.3f}:flags=lanczos", f"crop={W}:{H}:x='clip(iw*{x:.4f}-{W}/2,0,iw-{W})':y='clip(ih*{y:.4f}-{H}/2,0,ih-{H})'",
             f"eq=contrast={1 + 0.25 * punch:.3f}:saturation={1 + 0.5 * punch:.3f}", f"unsharp=5:5:{0.8 * punch:.2f}", "format=yuv420p"]
    with tempfile.TemporaryDirectory() as tmp:
        if text:
            lines = [q.strip() for q in text.strip().split("\n") if q.strip()]
            if len(lines) == 1 and len(lines[0]) > 10:  # balance one long line over two or three
                want, built = max(8, -(-len(lines[0]) // (3 if len(lines[0]) > 24 else 2)) + 2), [""]
                for w in lines[0].split():
                    if built[-1] and len(built[-1]) + 1 + len(w) > want:
                        built.append("")
                    built[-1] = f"{built[-1]} {w}".strip()
                lines = built
            share = 0.9 if side == "center" else 0.52
            size = min(0.24 if W >= H else 0.12, 0.8 / len(lines) / 1.05, share * W / H / (0.66 * max(len(q) for q in lines)))
            card = D.new_document(W, H)
            tx, mid = {"left": 0.04, "right": 0.96, "center": 0.5}[side], 0.5 if side != "center" else 0.97 - size * len(lines) * 0.55
            ops = [{"op": "add_text", "text": q.upper(), "start": 0, "end": 5, "font": "Impact", "size": round(size, 4), "x": tx, "y": round(min(0.98, max(0.02, mid + (j - (len(lines) - 1) / 2) * size * 1.05)), 4), "align": side, "animation": "none",
                    "stroke_width": round(min(0.05, size * 0.07), 4), "color": color if j == len(lines) - 1 else "#FFFFFF"} for j, q in enumerate(lines)]
            (Path(tmp) / "words.ass").write_text(build_ass(D.apply_operations(card, ops)[0]), encoding="utf-8")
            chain.append("ass=words.ass")
        out_path = self.root / "output" / project_id / f"{project_id}_{rev}_{datetime.now():%Y%m%d_%H%M%S}_thumbnail.jpg"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        engine = Renderer(small, resolve=find, cache_dir=self.root / "cache" / "agent_segments", prof=profile(small, "final"))
        M.run_ffmpeg(["-i", str(engine.segment(engine.rows[0])), "-frames:v", "1", "-vf", ",".join(chain), "-q:v", "2", "-update", "1", "thumb.jpg"], cwd=Path(tmp))
        shutil.move(str(Path(tmp) / "thumb.jpg"), out_path)
    frames = [("thumbnail", M.grab_frame(out_path, 0, 640, True))]
    if time is None and not text:
        frames += [(f"time {q[1]:.1f}", q[3]) for q in seen[1:6]]
    return {"file": out_path.relative_to(self.root).as_posix(), "time": round(t, 2), "width": W, "height": H, "download": f"/agent/v1/projects/{project_id}/files/exports/{out_path.name}", "_jpeg": _sheet(frames)}


@tool("export", "MAKE A GIF of a short stretch of the edit, for chats, documents and posts.",
      _obj(["project_id", "start", "end"], project_id=PID, start=_d(N, "Timeline seconds", minimum=0), end=_d(N, "Timeline seconds, 20 s after start at most", minimum=0), width=_d(I, "Pixels", default=480, minimum=120, maximum=800), fps=_d(I, "Frames per second", default=12, minimum=5, maximum=25), wait_seconds=WAIT))
def export_gif(self, access, project_id, start, end, width=480, fps=12, wait_seconds=45):
    rev, doc = self.load(project_id)
    if not 0.2 <= end - start <= 20 or start >= D.duration(doc):
        raise ToolError("Choose between 0.2 and 20 seconds inside the edit.")
    out = self.root / "output" / project_id / f"{project_id}_{rev}_{datetime.now():%Y%m%d_%H%M%S}.gif"

    def work(cancel, progress):
        film = self.root / self._preview_in_job(project_id, doc, cancel, lambda m, p=None: progress(m, (p or 0) * 0.8))
        out.parent.mkdir(parents=True, exist_ok=True)
        progress("Making the GIF", 85)
        M.run_ffmpeg(["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(film), "-filter_complex", f"[0:v]fps={fps},scale={width}:-2:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4", "-loop", "0", str(out)], cancel=cancel)
        return {"revision": rev, "file": out.relative_to(self.root).as_posix(), "size_mb": round(out.stat().st_size / 1e6, 2), "download": f"/agent/v1/projects/{project_id}/files/exports/{out.name}"}
    return self._job(project_id, "gif", f"GIF {rev}", f"{rev}:{start}:{end}:{width}:{fps}", work, wait_seconds)


for _fn in (make_sound, make_music, make_graphic, track_object, split_screen, apply_style, sync_to_beat, pop_words, make_shorts, make_thumbnail, export_gif):
    setattr(Studio, _fn.__name__, _fn)
