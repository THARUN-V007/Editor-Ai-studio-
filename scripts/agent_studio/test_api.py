"""Service, REST, MCP and key tests. Run: python scripts/agent_studio/test_api.py"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from starlette.applications import Starlette
from starlette.testclient import TestClient

from agent_studio.fixtures import make_media
from agent_studio.http_api import build_routes
from agent_studio.keys import KeyStore
from agent_studio.service import TOOLS, Studio
from dashboard.jobs import JobManager


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name).resolve()
        make_media(cls.root / "raw")
        cls.keys = KeyStore(cls.root / "config" / "agent_keys.json")
        cls.client = TestClient(Starlette(routes=build_routes(Studio(cls.root, JobManager(cls.root / "cache" / "jobs.json")), cls.keys)))
        cls.full = cls.keys.create("full")[0]

    def post(self, tool, key=None, **args):
        return self.client.post(f"/agent/v1/tools/{tool}", json=args, headers={"Authorization": f"Bearer {key or self.full}"})

    def ok(self, tool, **args):
        r = self.post(tool, **args)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def new(self, pid):
        self.ok("create_project", project_id=pid, width=640, height=360)
        return self.ok("import_media", project_id=pid, path="raw/talk.mp4")["media_id"]

    def test_studio_screen(self):
        mid = self.new("screen")
        tool = lambda name, **args: self.client.post(f"/api/studio/tools/{name}", json=args)  # noqa: E731
        self.assertEqual(tool("apply_edits", project_id="screen", operations=[{"op": "add_clip", "media_id": mid, "in": 0, "out": 2}, {"op": "lock", "tracks": ["clips"]}]).status_code, 200)
        view = self.client.get("/api/studio/screen/screen").json()
        self.assertEqual((view["last"]["author"], view["clips"][0]["in"], view["can_undo"], view["preview"]), ("You (Studio)", 0, True, None))
        cid = view["clips"][0]["id"]
        # An AI cannot open the lock the human made; the human can.
        self.assertEqual(self.post("apply_edits", project_id="screen", operations=[{"op": "delete_clip", "clip_id": cid}]).status_code, 400)
        self.assertEqual(self.post("apply_edits", project_id="screen", operations=[{"op": "unlock", "lock_id": view["locks"][0]["id"]}]).status_code, 400)
        self.assertEqual(tool("apply_edits", project_id="screen", operations=[{"op": "unlock", "lock_id": view["locks"][0]["id"]}]).status_code, 200)
        self.assertEqual(self.client.get(f"/api/studio/screen/thumb?media_id={mid}&t=1").content[:2], b"\xff\xd8")
        self.assertGreater(max(self.client.get(f"/api/studio/screen/waveform?media_id={mid}").json()["peaks"]), 10)
        self.assertEqual(self.client.get(f"/api/studio/screen/source?media_id={mid}", headers={"Range": "bytes=0-99"}).status_code, 206)
        self.assertIn("vhs", self.client.get("/api/studio/screen/catalog").json()["fx"])
        for bad in ("/api/studio/screen/thumb?media_id=nope", "/api/studio/screen/thumb?media_id=x&t=abc", "/api/studio/missing/screen"):
            self.assertEqual(self.client.get(bad).status_code, 400, bad)
        self.assertEqual(self.client.get("/api/studio/screen/secrets").status_code, 404)

    def test_full_edit_as_an_ai_would_do_it(self):
        pid = "story"
        mid = self.new(pid)
        self.assertEqual(len(self.ok("analyze_media", project_id=pid, media_id=mid, wait_seconds=60)["pauses"]), 1)
        self.assertTrue(base64.b64decode(self.ok("view_media_frames", project_id=pid, media_id=mid, times=[1, 3, 5])["image_base64"]).startswith(b"\xff\xd8"))
        self.ok("set_transcript", project_id=pid, media_id=mid, segments=[{"start": 0.5, "end": 3.5, "text": "this is what I said today"}])
        first = self.ok("apply_edits", project_id=pid, operations=[{"op": "add_clip", "media_id": mid}])
        cut = self.ok("suggest_pause_cuts", project_id=pid, media_id=mid)["operation"]
        done = self.ok("apply_edits", project_id=pid, base_revision=first["revision"], operations=[cut, {"op": "generate_captions"}, {"op": "add_text", "text": "Hi", "start": 0, "end": 2}])
        self.assertLess(done["duration"], 8.5)
        self.assertIn("render_preview", self.post("view_timeline_frames", project_id=pid, times=[1]).json()["error"])
        prev = self.ok("render_preview", project_id=pid, wait_seconds=100)
        self.assertEqual(prev["state"], "completed")
        self.assertTrue(self.ok("view_timeline_frames", project_id=pid, times=[1, 4])["image_base64"])
        self.assertIn("loudness", self.ok("check_edit", project_id=pid))
        seen = next(e for e in self.client.get("/api/agent-edits").json()["edits"] if e["project_id"] == pid)
        self.assertEqual((seen["revision"], seen["files"][0]["kind"]), (done["revision"], "previews"))
        part = self.client.get(f"/api/agent-edits/{pid}/previews/{seen['files'][0]['name']}", headers={"Range": "bytes=0-99"})
        self.assertEqual((part.status_code, len(part.content)), (206, 100))
        video = self.client.get(prev["download"], headers={"X-API-Key": self.full})
        self.assertEqual(video.content[4:8], b"ftyp")
        final = self.ok("export_video", project_id=pid, name="../../final", wait_seconds=100)
        self.assertTrue((self.root / final["file"]).is_file())
        self.assertTrue((self.root / final["file"]).with_suffix(".srt").is_file())
        self.assertTrue(final["file"].startswith("output/story/"))
        self.assertEqual(self.ok("undo", project_id=pid)["revision"], first["revision"])
        self.assertEqual(self.ok("redo", project_id=pid)["revision"], done["revision"])
        self.assertEqual(self.ok("restore_revision", project_id=pid, revision=first["revision"])["duration"], 10)

    def test_title_on_dark_card_is_not_black_picture(self):
        for pid, extra in (("dark_title", [{"op": "add_text", "text": "Hi", "start": 0, "end": 2}]), ("dark_empty", [])):
            self.ok("create_project", project_id=pid, width=320, height=180)
            self.ok("apply_edits", project_id=pid, operations=[{"op": "add_solid", "duration": 2}, *extra])
            self.ok("render_preview", project_id=pid, wait_seconds=60)
            self.assertEqual(any("Black" in i for i in self.ok("check_edit", project_id=pid)["issues"]), not extra)

    def test_words_out_of_order_are_refused(self):
        mid = self.new("words")
        seg = {"start": 1, "end": 3, "text": "a b", "words": [{"start": 2, "end": 2.2, "text": "a"}, {"start": 1, "end": 1.5, "text": "b"}]}
        self.assertIn("out of order", self.post("set_transcript", project_id="words", media_id=mid, segments=[seg]).json()["error"])

    def test_stale_revision_is_refused(self):
        mid = self.new("conflict")
        r = self.post("apply_edits", project_id="conflict", base_revision="r00001", operations=[{"op": "add_clip", "media_id": mid}])
        self.assertEqual(r.status_code, 400)
        self.assertIn("now at", r.json()["error"])

    def test_keys(self):
        self.new("private")
        self.assertEqual(self.client.post("/agent/v1/tools/list_projects", json={}).status_code, 401)
        self.assertEqual(self.client.post("/mcp", json={}).status_code, 401)
        reader, rec = self.keys.create("reader", ["read"], ["other"])
        self.assertIn("edit", self.post("undo", reader, project_id="other").json()["error"])
        self.assertIn("limited to", self.post("get_timeline", reader, project_id="private").json()["error"])
        self.assertEqual(self.post("list_projects", reader).json()["projects"], [])
        self.assertNotIn(reader, (self.root / "config" / "agent_keys.json").read_text())
        self.keys.revoke(rec["id"])
        self.assertEqual(self.post("list_projects", reader).status_code, 401)
        self.assertEqual(self.client.post("/api/agent-keys", json={"name": "x", "scopes": ["root"]}).status_code, 400)

    def test_files_outside_media_folders_are_refused(self):
        self.new("paths")
        (self.root / "config" / "secret.png").write_bytes(b"x")
        for path in ("config/secret.png", "raw/../config/secret.png", "C:/Windows/Web/x.png", "../x.mp4", "raw/nope.mp4", "projects/other/media/a.mp4"):
            with self.subTest(path):
                self.assertEqual(self.post("import_media", project_id="paths", path=path).status_code, 400)
        for pid in ("..", "a/b", "nope"):
            self.assertEqual(self.post("get_timeline", project_id=pid).status_code, 400)
        r = self.client.get("/agent/v1/projects/paths/files/exports/..%2f..%2fx.mp4", headers={"X-API-Key": self.full})
        self.assertEqual(r.status_code, 404)

    def test_upload(self):
        self.new("up")
        data = (self.root / "raw" / "logo.png").read_bytes()
        put = lambda name, body: self.client.put(f"/agent/v1/projects/up/upload/{name}", content=body, headers={"X-API-Key": self.full})  # noqa: E731
        r = put("my logo.png", data)
        self.assertEqual((r.status_code, r.json()["kind"]), (201, "image"))
        self.assertEqual(put("bad.png", b"not an image").status_code, 400)
        self.assertEqual(put("run.exe", data).status_code, 400)
        self.assertEqual([p.name for p in (self.root / "projects" / "up" / "media").iterdir()], ["my_logo.png"])

    def test_mcp_over_http(self):
        rpc = lambda method, _at="/mcp", **params: self.client.post(_at, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, headers={"Authorization": f"Bearer {self.full}"}).json()  # noqa: E731
        self.assertEqual(rpc("initialize", protocolVersion="2025-06-18")["result"]["protocolVersion"], "2025-06-18")
        core = {t["name"] for t in rpc("tools/list")["result"]["tools"]}
        self.assertTrue({"find_tools", "use_tool", "apply_edits"} <= core and len(core) < 30, "a short list unless all are asked for")
        tools = rpc("tools/list", "/mcp?tools=all")["result"]["tools"]
        # Bringing in bundles and trashing projects are for the human, so an ordinary key must not see them.
        self.assertEqual({t["name"] for t in tools}, {name for name, t in TOOLS.items() if t["scope"] != "admin"})
        mid = self.new("mcp")
        res = rpc("tools/call", name="view_media_frames", arguments={"project_id": "mcp", "media_id": mid, "times": [1]})["result"]
        self.assertEqual([c["type"] for c in res["content"]], ["text", "image"])
        self.assertTrue(rpc("tools/call", name="get_timeline", arguments={"project_id": "gone"})["result"]["isError"])
        self.assertEqual(rpc("nope")["error"]["code"], -32601)
        r = self.client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers={"X-API-Key": self.full})
        self.assertEqual(r.status_code, 202)

    def test_mcp_over_stdio(self):
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, {"jsonrpc": "2.0", "method": "notifications/initialized"},
                 {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "create_project", "arguments": {"project_id": "x"}}}]
        out = subprocess.run([sys.executable, str(ROOT / "scripts" / "agent_mcp.py"), "--scopes", "read", "--root", str(self.root)], capture_output=True, text=True,
                             encoding="utf-8", timeout=90, input="\n".join(map(json.dumps, lines)) + "\n")
        replies = {r["id"]: r for r in map(json.loads, out.stdout.splitlines())}
        self.assertEqual(set(replies), {1, 2, 3}, out.stderr)
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in replies[2]["result"]["tools"]))
        self.assertTrue(replies[3]["result"]["isError"])

    def test_openapi_covers_every_tool(self):
        spec = self.client.get("/agent/v1/openapi.json").json()
        self.assertEqual(len(spec["paths"]), len(TOOLS))

    def test_dashboard_timeline_and_locks_carry_over(self):
        from assets.registry import compute_file_sha256
        from timeline.engine import TimelineProject, build_source_entry

        self.ok("create_project", project_id="dash")
        tp = TimelineProject("dash")
        tp.add_source(build_source_entry("s", "raw/talk.mp4", compute_file_sha256(self.root / "raw" / "talk.mp4"), 10))
        tp.append_occurrence("s")
        tp.remove_source_range("s", 2, 4)
        tp.add_protected_interval("s", 7, 8, "punchline")
        tl = self.root / "projects" / "dash" / "timeline"
        tl.mkdir()
        for k, v in tp.to_dicts().items():
            (tl / f"{k}.json").write_text(json.dumps(v))
        self.assertEqual(self.ok("import_dashboard_timeline", project_id="dash")["duration"], 8)
        r = self.post("apply_edits", project_id="dash", operations=[{"op": "remove_range", "start": 5, "end": 6}])
        self.assertIn("punchline", r.json()["error"])


if __name__ == "__main__":
    unittest.main()
