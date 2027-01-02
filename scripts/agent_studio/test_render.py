"""Renderer tests: they check actual pixels, sound levels and timing. Run: python scripts/agent_studio/test_render.py"""

from __future__ import annotations

import io
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image

from agent_studio import document as D
from agent_studio import media as M
from agent_studio.fixtures import COLORS, RGB, make_media
from agent_studio.render import Renderer, build_ass, profile


class RenderCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        make_media(cls.dir)
        cls.addClassCleanup(cls.tmp.cleanup)

    def doc(self, *ops, w=640, h=360, fps=30):
        doc = D.new_document(w, h, fps)
        for name in ("talk.mp4", "music.wav", "logo.png", "green.mp4", "invert.cube"):
            doc["media"][name.split(".")[0]] = {"path": name, "sha256": name, **M.probe(self.dir / name)}
        return self.edit(doc, *ops) if ops else doc

    def edit(self, doc, *ops, **kw):
        return D.apply_operations(doc, list(ops), **kw)[0]

    def render(self, doc, quality="preview"):
        r = Renderer(doc, resolve=lambda m: self.dir / doc["media"][m]["path"], cache_dir=self.dir / "cache", prof=profile(doc, quality))
        out = self.dir / f"{self.id().split('.')[-1]}.mp4"
        info = r.render(out)
        return out, info

    def pixel(self, path, t, x=0.5, y=0.5):
        img = Image.open(io.BytesIO(M.grab_frame(path, t, 4000))).convert("RGB")
        return img.getpixel((int(x * (img.width - 1)), int(y * (img.height - 1))))

    def assertColor(self, got, want, tol=45):
        want = RGB.get(want, want)
        self.assertTrue(all(abs(a - b) <= tol for a, b in zip(got, want)), f"{got} is not close to {want}")

    def level(self, path, start, end, band=None):
        f = f"atrim={start}:{end}" + (f",bandpass=f={band}:w=200" if band else "") + ",volumedetect"
        return float(re.search(r"mean_volume: (-?[\d.]+)", M.run_ffmpeg(["-i", str(path), "-vn", "-af", f, "-f", "null", "-"]))[1])


