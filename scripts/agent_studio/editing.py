"""Editing a picture, clip or sound itself, before or after it is used: a list of steps in, a new file out. The original is only read."""

from __future__ import annotations

import io
import math
import re
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable

from . import media as M
from .render import _atempo

SHAPES = {"1:1": 1.0, "4:5": 0.8, "9:16": 9 / 16, "16:9": 16 / 9, "4:3": 4 / 3, "3:4": 0.75, "21:9": 21 / 9}
LOOKS = {  # the same FFmpeg recipe serves pictures and clips
    "mono": "hue=s=0", "noir": "hue=s=0,eq=contrast=1.45:brightness=-0.05,vignette=PI/4.5", "sepia": "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131",
    "vintage": "curves=preset=vintage,eq=saturation=0.85,vignette=PI/5", "warm": "colorbalance=rs=.08:gs=.01:bs=-.08:rm=.08:bm=-.08", "cool": "colorbalance=rs=-.08:bs=.08:rm=-.06:bm=.08",
    "vivid": "eq=saturation=1.45:contrast=1.1", "faded": "curves=all='0/0.12 0.5/0.52 1/0.92',eq=saturation=0.75", "negative": "negate", "cartoon": "edgedetect=mode=colormix:low=0.06:high=0.18,eq=saturation=1.4",
    "sketch": "edgedetect=low=0.06:high=0.16,negate,hue=s=0", "poster": "lutrgb=r='floor(val/52)*63':g='floor(val/52)*63':b='floor(val/52)*63'",
}
BOX = {"x": (0, 1), "y": (0, 1), "width": (0.01, 1), "height": (0.01, 1)}
# name: (media it works on: i picture, v clip, a sound; what it does; parameters as (default, low, high), (default, choices), "color", "text" or "bool"). None means optional, ... means required.
STEPS: dict[str, tuple[str, str, dict[str, Any]]] = {
    "crop": ("iv", "keep a part: shape, or width and height as shares; x,y is its centre", {"shape": (None, tuple(SHAPES)), "x": (0.5, 0, 1), "y": (0.5, 0, 1), "width": (None, 0.02, 1), "height": (None, 0.02, 1)}),
    "extend": ("iv", "fit it into a new shape without cutting; fill is blur or a colour", {"shape": (..., tuple(SHAPES)), "color": (None, "color")}),
    "resize": ("iv", "new width in pixels; upscaling is sharpened but adds no real detail", {"width": (..., 16, 4096)}),
    "rotate": ("iv", "degrees clockwise; clips only by 90, 180, 270", {"degrees": (..., -360, 360)}),
    "flip": ("iv", "mirror it", {"direction": ("horizontal", ("horizontal", "vertical"))}),
    "enhance": ("iv", "repair flat light and colour casts automatically", {"amount": (0.6, 0, 1)}),
    "color": ("iv", "adjust by hand", {"brightness": (0, -1, 1), "contrast": (0, -1, 1), "saturation": (0, -1, 2), "warmth": (0, -1, 1), "hue": (0, -180, 180)}),
    "look": ("iv", "a finished look", {"name": (..., tuple(LOOKS))}),
    "blur": ("iv", "all, or only the box x,y,width,height (x,y its centre)", {"amount": (0.5, 0.02, 1), **{k: (None, *v) for k, v in BOX.items()}}),
    "pixelate": ("iv", "all, or only a box", {"amount": (0.5, 0.05, 1), **{k: (None, *v) for k, v in BOX.items()}}),
    "sharpen": ("iv", "crisper edges", {"amount": (0.5, 0, 1)}),
    "denoise": ("iva", "less grain in a picture, less hiss in a sound", {"amount": (0.5, 0, 1)}),
    "grain": ("iv", "film grain", {"amount": (0.3, 0, 1)}),
    "vignette": ("iv", "dark corners", {"amount": (0.5, 0, 1)}),
    "remove_background": ("i", "cut the subject out. With color: removes that flat colour. Without: finds the subject inside the box (guess: the middle 90%)", {"color": (None, "color"), "amount": (0.35, 0.02, 1), **{k: (None, *v) for k, v in BOX.items()}}),
    "background": ("i", "put a colour, two colours or another picture behind a cut-out", {"color": (None, "color"), "color2": (None, "color"), "media_id": (None, "text")}),
    "erase": ("i", "remove something small by painting its surroundings over the box. Never for credits or watermarks", {k: (..., *v) for k, v in BOX.items()}),
    "outline": ("i", "sticker outline round a cut-out", {"color": ("#ffffff", "color"), "amount": (0.3, 0.02, 1)}),
    "shadow": ("i", "soft shadow behind a cut-out", {"amount": (0.5, 0.05, 1)}),
    "round": ("i", "round corners; amount 1 is a circle or pill", {"amount": (0.2, 0.01, 1)}),
    "border": ("i", "a frame", {"color": ("#ffffff", "color"), "amount": (0.15, 0.01, 1)}),
    "paste": ("i", "another picture of the project on top, for collages and stickers", {"media_id": (..., "text"), "x": (0.5, -1, 2), "y": (0.5, -1, 2), "width": (0.4, 0.01, 2), "degrees": (0, -360, 360), "opacity": (1, 0.02, 1)}),
    "trim": ("va", "keep start to end, in seconds", {"start": (0, 0, 86400), "end": (None, 0, 86400)}),
    "cut": ("va", "remove start to end, in seconds", {"start": (..., 0, 86400), "end": (..., 0, 86400)}),
    "speed": ("va", "times faster; the voice keeps its pitch", {"factor": (..., 0.1, 16)}),
    "reverse": ("va", "backwards", {}),
    "boomerang": ("v", "forwards, then backwards, silent", {}),
    "mute": ("v", "drop the sound", {}),
    "stabilize": ("v", "steadier picture", {}),
    "frame": ("v", "last step: one moment as a picture", {"time": (0, 0, 86400)}),
    "sound": ("v", "last step: only its sound, as an audio item", {}),
    "fade": ("va", "seconds; clips fade to black too", {"seconds_in": (0, 0, 30), "seconds_out": (0, 0, 30)}),
    "volume": ("va", "louder or quieter", {"db": (..., -60, 30)}),
    "normalize": ("va", "even, comfortable loudness", {"lufs": (-16, -40, -8)}),
    "voice": ("va", "clean speech: rumble and hiss out, levels evened", {}),
    "pitch": ("va", "semitones up or down, same length", {"semitones": (..., -24, 24)}),
    "tone": ("va", "bass and treble in dB", {"bass": (0, -20, 20), "treble": (0, -20, 20)}),
    "echo": ("va", "echo; space room, hall or canyon", {"space": ("room", ("room", "hall", "canyon")), "amount": (0.4, 0.05, 1)}),
    "telephone": ("va", "through a phone or old radio", {}),
    "tighten": ("a", "shorten silences to a quarter of a second", {"below_db": (-45, -80, -20)}),
    "loop": ("a", "repeat it", {"times": (2, 2, 60)}),
}
TURNS = {"crop", "extend", "rotate", "flip"}  # these move what is in the picture, so boxes laid over it would miss
RESHAPES_TIME = {"trim", "cut", "speed", "reverse", "boomerang", "tighten", "loop", "frame", "sound"}


