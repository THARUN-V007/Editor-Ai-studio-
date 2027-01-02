"""Finishing tools: script editing, scopes, matching, multicam, proxies, relinking, nesting, comparing and handing over.

Imported by service.py, which owns Studio; the functions below become its methods.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import threading
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from . import document as D
from . import finishing as F
from . import interchange
from . import media as M
from . import smart
from .render import _color_filters, build_srt, profile
from .service import B, I, MEDIA_ROOTS, N, PID, S, TIMES, Studio, ToolError, _d, _obj, _read, _sheet, _write, tool

WAIT = _d(N, "How long to wait", default=45, minimum=0, maximum=110)
PROXY_HEIGHT = 540
_looking = threading.Semaphore(2)  # frames are grabbed two at a time, so a long timeline cannot flood the computer


def _proxy(self: Studio, m: dict[str, Any]) -> Path | None:
    path = self.root / "cache" / "agent_proxies" / f"{m['sha256'][:24]}.mkv"
    return path if path.is_file() else None


def _words(self: Studio, pid: str, doc: dict[str, Any]) -> list[dict[str, Any]]:
    return F.script_words(doc, lambda mid: self._transcript(pid, doc["media"][mid]))


# ------------------------------------------------------------ text-based editing
@tool("read", "READ the current cut as a numbered script: each line gives its first and last word number, time, text and the pause after it. Then delete words with cut_words, like editing a document.",
      _obj(["project_id"], project_id=PID))
def get_script(self, access, project_id):
    rev, doc = self.load(project_id)
    words = _words(self, project_id, doc)
    if not words:
        raise ToolError("No transcript for the footage on the timeline. Use transcribe_media or set_transcript first.")
    lines, first = [], 0
    for k, w in enumerate(words):
        after = words[k + 1]["start"] - w["end"] if k + 1 < len(words) else 0
        if k + 1 == len(words) or w["text"][-1:] in ".?!" or after > 0.7 or k - first >= 24:
            lines.append({"words": [first, k], "start": round(words[first]["start"], 2), "end": round(w["end"], 2),
                          "text": " ".join(q["text"] for q in words[first:k + 1]), **({"pause_after": round(after, 2)} if after > 0.3 else {})})
            first = k + 1
    return {"revision": rev, "word_count": len(words), "lines": lines, **({} if all(w["timed"] for w in words) else {"note": "Some word times are estimates; check those cuts."})}


@tool("edit", "CUT WORDS from the video by number (from get_script): ranges [[first,last],...]. The picture and sound go with them, captions are rebuilt, and locks and protected footage are respected. Numbers change after every cut, so pass the revision get_script gave you.",
      _obj(["project_id", "ranges", "base_revision"], project_id=PID, base_revision=S,
           ranges={"type": "array", "minItems": 1, "maxItems": 200, "items": {"type": "array", "items": I, "minItems": 2, "maxItems": 2}}))
def cut_words(self, access, project_id, ranges, base_revision):
    _, doc = self.load(project_id)
    words = _words(self, project_id, doc)
    ops, gone = [], []
    for a, b in sorted(ranges, reverse=True):
        if not 0 <= a <= b < len(words):
            raise ToolError(f"Range [{a}, {b}] is outside the script (words 0-{len(words) - 1}).")
        before, after = words[a - 1]["end"] if a else 0.0, words[b + 1]["start"] if b + 1 < len(words) else D.duration(doc)
        # Keep the breath before the cut, and give back the gap after it unless it is a real pause.
        start = max(before, words[a]["start"] - 0.03)
        end = after - 0.03 if after - words[b]["end"] < 0.5 else words[b]["end"] + 0.08
        ops.append({"op": "remove_range", "start": round(start, 3), "end": round(max(end, start + 0.05), 3)})
        gone.insert(0, " ".join(w["text"] for w in words[a:b + 1]))
    if any(x[1] >= y[0] for x, y in zip(sorted(ranges), sorted(ranges)[1:])):
        raise ToolError("The ranges overlap.")
    if any(c.get("words") for c in doc["captions"]):
        sizes = sorted(len(c["words"] or []) for c in doc["captions"])
        ops.append({"op": "generate_captions", "words_per_card": max(1, min(12, sizes[int(len(sizes) * 0.8)]))})
    return {**self.apply_edits(access, project_id, ops, f"Cut words: {'; '.join(gone)}"[:200], base_revision), "removed": gone}


# ------------------------------------------------------------ looking closer
@tool("read", "COLOUR SCOPES for one moment: the picture with RGB parade, waveform and vectorscope, plus numbers (black and white clipping, colour cast, skin hue against the skin-tone line). Reads the preview, or source footage when media_id is given.",
      _obj(["project_id", "time"], project_id=PID, time=_d(N, "Seconds on the timeline, or in the source when media_id is given", minimum=0), media_id=S))
def view_scopes(self, access, project_id, time, media_id=None):
    if media_id:
        m, path = self._media(project_id, media_id, "video", "image")
        limit, still = m["duration"], m["kind"] == "image"
    else:
        _, doc = self.load(project_id)
        path, limit, still = self._preview_path(project_id, doc), D.duration(doc), False
        if not path.is_file():
            raise ToolError("The current revision has no preview yet. Call render_preview first.")
    if not still and time > limit:
        raise ToolError(f"{time}s is outside 0-{limit}s.")
    frame = M.grab_frame(path, min(time, max(0, limit - 0.08)), 960, still)
    with tempfile.TemporaryDirectory() as tmp:
        return {"time": time, **F.scope_numbers(frame), "_jpeg": F.scope_image(frame, Path(tmp))}


@tool("read", "FIND MOMENTS worth keeping that words alone do not show: laughs, silent reactions, held beats and emphasis, strongest first, with a frame of each. Judge them yourself; protect the good ones with protect_range or mark them with add_marker.",
      _obj(["project_id", "media_id"], project_id=PID, media_id=S, limit=_d(I, "How many", default=12, minimum=1, maximum=16), wait_seconds=WAIT))
def find_moments(self, access, project_id, media_id, limit=12, wait_seconds=45):
    m, path = self._media(project_id, media_id, "video")
    _, doc = self.load(project_id)

    def work(cancel, progress):
        progress("Listening", 10)
        speech = self._speech(project_id, doc, media_id, cancel)
        level = F.levels(path, cancel) if m["has_audio"] else None
        progress("Watching", 50)
        return {"moments": F.find_moments(speech, self._scan(project_id, doc, media_id, cancel), level, m["duration"])[:40]}
    res = self._job(project_id, "moments", f"Find moments in {media_id}", media_id, work, wait_seconds)
    if not res.get("moments"):
        return res
    top = res["moments"][:limit]
    return {**res, "moments": top, "_jpeg": _sheet([(f"{q['start']}s {q['kind']}", M.grab_frame(path, min((q["start"] + q["end"]) / 2, m["duration"] - 0.08), 480)) for q in top])}


@tool("read", "SEARCH all footage by what was said, file name, tags, bin or notes. Every word must match. Returns source times for speech.",
      _obj(["project_id", "query"], project_id=PID, query=_d(S, "Words to look for", minLength=1, maxLength=200)))
def search_media(self, access, project_id, query):
    _, doc = self.load(project_id)
    wanted, hits = query.lower().split(), []
    for mid, m in doc["media"].items():
        info = m.get("info", {})
        label = " ".join([mid, m["path"], info.get("bin", ""), info.get("note", ""), *info.get("tags", [])]).lower()
        if all(w in label for w in wanted):
            hits.append({"media_id": mid, "match": "label", "info": info})
        for seg in self._transcript(project_id, m) or []:
            if all(w in seg["text"].lower() for w in wanted):
                hits.append({"media_id": mid, "match": "speech", "start": seg["start"], "end": seg["end"], "text": seg["text"]})
    return {"results": hits[:100], "total": len(hits)}


@tool("read", "WHAT CHANGED between two revisions, in plain words: length, clips added, removed, moved or changed, and every other track. Use it to prove a revision did only what was asked.",
      _obj(["project_id", "before"], project_id=PID, before=_d(S, "Earlier revision"), after=_d(S, "Later revision; the current one if omitted")))
def compare_revisions(self, access, project_id, before, after=None):
    after = after or self.load(project_id)[0]
    docs = []
    for rev in (before, after):
        doc = _read(self._dir(project_id) / "revisions" / f"{rev}.json") if re.fullmatch(r"r\d{5,}", rev or "") else None
        if doc is None:
            raise ToolError(f"No revision '{rev}'. See list_revisions.")
        docs.append(D.upgrade(doc))
    return {"before": before, "after": after, **_changes(*docs)}


def _changes(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"duration": [D.duration(old), D.duration(new)], "changes": []}
    say = out["changes"].append
    x, y = ({r["clip"]["id"]: r for r in D.layout(d)} for d in (old, new))

    def name(r):
        c = r["clip"]
        return f"{c['id']} ({c.get('media_id', c['kind'])} {c['in']:.2f}-{c['out']:.2f}s, at {r['start']:.2f}s)"
    for k in [k for k in x if k not in y][:40]:
        say(f"clips: removed or split {name(x[k])}")
    for k in [k for k in y if k not in x][:40]:
        say(f"clips: new {name(y[k])}")
    for k in [k for k in y if k in x]:
        a, b = x[k]["clip"], y[k]["clip"]
        fields = sorted(f for f in a.keys() | b.keys() if a.get(f) != b.get(f))
        if fields:
            say(f"clips: {k} changed {', '.join(fields)}")
        if abs(x[k]["start"] - y[k]["start"]) > 0.01:
            out.setdefault("moved", []).append([k, x[k]["start"], y[k]["start"]])
    for track in ("overlays", "audio", "texts", "captions", "markers", "locks", "protected"):
        a, b = ({i["id"]: i for i in d[track]} for d in (old, new))
        gone, fresh, diff = [k for k in a if k not in b], [k for k in b if k not in a], [k for k in b if k in a and a[k] != b[k]]
        if track == "captions" and (gone or fresh or diff):
            say(f"captions: {len(a)} before, {len(b)} now")
            continue
        for k in gone:
            say(f"{track}: removed {k}")
        for k in fresh:
            say(f"{track}: added {k}")
        for k in diff:
            say(f"{track}: {k} changed {', '.join(sorted(f for f in a[k].keys() | b[k].keys() if a[k].get(f) != b[k].get(f)))}")
    for k in ("output", "master", "caption_style"):
        if old[k] != new[k]:
            say(f"{k}: {', '.join(sorted(f for f in old[k].keys() | new[k].keys() if old[k].get(f) != new[k].get(f)))}")
    return out


# ------------------------------------------------------------ finishing in one call
@tool("edit", "MATCH SHOTS: give clips the tones and colours of a reference clip as it looks now, grade included (B-roll to the interview, camera B to camera A). Reports how far apart they were and are. Adjust strength, or refine with set_grade.",
      _obj(["project_id", "reference_clip_id", "clip_ids"], project_id=PID, reference_clip_id=S, clip_ids={"type": "array", "items": S, "minItems": 1, "maxItems": 100},
           strength=_d(N, "0 none, 1 full", default=0.8, minimum=0.1, maximum=1), wait_seconds=WAIT))
def match_color(self, access, project_id, reference_clip_id, clip_ids, strength=0.8, wait_seconds=45):
    base, doc = self.load(project_id)

    def visual(cid: str) -> dict[str, Any]:
        item = next((c for c in doc["clips"] + doc["overlays"] if c["id"] == cid), None)
        if item is None or not item.get("media_id"):
            raise ToolError(f"'{cid}' is not footage or an image on the timeline.")
        return item
    ref, targets = visual(reference_clip_id), [visual(c) for c in clip_ids if c != reference_clip_id]

    def look(c: dict[str, Any], color: dict[str, Any], tmp: Path, cancel: Any):
        m = doc["media"][c["media_id"]]
        a = c.get("at", c["in"])
        b = a if "at" in c else c["out"] if "out" in c else min(m["duration"], a + c["duration"] * c["speed"])
        lut = None
        if color.get("lut_media_id"):
            lut = "match.cube"
            shutil.copyfile(self.resolve(doc)(color["lut_media_id"]), tmp / lut)
        times = [0.0] if m["kind"] == "image" else [min(a + (b - a) * k, m["duration"] - 0.1) for k in (0.1, 0.35, 0.6, 0.85)]
        return F.rgb_samples(self.resolve(doc)(c["media_id"]), times, _color_filters(color, lut), tmp, cancel)

    def work(cancel, progress):
        ops, report = [], []
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            goal = look(ref, ref.get("color") or {}, tmp, cancel)
            for k, c in enumerate(targets):
                progress("Matching", 100 * k / max(1, len(targets)))
                plain = look(c, {}, tmp, cancel)
                curves = F.match_curves(plain, goal, strength)
                done = look(c, {"curves": curves}, tmp, cancel)
                before = F.difference(look(c, c.get("color") or {}, tmp, cancel), goal) if c.get("color") else F.difference(plain, goal)
                report.append({"clip_id": c["id"], "difference_before": before, "difference_after": F.difference(done, goal)})
                ops.append((c["id"], curves))
        new = D.copy.deepcopy(doc)
        for cid, curves in ops:
            next(c for c in new["clips"] + new["overlays"] if c["id"] == cid)["color"] = {}
            new = D.apply_operations(new, [{"op": "set_grade", "target_id": cid, "curves": curves}])[0]
        D.ops_pro.check_locks(doc, new)
        return {"revision": self._commit_over(project_id, base, new, f"Matched colour to {reference_clip_id}", access.name), "matched": report}
    return self._job(project_id, "match", "Match colour", f"{base}:{reference_clip_id}:{','.join(clip_ids)}:{strength}", work, wait_seconds)


@tool("edit", "MULTICAM: line up cameras that filmed the same event by their sound and cut between them: to whoever is speaking when each camera has its own microphone, otherwise at pauses. Give `cuts` [{t, camera}] to choose yourself. One continuous sound runs underneath. Needs an empty timeline or replace=true.",
      _obj(["project_id", "camera_media_ids"], project_id=PID, camera_media_ids={"type": "array", "items": S, "minItems": 2, "maxItems": 9},
           sound_media_id=_d(S, "Best recording to use throughout; the first camera's sound if omitted"), min_shot=_d(N, "Shortest shot in seconds", default=2, minimum=0.5, maximum=60),
           reaction_every=_d(N, "During long answers, show another camera briefly every this many seconds", minimum=4, maximum=120),
           cuts={"type": "array", "maxItems": 400, "items": _obj(["t", "camera"], t=_d(N, "Seconds from the start of the shared footage", minimum=0), camera=_d(I, "Position in camera_media_ids, from 0", minimum=0))},
           replace=_d(B, "Allow replacing the current timeline", default=False), wait_seconds=WAIT))
def multicam_edit(self, access, project_id, camera_media_ids, sound_media_id=None, min_shot=2, reaction_every=None, cuts=None, replace=False, wait_seconds=45):
    base, start = self.load(project_id)
    cams = [D._media(start, mid, "video") for mid in camera_media_ids]
    sound = sound_media_id or camera_media_ids[0]
    if not D._media(start, sound, "audio", "video")["has_audio"] or not all(m["has_audio"] for m in cams):
        raise ToolError("Every camera needs sound, because the sound is what lines them up.")
    if any(c["camera"] >= len(cams) for c in cuts or []):
        raise ToolError(f"`camera` goes from 0 to {len(cams) - 1}.")
    if start["clips"] and not replace:
        raise ToolError("The timeline already has clips. Pass replace=true to start over (you can still undo).")

    def work(cancel, progress):
        find, offsets, trust = self.resolve(start), {camera_media_ids[0]: 0.0}, {}
        for k, mid in enumerate(dict.fromkeys([*camera_media_ids[1:], sound])):
            if mid not in offsets:
                progress("Lining up the recordings", 5 + 40 * k / len(cams))
                res = smart.find_sync(find(camera_media_ids[0]), find(mid), cancel)
                if res["confidence"] < 0.25:
                    raise ToolError(f"'{mid}' could not be lined up (confidence {res['confidence']}). Nothing was changed. Is it the same event?")
                offsets[mid], trust[mid] = res["offset"], res["confidence"]
        every = [*camera_media_ids, sound]
        a = max(0.0, *(-offsets[m] for m in every))
        b = min(start["media"][m]["duration"] - offsets[m] for m in every)
        if b - a < 1:
            raise ToolError("These recordings overlap for less than a second.")
        told = None
        if cuts:
            shots = sorted((c["t"], c["camera"]) for c in cuts if c["t"] < b - a)
            if not shots or shots[0][0] > 0:
                shots.insert(0, (0.0, 0))
        else:
            progress("Listening for who is speaking", 50)
            tracks = [F.levels(find(m), cancel)[max(0, round((a + offsets[m]) * 10)):max(0, round((b + offsets[m]) * 10))] for m in camera_media_ids]
            shots, told = F.choose_angles(tracks, min_shot, reaction_every)
        ops = []
        for (t, cam), end in zip(shots, [s[0] for s in shots[1:]] + [b - a]):
            mid = camera_media_ids[cam]
            if end - t >= 0.1:
                ops.append({"op": "add_clip", "media_id": mid, "in": round(a + t + offsets[mid], 4), "out": round(min(a + end + offsets[mid], start["media"][mid]["duration"]), 4)})
        doc = D.copy.deepcopy(start)
        for k in ("clips", "overlays", "audio", "texts", "captions", "markers"):
            doc[k] = []
        for k in range(0, len(ops), 500):
            doc = D.apply_operations(doc, ops[k:k + 500])[0]
        fix = [{"op": "replace_clip_audio", "clip_id": c["id"], "media_id": sound, "offset": round(offsets[sound] - offsets[c["media_id"]], 4)} for c in doc["clips"] if c["media_id"] != sound]
        for k in range(0, len(fix), 500):
            doc = D.apply_operations(doc, fix[k:k + 500])[0]
        rev = self._commit_over(project_id, base, doc, f"Multicam edit of {len(cams)} cameras", access.name)
        return {"revision": rev, "duration": D.duration(doc), "offsets": offsets, "confidence": trust, "shots": [{"t": round(t, 2), "camera": c} for t, c in shots][:200],
                **({} if told is None else {"chosen_by": "who is speaking" if told else "pauses, because the cameras hear everyone equally"}),
                "next": "Cut for meaning now: roll_edit moves a switch, split_edit lets a voice lead the picture. check_edit warns about crossing the 180-degree line when cameras have `side` set."}
    return self._job(project_id, "multicam", "Multicam edit", f"{base}:{','.join(camera_media_ids)}", work, wait_seconds)


# ------------------------------------------------------------ media management
@tool("edit", "Make light copies of large footage so previews render fast. Exports always use the originals. Skips footage that is already small.",
      _obj(["project_id"], project_id=PID, media_ids={"type": "array", "items": S}, wait_seconds=WAIT))
def make_proxies(self, access, project_id, media_ids=None, wait_seconds=45):
    _, doc = self.load(project_id)
    chosen = {mid: D._media(doc, mid, "video") for mid in media_ids or [k for k, m in doc["media"].items() if m["kind"] == "video"]}
    todo = {k: m for k, m in chosen.items() if min(m["width"], m["height"]) > PROXY_HEIGHT * 1.3 and _proxy(self, m) is None}

    def work(cancel, progress):
        folder = self.root / "cache" / "agent_proxies"
        folder.mkdir(parents=True, exist_ok=True)
        for k, (mid, m) in enumerate(todo.items()):
            if shutil.disk_usage(self.root).free < 5 * 1024**3:
                raise M.MediaError("Less than 5 GB of disk space is free. Ask the human to free some space.")
            part = folder / f"{m['sha256'][:24]}.part.mkv"
            size = f"scale=-2:{PROXY_HEIGHT}" if m["width"] >= m["height"] else f"scale={PROXY_HEIGHT}:-2"
            tone = "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv," if m.get("hdr") else ""
            try:
                M.run_ffmpeg([*M.SAFE_INPUT, "-i", str(self.resolve(doc)(mid)), "-map", "0:v:0", "-map", "0:a:0?", "-vf", f"{tone}{size},format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
                              "-crf", "22", "-g", "15", "-bf", "0", "-c:a", "copy", str(part)], cancel=cancel,
                             on_time=lambda t: progress(f"Light copy {k + 1} of {len(todo)}", 100 * (k + min(1, t / m["duration"])) / len(todo)))
                if abs(M.probe(part)["duration"] - m["duration"]) > 0.2:
                    raise M.MediaError(f"The light copy of {mid} has the wrong length, so it was not kept.")
                part.replace(folder / f"{m['sha256'][:24]}.mkv")
            finally:
                part.unlink(missing_ok=True)
        return {"made": list(todo), "skipped": [k for k in chosen if k not in todo]}
    return self._job(project_id, "proxies", "Make light copies", ",".join(todo), work, wait_seconds)


@tool("edit", "Find footage that was moved or renamed, by its content, and reconnect it. Give `path` only if you know where it went.",
      _obj(["project_id"], project_id=PID, media_id=_d(S, "One item; every missing one if omitted"), path=_d(S, "New place, relative to the studio folder")))
def relink_media(self, access, project_id, media_id=None, path=None):
    from assets.registry import compute_file_sha256

    if path and not media_id:
        raise ToolError("Say which media_id belongs to that path.")
    _, doc = self.load(project_id)
    items = {media_id: D._media(doc, media_id)} if media_id else doc["media"]
    missing = {k: m for k, m in items.items() if not (self.root / m["path"]).is_file()}
    if not missing:
        return {"relinked": {}, "note": "Nothing is missing."}
    roots = [(self.root / r).resolve() for r in MEDIA_ROOTS] + [(self.root / "projects" / project_id / "media").resolve()]
    if path:
        target = (self.root / path).resolve()
        if not any(target.is_relative_to(r) for r in roots) or not target.is_file():
            raise ToolError("That file does not exist inside raw/, input/, assets/, output/ or this project's media folder.")
        files = [target]
    else:
        kinds = {Path(m["path"]).suffix.lower() for m in missing.values()}
        files = [p for r in roots if r.is_dir() for p in r.rglob("*") if p.suffix.lower() in kinds and p.is_file()]
        names = {Path(m["path"]).name for m in missing.values()}
        files.sort(key=lambda p: p.name not in names)  # the same name elsewhere is the likeliest answer
    found: dict[str, str] = {}
    for f in files:
        left = {m["sha256"]: k for k, m in missing.items() if k not in found}
        if not left:
            break
        hit = left.get(compute_file_sha256(f))
        if hit:
            found[hit] = f.relative_to(self.root).as_posix()
    if path and not found:
        raise ToolError("That is a different file, so nothing was changed. Use import_media for new footage.")
    if found:
        with self._lock(project_id):
            _, doc = self.load(project_id)
            for k, where in found.items():
                doc["media"][k]["path"] = where
            self._commit(project_id, doc, f"Relinked {len(found)} files", access.name)
    return {"relinked": found, "still_missing": [k for k in missing if k not in found]}


@tool("edit", "NEST: render another project at full quality and import it here as one clip, for intros, segments or versions you build separately. Run again after changing it.",
      _obj(["project_id", "source_project_id"], project_id=PID, source_project_id=S, wait_seconds=WAIT))
def nest_project(self, access, project_id, source_project_id, wait_seconds=45):
    if source_project_id == project_id or (access.projects is not None and source_project_id not in access.projects):
        raise ToolError("source_project_id must be another project this key may use.")
    self._dir(project_id)
    rev, doc = self.load(source_project_id)
    if not doc["clips"]:
        raise ToolError("That project's timeline is empty.")
    out = self.root / "projects" / project_id / "media" / f"nest_{source_project_id}_{rev}.mp4"

    def work(cancel, progress):
        if not out.is_file():
            self._render(doc, profile(doc, "export"), out, cancel, progress)
        made = self._register(project_id, out, access.name)
        return {**made, "nested_revision": rev, "next": "Place it with add_clip or add_overlay."}
    return self._job(project_id, "nest", f"Nest {source_project_id}", f"{source_project_id}:{rev}", work, wait_seconds)


# ------------------------------------------------------------ handing over
@tool("export", "HAND OVER to another program or person. premiere_xml opens in Premiere Pro and DaVinci Resolve, edl in almost anything, otio in OpenTimelineIO tools; stems are separate speech, music and effects files; "
                "chapters is a YouTube chapter list; captions is .srt. Says what the format cannot carry.",
      _obj(["project_id", "format"], project_id=PID, format=_d(S, "What to write", enum=["premiere_xml", "edl", "otio", "stems", "chapters", "captions"]), wait_seconds=WAIT))
def export_project(self, access, project_id, format, wait_seconds=45):
    rev, doc = self.load(project_id)
    if not doc["clips"]:
        raise ToolError("The timeline is empty.")
    folder = self.root / "output" / project_id
    stem = f"{project_id}_{rev}_{datetime.now():%Y%m%d_%H%M%S}"
    if format == "stems":
        def work(cancel, progress):
            with tempfile.TemporaryDirectory() as tmp:
                files = self._renderer(doc, profile(doc, "preview"), cancel, progress).stems(Path(tmp))
                folder.mkdir(parents=True, exist_ok=True)
                out = folder / f"{stem}_stems.zip"
                with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
                    for f in files:
                        z.write(f, f.name)
            return {"revision": rev, "file": out.relative_to(self.root).as_posix(), "download": f"/agent/v1/projects/{project_id}/files/exports/{out.name}"}
        return self._job(project_id, "stems", f"Stems {rev}", rev, work, wait_seconds)
    find = self.resolve(doc)
    text, ext = {"premiere_xml": lambda: (interchange.premiere_xml(doc, project_id, find), "xml"), "edl": lambda: (interchange.edl(doc, project_id), "edl"),
                 "otio": lambda: (interchange.otio(doc, project_id, find), "otio"), "chapters": lambda: (interchange.chapters(doc), "txt"),
                 "captions": lambda: (build_srt(doc), "srt")}[format]()
    if not text.strip():
        raise ToolError("There is nothing to write: add chapter markers or captions first.")
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{stem}.{ext}"
    out.write_text(text, encoding="utf-8", newline="\n")
    return {"revision": rev, "file": out.relative_to(self.root).as_posix(), "download": f"/agent/v1/projects/{project_id}/files/exports/{out.name}",
            **({"not_carried_over": interchange.left_behind(doc)} if format in ("premiere_xml", "edl", "otio") else {})}


# ------------------------------------------------------------ for the Studio screen
def screen(self: Studio, pid: str) -> dict[str, Any]:
    """Everything the Studio screen draws, in one read."""
    view = self.get_timeline(None, pid)
    _, doc = self.load(pid)
    state, preview = self._state(pid), self._preview_path(pid, doc)
    for mid, m in view["media"].items():
        m["missing"], m["proxy"] = not (self.root / m["path"]).is_file(), _proxy(self, doc["media"][mid]) is not None
    last = state["history"][state["index"]] if state["index"] >= 0 else None
    exports = sorted((self.root / "output" / pid).glob("*.*"), key=lambda p: p.stat().st_mtime, reverse=True)[:8]
    return {**view, "preview": preview.name if preview.is_file() else None, "can_undo": state["index"] > 0, "can_redo": state["index"] + 1 < len(state["history"]),
            "history": state["history"][-60:], "last": last, "exports": [p.name for p in exports if self.rendered_file(pid, "exports", p.name)]}


def spoken_words(self: Studio, pid: str) -> dict[str, Any]:
    rev, doc = self.load(pid)
    return {"revision": rev, "words": [{"text": w["text"], "start": round(w["start"], 3), "end": round(w["end"], 3)} for w in _words(self, pid, doc)]}


def thumb(self: Studio, pid: str, mid: str, t: float) -> Path:
    m, path = self._media(pid, mid, "video", "image")
    t = 0.0 if m["kind"] == "image" else max(0.0, min(round(t * 2) / 2, m["duration"] - 0.1))
    out = self.root / "cache" / "agent_thumbs" / f"{m['sha256'][:24]}_{t:.1f}.jpg"
    if not out.is_file():
        with _looking:
            jpeg = M.grab_frame(_proxy(self, m) or path, t, 192, m["kind"] == "image")
        out.parent.mkdir(parents=True, exist_ok=True)
        part = out.with_name(f"{out.stem}.{threading.get_ident()}.part")
        part.write_bytes(jpeg)
        part.replace(out)
    return out


def waveform(self: Studio, pid: str, mid: str) -> dict[str, Any]:
    m, path = self._media(pid, mid, "video", "audio")
    if not m["has_audio"]:
        return {"peaks": []}
    return self._cached(pid, m, "peaks1", lambda: {"peaks": F.peaks(path, max(50, min(20000, round(m["duration"] * 20))))})


for _fn in (screen, spoken_words, thumb, waveform, get_script, cut_words, view_scopes, find_moments, search_media, compare_revisions, match_color, multicam_edit, make_proxies, relink_media, nest_project, export_project):
    setattr(Studio, _fn.__name__, _fn)
