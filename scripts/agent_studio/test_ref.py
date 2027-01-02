"""Directing: learning from a reference, kinds of videos, judging the cut, adjustment layers, sound pictures. Run: python scripts/agent_studio/test_ref.py"""

from __future__ import annotations

import io
import json
import re
import subprocess
import unittest
from pathlib import Path

from test_make import MakeCase, M, D, ToolError, synth

import numpy as np
from PIL import Image

from agent_studio import reference as R
from agent_studio.formats import FORMATS
from agent_studio.service import TOOLS
from agent_studio.service_make import STYLES

CUTS = [1.5, 3.0, 4.5, 6.0, 7.5, 9.0, 10.5]


def reference(path: Path) -> None:
    """12s, orange and dark, a cut every 1.5s, a caption line at 0.8 of the height, a click on each cut over soft music."""
    font = "C\\:/Windows/Fonts/arialbd.ttf" if Path("C:/Windows/Fonts/arialbd.ttf").exists() else ""
    looks = ["gradients=s=640x360:r=30:d=1.5:c0=0x{:02x}{:02x}{:02x}:c1=0x{:02x}{:02x}{:02x}:x0=0:y0=0:x1=640:y1=360:speed=0.00001:seed=1".format(*c) for c in ([200, 90, 20, 60, 20, 5], [110, 40, 5, 30, 10, 0]) * 4]
    graph = ";".join(f"{q}[v{k}]" for k, q in enumerate(looks)) + ";" + "".join(f"[v{k}]" for k in range(8)) + "concat=n=8[j];[j]" + ",".join(
        f"drawtext={"fontfile='" + font + "':" if font else ''}text='{w}':fontsize=26:fontcolor=white:borderw=3:x=(w-tw)/2:y=288-th/2:enable='between(t,{k * 1.5},{k * 1.5 + 1.5})'" for k, w in enumerate(["look at this one", "what a day", "we go again", "this is the best", "no way at all", "here it comes", "wait for it", "see you there"])) + ",format=yuv420p[v]"
    sound = "sine=f=220:r=48000:d=12,volume=0.15[a0];sine=f=1500:r=48000:d=12,volume='if(lt(mod(t,1.5),0.08)*gte(t,1),0.9,0)':eval=frame[a1];[a0][a1]amix=2:normalize=0[a]"
    M.run_ffmpeg(["-filter_complex", graph + ";" + sound, "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-c:a", "aac", str(path)])


def words(text: str, start: float, gap: float = 0.3) -> dict:
    w = [{"text": q, "start": start + k * gap, "end": start + k * gap + gap * 0.9} for k, q in enumerate(text.split())]
    return {"start": w[0]["start"], "end": w[-1]["end"], "text": text, "words": w}


class Base(MakeCase):
    def edit(self, pid, *ops):
        return self.call("apply_edits", project_id=pid, base_revision=self.studio.load(pid)[0], operations=list(ops))

    def frame(self, pid: str, t: float) -> np.ndarray:
        self.call("render_preview", project_id=pid, wait_seconds=55)
        path = max((self.root / "projects" / pid / "agent_edit" / "previews").glob("*.mp4"), key=lambda p: p.stat().st_mtime_ns)
        return np.asarray(Image.open(io.BytesIO(M.grab_frame(path, t, 320))).convert("RGB")).astype(int)