def check(steps: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    """Complete steps with their defaults, or say exactly what is wrong."""
    letter, out = {"image": "i", "video": "v", "audio": "a"}[kind], []
    for n, given in enumerate(steps):
        name = given.get("do")
        if name not in STEPS:
            raise M.MediaError(f"Step {n}: unknown step '{name}'. For this {kind}: {', '.join(k for k, v in STEPS.items() if letter in v[0])}.")
        works, _, rules = STEPS[name]
        if letter not in works:
            raise M.MediaError(f"Step {n}: {name} does not work on {kind}. Possible: {', '.join(k for k, v in STEPS.items() if letter in v[0])}.")
        if extra := given.keys() - rules.keys() - {"do"}:
            raise M.MediaError(f"Step {n}: {name} does not know {', '.join(sorted(extra))}. It takes: {', '.join(rules) or 'nothing'}.")
        step = {"do": name}
        for key, rule in rules.items():
            v = given.get(key)
            if v is None:
                if rule[0] is ...:
                    raise M.MediaError(f"Step {n}: {name} needs {key}.")
                step[key] = rule[0]
                continue
            if rule[1] == "color":
                good, want = isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v), "a colour like #ffcc00"
            elif rule[1] == "text":
                good, want = isinstance(v, str), "text"
            elif isinstance(rule[1], tuple):
                good, want = v in rule[1], f"one of {', '.join(rule[1])}"
            else:
                good, want = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and rule[1] <= v <= rule[2], f"a number from {rule[1]} to {rule[2]}"
            if not good:
                raise M.MediaError(f"Step {n}: {name}.{key} must be {want}.")
            step[key] = v
        if name in ("frame", "sound") and n != len(steps) - 1:
            raise M.MediaError(f"{name} must be the last step; edit the result with another call.")
        out.append(step)
    return out


