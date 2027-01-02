"""One-call tool tests. Run: python scripts/agent_studio/test_smart.py"""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import numpy as np
import soundfile as sf
from PIL import Image

from agent_studio import media as M
from agent_studio import smart
from agent_studio.fixtures import make_media
from agent_studio.service import Access, Studio, ToolError, _read
from dashboard.jobs import JobManager


def words(text: str, start: float = 0.0, step: float = 0.4) -> dict:
    ws = [{"text": w, "start": start + k * step, "end": start + k * step + 0.3} for k, w in enumerate(text.split())]
    return {"start": start, "end": ws[-1]["end"], "text": text, "words": ws}


class Findings(unittest.TestCase):
    def test_mistakes(self):
        found = smart.find_mistakes([words("so um today I want today I want to talk"), words("this is the best part", 10), words("this is the best part yes", 14)])
        self.assertEqual([(m["kind"], m["text"]) for m in found], [("filler", "um"), ("restart", "today I want"), ("retake", "this is the best part")])
        self.assertEqual(smart.find_mistakes([words("it was very very good சின்ன சின்ன ஆசை")]), [])

    def test_pause_with_action_is_kept(self):
        motion = [0.01] * 80
        motion[48:52] = [0.2] * 4  # something happens at 12s
        cut, kept = smart.dead_air([[1, 4], [7, 10], [14, 19]], {"motion": motion}, 20, "normal")
        self.assertEqual(kept, [[10, 14]])
        self.assertEqual(cut, [[0, 0.85], [4.15, 6.85], [19.15, 20]])

    def test_slivers_between_cuts_go_but_words_stay(self):
        word = [{"start": 1.05, "end": 1.15, "text": "I"}]
        self.assertEqual(smart.merge([[0, 1], [1.2, 2]]), [[0, 2]])
        self.assertEqual(smart.merge([[0, 1], [1.2, 2]], words=word), [[0, 1], [1.2, 2]])
        self.assertEqual(smart.merge([[0, 1], [1.2, 2]], [(1.05, 1.15)]), [[0, 1], [1.2, 2]])

    def test_badly_timed_transcript_is_noticed(self):
        self.assertEqual(smart.misplaced_words([words("a b c d")], [[0, 2]]), 0)
        self.assertEqual(smart.misplaced_words([words("a b c d")], [[0, 0.8]]), 0.25)

    def test_protected_ranges_are_left_out(self):
        self.assertEqual(smart.merge([[0, 1], [1.02, 2], [5, 6]], [(5.5, 7)]), [[0, 2]])


