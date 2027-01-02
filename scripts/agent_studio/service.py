"""Projects, revisions and the tool registry. REST and MCP both call Studio.call(), so they cannot differ."""

from __future__ import annotations

import io
import json
import re
import shutil
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from filelock import FileLock

from . import document as D
from . import media as M
from . import finishing as F
from . import smart
from .render import Renderer, build_srt, profile, render_key

PROJECT_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
MEDIA_ROOTS = ("raw", "input", "assets", "output")
KEEP_PREVIEWS = 8
TIMELINE_PARTS = ("clips", "overlays", "audio", "texts", "captions", "media", "output", "master", "caption_style", "protected", "markers", "locks", "adjustments", "hidden_tracks")
FORMATS = {"landscape": (1920, 1080), "vertical": (1080, 1920), "square": (1080, 1080)}

GUIDE = """HOW TO EDIT LIKE A GOOD HUMAN EDITOR
Fast start: import_media, get a transcript with word times, then auto_edit. One call gives a complete first cut
(mistakes and dead air removed, subject framed, exposure evened, captions, music). Then do what a machine cannot:
judge the story, reorder, tighten, choose B-roll. Other time savers: find_mistakes, follow_subject, sync_sound,
beat_montage, make_version, apply_style, make_shorts. They all produce ordinary edits you can inspect, change and undo.

You cannot watch video directly, so look and listen with the tools, and check your own work.

MAKE WHAT IS MISSING. You are not limited to the footage: make_music composes to the exact length and returns its beats,
make_sound gives 38 effects, make_graphic draws charts, counters, chats, typed code, lower thirds and confetti,
add_shape draws, make_voiceover speaks, make_title sets designed lettering, make_background paints gradients and moving worlds.
Everything they make is free of licences.
WHEN NO TOOL FITS, WRITE CODE. make_animation films any HTML, CSS, SVG, canvas or WebGL you write; code_effect runs your GLSL over footage.
Try with test=true, look at the frames, fix, repeat, and keep good ones with save_template.
FIND IT YOURSELF. suggest_visuals shows where the film is bare; gather_media fetches clips, pictures, music, sounds and memes for all of it in one call.
edit_media then edits any photo, clip or sound itself: cut-outs, stickers, collages, colour, trims, voices, echoes. find_media and grab_media do one at a time. Do not ask
the human to fetch things. Do tell them about anything whose rights are unclear, and give them get_credits before publishing.
DIRECT IT. plan_video lays out kinds of videos (Tamil vlog, comedy, story, mass intro, review, Short...); study_reference measures how a video the human admires is
edited and match_reference brings that craft to this film; review_edit then tells you where a viewer would get bored.
BE FUNNY WITH CARE. suggest_gags finds openings, add_gag plays 26 classic jokes with timing and sound, bleep_words censors. One good joke beats five. Graphics must show true facts only.
BE CREATIVE ON PURPOSE. Ask what each scene should make the viewer feel, then choose one idea and carry it through:
a colour, a rhythm, a repeated move. apply_style is a good base to refine, not the finished look. Ideas that work:
- Cold open: the strongest line first, a hard cut to silence, then the title on the music's first main section.
- Reveal: riser ending exactly on the cut, impact on it, a freeze frame with the name.
- Comparison: split_screen with labels, then a fullscreen cut to the winner.
- Explain: when a number or a list is spoken, show it with make_graphic at that word; pop_words for the one phrase to remember.
- Energy: sync_to_beat, speed_ramp into the beat, short add_fx hits. Calm: long shots, slow push, room tone, one piano.
- Follow: track_object pins a name, arrow or meme to a moving thing, or hides a face that must not be seen (then CHECK it).
Leave quiet places: if everything is loud, nothing is. Every effect needs a reason you could say aloud.

0. PROMISES. When asked to change one thing and leave another alone, lock it first (lock: a track or a time range).
   An edit that would disturb it is then refused. dry_run shows what an edit would do; compare_revisions proves what it did.
1. LOOK. import_media, then analyze_media (pauses, shot changes, loudness, beats), get a transcript
   (transcribe_media, or set_transcript with your own), and view_media_frames across the whole clip.
2. STORY. Decide the point of the video. Open with the strongest moment in the first 3 seconds. Keep what
   serves the point; cut false starts, repeats, fillers and dead air.
3. ROUGH CUT. add_clip, then remove_source_ranges. Cut between words, never inside one. Leave about 0.1-0.2s
   of air around speech. Silence alone is NOT a reason to cut: look at the frames first, and keep reactions,
   comic timing and meaningful pauses. find_moments points to them. get_script and cut_words edit by text.
   Mark each setup and its payoff with add_marker so a later cut cannot quietly break the story.
4. PACE. Hide jump cuts with a small punch_in (1.1-1.2x) or B-roll. Cut music-led edits on the beats.
   Use hard cuts by default; a transition should mark a change of place, time or topic.
   For energy, add_fx gives 35 effects (short hits with start/end work best), animate_item moves titles and overlays, add_shape draws.
   In conversation let sound lead or trail the picture with split_edit, and fine-tune with roll_edit, slip_clip, slide_clip.
5. PICTURE. Show B-roll when the words name something visible. Keep faces uncovered. Match exposure between
   clips (match_color), then grade gently and check with view_scopes. For vertical output set focus_x on the speaker.
6. SOUND. Clear speech comes first: clean_voice if noisy, bgm at about -16 to -22 dB with ducking, sfx sparingly.
   add_room_tone fills dead silence, set_volume_keyframes rides levels, set_audio gives EQ and compression per clip or bus.
7. TEXT. Few words, large, on screen long enough to read twice. Generate captions LAST, after the cut is
   final, and keep titles clear of them.
8. CHECK. render_preview, view_timeline_frames around every cut, title and overlay, then check_edit. Fix and repeat.
9. export_video only when the checks are clean and the human wants the final file.

Every apply_edits call is one undo step. Send related operations together; if one fails, none apply. Pass
base_revision so you never overwrite someone else's edit. Ids change when clips are split or cut, so re-read
get_timeline. Use only media you have the right to use."""


def _width(times: list[float]) -> int:
    """Frames get smaller as there are more of them, so a sheet stays cheap to look at."""
    return 960 if len(times) == 1 else 480 if len(times) <= 4 else 320


class ToolError(Exception):
    """A tool call that could not be completed; the message is written for the calling AI."""


class Access:
    """What one caller may do."""

    def __init__(self, scopes: Any, projects: list[str] | None = None, name: str = "local") -> None:
        self.scopes, self.projects, self.name = set(scopes), projects, name


def _obj(required: list[str] | None = None, **props: Any) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


S, N, I, B = {"type": "string"}, {"type": "number"}, {"type": "integer"}, {"type": "boolean"}
TIMES = {"type": "array", "items": {"type": "number"}, "minItems": 1, "maxItems": 16}


def _d(base: dict[str, Any], text: str, **extra: Any) -> dict[str, Any]:
    return {**base, "description": text, **extra}


PID = _d(S, "Project id")
TOOLS: dict[str, dict[str, Any]] = {}


def tool(scope: str, doc: str, schema: dict[str, Any]) -> Callable:
    def register(fn: Callable) -> Callable:
        TOOLS[fn.__name__] = {"scope": scope, "description": doc, "schema": schema, "method": fn.__name__}
        return fn
    return register


