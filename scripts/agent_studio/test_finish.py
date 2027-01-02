"""Finishing tools through the service: script editing, scopes, matching, multicam, proxies, relinking, nesting, handing over.
Run: python scripts/agent_studio/test_finish.py"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import numpy as np
import soundfile as sf

from agent_studio import finishing as F
from agent_studio import interchange
from agent_studio import media as M
from agent_studio.fixtures import make_media
from agent_studio.service import Access, Studio, ToolError
from agent_studio.test_smart import words
from dashboard.jobs import JobManager

RATE = 16000


class Finish(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name).resolve()
        cls.raw = cls.root / "raw"
        make_media(cls.raw)
        # Two people, two cameras, each with its own microphone that also hears the other person faintly. Camera b starts 1.5s later.
        rng = np.random.default_rng(3)
        n = RATE * 16
        voice = [np.zeros(n, np.float32) for _ in range(2)]
        for who, a, b in ((0, 0, 4), (1, 4, 8), (0, 8, 12), (1, 12, 16)):
            for t in np.arange(a + 0.1, b - 0.2, 0.31):
                k, size = int((t + rng.uniform(0, 0.1)) * RATE), int(0.15 * RATE)
                voice[who][k:k + size] = rng.normal(0, 0.3, size) * np.hanning(size)
        for name, own, start, color in (("a", 0, 0, "0x904040"), ("b", 1, 1.5, "0x406090")):
            mix = (voice[own] + 0.12 * voice[1 - own] + rng.normal(0, 0.002, n))[int(start * RATE):]
            sf.write(cls.raw / f"{name}.wav", np.clip(mix, -1, 1), RATE)
            M.run_ffmpeg(["-f", "lavfi", "-i", f"color={color}:s=320x180:r=30", "-i", str(cls.raw / f"{name}.wav"), "-shortest", "-c:v", "libx264", "-preset", "ultrafast", str(cls.raw / f"cam_{name}.mp4")])
        M.run_ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=4", "-f", "lavfi", "-i", "sine=440:d=4", "-vf", "eq=brightness=0.1", "-c:v", "libx264", "-preset", "ultrafast", str(cls.raw / "big.mp4")])
        M.run_ffmpeg(["-i", str(cls.raw / "big.mp4"), "-vf", "scale=640:-2,colorchannelmixer=rr=0.7:bb=1.25,eq=contrast=0.7", "-c:v", "libx264", "-preset", "ultrafast", str(cls.raw / "cold.mp4")])
        cls.studio = Studio(cls.root, JobManager(cls.root / "cache" / "jobs.json"))

    def call(self, tool, **args):
        res = self.studio.call(tool, args, Access(["read", "edit", "render", "export"]))
        self.assertNotEqual(res.get("state"), "running", res)
        return res

    def new(self, pid, *files):
        self.call("create_project", project_id=pid, width=640, height=360)
        return [self.call("import_media", project_id=pid, path=f"raw/{f}")["media_id"] for f in files]

    def edit(self, pid, *ops, **kw):
        return self.call("apply_edits", project_id=pid, operations=list(ops), **kw)

    def test_script_editing(self):
        mid, = self.new("script", "talk.mp4")
        self.call("set_transcript", project_id="script", media_id=mid, segments=[words("one two three four.", 0.5), words("five six seven.", 4)])
        self.edit("script", {"op": "add_clip", "media_id": mid}, {"op": "generate_captions", "words_per_card": 3})
        s = self.call("get_script", project_id="script")
        self.assertEqual([x["text"] for x in s["lines"]], ["one two three four.", "five six seven."])
        res = self.call("cut_words", project_id="script", ranges=[[1, 2], [5, 5]], base_revision=s["revision"])
        self.assertEqual(res["removed"], ["two three", "six"])
        after = self.call("get_script", project_id="script")
        self.assertEqual(" ".join(x["text"] for x in after["lines"]), "one four. five seven.")
        caps = self.call("get_timeline", project_id="script")["captions"]
        self.assertEqual(" ".join(c["text"] for c in caps), "one four. five seven.")
        for bad, why in (([[0, 0]], s["revision"]), ([[0, 2], [2, 3]], after["revision"]), ([[0, 9]], after["revision"])):
            with self.assertRaises(ToolError):
                self.call("cut_words", project_id="script", ranges=bad, base_revision=why)
        self.assertEqual(self.call("search_media", project_id="script", query="six seven")["results"][0]["start"], 4)
        diff = self.call("compare_revisions", project_id="script", before=s["revision"])
        self.assertLess(diff["duration"][1], diff["duration"][0])

    def test_dry_run_and_locks(self):
        mid, music = self.new("promise", "talk.mp4", "music.wav")
        first = self.edit("promise", {"op": "add_clip", "media_id": mid}, {"op": "add_audio", "media_id": music, "role": "bgm", "start": 0}, {"op": "lock", "tracks": ["audio"]})
        dry = self.edit("promise", {"op": "remove_range", "start": 1, "end": 2}, dry_run=True)
        self.assertTrue(dry["dry_run"] and dry["changes"])
        self.assertEqual(self.call("get_timeline", project_id="promise")["revision"], first["revision"])
        aid = self.call("get_timeline", project_id="promise")["audio"][0]["id"]
        with self.assertRaisesRegex(ToolError, "lock"):
            self.edit("promise", {"op": "delete_item", "item_id": aid})

    def test_scopes_and_matching(self):
        big, cold = self.new("look", "big.mp4", "cold.mp4")
        self.edit("look", {"op": "add_clip", "media_id": big}, {"op": "add_clip", "media_id": cold})
        ids = [c["id"] for c in self.call("get_timeline", project_id="look")["clips"]]
        m = self.call("match_color", project_id="look", reference_clip_id=ids[0], clip_ids=[ids[1]], strength=1, wait_seconds=100)["matched"][0]
        self.assertLess(m["difference_after"], m["difference_before"] * 0.5)
        self.assertEqual(self.call("view_scopes", project_id="look", time=1, media_id=big)["_jpeg"][:2], b"\xff\xd8")
        with self.assertRaisesRegex(ToolError, "render_preview"):
            self.call("view_scopes", project_id="look", time=1)

    def test_multicam_follows_the_speaker(self):
        a, b = self.new("cams", "cam_a.mp4", "cam_b.mp4")
        res = self.call("multicam_edit", project_id="cams", camera_media_ids=[a, b], wait_seconds=100)
        self.assertAlmostEqual(res["offsets"][b], -1.5, delta=0.03)
        self.assertEqual(res["chosen_by"], "who is speaking")
        self.assertEqual([s["camera"] for s in res["shots"]], [0, 1, 0, 1])
        for got, want in zip([s["t"] for s in res["shots"]][1:], (2.5, 6.5, 10.5)):
            self.assertAlmostEqual(got, want, delta=0.6)
        self.assertAlmostEqual(res["duration"], 14.5, delta=0.1)
        # One sound runs underneath: it must equal camera a's recording from 1.5s on.
        prev = self.call("render_preview", project_id="cams", wait_seconds=100)
        x, y = F.levels(self.root / prev["file"]), F.levels(self.raw / "a.wav")[15:]
        k = min(len(x), len(y)) - 3
        self.assertGreater(np.corrcoef(x[3:k], y[3:k])[0, 1], 0.9)
        with self.assertRaisesRegex(ToolError, "replace=true"):
            self.call("multicam_edit", project_id="cams", camera_media_ids=[a, b])
        mine = self.call("multicam_edit", project_id="cams", camera_media_ids=[a, b], cuts=[{"t": 0, "camera": 1}, {"t": 5, "camera": 0}], replace=True, wait_seconds=100)
        self.assertEqual([s["camera"] for s in mine["shots"]], [1, 0])

    def test_proxies_only_serve_previews(self):
        mid, = self.new("light", "big.mp4")
        self.edit("light", {"op": "add_clip", "media_id": mid, "in": 0, "out": 2})
        self.assertEqual(self.call("make_proxies", project_id="light", wait_seconds=100)["made"], [mid])
        self.assertEqual(self.call("make_proxies", project_id="light", wait_seconds=100)["made"], [])
        doc = self.studio.load("light")[1]
        from agent_studio.render import profile
        made = lambda q: self.studio._renderer(doc, profile(doc, q), None, lambda *a: None).proxy(mid)  # noqa: E731
        self.assertIsNotNone(made("preview"))
        big = {**doc, "output": {**doc["output"], "width": 1920, "height": 1080}}
        self.assertIsNone(self.studio._renderer(big, profile(big, "export"), None, lambda *a: None).proxy(mid))
        self.call("render_preview", project_id="light", wait_seconds=100)

    def test_small_exports_use_the_originals(self):
        mid, = self.new("small", "big.mp4")
        self.edit("small", {"op": "add_clip", "media_id": mid})
        doc = self.studio.load("small")[1]
        self.call("make_proxies", project_id="small", wait_seconds=100)
        from agent_studio.render import profile
        self.assertIsNone(self.studio._renderer(doc, profile(doc, "export"), None, lambda *a: None).proxy(mid))

    def test_relink(self):
        shutil.copy(self.raw / "cold.mp4", self.raw / "lost.mp4")
        with (self.raw / "lost.mp4").open("ab") as f:
            f.write(b"\0" * 8)
        mid, = self.new("lost", "lost.mp4")
        (self.raw / "archive").mkdir()
        (self.raw / "lost.mp4").rename(self.raw / "archive" / "renamed.mp4")
        with self.assertRaisesRegex(ToolError, "different file"):
            self.call("relink_media", project_id="lost", media_id=mid, path="raw/talk.mp4")
        with self.assertRaises(ToolError):
            self.call("relink_media", project_id="lost", media_id=mid, path="../secret.mp4")
        self.assertEqual(self.call("relink_media", project_id="lost")["relinked"], {mid: "raw/archive/renamed.mp4"})

    def test_nest_and_handover(self):
        talk, music = self.new("inner", "talk.mp4", "music.wav")
        self.edit("inner", {"op": "add_clip", "media_id": talk, "in": 0, "out": 2}, {"op": "add_clip", "media_id": talk, "in": 4, "out": 6},
                  {"op": "add_audio", "media_id": music, "role": "bgm", "start": 0}, {"op": "add_text", "text": "Hi", "start": 0, "end": 1},
                  {"op": "add_marker", "t": 0, "label": "Start", "kind": "chapter"}, {"op": "add_marker", "t": 2, "label": "Next", "kind": "chapter"})
        self.new("outer")
        with self.assertRaises(ToolError):
            self.call("nest_project", project_id="outer", source_project_id="outer")
        nested = self.call("nest_project", project_id="outer", source_project_id="inner", wait_seconds=100)
        self.edit("outer", {"op": "add_clip", "media_id": nested["media_id"]})

        def out(fmt):
            r = self.call("export_project", project_id="inner", format=fmt, wait_seconds=100)
            return r, self.root / r["file"]
        r, path = out("premiere_xml")
        tree = ET.fromstring(path.read_text("utf-8").split("?>", 1)[1].split("<!DOCTYPE xmeml>")[-1])
        clips = tree.findall(".//video/track/clipitem")
        self.assertEqual([(c.findtext("start"), c.findtext("end"), c.findtext("in"), c.findtext("out")) for c in clips], [("0", "60", "0", "60"), ("60", "120", "120", "180")])
        self.assertIn("1 x titles", r["not_carried_over"])
        _, path = out("edl")
        self.assertIn("00:00:04:00 00:00:06:00 01:00:02:00 01:00:04:00", path.read_text())
        _, path = out("otio")
        data = json.loads(path.read_text())
        self.assertTrue(data["OTIO_SCHEMA"].startswith("Timeline"))
        _, path = out("chapters")
        self.assertEqual(path.read_text().split("\n")[:2], ["0:00 Start", "0:02 Next"])
        _, path = out("stems")
        with zipfile.ZipFile(path) as z:
            lengths = []
            for name in z.namelist():
                with z.open(name) as f:
                    lengths.append(sf.info(f).duration)
        self.assertGreaterEqual(len(lengths), 2)
        self.assertTrue(all(abs(x - 4) < 0.05 for x in lengths), lengths)
        with self.assertRaisesRegex(ToolError, "nothing to write"):
            self.call("export_project", project_id="outer", format="chapters")
        self.assertIsNotNone(self.studio.rendered_file("inner", "exports", path.name))

    def test_prores_master(self):
        mid, = self.new("master", "talk.mp4")
        self.edit("master", {"op": "add_clip", "media_id": mid, "in": 0, "out": 1})
        res = self.call("export_video", project_id="master", codec="prores", wait_seconds=100)
        self.assertTrue(res["file"].endswith(".mov"))
        self.assertAlmostEqual(M.probe(self.root / res["file"])["duration"], 1, delta=0.05)

    def test_moments_and_story(self):
        mid, = self.new("story", "talk.mp4")
        m = self.studio.load("story")[1]["media"][mid]
        self.studio._cached("story", m, "speech1", lambda: [[0.2, 2], [4.5, 6]])
        self.assertIn("moments", self.call("find_moments", project_id="story", media_id=mid, wait_seconds=100))
        self.edit("story", {"op": "add_clip", "media_id": mid, "in": 0, "out": 2}, {"op": "set_media_info", "media_id": mid, "ai_generated": True, "tags": ["interview"]},
                  {"op": "add_marker", "t": 1, "label": "the promise", "kind": "setup"})
        self.assertTrue(self.call("check_edit", project_id="story")["story_notes"])
        self.assertEqual(self.call("search_media", project_id="story", query="interview")["results"][0]["media_id"], mid)

    def test_timecode(self):
        self.assertEqual(interchange.timecode(30 * 3661 + 7, 29.97), "01:01:01:07")


if __name__ == "__main__":
    unittest.main(verbosity=2)
