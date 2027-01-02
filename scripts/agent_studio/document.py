"""Edit document: the multi-track timeline an AI editor works on. Pure data, no I/O.

Tracks
- clips:    magnetic main sequence. Clips play back to back; a transition overlaps two clips.
- overlays: B-roll, picture-in-picture, logos, green-screen; placed at absolute times.
- audio:    music, sound effects, voice-over; placed at absolute times.
- texts:    titles and callouts.   - captions: speech subtitles.

Every time is in seconds. Clip lengths snap to whole output frames, so the picture and
sound of long edits cannot drift apart. When the main sequence changes, items on the other
tracks follow the footage they were placed on (music with role "bgm" stays put).
"""

from __future__ import annotations

import copy
import re
import uuid
from fractions import Fraction
from typing import Any, Callable

TRANSITIONS = (
    "fade", "dissolve", "fadeblack", "fadewhite", "wipeleft", "wiperight", "wipeup", "wipedown",
    "slideleft", "slideright", "slideup", "slidedown", "smoothleft", "smoothright", "circleopen",
    "circleclose", "radial", "zoomin", "pixelize", "hblur",
    "smoothup", "smoothdown", "circlecrop", "rectcrop", "distance", "vertopen", "vertclose", "horzopen", "horzclose", "diagtl", "diagtr", "diagbl", "diagbr",
    "hlslice", "hrslice", "vuslice", "vdslice", "fadegrays", "squeezeh", "squeezev", "hlwind", "hrwind", "vuwind", "vdwind",
    "coverleft", "coverright", "coverup", "coverdown", "revealleft", "revealright", "revealup", "revealdown",
    "glitch", "light_leak", "chromatic", "whip", "sparkle", "flash",
)
EASES = ("linear", "ease_in", "ease_out", "ease_in_out", "expo_out", "overshoot", "spring", "bounce", "hold")
ANIMATIONS = ("none", "fade", "pop", "slide_up", "slide_left", "typewriter",
              "word_fade", "word_pop", "letter_fade", "letter_pop", "line_fade", "blur_in")
TEXT_PRESETS: dict[str, dict[str, Any]] = {
    "title": {"font": "Segoe UI Black", "size": 0.09, "x": 0.5, "y": 0.45, "animation": "pop"},
    "lower_third": {"font": "Segoe UI Semibold", "size": 0.045, "x": 0.06, "y": 0.84, "align": "left", "box": True, "animation": "slide_left"},
    "callout": {"font": "Segoe UI Semibold", "size": 0.05, "x": 0.5, "y": 0.2, "box": True, "animation": "pop"},
    "quote": {"font": "Georgia", "size": 0.055, "x": 0.5, "y": 0.5, "animation": "fade"},
    "plain": {"font": "Segoe UI", "size": 0.05, "x": 0.5, "y": 0.5, "animation": "none"},
}
DEFAULT_CAPTION_STYLE = {
    "font": "Segoe UI Black", "size": 0.055, "color": "#FFFFFF", "highlight": "#FFD84D", "stroke": "#000000",
    "stroke_width": 0.005, "x": 0.5, "y": 0.82, "uppercase": False, "animation": "pop", "box": False,
}
CAPTION_PRESETS: dict[str, dict[str, Any]] = {
    "classic": {},
    "impact": {"font": "Impact", "size": 0.07, "uppercase": True, "stroke_width": 0.008, "highlight": "#FFE600"},
    "karaoke": {"font": "Segoe UI Black", "size": 0.06, "highlight": "#35E07E", "stroke_width": 0.006, "animation": "none"},
    "boxed": {"font": "Segoe UI Semibold", "size": 0.045, "box": True, "animation": "fade", "highlight": "#FFD84D"},
    "minimal": {"font": "Segoe UI", "size": 0.04, "highlight": "#FFFFFF", "stroke_width": 0.002, "animation": "fade"},
    "neon": {"font": "Segoe UI Black", "size": 0.06, "color": "#E8FBFF", "highlight": "#FF4FD8", "stroke": "#14106B", "stroke_width": 0.006},
    "elegant": {"font": "Georgia", "size": 0.048, "color": "#FFF8EA", "highlight": "#E9C46A", "stroke_width": 0.002, "animation": "fade"},
    "tamil": {"font": "Nirmala UI Bold", "size": 0.058, "highlight": "#FFE600", "stroke_width": 0.007},
    "tamil_boxed": {"font": "Nirmala UI Bold", "size": 0.05, "box": True, "highlight": "#FFB020", "animation": "fade"},
    "typewriter": {"font": "Consolas", "size": 0.045, "box": True, "highlight": "#7CFFB2", "animation": "none"},
}
COLOR_PRESETS: dict[str, dict[str, float]] = {
    "none": {},
    "natural": {"contrast": 1.04, "saturation": 1.06},
    "warm": {"temperature": 5600, "contrast": 1.05, "saturation": 1.08},
    "cool": {"temperature": 7600, "contrast": 1.05},
    "cinematic": {"contrast": 1.1, "saturation": 0.92, "shadows": -0.06, "highlights": -0.05, "temperature": 6000},
    "vivid": {"contrast": 1.08, "saturation": 1.25},
    "moody": {"brightness": -0.03, "contrast": 1.12, "saturation": 0.8, "shadows": -0.05},
}


class EditError(ValueError):
    """An edit that cannot be applied. The message tells the caller how to fix it."""


# --------------------------------------------------------------------- operation specs
# Parameter spec: (type, default, min, max) or (type, default, choices).
REQ = object()
NUM, INT, STR, BOOL, LIST, COLOR = "number", "integer", "string", "boolean", "array", "color"

_TEXT_STYLE = {
    "font": (STR, None), "size": (NUM, None, 0.01, 0.5), "color": (COLOR, None), "stroke": (COLOR, None),
    "stroke_width": (NUM, None, 0, 0.05), "box": (BOOL, None), "box_color": (COLOR, None),
    "x": (NUM, None, 0, 1), "y": (NUM, None, 0, 1), "align": (STR, None, ("left", "center", "right")),
    "animation": (STR, None, ANIMATIONS),
}
_CLIP_PROPS = {
    "speed": (NUM, None, 0.1, 16), "reverse": (BOOL, None), "volume_db": (NUM, None, -60, 24), "muted": (BOOL, None),
    "fit": (STR, None, ("cover", "contain", "blur")), "focus_x": (NUM, None, 0, 1), "focus_y": (NUM, None, 0, 1),
    "stabilize": (BOOL, None), "clean_voice": (BOOL, None), "smooth_slowmo": (BOOL, None),
    "fade_in": (NUM, None, 0, 10), "fade_out": (NUM, None, 0, 10),
}
_OVERLAY_PROPS = {
    "x": (NUM, None, -1, 2), "y": (NUM, None, -1, 2), "width": (NUM, None, 0.01, 2), "opacity": (NUM, None, 0, 1),
    "rotation": (NUM, None, -360, 360), "fade_in": (NUM, None, 0, 10), "fade_out": (NUM, None, 0, 10),
    "chroma_key": (COLOR, None), "chroma_similarity": (NUM, None, 0.01, 1), "fullscreen": (BOOL, None),
    "muted": (BOOL, None), "volume_db": (NUM, None, -60, 24), "layer": (INT, None, 0, 100),
}
_AUDIO_PROPS = {
    "volume_db": (NUM, None, -60, 24), "fade_in": (NUM, None, 0, 30), "fade_out": (NUM, None, 0, 30),
    "loop": (BOOL, None), "duck": (BOOL, None), "end": (NUM, None, 0, 86400),
}