class Basics(RenderCase):
    def test_cuts_land_on_the_right_footage(self):
        doc = self.doc({"op": "add_clip", "media_id": "talk"}, {"op": "remove_range", "start": 1, "end": 5})
        out, info = self.render(doc)
        self.assertAlmostEqual(info["duration"], 6)
        for t, color in ((0.5, "red"), (1.1, "blue"), (2.5, "yellow"), (5, "white")):
            self.assertColor(self.pixel(out, t), color)

    def test_only_changed_clips_are_redone(self):
        doc = self.doc({"op": "add_clip", "media_id": "talk"}, *[{"op": "split_clip", "at": t} for t in (2, 4, 6, 8)])
        self.render(doc)
        doc = self.edit(doc, {"op": "set_effects", "clip_id": doc["clips"][2]["id"], "grayscale": True})
        _, info = self.render(doc)
        self.assertEqual((info["segments"], info["segments_reused"]), (5, 4))

    def test_speed_reverse_freeze_and_stills(self):
        doc = self.doc({"op": "add_clip", "media_id": "talk", "speed": 2}, {"op": "add_clip", "media_id": "talk", "in": 0, "out": 4, "reverse": True},
                       {"op": "add_freeze_frame", "media_id": "talk", "at": 5, "duration": 1}, {"op": "add_clip", "media_id": "logo", "duration": 1},
                       {"op": "add_solid", "color": "#102030", "duration": 1})
        out, info = self.render(doc)
        self.assertAlmostEqual(info["duration"], 12)
        for t, color in ((0.5, "red"), (4.5, "white"), (5.5, "green"), (8.5, "red"), (9.5, "blue"), (10.5, (255, 0, 255)), (11.5, (16, 32, 48))):
            self.assertColor(self.pixel(out, t), color)

    def test_footage_with_other_colour_tags_joins_stills(self):
        # Browser and phone recordings can place chroma differently from stills and plain cards.
        M.run_ffmpeg(["-f", "lavfi", "-i", "color=red:s=320x180:r=30:d=2", "-f", "lavfi", "-i", "sine=d=2", "-vf", "format=yuv420p,setparams=chroma_location=center",
                      "-c:v", "libx264", "-chroma_sample_location", "center", str(self.dir / "centre.mp4")])
        doc = self.doc(w=320, h=180)
        doc["media"]["centre"] = {"path": "centre.mp4", "sha256": "centre", **M.probe(self.dir / "centre.mp4")}
        doc = self.edit(doc, {"op": "add_clip", "media_id": "centre"}, {"op": "add_freeze_frame", "media_id": "centre", "at": 1, "duration": 1},
                        {"op": "add_solid", "color": "#0000FF", "duration": 1}, {"op": "add_clip", "media_id": "centre", "out": 1})
        out, info = self.render(doc)
        self.assertAlmostEqual(info["duration"], 5)
        self.assertColor(self.pixel(out, 3.5), (0, 0, 255))
        self.assertColor(self.pixel(out, 4.5), "red")

    def test_export_is_full_size_and_loudness_hits_target(self):
        doc = self.doc({"op": "add_clip", "media_id": "talk", "out": 4}, w=1080, h=1920)
        out, info = self.render(doc, "export")
        self.assertEqual((info["width"], info["height"]), (1080, 1920))
        loud = M.measure_loudness(out)
        self.assertAlmostEqual(loud["integrated_lufs"], -14, delta=1)
        self.assertLessEqual(loud["true_peak_db"], -0.9)

    def test_sound_stays_in_sync_after_many_cuts_at_ntsc_rate(self):
        # A white flash and a beep share the same instant in the source; they must still match at the end.
        M.run_ffmpeg(["-f", "lavfi", "-i", "color=black:s=320x180:r=30000/1001:d=12", "-f", "lavfi", "-i", "sine=f=1000:r=44100:d=12", "-vf",
                      "drawbox=color=white:t=fill:enable='between(mod(t,1),0.5,0.6)'", "-af", "volume=0:enable='not(between(mod(t,1),0.5,0.6))'",
                      "-c:v", "libx264", "-preset", "ultrafast", str(self.dir / "sync.mp4")])
        doc = self.doc(w=320, h=180, fps=29.97)
        doc["media"]["sync"] = {"path": "sync.mp4", "sha256": "sync", **M.probe(self.dir / "sync.mp4")}
        doc = self.edit(doc, {"op": "add_clip", "media_id": "sync"}, {"op": "remove_source_ranges", "media_id": "sync", "ranges": [[k + 0.73, k + 0.91] for k in range(11)]})
        out, _ = self.render(doc)
        log = M.run_ffmpeg(["-i", str(out), "-vf", "blackdetect=d=0.05:pix_th=0.3", "-af", "silencedetect=noise=-35dB:d=0.05", "-f", "null", "-"])
        flashes = [float(x) for x in re.findall(r"black_end:([\d.]+)", log)][:12]
        beeps = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", log)][:12]
        self.assertGreaterEqual(len(flashes), 11)
        for f, b in zip(flashes, beeps):
            self.assertLess(abs(f - b), 0.045)


