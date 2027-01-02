"""Creative operations: effects, motion presets, overlay geometry, overwriting, stretching and hiding tracks."""

from __future__ import annotations

import copy
import math
import re
from typing import Any

from . import document as D
from . import ops_pro as P
from .document import BOOL, COLOR, LIST, NUM, REQ, STR, EditError
from .effects import EFFECTS

ENTER = ("none", "fade", "slide_left", "slide_right", "slide_up", "slide_down", "pop", "zoom", "spin", "bounce", "spring")
LOOPS = ("none", "pulse", "shake", "wobble", "flash", "drift", "sway", "breath", "spin")
HIDEABLE = ("overlays", "texts", "captions")

SPECS: dict[str, dict[str, Any]] = {
    "add_fx": {"doc": "Add a creative effect to a clip (or all) or an overlay; effects stack in order. start/end are seconds from its start, for a short hit. "
                      "x,y centre it; size and amount 0-1; angle in degrees. Names: " + "; ".join(f"{k}: {v[0]}" for k, v in EFFECTS.items()) + ".",
               "params": {"target_id": (STR, REQ), "name": (STR, REQ, tuple(EFFECTS)), "amount": (NUM, 0.5, 0.01, 1), "start": (NUM, None, 0, 86400), "end": (NUM, None, 0, 86400),
                          "x": (NUM, None, 0, 1), "y": (NUM, None, 0, 1), "size": (NUM, None, 0.05, 2), "angle": (NUM, None, -360, 360), "color": (COLOR, None), "color2": (COLOR, None)}},
    "remove_fx": {"doc": "Remove one effect by name, or every add_fx effect when name is omitted.", "params": {"target_id": (STR, REQ), "name": (STR, None, (*tuple(EFFECTS), "code"))}},
    "add_code_fx": {"doc": "Run your own GLSL over a clip (or all). Use the code_effect tool instead: it tries the code first and shows you the result.",
                    "params": {"target_id": (STR, REQ), "code": (STR, REQ), "amount": (NUM, 0.5, 0, 1), "colors": (LIST, None), "start": (NUM, None, 0, 86400), "end": (NUM, None, 0, 86400)}},
    "copy_range": {"doc": "Copy part of the main track, with all its blurs, colours and effects, and insert the copy `times` times at `at` (the end of the range if omitted). For replays, stutters, loops and rewinds: speed multiplies, reverse turns it round.",
                   "params": {"start": (NUM, REQ, 0, 86400), "end": (NUM, REQ, 0, 86400), "at": (NUM, None, 0, 86400), "times": (NUM, 1, 1, 24), "speed": (NUM, 1, 0.1, 16), "reverse": (BOOL, False), "muted": (BOOL, False)}},
    "swap_media": {"doc": "Show other media in place of media_id, everywhere or only on item_id, keeping place, timing, colours and effects. Both must be the same kind and, unless pictures, equally long. edit_media with replace=true does this for you.",
                   "params": {"media_id": (STR, REQ), "new_media_id": (STR, REQ), "item_id": (STR, None)}},
    "add_adjustment": {"doc": "ADJUSTMENT LAYER: colour and effects over everything in a stretch of the film, across cuts and overlays (titles and captions stay as they are). color takes the settings of set_color, e.g. {preset, exposure, contrast, saturation, temperature, shadows, highlights}; fx is a list of {name, amount, ...} as in add_fx. fade: seconds to come and go. Move or retime it with update_item.",
                       "params": {"start": (NUM, REQ, 0, 86400), "end": (NUM, REQ, 0, 86400), "color": ("object", None), "fx": (LIST, None), "fade": (NUM, 0, 0, 10), "label": (STR, "")}},
    "duplicate": {"doc": "Copy one clip, overlay, title, sound or adjustment layer with everything on it. A clip's copy comes right after it, or at the cut nearest to `start`; anything else is placed at `start`, or right after itself.",
                  "params": {"item_id": (STR, REQ), "start": (NUM, None, 0, 86400)}},
    "copy_look": {"doc": "PASTE ATTRIBUTES: give other clips or overlays the look of from_id. to: a list of ids, or [\"all\"] for every clip. what: any of color, fx, zoom, speed, volume, fit. Hidden regions are never copied or removed.",
                  "params": {"from_id": (STR, REQ), "to": (LIST, REQ), "what": (LIST, None)}},
    "animate_item": {"doc": "Ready-made movement for an overlay or title, written as keyframes you can refine with set_keyframes. enter/leave: how it comes and goes; loop: what it does in between. amount 0-1 is how strong the loop is.",
                     "params": {"item_id": (STR, REQ), "enter": (STR, "none", ENTER), "leave": (STR, "none", ENTER), "loop": (STR, "none", LOOPS), "seconds": (NUM, 0.5, 0.1, 5), "amount": (NUM, 0.5, 0.05, 1)}},
    "set_overlay_shape": {"doc": "Crop an overlay (share cut off each side, 0-0.9) or pin its corners: corners [[x,y]*4] top-left, top-right, bottom-right, bottom-left, 0-1 inside its own box, e.g. to fit a phone or billboard. [] unpins.",
                          "params": {"item_id": (STR, REQ), "crop_left": (NUM, None, 0, 0.9), "crop_top": (NUM, None, 0, 0.9), "crop_right": (NUM, None, 0, 0.9), "crop_bottom": (NUM, None, 0, 0.9), "corners": (LIST, None)}},
    "overwrite": {"doc": "Place footage over the main track at `at`, replacing what was there. Nothing else moves. Uses source in-out.",
                  "params": {"media_id": (STR, REQ), "in": (NUM, REQ, 0, 86400), "out": (NUM, REQ, 0, 86400), "at": (NUM, REQ, 0, 86400), "muted": (BOOL, False)}},
    "rate_stretch": {"doc": "Change a clip's speed so that it lasts exactly `duration` seconds.", "params": {"clip_id": (STR, REQ), "duration": (NUM, REQ, 0.05, 86400)}},
    "close_gaps": {"doc": "Remove the black gaps that non-ripple deletes left on the main track.", "params": {}},
    "push_items": {"doc": "Move everything on one track that starts at or after `start` by delta seconds.",
                   "params": {"track": (STR, REQ, ("overlays", "audio", "texts", "captions", "markers")), "start": (NUM, REQ, 0, 86400), "delta": (NUM, REQ, -86400, 86400)}},
    "show_track": {"doc": "Hide or show a whole track in previews and exports without deleting anything.", "params": {"track": (STR, REQ, HIDEABLE), "visible": (BOOL, REQ)}},
}
MOVES_FOOTAGE = {"copy_look", "duplicate", "rate_stretch", "close_gaps", "copy_range"}