OPS: dict[str, dict[str, Any]] = {
    # main sequence
    "add_clip": {"doc": "Add footage or an image to the main sequence (end by default). Images need `duration`.",
                 "params": {"media_id": (STR, REQ), "in": (NUM, None, 0, 86400), "out": (NUM, None, 0, 86400),
                            "duration": (NUM, None, 0.04, 3600), "index": (INT, None, 0, 100000), **_CLIP_PROPS}},
    "add_solid": {"doc": "Add a plain colour card, e.g. behind a title.",
                  "params": {"color": (COLOR, "#000000"), "duration": (NUM, REQ, 0.04, 3600), "index": (INT, None, 0, 100000)}},
    "add_freeze_frame": {"doc": "Hold one source frame (`at`, source seconds) as a still clip.",
                         "params": {"media_id": (STR, REQ), "at": (NUM, REQ, 0, 86400), "duration": (NUM, REQ, 0.04, 600), "index": (INT, None, 0, 100000)}},
    "split_clip": {"doc": "Split the main clip under timeline time `at`.", "params": {"at": (NUM, REQ, 0, 86400)}},
    "trim_clip": {"doc": "Set a clip's source in/out points.",
                  "params": {"clip_id": (STR, REQ), "in": (NUM, None, 0, 86400), "out": (NUM, None, 0, 86400)}},
    "delete_clip": {"doc": "Delete a clip. ripple=false leaves black of equal length.",
                    "params": {"clip_id": (STR, REQ), "ripple": (BOOL, True)}},
    "move_clip": {"doc": "Move a clip to a new position in the sequence.",
                  "params": {"clip_id": (STR, REQ), "index": (INT, REQ, 0, 100000)}},
    "remove_range": {"doc": "Cut timeline range [start,end) out of the main sequence.",
                     "params": {"start": (NUM, REQ, 0, 86400), "end": (NUM, REQ, 0, 86400), "ripple": (BOOL, True)}},
    "remove_source_ranges": {"doc": "Cut several SOURCE-time ranges [[start,end],...] of one media item at once: bad takes, fillers, chosen pauses.",
                             "params": {"media_id": (STR, REQ), "ranges": (LIST, REQ)}},
    "set_clip": {"doc": "Change clip properties. clip_id may be \"all\". focus_x/focus_y pick what stays in frame when cropping.",
                 "params": {"clip_id": (STR, REQ), **_CLIP_PROPS}},
    "set_transition": {"doc": "Transition INTO this clip from the previous one. duration 0 makes a hard cut.",
                       "params": {"clip_id": (STR, REQ), "type": (STR, "fade", TRANSITIONS), "duration": (NUM, 0.5, 0, 5)}},
    "set_zoom": {"doc": "Animate the camera. keyframes: [{t, scale(1-8), x, y, ease}], ease linear|ease_in|ease_out|ease_in_out|expo_out|overshoot|spring|bounce|hold, or a curve [x1,y1,x2,y2]; t is seconds from clip start, x/y the centre (0-1). [] clears.",
                 "params": {"clip_id": (STR, REQ), "keyframes": (LIST, REQ)}},
    "punch_in": {"doc": "Quick emphasis zoom over a timeline range. style \"cut\" jumps, \"push\" glides.",
                 "params": {"start": (NUM, REQ, 0, 86400), "end": (NUM, REQ, 0, 86400), "scale": (NUM, 1.15, 1, 4),
                            "x": (NUM, 0.5, 0, 1), "y": (NUM, 0.4, 0, 1), "style": (STR, "cut", ("cut", "push"))}},
    "set_color": {"doc": "Colour grade. clip_id may be \"all\". Starts from `preset`, then applies the explicit values. lut_media_id is an imported .cube file.",
                  "params": {"clip_id": (STR, REQ), "preset": (STR, "none", tuple(COLOR_PRESETS)), "exposure": (NUM, None, -3, 3),
                             "brightness": (NUM, None, -0.5, 0.5), "contrast": (NUM, None, 0.3, 2.5), "saturation": (NUM, None, 0, 3),
                             "gamma": (NUM, None, 0.3, 3), "temperature": (NUM, None, 2000, 15000), "shadows": (NUM, None, -0.3, 0.3),
                             "highlights": (NUM, None, -0.3, 0.3), "lut_media_id": (STR, None)}},
    "set_effects": {"doc": "Visual effects on a clip; omitted ones are cleared.",
                    "params": {"clip_id": (STR, REQ), "blur": (NUM, 0, 0, 50), "grain": (NUM, 0, 0, 50), "vignette": (BOOL, False),
                               "grayscale": (BOOL, False), "flip_h": (BOOL, False), "sharpen": (NUM, 0, 0, 2), "rgb_split": (INT, 0, 0, 40)}},
    "blur_region": {"doc": "Hide a face, plate or screen: blur box x,y,w,h (0-1, top-left origin) on a clip's SOURCE picture, so it stays put when the shape or zoom changes; start/end are seconds from clip start. style erase paints a small logo or mark away from its surroundings. path [{t, x, y}] moves the box: its CENTRE at SOURCE seconds (track_object writes it for you).",
                    "params": {"clip_id": (STR, REQ), "x": (NUM, REQ, 0, 1), "y": (NUM, REQ, 0, 1), "w": (NUM, REQ, 0.01, 1), "h": (NUM, REQ, 0.01, 1),
                               "start": (NUM, 0, 0, 86400), "end": (NUM, None, 0, 86400), "style": (STR, "blur", ("blur", "pixelate", "solid", "erase")), "path": (LIST, None)}},
    "set_focus_track": {"doc": "Keep a moving subject in frame when cropping. points: [{t, x, y}], t in SOURCE seconds, x/y the subject's centre in the source picture (0-1). [] clears.",
                        "params": {"clip_id": (STR, REQ), "points": (LIST, REQ)}},
    "replace_clip_audio": {"doc": "Use sound from a separate recording for a clip; it stays in sync through later cuts. offset: sound_time = clip_source_time + offset (sync_sound finds it). Omit media_id to go back.",
                           "params": {"clip_id": (STR, REQ), "media_id": (STR, None), "offset": (NUM, 0, -86400, 86400)}},
    # other tracks
    "add_overlay": {"doc": "Put B-roll, PiP, a logo or a meme over the main video. x,y = centre, width = share of frame width. fullscreen=true makes a cutaway. Muted by default.",
                    "params": {"media_id": (STR, REQ), "start": (NUM, REQ, 0, 86400), "duration": (NUM, None, 0.04, 3600),
                               "in": (NUM, 0, 0, 86400), "speed": (NUM, 1, 0.1, 16), **_OVERLAY_PROPS}},
    "add_audio": {"doc": "Add sound. role bgm ducks under speech by default and loops to fill; sfx and voiceover do not.",
                  "params": {"media_id": (STR, REQ), "role": (STR, REQ, ("bgm", "sfx", "voiceover")), "start": (NUM, 0, 0, 86400),
                             "in": (NUM, 0, 0, 86400), **_AUDIO_PROPS}},
    "add_text": {"doc": "Add a title or callout. size is a share of frame height; x,y is the anchor point (0-1).",
                 "params": {"text": (STR, REQ), "start": (NUM, REQ, 0, 86400), "end": (NUM, REQ, 0, 86400),
                            "preset": (STR, "title", tuple(TEXT_PRESETS)), **_TEXT_STYLE}},
    "update_item": {"doc": "Change any overlay, audio or text item; pass only the fields to change.",
                    "params": {"item_id": (STR, REQ), "start": (NUM, None, 0, 86400), "in": (NUM, None, 0, 86400), "text": (STR, None),
                               "duration": (NUM, None, 0.04, 3600), **_TEXT_STYLE, **_OVERLAY_PROPS, **_AUDIO_PROPS}},
    "delete_item": {"doc": "Delete an overlay, audio, text or caption item.", "params": {"item_id": (STR, REQ)}},
    # captions
    "generate_captions": {"doc": "Build captions for the CURRENT cut from media transcripts. Run again after re-cutting. Replaces existing captions.",
                          "params": {"words_per_card": (INT, 4, 1, 12)}},
    "set_captions": {"doc": "Replace captions with your own (e.g. translated): [{start,end,text}] in timeline seconds.",
                     "params": {"items": (LIST, REQ)}},
    "set_caption_style": {"doc": "Style all captions. The spoken word is drawn in `highlight`. preset replaces the whole look first.",
                          "params": {"preset": (STR, None, tuple(CAPTION_PRESETS)), **{k: v for k, v in _TEXT_STYLE.items() if k not in ("align", "box_color")},
                                     "highlight": (COLOR, None), "uppercase": (BOOL, None)}},
    # project
    "set_output": {"doc": "Output frame. Common: 1920x1080, 1080x1920, 1080x1080.",
                   "params": {"width": (INT, None, 128, 4096), "height": (INT, None, 128, 4096), "fps": (NUM, None, 10, 60), "background": (COLOR, None)}},
    "set_master": {"doc": "Final mix: loudness target (-14 for YouTube/Shorts) and how far music drops under speech.",
                   "params": {"target_lufs": (NUM, None, -30, -8), "duck_db": (NUM, None, 0, 30)}},
    "protect_range": {"doc": "Lock a SOURCE range so no edit can cut it.",
                      "params": {"media_id": (STR, REQ), "start": (NUM, REQ, 0, 86400), "end": (NUM, REQ, 0, 86400), "reason": (STR, "")}},
    "unprotect_range": {"doc": "Remove a lock (needs the admin scope, so normally a human).", "admin": True, "params": {"protection_id": (STR, REQ)}},
}

