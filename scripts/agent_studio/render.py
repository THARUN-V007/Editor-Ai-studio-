"""Render an edit document with FFmpeg.

1. Each main clip becomes a cached, near-lossless segment of an exact frame count, keyed by
   everything that affects its pixels and sound. Re-rendering after an edit redoes only what changed.
2. Segments are joined (with transitions); overlays, titles and captions go on top.
3. Sound is mixed separately (speech, voice-over, effects, ducked music), measured, then set to
   the target loudness with a true-peak ceiling.
Exports always render from the original media, never from a preview.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import os
import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable

from . import effects
from .document import fps_fraction, layout
from .ops_pro import HUES
from .media import SAFE_INPUT, MediaError, parse_loudness, probe, run_ffmpeg

RENDERER_VERSION = "6"
SR = 48000
AFMT = f"aformat=sample_fmts=fltp:sample_rates={SR}:channel_layouts=stereo"
LIMIT = f"volume={{gain}}dB,aresample={SR * 4},alimiter=limit=0.84:attack=5:release=60:level=0,aresample={SR}"
SEGMENT_CACHE_LIMIT = 10 * 1024**3
LANES = max(1, min(3, (os.cpu_count() or 2) // 2))  # FFmpeg already uses several cores for each clip
PIECE = 8.0  # shortest stretch of a preview that is kept and reused on its own
Progress = Callable[[str, float | None], None]


def n(x: float) -> str:
    return f"{float(x):.6f}".rstrip("0").rstrip(".") or "0"


def _digest(data: Any) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:20]


CODECS = {  # final encoder arguments, file type
    "h264": (["-c:v", "libx264", "-preset", "medium", "-crf", "17"], "mp4"),
    "h265": (["-c:v", "libx265", "-preset", "medium", "-crf", "20", "-tag:v", "hvc1"], "mp4"),
    "prores": (["-c:v", "prores_ks", "-profile:v", "3", "-vendor", "apl0"], "mov"),
    "dnxhr": (["-c:v", "dnxhd", "-profile:v", "dnxhr_hq"], "mov"),
    "vp9": (["-c:v", "libvpx-vp9", "-crf", "28", "-b:v", "0", "-row-mt", "1", "-deadline", "good", "-cpu-used", "4"], "webm"),
    "av1": (["-c:v", "libsvtav1", "-crf", "28", "-preset", "8"], "mp4"),
}


def profile(doc: dict[str, Any], quality: str, encoder: str = "auto", codec: str = "h264", bitrate_mbps: float | None = None) -> dict[str, Any]:
    """Frame size and encoder settings. preview = small and fast; export = full size."""
    w, h = doc["output"]["width"], doc["output"]["height"]
    if quality == "preview":
        k = min(1.0, 480 / min(w, h))
        return {"w": round(w * k / 2) * 2, "h": round(h * k / 2) * 2, "segment": ["-preset", "ultrafast", "-crf", "18"],
                "final": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"]}
    cpu, ext = CODECS[codec]
    master = {"pix_fmt": "yuv422p10le" if codec == "prores" else "yuv422p", "audio": ["-c:a", "pcm_s24le"]} if ext == "mov" else {"audio": ["-c:a", "libopus", "-b:a", "192k"]} if ext == "webm" else {}
    gpu = ["-c:v", "hevc_nvenc" if codec == "h265" else "h264_nvenc", "-preset", "p6", "-rc", "vbr", "-cq", "19", "-b:v", "0"]
    if bitrate_mbps and ext != "mov":
        rate = ["-b:v", f"{bitrate_mbps}M", *([] if codec == "av1" else ["-maxrate", f"{bitrate_mbps * 1.5}M", "-bufsize", f"{bitrate_mbps * 2}M"])]
        crf = cpu.index("-crf")
        cpu, gpu = cpu[:crf] + cpu[crf + 2:] + rate, gpu[:-4] + rate
    final = gpu if encoder == "nvenc" and codec in ("h264", "h265") else cpu
    return {"w": w, "h": h, "segment": ["-preset", "veryfast", "-crf", "10"], "final": final, "ext": ext, **master}


def render_key(doc: dict[str, Any], prof: dict[str, Any]) -> str:
    """Notes, locks and tags do not change the picture, so they must not make a preview out of date."""
    seen = {k: v for k, v in doc.items() if k not in ("protected", "markers", "locks")}
    seen["media"] = {mid: {k: v for k, v in m.items() if k != "info"} for mid, m in doc["media"].items()}
    return _digest([RENDERER_VERSION, seen, prof])


# --------------------------------------------------------------------- video filters for one clip
def _ease_expr(frames: list[dict[str, Any]], key: str, T: str) -> str:
    """Piecewise eased expression for an animated value."""
    frames = plain_keys(frames)
    pieces = []
    for a, b in zip(frames, frames[1:]):
        span = b["t"] - a["t"]
        if span <= 1e-6:
            continue
        p = f"clip(({T}-{n(a['t'])})/{n(span)},0,1)" if a["t"] >= 0 else f"clip(({T}+{n(-a['t'])})/{n(span)},0,1)"
        curve = {"linear": p, "ease_in": f"pow({p},2)", "ease_out": f"(1-pow(1-{p},2))",
                 "ease_in_out": f"(pow({p},2)*(3-2*{p}))", "hold": "0", "expo_out": f"(1-pow(2,-10*{p}))*1.000978",
                 "overshoot": f"(1+2.70158*pow({p}-1,3)+1.70158*pow({p}-1,2))",
                 "spring": f"(1-exp(-6.5*{p})*cos(15*{p}))", "bounce": f"(1-abs(cos(11*{p}))*pow(1-{p},1.6))"}[a["ease"]]
        pieces.append((b["t"], n(a[key]) if abs(b[key] - a[key]) < 1e-9 else f"{n(a[key])}+({n(b[key] - a[key])})*{curve}"))
    pieces.append((None, n(frames[-1][key])))

    def choose(rows: list[tuple[Any, str]]) -> str:
        """A balanced tree of ifs: FFmpeg limits how deep an expression may nest."""
        if len(rows) == 1:
            return rows[0][1]
        half = len(rows) // 2
        return f"if(lt({T},{n(rows[half - 1][0])}),{choose(rows[:half])},{choose(rows[half:])})"
    return choose(pieces)


def plain_keys(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keyframes with custom curves replaced by short straight steps, which every evaluator understands."""
    if not any(isinstance(k["ease"], list) for k in frames):
        return frames
    out = []
    for a, b in zip(frames, frames[1:]):
        if not isinstance(a["ease"], list):
            out.append(a)
            continue
        x1, y1, x2, y2 = a["ease"]
        for i in range(16):
            u = i / 16
            px, py = (3 * (1 - u) ** 2 * u * p + 3 * (1 - u) * u * u * q + u ** 3 for p, q in ((x1, x2), (y1, y2)))
            out.append({k: a["t"] + (b["t"] - a["t"]) * px if k == "t" else "linear" if k == "ease" else a[k] + (b[k] - a[k]) * py for k in a})
    return [*out, frames[-1]]


def _zoom_filter(frames: list[dict[str, Any]], fps: Fraction) -> str:
    """Animated camera using the perspective filter, whose sub-pixel sampling avoids zoompan's shake."""
    T = f"(on*{fps.denominator}/{fps.numerator})"
    z, cx, cy = (_ease_expr(frames, k, T) for k in ("scale", "x", "y"))
    z = f"max(1,{z})"  # a springy curve may swing below 1, where there is no picture
    left = f"W*clip({cx}-0.5/({z}),0,1-1/({z}))"
    top = f"H*clip({cy}-0.5/({z}),0,1-1/({z}))"
    right, bottom = f"{left}+W/({z})", f"{top}+H/({z})"
    corners = (("x0", left), ("y0", top), ("x1", right), ("y1", top), ("x2", left), ("y2", bottom), ("x3", right), ("y3", bottom))
    return "perspective=" + ":".join(f"{k}='{v}'" for k, v in corners) + ":interpolation=cubic:sense=source:eval=frame"


