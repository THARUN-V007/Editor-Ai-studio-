"""Editing the material itself: pictures, clips and sounds, whether filmed, made or found online. Adds methods to Studio."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from . import document as D
from . import editing as E
from . import media as M
from .service import B, N, PID, S, Studio, ToolError, _d, _obj, _sheet, tool
from .service_code import _apply, _keep
from .service_make import _made
from .service_pro import WAIT

OVERVIEW = 24


def _tile(path: Any, m: dict[str, Any], t: float | None = None, size: tuple[int, int] = (300, 240)) -> bytes:
    """One moment on a tile of fixed size; a chequered ground shows what is see-through."""
    import io

    from PIL import Image

    tile = Image.new("RGB", size, "#22262d")
    if m["kind"] == "image":
        with Image.open(path) as src:
            img = src.convert("RGBA")
            img.thumbnail(size)
        if img.getchannel("A").getextrema()[0] < 250:
            chequer = Image.new("L", (2, 2), 90)
            chequer.putpixel((0, 0), 150)
            chequer.putpixel((1, 1), 150)
            ground = chequer.resize((32, 32), Image.NEAREST)
            for x in range(0, size[0], 32):
                for y in range(0, size[1], 32):
                    tile.paste(ground, (x, y))
    else:
        img = Image.open(io.BytesIO(M.grab_frame(path, min(m["duration"] / 2 if t is None else t, max(0, m["duration"] - 0.1)), size[0]))).convert("RGBA")
        img.thumbnail(size)
    tile.paste(img, ((size[0] - img.width) // 2, (size[1] - img.height) // 2), img)
    buf = io.BytesIO()
    tile.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def _overview(self: Studio, pid: str, ids: list[str]) -> bytes | None:
    """One small picture of each, on a single sheet."""
    _, doc = self.load(pid)
    find, tiles = self.resolve(doc), []
    for mid in dict.fromkeys(ids):
        m = doc["media"].get(mid)
        if m and m["kind"] in ("image", "video"):
            try:
                tiles.append((mid if len(mid) < 31 else mid[:13] + ".." + mid[-15:], _tile(find(mid), m)))
            except (M.MediaError, OSError):
                continue  # one lost file must not hide the others
    return _sheet(tiles[:OVERVIEW]) if tiles else None


@tool("read", f"SEE ALL MATERIAL AT ONCE: one sheet with a small picture of every clip and picture in the project, plus a short list with kinds and lengths. Far cheaper than looking at each. At most {OVERVIEW} per call; use skip for more.",
      _obj(["project_id"], project_id=PID, media_ids={"type": "array", "items": S, "maxItems": OVERVIEW, "description": "Only these"}, skip=_d(N, "Leave out the first ones", default=0, minimum=0, maximum=10000), unused_only=_d(B, "Only what is not in the film yet", default=False)))
def view_library(self, access, project_id, media_ids=None, skip=0, unused_only=False):
    _, doc = self.load(project_id)
    for mid in media_ids or []:
        D._media(doc, mid)
    used = {i.get("media_id") for i in [*doc["clips"], *doc["overlays"], *doc["audio"]]}
    rows = [k for k in media_ids or doc["media"] if not (unused_only and k in used)]
    page = rows[int(skip):int(skip) + OVERVIEW]
    pic = _overview(self, project_id, page)
    return {"media": [" ".join(filter(None, (k, doc["media"][k]["kind"], f"{doc['media'][k]['duration']:.1f}s" if doc["media"][k]["duration"] else "", "used" if k in used else "", (doc["media"][k].get("info") or {}).get("note", "")[:50]))) for k in page],
            **({"more": len(rows) - int(skip) - len(page)} if len(rows) > int(skip) + len(page) else {}), **({"_jpeg": pic} if pic else {})}


@tool("edit", "EDIT A PHOTO, CLIP OR SOUND ITSELF, like a photo editor, clip trimmer and sound editor in one: footage, things you made and things you found online. Steps run in order, each {\"do\": name, ...}; the original is kept and a new media item comes back with a before/after picture. "
      "x,y are centres and sizes are shares 0-1; amounts 0-1; ? marks optional. " + E.describe() + f". Shapes: {', '.join(E.SHAPES)}. Looks: {', '.join(E.LOOKS)}. "
      "Example, a sticker: [{\"do\":\"remove_background\"},{\"do\":\"outline\"},{\"do\":\"shadow\"}]. remove_background keeps what stands out inside its box: put the box round one whole subject, before any crop, and look at the result. replace=true shows the result everywhere the original is used. Words on a picture: make_meme. Source and licence carry over. Never use it to make a real person seem to do or say what they did not.",
      _obj(["project_id", "media_id", "steps"], project_id=PID, media_id=S, steps={"type": "array", "minItems": 1, "maxItems": 20, "items": {"type": "object", "required": ["do"], "properties": {"do": {"type": "string", "enum": list(E.STEPS)}}}},
           replace=_d(B, "Use it in place of the original on the timeline", default=False), picture=_d(B, "Return before/after", default=True), wait_seconds=WAIT))
def edit_media(self, access, project_id, media_id, steps, replace=False, picture=True, wait_seconds=45):
    m, path = self._media(project_id, media_id, "image", "video", "audio")
    doc = self.load(project_id)[1]
    steps = E.check(steps, m["kind"])
    done = {s["do"] for s in steps}
    others = {s["media_id"]: D._media(doc, s["media_id"], "image")["sha256"] for s in steps if s.get("media_id")}
    if replace:
        if m["kind"] != "image" and done & E.RESHAPES_TIME:
            raise ToolError(f"{', '.join(sorted(done & E.RESHAPES_TIME))} changes its length or kind, so it cannot take the original's place. Leave out replace and add the result yourself.")
        if done & E.TURNS and any(c.get("media_id") == media_id and (c.get("blur_regions") or c.get("track")) for c in doc["clips"]):
            raise ToolError("A clip of this has something hidden or followed by position. Moving the picture under it would uncover that, so edit it without replace and hide it again.")
    last = steps[-1]["do"]
    ext = "png" if m["kind"] == "image" or last == "frame" else "wav" if m["kind"] == "audio" or last == "sound" else "mov" if m.get("codec") in ("qtrle", "png") else "mp4"

    def work(cancel, progress):
        progress("Editing it", 10)
        find = self.resolve(doc)

        def make(part):
            if m["kind"] == "image":
                E.edit_picture(path, part, steps, find)
            else:
                E.edit_moving(path, part, steps, m, cancel=cancel, progress=progress)
        made = _made(self, project_id, "edit", ext, ["edit", 1, m["sha256"], steps, others], make)
        infos = [m.get("info") or {}, *((doc["media"][o].get("info") or {}) for o in others)]
        mid = _keep(self, project_id, access.name, made, ["edited"], None)
        facts = {k: " + ".join(dict.fromkeys(i[k] for i in infos if i.get(k)))[:n] for k, n in (("source", 500), ("licence", 200), ("note", 200))}
        _apply(self, project_id, access, [{"op": "set_media_info", "media_id": mid, "tags": ["edited", *[t for t in infos[0].get("tags", []) if t != "edited"]], **{k: v for k, v in facts.items() if v}}], f"Edited {media_id}: {', '.join(s['do'] for s in steps)}"[:200])
        new = self.load(project_id)[1]["media"][mid]
        out = {"media_id": mid, **{k: new[k] for k in ("kind", "width", "height", "duration", "has_audio") if new.get(k)}}
        if replace:
            out["changed"] = _apply(self, project_id, access, [{"op": "swap_media", "media_id": media_id, "new_media_id": mid}], f"Used the edited {media_id}")["results"][0]["changed"]
        if new["kind"] == "audio":
            out["loudness"] = M.measure_loudness(made, cancel)
        return {**out, "revision": self.load(project_id)[0]}
    res = self._job(project_id, "edit_media", f"Edit {media_id}", hashlib.sha256(json.dumps([media_id, steps, replace], sort_keys=True).encode()).hexdigest()[:16], work, wait_seconds)
    if picture and res.get("state") == "completed" and m["kind"] != "audio" and last != "sound":
        new, file = self._media(project_id, res["media_id"])
        size = (480, 400) if new["kind"] == "image" else (400, 300)
        tiles = [("before", _tile(path, m, size=size))] + ([("after", _tile(file, new, size=size))] if new["kind"] == "image" else [(f"after {new['duration'] * k:.1f}s", _tile(file, new, new["duration"] * k, size)) for k in (0.1, 0.5, 0.9)])
        res["_jpeg"] = _sheet(tiles)
    return res


@tool("read", "WHERE THE FILM NEEDS SOMETHING TO SEE: stretches where the same shot stays up with nothing over it, with the words spoken there. Turn each into a need for gather_media (what would a viewer want to see at that moment?) or leave it, when the face tells the story.",
      _obj(["project_id"], project_id=PID, longest=_d(N, "Seconds one bare shot may last", default=5, minimum=1, maximum=60)))
def suggest_visuals(self, access, project_id, longest=5):
    _, doc = self.load(project_id)
    rows, total = D.layout(doc), D.duration(doc)
    if not rows:
        raise ToolError("The timeline is empty.")
    marks = {0.0, total, *(r["start"] for k, r in enumerate(rows) if k and (rows[k - 1]["clip"].get("media_id") != r["clip"].get("media_id")))}
    busy = sorted([(o["start"], o["start"] + o["duration"]) for o in doc["overlays"]])
    edges = sorted(marks | {t for a, b in busy for t in (a, b) if 0 < t < total})
    try:
        said = self.get_script(access, project_id)["lines"]
    except ToolError:
        said = []
    spots = []
    for a, b in zip(edges, edges[1:]):
        if b - a < longest or any(s < b - 0.05 and e > a + 0.05 for s, e in busy):
            continue
        lines = [q for q in said if q["end"] > a and q["start"] < b]
        spots.append({"start": round(a, 2), "end": round(b, 2), **({"lines": [f"{q['start']:.1f}-{q['end']:.1f} {q['text']}" for q in lines][:12]} if lines else {})})
    return {"bare": spots[:30], **({} if said else {"note": "No transcript, so the words are unknown. Look at the frames."}), "advice": "2 to 4 seconds each, starting on the word it shows. Leave the opening line and emotional moments on the speaker."}


for _fn in (view_library, edit_media, suggest_visuals):
    setattr(Studio, _fn.__name__, _fn)
