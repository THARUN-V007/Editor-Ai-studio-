"""Projects, revisions and the tool registry. REST and MCP both call Studio.call(), so they cannot differ."""

from __future__ import annotations

import io
import json
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from filelock import FileLock

from . import document as D
from . import media as M
from .render import Renderer, build_srt, profile, render_key

PROJECT_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
MEDIA_ROOTS = ("raw", "input", "assets", "output")
KEEP_PREVIEWS = 8

GUIDE = """HOW TO EDIT LIKE A GOOD HUMAN EDITOR
You cannot watch video directly, so look and listen with the tools, and check your own work.

1. LOOK. import_media, then analyze_media (pauses, shot changes, loudness, beats), get a transcript
   (transcribe_media, or set_transcript with your own), and view_media_frames across the whole clip.
2. STORY. Decide the point of the video. Open with the strongest moment in the first 3 seconds. Keep what
   serves the point; cut false starts, repeats, fillers and dead air.
3. ROUGH CUT. add_clip, then remove_source_ranges. Cut between words, never inside one. Leave about 0.1-0.2s
   of air around speech. Silence alone is NOT a reason to cut: look at the frames first, and keep reactions,
   comic timing and meaningful pauses.
4. PACE. Hide jump cuts with a small punch_in (1.1-1.2x) or B-roll. Cut music-led edits on the beats.
   Use hard cuts by default; a transition should mark a change of place, time or topic.
5. PICTURE. Show B-roll when the words name something visible. Keep faces uncovered. Match exposure between
   clips, then grade gently. For vertical output set focus_x on the speaker.
6. SOUND. Clear speech comes first: clean_voice if noisy, bgm at about -16 to -22 dB with ducking, sfx sparingly.
7. TEXT. Few words, large, on screen long enough to read twice. Generate captions LAST, after the cut is
   final, and keep titles clear of them.
8. CHECK. render_preview, view_timeline_frames around every cut, title and overlay, then check_edit. Fix and repeat.
9. export_video only when the checks are clean and the human wants the final file.

Every apply_edits call is one undo step. Send related operations together; if one fails, none apply. Pass
base_revision so you never overwrite someone else's edit. Ids change when clips are split or cut, so re-read
get_timeline. Use only media you have the right to use."""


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
        return rev, _read(self._dir(pid) / "revisions" / f"{rev}.json")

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

    @tool("read", "List every edit operation apply_edits accepts, with parameters, limits and defaults. Pass names for only some of them.",
          _obj(names={"type": "array", "items": S}))
    def describe_operations(self, access, names=None):
        return {"operations": [s for s in D.ops_json_schema() if not names or s["title"] in names],
                "text_presets": D.TEXT_PRESETS, "color_presets": D.COLOR_PRESETS}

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

    @tool("read", "The whole edit: output, media, main clips with their timeline positions, overlays, audio, texts and captions.",
          _obj(["project_id"], project_id=PID))
    def get_timeline(self, access, project_id):
        rev, doc = self.load(project_id)
        rows = [{"index": i, "start": r["start"], "end": r["end"],
                 **{k: v for k, v in r["clip"].items() if k != "origin" and v not in (None, [], {}, False)}} for i, r in enumerate(D.layout(doc))]
        media = {k: {a: b for a, b in m.items() if a != "sha256"} for k, m in doc["media"].items()}
        caps = [{k: c[k] for k in ("id", "start", "end", "text")} for c in doc["captions"]]
        return {"project_id": project_id, "revision": rev, "duration": rows[-1]["end"] if rows else 0.0,
                **{k: doc[k] for k in ("output", "master", "overlays", "audio", "texts", "caption_style", "protected")},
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
        width = 960 if len(times) == 1 else 480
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
                "_jpeg": _sheet([(f"{t:.2f}s", M.grab_frame(path, min(t, max(0, total - 0.08)), 960 if len(times) == 1 else 480)) for t in times])}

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

    @tool("read", "Get a media item's transcript (source seconds).", _obj(["project_id", "media_id"], project_id=PID, media_id=S))
    def get_transcript(self, access, project_id, media_id):
        m, _ = self._media(project_id, media_id)
        data = self._transcript(project_id, m)
        if data is None:
            raise ToolError("No transcript yet. Use transcribe_media or set_transcript.")
        return {"media_id": media_id, "segments": data}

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
            issues += [f"Black picture from {a}s to {b}s." for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", log)]
            issues += [f"No sound for 2s or more from {float(a):.1f}s." for a in re.findall(r"silence_start: (-?[\d.]+)", log)]
            loud = result["loudness"] = M.parse_loudness(log)
            if loud["integrated_lufs"] > -60 and abs(loud["integrated_lufs"] - doc["master"]["target_lufs"]) > 2:
                issues.append(f"Loudness is {loud['integrated_lufs']} LUFS; the target is {doc['master']['target_lufs']}.")
        else:
            result["note"] = "Picture and sound were not checked: call render_preview, then check again."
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

    def _register(self, pid: str, path: Path, author: str) -> dict[str, Any]:
        from assets.registry import compute_file_sha256

        info, sha = M.probe(path), compute_file_sha256(path)
        with self._lock(pid):
            _, doc = self.load(pid)
            for mid, m in doc["media"].items():
                if m["sha256"] == sha:
                    return {"media_id": mid, "already_imported": True, **{k: v for k, v in m.items() if k != "sha256"}}
            mid = f"{re.sub(r'[^a-zA-Z0-9]+', '_', path.stem).strip('_')[:32] or 'media'}_{sha[:6]}"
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
        return {**self._register(project_id, self.root / res["asset"]["local_path"], access.name),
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
               summary=_d(S, "Short note for the history"), base_revision=_d(S, "Fail if the project has moved past this revision")))
    def apply_edits(self, access, project_id, operations, summary=None, base_revision=None):
        with self._lock(project_id):
            rev, doc = self.load(project_id)
            if base_revision is not None and base_revision != rev:
                raise ToolError(f"The project is now at {rev}, not {base_revision}. Call get_timeline and redo your edit on top of it.")
            new, results, warnings = D.apply_operations(doc, operations, admin="admin" in access.scopes,
                                                        transcript=lambda mid: self._transcript(project_id, doc["media"][mid]))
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
            doc = _read(self._dir(project_id) / "revisions" / f"{revision}.json")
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

    # ------------------------------------------------------------ tools: rendering
    def _preview_path(self, pid: str, doc: dict[str, Any]) -> Path:
        return self._dir(pid) / "previews" / f"preview_{render_key(doc, profile(doc, 'preview'))}.mp4"

    def _render(self, doc: dict[str, Any], prof: dict[str, Any], out: Path, cancel: Any, progress: Any) -> dict[str, Any]:
        if shutil.disk_usage(self.root).free < 2 * 1024**3:
            raise M.MediaError("Less than 2 GB of disk space is free. Ask the human to free some space.")
        return Renderer(doc, resolve=self.resolve(doc), cache_dir=self.root / "cache" / "agent_segments", prof=prof, cancel=cancel, progress=progress).render(out)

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
          _obj(["project_id"], project_id=PID, name=_d(S, "File name without extension"), codec=_d(S, "h264 plays everywhere; h265 is smaller", enum=["h264", "h265"], default="h264"),
               encoder=_d(S, "nvenc uses an NVIDIA GPU, falling back to the CPU", enum=["cpu", "nvenc"], default="cpu"),
               wait_seconds=_d(N, "How long to wait", default=45, minimum=0, maximum=110)))
    def export_video(self, access, project_id, name=None, codec="h264", encoder="cpu", wait_seconds=45):
        rev, doc = self.load(project_id)
        stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", name or project_id).strip("_")[:60] or project_id
        stem = f"{stem}_{rev}_{datetime.now():%Y%m%d_%H%M%S}"
        out = self.root / "output" / project_id / f"{stem}.mp4"

        def work(cancel, progress):
            res = self._render(doc, profile(doc, "export", encoder, codec), out, cancel, progress)
            if doc["captions"]:
                out.with_suffix(".srt").write_text(build_srt(doc), encoding="utf-8")
            return {"revision": rev, "file": out.relative_to(self.root).as_posix(), "download": f"/agent/v1/projects/{project_id}/files/exports/{out.name}", **res}
        return self._job(project_id, "export", f"Export {rev}", f"{rev}:{codec}:{encoder}", work, wait_seconds)

    @tool("render", "Cancel a running job.", _obj(["project_id", "job_id"], project_id=PID, job_id=S))
    def cancel_job(self, access, project_id, job_id):
        if not any(j["job_id"] == job_id for j in self.jobs.list_jobs(project_id)):
            raise ToolError(f"No job '{job_id}' in project '{project_id}'.")
        self.jobs.cancel(job_id)
        return {"job_id": job_id, "state": "cancelling"}

    def rendered_file(self, pid: str, kind: str, name: str) -> Path | None:
        """A finished preview or export, for download."""
        if not PROJECT_RE.match(pid) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,120}\.(mp4|srt)", name):
            return None
        folder = {"previews": self.root / "projects" / pid / "agent_edit" / "previews", "exports": self.root / "output" / pid}.get(kind)
        return folder / name if folder and (folder / name).is_file() else None