def _color_filters(c: dict[str, Any], lut: str | None) -> list[str]:
    out = []
    if c.get("exposure"):
        out.append(f"exposure=exposure={n(c['exposure'])}")
    if c.get("temperature"):
        out.append(f"colortemperature=temperature={n(c['temperature'])}:pl=1")
    if c.get("shadows") or c.get("highlights"):
        sh, hi = c.get("shadows") or 0, c.get("highlights") or 0
        out.append(f"curves=all='0/0 0.25/{n(min(0.6, max(0.0, 0.25 + sh)))} 0.5/0.5 0.75/{n(min(1.0, max(0.5, 0.75 + hi)))} 1/1'")
    eq = [f"{k}={n(c[k])}" for k in ("brightness", "contrast", "saturation", "gamma") if c.get(k) is not None]
    if eq:
        out.append("eq=" + ":".join(eq))
    if lut:
        out.append(f"lut3d=file={lut}")
    wheels = [c.get(k) or [0, 0, 0] for k in ("lift", "gamma_wheel", "gain")]
    if any(any(w) for w in wheels):  # worked out as smooth curves: FFmpeg's colorbalance skips some greys
        channels = []
        for k, name in enumerate(("red", "green", "blue")):
            lift, gamma, gain = (w[k] for w in wheels)
            pts = []
            for i in range(11):
                x = i / 10
                y = max(0.0, x * (1 + gain * 0.5) + lift * 0.25 * (1 - x))
                pts.append(f"{n(x)}/{n(min(1.0, y ** (2 ** -gamma)))}")
            channels.append(f"{name}='{' '.join(pts)}'")
        out.append("curves=" + ":".join(channels) + ":interp=pchip")
    if c.get("curves"):
        out.append("curves=" + ":".join(f"{k}='{' '.join(f'{n(x)}/{n(y)}' for x, y in pts)}'" for k, pts in c["curves"].items()) + ":interp=pchip")
    for q in c.get("isolate") or []:
        out.append(f"huesaturation=hue={n(q['hue'])}:saturation={n(q['saturation'])}:intensity={n(q['brightness'])}:colors={HUES[q['range']]}:strength=1")
    if c.get("vibrance"):
        out.append(f"vibrance=intensity={n(c['vibrance'])}")
    return out


def _volume_filter(keys: list[dict[str, Any]], T: str = "t") -> list[str]:
    """Volume drawn over time; small audio frames keep the moves smooth."""
    if not keys:
        return []
    return ["asetnsamples=n=240:p=0", f"volume='pow(10,({_ease_expr(keys, 'db', T)})/20)':eval=frame"]


def _shape_filters(a: dict[str, Any] | None) -> list[str]:
    """EQ, dynamics and pan for a clip, a sound or a bus."""
    if not a:
        return []
    out = [f"{k}=f={n(a[k])}" for k in ("highpass", "lowpass") if a.get(k)]
    if a.get("gate_db") is not None:
        out.append(f"agate=threshold={n(10 ** (a['gate_db'] / 20))}:ratio=4:range=0.06:attack=5:release=150")
    for b in a.get("eq", []):
        name = {"bell": "equalizer", "low_shelf": "lowshelf", "high_shelf": "highshelf"}[b["type"]]
        out.append(f"{name}=f={n(b['freq'])}:t=q:w={n(b['q'])}:g={n(b['gain'])}")
    if a.get("compress"):
        k = a["compress"]
        out.append(f"acompressor=threshold={n(-12 - 16 * k)}dB:ratio={n(1.5 + 4.5 * k)}:attack=8:release=140:makeup={n(10 ** (6 * k / 20))}")
    if a.get("pan"):
        v = a["pan"]
        out.append(f"pan=stereo|c0={n(min(1, 1 - v))}*c0|c1={n(min(1, 1 + v))}*c1")
    if a.get("pitch"):
        out.append(f"rubberband=pitch={n(2 ** (a['pitch'] / 12))}")
    return out


def _effect_filters(e: dict[str, Any], scale: float) -> list[str]:
    out = []
    if e.get("flip_h"):
        out.append("hflip")
    if e.get("blur"):
        out.append(f"gblur=sigma={n(e['blur'] * scale)}")
    if e.get("sharpen"):
        out.append(f"unsharp=5:5:{n(e['sharpen'])}")
    if e.get("grayscale"):
        out.append("hue=s=0")
    if e.get("rgb_split"):
        px = max(1, round(e["rgb_split"] * scale))
        out.append(f"format=gbrp,rgbashift=rh={px}:bh=-{px},format=yuv420p")
    if e.get("vignette"):
        out.append("vignette=PI/5")
    if e.get("grain"):
        out.append(f"noise=alls={n(e['grain'])}:allf=t")
    return out


def _atempo(speed: float) -> list[str]:
    out = []
    while speed < 0.5:
        out.append("atempo=0.5")
        speed /= 0.5
    while speed > 2:
        out.append("atempo=2")
        speed /= 2
    return out + ([f"atempo={n(speed)}"] if abs(speed - 1) > 1e-6 else [])


TONEMAP = "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"


