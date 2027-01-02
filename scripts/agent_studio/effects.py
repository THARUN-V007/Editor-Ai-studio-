"""Creative effects as FFmpeg graphs: blurs, colour looks, distortion, glitches, film and screen looks.

The list follows what FreeCut (MIT, github.com/walterlow/freecut) offers on the GPU; the recipes here are our own.
Distortions are drawn once as maps and applied with `remap`, so they cost the same however complicated they look.
build() returns one filter chain with a single input and output; any pictures it needs are written to `work`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

# name: (what it does, which of the extra settings it uses)
EFFECTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "box_blur": ("soft square blur", ()),
    "motion_blur": ("streaks in one direction", ("angle",)),
    "zoom_blur": ("streaks rushing out from x,y", ("x", "y")),
    "radial_blur": ("spinning blur around the centre", ()),
    "glow": ("bright areas bloom", ()),
    "hue_shift": ("turns all colours; amount 1 is a full turn", ()),
    "sepia": ("old brown photo", ()),
    "invert": ("negative", ()),
    "posterize": ("few flat colours", ()),
    "duotone": ("shadows in color, lights in color2", ("color", "color2")),
    "pixelate": ("large pixels", ()),
    "blocks": ("toy bricks", ()),
    "twirl": ("swirl around x,y", ("x", "y", "size")),
    "bulge": ("magnify around x,y", ("x", "y", "size")),
    "pinch": ("squeeze around x,y", ("x", "y", "size")),
    "wave": ("wavy picture", ("size",)),
    "ripple": ("rings in water around x,y", ("x", "y", "size")),
    "fluted_glass": ("ribbed glass", ("size",)),
    "glass_mosaic": ("glass tiles", ("size",)),
    "kaleidoscope": ("mirrored wedges around the centre", ("size",)),
    "mirror": ("left half mirrored to the right", ()),
    "droste": ("the picture repeats inside itself", ()),
    "edges": ("neon outlines", ()),
    "ink": ("black ink drawing", ()),
    "halftone": ("printed dots", ("size", "color")),
    "ascii": ("made of characters", ("size",)),
    "scanlines": ("dark lines", ()),
    "crt": ("old tube screen", ()),
    "vhs": ("worn video tape", ()),
    "color_glitch": ("colours jump apart in bursts", ()),
    "block_glitch": ("strips jump sideways in bursts", ()),
    "echo": ("trails behind movement", ()),
    "light_leak": ("warm light drifting over the film", ("color",)),
    "sparkles": ("glittering points", ("color",)),
    "spotlight": ("darkens everything but an ellipse at x,y", ("x", "y", "size")),
    "shake": ("handheld or impact shake", ()),
}


def n(x: float) -> str:
    return f"{float(x):.5f}".rstrip("0").rstrip(".") or "0"


def _rgb(color: str) -> tuple[int, int, int]:
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def _save(path: Path, pixels: np.ndarray) -> str:
    from PIL import Image

    Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8)).save(path)
    return path.name


def _warp(name: str, a: float, x0: float, y0: float, size: float, W: int, H: int) -> tuple[np.ndarray, np.ndarray]:
    """For every output pixel, where in the picture it is taken from (in pixels)."""
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    cx, cy, short = x0 * W, y0 * H, min(W, H)
    dx, dy = x - cx, y - cy
    r, th = np.hypot(dx, dy), np.arctan2(dy, dx)
    R = max(8.0, size * short)
    inside = np.clip(1 - r / R, 0, 1)
    if name == "twirl":
        th = th + inside ** 2 * a * 2 * np.pi
        return cx + r * np.cos(th), cy + r * np.sin(th)
    if name in ("bulge", "pinch"):
        s = 1 - 0.8 * a * inside ** 1.5 if name == "bulge" else 1 + 1.5 * a * inside ** 2
        return cx + dx * s, cy + dy * s
    if name == "crt":
        u, v = 2 * x / W - 1, 2 * y / H - 1
        k = 0.12 * a
        return (u * (1 + k * v * v) + 1) * W / 2, (v * (1 + k * 1.3 * u * u) + 1) * H / 2
    if name == "wave":
        long = max(8.0, size * short)
        return x + np.sin(y / long * 2 * np.pi) * a * 0.06 * short, y + np.sin(x / long * 2 * np.pi) * a * 0.03 * short
    if name == "ripple":
        push = np.sin(r / max(6.0, size * short * 0.25) * 2 * np.pi) * a * 0.035 * short * np.exp(-r / (short * 0.9))
        return x + np.cos(th) * push, y + np.sin(th) * push
    if name == "fluted_glass":
        rib = max(6.0, size * short * 0.16)
        u = (x % rib) / rib - 0.5
        return x - u * rib * (1 + 5 * a), y
    if name == "glass_mosaic":
        tile = max(8.0, size * short * 0.3)
        u, v = (x % tile) / tile - 0.5, (y % tile) / tile - 0.5
        return x + u * np.abs(u) * tile * 4 * a, y + v * np.abs(v) * tile * 4 * a
    if name == "kaleidoscope":
        cx, cy = W / 2, H / 2
        r, th = np.hypot(x - cx, y - cy), np.arctan2(y - cy, x - cx)
        wedge = 2 * np.pi / max(3, round(3 + a * 9))
        th = np.abs((th % wedge) - wedge / 2)
        r = r * (short / 2) / np.hypot(W / 2, H / 2)
        return cx + r * np.cos(th), cy + r * np.sin(th)
    if name == "mirror":
        return np.minimum(x, W - 1 - x), y
    if name == "droste":
        u, v = 2 * x / W - 1, 2 * y / H - 1
        k = 0.75 - 0.4 * a  # how large each copy is inside the one around it
        level = np.ceil(np.log(np.maximum(np.maximum(np.abs(u), np.abs(v)), 1e-3)) / np.log(k)) - 1
        depth = np.clip(level, 0, 12)
        return (u / k ** depth + 1) * W / 2, (v / k ** depth + 1) * H / 2
    raise KeyError(name)


def _remap(tag: str, xm: np.ndarray, ym: np.ndarray, W: int, H: int, work: Path) -> str:
    """remap picks the nearest pixel, so the picture is doubled first and halved after to keep edges smooth."""
    from PIL import Image

    files = []
    for axis, m, top in (("x", xm, W), ("y", ym, H)):
        big = np.asarray(Image.fromarray(np.clip(m, 0, top - 1).astype(np.float32)).resize((W * 2, H * 2), Image.BILINEAR if tag.startswith("s") else Image.NEAREST))
        name = f"{tag}{axis}.pgm"
        with (work / name).open("wb") as f:
            f.write(f"P5\n{W * 2} {H * 2}\n65535\n".encode())
            f.write(np.clip(np.rint(big * 2), 0, top * 2 - 1).astype(">u2").tobytes())
        files.append(name)
    return (f"scale={W * 2}:{H * 2}:flags=bilinear,format=gbrp[{tag}i];movie={files[0]},format=gray16le[{tag}x];movie={files[1]},format=gray16le[{tag}y];"
            f"[{tag}i][{tag}x][{tag}y]remap,scale={W}:{H}:flags=area")


def _with(tag: str, image: str, mode: str, opacity: float = 1) -> str:
    """Blend a still picture over the film. The film comes first: the first input sets the frame rate."""
    return f"format=gbrp[{tag}p];movie={image},format=gbrp[{tag}q];[{tag}p][{tag}q]blend=all_mode={mode}:all_opacity={n(opacity)}"


def _bursts(seed: int, rate: float = 1.0) -> str:
    """Irregular on/off times, the same on every render."""
    return f"gt(sin(t*{n(9.1 * rate + seed)})+sin(t*{n(23.7 * rate + seed)})+sin(t*{n(5.3 * rate)}),1.1)"


def _tile(cell: np.ndarray, W: int, H: int) -> np.ndarray:
    h, w = cell.shape[:2]
    reps = (H // h + 1, W // w + 1) + ((1,) if cell.ndim == 3 else ())
    return np.tile(cell, reps)[:H, :W]


def _recipe(fx: dict[str, Any], tag: str, W: int, H: int, fps: float, work: Path) -> str:
    name, a, x, y, size = fx["name"], fx["amount"], fx.get("x", 0.5), fx.get("y", 0.5), fx.get("size", 0.5)
    short = min(W, H)
    px = lambda share: max(1, round(share * short))  # noqa: E731  (sizes follow the frame, so previews match exports)
    if name == "box_blur":
        return f"avgblur=sizeX={px(0.05 * a)}"
    if name == "motion_blur":
        return f"dblur=angle={n(fx.get('angle', 0))}:radius={n(0.06 * a * short)}"
    if name in ("zoom_blur", "radial_blur"):
        out, step = [], 0.18 * a if name == "zoom_blur" else 0.14 * a
        for k in range(4):  # each pass doubles the number of copies that are averaged
            s, lab = step / 2 ** (k + 1), f"{tag}{k}"
            move = (f"scale={round(W * (1 + s) / 2) * 2}:{round(H * (1 + s) / 2) * 2}:flags=bilinear,crop={W}:{H}:(iw-{W})*{n(x)}:(ih-{H})*{n(y)}" if name == "zoom_blur"
                    else f"rotate=a={n(s * (1 if k % 2 else -1))}:bilinear=1")
            out.append(f"split[{lab}a][{lab}b];[{lab}b]{move},setsar=1[{lab}c];[{lab}a][{lab}c]blend=all_mode=average")
        # Turning leaves empty corners; crop them away.
        edge = f",crop={round(W * (1 - 0.12 * a) / 2) * 2}:{round(H * (1 - 0.2 * a) / 2) * 2},scale={W}:{H}:flags=bilinear" if name == "radial_blur" else ""
        return "format=gbrp," + ",".join(out) + edge
    if name == "glow":
        return f"format=gbrp,split[{tag}a][{tag}b];[{tag}b]curves=all='0/0 0.45/0 1/1',gblur=sigma={n(0.03 * short)}[{tag}c];[{tag}a][{tag}c]blend=all_mode=screen:all_opacity={n(min(1, a * 1.4))}"
    if name == "hue_shift":
        return f"hue=h={n(360 * a)}"
    if name == "sepia":
        rows = [[.393, .769, .189], [.349, .686, .168], [.272, .534, .131]]
        m = [n((i == j) * (1 - a) + rows[i][j] * a) for i in range(3) for j in range(3)]
        return "format=gbrp,colorchannelmixer=" + ":".join(f"{k}={v}" for k, v in zip(("rr", "rg", "rb", "gr", "gg", "gb", "br", "bg", "bb"), m))
    if name == "invert":
        return f"format=gbrp,lutrgb=r='val+(255-2*val)*{n(a)}':g='val+(255-2*val)*{n(a)}':b='val+(255-2*val)*{n(a)}'"
    if name == "posterize":
        q = 255 / max(1, round(8 - 6 * a))
        return "format=gbrp,lutrgb=" + ":".join(f"{c}='round(val/{n(q)})*{n(q)}'" for c in "rgb")
    if name == "duotone":
        lo, hi = _rgb(fx.get("color") or "#1B1464"), _rgb(fx.get("color2") or "#FFD86B")
        ramp = ":".join(f"{c}='{p}+({q}-{p})*val/255'" for c, p, q in zip("rgb", lo, hi))
        return f"format=gbrp,split[{tag}a][{tag}b];[{tag}b]hue=s=0,format=gbrp,lutrgb={ramp}[{tag}c];[{tag}c][{tag}a]blend=all_mode=normal:all_opacity={n(a)}"
    if name in ("pixelate", "blocks"):
        k = max(2, px(0.1 * a if name == "pixelate" else 0.03 + 0.05 * a))
        out = f"pixelize=w={k}:h={k}"
        if name == "blocks":
            v, u = np.mgrid[0:k, 0:k] / k - 0.5
            cell = np.full((k, k), 200.0)
            cell[np.hypot(u, v) < 0.3] = 255
            cell[(np.hypot(u - 0.05, v - 0.05) < 0.34) & (np.hypot(u, v) >= 0.3)] = 130
            cell[-1:], cell[:, -1:] = 90, 90
            out += "," + _with(tag, _save(work / f"{tag}.png", np.repeat(_tile(cell, W, H)[..., None], 3, 2)), "multiply")
        return out
    if name in ("twirl", "bulge", "pinch", "wave", "ripple", "fluted_glass", "glass_mosaic", "kaleidoscope", "mirror", "droste"):
        smooth = name in ("twirl", "bulge", "pinch", "wave", "ripple")
        return _remap(("s" if smooth else "h") + tag, *_warp(name, a, x, y, size, W, H), W, H, work)
    if name == "edges":
        return f"format=gbrp,split[{tag}a][{tag}b];[{tag}b]edgedetect=mode=colormix:high=0.12:low=0.04,format=gbrp,curves=all='0/0 0.25/0.05 0.6/1 1/1'[{tag}c];[{tag}c][{tag}a]blend=all_mode=normal:all_opacity={n(a)}"
    if name == "ink":
        return (f"format=gray,split[{tag}a][{tag}b];[{tag}a]gblur=sigma={n(short / 700)}[{tag}a1];[{tag}b]gblur=sigma={n(short / 220)}[{tag}b1];"
                f"[{tag}a1][{tag}b1]blend=all_mode=divide,lutyuv=y='clip((val-{n(252 - 60 * a)})*{n(5 + 6 * a)}+130,0,255)',format=gbrp")
    if name in ("halftone", "ascii"):
        k = max(4, px(0.012 + 0.03 * size)) * (1 if name == "halftone" else 2)
        if name == "halftone":
            v, u = np.mgrid[0:k, 0:k] / k
            tile = (np.cos(2 * np.pi * u) + np.cos(2 * np.pi * v)) / 4 + 0.5
            first, ink = "", _rgb(fx.get("color") or "#101010")
            tint = ",lutrgb=" + ":".join(f"{c}='{q}+(255-{q})*val/255'" for c, q in zip("rgb", ink))
        else:
            from PIL import Image, ImageDraw, ImageFont

            glyphs, font = " .:-=+*#%@", ImageFont.truetype("consola.ttf", k)
            tile = np.zeros((k, k))
            for g in glyphs:  # a pixel lights up as soon as the cell is bright enough for a character that covers it
                im = Image.new("L", (k, k))
                ImageDraw.Draw(im).text((k / 2, k / 2), g, 255, font, anchor="mm")
                tile += (np.asarray(im) > 110) / len(glyphs)
            tile = np.minimum(tile * 1.25, 0.98)
            first, tint = f"pixelize=w={k}:h={k},eq=gamma=1.9:contrast=1.2,", ""
        pattern = _save(work / f"{tag}.png", _tile(tile * 255, W, H))
        dots = f"{first}format=gray,split[{tag}a][{tag}b];[{tag}b]nullsink;movie={pattern},format=gray[{tag}t];[{tag}a][{tag}t]blend=all_mode=hardmix,format=gbrp{tint}"
        if name == "halftone":
            return f"split[{tag}o][{tag}w];[{tag}w]{dots}[{tag}d];[{tag}o]format=gbrp[{tag}o1];[{tag}d][{tag}o1]blend=all_mode=normal:all_opacity={n(a)}"
        return (f"split[{tag}o][{tag}w];[{tag}w]{dots}[{tag}d];[{tag}o]format=gbrp,pixelize=w={k}:h={k},eq=saturation=1.3:brightness=0.12,format=gbrp,split[{tag}o1][{tag}o2];"
                f"[{tag}d][{tag}o1]blend=all_mode=multiply[{tag}e];[{tag}e][{tag}o2]blend=all_mode=normal:all_opacity={n(a)}")
    if name in ("scanlines", "crt", "vhs"):
        gap = max(2, round(short / 240))
        cell = np.full((gap * 2, 3, 3), 255.0)
        cell[gap:] = 255 - 130 * a
        if name == "crt":
            for c in range(3):
                cell[:, [i for i in range(3) if i != c], c] *= 1 - 0.25 * a
        lines = _with(tag + "l", _save(work / f"{tag}.png", _tile(cell, W, H)), "multiply")
        if name == "scanlines":
            return lines
        if name == "crt":
            return f"{lines},eq=gamma={n(1 + 0.9 * a)}:contrast={n(1 + 0.15 * a)}," + _remap("s" + tag, *_warp("crt", a, x, y, size, W, H), W, H, work) + ",vignette=PI/6"
        shift = px(0.008 * a)
        return (f"format=yuv420p,chromashift=cbh={shift}:crh=-{shift},gblur=sigma={n(short / 600)}:planes=1,gblur=sigma={n(short / 120)}:planes=6,eq=saturation={n(1 + 0.25 * a)}:contrast={n(1 - 0.1 * a)}:brightness=0.02,"
                f"noise=alls={round(22 * a)}:allf=t,{lines},format=gbrp,rgbashift=rh={px(0.01 * a)}:enable='{_bursts(3)}',"
                f"split[{tag}a][{tag}b];[{tag}b]crop={W}:{max(2, px(0.05))}:0:0,hue=s=0,noise=alls=60:allf=t,format=gbrp[{tag}c];[{tag}a][{tag}c]overlay=x={px(0.01)}:y='mod(t*{n(H / 4)},{H * 2})-{px(0.05)}':format=gbrp")
    if name == "color_glitch":
        s = px(0.03 * a)
        return f"format=gbrp,rgbashift=rh={s}:bh=-{s}:gv={max(1, s // 3)}:enable='{_bursts(1)}',rgbashift=rh=-{s * 2}:bv={s}:enable='{_bursts(7, 1.7)}*gt(sin(t*31),0.3)'"
    if name == "block_glitch":
        rng, out = np.random.default_rng(5), []
        for k in range(6):
            h = max(4, round(H * rng.uniform(0.03, 0.12) / 2) * 2)
            top, move, lab = int(rng.integers(0, H - h) // 2 * 2), round(rng.uniform(-0.25, 0.25) * a * W), f"{tag}{k}"
            out.append(f"split[{lab}a][{lab}b];[{lab}b]crop={W}:{h}:0:{top},rgbashift=rh={px(0.02 * a)}[{lab}c];[{lab}a][{lab}c]overlay={move}:{top}:format=gbrp:enable='{_bursts(k + 2, 1.3)}'")
        return "format=gbrp," + ",".join(out)
    if name == "echo":
        return f"lagfun=decay={n(0.8 + 0.18 * a)}"
    if name in ("light_leak", "sparkles"):
        color = np.array(_rgb(fx.get("color") or ("#FF7A2E" if name == "light_leak" else "#FFF3C4")), float)
        v, u = np.mgrid[0:H, 0:W].astype(np.float32)
        if name == "light_leak":
            v, u = np.mgrid[0:H, 0:W * 3 // 2].astype(np.float32)  # wider than the film, so its edge never shows while it drifts
            u -= 0.25 * W
            g = np.exp(-(((u - 0.1 * W) / (0.3 * W)) ** 2 + ((v - 0.4 * H) / (0.6 * H)) ** 2)) + 0.7 * np.exp(-(((u - 0.45 * W) / (0.12 * W)) ** 2 + ((v - 0.9 * H) / (0.5 * H)) ** 2))
            img = g[..., None] * color * 1.2 + (g[..., None] ** 3) * 60
            file = _save(work / f"{tag}.png", img)
            # The leak drifts sideways and breathes.
            return (f"format=gbrp,split[{tag}a][{tag}b];[{tag}b]drawbox=c=black:t=fill[{tag}k];movie={file},format=gbrp[{tag}g];[{tag}k][{tag}g]overlay=x='{n(0.25 * W)}*(sin(t*0.9)-1)':y=0:format=gbrp[{tag}l];"
                    f"[{tag}a][{tag}l]blend=all_mode=screen:all_opacity={n(a)}")
        out = []
        for k in range(3):  # three sets of stars that twinkle in turn
            rng, img = np.random.default_rng(20 + k), np.zeros((H, W, 3))
            for _ in range(round(10 + 26 * a)):
                sx, sy, r = rng.integers(0, W), rng.integers(0, H), short * rng.uniform(0.006, 0.022)
                x1, x2, y1, y2 = max(0, int(sx - 4 * r)), min(W, int(sx + 4 * r)), max(0, int(sy - 4 * r)), min(H, int(sy + 4 * r))
                du, dv = np.abs(u[y1:y2, x1:x2] - sx) / r, np.abs(v[y1:y2, x1:x2] - sy) / r
                img[y1:y2, x1:x2] += (np.exp(-np.hypot(du, dv) * 1.6) + np.exp(-du * 6 - dv) + np.exp(-dv * 6 - du))[..., None] * color * 0.8
            lab = f"{tag}{k}"
            out.append(f"split[{lab}a][{lab}b];movie={_save(work / f'{lab}.png', img)},format=gbrp[{lab}s];[{lab}b][{lab}s]blend=all_mode=screen[{lab}c];"
                       f"[{lab}a][{lab}c]overlay=format=gbrp:enable='gt(sin(t*{n(7 + 2 * k)}+{k * 2}),0.1)'")
        return "format=gbrp," + ",".join(out)
    if name == "spotlight":
        v, u = np.mgrid[0:H, 0:W].astype(np.float32)
        d = np.hypot((u - x * W) / (size * short), (v - y * H) / (size * short))
        light = np.clip((1.35 - d) / 0.5, 0, 1)
        light = light * light * (3 - 2 * light)
        return _with(tag, _save(work / f"{tag}.png", np.repeat((255 * (1 - 0.9 * a * (1 - light)))[..., None], 3, 2)), "multiply")
    if name == "shake":
        m = 0.05 * a
        big = (round(W * (1 + 2 * m) / 2) * 2, round(H * (1 + 2 * m) / 2) * 2)
        wob = lambda p, q: f"(0.5+0.25*sin(t*{p})+0.25*sin(t*{q}+1))"  # noqa: E731
        return f"scale={big[0]}:{big[1]}:flags=bicubic,crop={W}:{H}:x='(iw-{W})*{wob(31, 47)}':y='(ih-{H})*{wob(37, 53)}'"
    raise KeyError(name)


def build(stack: list[dict[str, Any]], W: int, H: int, fps: float, work: Path, prefix: str = "fx", alpha: bool = False) -> list[str]:
    """Filters for a stack of effects. alpha=True keeps the transparency of an overlay."""
    out = []
    for k, fx in enumerate(f for f in stack if f["name"] != "code"):  # code runs in its sandbox, after FFmpeg
        tag = f"{prefix}{k}"
        recipe = _recipe(fx, tag, W, H, fps, work) + ",setsar=1"
        timed = fx.get("start") or fx.get("end") is not None
        if alpha:
            recipe = f"split[{tag}m][{tag}n];[{tag}n]alphaextract[{tag}al];[{tag}m]format=yuv420p,{recipe},format=yuva420p[{tag}r];[{tag}r][{tag}al]alphamerge"
        if timed:
            stop = fx["end"] if fx.get("end") is not None else 1e6
            out.append(f"split[{tag}on][{tag}off];[{tag}off]{recipe}[{tag}z];[{tag}on][{tag}z]overlay=format=auto:enable='between(t,{n(fx.get('start') or 0)},{n(stop)})'")
        else:
            out.append(recipe)
        out.append("format=yuva420p" if alpha else "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p")
    return out


# Joins made of a plain xfade plus something short on top of it, switched on only while the join lasts.
STYLED_JOINS = {"glitch": "fadefast", "light_leak": "fade", "chromatic": "fade", "whip": "smoothleft", "sparkle": "dissolve", "flash": "fadewhite"}


def styled_join(kind: str, start: float, length: float, W: int, H: int, tag: str, work: Path) -> str:
    on, short = f"enable='between(t,{n(start)},{n(start + length)})'", min(W, H)
    s = max(2, round(0.03 * short))
    if kind == "glitch":
        return f",format=gbrp,rgbashift=rh={s}:bh=-{s}:{on},noise=alls=30:allf=t:{on},format=yuv420p"
    if kind == "chromatic":
        return f",format=gbrp,rgbashift=rh={s * 2}:bh=-{s * 2}:{on},format=yuv420p"
    if kind == "whip":
        return f",dblur=angle=0:radius={n(0.08 * short)}:{on}"
    if kind in ("light_leak", "sparkle"):
        v, u = np.mgrid[0:H, 0:W].astype(np.float32)
        if kind == "light_leak":
            a = np.clip(np.exp(-(((u - 0.5 * W) / (0.45 * W)) ** 2)) * 235, 0, 255)
            rgb = np.stack([np.full_like(a, 255), 150 + 90 * a / 255, 60 + 120 * (a / 255) ** 2], -1)
        else:
            rng, a = np.random.default_rng(9), np.zeros((H, W), np.float32)
            for _ in range(70):
                sx, sy, r = rng.integers(0, W), rng.integers(0, H), short * rng.uniform(0.006, 0.025)
                x1, x2, y1, y2 = max(0, int(sx - 4 * r)), min(W, int(sx + 4 * r)), max(0, int(sy - 4 * r)), min(H, int(sy + 4 * r))
                du, dv = np.abs(u[y1:y2, x1:x2] - sx) / r, np.abs(v[y1:y2, x1:x2] - sy) / r
                a[y1:y2, x1:x2] += (np.exp(-np.hypot(du, dv)) + np.exp(-du * 6 - dv) + np.exp(-dv * 6 - du)) * 255
            rgb = np.full((H, W, 3), (255, 244, 205))
        _save(work / f"{tag}.png", np.dstack([rgb, np.clip(a, 0, 255)]))
        where = f"x='W*(2*(t-{n(start)})/{n(length)}-1)'" if kind == "light_leak" else "x=0"
        return f"[{tag}v];movie={tag}.png,format=yuva420p[{tag}s];[{tag}v][{tag}s]overlay={where}:y=0:{on}"
    return ""