def _box(s: dict[str, Any], w: int, h: int) -> tuple[int, int, int, int] | None:
    """left, top, width, height in pixels of a step's box; None when it has none."""
    if all(s.get(k) is None for k in BOX):
        return None
    bw, bh = (s[k] if s.get(k) is not None else 0.3 for k in ("width", "height"))
    cx, cy = (s[k] if s.get(k) is not None else 0.5 for k in ("x", "y"))
    x0, y0 = max(0, round((cx - bw / 2) * w)), max(0, round((cy - bh / 2) * h))
    x1, y1 = min(w, round((cx + bw / 2) * w)), min(h, round((cy + bh / 2) * h))
    return x0, y0, max(2, x1 - x0), max(2, y1 - y0)


def _crop(s: dict[str, Any], w: int, h: int) -> tuple[int, int, int, int]:
    if s["shape"]:
        r = SHAPES[s["shape"]]
        cw, ch = (w, w / r) if w / h < r else (h * r, h)
    else:
        cw, ch = w * (s["width"] or 1), h * (s["height"] or 1)
    cw, ch = max(2, min(w, round(cw))), max(2, min(h, round(ch)))
    return min(w - cw, max(0, round(s["x"] * w - cw / 2))), min(h - ch, max(0, round(s["y"] * h - ch / 2))), cw, ch


def _paint(s: dict[str, Any], w: int, h: int, tag: int, colours: str = "auto") -> str:
    """The FFmpeg filter of a step that only repaints, the same for pictures and clips."""
    do, a = s["do"], s.get("amount")
    if do == "look":
        return LOOKS[s["name"]]
    if do == "enhance":
        return f"normalize=smoothing=40:independence={a * 0.5:.3f}:strength={a:.3f},eq=saturation={1 + 0.15 * a:.3f},unsharp=5:5:{0.5 * a:.3f}"
    if do == "color":
        warm = s["warmth"] * 0.3
        return (f"eq=brightness={s['brightness'] * 0.5:.3f}:contrast={1 + s['contrast'] * (0.8 if s['contrast'] > 0 else 0.7):.3f}:saturation={max(0, 1 + s['saturation']):.3f},"
                f"colorbalance=rs={warm:.3f}:rm={warm:.3f}:bs={-warm:.3f}:bm={-warm:.3f},hue=h={s['hue']:.2f}")
    if do == "sharpen":
        return f"unsharp=5:5:{a * 2.5:.3f}"
    if do == "denoise":
        return f"hqdn3d={a * 10:.2f}"
    if do == "grain":
        return f"noise=alls={round(a * 50)}:allf=t"
    if do == "vignette":
        return f"vignette={0.15 + a * 0.85:.3f}"
    box = _box(s, w, h)
    bw, bh = box[2:] if box else (w, h)
    if do == "blur":
        hide = f"gblur=sigma={max(1.0, a * min(bw, bh) * (0.35 if box else 0.06)):.2f}"
    else:
        cell = max(2, round(a * min(bw, bh) * (0.35 if box else 0.06)))
        hide = f"scale={max(1, bw // cell)}:{max(1, bh // cell)}:flags=area,scale={bw}:{bh}:flags=neighbor"
    if not box:
        return hide
    return f"split[a{tag}][b{tag}];[b{tag}]crop={bw}:{bh}:{box[0]}:{box[1]},{hide}[c{tag}];[a{tag}][c{tag}]overlay={box[0]}:{box[1]}:format={colours}"