class Renderer:
    def __init__(self, doc: dict[str, Any], *, resolve: Callable[[str], Path], cache_dir: Path, prof: dict[str, Any],
                 cancel: threading.Event | None = None, progress: Progress = lambda m, p: None, proxy: Callable[[str], Path | None] = lambda m: None) -> None:
        doc = {**doc, **{track: [] for track in doc.get("hidden", [])}}
        self.doc, self.resolve, self.cache, self.prof, self.proxy = doc, resolve, cache_dir, prof, proxy
        self.cancel, self.progress = cancel, progress
        self.fps = fps_fraction(doc["output"]["fps"])
        self.W, self.H = prof["w"], prof["h"]
        self.scale = self.W / doc["output"]["width"]
        self.rows = layout(doc)
        if not self.rows:
            raise MediaError("The timeline is empty. Add a clip first.")
        self.frames = self.rows[-1]["start_frame"] + self.rows[-1]["frames"]
        self.total = float(self.frames / self.fps)
        self.stats = {"segments": len(self.rows), "segments_reused": 0}
        cache_dir.mkdir(parents=True, exist_ok=True)

    def run(self, args: list[str], cwd: Path, on_time: Callable[[float], None] | None = None) -> str:
        return run_ffmpeg(args, cwd=cwd, cancel=self.cancel, on_time=on_time)

    # ---- stage 1: one segment per clip
    def segment_key(self, row: dict[str, Any]) -> str:
        c = {k: v for k, v in row["clip"].items() if k not in ("id", "origin", "styled", "transition", "audio_lead", "audio_lag")}
        shas = [self.doc["media"][m]["sha256"] for m in (c.get("media_id"), c["color"].get("lut_media_id"), (c.get("audio_from") or {}).get("media_id")) if m]
        light = c["kind"] == "media" and self.proxy(c["media_id"]) is not None
        return _digest([RENDERER_VERSION, c, shas, light, row["frames"], str(self.fps), self.W, self.H,
                        self.doc["output"]["background"], self.prof["segment"]])

    def segment(self, row: dict[str, Any]) -> Path:
        c = row["clip"]
        out = self.cache / f"{self.segment_key(row)}.mkv"
        if out.is_file():
            self.stats["segments_reused"] += 1
            out.touch()
            return out
        media = self.doc["media"].get(c.get("media_id", ""))
        R = f"{self.fps.numerator}/{self.fps.denominator}"
        dur = float(row["frames"] / self.fps)
        bg = self.doc["output"]["background"].replace("#", "0x")
        W, H = self.W, self.H
        work = self.cache / f"work_{uuid.uuid4().hex[:8]}"
        work.mkdir()
        try:
            span = c["out"] - c["in"]
            # A little extra input so the last frame is never short; trim sets the exact length.
            seek = ["-ss", n(c["in"]), "-t", n(span if c["reverse"] else span + 0.5)]
            chain: list[str] = []
            if c["kind"] == "solid":
                inputs = ["-f", "lavfi", "-i", f"color=c={c['fill'].replace('#', '0x')}:s={W}x{H}:r={R}"]
            elif c["kind"] == "image":
                inputs = ["-loop", "1", "-framerate", R, *SAFE_INPUT, "-i", str(self.resolve(c["media_id"]))]
            elif c["kind"] == "freeze":
                src = str(self.resolve(c["media_id"]))
                tone = ["-vf", TONEMAP] if media.get("hdr") else []
                self.run(["-ss", n(min(c["at"], max(0, media["duration"] - 0.1))), *SAFE_INPUT, "-i", src, *tone, "-frames:v", "1", "still.png"], work)
                inputs = ["-loop", "1", "-framerate", R, "-i", "still.png"]
            else:
                small = self.proxy(c["media_id"])
                if small:
                    media = {**media, **probe(small), "hdr": False}
                src = str(small or self.resolve(c["media_id"]))
                inputs = [*seek, *SAFE_INPUT, "-i", src]
                if media.get("hdr"):
                    chain.append(TONEMAP)
                if c["stabilize"]:
                    self.run([*inputs, "-map", "0:v:0", "-vf", "vidstabdetect=shakiness=6:accuracy=12:result=shake.trf", "-f", "null", "-"], work)
                    chain.append("vidstabtransform=input=shake.trf:smoothing=20:optzoom=1:interpol=bicubic,unsharp=5:5:0.4")
                if c["reverse"]:
                    chain.append("reverse")
                chain.append(f"setpts=(PTS-STARTPTS)/{n(c['speed'])}" if c["reverse"] else f"setpts=PTS/{n(c['speed'])}")
                if c["smooth_slowmo"] and c["speed"] < 1:
                    chain.append(f"minterpolate=fps={R}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir")
                chain.append(f"fps=fps={R}:start_time=0")
            # Boxes are placed on the source picture, before any cropping, so what they hide stays hidden in every shape.
            for i, g in enumerate(c["blur_regions"]):
                pw, ph = (media["width"], media["height"]) if media else (W, H)
                gw, gh = max(8, int(g["w"] * pw / 2) * 2), max(8, int(g["h"] * ph / 2) * 2)
                gx, gy = max(0, min(pw - gw, int(g["x"] * pw / 2) * 2)), max(0, min(ph - gh, int(g["y"] * ph / 2) * 2))
                stop = dur if g["end"] is None else g["end"]
                on, how = f"enable='between(t,{n(g['start'])},{n(stop)})'", g.get("style", "blur")
                if how == "erase":  # rebuilt from its surroundings, so it needs a pixel of them on every side
                    gx, gy = max(2, min(pw - gw - 2, gx)), max(2, min(ph - gh - 2, gy))
                    chain.append(f"format=yuv420p,delogo=x={gx}:y={gy}:w={min(gw, pw - gx - 2)}:h={min(gh, ph - gy - 2)}:{on}")
                    continue
                cell = max(4, min(gw, gh) // 7)
                hide = {"blur": f"gblur=sigma={n(max(6, min(gw, gh) / 5))}", "solid": "drawbox=color=black:t=fill",
                        "pixelate": f"scale={max(2, gw // cell)}:{max(2, gh // cell)}:flags=area,scale={gw}:{gh}:flags=neighbor"}[how]
                at, to = f"{gx}:{gy}", f"{gx}:{gy}"
                if g.get("path"):
                    px, py = self.track_exprs({**c, "track": g["path"]}, dur, "linear")
                    at = f"x='clip(({px})*iw-{gw // 2},0,iw-{gw})':y='clip(({py})*ih-{gh // 2},0,ih-{gh})'"
                    to = f"x='clip(({px})*W-{gw // 2},0,W-{gw})':y='clip(({py})*H-{gh // 2},0,H-{gh})'"
                chain.append(f"format=yuv420p,split[ra{i}][rb{i}];[rb{i}]crop={gw}:{gh}:{at},{hide}[rc{i}];[ra{i}][rc{i}]overlay={to}:{on}")
            if c["kind"] != "solid":
                fx, fy = n(c["focus_x"]), n(c["focus_y"])
                flags = "flags=lanczos:out_color_matrix=bt709:out_range=tv"
                fill = (f"scale={W}:{H}:force_original_aspect_ratio=increase:force_divisible_by=2:{flags},"
                        f"crop={W}:{H}:(iw-{W})*{fx}:(ih-{H})*{fy}")
                if c.get("track") and c["fit"] == "cover" and c["kind"] == "media":
                    px, py = self.track_exprs(c, dur)
                    fill = (f"scale={W}:{H}:force_original_aspect_ratio=increase:force_divisible_by=2:{flags},"
                            f"crop={W}:{H}:x='clip(({px})*iw-{W}/2,0,iw-{W})':y='clip(({py})*ih-{H}/2,0,ih-{H})'")
                inside = f"scale={W}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2:{flags}"
                if c["fit"] == "cover":
                    chain.append(fill)
                elif c["fit"] == "contain":
                    chain.append(f"{inside},pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color={bg}")
                else:
                    chain.append(f"split[bga][fga];[bga]{fill},gblur=sigma={n(40 * self.scale)},eq=brightness=-0.08[bgb];"
                                 f"[fga]{inside}[fgb];[bgb][fgb]overlay=(W-w)/2:(H-h)/2")
            chain.append("setsar=1,format=yuv420p")
            lut = None
            if c["color"].get("lut_media_id"):
                lut = "grade.cube"
                shutil.copyfile(self.resolve(c["color"]["lut_media_id"]), work / lut)
            chain += _color_filters(c["color"], lut)
            if c["zoom"]:
                chain.append("format=yuv420p," + _zoom_filter(c["zoom"], self.fps))
            chain += _effect_filters(c["effects"], self.scale)
            chain += effects.build(c.get("fx") or [], W, H, float(self.fps), work)
            if c["fade_in"] > 0:
                chain.append(f"fade=t=in:st=0:d={n(min(c['fade_in'], dur))}")
            if c["fade_out"] > 0:
                d = min(c["fade_out"], dur)
                chain.append(f"fade=t=out:st={n(dur - d)}:d={n(d)}")
            chain.append(f"tpad=stop_mode=clone:stop=-1,trim=end_frame={row['frames']},setpts=N/({R})/TB,format=yuv420p,"
                         # Every segment must look the same to FFmpeg: any difference at a hard cut restarts its
                         # filters, which would drop everything after the cut.
                         "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709:chroma_location=left")
            graph = "[0:v:0]" + ",".join(chain) + "[v]"

            samples = round(row["frames"] / self.fps * SR)
            other = c.get("audio_from") if c["kind"] == "media" else None
            source, has_sound = "0:a:0", c["kind"] == "media" and media["has_audio"]
            lead = 0.0
            if other:
                sound, begin = self.doc["media"][other["media_id"]], c["in"] + other["offset"]
                has_sound = begin < sound["duration"] and begin + span > 0
                if has_sound:
                    lead = max(0.0, -begin)
                    inputs = [*inputs, "-ss", n(max(0.0, begin)), "-t", n(span - lead if c["reverse"] else span - lead + 0.5), *SAFE_INPUT, "-i", str(self.resolve(other["media_id"]))]
                    source = "1:a:0"
            if has_sound and not c["muted"]:
                a = ["aresample=async=1:first_pts=0", AFMT]
                if lead:
                    a.append(f"adelay={round(lead * 1000)}:all=1")
                if other and c["reverse"]:  # pad first, or a short recording would reverse out of place
                    a.append(f"apad,atrim=end_sample={round(span * SR)}")
                if c["reverse"]:
                    a.append("areverse")
                a += _atempo(c["speed"])
                if c["clean_voice"]:
                    a += ["highpass=f=80", "afftdn=nr=12:nf=-35:tn=1", "equalizer=f=250:t=q:w=1:g=-2", "equalizer=f=3500:t=q:w=1:g=2",
                          "deesser", "acompressor=threshold=-20dB:ratio=3:attack=8:release=160:makeup=2"]
                a += _shape_filters(c.get("shape"))
                if c["volume_db"]:
                    a.append(f"volume={n(c['volume_db'])}dB")
                a += _volume_filter(c.get("volume_keys") or [])
                # Always at least an 8 ms fade at each edge: inaudible, but stops clicks on hard cuts.
                fi, fo = max(0.008, min(c["fade_in"], dur)), max(0.008, min(c["fade_out"], dur))
                a += [AFMT, f"apad,atrim=end_sample={samples}", f"afade=t=in:d={n(fi)}", f"afade=t=out:st={n(max(0, dur - fo))}:d={n(fo)}"]
                graph += f";[{source}]" + ",".join(a) + "[a]"
            else:
                graph += f";anullsrc=r={SR}:cl=stereo,atrim=end_sample={samples},{AFMT}[a]"
            (work / "graph.txt").write_text(graph, encoding="utf-8")
            self.run([*inputs, "-/filter_complex", "graph.txt", "-map", "[v]", "-map", "[a]", "-c:v", "libx264", *self.prof["segment"],
                      "-bf", "0", "-g", "30", "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                      "-color_range", "tv", "-c:a", "pcm_s16le", "seg.mkv"], work)
            ready = work / "seg.mkv"
            for k, fx in enumerate(f for f in c.get("fx") or [] if f["name"] == "code"):
                # After everything else, so code can never uncover what was blurred or hidden.
                from . import coded

                a, b = fx.get("start") or 0.0, min(dur, fx["end"] if fx.get("end") is not None else dur)
                if b <= a:
                    continue
                coded.shade_film(fx["code"], ready, work / f"code{k}.mkv", W, H, float(self.fps), row["frames"], {"amount": fx["amount"], "colors": fx.get("colors") or []}, a, b,
                                 ["-c:v", "libx264", *self.prof["segment"], "-bf", "0", "-g", "30"], cancel=self.cancel)
                ready = work / f"code{k}.mkv"
            ready.replace(out)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return out

    @staticmethod
    def track_exprs(c: dict[str, Any], dur: float, ease: str = "ease_in_out") -> tuple[str, str]:
        """Subject path as crop expressions; points are in source time, so they survive splits and speed changes."""
        pts = sorted(({"t": (c["out"] - q["t"] if c["reverse"] else q["t"] - c["in"]) / c["speed"], "x": q["x"], "y": q["y"], "ease": ease}
                      for q in c["track"]), key=lambda q: q["t"])
        first = max((i for i, q in enumerate(pts) if q["t"] <= 0), default=0)
        last = min((i for i, q in enumerate(pts) if q["t"] >= dur), default=len(pts) - 1)
        pts = pts[first:max(first, last) + 1]
        if len(pts) > 60:  # keeps the expression within what FFmpeg can parse
            step = len(pts) / 60
            pts = [pts[int(k * step)] for k in range(60)] + [pts[-1]]
        return _ease_expr(pts, "x", "t"), _ease_expr(pts, "y", "t")

    def _lanes(self, tasks: dict[Any, Callable[[], Path]], text: str, a: float, b: float) -> dict[Any, Path]:
        """Run tasks a few at a time; the first failure stops the rest."""
        done: dict[Any, Path] = {}
        self.progress(f"{text} 1 of {len(tasks)}", a)
        with ThreadPoolExecutor(LANES) as pool:
            jobs = {pool.submit(fn): key for key, fn in tasks.items()}
            try:
                for job in as_completed(jobs):
                    done[jobs[job]] = job.result()
                    self.progress(f"{text} {min(len(tasks), len(done) + 1)} of {len(tasks)}", a + (b - a) * len(done) / len(tasks))
            except BaseException:
                pool.shutdown(wait=True, cancel_futures=True)
                raise
        return done

    def segments(self, a: float, b: float) -> list[Path]:
        """Every clip, prepared side by side. Equal clips are made once."""
        keys = [self.segment_key(row) for row in self.rows]
        done = self._lanes({k: (lambda row=row: self.segment(row)) for k, row in zip(keys, self.rows)}, "Preparing clip", a, b)
        return [done[k] for k in keys]

    def prune_cache(self) -> None:
        """Keep the segment cache under its cap, oldest first, sparing segments this render needs."""
        needed = {f"{self.segment_key(r)}.mkv" for r in self.rows}
        files = sorted((f for f in self.cache.iterdir() if f.suffix in (".mkv", ".mp4")), key=lambda f: f.stat().st_mtime)
        size = sum(f.stat().st_size for f in files)
        for f in files:
            if size <= SEGMENT_CACHE_LIMIT:
                break
            if f.name not in needed:
                size -= f.stat().st_size
                f.unlink(missing_ok=True)

    # ---- stage 2 and 3: assemble
    def render(self, out: Path) -> dict[str, Any]:
        self.prune_cache()
        segs = self.segments(0, 60)
        work = self.cache / f"work_{uuid.uuid4().hex[:8]}"
        work.mkdir()
        try:
            groups, base_inputs = self._join(segs, work)
            self.progress("Mixing sound", 62)
            loudness = self.mix_audio(work, groups, base_inputs)
            self.progress("Compositing", 68)
            pieces = self._pieces() if "ext" not in self.prof else []
            if len(pieces) > 1:
                self._composite_pieces(work, segs, pieces, loudness["gain_db"])
            else:
                self.composite(work, groups, base_inputs, loudness["gain_db"])
            result = work / f"out.{self.prof.get('ext', 'mp4')}"
            info = probe(result)
            if abs(info["duration"] - self.total) > 0.15 or (info["width"], info["height"]) != (self.W, self.H) or not info["has_audio"]:
                raise MediaError(f"The render failed verification: expected {self.total:.2f}s {self.W}x{self.H}, got {info}.")
            out.parent.mkdir(parents=True, exist_ok=True)
            result.replace(out)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return {"duration": round(self.total, 3), "width": self.W, "height": self.H, "size_mb": round(out.stat().st_size / 1e6, 2), **self.stats}

    # ---- previews are put together from stretches, so a small edit redoes only the stretch it touches
    def _pieces(self) -> list[tuple[int, int]]:
        """Row ranges that start at a hard cut which no overlay, title or caption spans."""
        held = [(i["start"], i["start"] + i["duration"]) for i in self.doc["overlays"]] + [(i["start"], i["end"]) for i in [*self.doc["texts"], *self.doc["captions"], *self.doc.get("adjustments", [])]]
        out, first, half = [], 0, 0.5 / float(self.fps)
        for i, row in enumerate(self.rows):
            t = float(row["start_frame"] / self.fps)
            if i and not row["overlap"] and t - float(self.rows[first]["start_frame"] / self.fps) >= PIECE and self.total - t >= PIECE / 2 and not any(a < t - half and b > t + half for a, b in held):
                out.append((first, i))
                first = i
        return [*out, (first, len(self.rows))]

    def _piece(self, a: int, b: int, segs: list[Path]) -> Path:
        begin = float(self.rows[a]["start_frame"] / self.fps)
        end = float(self.rows[b]["start_frame"] / self.fps) if b < len(self.rows) else self.total
        half = 0.5 / float(self.fps)

        def near(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            out = []
            for it in items:
                if it["start"] < end - half and (it["end"] if "duration" not in it else it["start"] + it["duration"]) > begin + half:
                    it = {**it, "start": max(0.0, round(it["start"] - begin, 6)), **({"end": round(it["end"] - begin, 6)} if it.get("end") is not None else {})}
                    if it.get("words"):
                        it["words"] = [{**w, "start": round(w["start"] - begin, 6), "end": round(w["end"] - begin, 6)} for w in it["words"]]
                    out.append(it)
            return out
        part = {**self.doc, "clips": [r["clip"] for r in self.rows[a:b]], "audio": [], "hidden": [], "overlays": near(self.doc["overlays"]), "texts": near(self.doc["texts"]), "captions": near(self.doc["captions"]), "adjustments": near(self.doc.get("adjustments", []))}
        names = lambda items: [{k: v for k, v in i.items() if k not in ("id", "origin", "styled")} for i in items]  # noqa: E731
        shas = [self.doc["media"][m]["sha256"] for o in part["overlays"] for m in (o["media_id"], (o.get("color") or {}).get("lut_media_id")) if m]
        key = _digest([RENDERER_VERSION, "piece", [s.name for s in segs[a:b]], [r["clip"].get("transition") for r in self.rows[a:b]], *(names(part[k]) for k in ("overlays", "texts", "captions")), *([names(part["adjustments"])] if part["adjustments"] else []),
                       self.doc["caption_style"], self.doc["output"], shas, self.prof])
        out = self.cache / f"{key}.mp4"
        if out.is_file():
            out.touch()
            return out
        one = Renderer(part, resolve=self.resolve, cache_dir=self.cache, prof=self.prof, cancel=self.cancel, proxy=self.proxy)
        work = self.cache / f"work_{uuid.uuid4().hex[:8]}"
        work.mkdir()
        try:
            one.composite(work, *one._join(segs[a:b], work), None)
            (work / "out.mp4").replace(out)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return out

    def _composite_pieces(self, work: Path, segs: list[Path], pieces: list[tuple[int, int]], gain_db: float) -> None:
        done = self._lanes({p: (lambda p=p: self._piece(*p, segs)) for p in pieces}, "Compositing part", 68, 96)
        lines = ["ffconcat version 1.0"]
        for a, b in pieces:
            frames = (self.rows[b]["start_frame"] if b < len(self.rows) else self.frames) - self.rows[a]["start_frame"]
            lines += [f"file '{done[a, b].resolve().as_posix()}'", f"duration {float(frames / self.fps):.9f}"]
        (work / "pieces.ffconcat").write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.run(["-f", "concat", "-safe", "0", "-i", "pieces.ffconcat", "-i", "mix.wav", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", LIMIT.format(gain=n(gain_db)),
                  "-c:a", "aac", "-b:a", "256k", "-ar", str(SR), "-movflags", "+faststart", "out.mp4"], work)

    def _join(self, segs: list[Path], work: Path) -> tuple[list[list[int]], list[str]]:
        # Clips joined by hard cuts are read as one input, so hundreds of cuts stay cheap.
        groups: list[list[int]] = []
        for i, row in enumerate(self.rows):
            if i and not row["overlap"]:
                groups[-1].append(i)
            else:
                groups.append([i])
        base_inputs: list[str] = []
        for g, members in enumerate(groups):
            lines = ["ffconcat version 1.0"]
            for i in members:
                lines += [f"file '{segs[i].resolve().as_posix()}'".replace("\\", "/"), f"duration {float(self.rows[i]['frames'] / self.fps):.9f}"]
            text = "\n".join(lines) + "\n"
            (work / f"g{g}.ffconcat").write_text(text, encoding="utf-8")
            base_inputs += ["-f", "concat", "-safe", "0", "-i", f"g{g}.ffconcat"]
        return groups, base_inputs

    def stems(self, folder: Path) -> list[Path]:
        """Speech, music and effects as separate, equally long 24-bit files that add up to the mix."""
        self.prune_cache()
        segs = self.segments(0, 40)
        work = self.cache / f"work_{uuid.uuid4().hex[:8]}"
        work.mkdir()
        try:
            groups, base_inputs = self._join(segs, work)
            gain = self.mix_audio(work, groups, base_inputs)["gain_db"]
            folder.mkdir(parents=True, exist_ok=True)
            out = []
            for k, name in enumerate(("speech", "music", "effects")):
                self.progress(f"Writing the {name} stem", 40 + 20 * k)
                self.mix_audio(work, groups, base_inputs, only=name)
                self.run(["-i", "mix.wav", "-af", f"volume={n(gain)}dB", "-c:a", "pcm_s24le", "stem.wav"], work)
                out.append((work / "stem.wav").replace(folder / f"{name}.wav"))
            return out
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def sound(self, out: Path, codec: list[str]) -> None:
        """Only the finished mix, at the same loudness and ceiling as in the film."""
        work = self.cache / f"work_{uuid.uuid4().hex[:8]}"
        work.mkdir()
        try:
            segs = self.segments(0, 70)
            gain = self.mix_audio(work, *self._join(segs, work))["gain_db"]
            self.run(["-i", "mix.wav", "-af", LIMIT.format(gain=n(gain)), *codec, str(out)], work)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def mix_audio(self, work: Path, groups: list[list[int]], base_inputs: list[str], only: str | None = None) -> dict[str, float]:
        """Mix every bus and measure the result. only: leave just one bus sounding (for stems)."""
        total_samples = round(self.frames / self.fps * SR)
        graph, inputs = [], list(base_inputs)
        for g, members in enumerate(groups):
            count = round(sum(self.rows[i]["frames"] for i in members) / self.fps * SR)
            graph.append(f"[{g}:a]asetpts=N/SR/TB,{AFMT},apad,atrim=end_sample={count}[ga{g}]")
        label = "ga0"
        for g in range(1, len(groups)):
            overlap = float(self.rows[groups[g][0]]["overlap"] / self.fps)
            graph.append(f"[{label}][ga{g}]acrossfade=d={overlap:.6f}:c1=qsin:c2=qsin[gx{g}]")
            label = f"gx{g}"
        buses = self.doc["master"].get("buses", {})
        speech, effects, music = [label], [], []
        duck_any = False
        index = len(groups)
        # J-cuts and L-cuts: one clip's own sound plays over its neighbour's picture, in place of the neighbour's sound.
        hushed: list[tuple[float, float]] = []
        steady: list[str] = []  # music that does not dip under speech
        for row in self.rows:
            c = row["clip"]
            if c["kind"] != "media" or c["muted"] or not (c.get("audio_lead") or c.get("audio_lag")):
                continue
            other = c.get("audio_from")
            source, shift = (other["media_id"], other["offset"]) if other else (c["media_id"], 0.0)
            if not self.doc["media"][source]["has_audio"]:
                continue
            for length, at, begin in ((c.get("audio_lead") or 0, row["start"] - (c.get("audio_lead") or 0), c["in"] - (c.get("audio_lead") or 0) * c["speed"]),
                                      (c.get("audio_lag") or 0, row["end"], c["out"])):
                length = min(length, self.total - at)
                if length <= 0.01 or at < 0:
                    continue
                hushed.append((at, at + length))
                inputs += ["-ss", n(max(0.0, begin + shift)), "-t", n(length * c["speed"] + 0.2), *SAFE_INPUT, "-i", str(self.resolve(source))]
                f = ["aresample=async=1:first_pts=0", AFMT, *_atempo(c["speed"]), *_shape_filters(c.get("shape")), f"atrim=end={n(length)}", "asetpts=PTS-STARTPTS",
                     f"volume={n(c['volume_db'])}dB", f"afade=t=in:d={n(min(0.03, length / 2))}", f"afade=t=out:st={n(max(0, length - 0.01))}:d=0.01", f"adelay={round(at * 1000)}:all=1", AFMT]
                graph.append(f"[{index}:a:0]{','.join(f)}[s{index}]")
                speech.append(f"s{index}")
                index += 1
        if hushed:
            graph.append(f"[{label}]asetnsamples=n=240:p=0,volume=0:enable='{'+'.join(f'between(t,{n(a)},{n(b)})' for a, b in hushed)}'[hushed]")
            speech[0] = "hushed"
        for it in self.doc["audio"] + [o for o in self.doc["overlays"] if not o["muted"]]:
            media = self.doc["media"][it["media_id"]]
            if it["start"] >= self.total or not media["has_audio"]:
                continue
            loop, speed = it.get("loop", False), it.get("speed", 1.0)
            natural = float("inf") if loop else (media["duration"] - it["in"]) / speed
            stop = it.get("end") or (it["start"] + it["duration"] if "duration" in it else float("inf"))
            length = min(natural, stop - it["start"], self.total - it["start"])
            if length <= 0.01:
                continue
            f = ["aresample=async=1:first_pts=0", AFMT]
            if loop:  # loop the trimmed part itself, so the music restarts from `in`
                f += [f"atrim=start={n(it['in'])}" + (f":end={n(it['loop_out'])}" if it.get("loop_out") else ""), "asetpts=PTS-STARTPTS", f"aloop=loop=-1:size={round(((it.get('loop_out') or media['duration']) - it['in']) * SR)}"]
                inputs += [*SAFE_INPUT, "-i", str(self.resolve(it["media_id"]))]
            else:
                inputs += ["-ss", n(it["in"]), "-t", n(length * speed + 0.2), *SAFE_INPUT, "-i", str(self.resolve(it["media_id"]))]
            f += [*_atempo(speed), f"atrim=end={n(length)}", "asetpts=PTS-STARTPTS", *_shape_filters(it.get("shape")), f"volume={n(it['volume_db'])}dB", *_volume_filter(it.get("volume_keys") or [])]
            fi, fo = max(0.005, min(it["fade_in"], length / 2)), max(0.005, min(it["fade_out"], length / 2))
            f += [f"afade=t=in:d={n(fi)}", f"afade=t=out:st={n(length - fo)}:d={n(fo)}", f"adelay={round(it['start'] * 1000)}:all=1", AFMT]
            graph.append(f"[{index}:a:0]{','.join(f)}[s{index}]")
            if it.get("duck") or it.get("role") == "bgm":
                duck_any = duck_any or bool(it.get("duck"))
                (music if it.get("duck") else steady).append(f"s{index}")
            elif it.get("role") == "voiceover":
                speech.append(f"s{index}")
            else:
                effects.append(f"s{index}")
            index += 1

        def bus(labels: list[str], name: str) -> str:
            graph.append("".join(f"[{x}]" for x in labels) + f"amix=inputs={len(labels)}:normalize=0:duration=longest,apad,atrim=end_sample={total_samples}[{name}]")
            return name

        def fader(label: str, name: str) -> str:
            """Bus EQ, dynamics and level."""
            b = buses.get(name, {})
            silent = b.get("muted") or (only and only != name)
            chain = _shape_filters(b) + ([f"volume={n(b['volume_db'])}dB"] if b.get("volume_db") else []) + (["volume=0"] if silent else [])
            if not chain:
                return label
            graph.append(f"[{label}]{','.join(chain)},{AFMT}[{name}_bus]")
            return f"{name}_bus"

        parts, tune = [bus(speech, "speech")], []
        if duck_any:
            bus(music, "music")
            duck = self.doc["master"]["duck_db"]
            # Dip music to a fixed depth: the wet path is fully keyed by speech, the dry path sets the floor.
            # The key is gated, so room noise does not trigger it, then boosted, so quiet speech dips music fully too.
            floor = 10 ** (-duck / 20)
            graph.append("[speech]asplit[speech_out][k]")
            graph.append("[k]agate=threshold=0.01:ratio=9:range=0.001:attack=5:release=200,volume=24dB[key]")
            graph.append("[music]asplit[mwet][mdry]")
            graph.append("[mwet][key]sidechaincompress=threshold=0.03:ratio=20:attack=60:release=700:knee=4[mducked]")
            graph.append(f"[mducked]volume={n(1 - floor)}[mw]")
            graph.append(f"[mdry]volume={n(floor)}[md]")
            graph.append("[mw][md]amix=inputs=2:normalize=0[musicd]")
            parts, tune = ["speech_out"], ["musicd"]
        tune += steady
        parts = [fader(parts[0], "speech")]
        if tune:
            parts.append(fader(bus(tune, "tune") if len(tune) > 1 else tune[0], "music"))
        if effects:
            parts.append(fader(bus(effects, "fx"), "effects"))
        master = buses.get("master", {})
        finish = _shape_filters(master) + ([f"volume={n(master['volume_db'])}dB"] if master.get("volume_db") else []) + (["volume=0"] if master.get("muted") else [])
        graph.append("".join(f"[{x}]" for x in parts) + f"amix=inputs={len(parts)}:normalize=0:duration=longest,"
                     f"{''.join(x + ',' for x in finish)}apad,atrim=end_sample={total_samples},ebur128=peak=true:framelog=quiet[mix]")
        (work / "audio.txt").write_text(";\n".join(graph), encoding="utf-8")
        log = self.run([*inputs, "-/filter_complex", "audio.txt", "-map", "[mix]", "-c:a", "pcm_f32le", "mix.wav"], work)
        loud = parse_loudness(log)
        silent = loud["integrated_lufs"] <= -60
        gain = 0.0 if silent else max(-30.0, min(30.0, self.doc["master"]["target_lufs"] - loud["integrated_lufs"]))
        return {**loud, "gain_db": gain}

    def composite(self, work: Path, groups: list[list[int]], base_inputs: list[str], gain_db: float | None) -> None:
        """gain_db None: the picture only."""
        R = f"{self.fps.numerator}/{self.fps.denominator}"
        inputs, graph = list(base_inputs), []
        for g in range(len(groups)):
            graph.append(f"[{g}:v]setpts=N/({R})/TB,fps={R},settb=1/({R}),format=yuv420p[gv{g}]")
        label = "gv0"
        for g in range(1, len(groups)):
            row = self.rows[groups[g][0]]
            kind, length, begin = row["clip"]["transition"]["type"], float(row["overlap"] / self.fps), float(row["start_frame"] / self.fps)
            graph.append(f"[{label}][gv{g}]xfade=transition={effects.STYLED_JOINS.get(kind, kind)}:duration={length:.6f}:offset={begin:.6f}"
                         f"{effects.styled_join(kind, begin, length, self.W, self.H, f'join{g}', work)}[xv{g}]")
            label = f"xv{g}"
        index = len(groups)
        for it in sorted(self.doc["overlays"], key=lambda o: o["layer"]):
            if it["start"] >= self.total:
                continue
            media = self.doc["media"][it["media_id"]]
            length = min(it["duration"], self.total - it["start"])
            path = str(self.resolve(it["media_id"]))
            f = []
            if media["kind"] == "image":
                inputs += ["-loop", "1", "-framerate", R, "-t", n(length), *SAFE_INPUT, "-i", path]
            else:
                inputs += ["-ss", n(it["in"]), "-t", n(length * it["speed"] + 0.1), *SAFE_INPUT, "-i", path]
                if media.get("hdr"):
                    f.append(TONEMAP)
                f.append(f"setpts=PTS/{n(it['speed'])},fps=fps={R}:start_time=0")
            ow = self.W if it["fullscreen"] else max(2, round(self.W * it["width"] / 2) * 2)
            cut = it.get("crop") or {"left": 0, "top": 0, "right": 0, "bottom": 0}
            part = (1 - cut["left"] - cut["right"], 1 - cut["top"] - cut["bottom"])
            if it.get("crop"):
                f.append(f"crop=iw*{n(part[0])}:ih*{n(part[1])}:iw*{n(cut['left'])}:ih*{n(cut['top'])}")
            oh = self.H if it["fullscreen"] else max(2, round(ow * (media["height"] * part[1]) / (media["width"] * part[0]) / 2) * 2)
            if it["fullscreen"]:
                f.append(f"scale={ow}:{oh}:force_original_aspect_ratio=increase:force_divisible_by=2:flags=lanczos,crop={ow}:{oh}")
            else:
                f.append(f"scale={ow}:{oh}:flags=lanczos")
            f.append("setsar=1")
            if it.get("color"):
                lut = None
                if it["color"].get("lut_media_id"):
                    lut = f"grade{index}.cube"
                    shutil.copyfile(self.resolve(it["color"]["lut_media_id"]), work / lut)
                f += _color_filters(it["color"], lut)
            if it["chroma_key"]:
                f.append(f"chromakey=color={it['chroma_key'].replace('#', '0x')}:similarity={n(it['chroma_similarity'])}:blend=0.06,despill=type={_despill(it['chroma_key'])}")
            f.append("format=yuva420p")
            f += effects.build(it.get("fx") or [], ow, oh, float(self.fps), work, f"of{index}_", alpha=True)
            if it.get("corners"):
                # Pinned on a slightly larger clear canvas, so what lies outside the corners is see-through.
                pts = [v for q in (it["corners"][i] for i in (0, 1, 3, 2)) for v in (f"{n(q[0] * ow + 4)}", f"{n(q[1] * oh + 4)}")]
                f.append(f"format=yuva444p,pad={ow + 8}:{oh + 8}:4:4:color=black@0,perspective=" + ":".join(f"{k}={v}" for k, v in zip(("x0", "y0", "x1", "y1", "x2", "y2", "x3", "y3"), pts)) +
                         f":sense=destination:interpolation=linear,crop={ow}:{oh}:4:4,format=yuva420p")
            keys = it.get("keys") or []
            if it["opacity"] < 1 and not keys:
                f.append(f"colorchannelmixer=aa={n(it['opacity'])}")
            used, feed = 1, f"[{index}:v:0]"
            if it.get("mask"):
                _draw_mask(it["mask"], ow, oh, work / f"mask{index}.png")
                inputs += ["-loop", "1", "-framerate", R, "-i", f"mask{index}.png"]
                graph.append(f"{feed}{','.join(f)},split[ma{index}][mb{index}];[mb{index}]alphaextract[mc{index}];"
                             f"[{index + 1}:v:0]format=gray,setsar=1[md{index}];[mc{index}][md{index}]blend=all_mode=multiply:shortest=1[me{index}];"
                             f"[ma{index}][me{index}]alphamerge[mf{index}]")
                used, feed, f = 2, f"[mf{index}]", []
            if it["rotation"] and not keys:
                f.append(f"rotate=a={n(it['rotation'])}*PI/180:ow=rotw({n(it['rotation'])}*PI/180):oh=roth({n(it['rotation'])}*PI/180):c=none")
            if it["fade_in"] > 0:
                f.append(f"fade=t=in:st=0:d={n(min(it['fade_in'], length))}:alpha=1")
            if it["fade_out"] > 0:
                d = min(it["fade_out"], length)
                f.append(f"fade=t=out:st={n(length - d)}:d={n(d)}:alpha=1")
            f.append(f"trim=duration={n(length)},setpts=PTS-STARTPTS+{n(it['start'])}/TB")
            x, y = n(it["x"]), n(it["y"])
            if keys:
                T = f"(t-{n(it['start'])})"
                if any(k["opacity"] < 1 for k in keys):
                    rate = float(self.fps)
                    (work / f"fade{index}.cmd").write_text("".join(
                        f"{it['start'] + k / rate:.4f} colorchannelmixer@o{index} aa {max(0.0, min(1.0, key_value(keys, 'opacity', k / rate))):.4f};\n" for k in range(int(length * rate) + 1)), encoding="utf-8")
                    f.append(f"sendcmd=f=fade{index}.cmd,colorchannelmixer@o{index}=aa={n(min(1, keys[0]['opacity']))}")
                if any(k["rotation"] for k in keys):
                    f.append(f"rotate=a='({_ease_expr(keys, 'rotation', T)})*PI/180':ow='hypot(iw,ih)':oh=ow:c=none")
                if any(abs(k["scale"] - 1) > 1e-6 for k in keys):
                    size = f"max(0.005,{_ease_expr(keys, 'scale', T)})"
                    f.append(f"scale=w='max(2,iw*{size})':h='max(2,ih*{size})':eval=frame:flags=bicubic")
                x, y = f"({_ease_expr(keys, 'x', T)})", f"({_ease_expr(keys, 'y', T)})"
            graph.append(f"{feed}{','.join(f)}[o{index}]")
            pos = "0:0" if it["fullscreen"] else f"x='W*{x}-w/2':y='H*{y}-h/2'"
            when = f"eof_action=pass:enable='between(t,{n(it['start'])},{n(it['start'] + length)})'"
            if it.get("blend", "normal") != "normal":
                # Blend on a full-size copy, then show that copy only where the overlay is.
                graph.append(f"[{label}]split=3[ba{index}][bb{index}][bt{index}];[bt{index}]format=yuva420p,colorchannelmixer=aa=0[bz{index}];"
                             f"[bz{index}][o{index}]overlay={pos}:{when}:format=auto,split[bo{index}][bp{index}];[bp{index}]alphaextract[bm{index}];"
                             f"[bo{index}]format=gbrp[bq{index}];[bb{index}]format=gbrp[br{index}];[bq{index}][br{index}]blend=all_mode={it['blend']},format=yuv420p[bs{index}];"
                             f"[bs{index}][bm{index}]alphamerge[bv{index}];[ba{index}][bv{index}]overlay=0:0:{when}[c{index}]")
            else:
                graph.append(f"[{label}][o{index}]overlay={pos}:{when}[c{index}]")
            label = f"c{index}"
            index += used
        for k, q in enumerate(self.doc.get("adjustments", [])):
            if q["start"] >= self.total:
                continue
            lut = None
            if (q["color"] or {}).get("lut_media_id"):
                lut = f"layer{k}.cube"
                shutil.copyfile(self.resolve(q["color"]["lut_media_id"]), work / lut)
            chain = [*_color_filters(q["color"] or {}, lut), *effects.build(q["fx"], self.W, self.H, float(self.fps), work, f"layer{k}_")] or ["null"]
            length = q["end"] - q["start"]
            soft = min(q.get("fade") or 0, length / 2)
            fade = f",format=yuva420p,fade=t=in:st={n(q['start'])}:d={n(soft)}:alpha=1,fade=t=out:st={n(q['end'] - soft)}:d={n(soft)}:alpha=1" if soft else ",format=yuv420p"
            graph.append(f"[{label}]split[la{k}][lb{k}];[lb{k}]{','.join(chain)}{fade}[lc{k}];[la{k}][lc{k}]overlay=0:0:enable='between(t,{n(q['start'])},{n(q['end'] - 0.5 / float(self.fps))})'[layer{k}]")
            label = f"layer{k}"
        last = f"trim=end_frame={self.frames},format=yuv420p"
        if self.doc["texts"] or self.doc["captions"]:
            (work / "titles.ass").write_text(build_ass(self.doc), encoding="utf-8")
            last = "ass=titles.ass," + last
        graph.append(f"[{label}]{last}[v]")
        if gain_db is not None:  # limit at 4x sample rate so peaks between samples also stay under -1 dBTP
            graph.append(f"[{index}:a]{LIMIT.format(gain=n(gain_db))}[a]")
            inputs += ["-i", "mix.wav"]
        (work / "video.txt").write_text(";\n".join(graph), encoding="utf-8")
        tail = ["-map", "[v]", "-map", "[a]"] if gain_db is not None else ["-map", "[v]", "-bf", "0"]
        mux = ["-pix_fmt", self.prof.get("pix_fmt", "yuv420p"), "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
               "-r", R, *self.prof.get("audio", ["-c:a", "aac", "-b:a", "256k"]), "-ar", str(SR), "-movflags", "+faststart", f"out.{self.prof.get('ext', 'mp4')}"]
        tick = lambda t: self.progress("Compositing", 68 + 31 * min(1.0, t / self.total))  # noqa: E731
        cmd = [*inputs, "-/filter_complex", "video.txt", *tail]
        try:
            self.run([*cmd, *self.prof["final"], *mux], work, tick)
        except MediaError:
            if "nvenc" not in " ".join(self.prof["final"]):
                raise
            self.stats["encoder_note"] = "NVENC was not available; encoded on the CPU."
            self.progress("GPU encoder unavailable, using CPU", 68)
            codec = "libx265" if "hevc_nvenc" in self.prof["final"] else "libx264"
            self.run([*cmd, "-c:v", codec, "-preset", "medium", "-crf", "18", *mux], work, tick)


def key_value(keys: list[dict[str, Any]], name: str, t: float) -> float:
    """Value of an animated property at time t; the same curves as _ease_expr, worked out here."""
    keys = plain_keys(keys)
    if t <= keys[0]["t"]:
        return keys[0][name]
    for a, b in zip(keys, keys[1:]):
        if t < b["t"]:
            p = (t - a["t"]) / (b["t"] - a["t"])
            k = {"linear": p, "ease_in": p * p, "ease_out": 1 - (1 - p) ** 2, "ease_in_out": p * p * (3 - 2 * p), "hold": 0.0,
                 "expo_out": (1 - 2 ** (-10 * p)) * 1.000978, "overshoot": 1 + 2.70158 * (p - 1) ** 3 + 1.70158 * (p - 1) ** 2,
                 "spring": 1 - math.exp(-6.5 * p) * math.cos(15 * p), "bounce": 1 - abs(math.cos(11 * p)) * (1 - p) ** 1.6}[a["ease"]]
            return a[name] + (b[name] - a[name]) * k
    return keys[-1][name]


def _draw_mask(m: dict[str, Any], w: int, h: int, out: Path) -> None:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    big = Image.new("L", (w * 2, h * 2), 0)  # drawn double size for smooth edges
    draw = ImageDraw.Draw(big)
    box = [m["x"] * w * 2, m["y"] * h * 2, min(1, m["x"] + m["w"]) * w * 2 - 1, min(1, m["y"] + m["h"]) * h * 2 - 1]
    if m["shape"] == "ellipse":
        draw.ellipse(box, fill=255)
    elif m["shape"] == "polygon":
        draw.polygon([(x * w * 2, y * h * 2) for x, y in m["points"]], fill=255)
    elif m["shape"] == "rounded":
        draw.rounded_rectangle(box, radius=min(box[2] - box[0], box[3] - box[1]) * 0.12, fill=255)
    else:
        draw.rectangle(box, fill=255)
    img = big.resize((w, h), Image.LANCZOS)
    if m["feather"]:
        img = img.filter(ImageFilter.GaussianBlur(m["feather"] * min(w, h) / 2))
    (ImageChops.invert(img) if m["invert"] else img).save(out)


def _despill(color: str) -> str:
    return "blue" if int(color[5:7], 16) > int(color[3:5], 16) else "green"


# --------------------------------------------------------------------- titles and captions (libass)
def _ass_color(hex_color: str, alpha: int = 0) -> str:
    return f"&H{alpha:02X}{hex_color[5:7]}{hex_color[3:5]}{hex_color[1:3]}".upper().replace("&H", "&H")


def _ass_time(t: float) -> str:
    cs = max(0, round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _ass_text(text: str) -> str:
    """Plain text only: braces and backslashes would otherwise be read as libass commands."""
    return text.replace("\\", "\u29f5").replace("{", "(").replace("}", ")").replace("\r", "").replace("\n", "\\N")


def _motion(kind: str, x: int, y: int, W: int, H: int) -> str:
    return {
        "none": f"\\pos({x},{y})", "typewriter": f"\\pos({x},{y})",
        "fade": f"\\pos({x},{y})\\fad(300,300)",
        "pop": f"\\pos({x},{y})\\fad(60,80)\\fscx70\\fscy70\\t(0,130,\\fscx106\\fscy106)\\t(130,220,\\fscx100\\fscy100)",
        "slide_up": f"\\move({x},{y + H // 12},{x},{y},0,280)\\fad(180,200)",
        "slide_left": f"\\move({x - W // 8},{y},{x},{y},0,300)\\fad(180,200)",
        "blur_in": f"\\pos({x},{y})\\blur{H // 40}\\t(0,450,\\blur0)\\fad(300,200)",
    }.get(kind, f"\\pos({x},{y})\\fad(0,200)")


def _by_part(text: str, kind: str, length: float) -> str:
    """Text that appears letter by letter, word by word or line by line."""
    unit, how = kind.split("_")
    parts = list(text) if unit == "letter" else [w for w in re.split(r"(\s+)", text) if w] if unit == "word" else re.split(r"(\n)", text)
    count = sum(1 for p in parts if p.strip())
    gap, rise, out, k = min({"letter": 45, "word": 130, "line": 350}[unit], length * 600 / max(1, count)), {"letter": 140, "word": 180, "line": 350}[unit], [], 0
    for part in parts:
        if part.strip():
            a = round(k * gap)
            grow = f"\\fscy30\\t({a},{a + rise},\\fscy112)\\t({a + rise},{a + rise + 90},\\fscy100)" if how == "pop" else ""
            out.append(f"{{\\alpha&HFF&{grow}\\t({a},{a + rise},\\alpha&H00&)}}")
            k += 1
        out.append(_ass_text(part))
    return "".join(out)


def build_ass(doc: dict[str, Any]) -> str:
    W, H = doc["output"]["width"], doc["output"]["height"]
    styles, events = [], []

    def style(name: str, s: dict[str, Any]) -> None:
        box = s.get("box")
        size = round(s["size"] * H)
        edge = round(size * 0.28) if box else max(0, round(s["stroke_width"] * H, 1))
        outline = _ass_color(s.get("box_color", "#101418"), 0x28) if box else _ass_color(s["stroke"])
        align = {"left": 4, "center": 5, "right": 6}[s.get("align", "center")]
        margin = round(W * 0.05)
        styles.append(f"Style: {name},{s['font']},{size},{_ass_color(s['color'])},{_ass_color(s['color'])},{outline},"
                      f"&H80000000,0,0,0,0,100,100,0,0,{3 if box else 1},{edge},{0 if box else 1},{align},{margin},{margin},0,1")

    def event(layer: int, a: float, b: float, name: str, tags: str, text: str) -> None:
        if b - a >= 0.01:
            events.append(f"Dialogue: {layer},{_ass_time(a)},{_ass_time(b)},{name},,0,0,0,,{{{tags}}}{text}")

    for i, t in enumerate(doc["texts"]):
        style(f"T{i}", t)
        x, y = round(t["x"] * W), round(t["y"] * H)
        tags = _motion(t["animation"], x, y, W, H)
        if t.get("keys"):
            fps = float(fps_fraction(doc["output"]["fps"]))
            count = max(1, round((t["end"] - t["start"]) * fps))
            last = None
            for k in range(count + 1):  # one line per frame, joined while nothing changes
                v = {q: key_value(t["keys"], q, k / fps) for q in ("x", "y", "scale", "opacity", "rotation")} if k < count else None
                tags_now = None if v is None else (f"\\pos({v['x'] * W:.1f},{v['y'] * H:.1f})\\fscx{v['scale'] * 100:.1f}\\fscy{v['scale'] * 100:.1f}"
                                                   f"\\frz{-v['rotation']:.2f}\\alpha&H{round(255 * (1 - max(0, min(1, v['opacity'])))):02X}&")
                if last is None or tags_now != last[1]:
                    if last:
                        event(5, t["start"] + last[0] / fps, t["start"] + k / fps, f"T{i}", last[1], _ass_text(t["text"]))
                    last = (k, tags_now)
        elif t["animation"] == "typewriter":
            span = min(0.05 * len(t["text"]), (t["end"] - t["start"]) * 0.6)
            step = span / max(1, len(t["text"]))
            body = "".join(f"{{\\alpha&HFF&\\t({round(k * step * 1000)},{round(k * step * 1000) + 1},\\alpha&H00&)}}{_ass_text(ch)}" for k, ch in enumerate(t["text"]))
            event(5, t["start"], t["end"], f"T{i}", tags, body)
        elif t["animation"].startswith(("letter_", "word_", "line_")):
            event(5, t["start"], t["end"], f"T{i}", tags, _by_part(t["text"], t["animation"], t["end"] - t["start"]))
        else:
            event(5, t["start"], t["end"], f"T{i}", tags, _ass_text(t["text"]))

    if doc["captions"]:
        s = doc["caption_style"]
        style("Cap", s)
        x, y = round(s["x"] * W), round(s["y"] * H)
        case = str.upper if s["uppercase"] else str
        on, off = _ass_color(s["highlight"]) + "&", _ass_color(s["color"]) + "&"
        for c in doc["captions"]:
            if not c.get("words"):
                event(8, c["start"], c["end"], "Cap", _motion(s["animation"], x, y, W, H), _ass_text(case(c["text"])))
                continue
            # One event per spoken word, each showing the whole card; only the first one animates in.
            words = c["words"]
            b = c["start"]
            for k, w in enumerate(words):
                a = b  # each word takes over exactly where the last one stopped, so two can never be drawn at once
                b = c["end"] if k == len(words) - 1 else min(max(a, words[k + 1]["start"]), c["end"])
                body = " ".join(f"{{\\1c{on}}}{_ass_text(case(v['text']))}{{\\1c{off}}}" if j == k else _ass_text(case(v["text"])) for j, v in enumerate(words))
                anim = s["animation"] if k == 0 else "none"
                tags = _motion(anim, x, y, W, H).replace("\\fad(60,80)", "\\fad(60,0)").replace(",300)", ",0)").replace(",200)", ",0)")
                event(8, a, b, "Cap", tags, body)
    return ("[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\nYCbCr Matrix: TV.709\n"
            f"PlayResX: {W}\nPlayResY: {H}\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            + "\n".join(styles) + "\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            + "\n".join(events) + "\n")


def build_srt(doc: dict[str, Any]) -> str:
    def ts(t: float) -> str:
        ms = max(0, round(t * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    return "\n".join(f"{i}\n{ts(c['start'])} --> {ts(c['end'])}\n{c['text']}\n" for i, c in enumerate(doc["captions"], 1))
