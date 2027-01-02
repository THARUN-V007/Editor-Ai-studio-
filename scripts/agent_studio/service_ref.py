"""Directing: learning a style from a reference video, planning a kind of video, and judging the cut. Adds methods to Studio."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from . import document as D
from . import finishing as F
from . import media as M
from . import reference as R
from . import smart
from .formats import FORMATS
from .service import B, N, PID, S, Studio, ToolError, _d, _obj, _read, _sheet, _write, tool
from .service_code import _apply, _keep, _put
from .service_make import _made, _song, _sound
from .service_pro import WAIT, _words

NAME = {"type": "string", "pattern": "^[a-z0-9_]{1,40}$"}
PARTS = ("color", "camera", "captions", "music", "sounds")


def _folder(self: Studio) -> Path:
    return self.root / "assets" / "reference_styles"


def _style(self: Studio, name: str) -> dict[str, Any]:
    found = _read(_folder(self) / f"{name}.json") if re.fullmatch(r"[a-z0-9_]{1,40}", name) else None
    if found is None:
        raise ToolError(f"No reference style '{name}'. Known: {', '.join(sorted(p.stem for p in _folder(self).glob('*.json'))) or 'none yet'}. Make one with study_reference.")
    return found


@tool("edit", "LEARN FROM A REFERENCE VIDEO the human gave (import it first): pace, punch-ins, how often a new picture comes, colours, captions, music, tempo, sound effects. Saved under a name for every project. Look at the sheet it returns for framing, humour and graphics. Learn the craft; never copy its pictures, words or music.",
      _obj(["project_id", "media_id", "name"], project_id=PID, media_id=S, name=_d(NAME, "e.g. fast_tamil_vlog"), replace=_d(B, "Overwrite it", default=False), wait_seconds=WAIT))
def study_reference(self, access, project_id, media_id, name, replace=False, wait_seconds=45):
    m, path = self._media(project_id, media_id, "video")
    target = _folder(self) / f"{name}.json"
    old = _read(target)
    if old and not replace and old.get("sha256") != m["sha256"]:
        raise ToolError(f"There is another style called '{name}'. Choose a new name or pass replace=true.")

    def work(cancel, progress):
        found = self._cached(project_id, m, "reference1", lambda: R.study(path, m, cancel, progress))
        _write(target, {"sha256": m["sha256"], "by": access.name, **found})
        return {"style": name, "in_words": R.words(found), "numbers": {k: v for k, v in found.items() if k != "tones"}, "next": f"match_reference style={name}, then review_edit style={name}. If no picture came with this, call study_reference again to see the sheet; that is quick now."}
    res = self._job(project_id, "reference", "Studying the reference", f"{media_id}:{name}", work, wait_seconds)
    if res.get("state") == "completed":
        length = min(m["duration"], R.LONGEST)
        times = [length * (k + 0.5) / 12 for k in range(12)]
        res["_jpeg"] = _sheet([(f"{t:.1f}s", M.grab_frame(path, min(t, max(0, m["duration"] - 0.1)), 320)) for t in times])
    return res


def _mood(style: dict[str, Any]) -> str:
    fast, bpm = style["pace"]["cuts_per_minute"], (style.get("sound") or {}).get("tempo_bpm") or 100
    dark, color = style["picture"]["brightness"] < 0.33, style["picture"]["saturation"] > 0.4
    if fast > 22:
        return ("epic" if bpm > 115 else "hiphop") if dark else ("happy" if color else "upbeat")
    if fast > 9:
        return ("synthwave" if color else "tense") if dark else ("upbeat" if bpm > 105 else "corporate")
    return "cinematic" if dark else "lofi" if 70 <= bpm <= 95 and color else "calm"


@tool("edit", "EDIT LIKE THE REFERENCE, in one undo step: its colours, punch-ins at its pace, captions in its place and size, newly composed music in its tempo and mood, sound hits. Lists what is left to you.",
      _obj(["project_id", "style"], project_id=PID, style=_d(S, "Name given to study_reference"), parts={"type": "array", "items": {"type": "string", "enum": list(PARTS)}, "minItems": 1, "description": "Only these; all if omitted"},
           strength=_d(N, "Of the colours", default=0.6, minimum=0.1, maximum=1), wait_seconds=WAIT))
def match_reference(self, access, project_id, style, parts=None, strength=0.6, wait_seconds=45):
    like, parts = _style(self, style), set(parts or PARTS)
    start_rev, start = self.load(project_id)
    if not start["clips"]:
        raise ToolError("The timeline is empty. Make a first cut, for example with auto_edit, then match the style.")
    pace, sound = like["pace"], like.get("sound") or {}

    def work(cancel, progress):
        said, total, done, made = _words(self, project_id, start), D.duration(start), {}, {}
        if "music" in parts and sound.get("music") and total >= 5 and not any(a["role"] == "bgm" for a in start["audio"]):
            progress("Composing in its tempo", 10)
            mood, bpm = _mood(like), sound.get("tempo_bpm")
            mid, told = _song(self, project_id, access.name, mood, min(900.0, total), float(np.clip(bpm, 60, 170)) if bpm else None, 0.75 if pace["cuts_per_minute"] > 18 else 0.5, 1)
            made["music"], done["music"] = mid, {"mood": mood, "bpm": told["bpm"]}
        if "sounds" in parts and sound.get("hits_on_cuts_share", 0) > 0.25:
            made["hits"] = [_sound(self, project_id, access.name, k) for k in ("swish", "pop")]
        base, doc = self.load(project_id)
        if {k: v for k, v in doc.items() if k != "media"} != {k: v for k, v in start.items() if k != "media"}:
            raise ToolError("Someone edited the project meanwhile; nothing was overwritten. Run this again.")
        rows, ops = D.layout(doc), []
        if "color" in parts:
            goal = np.array(like["tones"], dtype=np.float32).T
            report = []
            with tempfile.TemporaryDirectory() as tmp:
                for k, mid in enumerate(dict.fromkeys(r["clip"]["media_id"] for r in rows if r["clip"].get("media_id"))):
                    progress("Matching its colours", 20 + 30 * k / len(rows))
                    m, mine = doc["media"][mid], [r["clip"] for r in rows if r["clip"].get("media_id") == mid]
                    spans = [(c["at"], c["at"]) if c["kind"] == "freeze" else (c["in"], c["out"]) for c in mine]
                    times = [0.0] if m["kind"] == "image" else [min(a + (b - a) * q, m["duration"] - 0.1) for a, b in spans[:: max(1, len(spans) // 4)][:4] for q in (0.25, 0.75)]
                    plain = F.rgb_samples(self.resolve(doc)(mid), times, [], Path(tmp), cancel)
                    curves = F.match_curves(plain, goal, strength)  # one grade per source, so its shots stay alike
                    report.append({"media_id": mid, "difference_before": F.difference(plain, goal)})
                    ops += [{"op": "set_grade", "target_id": c["id"], "curves": curves} for c in mine]
            done["color"] = report[:12]
        punches: list[float] = []
        if "camera" in parts and pace["cuts_per_minute"] > 4 and pace["punch_in_or_jump_share"] > 0.15 and said:
            every = float(np.clip(pace["typical_shot"], 1.8, 9))
            starts = [w["start"] for k, w in enumerate(said) if k == 0 or said[k - 1]["text"][-1:] in ".?!,।" or w["start"] - said[k - 1]["end"] > 0.3]
            for k, r in enumerate(rows):
                c, length = r["clip"], r["end"] - r["start"]
                if c["kind"] != "media" or c["zoom"] or length < 1.6 * every:
                    continue
                progress("Placing punch-ins", 50 + 20 * k / len(rows))
                x = 0.5 if c.get("track") else round(float(np.median(smart._slice(self._scan(project_id, doc, c["media_id"], cancel), "x", c["in"], c["out"]))), 3)
                keys, near, last = [{"t": 0, "scale": 1, "x": x, "y": 0.42, "ease": "hold"}], False, r["start"]
                for t in starts:
                    if r["start"] + 1 < t < r["end"] - 0.8 and t - last >= every * 0.85 and len(keys) < 55:
                        near, last = not near, t
                        keys.append({"t": round(t - r["start"], 3), "scale": 1.18 if near else 1.0, "x": x, "y": 0.42, "ease": "hold"})
                        punches.append(t)
                if len(keys) > 1:
                    ops.append({"op": "set_zoom", "clip_id": c["id"], "keyframes": keys})
            done["punch_ins"] = len(punches)
        if "captions" in parts and like.get("captions") and (said or doc["captions"]):
            tamil = any("\u0b80" <= ch <= "\u0bff" for w in said for ch in w["text"]) or any("\u0b80" <= ch <= "\u0bff" for c in doc["captions"] for ch in c["text"])
            if not doc["captions"]:
                ops.append({"op": "generate_captions", "words_per_card": 3 if pace["cuts_per_minute"] > 18 else 5})
            y = float(np.clip(like["captions"]["y"], 0.12, 0.88))
            ops.append({"op": "set_caption_style", "preset": "tamil" if tamil else "classic", "y": y, "size": float(np.clip(like["captions"]["letter_height"] * 1.7, 0.035, 0.085))})
            done["captions_at"] = y
        if "music" in made:
            level = -18 if not said else float(np.clip(-(sound.get("music_below_speech_db") or 18), -24, -12))
            ops.append({"op": "add_audio", "media_id": made["music"], "role": "bgm", "volume_db": level if said else -6, "loop": False, "fade_in": 0, "fade_out": 0, "duck": True})
        if "hits" in made:
            new = [r["start"] for a, r in zip(rows, rows[1:]) if a["clip"].get("media_id") != r["clip"].get("media_id")] + [o["start"] for o in doc["overlays"] if o["fullscreen"]] + punches[1::3]
            hits, last = [], -9.0
            for t in sorted(new):
                if t - last >= 3 and t > 0.2:
                    hits.append(t)
                    last = t
            ops += [{"op": "add_audio", "media_id": made["hits"][k % 2], "role": "sfx", "start": round(max(0, t - (0.14 if k % 2 == 0 else 0)), 3), "volume_db": -14} for k, t in enumerate(hits[:60])]
            done["sound_effects"] = len(hits[:60])
        if not ops:
            return {"revision": base, "note": "Nothing in this style can be applied to this film with these parts."}
        new = doc
        for k in range(0, len(ops), 500):
            new = D.apply_operations(new, ops[k:k + 500], transcript=lambda mid: self._transcript(project_id, doc["media"][mid]))[0]
        rev = self._commit_over(project_id, base, new, f"Edited like {style}", access.name)
        want = max(2.0, pace["new_picture_every"])
        bare = self.suggest_visuals(access, project_id, longest=min(60, want * 1.3))["bare"]
        todo = [f"The reference shows a new picture every {pace['new_picture_every']}s. Find pictures for these stretches with gather_media."] if bare else []
        if sound.get("cuts_on_beat"):
            todo.append("Its cuts follow the music: try sync_to_beat.")
        return {"revision": rev, "duration": D.duration(new), **done, **({"bare_stretches": [[q["start"], q["end"]] for q in bare[:20]]} if bare else {}), "left_to_you": todo + ["Look at the reference sheet again: framing, graphics and humour are yours to judge.", "render_preview, look, then review_edit."]}
    return self._job(project_id, "match_reference", f"Editing like {style}", hashlib.sha256(json.dumps([start_rev, style, sorted(parts), strength]).encode()).hexdigest()[:16], work, wait_seconds)


@tool("read", "HOW SUCH A VIDEO IS MADE, as an experienced editor lays it out: parts, pace, style, music, tools, what to avoid. Without kind: what each is, and your saved reference styles.",
      _obj(kind=_d(S, "Which", enum=list(FORMATS))))
def plan_video(self, access, kind=None):
    if kind:
        f = FORMATS[kind]
        return {"kind": kind, **f, "then": f"Build it, render_preview, and check yourself with review_edit kind={kind}."}
    return {"kinds": {k: v["about"] for k, v in FORMATS.items()}, "reference_styles": {p.stem: R.words(_read(p))[0] for p in sorted(_folder(self).glob("*.json"))[:100]}}


@tool("read", "JUDGE THE CUT LIKE A SENIOR EDITOR: opening, stretches where nothing changes, pace, music, sound effects, transitions, captions, ending. Each remark says where and what to do. check_edit finds faults, this finds boredom; a still moment may be right.",
      _obj(["project_id"], project_id=PID, kind=_d(S, "Compare with this kind of video", enum=list(FORMATS)), style=_d(S, "Or with this reference style"), wait_seconds=WAIT))
def review_edit(self, access, project_id, kind=None, style=None, wait_seconds=45):
    rev, doc = self.load(project_id)
    if not doc["clips"]:
        raise ToolError("The timeline is empty.")
    like = _style(self, style) if style else None
    upright = doc["output"]["height"] > doc["output"]["width"]
    limit = like["pace"]["typical_shot"] * 2.2 if like else FORMATS[kind]["change_every"] if kind else 2.5 if upright else 6
    limit = float(np.clip(limit, 1.2, 15))

    def work(cancel, progress):
        rows, total, said = D.layout(doc), D.duration(doc), _words(self, project_id, doc)
        fixes, good = [], []

        def fix(weight: int, at: float | None, what: str, do: str) -> None:
            fixes.append((weight, {**({"at": round(at, 1)} if at is not None else {}), "what": what, "do": do}))
        cuts, events = [], {0.0}
        for a, b in zip([None, *rows], rows):
            x, y = a and a["clip"], b["clip"]
            unseen = x and x["kind"] == y["kind"] == "media" and x["media_id"] == y["media_id"] and abs(x["out"] - y["in"]) < 0.06 and not x["reverse"] and not y["transition"]
            if x and not unseen:
                cuts.append(b["start"])
                events.add(b["start"])
            zoom = y.get("zoom") or []
            events |= {b["start"] + q["t"] for p, q in zip(zoom, zoom[1:]) if p.get("ease") == "hold" and p["scale"] != q["scale"]}
            events |= {b["start"] + f["start"] for f in y.get("fx") or [] if f.get("start")}
        events |= {t for o in doc["overlays"] for t in (o["start"], o["start"] + o["duration"])} | {t["start"] for t in doc["texts"]} | {t["start"] for t in doc.get("adjustments", [])}
        marks = sorted(t for t in events if t < total) + [total]
        flat = []
        for k, (a, b) in enumerate(zip(marks, marks[1:])):
            progress("Watching for still stretches", 10 + 70 * k / len(marks))
            if b - a <= limit * 1.15:
                continue
            r = next(r for r in rows if r["start"] <= a + 1e-3 < r["end"])
            c, lively = r["clip"], 0.0
            if c["kind"] == "media":
                src = sorted((D._src_at(c, a - r["start"]), D._src_at(c, min(b, r["end"]) - r["start"])))
                lively = float(np.mean(smart._slice(self._scan(project_id, doc, c["media_id"], cancel), "motion", *src)))
            drift = any(p["scale"] != q["scale"] for p, q in zip(c.get("zoom") or [], (c.get("zoom") or [])[1:]))
            if lively > 0.035 or (drift and b - a < limit * 2):
                continue  # the shot itself moves enough to hold the eye
            flat.append((a, b))
        for a, b in sorted(flat, key=lambda q: q[0] - q[1])[:6]:
            heard = " ".join(w["text"] for w in said if a <= w["start"] < b)[:90]
            fix(3 + int((b - a) > 2 * limit), a, f"Nothing changes for {b - a:.1f}s (aim for {limit:.1f}s)" + (f": \"{heard}\"" if heard else ""), "Show what is meant (gather_media), punch_in on a new thought, or pop_words. Leave it if the face tells the story.")
        if not flat:
            good.append(f"Something new comes at least every {limit:.1f}s.")
        first = sorted(t for t in events if 0 < t <= 3)
        talk = said[0]["start"] if said else None
        if talk is not None and talk > 1.5 and not first:
            fix(5, 0, f"The film starts with {talk:.1f}s in which nobody speaks and nothing happens", "Start on the strongest line or picture; find_moments points to candidates.")
        elif not first and total > 5 and not doc["texts"][:1]:
            fix(4, 0, "The first 3 seconds hold one unchanged picture", "Open with the best moment of the film, a title, or a punch-in on the first strong word.")
        else:
            good.append("The opening moves quickly.")
        joins = [r["clip"]["transition"]["type"] for r in rows if r["clip"].get("transition")]
        if len(joins) >= 4 and len(joins) > 0.5 * len(cuts):
            fix(3, None, f"{len(joins)} of {len(cuts)} cuts carry a transition", "Keep them for a change of place, time or topic; hard cuts elsewhere (set_transition type none).")
        music = [a for a in doc["audio"] if a["role"] == "bgm" and not a.get("muted")]
        sfx: dict[str, int] = {}
        for a in doc["audio"]:
            if a["role"] == "sfx":
                sfx[a["media_id"]] = sfx.get(a["media_id"], 0) + 1
        for mid, count in sfx.items():
            if count > max(5, total / 15):
                fix(2, None, f"The same sound effect plays {count} times ({mid})", "Vary it with make_sound, or take out every second one.")
        if not music and total > 20 and not (like and not (like.get("sound") or {}).get("music")):
            fix(3, None, "There is no music", f"make_music mood={FORMATS[kind]['music'][0] if kind else _mood(like) if like else 'lofi'}; let it stop once, before the strongest line.")
        elif music and not sfx and total > 20 and (kind or like or upright):
            fix(1, None, "No sound effects", "One whoosh, pop or riser at the title and at the biggest turn is enough.")
        if said and not doc["captions"] and (upright or (kind and FORMATS[kind]["captions"]) or (like and like.get("captions"))):
            tamil = any("\u0b80" <= ch <= "\u0bff" for w in said for ch in w["text"])
            fix(4, None, "No captions, though most people watch such videos without sound", f"generate_captions, then set_caption_style preset={'tamil' if tamil else FORMATS[kind]['captions'] if kind and FORMATS[kind]['captions'] else 'impact'}.")
        for a, b in zip(said, said[1:]):
            if b["start"] - a["end"] > 1.5 and not any(a["end"] < t < b["start"] for t in events):
                fix(2, a["end"], f"{b['start'] - a['end']:.1f}s without words or change", "Look at it: keep a real reaction, otherwise tighten it with cut_words or cover it.")
        if said and total - said[-1]["end"] > 6 and not any(t > said[-1]["end"] for t in events):
            fix(2, said[-1]["end"], f"{total - said[-1]['end']:.1f}s remain after the last word", "End sooner, or use the time for a next step (title, button, callback).")
        if like:
            mine, theirs = len(cuts) / total * 60, like["pace"]["cuts_per_minute"]
            if mine < 0.6 * theirs:
                fix(3, None, f"{mine:.0f} cuts a minute; the reference has {theirs:.0f}", "Tighten speech with cut_words and add pictures; match_reference parts=[camera] adds punch-ins.")
            elif theirs and mine > 1.7 * theirs:
                fix(2, None, f"{mine:.0f} cuts a minute; the reference has only {theirs:.0f}", "Let the good shots stand longer.")
        fixes.sort(key=lambda q: (-q[0], q[1].get("at", 0)))
        return {"revision": rev, "duration": total, "cuts_per_minute": round(len(cuts) / total * 60, 1), "fix_first": [f for _, f in fixes[:12]], **({"more": len(fixes) - 12} if len(fixes) > 12 else {}), "good": good}
    return self._job(project_id, "review", "Judging the cut", f"{rev}:{kind}:{style}", work, wait_seconds)


# ------------------------------------------------------------ small things that take long by hand
@tool("edit", "SHOW THE SOUND: bars, a wave or a ring that dances with a voice or music, see-through, for podcasts, songs and voice notes.",
      _obj(["project_id", "media_id", "start"], project_id=PID, media_id=_d(S, "The sound or clip to show"), start=_d(N, "Timeline seconds", minimum=0), source_in=_d(N, "Begin at this second of the sound", default=0, minimum=0), duration=_d(N, "Seconds; to its end if omitted", minimum=0.5, maximum=600),
           kind=_d(S, "Look", enum=["bars", "wave", "ring"], default="bars"), color=_d(S, "Colour", default="#5B8CFF", pattern="^#[0-9a-fA-F]{6}$"), color2=_d(S, "Second colour", default="#FF4FD8", pattern="^#[0-9a-fA-F]{6}$"),
           x=_d(N, "Centre, 0-1", default=0.5, minimum=0, maximum=1), y=_d(N, "Centre, 0-1", default=0.8, minimum=0, maximum=1), width=_d(N, "Share of the frame's width", default=0.6, minimum=0.05, maximum=1), wait_seconds=WAIT))
def make_visualizer(self, access, project_id, media_id, start, source_in=0, duration=None, kind="bars", color="#5B8CFF", color2="#FF4FD8", x=0.5, y=0.8, width=0.6, wait_seconds=45):
    m, path = self._media(project_id, media_id, "audio", "video")
    if not m["has_audio"] or source_in >= m["duration"] - 0.5:
        raise ToolError("There is no sound there.")
    doc = self.load(project_id)[1]
    seconds = min(duration or 600, m["duration"] - source_in, 600)
    fps, w = 30, max(64, min(1280, round(doc["output"]["width"] * width / 2) * 2))
    h = w if kind == "ring" else max(32, round(w * 0.28 / 2) * 2)

    def work(cancel, progress):
        def draw(part):
            from PIL import Image, ImageDraw

            snd = smart.load_audio(path, 22050, cancel, source_in + seconds)[int(source_in * 22050):]
            count, size, bins = round(seconds * fps), 2048, 48
            edges = np.geomspace(60, 9000, bins + 1) / (22050 / size)
            window, rows = np.hanning(size), np.zeros((count, bins))
            snd = np.pad(snd, (size // 2, size * 2))
            for k in range(count):
                at = round(k / fps * 22050)
                mag = np.abs(np.fft.rfft(snd[at:at + size] * window)) if len(snd) >= at + size else np.zeros(size // 2 + 1)
                rows[k] = [mag[int(a):max(int(a) + 1, int(np.ceil(b)))].max() for a, b in zip(edges, edges[1:])]
            rows = np.log1p(rows * 4) * np.linspace(0.8, 1.25, bins)
            rows = np.clip(rows / max(1e-6, np.quantile(rows, 0.985)), 0, 1)
            for k in range(1, count):  # rise at once, fall slowly
                rows[k] = np.maximum(rows[k], rows[k - 1] * 0.84)
            c1, c2 = (np.array([int(q[j:j + 2], 16) for j in (1, 3, 5)]) for q in (color, color2))
            shade = [tuple(int(v) for v in c1 + (c2 - c1) * j / (bins - 1)) + (255,) for j in range(bins)]
            proc = subprocess.Popen([M.ffmpeg_path(), "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-c:v", "qtrle", "-pix_fmt", "argb", str(part)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                for k, row in enumerate(rows):
                    if cancel.is_set():
                        raise M.Cancelled("Cancelled.")
                    img = Image.new("RGBA", (w, h), (*map(int, c1), 0))
                    pen = ImageDraw.Draw(img)
                    if kind == "bars":
                        step = w / bins
                        for j, v in enumerate(row):
                            half = max(step * 0.3, v * h * 0.48)
                            pen.rounded_rectangle((j * step + step * 0.18, h / 2 - half, (j + 1) * step - step * 0.18, h / 2 + half), step * 0.32, fill=shade[j])
                    elif kind == "ring":
                        mid, inner = w / 2, w * 0.27
                        for j in range(bins * 2):
                            v, a = row[j if j < bins else 2 * bins - 1 - j], np.pi * (j + 0.5) / bins - np.pi / 2
                            r1 = inner + w * 0.012 + v * w * 0.2
                            pen.line((mid + inner * np.cos(a), mid + inner * np.sin(a), mid + r1 * np.cos(a), mid + r1 * np.sin(a)), fill=shade[j if j < bins else 2 * bins - 1 - j], width=max(2, round(w * 0.009)))
                    else:
                        at = round(k / fps * 22050) + size // 2
                        piece = snd[at:at + 1100]
                        piece = np.pad(piece, (0, 1100 - len(piece)))[:: 1100 // 220][:220] * np.hanning(220)
                        pts = [(j * w / 219, h / 2 - float(np.clip(v * 2.2, -1, 1)) * h * 0.46) for j, v in enumerate(piece)]
                        for j in range(219):
                            pen.line((*pts[j], *pts[j + 1]), fill=shade[j * bins // 220], width=max(2, h // 36))
                    proc.stdin.write(img.tobytes())
                    if k % 30 == 0:
                        progress("Drawing the sound", 5 + 85 * k / count)
                proc.stdin.close()
                if proc.wait(120):
                    raise M.MediaError("The sound picture could not be written.")
            except OSError:
                raise M.MediaError("The sound picture could not be written.") from None
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        file = _made(self, project_id, f"sound_{kind}", "mov", ["visual", 1, m["sha256"], source_in, seconds, kind, color, color2, w, h], draw)
        mid = _keep(self, project_id, access.name, file, ["sound_picture"])
        return {"media_id": mid, **_put(self, project_id, access, mid, "overlay", start, None, self.load(project_id)[1]["media"][mid]["duration"], x, y, width, 6, "Added a sound picture", keep_size=True, fade_in=0.2, fade_out=0.2)}
    return self._job(project_id, "visualizer", "Drawing the sound", hashlib.sha256(json.dumps([media_id, start, source_in, seconds, kind, color, color2, x, y, width]).encode()).hexdigest()[:16], work, wait_seconds)


@tool("edit", "A thin bar along the edge that fills as the film runs, as many YouTube and Shorts editors add to keep people watching. Add it last: it follows the film's present length.",
      _obj(["project_id"], project_id=PID, color=_d(S, "Colour", default="#FF3B30", pattern="^#[0-9a-fA-F]{6}$"), edge=_d(S, "Where", enum=["top", "bottom"], default="bottom"), height=_d(N, "Share of the frame's height", default=0.008, minimum=0.002, maximum=0.05)))
def add_progress_bar(self, access, project_id, color="#FF3B30", edge="bottom", height=0.008):
    doc = self.load(project_id)[1]
    total, out = D.duration(doc), doc["output"]
    if total < 1:
        raise ToolError("The timeline is empty.")
    tall = max(2, round(out["height"] * height / 2) * 2)

    def draw(part):
        from PIL import Image

        Image.new("RGB", (out["width"], tall), color).save(part)
    mid = _keep(self, project_id, access.name, _made(self, project_id, "progress", "png", [color, out["width"], tall], draw), ["progress_bar"])
    old = [o["id"] for o in doc["overlays"] if o["media_id"] in doc["media"] and "progress_bar" in ((doc["media"][o["media_id"]].get("info") or {}).get("tags") or [])]
    y = tall / 2 / out["height"]
    y = y if edge == "top" else 1 - y
    res = _apply(self, project_id, access, [*({"op": "delete_item", "item_id": i} for i in old), {"op": "add_overlay", "media_id": mid, "start": 0, "duration": total, "x": 0.5, "y": y, "width": 1, "layer": 95, "fade_in": 0, "fade_out": 0}], "Progress bar")
    item = res["results"][-1]["item_id"]
    res = _apply(self, project_id, access, [{"op": "set_keyframes", "item_id": item, "keyframes": [{"t": 0, "x": -0.5, "y": y, "ease": "linear"}, {"t": total, "x": 0.5, "y": y, "ease": "linear"}]}], "Progress bar runs")
    return {"item_id": item, "revision": res["revision"]}


@tool("edit", "Bring in captions from an SRT or WebVTT file's text, in any language. They replace the present captions; times are timeline seconds.", _obj(["project_id", "text"], project_id=PID, text=_d(S, "The file's contents", minLength=10, maxLength=2_000_000), shift=_d(N, "Move them by seconds", default=0, minimum=-36000, maximum=36000)))
def import_captions(self, access, project_id, text, shift=0):
    stamp = r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
    total, items = D.duration(self.load(project_id)[1]), []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").lstrip("\ufeff")):
        hit = re.search(rf"{stamp}\s*-->\s*{stamp}[^\n]*\n(.+)", block, re.S)
        if not hit:
            continue
        g = hit.groups()
        a, b = (int(g[k] or 0) * 3600 + int(g[k + 1]) * 60 + int(g[k + 2]) + int(g[k + 3].ljust(3, "0")) / 1000 + shift for k in (0, 4))
        said = " ".join(re.sub(r"<[^>]*>|\{[^}]*\}", "", g[8]).split())
        if said and b > max(0, a) and a < total:
            items.append({"start": round(max(0, a), 3), "end": round(min(b, total), 3), "text": said})
    if not items:
        raise ToolError("No captions with times were found. Each needs a line such as 00:00:01,000 --> 00:00:03,000 and its words below.")
    res = _apply(self, project_id, access, [{"op": "set_captions", "items": items}], "Imported captions")
    return {"captions": len(items), "revision": res["revision"]}


for _fn in (study_reference, match_reference, plan_video, review_edit, make_visualizer, add_progress_bar, import_captions):
    setattr(Studio, _fn.__name__, _fn)