PAINTS = {"look", "enhance", "color", "sharpen", "denoise", "grain", "vignette", "blur", "pixelate"}


# ------------------------------------------------------------------ pictures
def _filtered(img: Any, chain: str) -> Any:
    """Run an FFmpeg filter over a picture's colours; its see-through parts stay as they are."""
    from PIL import Image

    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG", compress_level=1)
    res = subprocess.run([M.ffmpeg_path(), "-v", "error", "-nostdin", "-f", "png_pipe", "-i", "-", "-vf", f"format=gbrp,{chain},format=rgb24", "-frames:v", "1", "-c:v", "png", "-f", "image2pipe", "-"],
                         input=buf.getvalue(), capture_output=True, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if res.returncode or not res.stdout:
        raise M.MediaError(f"That step failed: {res.stderr.decode('utf-8', 'replace')[-300:].strip()}")
    out = Image.open(io.BytesIO(res.stdout)).convert("RGBA")
    out.putalpha(img.getchannel("A"))
    return out


def _cut_out(img: Any, s: dict[str, Any]) -> Any:
    import cv2
    import numpy as np
    from PIL import Image

    rgb = np.asarray(img.convert("RGB"))
    h, w = rgb.shape[:2]
    if s["color"]:
        key = np.array([int(s["color"][k:k + 2], 16) for k in (1, 3, 5)], float)
        far = np.sqrt(((rgb.astype(float) - key) ** 2).sum(axis=2)) / 441.7
        mask = np.clip((far - s["amount"] * 0.5) / 0.06, 0, 1)
    else:
        k = min(1.0, 700 / max(w, h))  # found on a small copy, then carried to full size
        small = cv2.resize(rgb, (max(8, round(w * k)), max(8, round(h * k))), interpolation=cv2.INTER_AREA)
        sh, sw = small.shape[:2]
        box = _box(s, sw, sh) or (round(sw * 0.05), round(sh * 0.05), round(sw * 0.9), round(sh * 0.9))
        x0, y0 = max(1, box[0]), max(1, box[1])
        rect = (x0, y0, min(box[2], sw - x0 - 1), min(box[3], sh - y0 - 1))
        found = np.zeros((sh, sw), np.uint8)
        cv2.setRNGSeed(1)
        try:
            cv2.grabCut(cv2.cvtColor(small, cv2.COLOR_RGB2BGR), found, rect, np.zeros((1, 65)), np.zeros((1, 65)), 6, cv2.GC_INIT_WITH_RECT)
        except cv2.error:
            raise M.MediaError("No subject could be told apart. Give a box round it, or the background's color.") from None
        keep = np.isin(found, (cv2.GC_FGD, cv2.GC_PR_FGD)).astype(np.uint8)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(keep)
        if count < 2 or keep.mean() < 0.004:
            raise M.MediaError("No subject was found. Give a box round it, or the background's color.")
        biggest = stats[1:, cv2.CC_STAT_AREA].max()
        keep = np.isin(labels, [n for n in range(1, count) if stats[n, cv2.CC_STAT_AREA] > biggest * 0.08]).astype(np.uint8)
        keep = cv2.morphologyEx(keep, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        mask = cv2.GaussianBlur(cv2.resize(keep.astype(np.float32), (w, h), interpolation=cv2.INTER_CUBIC), (0, 0), max(0.6, 0.7 / k))
        mask = np.clip((mask - 0.5) * 2.2 + 0.4, 0, 1)  # slightly inside the edge, so no rim of the old background stays
    alpha = (np.asarray(img.getchannel("A")) * mask).round().astype(np.uint8)
    out = img.copy()
    out.putalpha(Image.fromarray(alpha))
    return out


def _gradient(size: tuple[int, int], a: str, b: str) -> Any:
    from PIL import Image

    return Image.composite(Image.new("RGBA", size, b), Image.new("RGBA", size, a), Image.linear_gradient("L").resize(size))


def edit_picture(path: Path, out: Path, steps: list[dict[str, Any]], find: Callable[[str], Path]) -> None:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

    def opened(p: Path) -> Any:
        with Image.open(p) as img:
            if img.width * img.height > 50e6:
                raise M.MediaError("Pictures may have at most 50 million points.")
            return ImageOps.exif_transpose(img).convert("RGBA")

    def room(edge: int) -> None:
        nonlocal img
        wide = Image.new("RGBA", (img.width + 2 * edge, img.height + 2 * edge), (0, 0, 0, 0))
        wide.paste(img, (edge, edge))
        img = wide
    img = opened(path)
    for tag, s in enumerate(steps):
        do, (w, h) = s["do"], img.size
        unit = min(w, h)
        if do in PAINTS:
            img = _filtered(img, _paint(s, w, h, tag, "gbrp"))
        elif do == "crop":
            x, y, cw, ch = _crop(s, w, h)
            img = img.crop((x, y, x + cw, y + ch))
        elif do == "extend":
            r = SHAPES[s["shape"]]
            size = (w, round(w / r)) if w / h > r else (round(h * r), h)
            if s["color"]:
                back = Image.new("RGBA", size, s["color"])
            else:
                back = ImageOps.fit(img.convert("RGB"), size).filter(ImageFilter.GaussianBlur(max(size) / 40)).point(lambda v: round(v * 0.75)).convert("RGBA")
            back.alpha_composite(img, ((size[0] - w) // 2, (size[1] - h) // 2))
            img = back
        elif do == "resize":
            size = (round(s["width"]), max(1, round(h * s["width"] / w)))
            if max(size) > 8192:
                raise M.MediaError("resize: the result would be taller than 8192.")
            img = img.resize(size, Image.LANCZOS)
            if size[0] > w * 1.2:
                img = _filtered(img, "unsharp=5:5:0.6")
        elif do == "rotate":
            img = img.rotate(-s["degrees"], Image.BICUBIC, expand=True)
        elif do == "flip":
            img = ImageOps.mirror(img) if s["direction"] == "horizontal" else ImageOps.flip(img)
        elif do == "remove_background":
            img = _cut_out(img, s)
        elif do == "background":
            if s["media_id"]:
                back = ImageOps.fit(opened(find(s["media_id"])), (w, h), Image.LANCZOS)
            else:
                back = _gradient((w, h), s["color"] or "#ffffff", s["color2"] or s["color"] or "#ffffff")
            back.alpha_composite(img)
            img = back
        elif do == "erase":
            import cv2
            import numpy as np

            x, y, bw, bh = _box(s, w, h)
            if bw * bh > 0.25 * w * h:
                raise M.MediaError("erase: the box may cover at most a quarter of the picture.")
            mask = np.zeros((h, w), np.uint8)
            mask[y:y + bh, x:x + bw] = 255
            done = Image.fromarray(cv2.inpaint(np.asarray(img.convert("RGB")), mask, max(3, unit // 150), cv2.INPAINT_TELEA)).convert("RGBA")
            done.putalpha(img.getchannel("A"))
            img = done
        elif do in ("outline", "shadow"):
            edge = max(2, round(s["amount"] * unit * 0.06))
            room(edge * (1 if do == "outline" else 3))
            alpha = img.getchannel("A")
            if do == "outline":
                grown = alpha.filter(ImageFilter.GaussianBlur(edge / 2)).point(lambda v: min(255, max(0, (v - 12) * 12)))
                under = Image.new("RGBA", img.size, s["color"])
            else:
                grown = ImageChops.offset(alpha.filter(ImageFilter.GaussianBlur(edge * 0.8)), edge // 2, edge).point(lambda v: round(v * 0.6))
                under = Image.new("RGBA", img.size, "#000000")
            under.putalpha(grown)
            under.alpha_composite(img)
            img = under
        elif do in ("round", "border"):
            if do == "border":
                edge = max(1, round(s["amount"] * unit * 0.2))
                back = Image.new("RGBA", (w + 2 * edge, h + 2 * edge), s["color"])
                back.alpha_composite(img, (edge, edge))
                img = back
                continue
            mask = Image.new("L", (w * 2, h * 2), 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1), s["amount"] * unit, fill=255)
            img.putalpha(ImageChops.multiply(img.getchannel("A"), mask.resize((w, h), Image.LANCZOS)))
        elif do == "paste":
            top = opened(find(s["media_id"]))
            k = s["width"] * w / top.width
            size = (max(1, round(top.width * k)), max(1, round(top.height * k)))
            if max(size) > 8192:
                raise M.MediaError("paste: that is too large.")
            top = top.resize(size, Image.LANCZOS).rotate(-s["degrees"], Image.BICUBIC, expand=True)
            if s["opacity"] < 1:
                top.putalpha(top.getchannel("A").point(lambda v: round(v * s["opacity"])))
            layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
            layer.paste(top, (round(s["x"] * w - top.width / 2), round(s["y"] * h - top.height / 2)))
            img.alpha_composite(layer)
    if img.width < 2 or img.height < 2:
        raise M.MediaError("Nothing is left of the picture.")
    img.save(out, "PNG", compress_level=4)


# ------------------------------------------------------------------ clips and sounds
CLEAR_SAFE = {"crop", "resize", "rotate", "flip", "trim", "cut", "speed", "reverse", "boomerang", "mute", "frame", "sound", "volume"}
AFMT = "aformat=sample_rates=48000:sample_fmts=fltp:channel_layouts=stereo"


def _hear(s: dict[str, Any], total: float) -> list[str]:
    """Audio filters of one step; total is the length when it starts."""
    do = s["do"]
    if do == "volume":
        return [f"volume={s['db']}dB", "alimiter=limit=0.97:level=0"]
    if do == "normalize":
        return [f"loudnorm=I={s['lufs']}:TP=-1.5:LRA=11", "aresample=48000"]
    if do == "denoise":
        return [f"afftdn=nr={3 + s['amount'] * 27:.1f}:nf=-35"]
    if do == "voice":
        return ["highpass=f=80", "afftdn=nr=12:nf=-35", "acompressor=threshold=-21dB:ratio=3:attack=8:release=160:makeup=2", "equalizer=f=3200:t=q:w=1.2:g=2.5", "alimiter=limit=0.95:level=0"]
    if do == "pitch":
        return [f"rubberband=pitch={2 ** (s['semitones'] / 12):.6f}"]
    if do == "tone":
        return [f"bass=g={s['bass']}", f"treble=g={s['treble']}", "alimiter=limit=0.97:level=0"]
    if do == "echo":
        times = {"room": (29, 47, 73, 101), "hall": (61, 113, 197, 311, 443), "canyon": (380, 760, 1140)}[s["space"]]
        return [f"aecho=0.85:0.9:{'|'.join(map(str, times))}:{'|'.join(f'{s['amount'] * 0.8 ** k:.3f}' for k in range(len(times)))}", "alimiter=limit=0.95:level=0", f"atrim=end={total:.4f}"]
    if do == "telephone":
        return ["highpass=f=380", "lowpass=f=3200", "acrusher=bits=10:mix=0.25", "volume=2dB", "alimiter=limit=0.95:level=0"]
    if do == "tighten":
        return [f"silenceremove=start_periods=1:start_duration=0:start_threshold={s['below_db']}dB:stop_periods=-1:stop_duration=0.25:stop_threshold={s['below_db']}dB"]
    if do == "loop":
        return [f"aloop=loop={round(s['times']) - 1}:size={max(1, round(total * 48000))}"]
    return []


def edit_moving(path: Path, out: Path, steps: list[dict[str, Any]], info: dict[str, Any], *, cancel: threading.Event | None = None, progress: Callable[[str, float | None], None] = lambda m, p=None: None) -> None:
    """Clips and sounds. out's extension says what is wanted: .mp4, .mov (see-through), .wav or .png."""
    picture, sound = info["kind"] == "video", info["has_audio"]
    clear = info.get("codec") in ("qtrle", "png")
    if clear and (bad := {s["do"] for s in steps} - CLEAR_SAFE):
        raise M.MediaError(f"{', '.join(sorted(bad))} would fill this clip's see-through parts. Possible: {', '.join(sorted(CLEAR_SAFE))}. Colours can be changed on the timeline with set_color.")
    if picture and info.get("hdr"):
        raise M.MediaError("This is an HDR clip. Use it on the timeline, which converts its colours, and edit it there.")
    w, h = (info["width"], info["height"]) if picture else (0, 0)
    fps = min(60.0, info.get("fps") or 30)
    v, a, total = [f"fps={fps:g}", "setsar=1"], [AFMT], info["duration"]
    for tag, s in enumerate(steps):
        do = s["do"]
        if do in ("trim", "cut"):
            end = min(total, s["end"] if s["end"] is not None else total)
            if s["start"] >= end - 0.04 or (do == "cut" and end - s["start"] > total - 0.05):
                raise M.MediaError(f"{do}: nothing would be left. At this point it is {total:.2f}s long.")
        if do == "trim":
            v += [f"trim={s['start']}:{end}", "setpts=PTS-STARTPTS"]
            a += [f"atrim={s['start']}:{end}", "asetpts=PTS-STARTPTS"]
            total = end - s["start"]
        elif do == "cut":
            v += [f"select='not(gte(t,{s['start']})*lt(t,{end}))'", f"setpts=N/{fps:g}/TB"]
            a += ["asetnsamples=n=64:p=0", f"aselect='not(gte(t,{s['start']})*lt(t,{end}))'", "asetpts=N/SR/TB"]
            total -= end - s["start"]
        elif do == "speed":
            v += [f"setpts=(PTS-STARTPTS)/{s['factor']}", f"fps={fps:g}"]
            a += _atempo(s["factor"])
            total /= s["factor"]
        elif do in ("reverse", "boomerang"):
            if picture and total * fps * w * h * (4 if clear else 1.5) > 900e6:
                raise M.MediaError(f"{do}: too long for this computer's memory. Trim it or make it smaller first; on the timeline set_clip reverse has no such limit.")
            if do == "reverse":
                v += ["reverse", "setpts=PTS-STARTPTS"]
                a += ["areverse", "asetpts=PTS-STARTPTS"]
            else:
                v += [f"split[f{tag}][g{tag}];[g{tag}]reverse,setpts=PTS-STARTPTS[h{tag}];[f{tag}][h{tag}]concat=n=2:v=1:a=0"]
                total, sound = total * 2, False
        elif do == "mute":
            sound = False
        elif do == "stabilize":
            v += ["deshake=rx=32:ry=32:edge=mirror", "crop=trunc(iw*0.94/2)*2:trunc(ih*0.94/2)*2", f"scale={w}:{h}"]
        elif do == "fade":
            for on, name, start, length in ((s["seconds_in"], "in", 0, s["seconds_in"]), (s["seconds_out"], "out", max(0, total - s["seconds_out"]), s["seconds_out"])):
                if on:
                    v.append(f"fade=t={name}:st={start:.4f}:d={length}")
                    a.append(f"afade=t={name}:st={start:.4f}:d={length}")
        elif do == "crop":
            x, y, w, h = _crop(s, w, h)
            w, h = max(2, w // 2 * 2), max(2, h // 2 * 2)
            v.append(f"crop={w}:{h}:{x}:{y}")
        elif do == "extend":
            r, (ow, oh) = SHAPES[s["shape"]], (w, h)
            w, h = (w, round(w / r / 2) * 2) if w / h > r else (round(h * r / 2) * 2, h)
            x, y = (w - ow) // 2, (h - oh) // 2
            if s["color"]:
                v.append(f"pad={w}:{h}:{x}:{y}:color=0x{s['color'][1:]}")
            else:
                v.append(f"split[a{tag}][b{tag}];[b{tag}]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},gblur=sigma={max(w, h) / 40:.1f},eq=brightness=-0.1[c{tag}];[c{tag}][a{tag}]overlay={x}:{y}")
        elif do == "resize":
            w, h = round(s["width"] / 2) * 2, max(2, round(h * s["width"] / w / 2) * 2)
            if h > 4096:
                raise M.MediaError("resize: the result would be taller than 4096.")
            v.append(f"scale={w}:{h}:flags=lanczos")
        elif do == "rotate":
            turn = round(s["degrees"]) % 360
            if turn not in (0, 90, 180, 270) or abs(s["degrees"] - round(s["degrees"])) > 1e-6:
                raise M.MediaError("rotate: clips turn by 90, 180 or 270 degrees.")
            v += {0: [], 90: ["transpose=1"], 180: ["hflip", "vflip"], 270: ["transpose=2"]}[turn]
            if turn in (90, 270):
                w, h = h, w
        elif do == "flip":
            v.append("hflip" if s["direction"] == "horizontal" else "vflip")
        elif do in PAINTS and picture:
            v.append(_paint(s, w, h, tag))
        if do != "denoise" or not picture:
            a += _hear(s, total)
        if do == "loop":
            total *= round(s["times"])
    args, tell = [*M.SAFE_INPUT, "-i", str(path)], lambda t: progress("Editing it", 10 + 85 * min(1, t / max(total, 0.1)))
    if total > 4 * 3600:
        raise M.MediaError("The result would be longer than four hours.")
    if out.suffix == ".png":
        at = min(steps[-1]["time"], max(0, total - 1.5 / fps))
        graph = f"[0:v:0]{','.join([*v, f'trim=start={at:.4f}'])}[v]"
        M.run_ffmpeg([*args, "-filter_complex", graph, "-map", "[v]", "-frames:v", "1", "-update", "1", str(out)], cancel=cancel)
        return
    graph, maps = [], []
    if picture and out.suffix != ".wav":
        graph.append(f"[0:v:0]{','.join(v)}[v]")
        maps += ["-map", "[v]", *(["-c:v", "qtrle", "-pix_fmt", "argb"] if clear else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart"])]
    if sound:
        graph.append(f"[0:a:0]{','.join(a)}[a]")
        maps += ["-map", "[a]", *(["-c:a", "pcm_s16le"] if out.suffix == ".wav" or clear else ["-c:a", "aac", "-b:a", "256k"]), "-ar", "48000"]
    if not maps:
        raise M.MediaError("This clip has no sound.")
    M.run_ffmpeg([*args, "-filter_complex", ";".join(graph), *maps, str(out)], cancel=cancel, on_time=tell)


def describe() -> str:
    """Every step in one short line each, for the tool's description."""
    def one(name: str) -> str:
        works, _, rules = STEPS[name]
        return f"{name}({', '.join(k + ('' if r[0] is ... else '?') for k, r in rules.items())})"
    return "; ".join(f"{label}: {', '.join(one(k) for k, v in STEPS.items() if v[0] == works)}" for works, label in (("iv", "pictures and clips"), ("iva", "all"), ("i", "pictures"), ("va", "clips and sounds"), ("v", "clips"), ("a", "sounds")))