class Tools(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name).resolve()
        raw = cls.root / "raw"
        make_media(raw)
        # A white box crossing a dark frame from left to right.
        M.run_ffmpeg(["-f", "lavfi", "-i", "color=0x202020:s=640x360:r=30:d=6", "-f", "lavfi", "-i", "color=white:s=60x120:r=30:d=6", "-filter_complex",
                      "[0][1]overlay=x='40+80*t':y=120", "-c:v", "libx264", "-preset", "ultrafast", str(raw / "walk.mp4")])
        # The same clicks at irregular times, recorded twice; the second recorder started 1.7s earlier and is noisy.
        rng, rate = np.random.default_rng(1), 16000
        event = np.zeros(rate * 12, np.float32)
        for t in np.cumsum(rng.uniform(0.3, 1.1, 14)):
            k = int(t * rate)
            event[k:k + 800] += (rng.normal(0, 0.4, 800) * np.exp(-np.arange(800) / 200))[:len(event[k:k + 800])]
        sf.write(raw / "cam.wav", event[int(1.7 * rate):], rate)
        sf.write(raw / "mic.wav", np.clip(event * 0.5 + rng.normal(0, 0.01, len(event)), -1, 1), rate)
        M.run_ffmpeg(["-f", "lavfi", "-i", "color=blue:s=320x180:r=30", "-i", str(raw / "cam.wav"), "-shortest", "-c:v", "libx264", "-preset", "ultrafast", str(raw / "cam.mp4")])
        beat = np.zeros(rate * 12, np.float32)
        for k in range(24):
            beat[k * rate // 2:k * rate // 2 + 1600] = np.sin(np.arange(1600) * 0.4) * np.exp(-np.arange(1600) / 300)
        sf.write(raw / "beat.wav", beat, rate)
        cls.studio = Studio(cls.root, JobManager(cls.root / "cache" / "jobs.json"))

    def call(self, tool, **args):
        res = self.studio.call(tool, args, Access(["read", "edit", "render"]))
        self.assertNotEqual(res.get("state"), "running", res)
        return res

    def new(self, pid, *files, w=640, h=360):
        self.call("create_project", project_id=pid, width=w, height=h)
        return [self.call("import_media", project_id=pid, path=f"raw/{f}")["media_id"] for f in files]

    def test_follow_subject_keeps_it_in_a_vertical_frame(self):
        mid, = self.new("walk", "walk.mp4", w=360, h=640)
        self.call("apply_edits", project_id="walk", operations=[{"op": "add_clip", "media_id": mid}, {"op": "split_clip", "at": 3}])
        self.assertEqual(self.call("follow_subject", project_id="walk", wait_seconds=100)["clips"], 2)
        prev = self.call("render_preview", project_id="walk", wait_seconds=100)
        for t in (1, 2.5, 4, 5.5):
            img = np.asarray(Image.open(io.BytesIO(M.grab_frame(self.root / prev["file"], t, 999))).convert("L"))
            self.assertGreater((img > 180).mean(), 0.08, f"subject lost at {t}s")

    def test_sync_sound(self):
        cam, mic = self.new("sync", "cam.mp4", "mic.wav")
        self.call("apply_edits", project_id="sync", operations=[{"op": "add_clip", "media_id": cam}])
        res = self.call("sync_sound", project_id="sync", camera_media_id=cam, sound_media_id=mic, wait_seconds=100)
        self.assertAlmostEqual(res["offset"], 1.7, delta=0.03)
        self.call("apply_edits", project_id="sync", operations=[{"op": "remove_range", "start": 2, "end": 4}])
        prev = self.call("render_preview", project_id="sync", wait_seconds=100)
        out, src = smart.load_audio(self.root / prev["file"], 8000), smart.load_audio(self.root / "raw" / "cam.wav", 8000)
        env = lambda x: np.convolve(np.abs(x), np.ones(80), "same")  # noqa: E731
        a, b = env(out[3 * 8000:7 * 8000]), env(src[5 * 8000:9 * 8000])
        self.assertLess(abs(int(np.argmax(np.correlate(a[:24000:4], b[:24000:4], "full"))) - 5999) * 4 / 8000, 0.045)
        beat = self.call("import_media", project_id="sync", path="raw/music.wav")["media_id"]
        with self.assertRaisesRegex(ToolError, "No reliable match"):
            self.call("sync_sound", project_id="sync", camera_media_id=cam, sound_media_id=beat, wait_seconds=100)

    def test_beat_montage_cuts_on_the_beat(self):
        walk, logo, talk, beat = self.new("montage", "walk.mp4", "logo.png", "talk.mp4", "beat.wav")
        res = self.call("beat_montage", project_id="montage", media_ids=[walk, logo, talk], music_media_id=beat, wait_seconds=100)
        self.assertEqual(res["shots"], 3)
        tl = self.call("get_timeline", project_id="montage")
        beats = _read(next((self.root / "projects/montage/agent_edit/analysis").glob("*_beats1.json")))["beats"]
        for c in tl["clips"]:
            self.assertLess(min(abs(c["start"] + tl["audio"][0]["in"] - b) for b in beats), 0.035)

    def test_auto_edit_and_versions(self):
        talk, walk, music = self.new("auto", "talk.mp4", "walk.mp4", "music.wav")
        m = self.studio.load("auto")[1]["media"][talk]
        # A tone is not a voice, so give the detector's answer directly; the rest of the pipeline is real.
        self.studio._cached("auto", m, "speech1", lambda: [[1.5, 4], [6.2, 9.5]])
        self.call("set_transcript", project_id="auto", media_id=talk, segments=[words("well um this is my whole story", 1.6), words("and this is the end", 6.3)])
        res = self.call("auto_edit", project_id="auto", media_ids=[talk, walk], title="My story", music_media_id=music, format="vertical", wait_seconds=110)
        self.assertEqual({c["kind"] for c in res["cut"]}, {"filler", "dead air"})
        self.assertEqual([(k["start"], k["end"]) for k in res["kept_pauses"]], [(4, 6.2)])  # the picture changes during it
        self.assertLess(res["duration"], res["raw_duration"])
        tl = self.call("get_timeline", project_id="auto")
        self.assertNotIn("um", " ".join(c["text"] for c in tl["captions"]).split())
        self.assertEqual((tl["output"]["width"], len(tl["texts"]), len(tl["audio"])), (1080, 1, 1))
        with self.assertRaisesRegex(ToolError, "replace=true"):
            self.call("auto_edit", project_id="auto", media_ids=[talk])
        ver = self.call("make_version", project_id="auto", new_project_id="auto_wide", format="landscape", wait_seconds=100)
        self.assertEqual((ver["width"], ver["height"]), (1920, 1080))
        self.assertEqual(self.call("get_timeline", project_id="auto_wide")["duration"], tl["duration"])
        self.call("undo", project_id="auto")
        self.assertEqual(self.call("get_timeline", project_id="auto")["clips"], [])


if __name__ == "__main__":
    unittest.main()
