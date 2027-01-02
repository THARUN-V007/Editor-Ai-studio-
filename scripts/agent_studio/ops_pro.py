"""Finishing operations: precise trims, markers and locks, sound shaping, grading, keyframes, masks and media notes.

document.py registers these next to its own operations, so they share validation, undo and the all-or-nothing rule.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from . import document as D
from .document import BOOL, COLOR, INT, LIST, NUM, REQ, STR, EditError

MARKER_KINDS = ("note", "chapter", "beat", "setup", "payoff", "reaction", "music")
TRACKS = ("clips", "overlays", "audio", "texts", "captions")
BUSES = ("speech", "music", "effects", "master")
BLENDS = ("normal", "multiply", "screen", "overlay", "softlight", "lighten", "darken", "difference", "addition",
          "hardlight", "exclusion", "subtract", "divide", "burn", "dodge", "vividlight", "linearlight", "pinlight", "hardmix", "negation", "reflect", "glow", "average")
MASKS = ("none", "rectangle", "rounded", "ellipse", "polygon")
HUES = {"skin": "r+y", "reds": "r", "yellows": "y", "greens": "g", "cyans": "c", "blues": "b", "magentas": "m"}

SPECS: dict[str, dict[str, Any]] = {
    # precise trims
    "roll_edit": {"doc": "Roll the cut BEFORE clip_id by delta seconds: one clip gets longer, the other shorter, nothing else moves.",
                  "params": {"clip_id": (STR, REQ), "delta": (NUM, REQ, -3600, 3600)}},
    "slip_clip": {"doc": "Slip: show a different part of the same footage (delta SOURCE seconds) without moving the clip or changing its length.",
                  "params": {"clip_id": (STR, REQ), "delta": (NUM, REQ, -3600, 3600)}},
    "slide_clip": {"doc": "Slide a clip earlier or later between its neighbours, which give or take the time. Total length is unchanged.",
                   "params": {"clip_id": (STR, REQ), "delta": (NUM, REQ, -3600, 3600)}},
    "split_edit": {"doc": "J-cut / L-cut, the basis of natural dialogue. lead: this clip's sound starts that many seconds before its picture. lag: its sound carries on over the next clip.",
                   "params": {"clip_id": (STR, REQ), "lead": (NUM, None, 0, 5), "lag": (NUM, None, 0, 5)}},
    "speed_ramp": {"doc": "Glide between speeds. points: [{t, speed}], t in SOURCE seconds, speed 0.1-16. The clip becomes short pieces; its sound is muted unless keep_sound.",
                   "params": {"clip_id": (STR, REQ), "points": (LIST, REQ), "keep_sound": (BOOL, False)}},
    # story and safety
    "add_marker": {"doc": "Mark a moment. It follows the footage; kind music stays at its time. Give a payoff the setup's marker id in `link` and check_edit warns if the story breaks.",
                   "params": {"t": (NUM, REQ, 0, 86400), "label": (STR, ""), "kind": (STR, "note", MARKER_KINDS), "link": (STR, None)}},
    "lock": {"doc": "Promise not to touch something. tracks: any of clips, overlays, audio, texts, captions; and/or a timeline range start-end. Any later edit that would change or shift it is refused.",
             "params": {"tracks": (LIST, None), "start": (NUM, None, 0, 86400), "end": (NUM, None, 0, 86400), "reason": (STR, "")}},
    "unlock": {"doc": "Remove a lock. Locks made by the human need the admin scope.", "params": {"lock_id": (STR, REQ)}},
    "set_media_info": {"doc": "File footage: bin, tags, note, licence, source (where it came from), ai_generated, and for interviews side (left/right: which side of the 180-degree line the camera is on).",
                       "params": {"media_id": (STR, REQ), "bin": (STR, None), "tags": (LIST, None), "note": (STR, None), "licence": (STR, None),
                                  "source": (STR, None), "ai_generated": (BOOL, None), "side": (STR, None, ("left", "right", "neutral"))}},
    # sound
    "set_volume_keyframes": {"doc": "Draw volume over time on a clip, sound or unmuted overlay. keyframes: [{t, db, ease}], t seconds from its start, db -60..24. [] clears.",
                             "params": {"target_id": (STR, REQ), "keyframes": (LIST, REQ)}},
    "set_audio": {"doc": "Shape sound on a clip (or all), a sound item, or a bus: bus:speech, bus:music, bus:effects, bus:master. eq: [{freq, gain, q, type: bell|low_shelf|high_shelf}]. "
                         "compress 0-1 is amount. pan -1..1. pitch in semitones, without changing speed. volume_db and muted only for buses. Replaces the previous shaping.",
                  "params": {"target_id": (STR, REQ), "eq": (LIST, None), "highpass": (NUM, None, 20, 2000), "lowpass": (NUM, None, 500, 20000), "compress": (NUM, None, 0, 1),
                             "gate_db": (NUM, None, -80, -20), "pan": (NUM, None, -1, 1), "pitch": (NUM, None, -24, 24), "volume_db": (NUM, None, -60, 24), "muted": (BOOL, None)}},
    "add_room_tone": {"doc": "Loop a speech-free stretch (in-out, at least 0.5s) of the location sound quietly under the whole edit, so cuts and gaps do not drop to dead silence.",
                      "params": {"media_id": (STR, REQ), "in": (NUM, REQ, 0, 86400), "out": (NUM, REQ, 0, 86400), "volume_db": (NUM, 0, -60, 24)}},
    # picture finishing
    "set_grade": {"doc": "Finishing grade on top of set_color, for a clip, an overlay or all clips. lift/gamma/gain are colour wheels [r,g,b] -1..1. curves: {master|red|green|blue: [[x,y],...]} 0-1. "
                         "isolate: [{range: skin|reds|yellows|greens|cyans|blues|magentas, hue -180..180, saturation -1..1, brightness -1..1}]. Only given parts change; reset clears them first.",
                  "params": {"target_id": (STR, REQ), "lift": (LIST, None), "gamma": (LIST, None), "gain": (LIST, None), "curves": ("object", None), "isolate": (LIST, None),
                             "vibrance": (NUM, None, -2, 2), "reset": (BOOL, False)}},
    "set_keyframes": {"doc": "Animate an overlay or a title. keyframes: [{t, x, y, scale, opacity, rotation, ease}], t seconds from its start; x/y 0-1, scale multiplies its size. [] clears.",
                      "params": {"item_id": (STR, REQ), "keyframes": (LIST, REQ)}},
    "set_overlay_look": {"doc": "Cut an overlay to a shape and choose how it mixes with the picture. mask x,y,w,h and polygon points are 0-1 inside the overlay; feather softens the edge.",
                         "params": {"item_id": (STR, REQ), "mask": (STR, None, MASKS), "x": (NUM, 0, 0, 1), "y": (NUM, 0, 0, 1), "w": (NUM, 1, 0.01, 1), "h": (NUM, 1, 0.01, 1),
                                    "points": (LIST, None), "feather": (NUM, 0, 0, 0.5), "invert": (BOOL, False), "blend": (STR, None, BLENDS)}},
}
MOVES_FOOTAGE = {"roll_edit", "slide_clip", "slip_clip", "speed_ramp"}


def number(op: str, value: Any, low: float, high: float, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise EditError(f"{op}: {what} must be a number from {low} to {high} (got {value!r}).")
    return float(value)


def read_ease(op: str, ease: Any) -> Any:
    """A named ease, or a curve [x1, y1, x2, y2] as in CSS cubic-bezier."""
    if isinstance(ease, list) and len(ease) == 4:
        x1, y1, x2, y2 = (number(op, v, low, high, "ease curve") for v, (low, high) in zip(ease, ((0, 1), (-3, 4), (0, 1), (-3, 4))))
        return [x1, y1, x2, y2]
    if not isinstance(ease, str) or ease not in D.EASES:
        raise EditError(f"{op}: ease must be one of {list(D.EASES)}, or a curve [x1, y1, x2, y2].")
    return ease


def read_keyframes(op: str, rows: list[Any], fields: dict[str, tuple[float, float]], needed: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    out = []
    for k in rows:
        if not isinstance(k, dict) or set(k) - set(fields) - {"t", "ease"}:
            raise EditError(f"{op}: each keyframe is an object with t, ease and any of {list(fields)}.")
        k = {**k, "ease": read_ease(op, k.get("ease", "ease_in_out"))}
        frame = {"t": number(op, k.get("t"), 0, 86400, "t"), "ease": k.get("ease", "ease_in_out")}
        for name, (low, high) in fields.items():
            if name in needed or k.get(name) is not None:
                frame[name] = number(op, k.get(name), low, high, name)
        out.append(frame)
    if len(out) > 60:
        raise EditError(f"{op}: at most 60 keyframes.")
    return sorted(out, key=lambda k: k["t"])


def _footage(doc: dict[str, Any], clip: dict[str, Any], op: str) -> float:
    if clip["kind"] != "media":
        raise EditError(f"{op}: {clip['id']} is a still or colour card, which has no other footage to show. Use trim_clip.")
    return doc["media"][clip["media_id"]]["duration"]


def _edge(doc: dict[str, Any], c: dict[str, Any], side: str, seconds: float, op: str) -> None:
    """Lengthen (+) or shorten (-) a clip by timeline seconds at its start or end."""
    src = seconds * c["speed"]
    at_in = (side == "start") != bool(c["reverse"])
    a, b = (c["in"] - src, c["out"]) if at_in else (c["in"], c["out"] + src)
    if c["kind"] == "media":
        limit = _footage(doc, c, op)
        if a < -1e-3 or b > limit + 1e-3:
            room = c["in"] if at_in else limit - c["out"]
            raise EditError(f"{op}: {c['id']} has only {room / c['speed']:.2f}s of extra footage on that side.")
        a, b = max(0.0, a), min(limit, b)
    if b - a < 0.04 * c["speed"]:
        raise EditError(f"{op}: that would leave nothing of {c['id']}.")
    if seconds < 0:
        D._check_protected(doc, c, *((c["in"], a) if at_in else (b, c["out"])))
    if side == "start":
        D._shift_local(c, -seconds)
    c["in"], c["out"] = D._r(a), D._r(b)


def _frames(doc, delta: float) -> float:
    """A whole number of frames, so what one clip gains its neighbour loses exactly and nothing later moves."""
    fps = float(D.fps_fraction(doc["output"]["fps"]))
    return round(delta * fps) / fps


def roll_edit(doc, p, ctx):
    i, c = D._get_clip(doc, p["clip_id"])
    if i == 0:
        raise EditError("roll_edit: the first clip has no cut before it.")
    delta = _frames(doc, p["delta"])
    _edge(doc, doc["clips"][i - 1], "end", delta, "roll_edit")
    _edge(doc, c, "start", -delta, "roll_edit")


def slip_clip(doc, p, ctx):
    _, c = D._get_clip(doc, p["clip_id"])
    limit = _footage(doc, c, "slip_clip")
    a, b = c["in"] + p["delta"], c["out"] + p["delta"]
    if a < -1e-3 or b > limit + 1e-3:
        raise EditError(f"slip_clip: delta can be from {-c['in']:.2f} to {limit - c['out']:.2f}.")
    D._check_protected(doc, c, *((c["in"], min(a, c["out"])) if p["delta"] > 0 else (max(b, c["in"]), c["out"])))
    c["in"], c["out"] = D._r(max(0.0, a)), D._r(min(limit, b))


def slide_clip(doc, p, ctx):
    i, _ = D._get_clip(doc, p["clip_id"])
    if i in (0, len(doc["clips"]) - 1):
        raise EditError("slide_clip: the clip needs a neighbour on both sides.")
    delta = _frames(doc, p["delta"])
    _edge(doc, doc["clips"][i - 1], "end", delta, "slide_clip")
    _edge(doc, doc["clips"][i + 1], "start", -delta, "slide_clip")


def split_edit(doc, p, ctx):
    i, c = D._get_clip(doc, p["clip_id"])
    limit = _footage(doc, c, "split_edit")
    if c["reverse"] or c["muted"]:
        raise EditError("split_edit: the clip is reversed or muted, so it has no sound to carry over.")
    other = c.get("audio_from")
    offset, limit = (other["offset"], doc["media"][other["media_id"]]["duration"]) if other else (0.0, limit)
    if p["lead"] is not None:
        if p["lead"] and i == 0:
            raise EditError("split_edit: the first clip has nothing to lead into.")
        if c["in"] + offset - p["lead"] * c["speed"] < -1e-3:
            raise EditError(f"split_edit: only {(c['in'] + offset) / c['speed']:.2f}s of sound exists before this clip.")
        c["audio_lead"] = p["lead"]
    if p["lag"] is not None:
        if p["lag"] and i == len(doc["clips"]) - 1:
            raise EditError("split_edit: the last clip has nothing to carry over.")
        if c["out"] + offset + p["lag"] * c["speed"] > limit + 1e-3:
            raise EditError(f"split_edit: only {(limit - c['out'] - offset) / c['speed']:.2f}s of sound exists after this clip.")
        c["audio_lag"] = p["lag"]


def speed_ramp(doc, p, ctx):
    i, c = D._get_clip(doc, p["clip_id"])
    _footage(doc, c, "speed_ramp")
    if c["reverse"]:
        raise EditError("speed_ramp: turn off reverse first.")
    points = sorted(((number("speed_ramp", k.get("t") if isinstance(k, dict) else None, 0, 86400, "t"),
                      number("speed_ramp", k.get("speed"), 0.1, 16, "speed")) for k in p["points"]))
    if not 2 <= len(points) <= 20:
        raise EditError("speed_ramp: give 2 to 20 points.")

    def speed_at(t: float) -> float:
        for (a, va), (b, vb) in zip(points, points[1:]):
            if a <= t <= b and b > a:
                k = (t - a) / (b - a)
                return va * (vb / va) ** (k * k * (3 - 2 * k))  # equal ratios look like equal steps
        return points[0][1] if t < points[0][0] else points[-1][1]

    fps = float(D.fps_fraction(doc["output"]["fps"]))
    pieces, t = [], c["in"]
    while t < c["out"] - 1e-6:
        changing = any(a <= t < b and va != vb for (a, va), (b, vb) in zip(points, points[1:]))
        if changing:  # four output frames per step is smooth, and keeps every piece a whole number of frames
            v = speed_at(min(c["out"], t + speed_at(t) * 2 / fps))
            stop = t + v * 4 / fps
        else:
            v = speed_at(t)
            stop = min([a for a, _ in points if a > t + 1e-6] + [c["out"]])
        if c["out"] - stop < v * 2 / fps:
            stop = c["out"]
        pieces.append((t, min(stop, c["out"]), v))
        t = pieces[-1][1]
        if len(pieces) > 300:
            raise EditError("speed_ramp: the ramp is too long. Use points closer together.")
    made = []
    for k, (a, b, v) in enumerate(pieces):
        q = copy.deepcopy(c)
        q.update({"id": D._id("clip"), "in": D._r(a), "out": D._r(b), "speed": round(v, 5), "zoom": [], "volume_keys": [], "audio_lead": 0, "audio_lag": 0,
                  "fade_in": c["fade_in"] if k == 0 else 0.0, "fade_out": c["fade_out"] if k == len(pieces) - 1 else 0.0,
                  "transition": c["transition"] if k == 0 else None, "muted": c["muted"] or not p["keep_sound"]})
        q["blur_regions"] = [{**g, "start": 0, "end": None} for g in c["blur_regions"]]  # never uncover something private
        made.append(q)
    doc["clips"][i:i + 1] = made
    return {"clip_ids": [q["id"] for q in made]}


def add_marker(doc, p, ctx):
    if p["link"] and not any(m["id"] == p["link"] for m in doc["markers"]):
        raise EditError(f"add_marker: no marker '{p['link']}' to link to.")
    item = {"id": D._id("mark"), "start": p["t"], "label": p["label"][:200], "kind": p["kind"], "link": p["link"]}
    if p["kind"] == "music":
        item["role"] = "bgm"  # stays at its time, like the music it belongs to
    doc["markers"].append(item)
    return {"item_id": item["id"]}


def lock(doc, p, ctx):
    tracks = p["tracks"] or []
    if any(t not in TRACKS for t in tracks):
        raise EditError(f"lock: tracks must be from {list(TRACKS)}.")
    if (p["start"] is None) != (p["end"] is None) or (p["start"] is not None and p["end"] <= p["start"]):
        raise EditError("lock: give both start and end, with end after start.")
    if not tracks and p["start"] is None:
        raise EditError("lock: give tracks, a start-end range, or both.")
    item = {"id": D._id("lock"), "tracks": tracks or list(TRACKS), "start": p["start"], "end": p["end"], "reason": p["reason"][:200], "by_human": bool(ctx.get("admin"))}
    doc["locks"].append(item)
    return {"lock_id": item["id"]}


def unlock(doc, p, ctx):
    found = next((x for x in doc["locks"] if x["id"] == p["lock_id"]), None)
    if found is None:
        raise EditError(f"No lock '{p['lock_id']}'.")
    if found["by_human"] and not ctx.get("admin"):
        raise EditError("The human made that lock. Ask them to remove it.")
    doc["locks"].remove(found)


def set_media_info(doc, p, ctx):
    m = D._media(doc, p["media_id"])
    if p["tags"] is not None and not all(isinstance(t, str) and len(t) <= 60 for t in p["tags"]):
        raise EditError("set_media_info: tags must be short texts.")
    m["info"] = {**m.get("info", {}), **{k: v for k, v in p.items() if k != "media_id" and v is not None}}


def _sounding(doc: dict[str, Any], target: str) -> list[dict[str, Any]]:
    if target == "all" or any(c["id"] == target for c in doc["clips"]):
        return D._targets(doc, target)
    track, _, item = D._find_item(doc, target)
    if track not in ("audio", "overlays"):
        raise EditError(f"'{target}' has no sound.")
    return [item]


def set_volume_keyframes(doc, p, ctx):
    frames = read_keyframes("set_volume_keyframes", p["keyframes"], {"db": (-60, 24)}, ("db",))
    for c in _sounding(doc, p["target_id"]):
        c["volume_keys"] = copy.deepcopy(frames)


def set_audio(doc, p, ctx):
    shape = {k: p[k] for k in ("highpass", "lowpass", "compress", "gate_db", "pan", "pitch") if p[k] is not None}
    bands = []
    for b in p["eq"] or []:
        if not isinstance(b, dict) or b.get("type", "bell") not in ("bell", "low_shelf", "high_shelf"):
            raise EditError("set_audio: eq bands look like {freq, gain, q, type: bell|low_shelf|high_shelf}.")
        bands.append({"freq": number("set_audio", b.get("freq"), 20, 20000, "freq"), "gain": number("set_audio", b.get("gain"), -24, 24, "gain"),
                      "q": number("set_audio", b.get("q", 1), 0.1, 20, "q"), "type": b.get("type", "bell")})
    if len(bands) > 12:
        raise EditError("set_audio: at most 12 eq bands.")
    if bands:
        shape["eq"] = bands
    mix = {k: p[k] for k in ("volume_db", "muted") if p[k] is not None}
    if p["target_id"].startswith("bus:"):
        bus = p["target_id"][4:]
        if bus not in BUSES:
            raise EditError(f"set_audio: buses are {['bus:' + b for b in BUSES]}.")
        doc["master"].setdefault("buses", {})[bus] = {**shape, **mix}
        return
    if mix:
        raise EditError("set_audio: volume_db and muted here are for buses. Use set_clip or update_item.")
    for c in _sounding(doc, p["target_id"]):
        c["shape"] = copy.deepcopy(shape)


def add_room_tone(doc, p, ctx):
    m = D._media(doc, p["media_id"], "audio", "video")
    if not m["has_audio"] or p["out"] > m["duration"] + 0.05 or p["out"] - p["in"] < 0.5:
        raise EditError("add_room_tone: choose at least 0.5s inside media that has sound.")
    item = {"id": D._id("aud"), "media_id": p["media_id"], "role": "room_tone", "start": 0, "in": p["in"], "loop_out": p["out"], "end": None,
            "volume_db": p["volume_db"], "fade_in": 0.3, "fade_out": 0.3, "loop": True, "duck": False}
    doc["audio"].append(item)
    return {"item_id": item["id"]}


def set_grade(doc, p, ctx):
    new: dict[str, Any] = {}
    for wheel in ("lift", "gamma", "gain"):
        if p[wheel] is not None:
            if len(p[wheel]) != 3:
                raise EditError(f"set_grade: {wheel} is [red, green, blue].")
            new[wheel] = [number("set_grade", v, -1, 1, wheel) for v in p[wheel]]
    if p["curves"] is not None:
        curves = {}
        for channel, pts in p["curves"].items():
            if channel not in ("master", "red", "green", "blue") or not isinstance(pts, list) or not 2 <= len(pts) <= 16 or any(not isinstance(q, list) or len(q) != 2 for q in pts):
                raise EditError("set_grade: curves look like {master: [[0,0],[0.5,0.55],[1,1]]}, with 2-16 points; also red, green, blue.")
            pts = sorted([number("set_grade", x, 0, 1, "curve x"), number("set_grade", y, 0, 1, "curve y")] for x, y in pts)
            if any(b[0] - a[0] < 0.005 for a, b in zip(pts, pts[1:])):
                raise EditError("set_grade: curve points need different x values.")
            curves[channel] = pts
        new["curves"] = curves
    if p["isolate"] is not None:
        new["isolate"] = []
        for s in p["isolate"][:8]:
            if not isinstance(s, dict) or s.get("range") not in HUES:
                raise EditError(f"set_grade: isolate ranges are {list(HUES)}.")
            new["isolate"].append({"range": s["range"], "hue": number("set_grade", s.get("hue", 0), -180, 180, "hue"),
                                   "saturation": number("set_grade", s.get("saturation", 0), -1, 1, "saturation"),
                                   "brightness": number("set_grade", s.get("brightness", 0), -1, 1, "brightness")})
    if p["vibrance"] is not None:
        new["vibrance"] = p["vibrance"]
    if p["target_id"] == "all" or any(c["id"] == p["target_id"] for c in doc["clips"]):
        targets = D._targets(doc, p["target_id"])
    else:
        track, _, item = D._find_item(doc, p["target_id"])
        if track != "overlays":
            raise EditError("set_grade: the target must be a clip or an overlay.")
        targets = [item]
    for c in targets:
        old = {k: v for k, v in c.get("color", {}).items() if not (p["reset"] and k in ("lift", "gamma_wheel", "gain", "curves", "isolate", "vibrance"))}
        # "gamma" already names set_color's overall gamma
        c["color"] = {**old, **copy.deepcopy({("gamma_wheel" if k == "gamma" else k): v for k, v in new.items()})}


def set_keyframes(doc, p, ctx):
    track, _, item = D._find_item(doc, p["item_id"])
    if track not in ("overlays", "texts"):
        raise EditError("set_keyframes: animate overlays and titles here; for clips use set_zoom.")
    if track == "overlays" and item["fullscreen"]:
        raise EditError("set_keyframes: a fullscreen cutaway cannot move. Turn fullscreen off first.")
    frames = read_keyframes("set_keyframes", p["keyframes"], {"x": (-1, 2), "y": (-1, 2), "scale": (0.01, 10), "opacity": (0, 1), "rotation": (-3600, 3600)})
    base = {"x": item["x"], "y": item["y"], "scale": 1.0, "opacity": item.get("opacity", 1.0), "rotation": item.get("rotation", 0.0)}
    held = dict(base)
    for k in frames:  # a value left out stays where it was
        held.update({f: k[f] for f in base if f in k})
        k.update(held)
    item["keys"] = frames


def set_overlay_look(doc, p, ctx):
    track, _, item = D._find_item(doc, p["item_id"])
    if track != "overlays":
        raise EditError("set_overlay_look: that is not an overlay.")
    if p["blend"] is not None:
        item["blend"] = p["blend"]
    if p["mask"] is None:
        return
    mask = {k: p[k] for k in ("x", "y", "w", "h", "feather", "invert")} | {"shape": p["mask"]}
    if p["mask"] == "polygon":
        pts = p["points"] or []
        if not 3 <= len(pts) <= 100 or any(not isinstance(q, list) or len(q) != 2 for q in pts):
            raise EditError("set_overlay_look: a polygon needs 3-100 points [[x, y], ...].")
        mask["points"] = [[number("set_overlay_look", v, 0, 1, "point") for v in q] for q in pts]
    item["mask"] = None if p["mask"] == "none" else mask


HANDLERS = {name: globals()[name] for name in SPECS}


# --------------------------------------------------------------------- keeping promises
def _state(doc: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """What is seen and heard under a lock, by track, with clip ids left out because harmless splits change them."""
    a, b = item["start"], item["end"]
    seen: dict[str, Any] = {}
    for track in item["tracks"]:
        rows = []
        if track == "clips":
            for r in D.layout(doc):
                c = r["clip"]
                if a is not None and (r["end"] <= a + 1e-4 or r["start"] >= b - 1e-4):
                    continue
                over = [{k: v for k, v in q.items() if k != "id"} for q in doc.get("adjustments") or [] if q["start"] < r["end"] and q["end"] > r["start"]]  # a layer over it changes how it looks
                look = {k: v for k, v in c.items() if k not in ("id", "origin", "in", "out", "zoom", "blur_regions", "volume_keys", "transition", "fade_in", "fade_out",
                                                                "audio_lead", "audio_lag") and v not in (None, [], {}, 0, 0.0, False)}
                x, y = (r["start"], r["end"]) if a is None else (max(a, r["start"]), min(b, r["end"]))
                inside = a is None or r["start"] >= a - 1e-4
                moving = {k: [{**q, "t": round(q["t"] + r["start"], 2)} if "t" in q else {**q, "start": round(q["start"] + r["start"], 2), "end": q["end"] and round(q["end"] + r["start"], 2)}
                              for q in c.get(k) or []] for k in ("zoom", "blur_regions", "volume_keys")}
                if over:
                    look["over"] = over
                row = [round(x, 2), round(y, 2), round(D._src_at(c, x - r["start"]), 2), look, moving, c.get("transition") if inside else None]
                last = rows[-1] if rows else None
                # A split with nothing removed looks the same, so join it back before comparing.
                if last and last[3:5] == row[3:5] and not row[5] and abs(last[1] - row[0]) < 0.011 and abs(last[2] + (last[1] - last[0]) * c["speed"] * (-1 if c["reverse"] else 1) - row[2]) < 0.06:
                    last[1] = row[1]
                else:
                    rows.append(row)
        else:
            for it in doc[track]:
                end = it["end"] if it.get("end") is not None else it["start"] + it["duration"] if "duration" in it else 1e9
                if a is None or (it["start"] < b - 1e-4 and end > a + 1e-4):
                    rows.append({k: round(v, 3) if isinstance(v, float) else v for k, v in it.items() if not (track == "captions" and k == "id")})
        seen[track] = json.loads(json.dumps(rows))
    return seen


def check_locks(before: dict[str, Any], after: dict[str, Any]) -> None:
    kept = {x["id"] for x in after["locks"]}
    for item in before["locks"]:
        if item["id"] not in kept:
            continue
        old, new = _state(before, item), _state(after, item)
        for track in item["tracks"]:
            if old[track] != new[track]:
                where = f" between {item['start']}s and {item['end']}s" if item["start"] is not None else ""
                shift = D.duration(after) - D.duration(before)
                hint = f" The video became {shift:+.2f}s long compared with before; make up that time before {item['start']}s (or after it), for example with roll_edit or slide_clip." \
                    if item["start"] is not None and abs(shift) > 0.01 else ""
                raise EditError(f"This would change {track}{where}, which is locked ({item['id']}{': ' + item['reason'] if item['reason'] else ''}).{hint}")