class Looks(RenderCase):
    def test_transitions_all_work(self):
        ops = [{"op": "add_clip", "media_id": "talk", "in": 2 * (k % 5), "out": 2 * (k % 5) + 0.8} for k in range(len(D.TRANSITIONS) + 1)]
        doc = self.doc(*ops, w=320, h=180)
        doc = self.edit(doc, *[{"op": "set_transition", "clip_id": c["id"], "type": t, "duration": 0.2} for c, t in zip(doc["clips"][1:], D.TRANSITIONS)])
        out, info = self.render(doc)
        self.assertAlmostEqual(info["duration"], 0.8 * len(doc["clips"]) - 0.2 * len(D.TRANSITIONS), delta=0.05)
        for k in range(len(doc["clips"])):  # between joins every clip must show its own colour, on time
            with self.subTest(after=D.TRANSITIONS[k - 1] if k else "start"):
                self.assertColor(self.pixel(out, 0.6 * k + 0.4), COLORS[k % 5])

    def test_overlays_green_screen_and_zoom(self):
        doc = self.doc({"op": "add_clip", "media_id": "talk", "in": 4, "out": 6},
                       {"op": "add_overlay", "media_id": "logo", "start": 0.5, "duration": 1, "x": 0.15, "y": 0.25, "width": 0.2},
                       {"op": "add_overlay", "media_id": "green", "start": 0.5, "duration": 1, "x": 0.7, "y": 0.5, "width": 0.5, "chroma_key": "#00FF00"},
                       {"op": "punch_in", "start": 0.2, "end": 1.5, "style": "push"})
        out, _ = self.render(doc)
        self.assertColor(self.pixel(out, 1, 0.15, 0.25), (255, 0, 255))
        self.assertColor(self.pixel(out, 1, 0.7, 0.5), "red", 70)
        self.assertColor(self.pixel(out, 1, 0.5, 0.35), "blue")   # keyed out
        self.assertColor(self.pixel(out, 1.8, 0.15, 0.25), "blue")  # overlay over

    def test_zoom_targets_the_chosen_point(self):
        M.run_ffmpeg(["-f", "lavfi", "-i", "color=blue:s=640x360", "-vf", "drawbox=x=480:y=60:w=60:h=60:color=red:t=fill", "-frames:v", "1", str(self.dir / "dot.png")])
        doc = self.doc()
        doc["media"]["dot"] = {"path": "dot.png", "sha256": "dot", **M.probe(self.dir / "dot.png")}
        doc = self.edit(doc, {"op": "add_clip", "media_id": "dot", "duration": 2})
        doc = self.edit(doc, {"op": "set_zoom", "clip_id": doc["clips"][0]["id"], "keyframes": [{"t": 0, "scale": 1}, {"t": 1, "scale": 3, "x": 0.797, "y": 0.25}]})
        out, _ = self.render(doc)
        self.assertColor(self.pixel(out, 0.02), "blue")
        self.assertColor(self.pixel(out, 1.5), "red")

    def test_grade_effects_and_region_blur(self):
        doc = self.doc({"op": "add_clip", "media_id": "talk", "in": 0, "out": 1}, {"op": "add_clip", "media_id": "talk", "in": 0, "out": 1, "fit": "blur"},
                       {"op": "add_clip", "media_id": "talk", "in": 2, "out": 3, "fit": "contain"})
        a, b, c = (x["id"] for x in doc["clips"])
        doc = self.edit(doc, {"op": "set_color", "clip_id": a, "lut_media_id": "invert"},
                        {"op": "set_color", "clip_id": b, "preset": "cinematic", "exposure": 0.2, "gamma": 1.1},
                        {"op": "set_effects", "clip_id": b, "blur": 2, "grain": 5, "vignette": True, "flip_h": True, "sharpen": 0.5, "rgb_split": 4},
                        {"op": "set_effects", "clip_id": c, "grayscale": True}, {"op": "blur_region", "clip_id": c, "x": 0.2, "y": 0.2, "w": 0.3, "h": 0.3, "end": 0.5})
        out, _ = self.render(doc)
        self.assertColor(self.pixel(out, 0.5), (0, 255, 255))
        r, g, b_ = self.pixel(out, 2.5)
        self.assertLess(max(r, g, b_) - min(r, g, b_), 12)

    def test_blurred_area_stays_hidden_in_every_shape(self):
        # Fine stripes stand in for something private at one spot of a wide picture.
        M.run_ffmpeg(["-f", "lavfi", "-i", "color=black:s=640x360:r=30:d=1", "-vf",
                      "format=gray,geq=lum='if(between(X,200,300)*between(Y,100,200),255*mod(floor(X/5),2),0)',format=yuv420p", str(self.dir / "private.mp4")])

        def stripes(shape, **crop):
            for hide in (False, True):
                doc = self.doc(w=shape[0], h=shape[1])
                doc["media"]["private"] = {"path": "private.mp4", "sha256": "private", **M.probe(self.dir / "private.mp4")}
                doc = self.edit(doc, {"op": "add_clip", "media_id": "private", **crop})
                if hide:
                    doc = self.edit(doc, {"op": "blur_region", "clip_id": doc["clips"][0]["id"], "x": 0.27, "y": 0.23, "w": 0.24, "h": 0.38})
                img = Image.open(io.BytesIO(M.grab_frame(self.render(doc)[0], 0.5, 4000))).convert("L")
                row = [max(img.getpixel((x, y)) for y in (round(img.height * 0.417),)) for x in range(img.width)]
                yield max(abs(a - b) for a, b in zip(row, row[6:]))
        for shape, crop in (((640, 360), {}), ((360, 640), {"focus_x": 0.34})):
            shown, hidden = stripes(shape, **crop)
            self.assertGreater(shown, 120)
            self.assertLess(hidden, 60)
        doc_fit = list(stripes((360, 640), fit="contain"))  # the stripes sit in the letterboxed picture here
        self.assertLess(doc_fit[1], 60)

    def test_stabilise_clean_voice_and_slow_motion_run(self):
        doc = self.doc({"op": "add_clip", "media_id": "talk", "in": 1, "out": 2.5, "speed": 0.5, "stabilize": True, "clean_voice": True,
                        "smooth_slowmo": True, "fade_in": 0.3, "fade_out": 0.3, "volume_db": -3}, w=320, h=180)
        self.assertAlmostEqual(self.render(doc)[1]["duration"], 3)

    def test_text_and_captions_are_drawn(self):
        segs = [{"start": 0.2, "end": 1.8, "text": "hello {world} \\N there"}]
        ops = [{"op": "add_text", "text": "TITLE", "start": k * 0.3, "end": k * 0.3 + 1, "preset": p, "animation": a}
               for k, (p, a) in enumerate(zip(list(D.TEXT_PRESETS) + ["plain"], D.ANIMATIONS))]
        doc = self.doc({"op": "add_solid", "color": "#000000", "duration": 2})
        plain, _ = self.render(doc)
        self.assertColor(self.pixel(plain, 1), (0, 0, 0))
        doc = self.edit(doc, {"op": "add_clip", "media_id": "talk", "out": 2}, *ops)
        doc = self.edit(doc, {"op": "generate_captions"}, {"op": "set_caption_style", "uppercase": True}, transcript=lambda m: segs)
        ass = build_ass(doc)
        self.assertNotIn("{WORLD}", ass)
        out, _ = self.render(doc)
        img = Image.open(io.BytesIO(M.grab_frame(out, 0.9, 4000))).convert("L")
        self.assertGreater(sum(img.histogram()[200:]), 200, "no bright title pixels on the black card")
        cap = Image.open(io.BytesIO(M.grab_frame(out, 3, 4000))).convert("RGB").crop((0, int(img.height * 0.75), img.width, int(img.height * 0.9)))
        self.assertGreater(sum(1 for p in cap.get_flattened_data() if min(p) > 200), 50, "no caption on the red clip")


