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
import shutil
import threading
import uuid
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable

from .document import fps_fraction, layout
from .media import SAFE_INPUT, MediaError, parse_loudness, probe, run_ffmpeg

RENDERER_VERSION = "4"
SR = 48000
AFMT = f"aformat=sample_fmts=fltp:sample_rates={SR}:channel_layouts=stereo"
SEGMENT_CACHE_LIMIT = 10 * 1024**3
Progress = Callable[[str, float | None], None]


def n(x: float) -> str:
    return f"{float(x):.6f}".rstrip("0").rstrip(".") or "0"


def _digest(data: Any) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:20]


def profile(doc: dict[str, Any], quality: str, encoder: str = "auto", codec: str = "h264") -> dict[str, Any]:
    """Frame size and encoder settings. preview = small and fast; export = full size."""
    w, h = doc["output"]["width"], doc["output"]["height"]
    if quality == "preview":
        k = min(1.0, 480 / min(w, h))
        return {"w": round(w * k / 2) * 2, "h": round(h * k / 2) * 2, "segment": ["-preset", "ultrafast", "-crf", "18"],
                "final": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"]}
    cpu = ["-c:v", "libx265", "-preset", "medium", "-crf", "20", "-tag:v", "hvc1"] if codec == "h265" else ["-c:v", "libx264", "-preset", "medium", "-crf", "17"]
    gpu = ["-c:v", "hevc_nvenc" if codec == "h265" else "h264_nvenc", "-preset", "p6", "-rc", "vbr", "-cq", "19", "-b:v", "0"]
    return {"w": w, "h": h, "segment": ["-preset", "veryfast", "-crf", "10"], "final": gpu if encoder == "nvenc" else cpu}


def render_key(doc: dict[str, Any], prof: dict[str, Any]) -> str:
    return _digest([RENDERER_VERSION, {k: v for k, v in doc.items() if k != "protected"}, prof])


# --------------------------------------------------------------------- video filters for one clip
def _ease_expr(frames: list[dict[str, Any]], key: str, T: str) -> str:
    """Piecewise eased expression for an animated value."""
    expr = n(frames[-1][key])
    for a, b in reversed(list(zip(frames, frames[1:]))):
        span = b["t"] - a["t"]
        if span <= 1e-6:
            continue
        p = f"clip(({T}-{n(a['t'])})/{n(span)},0,1)" if a["t"] >= 0 else f"clip(({T}+{n(-a['t'])})/{n(span)},0,1)"
        curve = {"linear": p, "ease_in": f"pow({p},2)", "ease_out": f"(1-pow(1-{p},2))",
                 "ease_in_out": f"(pow({p},2)*(3-2*{p}))", "hold": "0"}[a["ease"]]
        expr = f"if(lt({T},{n(b['t'])}),{n(a[key])}+({n(b[key] - a[key])})*{curve},{expr})"
    return expr


def _zoom_filter(frames: list[dict[str, Any]], fps: Fraction) -> str:
    """Animated camera using the perspective filter, whose sub-pixel sampling avoids zoompan's shake."""
    T = f"(on*{fps.denominator}/{fps.numerator})"
    z, cx, cy = (_ease_expr(frames, k, T) for k in ("scale", "x", "y"))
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
                 cancel: threading.Event | None = None, progress: Progress = lambda m, p: None) -> None:
        self.doc, self.resolve, self.cache, self.prof = doc, resolve, cache_dir, prof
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
        c = {k: v for k, v in row["clip"].items() if k not in ("id", "origin", "transition")}
        shas = [self.doc["media"][m]["sha256"] for m in (c.get("media_id"), c["color"].get("lut_media_id"), (c.get("audio_from") or {}).get("media_id")) if m]
        return _digest([RENDERER_VERSION, c, shas, row["frames"], str(self.fps), self.W, self.H,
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
                src = str(self.resolve(c["media_id"]))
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
                chain.append(f"format=yuv420p,split[ra{i}][rb{i}];[rb{i}]crop={gw}:{gh}:{gx}:{gy},gblur=sigma={n(max(6, min(gw, gh) / 5))}[rc{i}];"
                             f"[ra{i}][rc{i}]overlay={gx}:{gy}:enable='between(t,{n(g['start'])},{n(stop)})'")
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
                if c["volume_db"]:
                    a.append(f"volume={n(c['volume_db'])}dB")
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
            (work / "seg.mkv").replace(out)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return out

    @staticmethod
    def track_exprs(c: dict[str, Any], dur: float) -> tuple[str, str]:
        """Subject path as crop expressions; points are in source time, so they survive splits and speed changes."""
        pts = sorted(({"t": (c["out"] - q["t"] if c["reverse"] else q["t"] - c["in"]) / c["speed"], "x": q["x"], "y": q["y"], "ease": "ease_in_out"}
                      for q in c["track"]), key=lambda q: q["t"])
        first = max((i for i, q in enumerate(pts) if q["t"] <= 0), default=0)
        last = min((i for i, q in enumerate(pts) if q["t"] >= dur), default=len(pts) - 1)
        pts = pts[first:max(first, last) + 1]
        if len(pts) > 60:  # keeps the expression within what FFmpeg can parse
            step = len(pts) / 60
            pts = [pts[int(k * step)] for k in range(60)] + [pts[-1]]
        return _ease_expr(pts, "x", "t"), _ease_expr(pts, "y", "t")

    def prune_cache(self) -> None:
        """Keep the segment cache under its cap, oldest first, sparing segments this render needs."""
        needed = {f"{self.segment_key(r)}.mkv" for r in self.rows}
        files = sorted((f for f in self.cache.glob("*.mkv")), key=lambda f: f.stat().st_mtime)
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
        segs = []
        for i, row in enumerate(self.rows):
            self.progress(f"Rendering clip {i + 1} of {len(self.rows)}", 60 * i / len(self.rows))
            segs.append(self.segment(row))
        work = self.cache / f"work_{uuid.uuid4().hex[:8]}"
        work.mkdir()
        try:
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
            self.progress("Mixing sound", 62)
            loudness = self.mix_audio(work, groups, base_inputs)
            self.progress("Compositing", 68)
            self.composite(work, groups, base_inputs, loudness["gain_db"])
            result = work / "out.mp4"
            info = probe(result)
            if abs(info["duration"] - self.total) > 0.15 or (info["width"], info["height"]) != (self.W, self.H) or not info["has_audio"]:
                raise MediaError(f"The render failed verification: expected {self.total:.2f}s {self.W}x{self.H}, got {info}.")
            out.parent.mkdir(parents=True, exist_ok=True)
            result.replace(out)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return {"duration": round(self.total, 3), "width": self.W, "height": self.H, "size_mb": round(out.stat().st_size / 1e6, 2), **self.stats}

    def mix_audio(self, work: Path, groups: list[list[int]], base_inputs: list[str]) -> dict[str, float]:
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
        speech, effects, music = [label], [], []
        duck_any = False
        index = len(groups)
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
                f += [f"atrim=start={n(it['in'])}", "asetpts=PTS-STARTPTS", f"aloop=loop=-1:size={round((media['duration'] - it['in']) * SR)}"]
                inputs += [*SAFE_INPUT, "-i", str(self.resolve(it["media_id"]))]
            else:
                inputs += ["-ss", n(it["in"]), "-t", n(length * speed + 0.2), *SAFE_INPUT, "-i", str(self.resolve(it["media_id"]))]
            f += [*_atempo(speed), f"atrim=end={n(length)}", "asetpts=PTS-STARTPTS", f"volume={n(it['volume_db'])}dB"]
            fi, fo = max(0.005, min(it["fade_in"], length / 2)), max(0.005, min(it["fade_out"], length / 2))
            f += [f"afade=t=in:d={n(fi)}", f"afade=t=out:st={n(length - fo)}:d={n(fo)}", f"adelay={round(it['start'] * 1000)}:all=1", AFMT]
            graph.append(f"[{index}:a:0]{','.join(f)}[s{index}]")
            if it.get("duck"):
                duck_any = True
                music.append(f"s{index}")
            elif it.get("role") == "voiceover":
                speech.append(f"s{index}")
            else:
                effects.append(f"s{index}")
            index += 1

        def bus(labels: list[str], name: str) -> str:
            graph.append("".join(f"[{x}]" for x in labels) + f"amix=inputs={len(labels)}:normalize=0:duration=longest,apad,atrim=end_sample={total_samples}[{name}]")
            return name

        parts = [bus(speech, "speech")]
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
            parts = ["speech_out", "musicd"]
        graph.append("".join(f"[{x}]" for x in parts + effects) + f"amix=inputs={len(parts + effects)}:normalize=0:duration=longest,"
                     f"apad,atrim=end_sample={total_samples},ebur128=peak=true:framelog=quiet[mix]")
        (work / "audio.txt").write_text(";\n".join(graph), encoding="utf-8")
        log = self.run([*inputs, "-/filter_complex", "audio.txt", "-map", "[mix]", "-c:a", "pcm_f32le", "mix.wav"], work)
        loud = parse_loudness(log)
        silent = loud["integrated_lufs"] <= -60
        gain = 0.0 if silent else max(-30.0, min(30.0, self.doc["master"]["target_lufs"] - loud["integrated_lufs"]))
        return {**loud, "gain_db": gain}

    def composite(self, work: Path, groups: list[list[int]], base_inputs: list[str], gain_db: float) -> None:
        R = f"{self.fps.numerator}/{self.fps.denominator}"
        inputs, graph = list(base_inputs), []
        for g in range(len(groups)):
            graph.append(f"[{g}:v]setpts=N/({R})/TB,fps={R},settb=1/({R}),format=yuv420p[gv{g}]")
        label = "gv0"
        for g in range(1, len(groups)):
            row = self.rows[groups[g][0]]
            graph.append(f"[{label}][gv{g}]xfade=transition={row['clip']['transition']['type']}:"
                         f"duration={float(row['overlap'] / self.fps):.6f}:offset={float(row['start_frame'] / self.fps):.6f}[xv{g}]")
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
            if it["fullscreen"]:
                f.append(f"scale={self.W}:{self.H}:force_original_aspect_ratio=increase:force_divisible_by=2:flags=lanczos,crop={self.W}:{self.H}")
            else:
                f.append(f"scale={max(2, round(self.W * it['width'] / 2) * 2)}:-2:flags=lanczos")
            f.append("setsar=1")
            if it["chroma_key"]:
                f.append(f"chromakey=color={it['chroma_key'].replace('#', '0x')}:similarity={n(it['chroma_similarity'])}:blend=0.06,despill=type={_despill(it['chroma_key'])}")
            f.append("format=yuva420p")
            if it["opacity"] < 1:
                f.append(f"colorchannelmixer=aa={n(it['opacity'])}")
            if it["rotation"]:
                f.append(f"rotate=a={n(it['rotation'])}*PI/180:ow=rotw({n(it['rotation'])}*PI/180):oh=roth({n(it['rotation'])}*PI/180):c=none")
            if it["fade_in"] > 0:
                f.append(f"fade=t=in:st=0:d={n(min(it['fade_in'], length))}:alpha=1")
            if it["fade_out"] > 0:
                d = min(it["fade_out"], length)
                f.append(f"fade=t=out:st={n(length - d)}:d={n(d)}:alpha=1")
            f.append(f"trim=duration={n(length)},setpts=PTS-STARTPTS+{n(it['start'])}/TB")
            graph.append(f"[{index}:v:0]{','.join(f)}[o{index}]")
            pos = "0:0" if it["fullscreen"] else f"W*{n(it['x'])}-w/2:H*{n(it['y'])}-h/2"
            graph.append(f"[{label}][o{index}]overlay={pos}:eof_action=pass:enable='between(t,{n(it['start'])},{n(it['start'] + length)})'[c{index}]")
            label = f"c{index}"
            index += 1
        last = f"trim=end_frame={self.frames},format=yuv420p"
        if self.doc["texts"] or self.doc["captions"]:
            (work / "titles.ass").write_text(build_ass(self.doc), encoding="utf-8")
            last = "ass=titles.ass," + last
        graph.append(f"[{label}]{last}[v]")
        # Limit at 4x sample rate so peaks between samples also stay under -1 dBTP.
        graph.append(f"[{index}:a]volume={n(gain_db)}dB,aresample={SR * 4},alimiter=limit=0.84:attack=5:release=60:level=0,aresample={SR}[a]")
        inputs += ["-i", "mix.wav"]
        (work / "video.txt").write_text(";\n".join(graph), encoding="utf-8")
        tail = ["-map", "[v]", "-map", "[a]"]
        mux = ["-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
               "-r", R, "-c:a", "aac", "-b:a", "256k", "-ar", str(SR), "-movflags", "+faststart", "out.mp4"]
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
    }[kind]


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
        if t["animation"] == "typewriter":
            span = min(0.05 * len(t["text"]), (t["end"] - t["start"]) * 0.6)
            step = span / max(1, len(t["text"]))
            body = "".join(f"{{\\alpha&HFF&\\t({round(k * step * 1000)},{round(k * step * 1000) + 1},\\alpha&H00&)}}{_ass_text(ch)}" for k, ch in enumerate(t["text"]))
            event(5, t["start"], t["end"], f"T{i}", tags, body)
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
