"""Making things: sounds, music, graphics, tracking, split screens, styles, beat sync, Shorts, thumbnails, GIFs. Run: python scripts/agent_studio/test_make.py"""

from __future__ import annotations

import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import numpy as np
from PIL import Image

from agent_studio import document as D
from agent_studio import graphics as G
from agent_studio import media as M
from agent_studio import synth, tracking
from agent_studio.fixtures import make_media
from agent_studio.service import Access, Studio, ToolError
from agent_studio.service_make import STYLES, short_ideas
from dashboard.jobs import JobManager

W, H, FPS = 640, 360, 30


def place(t: float) -> tuple[float, float]:
    """Centre of the moving thing, 0-1."""
    return 0.2 + 0.15 * t, 0.5 + 0.2 * np.sin(1.6 * t)


def moving_film(path: Path, seconds: float = 4) -> None:
    """A red and white checked tile wandering over a busy still background."""
    rng = np.random.default_rng(3)
    back = np.asarray(Image.fromarray(rng.integers(40, 150, (23, 40, 3), np.uint8)).resize((W, H), Image.BICUBIC))
    tile = np.zeros((60, 60, 3), np.uint8)
    tile[:] = (220, 30, 30)
    tile[:30, 30:] = tile[30:, :30] = 245
    proc = subprocess.Popen([M.ffmpeg_path(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "16", str(path)], stdin=subprocess.PIPE)
    for k in range(int(seconds * FPS)):
        x, y = place(k / FPS)
        f = back.copy()
        a, b = round(x * W) - 30, round(y * H) - 30
        f[b:b + 60, a:a + 60] = tile
        proc.stdin.write(f.tobytes())
    proc.stdin.close()
    proc.wait()


class MakeCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name).resolve()
        make_media(cls.root / "raw")
        cls.studio = Studio(cls.root, JobManager(cls.root / "cache" / "jobs.json"))

    def call(self, tool, scopes=("read", "edit", "render", "export"), **args):
        res = self.studio.call(tool, args, Access(list(scopes)))
        self.assertNotEqual(res.get("state"), "running", res)
        return res

    def film(self, pid, *ops, w=320, h=180, files=("talk.mp4",)):
        self.call("create_project", project_id=pid, width=w, height=h)
        mids = [self.call("import_media", project_id=pid, path=f"raw/{f}")["media_id"] for f in files]
        if ops:
            self.edit(pid, *[{k: (mids[v] if k == "media_id" and isinstance(v, int) else v) for k, v in op.items()} for op in ops])
        return mids

    def edit(self, pid, *ops):
        return self.call("apply_edits", project_id=pid, operations=list(ops))

    def doc(self, pid):
        return self.studio.load(pid)[1]

    def picture(self, pid, t):
        path = self.root / self.call("render_preview", project_id=pid, wait_seconds=100)["file"]
        return np.asarray(Image.open(io.BytesIO(M.grab_frame(path, t, 4000))).convert("RGB"), float)

    def at(self, pic, x, y):
        h, w = pic.shape[:2]
        return pic[int(y * (h - 1)), int(x * (w - 1))]