class CaptionTiming(unittest.TestCase):
    def test_one_caption_at_a_time(self):
        doc = D.new_document()
        doc["captions"] = [{"id": "a", "start": 1, "end": 2, "text": "x y z", "words": [
            {"text": "x", "start": 1, "end": 1.2}, {"text": "y", "start": 2.5, "end": 2.6}, {"text": "z", "start": 1.1, "end": 1.3}]}]
        times = [line.split(",")[1:3] for line in build_ass(doc).splitlines() if line.startswith("Dialogue")]
        self.assertEqual(times, [["0:00:01.00", "0:00:02.00"]])


class Sound(RenderCase):
    def test_music_ducks_under_speech_and_loops(self):
        doc = self.doc({"op": "add_clip", "media_id": "talk"}, {"op": "add_audio", "media_id": "music", "role": "bgm", "volume_db": -12, "fade_in": 0, "fade_out": 0})
        out, _ = self.render(doc)
        speech, pause = self.level(out, 1, 3.5, 3000), self.level(out, 5, 5.9, 3000)
        self.assertAlmostEqual(pause - speech, doc["master"]["duck_db"], delta=3)
        self.assertGreater(self.level(out, 9, 9.9, 3000), -70)  # the 3s track is still playing

    def test_effects_play_where_placed(self):
        doc = self.doc({"op": "add_clip", "media_id": "talk", "muted": True}, {"op": "add_audio", "media_id": "music", "role": "sfx", "start": 3, "end": 4})
        out, _ = self.render(doc)
        self.assertLess(self.level(out, 1, 2.8), -60)
        self.assertGreater(self.level(out, 3.1, 3.9), -40)
        self.assertLess(self.level(out, 4.2, 6), -60)

    def test_analysis_finds_pause_and_shots(self):
        res = M.analyze(self.dir / "talk.mp4", M.probe(self.dir / "talk.mp4"), silence_db=-35, min_silence=0.5)
        self.assertEqual(len(res["pauses"]), 1)
        self.assertAlmostEqual(res["pauses"][0][0], 4, delta=0.1)
        # Only these two changes differ in brightness; red/green and yellow/white are near-equal flat fields.
        self.assertEqual([round(x) for x in res["shot_changes"]], [4, 6])


class Safety(RenderCase):
    def test_playlist_disguised_as_video_is_refused(self):
        bad = self.dir / "evil.mp4"
        bad.write_text(f"ffconcat version 1.0\nfile '{(self.dir / 'talk.mp4').as_posix()}'\n")
        with self.assertRaises(M.MediaError):
            M.probe(bad)
        bad.write_text("#EXTM3U\n#EXTINF:1,\nhttp://127.0.0.1:1/x.ts\n#EXT-X-ENDLIST\n")
        with self.assertRaises(M.MediaError):
            M.probe(bad)

    def test_rotated_phone_video_reports_display_size(self):
        M.run_ffmpeg(["-display_rotation", "90", "-i", str(self.dir / "talk.mp4"), "-c", "copy", str(self.dir / "phone.mp4")])
        info = M.probe(self.dir / "phone.mp4")
        self.assertEqual((info["width"], info["height"]), (360, 640))


if __name__ == "__main__":
    unittest.main()
