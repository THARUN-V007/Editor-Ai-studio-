"""Editing pictures, clips and sounds, gathering media, and the short tool list. Run: python scripts/agent_studio/test_edit.py"""

from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import numpy as np
from PIL import Image, ImageDraw

from agent_studio import editing as E
from agent_studio import mcp, service_find
from agent_studio import media as M
from agent_studio.document import OPS
from agent_studio.service import TOOLS, Access, ToolError
from agent_studio.service_easy import CORE
from agent_studio.test_code import CodeCase


class EditCase(CodeCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        rng = np.random.default_rng(1)
        pic = Image.fromarray((np.array([40, 110, 60]) + rng.integers(0, 25, (300, 400, 3))).astype("uint8"))
        ImageDraw.Draw(pic).ellipse((130, 70, 270, 230), fill=(230, 60, 40))
        pic.save(cls.root / "raw" / "ball.png")
        Image.new("RGB", (200, 200), "#0000ff").save(cls.root / "raw" / "blue.png")
        M.run_ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=3", "-f", "lavfi", "-i", "sine=440:d=3", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(cls.root / "raw" / "short.mp4")])
        M.run_ffmpeg(["-f", "lavfi", "-i", "sine=440:d=1,apad=pad_dur=2", "-f", "lavfi", "-i", "sine=660:d=1", "-filter_complex", "[0][1]concat=n=2:v=0:a=1", str(cls.root / "raw" / "gap.wav")])

    def project(self, pid: str, *files: str) -> list[str]:
        self.studio.create_project(self.admin, pid, width=640, height=360, fps=30)
        return [self.studio.import_media(self.admin, pid, f"raw/{f}")["media_id"] for f in files]

    def edit(self, pid: str, mid: str, *steps: dict, **more) -> tuple[dict, Path]:
        res = self.studio.edit_media(self.admin, pid, mid, [dict(s) for s in steps], wait_seconds=100, **more)
        self.assertEqual(res["state"], "completed", res)
        return res, self.studio._media(pid, res["media_id"])[1]


class Pictures(EditCase):
    def test_every_step_works(self):
        ball, blue = self.project("pics", "ball.png", "blue.png")
        need = {"crop": {"shape": "1:1"}, "extend": {"shape": "9:16"}, "resize": {"width": 640}, "rotate": {"degrees": 20}, "look": {"name": "sepia"}, "erase": {"x": 0.1, "y": 0.1, "width": 0.1, "height": 0.1},
                "paste": {"media_id": blue}, "color": {"brightness": 0.2, "warmth": 0.5}}
        for name, (works, _, _) in E.STEPS.items():
            if "i" in works:
                with self.subTest(name):
                    res, path = self.edit("pics", ball, {"do": name, **need.get(name, {})}, picture=False)
                    self.assertEqual(res["kind"], "image")
                    self.assertGreater(path.stat().st_size, 100)
        for look in E.LOOKS:
            with self.subTest(look):
                self.edit("pics", ball, {"do": "look", "name": look}, picture=False)

    def test_sticker(self):
        ball, = self.project("sticker", "ball.png")
        res, path = self.edit("sticker", ball, {"do": "remove_background"})
        a = np.asarray(Image.open(path))[..., 3]
        self.assertEqual((a[150, 200], a[10, 10]), (255, 0))
        self.assertLess(abs((a > 127).mean() - 0.1466), 0.01, "only the ball is left")
        self.assertIn("_jpeg", res)
        _, path = self.edit("sticker", res["media_id"], {"do": "outline", "color": "#ffffff"}, {"do": "shadow"}, {"do": "background", "color": "#00ff00"})
        p = np.asarray(Image.open(path).convert("RGB")).astype(int)
        self.assertGreater((p.min(axis=2) > 240).sum(), 1000, "a white outline is drawn")
        self.assertLess(np.abs(p[3, 3] - [0, 255, 0]).max(), 3)

    def test_boxes_hit_only_their_place(self):
        ball, = self.project("box", "ball.png")
        before = np.asarray(Image.open(self.root / "raw" / "ball.png").convert("RGB")).astype(int)
        for step in ("blur", "pixelate"):
            _, path = self.edit("box", ball, {"do": step, "x": 0.5, "y": 0.5, "width": 0.4, "height": 0.6, "amount": 1})
            diff = np.abs(np.asarray(Image.open(path).convert("RGB")).astype(int) - before).max(axis=2)
            self.assertEqual(diff[:50].max(), 0)
            self.assertGreater(diff[70:230, 125:275].mean(), 5)

    def test_replace_keeps_place_and_duties(self):
        ball, = self.project("swap", "ball.png")
        self.studio.apply_edits(self.admin, "swap", [{"op": "set_media_info", "media_id": ball, "licence": "CC BY 2.0, by Ann", "source": "https://x.example/p"}, {"op": "add_clip", "media_id": ball, "duration": 2}, {"op": "add_overlay", "media_id": ball, "start": 0, "duration": 1}])
        res, _ = self.edit("swap", ball, {"do": "look", "name": "mono"}, replace=True)
        doc = self.studio.load("swap")[1]
        self.assertEqual({doc["clips"][0]["media_id"], doc["overlays"][0]["media_id"]}, {res["media_id"]})
        self.assertIn("Ann", self.studio.get_credits(self.admin, "swap")["credits"])
        self.studio.apply_edits(self.admin, "swap", [{"op": "blur_region", "clip_id": doc["clips"][0]["id"], "x": 0, "y": 0, "w": 0.3, "h": 0.3}])
        with self.assertRaisesRegex(ToolError, "hidden"):
            self.studio.edit_media(self.admin, "swap", res["media_id"], [{"do": "flip"}], replace=True)

    def test_mistakes_are_explained(self):
        ball, = self.project("wrong", "ball.png")
        for steps, says in (([{"do": "nope"}], "unknown step"), ([{"do": "reverse"}], "does not work on image"), ([{"do": "blur", "amount": 9}], "0.02 to 1"), ([{"do": "blur", "size": 1}], "does not know size"), ([{"do": "resize"}], "needs width"),
                            ([{"do": "border", "color": "red;x"}], "colour like")):
            with self.subTest(says), self.assertRaisesRegex(M.MediaError, says):
                self.studio.edit_media(self.admin, "wrong", ball, steps)


class Moving(EditCase):
    def test_every_step_works(self):
        clip, = self.project("clips", "short.mp4")
        need = {"crop": {"shape": "9:16"}, "extend": {"shape": "9:16"}, "resize": {"width": 200}, "rotate": {"degrees": 90}, "look": {"name": "cartoon"}, "trim": {"start": 1, "end": 2}, "cut": {"start": 1, "end": 2}, "speed": {"factor": 2},
                "volume": {"db": -6}, "pitch": {"semitones": 4}, "fade": {"seconds_in": 0.5, "seconds_out": 0.5}, "tone": {"bass": 5}, "blur": {"x": 0.5, "y": 0.5, "width": 0.3, "height": 0.3}}
        lasts = {"trim": 1, "cut": 2, "speed": 1.5, "boomerang": 6}
        for name, (works, _, _) in E.STEPS.items():
            if "v" in works:
                with self.subTest(name):
                    res, _ = self.edit("clips", clip, {"do": name, **need.get(name, {})}, picture=False)
                    if name in ("frame", "sound"):
                        self.assertEqual(res["kind"], {"frame": "image", "sound": "audio"}[name])
                        continue
                    self.assertAlmostEqual(res["duration"], lasts.get(name, 3), delta=0.1)
                    self.assertEqual(bool(res.get("has_audio")), name not in ("mute", "boomerang"))

    def test_steps_add_up(self):
        clip, = self.project("chain", "short.mp4")
        res, path = self.edit("chain", clip, {"do": "cut", "start": 1, "end": 1.5}, {"do": "speed", "factor": 0.5}, {"do": "extend", "shape": "1:1"}, {"do": "blur", "amount": 0.3}, {"do": "pixelate", "x": 0.2, "y": 0.2, "width": 0.2, "height": 0.2}, {"do": "fade", "seconds_out": 1})
        self.assertAlmostEqual(res["duration"], 5, delta=0.1)
        self.assertEqual((res["width"], res["height"]), (320, 320))
        info = M.probe(path)
        self.assertTrue(info["has_audio"])
        last = np.asarray(Image.open(io.BytesIO(M.grab_frame(path, 4.88, 320))))
        self.assertLess(last.mean(), 30, "the fade sits at the new end")
        with self.assertRaisesRegex(ToolError, "nothing would be left"):
            self.studio.edit_media(self.admin, "chain", clip, [{"do": "trim", "end": 1}, {"do": "trim", "start": 2}], wait_seconds=60)
        with self.assertRaisesRegex(ToolError, "length"):
            self.studio.edit_media(self.admin, "chain", clip, [{"do": "trim", "end": 1}], replace=True)

    def test_sounds(self):
        gap, = self.project("sounds", "gap.wav")
        need = {"trim": {"end": 1}, "cut": {"start": 1, "end": 3}, "speed": {"factor": 0.5}, "volume": {"db": 3}, "pitch": {"semitones": -3}, "fade": {"seconds_out": 1}}
        lasts = {"trim": 1, "cut": 2, "speed": 8, "loop": 8, "tighten": 2.25}
        for name, (works, _, _) in E.STEPS.items():
            if "a" in works:
                with self.subTest(name):
                    res, _ = self.edit("sounds", gap, {"do": name, **need.get(name, {})})
                    self.assertAlmostEqual(res["duration"], lasts.get(name, 4), delta=0.12)
                    self.assertIn("loudness", res)


class Gathering(EditCase):
    """Nothing here goes online: the libraries' answers are stand-ins with the same shape."""

    def setUp(self):
        self.asked = []

        def answer(url, *a, **k):
            self.asked.append(url)
            if "openverse" in url:
                row = {"url": "https://x.example/tree.png", "thumbnail": "https://x.example/t.png", "creator": "Ann", "source": "flickr", "width": 400, "height": 300, "license": "cc0"}
                if "/audio/" in url:
                    return json.dumps({"results": [{**row, "title": "Calm song", "url": "https://x.example/song.wav", "duration": 4000, "license": "by", "license_version": "3.0"}]}).encode()
                return json.dumps({"results": [{**row, "title": "Something else", "url": "https://x.example/other.png"}, {**row, "title": "Tall tree"}]}).encode()
            if "advancedsearch" in url:
                return json.dumps({"response": {"docs": [{"identifier": "city", "title": "City traffic", "licenseurl": "http://creativecommons.org/licenses/publicdomain/", "runtime": ":03"},
                                                         {"identifier": "no", "title": "City traffic", "licenseurl": "http://creativecommons.org/licenses/by-nc/3.0/"}]}}).encode()
            if "/metadata/city/files" in url:
                return json.dumps({"result": [{"name": "small.mp4", "size": "100", "width": "320"}, {"name": "big one.mp4", "size": "900", "width": "640"}, {"name": "huge.mp4", "size": "990000000", "width": "1920"}]}).encode()
            raise OSError("busy")

        def fetch(root, url, **k):
            self.asked.append(url)
            src = {"song.wav": "gap.wav", "big%20one.mp4": "short.mp4", "tree.png": "ball.png"}.get(url.rsplit("/", 1)[-1])
            if src is None:
                return {"ok": False, "error": "gone"}
            return {"ok": True, "asset": {"local_path": f"raw/{src}"}}
        for target, new in (("agent_studio.service_find._ask", answer), ("assets.remote_import.import_asset_from_url", fetch)):
            m = mock.patch(target, new)
            m.start()
            self.addCleanup(m.stop)

    def test_one_call_fetches_and_places_everything(self):
        self.film("all", 6)
        res = self.studio.gather_media(self.admin, "all", [
            {"query": "tree", "kind": "image", "place": "overlay", "start": 1, "duration": 2}, {"query": "city traffic", "kind": "video", "place": "overlay", "start": 3.5, "duration": 1},
            {"query": "calm", "kind": "music", "place": "overlay"}, {"query": "zzz", "kind": "meme"}], wait_seconds=100)
        self.assertEqual(res["state"], "completed", res)
        tree, city, song, none = res["items"]
        self.assertEqual((tree["title"], city["title"], city["licence"]), ("Tall tree", "City traffic", "Public domain"))
        self.assertIn("Ann", song["must_credit"])
        self.assertIn("failed", none)
        self.assertIn("_jpeg", res)
        self.assertIn("https://archive.org/download/city/big%20one.mp4", self.asked)
        doc = self.studio.load("all")[1]
        self.assertEqual([o["duration"] for o in doc["overlays"]], [2, 1])
        self.assertEqual(city["in"], doc["overlays"][1]["in"])
        self.assertEqual((doc["audio"][0]["role"], doc["audio"][0]["loop"], doc["audio"][0]["duck"]), ("bgm", True, True))
        self.assertTrue(all("fetch" not in json.dumps(i) for i in res["items"]), "addresses are not repeated to the AI")
        lib = self.studio.view_library(self.admin, "all", unused_only=False)
        self.assertEqual(len(lib["media"]), 4)
        self.assertIn("_jpeg", lib)

    def test_nasa_lists_files_when_asked(self):
        base = "http://images-assets.nasa.gov/video/a b/a b~"
        item = {"href": base.replace("~", "") + "/collection.json", "data": [{"title": "Launch", "nasa_id": "a b"}], "links": [{"href": "https://images-assets.nasa.gov/t.jpg", "render": "image", "width": 640}]}
        sizes = {"large": 90e6, "small": 5e6}
        with mock.patch.object(service_find, "_size", lambda url: sizes[url.split("~")[1].split(".")[0]]), mock.patch.object(service_find, "_ask", lambda url, *a: json.dumps({"collection": {"items": [item]}} if "search?" in url else [base + "orig.mp4", base + "small.mp4", base + "large.mp4"]).encode()):
            row, = service_find._nasa("launch", "video", 3)
            self.assertEqual(service_find._files(row), ["https://images-assets.nasa.gov/video/a%20b/a%20b~small.mp4", "https://images-assets.nasa.gov/video/a%20b/a%20b~large.mp4"], "quick to fetch comes first")

    def test_bare_stretches(self):
        mid = self.film("bare", 12, words=True)
        ball = self.studio.import_media(self.admin, "bare", "raw/ball.png")["media_id"]
        self.studio.apply_edits(self.admin, "bare", [{"op": "add_overlay", "media_id": ball, "start": 6, "duration": 1}])
        res = self.studio.suggest_visuals(self.admin, "bare")
        self.assertEqual([(s["start"], s["end"]) for s in res["bare"]], [(0, 6), (7, 12)])
        self.assertIn("failed", res["bare"][0]["lines"][0])
        self.assertTrue(mid)


class Short(EditCase):
    def test_list_is_small_and_reaches_everything(self):
        access = Access(["read", "edit", "render", "export"])
        core, every = mcp._tools(access, False), mcp._tools(access, True)
        size = lambda rows: len(json.dumps(rows, ensure_ascii=False))  # noqa: E731
        self.assertLess(size(core), 24000)
        self.assertLess(size(core), size(every) / 3)
        self.assertEqual(len(every), sum(t["scope"] != "admin" for t in TOOLS.values()))
        self.assertLessEqual(CORE.keys(), TOOLS.keys())
        listed = self.studio.find_tools(access)["all"]
        self.assertEqual(len(listed) + 2, len(every), "every tool can be found")
        for need, name in (("make background music", "make_music"), ("bleep a swear word", "bleep_words"), ("vertical version", "make_version"), ("write my own shader effect", "code_effect"), ("remove the background from a photo", "edit_media"), ("put a meme", "make_meme"), ("export for premiere", "export_project")):
            with self.subTest(need):
                self.assertIn(name, [t["name"] for t in self.studio.find_tools(access, need)["tools"]])
        self.assertIn("blur_region", self.studio.find_tools(access, "blur region")["apply_edits_ops"])

    def test_use_tool_keeps_the_keys_limits(self):
        self.project("lim", "ball.png")
        reader = Access(["read"], ["other"])
        for args in (("undo", {"project_id": "other"}), ("get_timeline", {"project_id": "lim"}), ("use_tool", {"name": "undo"}), ("trash_project", {"project_id": "lim"})):
            with self.subTest(args[0]), self.assertRaises(ToolError):
                self.studio.call("use_tool", {"name": args[0], "args": args[1]}, reader)
        self.assertEqual(self.studio.call("use_tool", {"name": "get_timeline", "args": {"project_id": "lim"}}, self.admin)["project_id"], "lim")
        hint = lambda a: next(t for t in mcp._tools(a, False) if t["name"] == "use_tool")["annotations"]["readOnlyHint"]  # noqa: E731
        self.assertEqual((hint(reader), hint(Access(["read", "edit"]))), (True, False), "apps must ask before it edits")

    def test_short_answers(self):
        mid = self.film("brief", 6, words=True)
        self.studio.apply_edits(self.admin, "brief", [{"op": "add_text", "text": "Hi", "start": 1, "end": 2}, {"op": "add_text", "text": "Bye", "start": 4, "end": 5},
                                                     {"op": "set_captions", "items": [{"start": k / 10, "end": k / 10 + 0.1, "text": "a"} for k in range(50)]}])
        full = self.studio.get_timeline(self.admin, "brief")
        self.assertEqual(full["captions"], [])
        self.assertIn("50", full["captions_note"])
        self.assertEqual(len(self.studio.screen("brief")["captions"]), 50, "the Studio screen still gets all")
        part = self.studio.get_timeline(self.admin, "brief", only=["texts", "captions"], start=3, end=6)
        self.assertEqual([t["text"] for t in part["texts"]], ["Bye"])
        self.assertNotIn("media", part)
        self.assertEqual(len(part["captions"]), 20)
        self.assertNotIn("words", self.studio.get_transcript(self.admin, "brief", mid)["segments"][0])
        self.assertIn("words", self.studio.get_transcript(self.admin, "brief", mid, words=True)["segments"][0])
        self.assertEqual(len(self.studio.describe_operations(self.admin)["operations"]), len(OPS))


if __name__ == "__main__":
    unittest.main(verbosity=2)