class Sounds(MakeCase):
    def test_every_sound(self):
        for kind, (_, usual, _, _) in synth.SOUNDS.items():
            with self.subTest(kind):
                x = synth.make_sound(kind)
                self.assertTrue(np.isfinite(x).all())
                self.assertAlmostEqual(float(np.abs(x).max()), 0.7, places=3)
                self.assertGreaterEqual(len(x) / synth.SR, usual - 0.01)
                self.assertLess(max(np.abs(x[0]).max(), np.abs(x[-1]).max()), 0.01)  # no click at either end
        low, high = (np.abs(np.fft.rfft(synth.make_sound("ding", pitch=p)[:48000, 0])).argmax() for p in (0, 12))
        self.assertAlmostEqual(high / low, 2, delta=0.03)

    def test_every_mood_has_the_right_length(self):
        for mood in synth.MOODS:
            with self.subTest(mood):
                x, info = synth.make_song(mood, 12.34)
                self.assertAlmostEqual(len(x) / synth.SR, 12.34, places=3)
                self.assertTrue(np.isfinite(x).all() and 0.3 < np.abs(x).max() <= 0.81)
                self.assertLess(np.abs(x[-50:]).max(), 0.01)
                self.assertTrue(all(b < 12.34 for b in info["beats"]))

    def test_beats_are_where_they_are_said_to_be(self):
        import librosa

        x, info = synth.make_song("upbeat", 30)
        env = librosa.onset.onset_strength(y=x.mean(1).astype(np.float32), sr=synth.SR, hop_length=480)
        main = [b for b in info["beats"] if 10 < b < 25]
        near = lambda t: env[max(0, int(t * 100) - 2):int(t * 100) + 6].max()  # noqa: E731
        self.assertGreater(np.mean([near(b) for b in main]), 1.5 * env[1000:2500].mean())

    def test_placing(self):
        self.film("snd", {"op": "add_clip", "media_id": 0})
        self.call("make_sound", project_id="snd", kind="whoosh", start=1)
        again = self.call("make_sound", project_id="snd", kind="whoosh")
        res = self.call("make_music", project_id="snd", mood="lofi", wait_seconds=100)
        doc = self.doc("snd")
        self.assertEqual([(a["role"], a["start"]) for a in doc["audio"]], [("sfx", 1), ("bgm", 0)])
        self.assertEqual(sum("whoosh" in k for k in doc["media"]), 1, again)
        self.assertAlmostEqual(doc["media"][res["media_id"]]["duration"], 10, delta=0.01)
        self.assertIn("free to use", doc["media"][res["media_id"]]["info"]["licence"])


class Graphics(MakeCase):
    ITEMS = [{"label": "One", "value": 3}, {"label": "Two", "value": 9}]

    def test_every_kind_draws_and_keeps_its_transparency(self):
        for kind in G.GRAPHICS:
            with self.subTest(kind):
                g = G.Graphic(kind, 320, 180, 2, title="Title", text="Some text", value=50, items=self.ITEMS)
                a, b = (np.asarray(g.draw(t)) for t in (0.3, 1.2))
                self.assertEqual(a.shape, (180, 320, 4))
                self.assertGreater(b[..., 3].max(), 200)
                self.assertFalse((a == b).all(), "it does not move")
        self.assertEqual(np.asarray(G.Graphic("button", 320, 180, 2, text="Go").draw(1))[0, 0, 3], 0)

    def test_on_the_film(self):
        self.film("g", {"op": "add_solid", "color": "#0000FF", "duration": 3})
        res = self.call("make_graphic", project_id="g", kind="bar_chart", start=0.5, duration=2, items=[{"label": "A", "value": 5, "color": "#FF0000"}], panel_opacity=0, width=0.8, height=0.6, wait_seconds=100)
        pic = self.picture("g", 2)
        red = (pic[..., 0] > 180) & (pic[..., 2] < 80)
        self.assertGreater(red.mean(), 0.03)
        self.assertGreater(self.at(pic, 0.5, 0.05)[2], 200)  # the film shows through
        self.assertLess(((lambda q: (q[..., 0] > 180) & (q[..., 2] < 80))(self.picture("g", 0.2))).mean(), 0.001)
        self.call("apply_edits", project_id="g", operations=[{"op": "animate_item", "item_id": res["item_id"], "enter": "pop"}])

    def test_refusals(self):
        self.film("no")
        for args in ({"kind": "bar_chart"}, {"kind": "line_chart", "items": [{"label": "a", "value": 1}]}, {"kind": "chat", "items": [{"label": "வணக்கம்"}]}, {"kind": "progress_bar", "value": 400}, {"kind": "bar_chart", "items": [{"label": "a"}]}):
            with self.subTest(args), self.assertRaises(ToolError):
                self.call("make_graphic", project_id="no", start=0, duration=2, **args)


