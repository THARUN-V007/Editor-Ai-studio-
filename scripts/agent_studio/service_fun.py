"""Jokes: gags with picture, timing and sound in one call, places where one could fit, and bleeping. Adds methods to Studio."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from . import document as D
from . import looks as L
from . import smart
from .service import B, N, PID, S, Studio, ToolError, _d, _obj, tool
from .service_code import _even, _film, _fps, _keep, _still
from .service_make import _made, _run, _sound
from .service_pro import WAIT, _words

# Sounds are (kind, seconds after the gag starts, level in dB, length or None).
# scene gags lie over the film: size is (share of the frame's width, width:height) or None for the whole frame.
GAGS: dict[str, dict[str, Any]] = {
    "freeze": {"about": "record scratch, the picture freezes, a line of text (\"Yep, that's me.\"), then on it goes", "seconds": 2.6, "sounds": [("record_scratch", 0, -6, None)], "adds_time": True},
    "to_be_continued": {"about": "freezes in old brown tones with the arrow sign; best at the very moment before a disaster", "seconds": 3.2, "text": "To Be Continued", "scene": "to_be_continued", "size": (0.46, 4.0), "at": (0.27, 0.86), "sounds": [("dun_dun_dun", 0, -8, None)], "adds_time": True},
    "time_card": {"about": "a cutaway card such as \"Three hours later...\"", "seconds": 2.2, "text": "A few moments later...", "scene": "time_card", "sounds": [("magic", 0.1, -16, None)], "adds_time": True},
    "technical_difficulties": {"about": "test bars and a tone cut in, hiding what nobody was meant to see", "seconds": 1.8, "text": "Technical difficulties", "scene": "bars", "sounds": [("bleep", 0, -20, 1.8)], "adds_time": True},
    "replay": {"about": "shows the last moments again in slow motion, labelled", "seconds": 1.2, "text": "REPLAY", "sounds": [("swish", 0, -10, None)], "adds_time": True},
    "rewind": {"about": "spools the last moments back with tape noise, then plays them again", "seconds": 1.6, "sounds": [("glitch", 0, -14, None)], "adds_time": True},
    "stutter": {"about": "repeats the last blink four times, like a stuck record", "seconds": 0.2, "sounds": [], "adds_time": True},
    "dramatic_zoom": {"about": "three sudden steps closer to x,y with hits", "seconds": 1.8, "sounds": [("impact", 0, -8, None), ("impact", 0.6, -6, None), ("impact", 1.2, -4, None)]},
    "awkward_silence": {"about": "crickets and a slow creep closer; needs a real pause in the talk", "seconds": 3.0, "sounds": [("crickets", 0, -12, 3.0)]},
    "sad": {"about": "turns grey and sinks in slowly with a sad trombone", "seconds": 3.0, "sounds": [("sad_trombone", 0, -9, None)]},
    "airhorn": {"about": "three blasts with shaking and flashing colour", "seconds": 1.5, "sounds": [("airhorn", 0, -12, None)]},
    "emoji_burst": {"about": "emoji burst out of x,y", "seconds": 2.2, "emoji": "😂", "scene": "emoji_burst", "sounds": [("pop", 0, -8, None)]},
    "emoji_rain": {"about": "emoji fall over the whole picture", "seconds": 3.0, "emoji": "💸", "scene": "emoji_rain", "sounds": [("magic", 0, -14, None)]},
    "reaction": {"about": "one big emoji springs up at x,y", "seconds": 1.6, "emoji": "😳", "scene": "reaction", "size": (0.24, 1.0), "sounds": [("boing", 0, -10, None)]},
    "thought_bubble": {"about": "what they are really thinking; the tail points down to the left", "seconds": 2.8, "scene": "bubble", "size": (0.34, 1.35), "at": (0.7, 0.28), "sounds": [("pop", 0, -10, None)], "needs_text": True},
    "speech_bubble": {"about": "gives words to an animal, a thing or a silent face", "seconds": 2.8, "scene": "bubble", "size": (0.34, 1.35), "at": (0.7, 0.28), "sounds": [("pop", 0, -10, None)], "needs_text": True},
    "sunglasses": {"about": "pixel sunglasses drop onto the eyes at x,y; size is their width", "seconds": 3.0, "scene": "sunglasses", "size": (0.22, 3.0), "sounds": [("slide_whistle", 0, -14, 0.9), ("ding", 0.95, -10, None)]},
    "confused_maths": {"about": "formulas float past while somebody tries to understand", "seconds": 3.0, "scene": "maths", "sounds": [("clock", 0, -14, 3.0)]},
    "correct": {"about": "a big green tick", "seconds": 1.2, "scene": "mark", "size": (0.24, 1.0), "sounds": [("success", 0, -10, None)], "params": {"ok": True}},
    "wrong": {"about": "a big red cross", "seconds": 1.2, "scene": "mark", "size": (0.24, 1.0), "sounds": [("error", 0, -8, None)], "params": {"ok": False}},
    "stamp": {"about": "a rubber stamp slams down: BUSTED, APPROVED, FAKE", "seconds": 1.8, "scene": "stamp", "size": (0.5, 2.4), "sounds": [("impact", 0.1, -6, None)], "needs_text": True},
    "circle_arrow": {"about": "the red circle and arrow of bad thumbnails, round whatever is at x,y; size is the radius", "seconds": 2.0, "scene": "circle_arrow", "sounds": [("swish", 0, -12, None), ("pop", 0.3, -10, None)]},
    "breaking_news": {"about": "a news banner announcing something very small", "seconds": 4.0, "scene": "breaking_news", "sounds": [("dun_dun_dun", 0, -14, None)], "needs_text": True},
    "achievement": {"about": "a game's achievement badge", "seconds": 3.0, "emoji": "🏆", "scene": "achievement", "size": (0.46, 4.6), "at": (0.5, 0.86), "sounds": [("coin", 0.1, -10, None)], "needs_text": True},
    "loading": {"about": "a loading bar that gets stuck at 99%", "seconds": 3.2, "text": "Brain loading...", "scene": "loading", "size": (0.46, 4.2), "at": (0.5, 0.2), "sounds": []},
    "rimshot": {"about": "only the drums: ba-dum tss", "seconds": 1.3, "sounds": [("rimshot", 0, -8, None)]},
}


def _quiet(words: list[dict[str, Any]], t: float, reach: float = 1.5) -> float:
    """The nearest moment between words, so that nobody is cut off."""
    edges = [words[0]["start"], *((a["end"] + b["start"]) / 2 for a, b in zip(words, words[1:])), words[-1]["end"]] if words else []
    if not words or t <= words[0]["start"] or t >= words[-1]["end"] or any(a["end"] <= t <= b["start"] for a, b in zip(words, words[1:])):
        return t
    best = min(edges, key=lambda e: abs(e - t))
    return best if abs(best - t) <= reach else t


def _cut(self: Studio, pid: str, doc: dict[str, Any], t: float, access: Any) -> dict[str, Any]:
    """A cut at t, unless there is one already."""
    half = 0.5 / float(D.fps_fraction(doc["output"]["fps"]))
    if t <= half or t >= D.duration(doc) - half or any(abs(r["start"] - t) < half for r in D.layout(doc)):
        return doc
    return _run(self, pid, doc, [{"op": "split_clip", "at": round(t, 4)}], access)


def _between(doc: dict[str, Any], a: float, b: float) -> list[dict[str, Any]]:
    half = 0.6 / float(D.fps_fraction(doc["output"]["fps"]))
    return [r for r in D.layout(doc) if r["start"] >= a - half and r["end"] <= b + half]


@tool("edit", "DROP IN A JOKE with its timing, picture and sound in one undoable step. Gags: " + "; ".join(f"{k}: {v['about']}{' (adds time)' if v.get('adds_time') else ''}" for k, v in GAGS.items()) +
      ". Those that add time move everything after them along and are set between two words, never inside one. Comedy rules: one joke per moment, right after the line, surprise over repetition, and never at the cost of somebody hurt or grieving. Look at the result with render_preview and view_timeline_frames.",
      _obj(["project_id", "gag", "time"], project_id=PID, gag=_d(S, "Which", enum=list(GAGS)), time=_d(N, "Timeline seconds", minimum=0), text=_d(S, "Words of the gag; any language", maxLength=160), label=_d(S, "Small line for breaking_news and achievement", maxLength=60), emoji=_d(S, "One or several", maxLength=24),
           x=_d(N, "Centre or target, 0-1", minimum=0, maximum=1), y=_d(N, "Centre or target, 0-1", minimum=0, maximum=1), size=_d(N, "Share of the frame", minimum=0.03, maximum=1), duration=_d(N, "Seconds; for replay, rewind and stutter how much is repeated", minimum=0.08, maximum=15),
           color=_d({"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"}, "For the stamp", default="#E5242B"), sound=_d(B, "With its sounds", default=True), volume_db=_d(N, "Louder or quieter than usual", default=0, minimum=-30, maximum=12), wait_seconds=WAIT))
def add_gag(self, access, project_id, gag, time, text=None, label=None, emoji=None, x=None, y=None, size=None, duration=None, color="#E5242B", sound=True, volume_db=0, wait_seconds=45):
    g = GAGS[gag]
    if g.get("needs_text") and not (text or "").strip():
        raise ToolError(f"{gag} needs `text`.")
    length = duration or g["seconds"]
    _, doc0 = self.load(project_id)
    total = D.duration(doc0)
    if not doc0["clips"]:
        raise ToolError("The timeline is empty.")
    if time > total:
        raise ToolError(f"The film ends at {total}s.")
    gx, gy = g.get("at", (0.5, 0.5))
    px, py = gx if x is None else x, gy if y is None else y

    def work(cancel, progress):
        t = _quiet(_words(self, project_id, doc0), time) if g.get("adds_time") else time
        W, H = doc0["output"]["width"], doc0["output"]["height"]
        params = {"text": (text or g.get("text") or "").strip(), "emoji": emoji or g.get("emoji") or "", "label": label or ("BREAKING NEWS" if gag == "breaking_news" else "Achievement unlocked"), "ticker": "More as this story develops", "color": color,
                  "x": px, "y": py, "size": size or 0.16, "colors": ["#2A7DE1", "#0B2550"], "think": gag == "thought_bubble", **g.get("params", {})}
        # First make everything, so that the edit itself is one step.
        scene = still = None
        box = None
        if g.get("scene"):
            if g.get("size"):
                share, shape = g["size"]
                share = size or (min(0.92, share * 1.7) if H > W else share)
                box = (share, share * W / shape / H)
            w, h = (_even(box[0] * W), _even(box[1] * H)) if box else (W, H)
            solid = gag in ("time_card", "technical_difficulties")
            if not box and not solid and max(W, H) > 1280:  # full-frame sprinkles are soft and moving: two thirds of the size is plenty
                w, h = _even(W * 1280 / max(W, H)), _even(H * 1280 / max(W, H))
            span = length if gag in ("time_card", "technical_difficulties", "to_be_continued") else min(length, max(0.3, total - t))
            scene, _ = _film(self, project_id, access.name, f"gag_{gag}", L.SCENES[g["scene"]], w, h, span, _fps(doc0), clear=not solid, params=params, tags=["gag", gag], cancel=cancel, progress=progress)
        if gag in ("freeze", "to_be_continued"):
            png = _still(self, doc0, min(max(0.0, t - 0.02), total - 0.05))
            path = _made(self, project_id, "still", "png", [hashlib.sha256(png).hexdigest()], lambda p: p.write_bytes(png))
            still = _keep(self, project_id, access.name, path, ["still"], None)
        heard = [(_sound(self, project_id, access.name, k, seconds), at, db) for k, at, db, seconds in g["sounds"]] if sound else []
        base, doc = self.load(project_id)
        if D.layout(doc) and abs(D.duration(doc) - total) > 1e-3:
            raise ToolError("Someone edited the project meanwhile. Run this again.")
        run = lambda d, ops: _run(self, project_id, d, ops, access)  # noqa: E731
        progress("Setting the joke", 90)
        ops: list[dict[str, Any]] = []
        added = 0.0
        if gag in ("freeze", "to_be_continued", "time_card", "technical_difficulties"):
            doc = _cut(self, project_id, doc, t, access)
            index = sum(1 for r in D.layout(doc) if r["start"] < t - 0.02)
            doc = run(doc, [{"op": "add_clip", "media_id": still or scene, "duration": length, "index": index} if still else {"op": "add_clip", "media_id": scene, "index": index}])
            row = D.layout(doc)[index]
            t, added = row["start"], round(row["end"] - row["start"], 3)
            if gag == "freeze":
                ops.append({"op": "set_zoom", "clip_id": row["clip"]["id"], "keyframes": [{"t": 0, "scale": 1, "x": 0.5, "y": 0.5, "ease": "expo_out"}, {"t": 0.5, "scale": 1.08, "x": px, "y": py}]})
                ops.append({"op": "set_color", "clip_id": row["clip"]["id"], "saturation": 0.35, "contrast": 1.08})
                if params["text"]:
                    ops.append({"op": "add_text", "text": params["text"], "start": round(t + 0.45, 3), "end": round(t + length, 3), "preset": "callout", "y": 0.84 if y is None or y < 0.6 else 0.14, "animation": "fade"})
            if gag == "to_be_continued":
                ops += [{"op": "add_fx", "target_id": row["clip"]["id"], "name": "sepia", "amount": 0.9}, {"op": "set_zoom", "clip_id": row["clip"]["id"], "keyframes": [{"t": 0, "scale": 1, "x": 0.5, "y": 0.5}, {"t": length, "scale": 1.12, "x": 0.5, "y": 0.45}]}]
                ops.append({"op": "add_overlay", "media_id": scene, "start": round(t + 0.35, 3), "duration": round(length - 0.35, 3), "x": px, "y": py, "width": box[0], "layer": 20, "fade_in": 0, "fade_out": 0})
        elif gag in ("replay", "rewind", "stutter"):
            a = max(0.0, t - length)
            if t - a < 0.08:
                raise ToolError(f"{gag} repeats what came before, and there is nothing before {t:.2f}s.")
            before = D.duration(doc)
            if gag == "stutter":
                doc = run(doc, [{"op": "copy_range", "start": a, "end": t, "times": 4}])
            elif gag == "replay":
                doc = run(doc, [{"op": "copy_range", "start": a, "end": t, "speed": 0.5, "muted": True}])
            else:
                doc = run(doc, [{"op": "copy_range", "start": a, "end": t}])  # what is seen again after the tape stops
                doc = run(doc, [{"op": "copy_range", "start": a, "end": t, "speed": 3, "reverse": True, "muted": True}])
            added = round(D.duration(doc) - before, 3)
            back = (t - a) / 3
            if gag == "rewind":
                ops += [{"op": "add_fx", "target_id": r["clip"]["id"], "name": "vhs", "amount": 0.9} for r in _between(doc, t, t + back)]
                ops.append({"op": "add_text", "text": params["text"] or "◀◀ REWIND", "start": round(t, 3), "end": round(t + max(0.3, back), 3), "preset": "plain", "x": 0.16, "y": 0.12, "size": 0.05, "animation": "none"})
            if gag == "replay":
                ops.append({"op": "add_text", "text": params["text"], "start": round(t, 3), "end": round(t + added, 3), "preset": "plain", "x": 0.14, "y": 0.12, "size": 0.055, "color": "#FF4040", "animation": "none"})
        elif gag in ("dramatic_zoom", "awkward_silence", "sad", "airhorn"):
            end = min(total, t + length)
            doc = _cut(self, project_id, _cut(self, project_id, doc, t, access), end, access)
            rows = _between(doc, t, end)
            if not rows:
                raise ToolError("A transition is in the way there. Choose another time.")
            for r in rows:
                cid, span, off = r["clip"]["id"], r["end"] - r["start"], r["start"] - t
                if gag == "dramatic_zoom":
                    steps = [(0, 1.3), (length / 3, 1.7), (2 * length / 3, 2.3)]
                    now = max((q for q in steps if q[0] <= off + 1e-6), key=lambda q: q[0])
                    keys = [(0.0, now[1])] + [(q[0] - off, q[1]) for q in steps if off + 0.02 < q[0] < off + span - 0.05]
                    ops.append({"op": "set_zoom", "clip_id": cid, "keyframes": [{"t": round(k, 3), "scale": z, "x": px, "y": py, "ease": "hold"} for k, z in keys] + [{"t": round(span, 3), "scale": keys[-1][1], "x": px, "y": py}]})
                else:
                    top = {"awkward_silence": 0.22, "sad": 0.15, "airhorn": 0.12}[gag]
                    ops.append({"op": "set_zoom", "clip_id": cid, "keyframes": [{"t": 0, "scale": round(1 + top * off / length, 4), "x": px, "y": py}, {"t": round(span, 3), "scale": round(1 + top * (off + span) / length, 4), "x": px, "y": py}]})
                if gag == "sad":
                    ops += [{"op": "set_effects", "clip_id": cid, "grayscale": True}, {"op": "set_color", "clip_id": cid, "brightness": -0.05}]
                if gag == "airhorn":
                    ops += [{"op": "add_fx", "target_id": cid, "name": "shake", "amount": 0.7}, {"op": "add_fx", "target_id": cid, "name": "color_glitch", "amount": 0.6}]
        elif scene:
            span = doc["media"][scene]["duration"]
            ops.append({"op": "add_overlay", "media_id": scene, "start": t, "duration": round(span, 3), "layer": 20, "fade_in": 0, "fade_out": 0, **({"x": px, "y": py, "width": box[0]} if box else {"fullscreen": True})})
        for mid, at, db in heard:
            if t + at < D.duration(doc):
                ops.append({"op": "add_audio", "media_id": mid, "role": "sfx", "start": round(t + at, 3), "volume_db": max(-60, min(12, db + volume_db)), "fade_in": 0, "fade_out": 0.05})
        if ops:
            doc = run(doc, ops)
        if gag == "sunglasses":  # they fall from above and land on the eyes
            o = doc["overlays"][-1]
            doc = run(doc, [{"op": "set_keyframes", "item_id": o["id"], "keyframes": [{"t": 0, "x": px, "y": -0.2, "ease": "ease_in"}, {"t": 0.95, "x": px, "y": py, "ease": "linear"}, {"t": o["duration"], "x": px, "y": py, "ease": "linear"}]}])
        rev = self._commit_over(project_id, base, doc, f"Gag: {gag.replace('_', ' ')}", access.name)
        return {"revision": rev, "gag": gag, "start": round(t, 3), **({"added_seconds": added} if added else {}), **({"moved_from": time, "why": "set between words"} if abs(t - time) > 0.02 and not added else {}), "duration": D.duration(doc)}
    return self._job(project_id, "gag", f"Gag: {gag}", hashlib.sha256(json.dumps([self.load(project_id)[0], gag, time, text, label, emoji, x, y, size, duration, color, sound, volume_db]).encode()).hexdigest()[:16], work, wait_seconds)


# ------------------------------------------------------------ where a joke could go
CUES: list[tuple[str, str, str, str]] = [  # words, gag, why, what to search for
    (r"\b(hours?|days?|weeks?|years?|minutes?) (later|after|passed)\b|\bfinally\b|\bwaited\b|அப்புறம்", "time_card", "time passes", "waiting skeleton"),
    (r"\b(fail(ed|s)?|broke|crash(ed)?|lost|ruined|didn.?t work|disaster)\b|போச்சு", "sad", "something went wrong", "this is fine"),
    (r"\b(wait|what\?|what the|huh|seriously)\b|என்ன\?", "dramatic_zoom", "surprise", "surprised"),
    (r"\b(no way|insane|crazy|unbelievable|wow)\b|செம", "emoji_burst", "excitement", "shock"),
    (r"\b(money|price|expensive|cost|rupees|dollars|paid|salary)\b|காசு|பணம்", "emoji_rain", "money", "you guys are getting paid"),
    (r"\b(confus\w+|complicated|don.?t understand|maths?|equation|formula)\b|புரியல", "confused_maths", "somebody is lost", "confused"),
    (r"\b(wrong|incorrect|not true|myth)\b|தப்பு", "wrong", "a mistake is named", "fail"),
    (r"\b(correct|exactly|that.?s right)\b|சரி", "correct", "somebody is right", "smart"),
    (r"\b(best|winner|we did it|success|finished|champion)\b|ஜெயிச்சு", "achievement", "a small victory", "win"),
    (r"\b(secretly|actually|to be honest|don.?t tell)\b", "thought_bubble", "said one thing, thought another", "awkward"),
    (r"\b(thinking|let me think|hmm+|umm+)\b", "loading", "slow thinking", "expanding brain"),
]


@tool("read", "WHERE COULD A JOKE GO? Reads the words and pauses of the cut and suggests gags with times, plus what to search with find_media. These are leads found by simple rules: you know the meaning, so drop any that would hurt, distract, or explain a joke that already works.",
      _obj(["project_id"], project_id=PID, limit=_d({"type": "integer"}, "Most ideas", default=8, minimum=1, maximum=30), apart=_d(N, "Seconds between two ideas at least", default=12, minimum=0, maximum=300)))
def suggest_gags(self, access, project_id, limit=8, apart=12):
    rev, doc = self.load(project_id)
    words = _words(self, project_id, doc)
    if not words:
        raise ToolError("There is no transcript for this cut, so look at it yourself (view_timeline_frames) and place gags with add_gag. Or use transcribe_media or set_transcript first.")
    found, run = [], []
    for k, w in enumerate(words):
        run.append(w)
        gap = words[k + 1]["start"] - w["end"] if k + 1 < len(words) else 0
        if k + 1 == len(words) or w["text"][-1:] in ".?!" or gap > 0.7:
            line = " ".join(q["text"] for q in run)
            for cue, gag, why, look in CUES:
                if re.search(cue, line, re.I):
                    found.append((2, {"time": round(w["end"] + min(0.15, gap / 2), 2), "gag": gag, "why": why, "after": line[-140:], "find_media": look}))
                    break
            if 1.2 <= gap <= 6:
                found.append((3 if w["text"][-1:] in "?!" else 1, {"time": round(w["end"] + 0.25, 2), "gag": "awkward_silence", "why": f"{gap:.1f}s of silence follows", "after": line[-140:], "find_media": "awkward", "duration": round(gap - 0.4, 2)}))
            run = []
    picked: list[dict[str, Any]] = []
    for _, idea in sorted(found, key=lambda q: -q[0]):
        if len(picked) < limit and all(abs(idea["time"] - p["time"]) >= apart for p in picked):
            picked.append(idea)
    return {"revision": rev, "ideas": sorted(picked, key=lambda p: p["time"]), "note": "Gags that add time move later ones: place them from the last to the first."}


@tool("edit", "BLEEP WORDS: silences chosen words in the footage, lays the censor tone (or a quack) exactly over them and masks them in the captions. Give words as in the script; every time they are said is covered. Listen to the edges by checking the times it returns.",
      _obj(["project_id", "phrases"], project_id=PID, phrases={"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 80}, "minItems": 1, "maxItems": 40}, sound=_d(S, "What covers them", enum=["bleep", "quack", "boing", "airhorn", "none"], default="bleep"), volume_db=_d(N, "Its level", default=-16, minimum=-60, maximum=6),
           mask=_d(B, "Hide them in the captions too", default=True)))
def bleep_words(self, access, project_id, phrases, sound="bleep", volume_db=-16, mask=True):
    _, doc = self.load(project_id)
    words = _words(self, project_id, doc)
    if not words:
        raise ToolError("There is no transcript for this cut. Use transcribe_media or set_transcript first.")
    plain, hits, missing = [smart._norm(w["text"]) for w in words], [], []
    for phrase in phrases:
        want = [q for q in (smart._norm(p) for p in phrase.split()) if q]
        at = [k for k in range(len(plain) - len(want) + 1) if plain[k:k + len(want)] == want] if want else []
        if not at:
            missing.append(phrase)
        hits += [(max(0.0, words[k]["start"] - 0.03), words[k + len(want) - 1]["end"] + 0.03) for k in at]
    if not hits:
        raise ToolError(f"Nobody says {', '.join(map(repr, missing))} in this cut. Read it with get_script.")
    spans: list[list[float]] = []
    for a, b in sorted(hits):
        if spans and a <= spans[-1][1] + 0.02:
            spans[-1][1] = max(b, spans[-1][1])
        else:
            spans.append([a, b])
    made = {b - a: _sound(self, project_id, access.name, sound, round(b - a, 2) if sound == "bleep" else None) for a, b in spans} if sound != "none" else {}
    base, doc = self.load(project_id)
    before = doc
    ops = []
    for a, b in spans:
        b = min(b, D.duration(doc))
        doc = _cut(self, project_id, _cut(self, project_id, doc, a, access), b, access)
        rows = _between(doc, a, b)
        if not rows:
            raise ToolError(f"The word at {a:.2f}s lies in a transition. Remove that transition first; nothing was changed.")
        ops += [{"op": "set_clip", "clip_id": r["clip"]["id"], "muted": True} for r in rows]
        if made:
            ops.append({"op": "add_audio", "media_id": made[next(k for k in made if abs(k - (b - a)) < 0.06 or k >= b - a)], "role": "sfx", "start": round(a, 3), "end": round(b, 3), "volume_db": volume_db, "fade_in": 0, "fade_out": 0})
    doc = _run(self, project_id, doc, ops, access)
    if mask:
        bad = {smart._norm(p) for phrase in phrases if phrase not in missing for p in phrase.split()} if all(len(p.split()) == 1 for p in phrases) else set()

        def star(text: str) -> str:
            return " ".join(t[0] + "*" * (len(t) - 1) if len(t) > 1 else "*" for t in text.split())
        for c in doc["captions"]:
            if not any(a < c["end"] and b > c["start"] for a, b in spans):
                continue
            if c.get("words"):
                for w in c["words"]:
                    if any(a - 0.02 <= (w["start"] + w["end"]) / 2 <= b + 0.02 for a, b in spans):
                        w["text"] = star(w["text"])
                c["text"] = " ".join(w["text"] for w in c["words"])
            else:
                text = re.sub("|".join(re.escape(p) for p in sorted(phrases, key=len, reverse=True)), lambda q: star(q.group()), c["text"], flags=re.I) if not bad else " ".join(star(t) if smart._norm(t) in bad else t for t in c["text"].split(" "))
                c["text"] = text
        D.ops_pro.check_locks(before, doc)
    rev = self._commit_over(project_id, base, doc, "Bleeped words", access.name)
    return {"revision": rev, "covered": [[round(a, 2), round(b, 2)] for a, b in spans], **({"not_said": missing} if missing else {}), "note": "Captions made again later leave these words out."}


for _fn in (add_gag, suggest_gags, bleep_words):
    setattr(Studio, _fn.__name__, _fn)