_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def check_params(op: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Validate one operation against OPS and return (name, params with defaults)."""
    if not isinstance(op, dict) or op.get("op") not in OPS:
        raise EditError(f"Unknown op {op.get('op') if isinstance(op, dict) else op!r}. Valid ops: {', '.join(OPS)}.")
    name = op["op"]
    spec = OPS[name]["params"]
    unknown = set(op) - set(spec) - {"op"}
    if unknown:
        raise EditError(f"{name}: unknown parameter(s) {sorted(unknown)}. Valid: {sorted(spec)}.")
    out: dict[str, Any] = {}
    for key, rule in spec.items():
        kind, default = rule[0], rule[1]
        val = op.get(key)
        if val is None:
            if default is REQ:
                raise EditError(f"{name}: '{key}' is required.")
            out[key] = default
            continue
        if kind in (NUM, INT):
            if isinstance(val, bool) or not isinstance(val, (int, float)) or val != val or val in (float("inf"), float("-inf")):
                raise EditError(f"{name}: '{key}' must be a number.")
            if kind == INT:
                if int(val) != val:
                    raise EditError(f"{name}: '{key}' must be a whole number.")
                val = int(val)
            if len(rule) == 4 and not rule[2] <= val <= rule[3]:
                raise EditError(f"{name}: '{key}' must be between {rule[2]} and {rule[3]} (got {val}).")
        elif kind == "object" and not isinstance(val, dict):
            raise EditError(f"{name}: '{key}' must be an object.")
        elif kind == BOOL and not isinstance(val, bool):
            raise EditError(f"{name}: '{key}' must be true or false.")
        elif kind == LIST and not isinstance(val, list):
            raise EditError(f"{name}: '{key}' must be a list.")
        elif kind == COLOR and not (isinstance(val, str) and _COLOR_RE.match(val)):
            raise EditError(f"{name}: '{key}' must be a #RRGGBB colour.")
        elif kind == STR:
            if not isinstance(val, str) or len(val) > 2000:
                raise EditError(f"{name}: '{key}' must be text of at most 2000 characters.")
            if len(rule) == 3 and val not in rule[2]:
                raise EditError(f"{name}: '{key}' must be one of {list(rule[2])}.")
            if key == "font" and not re.fullmatch(r"[\w \-]{1,60}", val):
                raise EditError(f"{name}: 'font' must be a plain font family name.")
        out[key] = val
    return name, out


def ops_json_schema() -> list[dict[str, Any]]:
    """One JSON Schema object per operation (for OpenAPI and describe_operations)."""
    schemas = []
    for name, spec in OPS.items():
        props: dict[str, Any] = {"op": {"const": name}}
        required = ["op"]
        for key, rule in spec["params"].items():
            p: dict[str, Any] = {"type": STR if rule[0] == COLOR else rule[0]}
            if rule[0] == COLOR:
                p["pattern"] = "^#[0-9a-fA-F]{6}$"
            if rule[0] == LIST:
                p["items"] = {}
            if len(rule) == 4:
                p["minimum"], p["maximum"] = rule[2], rule[3]
            if len(rule) == 3:
                p["enum"] = list(rule[2])
            if rule[1] is REQ:
                required.append(key)
            elif rule[1] is not None:
                p["default"] = rule[1]
            props[key] = p
        schemas.append({"type": "object", "title": name, "description": spec["doc"], "properties": props,
                        "required": required, "additionalProperties": False})
    return schemas


# --------------------------------------------------------------------- document + layout
def new_document(width: int = 1920, height: int = 1080, fps: float = 30) -> dict[str, Any]:
    return {
        "schema": 1,
        "output": {"width": width, "height": height, "fps": fps, "background": "#000000"},
        "master": {"target_lufs": -14.0, "duck_db": 12.0},
        "media": {}, "clips": [], "overlays": [], "audio": [], "texts": [], "captions": [],
        "caption_style": dict(DEFAULT_CAPTION_STYLE), "protected": [], "markers": [], "locks": [], "adjustments": [],
    }


def upgrade(doc: dict[str, Any]) -> dict[str, Any]:
    """Give edits saved by earlier versions the parts added since."""
    doc.setdefault("markers", [])
    doc.setdefault("locks", [])
    doc.setdefault("adjustments", [])
    return doc


def fps_fraction(fps: float) -> Fraction:
    for nominal in (24, 30, 60):
        if abs(fps - nominal * 1000 / 1001) < 0.005:
            return Fraction(nominal * 1000, 1001)
    return Fraction(fps).limit_denominator(1000)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _r(x: float) -> float:
    return round(float(x), 6)


def clip_frames(clip: dict[str, Any], fps: Fraction) -> int:
    return max(1, round(Fraction((clip["out"] - clip["in"]) / clip["speed"]).limit_denominator(10**7) * fps))


def layout(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Where each main clip lands: start/end seconds, exact frames and transition overlap."""
    fps = fps_fraction(doc["output"]["fps"])
    rows, cursor = [], 0
    for i, c in enumerate(doc["clips"]):
        n = clip_frames(c, fps)
        overlap = 0
        tr = c.get("transition")
        if i and tr:
            overlap = min(round(Fraction(tr["duration"]).limit_denominator(10**6) * fps), n // 2, rows[-1]["frames"] // 2)
        start = cursor - overlap
        rows.append({"clip": c, "start_frame": start, "frames": n, "overlap": overlap,
                     "start": _r(start / fps), "end": _r((start + n) / fps)})
        cursor = start + n
    return rows


def duration(doc: dict[str, Any]) -> float:
    rows = layout(doc)
    return rows[-1]["end"] if rows else 0.0


def _src_at(clip: dict[str, Any], local: float) -> float:
    return clip["out"] - local * clip["speed"] if clip.get("reverse") else clip["in"] + local * clip["speed"]


def _local_at(clip: dict[str, Any], src: float) -> float:
    return (clip["out"] - src if clip.get("reverse") else src - clip["in"]) / clip["speed"]


def _get_clip(doc: dict[str, Any], clip_id: str) -> tuple[int, dict[str, Any]]:
    for i, c in enumerate(doc["clips"]):
        if c["id"] == clip_id:
            return i, c
    raise EditError(f"No main clip '{clip_id}'. Splitting and cutting create new ids; read them with get_timeline.")


def _targets(doc: dict[str, Any], clip_id: str) -> list[dict[str, Any]]:
    return list(doc["clips"]) if clip_id == "all" else [_get_clip(doc, clip_id)[1]]


def _media(doc: dict[str, Any], media_id: str, *kinds: str) -> dict[str, Any]:
    m = doc["media"].get(media_id)
    if m is None:
        raise EditError(f"No media '{media_id}' in this project. Import it first; known: {sorted(doc['media'])}.")
    if kinds and m["kind"] not in kinds:
        raise EditError(f"Media '{media_id}' is {m['kind']}; this op needs {' or '.join(kinds)}.")
    return m


def _shift_local(clip: dict[str, Any], delta: float) -> None:
    """Move clip-relative timings after `delta` seconds were taken off the clip's start."""
    for k in [*clip.get("zoom", []), *clip.get("volume_keys", [])]:
        k["t"] = _r(k["t"] - delta)
    kept = []
    for f in clip.get("fx", []):
        if f.get("start") is not None:
            f["start"] = _r(max(0.0, f["start"] - delta))
        if f.get("end") is not None:
            f["end"] = _r(f["end"] - delta)
            if f["end"] <= 0:
                continue
        kept.append(f)
    if "fx" in clip:
        clip["fx"] = kept
    regions = []
    for g in clip.get("blur_regions", []):
        g["start"] = _r(g["start"] - delta)
        if g["end"] is not None:
            g["end"] = _r(g["end"] - delta)
            if g["end"] <= 0:
                continue
        regions.append(g)
    clip["blur_regions"] = regions


def _cut_clip(clip: dict[str, Any], src: float) -> tuple[dict[str, Any], dict[str, Any]]:
    """Cut a clip at source time `src`; returns the pieces in playback order."""
    first, second = copy.deepcopy(clip), copy.deepcopy(clip)
    first["id"], second["id"] = _id("clip"), _id("clip")
    local = _local_at(clip, src)
    if clip.get("reverse"):
        first["in"] = second["out"] = _r(src)
    else:
        first["out"] = second["in"] = _r(src)
    first["fade_out"] = 0.0
    second["fade_in"] = 0.0
    second["transition"] = None
    if clip.get("audio_lead") or clip.get("audio_lag"):  # the outer edges keep their J-cut and L-cut
        first["audio_lag"] = second["audio_lead"] = 0
    _shift_local(second, local)
    return first, second


def _check_protected(doc: dict[str, Any], clip: dict[str, Any], a: float, b: float) -> None:
    for p in doc["protected"]:
        if clip.get("media_id") == p["media_id"] and clip["kind"] == "media" and a < p["end"] - 1e-6 and b > p["start"] + 1e-6:
            raise EditError(f"That would cut protected footage {p['id']} (source {p['start']}-{p['end']}s of {p['media_id']}"
                            f"{': ' + p['reason'] if p['reason'] else ''}). Work around it, or ask the human to unlock it.")


def _split_at(doc: dict[str, Any], t: float) -> int:
    """Ensure a clip boundary at timeline time t; return the index of the clip starting there."""
    fps = fps_fraction(doc["output"]["fps"])
    frame = round(Fraction(t).limit_denominator(10**7) * fps)
    rows = layout(doc)
    for i, row in enumerate(rows):
        s, e = row["start_frame"], row["start_frame"] + row["frames"]
        if frame <= s + row["overlap"]:
            if frame == s or (i == 0 and frame <= 0):
                return i
            raise EditError(f"{t}s falls inside the transition into {row['clip']['id']}. Remove that transition or choose another time.")
        next_start = rows[i + 1]["start_frame"] if i + 1 < len(rows) else e
        if frame < e and frame <= next_start:
            if frame == e:
                continue
            if frame == next_start and i + 1 < len(rows):
                return i + 1
            clip = row["clip"]
            pair = _cut_clip(clip, _src_at(clip, float((frame - s) / fps)))
            doc["clips"][i:i + 1] = pair
            return i + 1
    return len(rows)


def _insert(doc: dict[str, Any], clip: dict[str, Any], index: int | None) -> str:
    i = len(doc["clips"]) if index is None else min(index, len(doc["clips"]))
    doc["clips"].insert(i, clip)
    return clip["id"]


def _base_clip(kind: str, dur: float) -> dict[str, Any]:
    cid = _id("clip")
    return {"id": cid, "origin": cid, "kind": kind, "in": 0.0, "out": _r(dur), "speed": 1.0, "reverse": False,
            "volume_db": 0.0, "muted": False, "fit": "cover", "focus_x": 0.5, "focus_y": 0.5, "stabilize": False,
            "clean_voice": False, "smooth_slowmo": False, "fade_in": 0.0, "fade_out": 0.0, "transition": None,
            "zoom": [], "color": {}, "effects": {}, "blur_regions": [], "track": [], "audio_from": None}


def _mirror(c: dict[str, Any], length: float) -> None:
    """Turn everything timed inside a clip round, for playing it backwards."""
    for name in ("zoom", "volume_keys"):
        if c.get(name):
            eases = [k["ease"] for k in c[name]][:-1][::-1] + ["linear"]  # an ease belongs to the move that follows its keyframe
            c[name] = [{**k, "t": _r(max(0.0, length - k["t"])), "ease": {"ease_in": "ease_out", "ease_out": "ease_in"}.get(e, e) if isinstance(e, str) else e} for k, e in zip(reversed(c[name]), eases)]
    for g in [*c["blur_regions"], *(c.get("fx") or [])]:
        a, b = g.get("start") or 0.0, g.get("end")
        g["start"], g["end"] = _r(0.0 if b is None else max(0.0, length - b)), None if a <= 0 else _r(max(0.0, length - a))


def _apply_clip_props(clip: dict[str, Any], p: dict[str, Any]) -> None:
    if p.get("speed") is not None and p["speed"] != clip["speed"]:
        if clip["kind"] != "media":
            raise EditError("Only footage has a speed; for stills change the duration with trim_clip.")
        ratio = clip["speed"] / p["speed"]
        for k in [*clip["zoom"], *clip.get("volume_keys", [])]:
            k["t"] = _r(k["t"] * ratio)
        for g in clip["blur_regions"]:
            g["start"] = _r(g["start"] * ratio)
            g["end"] = None if g["end"] is None else _r(g["end"] * ratio)
        for f in clip.get("fx") or []:
            f.update({k: _r(f[k] * ratio) for k in ("start", "end") if f.get(k) is not None})
    if p.get("reverse") and (clip["out"] - clip["in"]) > 30:
        raise EditError("Reverse works on clips of up to 30 source seconds; split the clip first.")
    if p.get("reverse") is not None and p["reverse"] != clip["reverse"] and clip["kind"] == "media":
        _mirror(clip, (clip["out"] - clip["in"]) / (p.get("speed") or clip["speed"]))  # what was hidden at one end must stay hidden at the other
    for key in _CLIP_PROPS:
        if p.get(key) is not None:
            clip[key] = p[key]


# --------------------------------------------------------------------- operation handlers
def _op_add_clip(doc, p, ctx):
    m = _media(doc, p["media_id"], "video", "image")
    if m["kind"] == "image":
        if p["duration"] is None:
            raise EditError("add_clip: images need 'duration'.")
        clip = _base_clip("image", p["duration"])
    else:
        a = p["in"] or 0.0
        b = p["out"] if p["out"] is not None else (a + p["duration"] if p["duration"] else m["duration"])
        if b > m["duration"] + 0.1 or b - a < 0.04:
            raise EditError(f"add_clip: in/out {a}-{b} is outside media length {m['duration']}s.")
        clip = _base_clip("media", 0)
        clip["in"], clip["out"] = _r(a), _r(min(b, m["duration"]))
    clip["media_id"] = p["media_id"]
    _apply_clip_props(clip, p)
    return {"clip_id": _insert(doc, clip, p["index"])}


def _op_add_solid(doc, p, ctx):
    clip = _base_clip("solid", p["duration"])
    clip["fill"] = p["color"]
    return {"clip_id": _insert(doc, clip, p["index"])}


def _op_add_freeze_frame(doc, p, ctx):
    m = _media(doc, p["media_id"], "video")
    if p["at"] >= m["duration"]:
        raise EditError(f"add_freeze_frame: 'at' is past the end ({m['duration']}s).")
    clip = _base_clip("freeze", p["duration"])
    clip["media_id"], clip["at"] = p["media_id"], p["at"]
    return {"clip_id": _insert(doc, clip, p["index"])}


def _op_split_clip(doc, p, ctx):
    before = len(doc["clips"])
    i = _split_at(doc, p["at"])
    if len(doc["clips"]) == before:
        raise EditError(f"split_clip: {p['at']}s is already a clip boundary or outside the timeline.")
    return {"clip_ids": [doc["clips"][i - 1]["id"], doc["clips"][i]["id"]]}


def _op_trim_clip(doc, p, ctx):
    _, c = _get_clip(doc, p["clip_id"])
    a = c["in"] if p["in"] is None else p["in"]
    b = c["out"] if p["out"] is None else p["out"]
    if b - a < 0.04:
        raise EditError("trim_clip: 'out' must be after 'in'.")
    if c["kind"] == "media":
        limit = doc["media"][c["media_id"]]["duration"]
        if b > limit + 0.1:
            raise EditError(f"trim_clip: 'out' is past the media end ({limit}s).")
        b = min(b, limit)
        if a > c["in"]:
            _check_protected(doc, c, c["in"], a)
        if b < c["out"]:
            _check_protected(doc, c, b, c["out"])
    _shift_local(c, ((c["out"] - b) if c["reverse"] else (a - c["in"])) / c["speed"])
    c["in"], c["out"] = _r(a), _r(b)


def _blank(seconds: float, doc: dict[str, Any]) -> dict[str, Any]:
    gap = _base_clip("solid", seconds)
    gap["fill"] = doc["output"]["background"]
    return gap


def _op_delete_clip(doc, p, ctx):
    i, c = _get_clip(doc, p["clip_id"])
    _check_protected(doc, c, c["in"], c["out"])
    doc["clips"][i:i + 1] = [] if p["ripple"] else [_blank((c["out"] - c["in"]) / c["speed"], doc)]


def _op_move_clip(doc, p, ctx):
    i, c = _get_clip(doc, p["clip_id"])
    doc["clips"].pop(i)
    _insert(doc, c, p["index"])


def _op_remove_range(doc, p, ctx):
    total = duration(doc)
    a, b = p["start"], min(p["end"], total)
    if b - a < 0.01:
        raise EditError(f"remove_range: empty range (the timeline is {total}s long).")
    i = _split_at(doc, a)
    j = _split_at(doc, b)
    if j <= i:
        raise EditError("remove_range: shorter than one frame.")
    for c in doc["clips"][i:j]:
        _check_protected(doc, c, c["in"], c["out"])
    doc["clips"][i:j] = [] if p["ripple"] else [_blank(b - a, doc)]


def _op_remove_source_ranges(doc, p, ctx):
    _media(doc, p["media_id"], "video")
    try:
        ranges = sorted((float(a), float(b)) for a, b in p["ranges"])
    except (TypeError, ValueError):
        raise EditError("remove_source_ranges: 'ranges' must look like [[1.2, 1.9], [4, 5.5]].") from None
    if not ranges or any(b <= a for a, b in ranges):
        raise EditError("remove_source_ranges: every range needs end > start.")
    removed, result = 0.0, []
    for clip in doc["clips"]:
        if clip["kind"] != "media" or clip["media_id"] != p["media_id"]:
            result.append(clip)
            continue
        pieces = [clip]
        for a, b in ranges:
            kept = []
            for c in pieces:
                x, y = max(a, c["in"]), min(b, c["out"])
                if y - x <= 1e-6:
                    kept.append(c)
                    continue
                _check_protected(doc, c, x, y)
                removed += (y - x) / c["speed"]
                parts = [c]
                # Cut on whichever side leaves something worth keeping (at least 40 ms).
                for edge in (x, y):
                    parts = [q for c2 in parts for q in
                             (_cut_clip(c2, edge) if c2["in"] + 0.04 < edge < c2["out"] - 0.04 else (c2,))]
                kept += [q for q in parts if not (q["in"] >= x - 0.041 and q["out"] <= y + 0.041)]
            pieces = kept
        result += pieces
    if removed == 0:
        raise EditError("remove_source_ranges: none of those ranges are on the timeline.")
    doc["clips"] = result
    return {"removed_seconds": round(removed, 3)}


def _op_set_clip(doc, p, ctx):
    for c in _targets(doc, p["clip_id"]):
        if p["clip_id"] == "all" and c["kind"] != "media":
            _apply_clip_props(c, {**p, "speed": None})
        else:
            _apply_clip_props(c, p)


def _op_set_transition(doc, p, ctx):
    i, c = _get_clip(doc, p["clip_id"])
    if i == 0:
        raise EditError("The first clip has nothing to transition from; use set_clip fade_in.")
    c["transition"] = {"type": p["type"], "duration": p["duration"]} if p["duration"] > 0 else None
    got = layout(doc)[i]["overlap"] / float(fps_fraction(doc["output"]["fps"]))
    return {"actual_duration": round(got, 3)}


def _op_set_zoom(doc, p, ctx):
    _, c = _get_clip(doc, p["clip_id"])
    frames = []
    for k in p["keyframes"]:
        try:
            kf = {"t": float(k["t"]), "scale": float(k.get("scale", 1)), "x": float(k.get("x", 0.5)),
                  "y": float(k.get("y", 0.5)), "ease": ops_pro.read_ease("set_zoom", k.get("ease", "ease_in_out"))}
        except (TypeError, KeyError, ValueError, AttributeError):
            raise EditError("set_zoom: each keyframe needs a numeric t, scale, x and y.") from None
        if not (0 <= kf["t"] <= 86400 and 1 <= kf["scale"] <= 8 and 0 <= kf["x"] <= 1 and 0 <= kf["y"] <= 1):
            raise EditError(f"set_zoom: keyframe out of range: {kf} (scale 1-8, x/y 0-1).")
        frames.append(kf)
    if len(frames) > 60:
        raise EditError("set_zoom: at most 60 keyframes per clip.")
    c["zoom"] = sorted(frames, key=lambda k: k["t"])


def _op_punch_in(doc, p, ctx):
    if p["end"] - p["start"] < 0.1:
        raise EditError("punch_in: the range must be at least 0.1s.")
    row = next((r for r in layout(doc) if r["start"] - 1e-6 <= p["start"] and p["end"] <= r["end"] + 1e-6), None)
    if row is None:
        raise EditError("punch_in: the range must sit inside one clip. Call it once per clip.")
    a, b = p["start"] - row["start"], p["end"] - row["start"]
    c = row["clip"]
    wide = {"scale": 1.0, "x": p["x"], "y": p["y"]}
    tight = {**wide, "scale": p["scale"]}
    if p["style"] == "cut":
        frames = [{"t": a, **tight, "ease": "hold"}, {"t": b, **wide, "ease": "hold"}]
        if a > 0.001:
            frames.insert(0, {"t": 0.0, **wide, "ease": "hold"})
    else:
        ramp = min(0.5, (b - a) / 3)
        frames = [{"t": a, **wide, "ease": "ease_in_out"}, {"t": a + ramp, **tight, "ease": "ease_in_out"},
                  {"t": b - ramp, **tight, "ease": "ease_in_out"}, {"t": b, **wide, "ease": "ease_in_out"}]
    keep = [k for k in c["zoom"] if k["t"] < a - 1e-3 or k["t"] > b + 1e-3]
    c["zoom"] = sorted(({**k, "t": _r(k["t"])} for k in keep + frames), key=lambda k: k["t"])
    return {"clip_id": c["id"]}


def _op_set_color(doc, p, ctx):
    grade = dict(COLOR_PRESETS[p["preset"]])
    grade.update({k: v for k, v in p.items() if k not in ("clip_id", "preset") and v is not None})
    if p["lut_media_id"]:
        _media(doc, p["lut_media_id"], "lut")
    for c in _targets(doc, p["clip_id"]):
        c["color"] = dict(grade)


def _op_set_effects(doc, p, ctx):
    for c in _targets(doc, p["clip_id"]):
        c["effects"] = {k: v for k, v in p.items() if k != "clip_id" and v}


def _op_blur_region(doc, p, ctx):
    _, c = _get_clip(doc, p["clip_id"])
    if p["x"] + p["w"] > 1.0001 or p["y"] + p["h"] > 1.0001:
        raise EditError("blur_region: the box runs outside the frame.")
    region = {k: p[k] for k in ("x", "y", "w", "h", "start", "end")}
    if p["style"] != "blur":
        region["style"] = p["style"]
    if p["path"]:
        if p["style"] == "erase":
            raise EditError("blur_region: erase only works on something that stays still. Use blur, pixelate or solid with a path.")
        if c["kind"] != "media":
            raise EditError("blur_region: a path needs footage.")
        rows = ops_pro.read_keyframes("blur_region", p["path"], {"x": (-1, 2), "y": (-1, 2)}, ("x", "y"))
        region["path"] = [{"t": k["t"], "x": k["x"], "y": k["y"]} for k in rows]
    c["blur_regions"].append(region)


def _op_set_focus_track(doc, p, ctx):
    points = []
    for k in p["points"]:
        try:
            q = {"t": float(k["t"]), "x": float(k["x"]), "y": float(k.get("y", 0.5))}
        except (TypeError, KeyError, ValueError, AttributeError):
            raise EditError("set_focus_track: each point needs a numeric t, x and y.") from None
        if not (0 <= q["t"] <= 86400 and 0 <= q["x"] <= 1 and 0 <= q["y"] <= 1):
            raise EditError(f"set_focus_track: point out of range: {q}.")
        points.append(q)
    if len(points) > 400:
        raise EditError("set_focus_track: at most 400 points.")
    for c in _targets(doc, p["clip_id"]):
        c["track"] = sorted(points, key=lambda q: q["t"])


def _op_replace_clip_audio(doc, p, ctx):
    if p["media_id"] and not _media(doc, p["media_id"], "audio", "video")["has_audio"]:
        raise EditError(f"replace_clip_audio: '{p['media_id']}' has no sound.")
    for c in _targets(doc, p["clip_id"]):
        if c["kind"] == "media":
            c["audio_from"] = {"media_id": p["media_id"], "offset": p["offset"]} if p["media_id"] else None


def _op_add_overlay(doc, p, ctx):
    m = _media(doc, p["media_id"], "video", "image")
    dur = p["duration"]
    if m["kind"] == "video":
        room = (m["duration"] - p["in"]) / p["speed"]
        if room <= 0.04:
            raise EditError(f"add_overlay: 'in' is past the media end ({m['duration']}s).")
        dur = min(dur or room, room)
    elif dur is None:
        raise EditError("add_overlay: images need 'duration'.")
    item = {"id": _id("ov"), "media_id": p["media_id"], "start": p["start"], "duration": _r(dur), "in": p["in"], "speed": p["speed"],
            "x": 0.5, "y": 0.5, "width": 0.4, "opacity": 1.0, "rotation": 0.0, "fade_in": 0.0, "fade_out": 0.0,
            "chroma_key": None, "chroma_similarity": 0.15, "fullscreen": False, "muted": True, "volume_db": 0.0, "layer": 0}
    item.update({k: p[k] for k in _OVERLAY_PROPS if p[k] is not None})
    doc["overlays"].append(item)
    return {"item_id": item["id"]}


def _op_add_audio(doc, p, ctx):
    m = _media(doc, p["media_id"], "audio", "video")
    if not m["has_audio"]:
        raise EditError(f"add_audio: '{p['media_id']}' has no sound.")
    if p["in"] >= m["duration"]:
        raise EditError("add_audio: 'in' is past the media end.")
    bgm = p["role"] == "bgm"
    item = {"id": _id("aud"), "media_id": p["media_id"], "role": p["role"], "start": p["start"], "in": p["in"], "end": None,
            "volume_db": -16.0 if bgm else 0.0, "fade_in": 1.0 if bgm else 0.0, "fade_out": 2.0 if bgm else 0.0,
            "loop": bgm, "duck": bgm}
    item.update({k: p[k] for k in _AUDIO_PROPS if p[k] is not None})
    if item["end"] is not None and item["end"] <= item["start"]:
        raise EditError("add_audio: 'end' must be after 'start'.")
    doc["audio"].append(item)
    return {"item_id": item["id"]}


def _op_add_text(doc, p, ctx):
    if p["end"] - p["start"] < 0.1:
        raise EditError("add_text: 'end' must be at least 0.1s after 'start'.")
    item = {"id": _id("txt"), "text": p["text"], "start": p["start"], "end": p["end"], "color": "#FFFFFF", "stroke": "#000000",
            "stroke_width": 0.003, "box": False, "box_color": "#101418", "align": "center", **TEXT_PRESETS[p["preset"]]}
    item.update({k: p[k] for k in _TEXT_STYLE if p[k] is not None})
    doc["texts"].append(item)
    return {"item_id": item["id"]}


def _find_item(doc, item_id):
    for track in ("overlays", "audio", "texts", "captions", "markers", "adjustments"):
        for i, it in enumerate(doc[track]):
            if it["id"] == item_id:
                return track, i, it
    raise EditError(f"No overlay, audio, text, caption, marker or adjustment '{item_id}'.")


def _op_update_item(doc, p, ctx):
    track, _, it = _find_item(doc, p["item_id"])
    changes = {k: v for k, v in p.items() if k != "item_id" and v is not None}
    bad = [k for k in changes if k not in it]
    if changes.keys() & {"x", "y", "opacity", "rotation"} and it.get("keys"):
        raise EditError("update_item: this item is animated. Change its keyframes with set_keyframes, or clear them with [].")
    if bad:
        raise EditError(f"update_item: {track} items have no {bad}. Fields: {sorted(k for k in it if k != 'id')}.")
    if track in ("texts", "captions", "adjustments") and "start" in changes and "end" not in changes:
        changes["end"] = _r(it["end"] + changes["start"] - it["start"])
    it.update(changes)
    if it.get("end") is not None and it["end"] <= it["start"]:
        raise EditError("update_item: 'end' must be after 'start'.")
    m = doc["media"].get(it.get("media_id", ""))
    if track == "overlays" and m["kind"] == "video" and it["in"] + it["duration"] * it["speed"] > m["duration"] + 0.05:
        raise EditError(f"update_item: that runs past the media end ({m['duration']}s).")
    if track == "audio" and it["in"] >= m["duration"]:
        raise EditError("update_item: 'in' is past the media end.")
    if track == "captions" and "text" in changes:
        it["words"] = None


def _op_delete_item(doc, p, ctx):
    track, i, _ = _find_item(doc, p["item_id"])
    doc[track].pop(i)


def _words_of(seg: dict[str, Any]) -> list[dict[str, Any]]:
    """Word timings for a transcript segment; estimated from word length when not given."""
    if seg.get("words"):
        return seg["words"]
    tokens = seg["text"].split()
    weight = sum(len(t) + 1 for t in tokens) or 1
    out, t = [], seg["start"]
    for tok in tokens:
        step = (seg["end"] - seg["start"]) * (len(tok) + 1) / weight
        out.append({"start": t, "end": t + step, "text": tok})
        t += step
    return out


def _op_generate_captions(doc, p, ctx):
    cards: list[dict[str, Any]] = []
    words: list[dict[str, Any]] = []
    stops: set[int] = set()
    found = False
    for row in layout(doc):
        c = row["clip"]
        if c["kind"] != "media" or c["muted"] or c["reverse"]:
            continue
        for seg in ctx["transcript"](c["media_id"]) or []:
            found = True
            spoken = _words_of(seg)
            for n, w in enumerate(spoken):
                mid = (w["start"] + w["end"]) / 2  # a word belongs to the cut that holds its middle
                if c["in"] <= mid < c["out"]:
                    words.append({"text": w["text"],
                                  "start": _r(row["start"] + max(0, _local_at(c, w["start"]))),
                                  "end": _r(min(row["end"], row["start"] + _local_at(c, w["end"])))})
                    if n == len(spoken) - 1 or w["text"][-1:] in ".?!":
                        stops.add(len(words) - 1)
    # Cards follow the speech, not the cuts: a sentence that runs across a cut stays together.
    group: list[dict[str, Any]] = []
    for k, w in enumerate(words):
        group.append(w)
        stop = k in stops or k == len(words) - 1 or not -0.5 < words[k + 1]["start"] - w["end"] <= 0.6
        if w["text"][-1:] in ",;:" and len(group) > 1:
            stop = True  # break where the speaker takes a breath, not in the middle of a phrase
        # Let a card run one word over rather than leave the sentence's last word alone on the next one.
        orphan = not stop and (k + 1 in stops or k + 2 == len(words) or words[k + 1]["text"][-1:] in ",;:")
        full = len(group) > p["words_per_card"] or (len(group) == p["words_per_card"] and (p["words_per_card"] < 3 or not orphan))
        if stop or full:
            cards.append({"id": _id("cap"), "start": group[0]["start"], "end": group[-1]["end"],
                          "text": " ".join(g["text"] for g in group), "words": group})
            group = []
    if not found:
        raise EditError("generate_captions: no transcript for the media on the timeline. Use transcribe_media or set_transcript, or set_captions.")
    cards.sort(key=lambda c: c["start"])
    for a, b in zip(cards, cards[1:]):
        a["end"] = min(max(a["end"], min(a["start"] + 0.5, b["start"])), b["start"]) if b["start"] > a["start"] else a["end"]
    doc["captions"] = [c for c in cards if c["end"] > c["start"]]
    return {"captions": len(doc["captions"])}


def _op_set_captions(doc, p, ctx):
    items = []
    for it in p["items"]:
        try:
            card = {"id": _id("cap"), "start": _r(it["start"]), "end": _r(it["end"]), "text": str(it["text"])[:500], "words": None}
        except (TypeError, KeyError, ValueError):
            raise EditError("set_captions: each item needs start, end and text.") from None
        if not 0 <= card["start"] < card["end"]:
            raise EditError(f"set_captions: bad times {card['start']}-{card['end']}.")
        items.append(card)
    doc["captions"] = sorted(items, key=lambda c: c["start"])


def _op_set_caption_style(doc, p, ctx):
    if p["preset"]:
        place = {k: doc["caption_style"][k] for k in ("x", "y")}
        doc["caption_style"] = {**DEFAULT_CAPTION_STYLE, **place, **CAPTION_PRESETS[p["preset"]]}
    doc["caption_style"].update({k: v for k, v in p.items() if v is not None and k != "preset"})


def _op_set_output(doc, p, ctx):
    for k in ("width", "height"):
        if p[k] is not None and p[k] % 2:
            raise EditError("set_output: width and height must be even.")
    doc["output"].update({k: v for k, v in p.items() if v is not None})


def _op_set_master(doc, p, ctx):
    doc["master"].update({k: v for k, v in p.items() if v is not None})


def _op_protect_range(doc, p, ctx):
    m = _media(doc, p["media_id"], "video")
    if not p["start"] < p["end"] <= m["duration"] + 0.1:
        raise EditError("protect_range: the range must lie inside the media.")
    prot = {"id": _id("prot"), **{k: p[k] for k in ("media_id", "start", "end", "reason")}}
    doc["protected"].append(prot)
    return {"protection_id": prot["id"]}


def _op_unprotect_range(doc, p, ctx):
    kept = [x for x in doc["protected"] if x["id"] != p["protection_id"]]
    if len(kept) == len(doc["protected"]):
        raise EditError(f"No protection '{p['protection_id']}'.")
    doc["protected"] = kept


from . import ops_fx, ops_pro  # noqa: E402  (needs the helpers above)

_HANDLERS: dict[str, Callable] = {**{name: globals()[f"_op_{name}"] for name in OPS}, **ops_pro.HANDLERS, **ops_fx.HANDLERS}
OPS.update(ops_pro.SPECS)
OPS.update(ops_fx.SPECS)
_MOVES_FOOTAGE = {"add_clip", "add_solid", "add_freeze_frame", "trim_clip", "delete_clip", "move_clip", "remove_range",
                  "remove_source_ranges", "set_clip", "set_transition", "set_output"} | ops_pro.MOVES_FOOTAGE | ops_fx.MOVES_FOOTAGE


# --------------------------------------------------------------------- keeping other tracks attached
def _anchor(rows: list[dict[str, Any]], t: float, end: bool = False) -> tuple[str, float] | None:
    for r in reversed(rows):
        if (r["start"] < t <= r["end"] + 1e-6) if end else (r["start"] - 1e-6 <= t < r["end"]):
            return r["clip"]["origin"], _src_at(r["clip"], t - r["start"])
    return None


def _resolve(rows: list[dict[str, Any]], anchor: tuple[str, float]) -> tuple[float | None, bool]:
    """Timeline time of an anchor, and whether that exact footage still exists."""
    origin, src = anchor
    near: tuple[float, float] | None = None
    for r in rows:
        c = r["clip"]
        if c["origin"] != origin:
            continue
        if c["in"] - 1e-3 <= src <= c["out"] + 1e-3:
            return r["start"] + max(0.0, _local_at(c, src)), True
        for edge, t in ((_src_at(c, 0), r["start"]), (_src_at(c, (c["out"] - c["in"]) / c["speed"]), r["end"])):
            if near is None or abs(edge - src) < near[0]:
                near = (abs(edge - src), t)
    return (near[1] if near else None), False


def _reattach(doc: dict[str, Any], before: list[dict[str, Any]], warnings: list[str]) -> None:
    after = layout(doc)
    for track in ("overlays", "audio", "texts", "captions", "markers", "adjustments"):
        kept = []
        for it in doc[track]:
            if it.get("role") in ("bgm", "room_tone"):
                kept.append(it)
                continue
            has_end = it.get("end") is not None
            old_end = it["end"] if has_end else it["start"] + it.get("duration", 0.05)
            a, b = _anchor(before, it["start"]), _anchor(before, old_end, end=True)
            if a is None:
                kept.append(it)
                continue
            start, alive = _resolve(after, a)
            stop, alive_end = _resolve(after, b) if b else (None, False)
            if start is None or (not alive and (not alive_end or stop is None or stop - start < 0.1)):
                if track != "captions":
                    warnings.append(f"Removed {it['id']} from {track}: the footage it sat on was cut.")
                continue
            length = old_end - it["start"]
            if stop is not None and 0.1 <= stop - start < length:
                length = stop - start
            delta = start - it["start"]
            if track == "captions" and it.get("words"):
                it["words"] = [{**w, "start": _r(w["start"] + delta), "end": _r(w["end"] + delta)} for w in it["words"]]
            it["start"] = _r(start)
            if has_end:
                it["end"] = _r(start + length)
            elif "duration" in it:
                it["duration"] = _r(length)
            kept.append(it)
        doc[track] = kept


def apply_operations(doc: dict[str, Any], operations: list[dict[str, Any]], *, transcript: Callable[[str], Any] = lambda _m: None,
                     admin: bool = False) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    """Apply operations in order to a copy of doc, all or nothing. Returns (doc, results, warnings)."""
    if not isinstance(operations, list) or not operations:
        raise EditError("Provide a non-empty list of operations.")
    if len(operations) > 500:
        raise EditError("At most 500 operations per call.")
    doc = upgrade(doc)
    work = copy.deepcopy(doc)
    results, warnings = [], []
    for n, op in enumerate(operations):
        try:
            name, params = check_params(op)
            if OPS[name].get("admin") and not admin:
                raise EditError(f"{name} needs an API key with the admin scope. Ask the human to do it.")
            before = copy.deepcopy(layout(work)) if name in _MOVES_FOOTAGE else None
            res = _HANDLERS[name](work, params, {"transcript": transcript, "admin": admin}) or {}
            if before is not None:
                _reattach(work, before, warnings)
        except EditError as exc:
            raise EditError(f"Operation {n} failed, nothing was changed. {exc}") from None
        results.append({"op": name, **res})
    if doc["locks"]:
        try:
            ops_pro.check_locks(doc, work)
        except EditError as exc:
            raise EditError(f"Nothing was changed. {exc}") from None
    return work, results, warnings
