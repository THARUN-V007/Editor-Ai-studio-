"""Creative tools: effects, joins, motion, shapes, voice, export kinds, bundles. Run: python scripts/agent_studio/test_fx.py"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import numpy as np
from PIL import Image

from agent_studio import document as D
from agent_studio import media as M
from agent_studio.effects import EFFECTS, STYLED_JOINS
from agent_studio.fixtures import make_media
from agent_studio.render import _ease_expr, key_value
from agent_studio.service import Access, Studio, ToolError
from agent_studio.smart import load_audio
from agent_studio.test_pro import doc3, edit, spans
from agent_studio.test_render import RenderCase
from dashboard.jobs import JobManager


class Look(RenderCase):
    def frame(self, path, t):
        return np.asarray(Image.open(io.BytesIO(M.grab_frame(path, t, 4000))).convert("RGB"), float)

    def scene(self, *ops, **kw):
        doc = self.doc(w=320, h=180, **kw)
        pic = self.dir / "scene.png"
        if not pic.exists():
            y, x = np.mgrid[0:180, 0:320]
            rgb = np.stack([x * 0.7 + 20, y + 30, 200 - x * 0.4], -1)
            rgb[60:120, 130:190] = (250, 240, 200)
            rgb[20:50, 30:90] = (10, 20, 30)
            Image.fromarray(rgb.astype(np.uint8)).save(pic)
        doc["media"]["scene"] = {"path": "scene.png", "sha256": "scene", **M.probe(pic)}
        return self.edit(doc, {"op": "add_clip", "media_id": "scene", "duration": 1}, *ops)

    def test_every_effect_changes_the_picture_and_nothing_else(self):
        # One film with a second of every effect, so it is encoded only once.
        doc = self.scene(*[{"op": "add_clip", "media_id": "scene", "duration": 0.8} for _ in EFFECTS])
        doc = self.edit(doc, *[{"op": "add_fx", "target_id": c["id"], "name": name, "amount": 0.8} for c, name in zip(doc["clips"][1:], EFFECTS)])
        out, info = self.render(doc)
        self.assertAlmostEqual(info["duration"], D.duration(doc), places=2)
        plain = self.frame(out, 0.5)
        for row, name in zip(D.layout(doc)[1:], EFFECTS):
            with self.subTest(name):
                shots = [self.frame(out, row["start"] + t) for t in ((0.4,) if "glitch" not in name else (0.05, 0.15, 0.3, 0.45, 0.6, 0.7))]
                if name != "echo":  # trails need movement
                    self.assertGreater(max(np.abs(s - plain).mean() for s in shots), 1.0)
                self.assertGreater(shots[0].mean(), 12, "almost black")

    def test_timed_effect_touches_only_its_window(self):
        doc = self.scene()
        cid = doc["clips"][0]["id"]
        out, _ = self.render(self.edit(doc, {"op": "add_fx", "target_id": cid, "name": "invert", "amount": 1, "start": 0.4, "end": 0.6}))
        before, during, after = (self.frame(out, t) for t in (0.2, 0.5, 0.8))
        self.assertLess(np.abs(before - after).mean(), 2)
        self.assertLess(np.abs(during + before - 255).mean(), 8)
        doc = self.edit(doc, {"op": "add_fx", "target_id": cid, "name": "glow", "start": 0.6, "end": 0.9}, {"op": "split_clip", "at": 0.5})
        self.assertEqual([[(round(f["start"], 3), round(f["end"], 3)) for f in c["fx"] if f["start"] < c["out"] - c["in"]] for c in doc["clips"]], [[], [(0.1, 0.4)]])
        with self.assertRaisesRegex(D.EditError, "does not use"):
            self.edit(doc, {"op": "add_fx", "target_id": "all", "name": "sepia", "size": 1})

    def test_overlay_effect_crop_and_corner_pin(self):
        doc = self.doc({"op": "add_solid", "color": "#0000FF", "duration": 1})
        doc["media"]["scene"] = {**self.scene()["media"]["scene"]}
        doc = self.edit(doc, {"op": "add_overlay", "media_id": "logo", "start": 0, "duration": 1, "width": 0.5})
        oid = doc["overlays"][0]["id"]
        plain = self.render(doc)[0]
        seen = self.pixel(plain, 0.5)
        flipped = self.render(self.edit(doc, {"op": "add_fx", "target_id": oid, "name": "invert", "amount": 1}))[0]
        self.assertColor(self.pixel(flipped, 0.5), tuple(255 - v for v in seen), 30)
        self.assertColor(self.pixel(flipped, 0.5, 0.02, 0.02), "blue")
        pinned = self.render(self.edit(doc, {"op": "set_overlay_shape", "item_id": oid, "corners": [[0.5, 0], [1, 0], [1, 1], [0.5, 1]]}))[0]
        self.assertColor(self.pixel(pinned, 0.5, 0.62), seen, 40)
        self.assertColor(self.pixel(pinned, 0.5, 0.36), "blue")
        with self.assertRaisesRegex(D.EditError, "clockwise"):
            self.edit(doc, {"op": "set_overlay_shape", "item_id": oid, "corners": [[0, 0], [1, 1], [1, 0], [0, 1]]})
        doc = self.edit(doc, {"op": "set_overlay_shape", "item_id": oid, "crop_left": 0.5})
        self.render(doc)

    def test_styled_joins(self):
        for kind in STYLED_JOINS:
            with self.subTest(kind):
                doc = self.doc({"op": "add_solid", "color": "#800000", "duration": 1}, {"op": "add_solid", "color": "#008000", "duration": 1}, w=320, h=180)
                out, info = self.render(self.edit(doc, {"op": "set_transition", "clip_id": doc["clips"][1]["id"], "type": kind, "duration": 0.4}))
                self.assertAlmostEqual(info["duration"], 1.6, delta=0.05)
                self.assertColor(self.pixel(out, 0.3), (128, 0, 0), 15)
                self.assertColor(self.pixel(out, 1.4), (0, 128, 0), 15)

    def test_hidden_track_and_letters(self):
        doc = self.doc({"op": "add_solid", "color": "#000000", "duration": 2}, {"op": "add_text", "text": "HHHHHHHH", "start": 0, "end": 2, "size": 0.2, "animation": "letter_fade"})
        out = self.render(doc)[0]
        lit = [self.frame(out, t)[:, a:b].mean() for t in (0.15, 1.5) for a, b in ((120, 320), (320, 520))]
        self.assertGreater(lit[0], lit[1] * 2 + 1)  # the left half comes first
        self.assertAlmostEqual(lit[2], lit[3], delta=max(lit[2:]) * 0.35)
        gone = self.render(self.edit(doc, {"op": "show_track", "track": "texts", "visible": False}))[0]
        self.assertLess(self.frame(gone, 1.5).mean(), 1)
        for kind in ("word_pop", "line_fade", "blur_in"):
            self.render(self.edit(doc, {"op": "update_item", "item_id": doc["texts"][0]["id"], "animation": kind}))

    def test_motion_presets_render(self):
        doc = self.doc({"op": "add_solid", "color": "#000000", "duration": 3}, {"op": "add_overlay", "media_id": "logo", "start": 0, "duration": 3, "width": 0.2},
                       {"op": "add_text", "text": "Hi", "start": 0, "end": 3})
        oid, tid = doc["overlays"][0]["id"], doc["texts"][0]["id"]
        doc = self.edit(doc, {"op": "animate_item", "item_id": oid, "enter": "slide_left", "leave": "slide_left", "loop": "shake", "amount": 1},
                        {"op": "animate_item", "item_id": tid, "enter": "bounce", "leave": "fade"})
        self.assertGreater(len(doc["overlays"][0]["keys"]), 40)
        out = self.render(doc)[0]
        self.assertLess(self.frame(out, 0.0).mean(), 2)
        self.assertGreater(self.frame(out, 1.5).mean(), 2)
        for enter in ("fade", "pop", "zoom", "spin", "spring"):
            for loop in ("pulse", "wobble", "drift", "breath", "spin", "flash", "sway"):
                keys = self.edit(doc, {"op": "animate_item", "item_id": oid, "enter": enter, "leave": "pop", "loop": loop})["overlays"][0]["keys"]
                self.assertEqual([k["t"] for k in keys], sorted(k["t"] for k in keys))
                self.assertAlmostEqual(keys[-1]["t"], 3, places=3)

    def test_pitch(self):
        doc = self.doc({"op": "add_clip", "media_id": "talk", "in": 0, "out": 2})
        loud = lambda d: np.argmax(np.abs(np.fft.rfft(load_audio(self.render(d)[0], 8000)[4000:12000])))  # noqa: E731
        a = loud(doc)
        b = loud(self.edit(doc, {"op": "set_audio", "target_id": "all", "pitch": 12}))
        self.assertAlmostEqual(b / a, 2, delta=0.06)


class Edits(unittest.TestCase):
    def test_curves(self):
        keys = [{"t": 0, "v": 0, "ease": [0.25, 0.1, 0.25, 1]}, {"t": 1, "v": 1, "ease": "linear"}]
        self.assertAlmostEqual(key_value(keys, "v", 0.5), 0.8024, delta=0.01)  # CSS "ease" at its middle
        self.assertIn("if(", _ease_expr(keys, "v", "t"))
        for ease in ("spring", "bounce"):
            k = [{"t": 0, "v": 0, "ease": ease}, {"t": 1, "v": 1, "ease": "linear"}]
            self.assertAlmostEqual(key_value(k, "v", 0), 0, delta=0.01)
            self.assertAlmostEqual(key_value(k, "v", 0.9999), 1, delta=0.01)

    def test_overwrite_moves_nothing(self):
        doc = edit(doc3(), {"op": "add_marker", "t": 12, "label": "drop"}, {"op": "add_text", "text": "x", "start": 6, "end": 8})
        out = edit(doc, {"op": "overwrite", "media_id": "v", "in": 50, "out": 53, "at": 3.5})
        self.assertEqual(spans(out), [(10, 13.5), (50, 53), (21.5, 25), (30, 35)])
        self.assertEqual((D.duration(out), out["markers"], out["texts"]), (15, doc["markers"], doc["texts"]))

    def test_stretch_gaps_push(self):
        doc = doc3()
        out = edit(doc, {"op": "rate_stretch", "clip_id": doc["clips"][0]["id"], "duration": 2.5}, {"op": "delete_clip", "clip_id": doc["clips"][1]["id"], "ripple": False})
        self.assertEqual((out["clips"][0]["speed"], D.duration(out)), (2, 12.5))
        self.assertEqual(D.duration(edit(out, {"op": "close_gaps"})), 7.5)
        out = edit(doc, {"op": "add_text", "text": "a", "start": 1, "end": 2}, {"op": "add_text", "text": "b", "start": 5, "end": 6}, {"op": "push_items", "track": "texts", "start": 4, "delta": 1.5})
        self.assertEqual([(t["start"], t["end"]) for t in out["texts"]], [(1, 2), (6.5, 7.5)])


class Service(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name).resolve()
        make_media(cls.root / "raw")
        cls.studio = Studio(cls.root, JobManager(cls.root / "cache" / "jobs.json"))

    def call(self, tool, admin=False, **args):
        res = self.studio.call(tool, args, Access(["read", "edit", "render", "export"] + ["admin"] * admin))
        self.assertNotEqual(res.get("state"), "running", res)
        return res

    def film(self, pid):
        self.call("create_project", project_id=pid, width=320, height=180)
        mid = self.call("import_media", project_id=pid, path="raw/talk.mp4")["media_id"]
        self.call("apply_edits", project_id=pid, operations=[{"op": "add_clip", "media_id": mid, "in": 0, "out": 2}, {"op": "set_captions", "items": [{"start": 0, "end": 1, "text": "Hello"}]}])
        return mid

    def test_shapes(self):
        self.film("shapes")
        from agent_studio.service_fx import SHAPES
        for s in SHAPES:
            self.call("add_shape", project_id="shapes", shape=s, start=0, duration=1, stroke="#FF0000", color2="#00FF00", angle=45)
        doc = self.studio.load("shapes")[1]
        self.assertEqual(len(doc["overlays"]), len(SHAPES))
        heart = Image.open(self.root / next(m["path"] for k, m in doc["media"].items() if "heart" in k))
        self.assertEqual((heart.getpixel((2, 2))[3], heart.getpixel((heart.width // 2, heart.height // 2))[3]), (0, 255))

    def test_exports(self):
        self.film("out")
        webm = self.call("export_video", project_id="out", codec="vp9", captions="track", bitrate_mbps=1, wait_seconds=100)
        found = M.run_ffmpeg(["-i", str(self.root / webm["file"]), "-map", "0", "-c", "copy", "-f", "null", "-"])
        for codec in ("Video: vp9", "Audio: opus", "Subtitle: webvtt"):
            self.assertIn(codec, found)
        self.assertTrue(self.call("export_video", project_id="out", codec="av1", captions="none", wait_seconds=100)["file"].endswith(".mp4"))
        for f in ("mp3", "m4a", "wav"):
            self.assertAlmostEqual(self.call("export_audio", project_id="out", format=f, wait_seconds=100)["duration"], 2, delta=0.08)

    def test_bundle_round_trip_and_strangers(self):
        mid = self.film("pack")
        made = self.call("export_bundle", project_id="pack", wait_seconds=100)["file"]
        with self.assertRaises(ToolError):
            self.call("import_bundle", path=made, new_project_id="copy")
        self.assertEqual(self.call("import_bundle", admin=True, path=made, new_project_id="copy")["media"], 1)
        a, b = self.studio.load("pack")[1], self.studio.load("copy")[1]
        self.assertEqual(a["clips"], b["clips"])
        self.call("render_preview", project_id="copy", wait_seconds=100)
        with zipfile.ZipFile(self.root / made) as z:
            data, film = json.loads(z.read("studio_bundle.json")), z.read(next(iter(json.loads(z.read("studio_bundle.json"))["files"].values())))

        def evil(change, content=film):
            d = json.loads(json.dumps(data))
            change(d)
            bad = self.root / "raw" / "evil.zip"
            with zipfile.ZipFile(bad, "w") as z:
                z.writestr("studio_bundle.json", json.dumps(d))
                for f in set(d["files"].values()):
                    z.writestr(f, content)
            with self.assertRaises(ToolError):
                self.call("import_bundle", admin=True, path="raw/evil.zip", new_project_id="evil")
            self.assertFalse((self.root / "projects" / "evil").exists())
        evil(lambda d: d["doc"]["output"].update(background="#000000:s=9x9[x];movie=C\\:/secret.mp4"))
        evil(lambda d: d["doc"]["clips"][0].update(fit="cover',movie=x"))
        evil(lambda d: d["doc"]["output"].update(width="320;x"))
        evil(lambda d: d.update(files={mid: "media/../../x.exe"}))
        evil(lambda d: None, b"not the same film")

    def test_trash(self):
        self.film("old")
        with self.assertRaises(ToolError):
            self.call("trash_project", project_id="old")
        name = self.call("trash_project", admin=True, project_id="old")["trashed"]
        self.assertNotIn("old", [p["project_id"] for p in self.call("list_projects")["projects"]])
        self.call("restore_project", admin=True, trashed=name)
        self.assertEqual(self.studio.load("old")[1]["clips"][0]["out"], 2)

    @unittest.skipUnless(sys.platform == "win32", "uses Windows voices")
    def test_voice(self):
        self.film("voice")
        text = "Hello; $(exit 7) \"quoted\" `n and done."
        made = self.call("make_voiceover", project_id="voice", text=text)
        self.assertTrue(made["voices"])
        self.assertGreater(made["duration"], 1)
        with self.assertRaisesRegex(ToolError, "No voice"):
            self.call("make_voiceover", project_id="voice", text="x", voice="'; calc")


if __name__ == "__main__":
    unittest.main(verbosity=2)