def _holders(doc: dict[str, Any], target: str) -> list[dict[str, Any]]:
    overlay = next((o for o in doc["overlays"] if o["id"] == target), None)
    return [overlay] if overlay else D._targets(doc, target)


def add_fx(doc, p, ctx):
    used = EFFECTS[p["name"]][1]
    extra = [k for k in ("x", "y", "size", "angle", "color", "color2") if p[k] is not None and k not in used]
    if extra:
        raise EditError(f"add_fx: {p['name']} does not use {', '.join(extra)}." + (f" It uses {', '.join(used)}." if used else ""))
    if p["start"] is not None and p["end"] is not None and p["end"] <= p["start"]:
        raise EditError("add_fx: end must be after start.")
    for c in _holders(doc, p["target_id"]):
        stack = c.setdefault("fx", [])
        if len(stack) >= 8:
            raise EditError("add_fx: at most 8 effects each.")
        stack.append({k: v for k, v in p.items() if k != "target_id" and v is not None})


def add_code_fx(doc, p, ctx):
    if len(p["code"]) > 30000 or "effect" not in p["code"]:
        raise EditError("add_code_fx: code must define vec4 effect(vec2 uv), in at most 30000 characters.")
    if p["colors"] and (len(p["colors"]) > 3 or any(not isinstance(q, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", q) for q in p["colors"])):
        raise EditError("add_code_fx: colors are up to three #RRGGBB.")
    if p["start"] is not None and p["end"] is not None and p["end"] <= p["start"]:
        raise EditError("add_code_fx: end must be after start.")
    for c in D._targets(doc, p["target_id"]):
        stack = c.setdefault("fx", [])
        if sum(f["name"] == "code" for f in stack) >= 3:
            raise EditError("add_code_fx: at most 3 pieces of code on one clip.")
        stack.append({"name": "code", **{k: v for k, v in p.items() if k != "target_id" and v is not None}})


def copy_range(doc, p, ctx):
    total, fps = D.duration(doc), float(D.fps_fraction(doc["output"]["fps"]))
    a, b = p["start"], min(p["end"], total)
    if b - a < 1 / fps:
        raise EditError("copy_range: end must be after start, inside the video.")
    times = int(p["times"])
    if (b - a) * times / p["speed"] > 600:
        raise EditError("copy_range: at most 10 minutes of copies.")
    source = {**doc, "clips": copy.deepcopy(doc["clips"])}  # cut in a copy, so the original keeps its clips whole
    i = D._split_at(source, a)
    j = D._split_at(source, b) if b < total - 0.5 / fps else len(source["clips"])
    made = []
    for _ in range(times):
        part = copy.deepcopy(source["clips"][i:j])
        for c in reversed(part) if p["reverse"] else part:
            c["id"] = c["origin"] = D._id("clip")
            c["transition"], c["audio_lead"], c["audio_lag"] = None, 0, 0
            if c["kind"] == "media":
                if p["reverse"]:
                    D._apply_clip_props(c, {"reverse": not c["reverse"]})
                if p["speed"] != 1:
                    speed = c["speed"] * p["speed"]
                    if not 0.1 <= speed <= 16:
                        raise EditError(f"copy_range: that makes a clip run at {speed:.2f}x; possible is 0.1x to 16x.")
                    D._apply_clip_props(c, {"speed": D._r(speed)})
            elif p["speed"] != 1:
                c["out"] = D._r(c["in"] + (c["out"] - c["in"]) / p["speed"])
            if p["muted"]:
                c["muted"] = True
            made.append(c)
    k = D._split_at(doc, min(total, b if p["at"] is None else p["at"]))
    if k < len(doc["clips"]) and k and doc["clips"][k].get("transition"):
        doc["clips"][k]["transition"] = None
    doc["clips"][k:k] = made
    D.layout(doc)
    return {"clip_ids": [c["id"] for c in made]}


def add_adjustment(doc, p, ctx):
    total = D.duration(doc)
    if not p["start"] < p["end"] or p["start"] >= total:
        raise EditError("add_adjustment: end must be after start, and it must begin inside the video.")
    if not p["color"] and not p["fx"]:
        raise EditError("add_adjustment: give color, fx or both.")
    if len(doc["adjustments"]) >= 60:
        raise EditError("add_adjustment: at most 60 layers.")
    # Checked by the same rules as on a clip, on a stand-in that is thrown away.
    stand = {**D.new_document(), "media": doc["media"]}
    D._HANDLERS["add_solid"](stand, D.check_params({"op": "add_solid", "duration": 10})[1], ctx)
    probe = stand["clips"][0]
    if p["color"]:
        D._HANDLERS["set_color"](stand, D.check_params({**p["color"], "op": "set_color", "clip_id": probe["id"]})[1], ctx)
    for f in p["fx"] or []:
        if not isinstance(f, dict):
            raise EditError("add_adjustment: each fx is an object such as {\"name\": \"glow\", \"amount\": 0.4}.")
        if {"start", "end"} & f.keys():
            raise EditError("add_adjustment: effects last as long as the layer. Add another layer for other times.")
        add_fx(stand, D.check_params({**f, "op": "add_fx", "target_id": probe["id"]})[1], ctx)
    item = {"id": D._id("adj"), "start": p["start"], "end": min(p["end"], total), "fade": p["fade"], "label": p["label"][:80], "color": probe.get("color") or {}, "fx": probe.get("fx") or []}
    doc["adjustments"].append(item)
    return {"item_id": item["id"]}


def duplicate(doc, p, ctx):
    total = D.duration(doc)
    for k, c in enumerate(doc["clips"]):
        if c["id"] == p["item_id"]:
            new = {**copy.deepcopy(c), "id": D._id("clip"), "transition": None}
            new["origin"] = new["id"]  # its own footage, so what lies over the first does not jump between the two
            rows = D.layout(doc)
            at = k + 1 if p["start"] is None else min(range(len(rows) + 1), key=lambda j: abs((rows[j]["start"] if j < len(rows) else total) - p["start"]))
            doc["clips"].insert(at, new)
            D.layout(doc)
            return {"clip_id": new["id"]}
    for track, short in (("overlays", "ov"), ("texts", "txt"), ("audio", "aud"), ("adjustments", "adj")):
        item = next((i for i in doc[track] if i["id"] == p["item_id"]), None)
        if item is None:
            continue
        new = {**copy.deepcopy(item), "id": D._id(short)}
        end = item["start"] + item["duration"] if track == "overlays" else item.get("end") or min(total, item["start"] + doc["media"][item["media_id"]]["duration"] - (item.get("in") or 0))
        new["start"] = p["start"] if p["start"] is not None else end
        if new["start"] >= total:
            raise EditError("duplicate: the copy would begin after the end of the video. Give a start inside it.")
        if item.get("end") is not None:
            new["end"] = D._r(new["start"] + item["end"] - item["start"])
        doc[track].append(new)
        return {"item_id": new["id"]}
    raise EditError(f"duplicate: no clip or item '{p['item_id']}'.")


LOOK_PARTS = {"color": ("color",), "fx": ("fx",), "zoom": ("zoom",), "speed": ("speed",), "volume": ("volume_db", "muted", "shape"), "fit": ("fit", "focus_x", "focus_y")}


def copy_look(doc, p, ctx):
    what = p["what"] or ["color", "fx"]
    if bad := [w for w in what if w not in LOOK_PARTS]:
        raise EditError(f"copy_look: unknown {bad}. Possible: {', '.join(LOOK_PARTS)}.")
    source, = _holders(doc, p["from_id"]) if p["from_id"] != "all" else (None,)
    if source is None:
        raise EditError("copy_look: from_id must be one clip or overlay.")
    source, done = copy.deepcopy(source), []
    targets = [c for t in p["to"] for c in _holders(doc, str(t))]
    for c in targets:
        if c["id"] == source["id"] or c.get("kind") == "solid":
            continue
        length = (c["out"] - c["in"]) / c["speed"] if "out" in c else c["duration"]
        for part in what:
            if part == "speed":
                if c.get("kind") == source.get("kind") == "media" and source["speed"] != c["speed"]:
                    D._apply_clip_props(c, {"speed": source["speed"]})
                continue
            for k in LOOK_PARTS[part]:
                if k not in source and k not in c or (k in ("zoom", "fit", "focus_x", "focus_y") and k not in c):
                    continue
                value = copy.deepcopy(source.get(k))
                if k == "fx":  # a hit later than this clip lasts would never be seen
                    value = [f for f in value or [] if (f.get("start") or 0) < length]
                if k == "zoom":
                    value = [q for q in value or [] if q["t"] <= length]
                    value = value if len(value) > 1 or any(q["scale"] != 1 for q in value) else []
                if value is None:
                    c.pop(k, None)
                else:
                    c[k] = value
        done.append(c["id"])
    return {"changed": done}


def swap_media(doc, p, ctx):
    old, new = D._media(doc, p["media_id"]), D._media(doc, p["new_media_id"])
    if old["kind"] != new["kind"]:
        raise EditError(f"swap_media: {p['media_id']} is {old['kind']} but {p['new_media_id']} is {new['kind']}.")
    if old["kind"] in ("video", "audio") and abs(old["duration"] - new["duration"]) > 0.1:
        raise EditError(f"swap_media: they last {old['duration']}s and {new['duration']}s, so the cuts would fall elsewhere. Add the new one as its own clip or item.")
    if any(x["media_id"] == p["media_id"] for x in doc["protected"]):
        raise EditError("swap_media: a human protected this footage.")
    items = [i for i in [*doc["clips"], *doc["overlays"], *doc["audio"]] if i.get("media_id") == p["media_id"] and p["item_id"] in (None, i["id"])]
    if not items:
        raise EditError("swap_media: it is not on the timeline there.")
    if old["kind"] != "audio" and abs(old["width"] / old["height"] - new["width"] / new["height"]) > 0.01 and any(i.get("blur_regions") or i.get("track") for i in items):
        raise EditError("swap_media: something on this clip is hidden or followed by position, and the new shape would uncover it.")
    for i in items:
        i["media_id"] = p["new_media_id"]
    return {"changed": [i["id"] for i in items]}


def remove_fx(doc, p, ctx):
    for c in _holders(doc, p["target_id"]):
        c["fx"] = [f for f in c.get("fx", []) if p["name"] and f["name"] != p["name"]]


def animate_item(doc, p, ctx):
    track, _, it = D._find_item(doc, p["item_id"])
    if track not in ("overlays", "texts"):
        raise EditError("animate_item: animate overlays and titles; for clips use set_zoom or add_fx shake.")
    if track == "overlays" and it["fullscreen"]:
        raise EditError("animate_item: a fullscreen cutaway cannot move. Turn fullscreen off first.")
    length = it["end"] - it["start"] if track == "texts" else it["duration"]
    edge = min(p["seconds"], length * 0.45)
    full = it.get("opacity", 1.0)
    base = {"x": it["x"], "y": it["y"], "scale": 1.0, "opacity": full, "rotation": it.get("rotation", 0.0)}
    far = {"fade": {"opacity": 0}, "slide_left": {"x": 1.4}, "slide_right": {"x": -0.4}, "slide_up": {"y": 1.4}, "slide_down": {"y": -0.4}, "pop": {"scale": 0.01, "opacity": 0},
           "zoom": {"scale": 3, "opacity": 0}, "spin": {"scale": 0.05, "rotation": base["rotation"] - 360, "opacity": 0}, "bounce": {"y": -0.3}, "spring": {"scale": 0.01}}
    ease = {"fade": "ease_in_out", "pop": "overshoot", "bounce": "bounce", "spring": "spring"}
    exits = {"slide_left": {"x": -0.4}, "slide_right": {"x": 1.4}, "slide_up": {"y": -0.4}, "slide_down": {"y": 1.4}, "bounce": {"y": 1.4}}  # leaving keeps going the same way
    keys = []
    if p["enter"] != "none":
        keys.append({"t": 0.0, **base, **far[p["enter"]], "ease": ease.get(p["enter"], "expo_out")})
    a = edge if p["enter"] != "none" else 0.0
    b = length - edge if p["leave"] != "none" else length
    keys.append({"t": a, **base, "ease": "linear"})
    if p["loop"] != "none":
        k, period = p["amount"], {"pulse": 0.8, "shake": 0.16, "wobble": 0.7, "flash": 0.4, "drift": 6.0, "sway": 3.0, "breath": 3.5, "spin": 4.0}[p["loop"]]
        steps = 4 if p["loop"] in ("shake", "flash") else 8
        count = min(200, round((b - a) / period * steps))
        for i in range(1, count):
            t = (b - a) * i / count
            s = math.sin(2 * math.pi * t / period)
            soft = min(1.0, t / 0.3, (b - a - t) / 0.3)  # starts and ends at rest
            move = {"pulse": {"scale": 1 + 0.2 * k * abs(s)}, "shake": {"x": base["x"] + 0.03 * k * s * soft, "y": base["y"] + 0.03 * k * math.sin(t * 97) * soft},
                    "wobble": {"rotation": base["rotation"] + 14 * k * s * soft}, "flash": {"opacity": full * (1 - k * (i % 2))},
                    "drift": {"x": base["x"] + 0.05 * k * s * soft, "y": base["y"] + 0.03 * k * math.sin(2 * math.pi * t / period / 1.7) * soft}, "sway": {"rotation": base["rotation"] + 7 * k * s * soft, "x": base["x"] + 0.015 * k * s * soft},
                    "breath": {"scale": 1 + 0.07 * k * s * soft}, "spin": {"rotation": base["rotation"] + 360 * t / period}}[p["loop"]]
            keys.append({"t": a + t, **base, **move, "ease": "linear"})
        end = {"rotation": base["rotation"] + 360 * (b - a) / period} if p["loop"] == "spin" else {}
        keys.append({"t": b, **base, **end, "ease": "ease_in"})
    elif b > a:
        keys.append({"t": b, **base, "ease": "ease_in"})
    if p["leave"] != "none":
        last = keys[-1]
        gone = {**last, **(exits.get(p["leave"]) or far[p["leave"]])}
        if p["leave"] == "spin":
            gone["rotation"] = last["rotation"] + 360
        keys.append({**gone, "t": length, "ease": "linear"})
    it["keys"] = [] if len(keys) < 2 or p["enter"] == p["leave"] == p["loop"] == "none" else [{k: (D._r(v) if isinstance(v, float) else v) for k, v in key.items()} for key in keys]


def set_overlay_shape(doc, p, ctx):
    track, _, it = D._find_item(doc, p["item_id"])
    if track != "overlays":
        raise EditError("set_overlay_shape: that is not an overlay.")
    crop = dict(it.get("crop") or {"left": 0, "top": 0, "right": 0, "bottom": 0})
    crop.update({k[5:]: v for k, v in p.items() if k.startswith("crop_") and v is not None})
    if crop["left"] + crop["right"] > 0.95 or crop["top"] + crop["bottom"] > 0.95:
        raise EditError("set_overlay_shape: that crop leaves nothing.")
    it["crop"] = crop if any(crop.values()) else None
    if p["corners"] is not None:
        pts = p["corners"]
        if pts and (len(pts) != 4 or any(not isinstance(q, list) or len(q) != 2 for q in pts)):
            raise EditError("set_overlay_shape: corners are four [x, y] points, or [] to unpin.")
        pts = [[P.number("set_overlay_shape", v, 0, 1, "corner") for v in q] for q in pts]
        turns = [(b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) for a, b, c in ((pts[i], pts[(i + 1) % 4], pts[(i + 2) % 4]) for i in range(4 if pts else 0))]
        if pts and not (min(turns) > 1e-4):
            raise EditError("set_overlay_shape: the corners must go round clockwise and not cross: top-left, top-right, bottom-right, bottom-left.")
        it["corners"] = pts or None


def overwrite(doc, p, ctx):
    fps = float(D.fps_fraction(doc["output"]["fps"]))
    length, total, at = round((p["out"] - p["in"]) * fps) / fps, D.duration(doc), round(p["at"] * fps) / fps
    if at > total:
        raise EditError("overwrite: `at` is past the end. Use add_clip.")
    if length <= 0:
        raise EditError("overwrite: 'out' must be after 'in'.")
    before = total
    if at < total - 1e-6:
        D._op_remove_range(doc, {"start": at, "end": min(total, at + length), "ripple": True}, ctx)
    index = sum(1 for r in D.layout(doc) if r["start"] < at - 0.5 / fps)
    fields = {k: v[1] for k, v in D.OPS["add_clip"]["params"].items()}
    D._HANDLERS["add_clip"](doc, {**fields, "media_id": p["media_id"], "in": p["in"], "out": p["in"] + length, "index": index, "muted": p["muted"]}, ctx)
    if at + length <= before and abs(D.duration(doc) - before) > 0.5 / fps:
        raise EditError("overwrite: a transition is in the way. Remove it there first (set_transition duration 0).")


def rate_stretch(doc, p, ctx):
    _, c = D._get_clip(doc, p["clip_id"])
    if c["kind"] != "media":
        raise EditError("rate_stretch: only footage has a speed.")
    speed = (c["out"] - c["in"]) / p["duration"]
    if not 0.1 <= speed <= 16:
        raise EditError(f"rate_stretch: that needs speed {speed:.2f}x; possible is 0.1x to 16x.")
    D._apply_clip_props(c, {"speed": D._r(speed)})


def close_gaps(doc, p, ctx):
    bg = doc["output"]["background"].lower()
    keep = [c for c in doc["clips"] if not (c["kind"] == "solid" and c["fill"].lower() == bg)]
    if len(keep) == len(doc["clips"]):
        raise EditError("close_gaps: there are no gaps.")
    doc["clips"][:] = keep


def push_items(doc, p, ctx):
    hit = [i for i in doc[p["track"]] if i["start"] >= p["start"] - 1e-6]
    if not hit:
        raise EditError("push_items: nothing on that track starts there or later.")
    if min(i["start"] for i in hit) + p["delta"] < 0:
        raise EditError("push_items: that would move something before the start.")
    for i in hit:
        i["start"] = D._r(i["start"] + p["delta"])
        if i.get("end") is not None:
            i["end"] = D._r(i["end"] + p["delta"])
        for w in i.get("words") or []:
            w["start"], w["end"] = D._r(w["start"] + p["delta"]), D._r(w["end"] + p["delta"])


def show_track(doc, p, ctx):
    hidden = set(doc.get("hidden", [])) - {p["track"]}
    doc["hidden"] = sorted(hidden | (set() if p["visible"] else {p["track"]}))


HANDLERS = {name: globals()[name] for name in SPECS}