class Learning(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        reference(cls.root / "raw" / "ref.mp4")

    def test_measures_and_applies(self):
        path = self.root / "raw" / "ref.mp4"
        found = R.study(path, M.probe(path))
        self.assertEqual(found["pace"]["cuts_per_minute"], 35.0, found["pace"])
        self.assertAlmostEqual(found["pace"]["typical_shot"], 1.5, delta=0.05)
        self.assertAlmostEqual(found["captions"]["y"], 0.8, delta=0.03)
        self.assertGreater(found["picture"]["warmth"], 0.1)
        self.assertGreater(found["sound"]["hits_on_cuts_share"], 0.7)
        self.assertTrue(found["sound"]["music"])

        mid, ref = self.two()
        got = self.call("study_reference", project_id="learn", media_id=ref, name="warm_fast")
        self.assertTrue(got["in_words"][0].startswith("fast") or got["in_words"][0].startswith("very fast"))
        saved = (self.root / "assets" / "reference_styles" / "warm_fast.json").read_text()
        self.assertNotIn("ref.mp4", saved)
        before = self.studio.load("learn")[0]
        res = self.call("match_reference", project_id="learn", style="warm_fast")
        doc = self.studio.load("learn")[1]
        self.assertTrue(all(c["color"].get("curves") for c in doc["clips"]))
        self.assertTrue(doc["captions"])
        self.assertAlmostEqual(doc["caption_style"]["y"], 0.8, delta=0.03)
        self.assertEqual(sum(a["role"] == "bgm" for a in doc["audio"]), 1)
        self.assertIn("left_to_you", res)
        self.assertNotEqual(before, res["revision"])
        review = self.call("review_edit", project_id="learn", style="warm_fast")
        self.assertTrue(review["fix_first"])
        again = self.call("match_reference", project_id="learn", style="warm_fast", parts=["music", "captions"])
        self.assertEqual(sum(a["role"] == "bgm" for a in self.studio.load("learn")[1]["audio"]), 1, again)
        with self.assertRaises(ToolError):
            self.call("match_reference", project_id="learn", style="../secret")

    def two(self):
        self.call("create_project", project_id="learn", width=320, height=180)
        mid = self.call("import_media", project_id="learn", path="raw/talk.mp4")["media_id"]
        ref = self.call("import_media", project_id="learn", path="raw/ref.mp4")["media_id"]
        self.call("set_transcript", project_id="learn", media_id=mid, segments=[words("we start here.", 0.3), words("then we go on.", 3), words("that is all.", 7)])
        self.edit("learn", {"op": "add_clip", "media_id": mid})
        return mid, ref


class Directing(Base):
    def start(self, pid, file="talk.mp4"):
        self.call("create_project", project_id=pid, width=320, height=180)
        mid = self.call("import_media", project_id=pid, path=f"raw/{file}")["media_id"]
        self.edit(pid, {"op": "add_clip", "media_id": mid})
        return mid

    def test_plans_name_things_that_exist(self):
        for kind, f in FORMATS.items():
            got = self.call("plan_video", kind=kind)
            self.assertTrue(got["parts"] and got["avoid"])
            self.assertIn(f["style"], STYLES)
            self.assertTrue(f["captions"] is None or f["captions"] in D.CAPTION_PRESETS, f["captions"])
            self.assertLessEqual(set(f["music"]), set(synth.MOODS), f["music"])
        self.assertEqual(set(self.call("plan_video")["kinds"]), set(FORMATS))
        said = json.dumps([list(f.values()) for f in FORMATS.values()])
        known = set(TOOLS) | set(D.OPS)
        for word in set(re.findall(r"\b[a-z]+_[a-z_]+\b", said)):
            self.assertIn(word, known | set(STYLES) | set(D.CAPTION_PRESETS), word)

    def test_review_finds_the_boring_part(self):
        self.start("dull")
        got = self.call("review_edit", project_id="dull", kind="short")
        said = " ".join(f["what"] for f in got["fix_first"])
        self.assertIn("Nothing changes for 10.0s", said)
        self.assertIn("first 3 seconds", said)
        self.edit("dull", *({"op": "add_text", "text": str(k), "start": k * 1.5, "end": k * 1.5 + 1} for k in range(7)))
        self.assertNotIn("Nothing changes", " ".join(f["what"] for f in self.call("review_edit", project_id="dull", kind="short")["fix_first"]))

    def test_adjustment_layer_changes_only_its_time(self):
        self.start("adj")
        plain = self.frame("adj", 0.5)
        res = self.edit("adj", {"op": "add_adjustment", "start": 1, "end": 3, "color": {"saturation": 0}, "label": "memory"})
        item = res["results"][0]["item_id"]
        self.assertLess(np.ptp(self.frame("adj", 1.5)[90, 160]), 25)
        self.assertLess(np.ptp(self.frame("adj", 2.7)[90, 160]), 25)  # over the next clip colour too
        self.assertLess(np.abs(self.frame("adj", 0.5) - plain).max(), 12)
        self.assertGreater(np.ptp(self.frame("adj", 3.5)[90, 160]), 80)
        self.assertEqual(self.call("get_timeline", project_id="adj")["adjustments"][0]["label"], "memory")
        self.edit("adj", {"op": "update_item", "item_id": item, "start": 6})
        self.assertEqual(self.studio.load("adj")[1]["adjustments"][0]["end"], 8)
        self.edit("adj", {"op": "delete_item", "item_id": item})
        self.assertEqual(self.studio.load("adj")[1]["adjustments"], [])

    def test_copy_look(self):
        mid = self.start("copy")
        self.edit("copy", {"op": "add_clip", "media_id": mid})
        a, b = (c["id"] for c in self.studio.load("copy")[1]["clips"])
        self.edit("copy", {"op": "set_color", "clip_id": a, "contrast": 1.3}, {"op": "set_zoom", "clip_id": a, "keyframes": [{"t": 0, "scale": 1}, {"t": 2, "scale": 1.4}]})
        self.edit("copy", {"op": "copy_look", "from_id": a, "to": [b], "what": ["color", "zoom"]})
        one, two = self.studio.load("copy")[1]["clips"]
        self.assertEqual((one["color"], one["zoom"]), (two["color"], two["zoom"]))

    def test_duplicate(self):
        mid = self.start("twice")
        self.edit("twice", {"op": "split_clip", "at": 4}, {"op": "add_text", "text": "hi", "start": 1, "end": 2}, {"op": "add_overlay", "media_id": mid, "start": 0, "duration": 3, "x": 0.5, "y": 0.5, "width": 0.3})
        doc = self.studio.load("twice")[1]
        self.edit("twice", {"op": "duplicate", "item_id": doc["clips"][0]["id"]}, {"op": "duplicate", "item_id": doc["texts"][0]["id"], "start": 5}, {"op": "duplicate", "item_id": doc["overlays"][0]["id"]})
        new = self.studio.load("twice")[1]
        self.assertEqual([c["out"] - c["in"] for c in new["clips"]], [4, 4, 6])
        self.assertEqual(len({c["id"] for c in new["clips"]}), 3)
        self.assertEqual(sorted((t["start"], t["end"]) for t in new["texts"]), [(1, 2), (5, 6)])
        self.assertEqual(len(new["overlays"]), 2)
        with self.assertRaises(ToolError):
            self.edit("twice", {"op": "duplicate", "item_id": "nope"})

    def test_sound_picture_and_progress_bar(self):
        mid = self.start("viz")
        for kind in ("bars", "wave", "ring"):
            self.call("make_visualizer", project_id="viz", media_id=mid, start=0, duration=6, kind=kind, width=0.5, y=0.5)
        doc = self.studio.load("viz")[1]
        file = self.studio.resolve(doc)(doc["overlays"][0]["media_id"])

        def ink(t):
            raw = subprocess.run([M.ffmpeg_path(), "-v", "error", "-ss", str(t), "-i", str(file), "-frames:v", "1", "-pix_fmt", "rgba", "-f", "rawvideo", "-"], capture_output=True).stdout
            return (np.frombuffer(raw, np.uint8).reshape(-1, 4)[:, 3] > 128).mean()
        self.assertGreater(ink(2), 1.3 * ink(5.5))  # the tone stops at four seconds
        self.edit("viz", *({"op": "delete_item", "item_id": o["id"]} for o in doc["overlays"]))
        self.call("add_progress_bar", project_id="viz", color="#FF00FF", height=0.05)
        self.call("add_progress_bar", project_id="viz", color="#FF00FF", height=0.05)
        self.assertEqual(len(self.studio.load("viz")[1]["overlays"]), 1)
        row = self.frame("viz", 5)[176]
        lit = (abs(row - [255, 0, 255]).max(axis=1) < 60)
        self.assertAlmostEqual(lit.mean(), 0.5, delta=0.03)

    def test_captions_come_in(self):
        self.start("srt")
        got = self.call("import_captions", project_id="srt", text="\ufeff1\r\n00:00:01,000 --> 00:00:02,500\r\n<i>வணக்கம்</i> நண்பர்களே\r\n\r\n2\r\n00:00:03,000 --> 00:00:04,000\r\ntwo\r\nlines\r\n")
        self.assertEqual(got["captions"], 2)
        caps = self.studio.load("srt")[1]["captions"]
        self.assertEqual([c["text"] for c in caps], ["வணக்கம் நண்பர்களே", "two lines"])
        vtt = self.call("import_captions", project_id="srt", text="WEBVTT\n\n00:01.000 --> 00:02.000\nhi there\n")
        self.assertEqual(vtt["captions"], 1)
        with self.assertRaises(ToolError):
            self.call("import_captions", project_id="srt", text="nothing with any times")

    def test_tamil_captions_and_kuthu(self):
        self.start("tamil")
        self.call("import_captions", project_id="tamil", text="1\n00:00:01,000 --> 00:00:03,000\nவணக்கம் நண்பர்களே\n")
        self.edit("tamil", {"op": "set_caption_style", "preset": "tamil"})
        quiet = self.frame("tamil", 0.5)
        self.assertGreater((np.abs(self.frame("tamil", 1.5) - quiet).max(axis=2) > 90).mean(), 0.004)
        song = self.call("make_music", project_id="tamil", mood="kuthu", seconds=8)
        self.assertEqual(round(song["bpm"]), 150)


if __name__ == "__main__":
    unittest.main()