def check_args(schema: dict[str, Any], args: Any) -> dict[str, Any]:
    from jsonschema import Draft202012Validator

    if not isinstance(args, dict):
        raise ToolError("Arguments must be a JSON object.")
    err = next(iter(Draft202012Validator(schema).iter_errors(args)), None)
    if err:
        where = ".".join(str(p) for p in err.absolute_path)
        raise ToolError(f"Invalid arguments{f' at {where}' if where else ''}: {err.message[:300]}")
    return args


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _sheet(frames: list[tuple[str, bytes]]) -> bytes:
    """Label frames with their times and tile them into one JPEG."""
    from PIL import Image, ImageDraw, ImageFont

    images = [(label, Image.open(io.BytesIO(data)).convert("RGB")) for label, data in frames]
    cols = 1 if len(images) == 1 else 2 if len(images) <= 4 else 4
    w, h = max(i.width for _, i in images), max(i.height for _, i in images)
    rows = -(-len(images) // cols)
    sheet = Image.new("RGB", (w * cols, (h + 24) * rows), "#15181d")
    draw, font = ImageDraw.Draw(sheet), ImageFont.load_default(16)
    for k, (label, img) in enumerate(images):
        x, y = k % cols * w, k // cols * (h + 24)
        sheet.paste(img, (x, y + 24))
        draw.text((x + 6, y + 3), label, fill="white", font=font)
    buf = io.BytesIO()
    sheet.save(buf, "JPEG", quality=82)
    return buf.getvalue()


class Studio:
    def __init__(self, root: Path, jobs: Any) -> None:
        self.root, self.jobs = Path(root).resolve(), jobs

    # ------------------------------------------------------------ calling tools
    def call(self, name: str, args: Any, access: Access) -> dict[str, Any]:
        """Run a tool. The result is JSON-ready, except for an optional "_jpeg" (bytes)."""
        spec = TOOLS.get(name)
        if spec is None:
            raise ToolError(f"Unknown tool '{name}'. Available: {', '.join(TOOLS)}.")
        if spec["scope"] not in access.scopes:
            raise ToolError(f"This API key lacks the '{spec['scope']}' scope. Ask the human for a key that has it.")
        args = check_args(spec["schema"], args or {})
        pid = args.get("project_id")
        if pid is not None:
            if not PROJECT_RE.match(pid):
                raise ToolError("project_id may use letters, digits, _ and - (64 at most).")
            if access.projects is not None and pid not in access.projects:
                raise ToolError(f"This API key is limited to: {', '.join(access.projects)}.")
        try:
            return getattr(self, spec["method"])(access, **args)
        except (D.EditError, M.MediaError) as exc:
            raise ToolError(str(exc)) from None

    # ------------------------------------------------------------ storage
    def _dir(self, pid: str) -> Path:
        d = self.root / "projects" / pid
        if not d.is_dir():
            raise ToolError(f"No project '{pid}'. Use list_projects or create_project.")
        return d / "agent_edit"

    def _lock(self, pid: str) -> FileLock:
        d = self._dir(pid)
        d.mkdir(exist_ok=True)
        return FileLock(str(d / ".lock"), timeout=60)

    def _state(self, pid: str) -> dict[str, Any]:
        return _read(self._dir(pid) / "state.json") or {"history": [], "index": -1, "next": 1}

    def load(self, pid: str) -> tuple[str | None, dict[str, Any]]:
        st = self._state(pid)
        if st["index"] < 0:
            return None, D.new_document()
        rev = st["history"][st["index"]]["revision"]
        return rev, D.upgrade(_read(self._dir(pid) / "revisions" / f"{rev}.json"))

    def _commit(self, pid: str, doc: dict[str, Any], summary: str, author: str) -> str:
        """Call while holding the project lock. Edits made after an undo replace the undone ones."""
        st = self._state(pid)
        rev = f"r{st['next']:05d}"
        _write(self._dir(pid) / "revisions" / f"{rev}.json", doc)
        st["history"] = st["history"][:st["index"] + 1] + [{
            "revision": rev, "summary": summary[:200], "author": author, "duration": D.duration(doc),
            "at": datetime.now(timezone.utc).replace(microsecond=0).isoformat()}]
        st["index"] = len(st["history"]) - 1
        st["next"] += 1
        _write(self._dir(pid) / "state.json", st)
        return rev

    def _move(self, pid: str, step: int) -> dict[str, Any]:
        with self._lock(pid):
            st = self._state(pid)
            target = st["index"] + step
            if not 0 <= target < len(st["history"]):
                raise ToolError("Nothing to undo." if step < 0 else "Nothing to redo.")
            st["index"] = target
            _write(self._dir(pid) / "state.json", st)
        return {"revision": st["history"][target]["revision"], "summary": st["history"][target]["summary"]}

    def resolve(self, doc: dict[str, Any]) -> Callable[[str], Path]:
        def find(media_id: str) -> Path:
            p = self.root / doc["media"][media_id]["path"]
            if not p.is_file():
                raise M.MediaError(f"The file for '{media_id}' is missing: {doc['media'][media_id]['path']}")
            return p
        return find

    def _media(self, pid: str, media_id: str, *kinds: str) -> tuple[dict[str, Any], Path]:
        _, doc = self.load(pid)
        m = D._media(doc, media_id, *kinds)
        return m, self.resolve(doc)(media_id)

    def _job(self, pid: str, kind: str, text: str, key: str, fn: Callable, wait: float) -> dict[str, Any]:
        """Start a background job and wait briefly, so short jobs answer in one call."""
        def run(cancel, update):
            try:
                return fn(cancel, lambda m, p=None: update(m, None if p is None else round(p, 1), kind))
            except M.Cancelled:
                return None
        job = self.jobs.submit(pid, f"agent_{kind}", text, run, dedup_key=f"agent:{kind}:{pid}:{key}")
        return self._wait(job["job_id"], pid, wait)

    def _wait(self, job_id: str, pid: str, wait: float) -> dict[str, Any]:
        deadline = time.monotonic() + wait
        while True:
            job = next((j for j in self.jobs.list_jobs(pid) if j["job_id"] == job_id), None)
            if job is None:
                raise ToolError(f"No job '{job_id}' in project '{pid}'.")
            if job["state"] == "completed":
                return {"state": "completed", "job_id": job_id, **(job["result"] or {})}
            if job["state"] == "failed":
                raise ToolError(f"Job {job_id} failed: {job['error'] or job['message']}")
            if job["state"] == "cancelled" or time.monotonic() >= deadline:
                out = {"state": job["state"], "job_id": job_id, "message": job["message"], "progress_pct": job["progress_pct"]}
                return out if job["state"] == "cancelled" else {**out, "next": "Call get_job to keep waiting."}
            time.sleep(0.15)

    # ------------------------------------------------------------ tools: learning and looking
    @tool("read", "Read this first: how to edit to a professional standard with these tools.", _obj())
    def get_editing_guide(self, access):
        return {"guide": GUIDE}

    @tool("read", "How to use the operations of apply_edits. Pass names for their exact parameters, limits and defaults; without names every operation is listed in one line.",
          _obj(names={"type": "array", "items": S}))
    def describe_operations(self, access, names=None):
        if not names:
            return {"operations": [f"{k}({', '.join(p + ('' if r[1] is D.REQ else '?') for p, r in v['params'].items())})" for k, v in D.OPS.items()], "next": "Pass names for details."}
        if bad := [n for n in names if n not in D.OPS]:
            raise ToolError(f"Unknown operation: {', '.join(bad)}. Known: {', '.join(D.OPS)}.")
        return {"operations": [s for s in D.ops_json_schema() if s["title"] in names],
                **({"text_presets": D.TEXT_PRESETS} if any("text" in n for n in names) else {}), **({"color_presets": D.COLOR_PRESETS} if "set_color" in names else {})}

    @tool("read", "List video projects.", _obj())
    def list_projects(self, access):
        out = []
        root = self.root / "projects"
        for d in sorted(root.iterdir()) if root.is_dir() else []:
            if d.is_dir() and PROJECT_RE.match(d.name) and (access.projects is None or d.name in access.projects):
                rev, doc = self.load(d.name)
                out.append({"project_id": d.name, "name": (_read(d / "project.json") or {}).get("name", d.name),
                            "revision": rev, "duration": D.duration(doc), "media": len(doc["media"])})
        return {"projects": out}

    @tool("read", "List files that import_media can use (folders raw, input, assets, output and the project's own folder).", _obj(["project_id"], project_id=PID))
    def list_available_files(self, access, project_id):
        self._dir(project_id)
        files = []
        for base in [self.root / r for r in MEDIA_ROOTS] + [self.root / "projects" / project_id / "media"]:
            for p in base.rglob("*") if base.is_dir() else []:
                if p.suffix.lower() in M.MEDIA_EXTS and p.is_file() and not p.name.startswith("."):
                    files.append({"path": p.relative_to(self.root).as_posix(), "size_mb": round(p.stat().st_size / 1e6, 2)})
        return {"files": files[:500], "total": len(files)}

    @tool("read", "The edit: main clips with their timeline positions, overlays, audio, texts, captions, media and settings. only and start/end keep the answer short; empty fields are left out.",
          _obj(["project_id"], project_id=PID, only={"type": "array", "items": {"type": "string", "enum": list(TIMELINE_PARTS)}, "description": "Only these parts"},
               start=_d(N, "Only what is on screen or heard from here (timeline seconds)", minimum=0), end=_d(N, "to here", minimum=0)))
    def get_timeline(self, access, project_id, only=None, start=None, end=None):
        out = self._view(project_id)
        a, b = start or 0.0, 1e12 if end is None else end
        if b <= a:
            raise ToolError("end must be after start.")
        if start is not None or end is not None:
            def ends(i):
                return i["end"] if i.get("end") is not None else i["start"] + i["duration"] if i.get("duration") else 1e12
            for k in ("clips", "overlays", "audio", "texts", "captions", "adjustments"):
                out[k] = [i for i in out[k] if i["start"] < b and ends(i) > a]
            shown = {i.get("media_id") for k in ("clips", "overlays", "audio") for i in out[k]}
            out["media"] = {k: m for k, m in out["media"].items() if k in shown}
        if only:
            out = {k: v for k, v in out.items() if k in only or k in ("project_id", "revision", "duration")}
        elif len(out["captions"]) > 40:
            out["captions_note"] = f"{len(out['captions'])} captions left out. Ask with only=[\"captions\"], best with start and end."
            out["captions"] = []
        for k in ("overlays", "audio", "texts"):
            if k in out:
                out[k] = [{a: b for a, b in i.items() if b is not None and b is not False and b != "" and b != [] and b != {}} for i in out[k]]
        return out

    def _view(self, project_id: str) -> dict[str, Any]:
        """Everything on the timeline."""
        rev, doc = self.load(project_id)
        rows = [{"index": i, "start": r["start"], "end": r["end"],
                 **{k: v for k, v in r["clip"].items() if k != "origin" and (v or v == 0 and v is not False)}} for i, r in enumerate(D.layout(doc))]
        media = {k: {a: b for a, b in m.items() if a != "sha256"} for k, m in doc["media"].items()}
        caps = [{k: c[k] for k in ("id", "start", "end", "text")} for c in doc["captions"]]
        return {"project_id": project_id, "revision": rev, "duration": rows[-1]["end"] if rows else 0.0,
                **{k: doc[k] for k in ("output", "master", "overlays", "audio", "texts", "caption_style", "protected", "markers", "locks", "adjustments")}, "hidden_tracks": doc.get("hidden", []),
                "media": media, "clips": rows, "captions": caps}

    @tool("read", "SEE source footage: returns one labelled image with a frame at each requested source time.",
          _obj(["project_id", "media_id", "times"], project_id=PID, media_id=S, times=_d(TIMES, "Source seconds, up to 16")))
    def view_media_frames(self, access, project_id, media_id, times):
        m, path = self._media(project_id, media_id, "video", "image")
        if m["kind"] == "image":
            times = [0.0]
        bad = [t for t in times if t < 0 or t > m["duration"]]
        if bad:
            raise ToolError(f"Times {bad} are outside 0-{m['duration']}s.")
        width = _width(times)
        return {"media_id": media_id, "times": times,
                "_jpeg": _sheet([(f"source {t:.2f}s", M.grab_frame(path, min(t, max(0, m["duration"] - 0.08)), width, m["kind"] == "image")) for t in times])}

    @tool("read", "SEE your edit: frames of the finished composite (cuts, zooms, overlays, text, captions) at timeline times. Needs render_preview for the current revision.",
          _obj(["project_id", "times"], project_id=PID, times=_d(TIMES, "Timeline seconds, up to 16")))
    def view_timeline_frames(self, access, project_id, times):
        rev, doc = self.load(project_id)
        path = self._preview_path(project_id, doc)
        if not path.is_file():
            raise ToolError("The current revision has no preview yet. Call render_preview first.")
        total = D.duration(doc)
        bad = [t for t in times if t < 0 or t > total]
        if bad:
            raise ToolError(f"Times {bad} are outside 0-{total}s.")
        return {"revision": rev, "times": times,
                "_jpeg": _sheet([(f"{t:.2f}s", M.grab_frame(path, min(t, max(0, total - 0.08)), _width(times))) for t in times])}

    @tool("read", "HEAR footage as data: pauses, shot changes, loudness, brightness, and beats for music. Cached.",
          _obj(["project_id", "media_id"], project_id=PID, media_id=S, silence_db=_d(N, "Quieter than this counts as a pause", default=-35, minimum=-80, maximum=-10),
               min_silence=_d(N, "Shortest pause in seconds", default=0.5, minimum=0.1, maximum=10), wait_seconds=_d(N, "How long to wait", default=45, minimum=0, maximum=110)))
    def analyze_media(self, access, project_id, media_id, silence_db=-35, min_silence=0.5, wait_seconds=45):
        m, path = self._media(project_id, media_id, "video", "audio")
        cached = self._dir(project_id) / "analysis" / f"{m['sha256'][:16]}_{silence_db}_{min_silence}.json"
        if cached.is_file():
            return _read(cached)

        def work(cancel, progress):
            res = M.analyze(path, m, silence_db=silence_db, min_silence=min_silence, cancel=cancel, progress=progress)
            _write(cached, res)
            return res
        return self._job(project_id, "analysis", f"Analyse {media_id}", cached.stem, work, wait_seconds)

    @tool("read", "Draft a remove_source_ranges operation from detected pauses, leaving `keep` seconds of air. It is only a suggestion: look at the frames in each pause and drop the ones that carry a reaction or joke.",
          _obj(["project_id", "media_id"], project_id=PID, media_id=S, min_pause=_d(N, "Ignore shorter pauses", default=0.7, minimum=0.1, maximum=10),
               keep=_d(N, "Air left around each cut", default=0.25, minimum=0, maximum=2), silence_db=_d(N, "Pause threshold", default=-35, minimum=-80, maximum=-10)))
    def suggest_pause_cuts(self, access, project_id, media_id, min_pause=0.7, keep=0.25, silence_db=-35):
        self._media(project_id, media_id, "video")
        res = self.analyze_media(access, project_id, media_id, silence_db=silence_db, wait_seconds=110)
        if "pauses" not in res:
            return res if "job_id" in res else {"operation": None, "note": "This media has no sound."}
        ranges = [[round(a + keep / 2, 3), round(b - keep / 2, 3)] for a, b in res["pauses"] if b - a >= max(min_pause, keep + 0.1)]
        return {"operation": {"op": "remove_source_ranges", "media_id": media_id, "ranges": ranges} if ranges else None,
                "seconds_saved": round(sum(b - a for a, b in ranges), 2), "note": "Review the frames in each range before applying."}

    @tool("read", "Get a media item's transcript (source seconds), sentence by sentence. words adds every word's time, which is long; get_script and cut_words cut by word without it.",
          _obj(["project_id", "media_id"], project_id=PID, media_id=S, words=_d(B, "Times of every word", default=False)))
    def get_transcript(self, access, project_id, media_id, words=False):
        m, _ = self._media(project_id, media_id)
        data = self._transcript(project_id, m)
        if data is None:
            raise ToolError("No transcript yet. Use transcribe_media or set_transcript.")
        return {"media_id": media_id, "segments": data if words else [{k: v for k, v in s.items() if k != "words"} for s in data]}

    def _transcript(self, pid: str, m: dict[str, Any]) -> Any:
        return _read(self._dir(pid) / "transcripts" / f"{m['sha256'][:16]}.json")

    @tool("read", "Search free stock video or images (Wikimedia Commons always; Pixabay and Pexels when the human has added keys). Import a result with import_media_url and check its licence.",
          _obj(["query"], query=S, media_type=_d(S, "Kind", enum=["videos", "images"], default="videos")))
    def search_stock(self, access, query, media_type="videos"):
        from assets.sourcing import search_pexels, search_pixabay, search_wikimedia_commons

        found, notes = [], []
        for res in (search_pixabay(self.root, query, media_type=media_type, limit=5), search_pexels(self.root, query, media_type=media_type, limit=5),
                    search_wikimedia_commons(self.root, query, limit=5)):
            found += res.get("candidates", [])
            if res.get("error"):
                notes.append(f"{res.get('provider')}: {res['error']}")
        return {"results": found, "notes": notes}

    @tool("read", "Check a running job, waiting up to wait_seconds for it to finish.",
          _obj(["project_id", "job_id"], project_id=PID, job_id=S, wait_seconds=_d(N, "How long to wait", default=45, minimum=0, maximum=110)))
    def get_job(self, access, project_id, job_id, wait_seconds=45):
        return self._wait(job_id, project_id, wait_seconds)

    @tool("read", "Edit history, newest last; `current` is the live revision.", _obj(["project_id"], project_id=PID))
    def list_revisions(self, access, project_id):
        st = self._state(project_id)
        return {"current": st["history"][st["index"]]["revision"] if st["index"] >= 0 else None, "revisions": st["history"][-100:]}

    @tool("read", "Quality check of the current edit: flash frames, unreadable text, captions that are too fast, black or silent stretches and loudness. Run it after render_preview.",
          _obj(["project_id"], project_id=PID))
    def check_edit(self, access, project_id):
        rev, doc = self.load(project_id)
        rows, total = D.layout(doc), D.duration(doc)
        if not rows:
            raise ToolError("The timeline is empty.")
        issues = []
        for r in rows:
            c, m = r["clip"], doc["media"].get(r["clip"].get("media_id", ""))
            if r["frames"] / float(D.fps_fraction(doc["output"]["fps"])) < 0.25:
                issues.append(f"{c['id']} at {r['start']}s lasts only {r['end'] - r['start']:.2f}s and will look like a glitch.")
            tr = c.get("transition")
            if tr and (r["end"] - r["start"]) < tr["duration"] * 2:
                issues.append(f"The transition into {c['id']} was shortened because a neighbouring clip is short.")
            if m and m["kind"] == "video" and c["fit"] == "cover":
                need = max(doc["output"]["width"] / m["width"], doc["output"]["height"] / m["height"])
                if need > 1.6:
                    issues.append(f"{c['id']} is enlarged {need:.1f}x and will look soft.")
        for t in doc["texts"]:
            if t["start"] >= total:
                issues.append(f"{t['id']} starts after the video ends.")
            elif t["end"] - t["start"] < max(0.8, len(t["text"]) / 20):
                issues.append(f"{t['id']} is on screen too briefly to read ({t['end'] - t['start']:.1f}s for {len(t['text'])} characters).")
            if doc["captions"] and abs(t["y"] - doc["caption_style"]["y"]) < 0.08 and any(c["start"] < t["end"] and c["end"] > t["start"] for c in doc["captions"]):
                issues.append(f"{t['id']} overlaps the captions.")
        for c in doc["captions"]:
            if c["end"] > total + 0.05:
                issues.append(f"Caption {c['id']} runs past the end of the video.")
            elif len(c["text"]) / (c["end"] - c["start"]) > 30:
                issues.append(f"Caption at {c['start']}s is too fast to read: \"{c['text'][:40]}\".")
        for k in ("overlays", "audio"):
            issues += [f"{o['id']} starts after the video ends." for o in doc[k] if o["start"] >= total]
        result: dict[str, Any] = {"revision": rev, "duration": total, "issues": issues}
        path = self._preview_path(project_id, doc)
        if path.is_file():
            log = M.run_ffmpeg(["-i", str(path), "-vf", "blackdetect=d=0.3:pix_th=0.06", "-af",
                                "silencedetect=noise=-50dB:d=2,ebur128=peak=true:framelog=quiet", "-f", "null", "-"])
            for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", log):
                titled = sum(max(0, min(t["end"], float(b)) - max(t["start"], float(a))) for t in doc["texts"])
                if titled < (float(b) - float(a)) / 2:  # a title on a dark card is meant to be dark
                    issues.append(f"Black picture from {a}s to {b}s.")
            issues += [f"No sound for 2s or more from {float(a):.1f}s." for a in re.findall(r"silence_start: (-?[\d.]+)", log)]
            loud = result["loudness"] = M.parse_loudness(log)
            if loud["integrated_lufs"] > -60 and abs(loud["integrated_lufs"] - doc["master"]["target_lufs"]) > 2:
                issues.append(f"Loudness is {loud['integrated_lufs']} LUFS; the target is {doc['master']['target_lufs']}.")
        else:
            result["note"] = "Picture and sound were not checked: call render_preview, then check again."
        story = F.story_notes(doc)
        if story:
            result["story_notes"] = story
        return result

    # ------------------------------------------------------------ tools: editing
    @tool("edit", "Create a video project.", _obj(["project_id"], project_id=_d(S, "New id: letters, digits, _ and -"), name=S,
          width=_d(I, "Even number", default=1920, minimum=128, maximum=4096), height=_d(I, "Even number", default=1080, minimum=128, maximum=4096),
          fps=_d(N, "Frames per second", default=30, minimum=10, maximum=60)))
    def create_project(self, access, project_id, name=None, width=1920, height=1080, fps=30):
        if width % 2 or height % 2:
            raise ToolError("width and height must be even.")
        d = self.root / "projects" / project_id
        try:
            d.mkdir(parents=True)
        except FileExistsError:
            raise ToolError(f"Project '{project_id}' already exists.") from None
        _write(d / "project.json", {"project_id": project_id, "name": name or project_id, "genre": "narrative", "editing_intensity": "auto",
                                    "output_orientation": "portrait" if height > width else "landscape", "output_fps": round(fps), "status": "created"})
        with self._lock(project_id):
            rev = self._commit(project_id, D.new_document(width, height, fps), "Created project", access.name)
        return {"project_id": project_id, "revision": rev}

    def _drawn(self, pid: str, path: Path) -> Path:
        """The film or picture made from a GIF, SVG or moving WebP; the original stays as it is."""
        from assets.registry import compute_file_sha256

        stem = f"{re.sub(r'[^a-zA-Z0-9]+', '_', path.stem).strip('_')[:32] or 'drawn'}_{compute_file_sha256(path)[:8]}"
        folder = self.root / "projects" / pid / "media"
        for ext in (".mov", ".png"):
            if (folder / f"{stem}{ext}").is_file():
                return folder / f"{stem}{ext}"
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder, prefix=".draw_") as tmp:
            part = Path(tmp) / "x.png"
            if path.suffix.lower() == ".svg":
                from . import coded

                coded.draw_svg(path, part)
            else:
                M.draw_animation(path, part)
            made = next(p for p in Path(tmp).iterdir() if p.suffix in (".mov", ".png"))
            return made.replace(folder / f"{stem}{made.suffix}")

    def _register(self, pid: str, path: Path, author: str, name: str | None = None) -> dict[str, Any]:
        from assets.registry import compute_file_sha256

        if M.needs_drawing(path):
            path = self._drawn(pid, path)
        info, sha = M.probe(path), compute_file_sha256(path)
        with self._lock(pid):
            _, doc = self.load(pid)
            for mid, m in doc["media"].items():
                if m["sha256"] == sha:
                    return {"media_id": mid, "already_imported": True, **{k: v for k, v in m.items() if k != "sha256"}}
            mid = f"{re.sub(r'[^a-zA-Z0-9]+', '_', name or path.stem).strip('_')[:20 if name else 32].strip('_') or 'media'}_{sha[:6]}"
            doc["media"][mid] = {"path": path.relative_to(self.root).as_posix(), "sha256": sha, **info}
            # Footage a human locked in the dashboard stays locked here.
            tl = self.root / "projects" / pid / "timeline"
            same = {s["source_id"] for s in (_read(tl / "source_inventory.json") or {}).get("sources", []) if s["source_sha256"] == sha}
            for p in (_read(tl / "edited_timeline.json") or {}).get("protected_intervals", []):
                if p["source_id"] in same:
                    doc["protected"].append({"id": D._id("prot"), "media_id": mid, "start": p["start_seconds"], "end": p["end_seconds"], "reason": p.get("reason", "")})
            rev = self._commit(pid, doc, f"Imported {path.name}", author)
        return {"media_id": mid, "revision": rev, **{k: v for k, v in doc["media"][mid].items() if k != "sha256"}}

    @tool("edit", "Import a file already on the studio computer (see list_available_files). The original is never changed.",
          _obj(["project_id", "path"], project_id=PID, path=_d(S, "Path relative to the studio folder, e.g. raw/clip.mp4")))
    def import_media(self, access, project_id, path):
        self._dir(project_id)
        target = (self.root / path).resolve()
        allowed = [(self.root / r).resolve() for r in MEDIA_ROOTS] + [(self.root / "projects" / project_id / "media").resolve()]
        if not any(target.is_relative_to(a) for a in allowed):
            raise ToolError("Files must be inside raw/, input/, assets/, output/ or this project's media folder.")
        if target.suffix.lower() not in M.MEDIA_EXTS:
            raise ToolError(f"Unsupported file type. Supported: {' '.join(sorted(M.MEDIA_EXTS))}")
        if not target.is_file():
            raise ToolError(f"File not found: {path}")
        return self._register(project_id, target, access.name)

    @tool("edit", "Download a direct media link (100 MB at most) and import it.", _obj(["project_id", "url"], project_id=PID, url=S, description=S))
    def import_media_url(self, access, project_id, url, description=""):
        from assets.remote_import import import_asset_from_url

        self._dir(project_id)
        res = import_asset_from_url(self.root, url, description=description, project_id=project_id, timeout_s=60)
        if not res.get("ok"):
            raise ToolError(f"{res.get('error')} {res.get('guidance', '')}".strip())
        made = self._register(project_id, self.root / res["asset"]["local_path"], access.name)
        if not made.get("already_imported"):  # so a later check can remind everyone to clear the rights
            made = {**made, "revision": self.apply_edits(access, project_id, [{"op": "set_media_info", "media_id": made["media_id"], "source": url[:500]}], "Noted where it came from")["revision"]}
        return {**made,
                "licence_note": "Licence not verified. Tell the human where this came from before publishing."}

    def upload_target(self, project_id: str, filename: str, access: Access) -> Path:
        """Where an uploaded file goes; never replaces an existing file."""
        if "edit" not in access.scopes or not PROJECT_RE.match(project_id) or (access.projects is not None and project_id not in access.projects):
            raise ToolError("This API key may not upload to that project.")
        folder = self._dir(project_id).parent / "media"
        name = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(filename).name).lstrip(".")
        if Path(name).suffix.lower() not in M.MEDIA_EXTS:
            raise ToolError(f"Unsupported file type. Supported: {' '.join(sorted(M.MEDIA_EXTS))}")
        folder.mkdir(exist_ok=True)
        target, k = folder / name, 1
        while target.exists():
            target, k = folder / f"{Path(name).stem}_{k}{Path(name).suffix}", k + 1
        return target

    @tool("edit", "Store a transcript you made, in SOURCE seconds. Words with their own times give word-accurate captions; otherwise they are estimated.",
          _obj(["project_id", "media_id", "segments"], project_id=PID, media_id=S, segments={"type": "array", "minItems": 1, "items": _obj(
              ["start", "end", "text"], start=N, end=N, text=S, words={"type": "array", "items": _obj(["start", "end", "text"], start=N, end=N, text=S)})}))
    def set_transcript(self, access, project_id, media_id, segments):
        m, _ = self._media(project_id, media_id)
        for s in segments:
            if not 0 <= s["start"] < s["end"] <= m["duration"] + 0.5:
                raise ToolError(f"Segment {s['start']}-{s['end']} is outside the media (0-{m['duration']}s).")
            last = s["start"] - 0.5
            for w in s.get("words") or []:
                if not last <= w["start"] < w["end"] <= s["end"] + 0.5:
                    raise ToolError(f"Word '{w['text']}' at {w['start']}-{w['end']} is out of order, empty, or outside its segment ({s['start']}-{s['end']}). Nothing was saved.")
                last = w["start"]
        _write(self._dir(project_id) / "transcripts" / f"{m['sha256'][:16]}.json", sorted(segments, key=lambda s: s["start"]))
        return {"segments": len(segments)}

    @tool("edit", "Transcribe speech on this computer with an installed Whisper model, with word times. translate=true gives English. Fails if no model is installed; then use set_transcript.",
          _obj(["project_id", "media_id"], project_id=PID, media_id=S, language=_d(S, "Language code such as ta or en; omit to detect"), translate=B,
               wait_seconds=_d(N, "How long to wait", default=45, minimum=0, maximum=110)))
    def transcribe_media(self, access, project_id, media_id, language=None, translate=False, wait_seconds=45):
        m, path = self._media(project_id, media_id, "video", "audio")
        if not m["has_audio"]:
            raise ToolError("This media has no sound.")
        model = next((p.parent for p in sorted((self.root / "models").rglob("model.bin"))), None)
        if model is None:
            raise ToolError("No Whisper model is installed under models/. Ask the human to add one, or transcribe the speech yourself and call set_transcript.")

        def work(cancel, progress):
            from faster_whisper import WhisperModel

            progress("Loading speech model", None)
            segs, info = WhisperModel(str(model), device="cpu", compute_type="int8").transcribe(
                str(path), language=language, task="translate" if translate else "transcribe", word_timestamps=True, vad_filter=True)
            out = []
            for s in segs:
                if cancel.is_set():
                    raise M.Cancelled()
                out.append({"start": round(s.start, 3), "end": round(s.end, 3), "text": s.text.strip(),
                            "words": [{"start": round(w.start, 3), "end": round(w.end, 3), "text": w.word.strip()} for w in s.words or []]})
                progress("Transcribing", min(99, 100 * s.end / m["duration"]))
            _write(self._dir(project_id) / "transcripts" / f"{m['sha256'][:16]}.json", out)
            return {"language": info.language, "segments": out}
        return self._job(project_id, "transcription", f"Transcribe {media_id}", f"{media_id}:{language}:{translate}", work, wait_seconds)

    @tool("edit", "EDIT the video. Applies operations in order as one undoable step; if any fails, none apply. Each item is {\"op\": name, ...parameters}; see describe_operations. Ops: "
          + "; ".join(f"{k}({', '.join(p + ('' if r[1] is D.REQ else '?') for p, r in v['params'].items())})" for k, v in D.OPS.items()),
          _obj(["project_id", "operations"], project_id=PID, operations={"type": "array", "minItems": 1, "maxItems": 500, "items": {
              "type": "object", "required": ["op"], "properties": {"op": {"type": "string", "enum": list(D.OPS)}}}},
               summary=_d(S, "Short note for the history"), base_revision=_d(S, "Fail if the project has moved past this revision"),
               dry_run=_d(B, "Only report what would change; save nothing", default=False)))
    def apply_edits(self, access, project_id, operations, summary=None, base_revision=None, dry_run=False):
        with self._lock(project_id):
            rev, doc = self.load(project_id)
            if base_revision is not None and base_revision != rev:
                raise ToolError(f"The project is now at {rev}, not {base_revision}. Call get_timeline and redo your edit on top of it.")
            new, results, warnings = D.apply_operations(doc, operations, admin="admin" in access.scopes,
                                                        transcript=lambda mid: self._transcript(project_id, doc["media"][mid]))
            if dry_run:
                return {"dry_run": True, "revision": rev, **service_pro._changes(doc, new), "warnings": warnings}
            rev = self._commit(project_id, new, summary or ", ".join(dict.fromkeys(o["op"] for o in operations)), access.name)
        return {"revision": rev, "duration": D.duration(new), "results": results, "warnings": warnings}

    @tool("edit", "Undo the last edit.", _obj(["project_id"], project_id=PID))
    def undo(self, access, project_id):
        return self._move(project_id, -1)

    @tool("edit", "Redo an undone edit.", _obj(["project_id"], project_id=PID))
    def redo(self, access, project_id):
        return self._move(project_id, 1)

    @tool("edit", "Bring back an earlier revision as a new one; nothing is lost.", _obj(["project_id", "revision"], project_id=PID, revision=S))
    def restore_revision(self, access, project_id, revision):
        with self._lock(project_id):
            if revision not in {h["revision"] for h in self._state(project_id)["history"]}:
                raise ToolError(f"No revision '{revision}'. See list_revisions.")
            doc = D.upgrade(_read(self._dir(project_id) / "revisions" / f"{revision}.json"))
            D.ops_pro.check_locks({**self.load(project_id)[1], "locks": [x for x in self.load(project_id)[1]["locks"] if x["by_human"] and "admin" not in access.scopes]}, doc)
            doc["media"] = {**self.load(project_id)[1]["media"], **doc["media"]}
            return {"revision": self._commit(project_id, doc, f"Restored {revision}", access.name), "duration": D.duration(doc)}

    @tool("edit", "Start from the cut made in the studio dashboard: brings its sources, cuts, mutes and locks into this editor, replacing the current main clips.",
          _obj(["project_id"], project_id=PID))
    def import_dashboard_timeline(self, access, project_id):
        tl = self._dir(project_id).parent / "timeline"
        inv, edited = _read(tl / "source_inventory.json"), _read(tl / "edited_timeline.json")
        if not inv or not edited or not edited["segments"]:
            raise ToolError("This project has no dashboard timeline.")
        ids = {s["source_id"]: self._register(project_id, (self.root / s["source_file_path"]).resolve(), access.name)["media_id"] for s in inv["sources"]}
        with self._lock(project_id):
            _, doc = self.load(project_id)
            doc["clips"] = []
            ops = []
            for s in edited["segments"]:
                if s["kind"] == "gap":
                    ops.append({"op": "add_solid", "duration": s["duration_seconds"], "color": doc["output"]["background"]})
                else:
                    ops.append({"op": "add_clip", "media_id": ids[s["source_id"]], "in": s["source_in_seconds"], "out": s["source_out_seconds"],
                                "muted": bool(s.get("audio_muted")), "volume_db": max(-60, min(24, s.get("audio_gain_db") or 0))})
            for k in range(0, len(ops), 500):
                doc, _, _ = D.apply_operations(doc, ops[k:k + 500])
            rev = self._commit(project_id, doc, "Imported the dashboard timeline", access.name)
        return {"revision": rev, "clips": len(doc["clips"]), "duration": D.duration(doc)}

    # ------------------------------------------------------------ tools: hours of work in one call
    def _cached(self, pid: str, m: dict[str, Any], what: str, make: Callable[[], Any]) -> Any:
        path = self._dir(pid) / "analysis" / f"{m['sha256'][:16]}_{what}.json"
        data = _read(path)
        if data is None:
            data = make()
            _write(path, data)
        return data

    def _scan(self, pid: str, doc: dict[str, Any], mid: str, cancel: Any = None) -> dict[str, Any]:
        m = doc["media"][mid]
        return self._cached(pid, m, "scan1", lambda: smart.scan_picture(self.resolve(doc)(mid), m, cancel))

    def _speech(self, pid: str, doc: dict[str, Any], mid: str, cancel: Any = None) -> list[list[float]]:
        m = doc["media"][mid]
        return self._cached(pid, m, "speech1", lambda: smart.find_speech(self.resolve(doc)(mid), cancel)) if m["has_audio"] else []

    def _commit_over(self, pid: str, base: str | None, doc: dict[str, Any], summary: str, author: str) -> str:
        with self._lock(pid):
            now = self.load(pid)[0]
            if now != base:
                raise ToolError(f"Someone edited the project meanwhile (now {now}); nothing was overwritten. Run this again.")
            return self._commit(pid, doc, summary, author)

    def _preview_in_job(self, pid: str, doc: dict[str, Any], cancel: Any, progress: Any) -> str:
        path = self._preview_path(pid, doc)
        if not path.is_file():
            self._render(doc, profile(doc, "preview"), path, cancel, progress)
        return path.relative_to(self.root).as_posix()

    def _follow_ops(self, pid: str, doc: dict[str, Any], clips: list[dict[str, Any]], cancel: Any = None) -> list[dict[str, Any]]:
        """Focus tracks for clips that lose picture to cropping."""
        ops = []
        for c in clips:
            m = doc["media"].get(c.get("media_id", ""))
            if c["kind"] != "media" or abs(m["width"] / m["height"] - doc["output"]["width"] / doc["output"]["height"]) < 0.02:
                continue
            ops.append({"op": "set_focus_track", "clip_id": c["id"], "points": smart.subject_points(self._scan(pid, doc, c["media_id"], cancel), c["in"], c["out"])})
        return ops

    @tool("edit", "ONE-CALL FIRST CUT. From raw clips, in order: cuts dead air (but keeps pauses where something happens on screen), fillers, restarts and repeated takes (needs word-timed transcripts), keeps the subject framed, hides jump cuts, evens exposure, adds captions, title and ducked music, and renders a preview. One undo step. Reports what it cut and kept so you can review.",
          _obj(["project_id", "media_ids"], project_id=PID, media_ids={"type": "array", "items": S, "minItems": 1, "maxItems": 50},
               format=_d(S, "Output shape", enum=["keep", *FORMATS], default="keep"), pace=_d(S, "How tight the cutting is", enum=list(smart.PACES), default="normal"),
               title=_d(S, "Opening title"), music_media_id=_d(S, "Imported music"), captions=_d(B, "Add captions where transcripts exist", default=True),
               replace=_d(B, "Allow replacing the clips, titles and audio already on the timeline", default=False),
               wait_seconds=_d(N, "How long to wait", default=45, minimum=0, maximum=110)))
    def auto_edit(self, access, project_id, media_ids, format="keep", pace="normal", title=None, music_media_id=None, captions=True, replace=False, wait_seconds=45):
        base, start = self.load(project_id)
        for mid in media_ids:
            D._media(start, mid, "video")
        if music_media_id:
            D._media(start, music_media_id, "audio", "video")
        if start["clips"] and not replace:
            raise ToolError("The timeline already has clips. Pass replace=true to start over (you can still undo).")

        def work(cancel, progress):
            doc = D.copy.deepcopy(start)
            for k in ("clips", "overlays", "audio", "texts", "captions"):
                doc[k] = []
            ops: list[dict[str, Any]] = []
            if format != "keep":
                ops.append({"op": "set_output", "width": FORMATS[format][0], "height": FORMATS[format][1]})
            report: dict[str, Any] = {"cut": [], "kept_pauses": [], "notes": []}
            spoken = False
            for k, mid in enumerate(media_ids):
                progress(f"Watching clip {k + 1} of {len(media_ids)}", 40 * k / len(media_ids))
                m, scan, speech = doc["media"][mid], self._scan(project_id, doc, mid, cancel), self._speech(project_id, doc, mid, cancel)
                ops.append({"op": "add_clip", "media_id": mid})
                found = []
                if speech:
                    pauses, kept = smart.dead_air(speech, scan, m["duration"], pace)
                    found += [{"kind": "dead air", "start": a, "end": b} for a, b in pauses]
                    report["kept_pauses"] += [{"media_id": mid, "start": a, "end": b} for a, b in kept]
                else:
                    report["notes"].append(f"No speech in {mid}; kept whole.")
                segs = self._transcript(project_id, m)
                spoken = spoken or bool(segs)
                if segs and speech and (off := smart.misplaced_words(segs, speech)) > 0.08:
                    report["notes"].append(f"WARNING: {off:.0%} of the words in the transcript of {mid} are timed where nobody is speaking. Fix its times, or cuts and captions will be wrong.")
                if segs:
                    found += smart.find_mistakes(segs)
                    if not any(s.get("words") for s in segs):
                        report["notes"].append(f"The transcript of {mid} has no word times, so fillers and retakes were not looked for.")
                elif speech:
                    report["notes"].append(f"{mid} has speech but no transcript: no captions, and fillers and retakes were not looked for.")
                locks = [(p["start"], p["end"]) for p in doc["protected"] if p["media_id"] == mid]
                ranges = smart.merge([[f["start"], f["end"]] for f in found], locks, [w for s in segs or [] for w in s.get("words") or []])
                if ranges and media_ids.index(mid) == k:
                    ops.append({"op": "remove_source_ranges", "media_id": mid, "ranges": ranges})
                    report["cut"] += [{"media_id": mid, **f} for f in found if any(a <= f["start"] and f["end"] <= b for a, b in ranges)]
            doc, _, _ = D.apply_operations(doc, ops)
            if not doc["clips"]:
                raise ToolError("Nothing was left after cutting. Use a calmer pace.")

            progress("Framing and matching", 45)
            ops = self._follow_ops(project_id, doc, doc["clips"], cancel)
            tracked = {o["clip_id"] for o in ops}
            light = {}
            for c in doc["clips"]:
                light[c["id"]] = float(smart._slice(self._scan(project_id, doc, c["media_id"], cancel), "luma", c["in"], c["out"]).mean())
            by_media: dict[str, list[float]] = {}
            for c in doc["clips"]:
                by_media.setdefault(c["media_id"], []).append(light[c["id"]])
            # Match whole recordings, not pieces: correcting each piece would make one shot flicker.
            means = {mid: sum(v) / len(v) for mid, v in by_media.items()}
            # Only even recordings out against each other: a lone dark picture may be dark by design (a night scene, a dark app).
            goal = sorted(means.values())[len(means) // 2]
            report["notes"] += [f"{mid} looks dark. If that is not intended, raise exposure with set_color." for mid, v in means.items() if v < 0.2]
            tight = False
            for prev, c in zip([None, *doc["clips"]], doc["clips"]):
                ev = max(-0.7, min(0.7, 0.7 * smart.np.log2(goal / max(0.02, means[c["media_id"]]))))
                ops.append({"op": "set_color", "clip_id": c["id"], "preset": "natural", **({"exposure": round(float(ev), 2)} if abs(ev) > 0.12 else {})})
                tight = bool(prev and prev["media_id"] == c["media_id"] and not tight)
                if tight:
                    scan = self._scan(project_id, doc, c["media_id"], cancel)
                    x = 0.5 if c["id"] in tracked else float(smart.np.median(smart._slice(scan, "x", c["in"], c["out"])))
                    ops.append({"op": "set_zoom", "clip_id": c["id"], "keyframes": [{"t": 0, "scale": 1.12, "x": round(x, 3), "y": 0.42}]})
            total = D.duration(doc)
            tall = doc["output"]["height"] > doc["output"]["width"]
            if title:
                ops.append({"op": "add_text", "text": title, "start": 0, "end": round(max(0.2, min(total, max(2.5, len(title) / 12))), 2), "y": 0.18, "size": 0.045 if tall else 0.085})
            if music_media_id:
                ops.append({"op": "add_audio", "media_id": music_media_id, "role": "bgm"})
            if captions and spoken:
                ops += [{"op": "set_caption_style", "size": 0.034 if tall else 0.055, "y": 0.72 if tall else 0.84}, {"op": "generate_captions", "words_per_card": 3 if tall else 5}]
            for k in range(0, len(ops), 500):
                doc, _, _ = D.apply_operations(doc, ops[k:k + 500], transcript=lambda mid: self._transcript(project_id, doc["media"][mid]))
            rev = self._commit_over(project_id, base, doc, f"Auto edit ({pace})", access.name)
            preview = self._preview_in_job(project_id, doc, cancel, lambda m, p=None: progress(m, 50 + (p or 0) / 2))
            raw = sum(doc["media"][mid]["duration"] for mid in media_ids)
            return {"revision": rev, "duration": D.duration(doc), "raw_duration": round(raw, 2), "clips": len(doc["clips"]), "preview": preview, **report,
                    "next": "Review with view_timeline_frames and check_edit, then refine the story with apply_edits."}
        return self._job(project_id, "auto_edit", "Automatic first cut", str(base), work, wait_seconds)

    @tool("read", "Find fillers (um, uh), restarted sentences and repeated takes in a word-timed transcript, with a ready remove_source_ranges operation. Delete from it anything that was deliberate.",
          _obj(["project_id", "media_id"], project_id=PID, media_id=S))
    def find_mistakes(self, access, project_id, media_id):
        m, _ = self._media(project_id, media_id)
        segs = self._transcript(project_id, m)
        if not segs or not any(s.get("words") for s in segs):
            raise ToolError("This needs a transcript with word times. Use transcribe_media, or set_transcript with 'words'.")
        found = smart.find_mistakes(segs)
        ranges = smart.merge([[f["start"], f["end"]] for f in found], words=[w for s in segs for w in s.get("words") or []])
        return {"mistakes": found, "operation": {"op": "remove_source_ranges", "media_id": media_id, "ranges": ranges} if ranges else None}

    @tool("edit", "Reframe automatically: follow the subject so a wide shot works in a vertical or square frame. It tracks movement and skin tones, not identity, so check the frames; set_focus_track corrects it.",
          _obj(["project_id"], project_id=PID, clip_id=_d(S, "A clip id, or all", default="all"), wait_seconds=_d(N, "How long to wait", default=45, minimum=0, maximum=110)))
    def follow_subject(self, access, project_id, clip_id="all", wait_seconds=45):
        base, doc = self.load(project_id)
        clips = D._targets(doc, clip_id)

        def work(cancel, progress):
            progress("Following the subject", None)
            ops = self._follow_ops(project_id, doc, clips, cancel)
            if not ops:
                return {"revision": base, "note": "No clip is being cropped, so there is nothing to reframe."}
            new = doc
            for k in range(0, len(ops), 500):
                new = D.apply_operations(new, ops[k:k + 500])[0]
            return {"revision": self._commit_over(project_id, base, new, "Followed the subject", access.name), "clips": len(ops)}
        return self._job(project_id, "reframe", "Follow the subject", f"{base}:{clip_id}", work, wait_seconds)

    @tool("edit", "Line up a separate recording (lapel mic, field recorder) with camera footage by listening to both, and use it as that footage's sound. Stays in sync through later cuts.",
          _obj(["project_id", "camera_media_id", "sound_media_id"], project_id=PID, camera_media_id=S, sound_media_id=S,
               wait_seconds=_d(N, "How long to wait", default=45, minimum=0, maximum=110)))
    def sync_sound(self, access, project_id, camera_media_id, sound_media_id, wait_seconds=45):
        base, doc = self.load(project_id)
        for mid in (camera_media_id, sound_media_id):
            if not D._media(doc, mid, "video", "audio")["has_audio"]:
                raise ToolError(f"'{mid}' has no sound to match.")
        clips = [c for c in doc["clips"] if c.get("media_id") == camera_media_id and c["kind"] == "media"]

        def work(cancel, progress):
            progress("Matching the recordings", None)
            find = self.resolve(doc)
            res = smart.find_sync(find(camera_media_id), find(sound_media_id), cancel)
            if res["confidence"] < 0.25:
                raise ToolError(f"No reliable match (confidence {res['confidence']}). Nothing was changed. Are these the same event?")
            if not clips:
                return {**res, "note": "That footage is not on the timeline yet. After adding it, use replace_clip_audio with this offset."}
            new = doc
            for k in range(0, len(clips), 500):
                new = D.apply_operations(new, [{"op": "replace_clip_audio", "clip_id": c["id"], "media_id": sound_media_id, "offset": res["offset"]} for c in clips[k:k + 500]])[0]
            return {**res, "clips": len(clips), "revision": self._commit_over(project_id, base, new, "Synced separate sound", access.name)}
        return self._job(project_id, "sync", "Sync sound", f"{base}:{camera_media_id}:{sound_media_id}", work, wait_seconds)

    @tool("edit", "Build a montage cut to the music: the liveliest moment of each clip, changing exactly on the beat. Needs an empty timeline, or replace=true.",
          _obj(["project_id", "media_ids", "music_media_id"], project_id=PID, media_ids={"type": "array", "items": S, "minItems": 1, "maxItems": 100}, music_media_id=S,
               beats_per_shot=_d(I, "Beats each shot lasts", default=4, minimum=1, maximum=32), replace=_d(B, "Allow replacing the current timeline", default=False),
               wait_seconds=_d(N, "How long to wait", default=45, minimum=0, maximum=110)))
    def beat_montage(self, access, project_id, media_ids, music_media_id, beats_per_shot=4, replace=False, wait_seconds=45):
        base, start = self.load(project_id)
        for mid in media_ids:
            D._media(start, mid, "video", "image")
        music = D._media(start, music_media_id, "audio")
        if start["clips"] and not replace:
            raise ToolError("The timeline already has clips. Pass replace=true to start over (you can still undo).")

        def work(cancel, progress):
            doc = D.copy.deepcopy(start)
            for k in ("clips", "overlays", "audio", "texts", "captions"):
                doc[k] = []
            progress("Finding the beat", 5)
            path = self.resolve(doc)(music_media_id)
            heard = self._cached(project_id, music, "beats1", lambda: M.analyze(path, music, silence_db=-50, min_silence=1, cancel=cancel))
            beats = heard["beats"]
            if len(beats) < beats_per_shot + 1:
                raise ToolError("No steady beat was found in this music. Place the cuts yourself with add_clip.")
            marks = beats[::beats_per_shot]
            # Music starts on the first beat, so cut k falls at marks[k] - marks[0]; snapping to frames must not add up.
            fps = float(D.fps_fraction(doc["output"]["fps"]))
            cuts = [round((t - marks[0]) * fps) / fps for t in marks]
            ops, used = [], 0
            for k, mid in enumerate(media_ids):
                if k + 1 >= len(cuts):
                    break
                progress("Choosing moments", 10 + 35 * k / len(media_ids))
                m, need = doc["media"][mid], cuts[k + 1] - cuts[k]
                if m["kind"] == "image":
                    ops.append({"op": "add_clip", "media_id": mid, "duration": need})
                elif m["duration"] < need:  # too short: slow it down just enough to reach the beat
                    ops.append({"op": "add_clip", "media_id": mid, "speed": max(0.1, m["duration"] / need)})
                else:
                    a = smart.best_moment(self._scan(project_id, doc, mid, cancel), m["duration"], need)
                    a = min(a, m["duration"] - need)
                    ops.append({"op": "add_clip", "media_id": mid, "in": a, "out": a + need})
                used += 1
            ops += [{"op": "set_clip", "clip_id": "all", "muted": True},
                    {"op": "add_audio", "media_id": music_media_id, "role": "bgm", "in": marks[0], "volume_db": 0, "duck": False, "loop": False, "fade_in": 0, "fade_out": 1}]
            doc, _, _ = D.apply_operations(doc, ops)
            doc = D.apply_operations(doc, f)[0] if (f := self._follow_ops(project_id, doc, doc["clips"], cancel)) else doc
            rev = self._commit_over(project_id, base, doc, "Beat montage", access.name)
            preview = self._preview_in_job(project_id, doc, cancel, lambda m, p=None: progress(m, 50 + (p or 0) / 2))
            out = {"revision": rev, "duration": D.duration(doc), "tempo_bpm": heard["tempo_bpm"], "shots": used, "preview": preview}
            return out if used == len(media_ids) else {**out, "note": f"The music ended first; {len(media_ids) - used} clips were not used."}
        return self._job(project_id, "montage", "Beat montage", str(base), work, wait_seconds)

    @tool("edit", "Make another version of a finished edit, e.g. a vertical Short from a wide video: copies the project, changes the shape, follows the subject and resizes text. The original is untouched.",
          _obj(["project_id", "new_project_id", "format"], project_id=PID, new_project_id=_d(S, "Id for the copy"), format=_d(S, "Shape", enum=list(FORMATS)),
               wait_seconds=_d(N, "How long to wait", default=45, minimum=0, maximum=110)))
    def make_version(self, access, project_id, new_project_id, format, wait_seconds=45):
        if not PROJECT_RE.match(new_project_id) or (access.projects is not None and new_project_id not in access.projects):
            raise ToolError("new_project_id is not valid for this API key.")
        _, doc = self.load(project_id)
        if not doc["clips"]:
            raise ToolError("The timeline is empty.")
        w, h = FORMATS[format]
        old = doc["output"]
        self.create_project(access, new_project_id, width=w, height=h, fps=old["fps"])
        shrink = min(1.0, ((w / h) / (old["width"] / old["height"])) ** 0.5)
        doc = D.apply_operations(doc, [{"op": "set_output", "width": w, "height": h}])[0]
        for t in [*doc["texts"], doc["caption_style"]]:
            t["size"] = round(max(0.01, t["size"] * shrink), 4)
        for m in doc["media"].values():  # transcripts belong to the footage, so they come along
            src = self._dir(project_id) / "transcripts" / f"{m['sha256'][:16]}.json"
            if src.is_file():
                _write(self._dir(new_project_id) / "transcripts" / src.name, _read(src))
        with self._lock(new_project_id):
            self._commit(new_project_id, doc, f"{format} version of {project_id}", access.name)
        res = self.follow_subject(access, new_project_id, wait_seconds=wait_seconds)
        return {"project_id": new_project_id, "width": w, "height": h, **res}

    # ------------------------------------------------------------ tools: rendering
    def _preview_path(self, pid: str, doc: dict[str, Any]) -> Path:
        return self._dir(pid) / "previews" / f"preview_{render_key(doc, profile(doc, 'preview'))}.mp4"

    def _render(self, doc: dict[str, Any], prof: dict[str, Any], out: Path, cancel: Any, progress: Any) -> dict[str, Any]:
        if shutil.disk_usage(self.root).free < 2 * 1024**3:
            raise M.MediaError("Less than 2 GB of disk space is free. Ask the human to free some space.")
        return self._renderer(doc, prof, cancel, progress).render(out)

    def _renderer(self, doc: dict[str, Any], prof: dict[str, Any], cancel: Any, progress: Any) -> Renderer:
        light = "ext" not in prof  # only previews may use light copies
        return Renderer(doc, resolve=self.resolve(doc), cache_dir=self.root / "cache" / "agent_segments", prof=prof, cancel=cancel, progress=progress,
                        proxy=(lambda mid: service_pro._proxy(self, doc["media"][mid])) if light else (lambda mid: None))

    @tool("render", "Render a fast 480p preview of the current revision. Only changed clips are redone. Then use view_timeline_frames and check_edit.",
          _obj(["project_id"], project_id=PID, wait_seconds=_d(N, "How long to wait", default=45, minimum=0, maximum=110)))
    def render_preview(self, access, project_id, wait_seconds=45):
        rev, doc = self.load(project_id)
        path = self._preview_path(project_id, doc)
        rel = path.relative_to(self.root).as_posix()
        link = f"/agent/v1/projects/{project_id}/files/previews/{path.name}"
        if path.is_file():
            path.touch()
            return {"state": "completed", "revision": rev, "file": rel, "download": link, "cached": True}

        def work(cancel, progress):
            res = self._render(doc, profile(doc, "preview"), path, cancel, progress)
            for old in sorted(path.parent.glob("preview_*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)[KEEP_PREVIEWS:]:
                old.unlink(missing_ok=True)
            return {"revision": rev, "file": rel, "download": link, **res}
        return self._job(project_id, "preview", f"Preview {rev}", path.stem, work, wait_seconds)

    @tool("export", "Export the final video at full quality from the original media, with an .srt file when there are captions. Do this only when the human wants the finished file.",
          _obj(["project_id"], project_id=PID, name=_d(S, "File name without extension"), codec=_d(S, "h264 plays everywhere; h265 and av1 are smaller; vp9 is .webm for the web; prores and dnxhr are large masters for other editors", enum=["h264", "h265", "vp9", "av1", "prores", "dnxhr"], default="h264"),
               bitrate_mbps=_d(N, "Target bitrate; best quality if omitted. Not for prores/dnxhr", minimum=0.5, maximum=200),
               captions=_d(S, "burned into the picture, as a track the viewer can switch on, or left out", enum=["burned", "track", "none"], default="burned"),
               encoder=_d(S, "nvenc uses an NVIDIA GPU, falling back to the CPU", enum=["cpu", "nvenc"], default="cpu"),
               wait_seconds=_d(N, "How long to wait", default=45, minimum=0, maximum=110)))
    def export_video(self, access, project_id, name=None, codec="h264", bitrate_mbps=None, captions="burned", encoder="cpu", wait_seconds=45):
        rev, doc = self.load(project_id)
        stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", name or project_id).strip("_")[:60] or project_id
        stem = f"{stem}_{rev}_{datetime.now():%Y%m%d_%H%M%S}"
        prof = profile(doc, "export", encoder, codec, bitrate_mbps)
        out = self.root / "output" / project_id / f"{stem}.{prof['ext']}"

        def work(cancel, progress):
            res = self._render(doc if captions == "burned" else {**doc, "captions": []}, prof, out, cancel, progress)
            if doc["captions"]:
                srt = out.with_suffix(".srt")
                srt.write_text(build_srt(doc), encoding="utf-8")
                if captions == "track":
                    part = out.with_name(f"{out.stem}.part{out.suffix}")
                    M.run_ffmpeg(["-i", str(out), "-i", str(srt), "-map", "0", "-map", "1:0", "-c", "copy", "-c:s", "webvtt" if out.suffix == ".webm" else "mov_text",
                                  "-movflags", "+faststart", str(part)], cancel=cancel)
                    part.replace(out)
            return {"revision": rev, "file": out.relative_to(self.root).as_posix(), "download": f"/agent/v1/projects/{project_id}/files/exports/{out.name}", **res}
        return self._job(project_id, "export", f"Export {rev}", f"{rev}:{codec}:{encoder}:{bitrate_mbps}:{captions}", work, wait_seconds)

    @tool("render", "Cancel a running job.", _obj(["project_id", "job_id"], project_id=PID, job_id=S))
    def cancel_job(self, access, project_id, job_id):
        if not any(j["job_id"] == job_id for j in self.jobs.list_jobs(project_id)):
            raise ToolError(f"No job '{job_id}' in project '{project_id}'.")
        self.jobs.cancel(job_id)
        return {"job_id": job_id, "state": "cancelling"}

    def edits_overview(self) -> list[dict[str, Any]]:
        """Projects an AI has edited, with what can be watched, newest first (for the dashboard)."""
        out = []
        for state in (self.root / "projects").glob("*/agent_edit/state.json"):
            pid = state.parent.parent.name
            rev, doc = self.load(pid)
            preview = self._preview_path(pid, doc)
            exports = sorted((self.root / "output" / pid).glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)[:5]
            last = self._state(pid)["history"][-1]
            out.append({"project_id": pid, "revision": rev, "duration": D.duration(doc), "summary": last["summary"], "author": last["author"], "at": last["at"],
                        "files": [{"kind": "exports", "name": p.name} for p in exports] + ([{"kind": "previews", "name": preview.name}] if preview.is_file() else [])})
        return sorted(out, key=lambda e: e["at"], reverse=True)

    def rendered_file(self, pid: str, kind: str, name: str) -> Path | None:
        """A finished preview or export, for download."""
        if not PROJECT_RE.match(pid) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,120}\.(mp4|mov|webm|mp3|m4a|wav|srt|xml|edl|otio|txt|zip|jpg|gif)", name):
            return None
        folder = {"previews": self.root / "projects" / pid / "agent_edit" / "previews", "exports": self.root / "output" / pid}.get(kind)
        return folder / name if folder and (folder / name).is_file() else None


from . import service_code, service_easy, service_edit, service_find, service_fun, service_fx, service_make, service_pro, service_ref  # noqa: E402,F401  (they add the finishing and creative tools to Studio)