class Following(MakeCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        moving_film(cls.root / "raw" / "move.mp4")

    def box(self, t):
        x, y = place(t)
        return [x - 30 / W, y - 30 / H, 60 / W, 60 / H]

    def test_finds_the_path(self):
        frames, fps = tracking.read_frames(self.root / "raw" / "move.mp4", 0, 4, W, H)
        found = tracking.follow(frames, int(2 * fps), tuple(self.box(2)))
        self.assertEqual(len(found), len(frames))
        worst = max(max(abs(q["x"] - place(k / fps)[0]), abs(q["y"] - place(k / fps)[1])) for k, q in found.items())
        self.assertLess(worst, 0.015)
        short = tracking.simplify([{"t": k / fps, **q} for k, q in sorted(found.items())], 20)
        self.assertLessEqual(len(short), 20)

    def test_attached_item_travels_with_it(self):
        self.film("att", {"op": "add_clip", "media_id": 0, "in": 0.5, "out": 3.5}, {"op": "add_overlay", "media_id": 1, "start": 0, "duration": 3, "width": 0.05}, w=W, h=H, files=("move.mp4", "logo.png"))
        clip, item = self.doc("att")["clips"][0], self.doc("att")["overlays"][0]
        self.edit("att", {"op": "set_zoom", "clip_id": clip["id"], "keyframes": [{"t": 0, "scale": 1.2}]})  # followed on the picture as it looks, zoom included
        see = lambda t: ((place(t)[0] - 0.5) * 1.2 + 0.5, (place(t)[1] - 0.5) * 1.2 + 0.5)  # noqa: E731
        x, y = see(2)
        res = self.call("track_object", project_id="att", time=1.5, box=[x - 0.056, y - 0.1, 0.112, 0.2], action="attach", item_id=item["id"], wait_seconds=100)
        self.assertNotIn("lost", res)
        for t in (0.3, 1.5, 2.7):
            pic = self.picture("att", t)
            pink = (pic[..., 0] > 180) & (pic[..., 1] < 90) & (pic[..., 2] > 180)
            ys, xs = np.nonzero(pink)
            want = see(t + 0.5)
            self.assertAlmostEqual(xs.mean() / pic.shape[1], want[0], delta=0.02)
            self.assertAlmostEqual(ys.mean() / pic.shape[0], want[1], delta=0.035)

    def test_hidden_object_stays_hidden(self):
        self.film("hid", {"op": "add_clip", "media_id": 0, "in": 0.5, "out": 3.5, "speed": 1.5}, w=W, h=H, files=("move.mp4",))
        red = lambda pic: int(((pic[..., 0] > 190) & (pic[..., 1] < 70)).sum())  # noqa: E731
        self.assertGreater(red(self.picture("hid", 1)), 300)
        res = self.call("track_object", project_id="hid", time=1, box=self.box(2), action="hide", style="solid", wait_seconds=100)
        self.assertNotIn("warning", res)
        for t in (0.05, 0.5, 1, 1.5, 1.9):
            self.assertEqual(red(self.picture("hid", t)), 0, t)
        # It stays hidden after a cut, and in a thumbnail, which is made from the renderer and not the raw footage.
        self.edit("hid", {"op": "split_clip", "at": 0.9}, {"op": "set_clip", "clip_id": "all", "speed": 1})
        for t in (0.3, 2.5):
            self.assertEqual(red(self.picture("hid", t)), 0, t)
        for t in (0.3, 2.5):
            thumb = Image.open(self.root / self.call("make_thumbnail", project_id="hid", time=t, punch=0)["file"]).convert("RGB")
            self.assertEqual(red(np.asarray(thumb, float)), 0, t)

    def test_gives_up_honestly(self):
        self.film("lost", {"op": "add_clip", "media_id": 0, "in": 0, "out": 4}, files=("talk.mp4",))
        with self.assertRaisesRegex(ToolError, "flat colour"):
            self.call("track_object", project_id="lost", time=1, box=[.4, .4, .2, .2], action="hide", wait_seconds=60)
        M.run_ffmpeg(["-i", str(self.root / "raw" / "move.mp4"), "-i", str(self.root / "raw" / "talk.mp4"), "-filter_complex", "[0:v]trim=0:2,setpts=PTS-STARTPTS[a];[1:v]trim=0:2,setpts=PTS-STARTPTS,scale=640:360,setsar=1[b];[a][b]concat=n=2[v]", "-map", "[v]", str(self.root / "raw" / "gone.mp4")])
        self.film("gone", {"op": "add_clip", "media_id": 0}, w=W, h=H, files=("gone.mp4",))
        res = self.call("track_object", project_id="gone", time=1, box=self.box(1), action="hide", wait_seconds=60)
        self.assertIn("NOT HIDDEN", res["warning"])
        self.assertAlmostEqual(res["followed"][1], 2, delta=0.25)

    def test_erase_and_pixelate(self):
        self.film("era", {"op": "add_solid", "color": "#336699", "duration": 1})
        M.run_ffmpeg(["-f", "lavfi", "-i", "color=0x336699:s=640x360:d=1:r=30", "-vf", "drawbox=x=500:y=40:w=60:h=40:color=white:t=fill", str(self.root / "raw" / "mark.mp4")])
        mid = self.call("import_media", project_id="era", path="raw/mark.mp4")["media_id"]
        self.edit("era", {"op": "add_clip", "media_id": mid, "index": 0})
        c = self.doc("era")["clips"][0]["id"]
        self.edit("era", {"op": "blur_region", "clip_id": c, "x": 0.76, "y": 0.08, "w": 0.14, "h": 0.17, "style": "erase"}, {"op": "blur_region", "clip_id": c, "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2, "style": "pixelate"})
        self.assertLess(np.abs(self.at(self.picture("era", 0.5), 530 / 640, 60 / 360) - (0x33, 0x66, 0x99)).max(), 12)
        with self.assertRaisesRegex(ToolError, "stays still"):
            self.edit("era", {"op": "blur_region", "clip_id": c, "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2, "style": "erase", "path": [{"t": 0, "x": 0.5, "y": 0.5}]})


class Styles(MakeCase):
    def test_split_screens(self):
        from agent_studio.service_make import LAYOUTS

        mids = self.film("split", {"op": "add_clip", "media_id": 0}, files=("talk.mp4", "green.mp4"))
        cells = [{"media_id": mids[0], "in": 2 * k} for k in range(4)]  # red, green, blue, yellow
        res = self.call("split_screen", project_id="split", layout="grid_4", start=1, duration=1.5, cells=cells, enter="none", background="#000000")
        self.assertEqual(len(res["item_ids"]), 4)
        pic = self.picture("split", 2)
        for (x, y), want in {(.25, .25): (255, 0, 0), (.75, .25): (0, 128, 0), (.25, .75): (0, 0, 255), (.75, .75): (255, 255, 0), (.5, .5): (0, 0, 0)}.items():
            self.assertLess(np.abs(self.at(pic, x, y) - want).max(), 50, (x, y))
        self.assertLess(np.abs(self.at(pic, .5, .25)).max(), 60)
        for name, rects in LAYOUTS.items():
            self.call("split_screen", project_id="split", layout=name, start=3, duration=1, cells=[{"media_id": mids[0], "label": "x"}] * len(rects))
        with self.assertRaisesRegex(ToolError, "cells"):
            self.call("split_screen", project_id="split", layout="grid_4", start=3, duration=1, cells=cells[:2])

    def test_every_style_applies_replaces_and_comes_off(self):
        self.film("sty", {"op": "add_clip", "media_id": 0, "out": 3}, {"op": "add_clip", "media_id": 1, "duration": 3}, {"op": "add_clip", "media_id": 0, "in": 5, "out": 8},
                  {"op": "add_text", "text": "Hi", "start": 0.5, "end": 2}, files=("talk.mp4", "logo.png"))
        plain = self.doc("sty")
        mine = plain["clips"][1]["id"]
        self.edit("sty", {"op": "add_fx", "target_id": mine, "name": "invert"})
        plain = self.doc("sty")
        for name in STYLES:
            with self.subTest(name):
                res = self.call("apply_style", project_id="sty", style=name, wait_seconds=100)
                doc = self.doc("sty")
                self.assertEqual(res["transitions"], 2)
                self.assertEqual(sum(a["role"] == "bgm" for a in doc["audio"]), 1)
                self.assertIn("invert", [f["name"] for f in doc["clips"][1]["fx"]])
                self.assertEqual(len({i["id"] for i in doc["overlays"]}), 2 if name == "cinematic" else 0)
        self.call("apply_style", project_id="sty", style="none", wait_seconds=60)
        doc = self.doc("sty")
        for key in ("overlays", "audio", "texts"):
            self.assertEqual(doc[key], plain[key], key)
        self.assertEqual([(c["in"], c["out"], c["zoom"], c["transition"], c.get("fx", []), c["color"]) for c in doc["clips"]], [(c["in"], c["out"], c["zoom"], c["transition"], c.get("fx", []), c["color"]) for c in plain["clips"]])

    def test_style_renders_and_never_talks_over_a_cut(self):
        mid = self.film("say", {"op": "add_clip", "media_id": 0, "out": 3}, {"op": "add_clip", "media_id": 1, "duration": 3}, files=("talk.mp4", "logo.png"))[0]
        self.call("set_transcript", project_id="say", media_id=mid, segments=[{"start": 2, "end": 3, "text": "last words", "words": [{"text": "last", "start": 2.2, "end": 2.5}, {"text": "words.", "start": 2.5, "end": 2.98}]}])
        res = self.call("apply_style", project_id="say", style="cinematic", wait_seconds=100)
        self.assertEqual((res["transitions"], res["kept_hard_cuts"]), (0, 1))
        pic = self.picture("say", 1)
        self.assertLess(self.at(pic, 0.5, 0.04).max(), 20)  # black bars

    def test_locks_hold(self):
        self.film("lck", {"op": "add_clip", "media_id": 0, "out": 6}, {"op": "lock", "tracks": ["clips"]})
        with self.assertRaises(ToolError):
            self.call("apply_style", project_id="lck", style="hype", music=False, wait_seconds=60)

    def test_caption_looks(self):
        doc = D.new_document()
        for name in D.CAPTION_PRESETS:
            new = D.apply_operations(doc, [{"op": "set_caption_style", "preset": name, "y": 0.5}])[0]["caption_style"]
            self.assertEqual((new["y"], set(new)), (0.5, set(doc["caption_style"])))


class Rhythm(MakeCase):
    def test_cuts_land_on_beats_and_length_stays(self):
        mids = self.film("beat", *[{"op": "add_clip", "media_id": 0, "in": a, "out": a + 1.3} for a in (1, 3, 5, 7)])
        music = self.call("make_music", project_id="beat", mood="upbeat", seconds=5.2, wait_seconds=60)
        before = D.duration(self.doc("beat"))
        res = self.call("sync_to_beat", project_id="beat", hit="pulse", every=2, wait_seconds=60)
        doc = self.doc("beat")
        self.assertGreaterEqual(res["cuts_moved"], 1, mids)
        self.assertAlmostEqual(D.duration(doc), before, places=3)
        for r in D.layout(doc)[1:]:
            self.assertLess(min(abs(r["start"] - b) for b in music["beats"]), 0.02)
        self.assertTrue(all(c["zoom"] for c in doc["clips"]))

    def test_flashes(self):
        self.film("fl", {"op": "add_clip", "media_id": 0, "out": 1.95})  # one red shot
        self.call("make_music", project_id="fl", mood="upbeat", seconds=6, wait_seconds=60)
        self.call("sync_to_beat", project_id="fl", cuts=False, hit="flash", every=1, wait_seconds=60)
        flash = next(o for o in self.doc("fl")["overlays"] if 0.3 < o["start"] < 1.5)
        white = lambda t: self.picture("fl", t).min(axis=2).mean()  # noqa: E731
        self.assertGreater(white(flash["start"] + 0.02), white(flash["start"] - 0.1) + 40)

    def test_words_and_shorts(self):
        mid = self.film("long", {"op": "add_clip", "media_id": 0}, w=640, h=360)[0]
        said = "Hello and welcome back. Why does nobody tell you this secret? It saved me 40 hours. And then we stop."
        words = [{"text": w, "start": round(0.4 + 0.45 * k, 2), "end": round(0.8 + 0.45 * k, 2)} for k, w in enumerate(said.split())]
        self.call("set_transcript", project_id="long", media_id=mid, segments=[{"start": 0.4, "end": words[-1]["end"], "text": said, "words": words}])
        res = self.call("pop_words", project_id="long", phrases=["40 hours", "penguins"], sound="pop")
        self.assertEqual((res["shown"], res["not_said"]), (1, ["penguins"]))
        text = self.doc("long")["texts"][0]
        self.assertAlmostEqual(text["start"], next(w["start"] for w in words if w["text"] == "40"), places=2)
        ideas = self.call("make_shorts", project_id="long", min_seconds=3, max_seconds=6)["suggestions"]
        self.assertTrue(ideas[0]["text"].startswith("Why does nobody"), ideas)
        before = self.doc("long")
        made = self.call("make_shorts", project_id="long", ranges=[{"start": ideas[0]["start"], "end": ideas[0]["end"], "title": "The secret"}], wait_seconds=100)["shorts"][0]
        doc = self.doc(made["project_id"])
        self.assertEqual((doc["output"]["width"], doc["output"]["height"]), (1080, 1920))
        self.assertAlmostEqual(made["duration"], ideas[0]["end"] - ideas[0]["start"], delta=0.05)
        self.assertTrue(doc["captions"][0]["text"].startswith("Why"))
        self.assertEqual(self.doc("long"), before)
        with self.assertRaises(ToolError):
            self.studio.call("make_shorts", {"project_id": "long", "ranges": [{"start": 0, "end": 3}]}, Access(["edit"], ["long"]))
        self.assertEqual(short_ideas([], 1, 9), [])

    def test_pictures_to_share(self):
        self.film("pic", {"op": "add_clip", "media_id": 0, "out": 6})
        res = self.call("make_thumbnail", project_id="pic", time=0.5, text="Big news today", side="left")
        img = np.asarray(Image.open(self.root / res["file"]).convert("RGB"), float)
        self.assertEqual(img.shape[:2], (720, 1280))
        self.assertGreater((img.min(axis=2) > 200).mean(), 0.01)  # white words on the red picture
        self.assertTrue(res["_jpeg"])
        self.call("make_thumbnail", project_id="pic")
        gif = self.call("export_gif", project_id="pic", start=1, end=2, width=160, wait_seconds=100)["file"]
        with Image.open(self.root / gif) as im:
            self.assertEqual((im.format, im.width, im.is_animated), ("GIF", 160, True))
        self.assertIsNotNone(self.studio.rendered_file("pic", "exports", Path(gif).name))
        with self.assertRaises(ToolError):
            self.call("make_thumbnail", scopes=("read", "edit"), project_id="pic")


if __name__ == "__main__":
    unittest.main(verbosity=2)
