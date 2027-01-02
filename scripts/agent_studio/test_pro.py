"""Finishing tools: trims, locks, sound, grading, animation. Run: python scripts/agent_studio/test_pro.py"""

from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_studio import document as D
from agent_studio import media as M
from agent_studio.render import Renderer, profile
from agent_studio.test_render import RenderCase


def doc3():
    doc = D.new_document()
    doc["media"]["v"] = {"path": "v.mp4", "kind": "video", "width": 1920, "height": 1080, "duration": 60, "has_audio": True, "sha256": "v"}
    return D.apply_operations(doc, [{"op": "add_clip", "media_id": "v", "in": a, "out": a + 5} for a in (10, 20, 30)])[0]


def edit(doc, *ops, **kw):
    return D.apply_operations(doc, list(ops), **kw)[0]


def spans(doc):
    return [(c["in"], c["out"]) for c in doc["clips"]]


class Trims(unittest.TestCase):
    def test_roll_slip_slide(self):
        doc = doc3()
        ids = [c["id"] for c in doc["clips"]]
        self.assertEqual(spans(edit(doc, {"op": "roll_edit", "clip_id": ids[1], "delta": 1})), [(10, 16), (21, 25), (30, 35)])
        self.assertEqual(spans(edit(doc, {"op": "slip_clip", "clip_id": ids[1], "delta": -2})), [(10, 15), (18, 23), (30, 35)])
        slid = edit(doc, {"op": "slide_clip", "clip_id": ids[1], "delta": 1.5})
        self.assertEqual(spans(slid), [(10, 16.5), (20, 25), (31.5, 35)])
        self.assertEqual(D.duration(slid), 15)
        for op in ({"op": "roll_edit", "clip_id": ids[0], "delta": 1}, {"op": "slip_clip", "clip_id": ids[2], "delta": 40}, {"op": "slide_clip", "clip_id": ids[1], "delta": 6},
                   {"op": "roll_edit", "clip_id": ids[1], "delta": -5}):
            with self.assertRaises(D.EditError, msg=op):
                edit(doc, op)

    def test_roll_and_slide_never_move_what_comes_later(self):
        rng = random.Random(4)
        for _ in range(300):
            doc = D.new_document(fps=rng.choice([24, 29.97, 30, 60]))
            doc["media"] = doc3()["media"]
            doc = edit(doc, *[{"op": "add_clip", "media_id": "v", "in": a + rng.random(), "out": a + 5 + rng.random(), "speed": rng.choice([0.7, 1, 1.5, 2])} for a in (10, 20, 30, 40)])
            k, starts = rng.choice([1, 2]), lambda d: [r["start"] for r in D.layout(d)]
            for op, moved in (("roll_edit", {k}), ("slide_clip", {k, k + 1})):
                out = edit(doc, {"op": op, "clip_id": doc["clips"][k]["id"], "delta": rng.uniform(-0.9, 0.9)})
                self.assertEqual([a for i, a in enumerate(starts(doc)) if i not in moved], [a for i, a in enumerate(starts(out)) if i not in moved])
                self.assertEqual(D.duration(doc), D.duration(out))

    def test_trims_respect_protected_footage(self):
        doc = edit(doc3(), {"op": "protect_range", "media_id": "v", "start": 20, "end": 21})
        with self.assertRaisesRegex(D.EditError, "protected"):
            edit(doc, {"op": "roll_edit", "clip_id": doc["clips"][1]["id"], "delta": 0.5})
        with self.assertRaisesRegex(D.EditError, "protected"):
            edit(doc, {"op": "slip_clip", "clip_id": doc["clips"][1]["id"], "delta": 3})

    def test_speed_ramp_covers_the_footage_once(self):
        doc = doc3()
        out = edit(doc, {"op": "speed_ramp", "clip_id": doc["clips"][1]["id"], "points": [{"t": 21, "speed": 1}, {"t": 23, "speed": 4}]})
        got = spans(out)[1:-1]
        self.assertEqual((got[0][0], got[-1][1]), (20, 25))
        self.assertTrue(all(a[1] == b[0] for a, b in zip(got, got[1:])))
        speeds = [c["speed"] for c in out["clips"][1:-1]]
        self.assertEqual(speeds, sorted(speeds))
        self.assertEqual((speeds[0], speeds[-1]), (1, 4))

    def test_split_keeps_outer_j_and_l_cut(self):
        doc = doc3()
        doc = edit(doc, {"op": "split_edit", "clip_id": doc["clips"][1]["id"], "lead": 0.5, "lag": 0.4}, {"op": "split_clip", "at": 7})
        self.assertEqual([(c.get("audio_lead"), c.get("audio_lag")) for c in doc["clips"][1:3]], [(0.5, 0), (0, 0.4)])
        with self.assertRaisesRegex(D.EditError, "nothing to lead"):
            edit(doc, {"op": "split_edit", "clip_id": doc["clips"][0]["id"], "lead": 0.5})


class Promises(unittest.TestCase):
    def test_locked_moment_cannot_move_or_change(self):
        doc = edit(doc3(), {"op": "add_text", "text": "Drop", "start": 11, "end": 13}, {"op": "lock", "start": 10, "end": 15, "reason": "music drop"})
        first, second, third = (c["id"] for c in doc["clips"])
        with self.assertRaisesRegex(D.EditError, r"music drop.*-1\.00s"):
            edit(doc, {"op": "remove_range", "start": 1, "end": 2})
        for op in ({"op": "set_color", "clip_id": third, "preset": "warm"}, {"op": "update_item", "item_id": doc["texts"][0]["id"], "text": "X"}):
            with self.assertRaisesRegex(D.EditError, "locked"):
                edit(doc, op)
        # Tightening the intro is fine when the time is made up before the locked part.
        ok = edit(doc, {"op": "remove_range", "start": 1, "end": 2}, {"op": "trim_clip", "clip_id": second, "out": 26})
        self.assertEqual(D.duration(ok), 15)
        edit(doc, {"op": "set_color", "clip_id": first, "preset": "warm"}, {"op": "split_clip", "at": 12})  # a bare split changes nothing you can see
        edit(doc, {"op": "unlock", "lock_id": doc["locks"][0]["id"]}, {"op": "remove_range", "start": 1, "end": 2})

    def test_locked_track_and_human_locks(self):
        doc = edit(doc3(), {"op": "add_text", "text": "Hi", "start": 1, "end": 3}, {"op": "lock", "tracks": ["texts"]}, admin=True)
        edit(doc, {"op": "set_clip", "clip_id": "all", "volume_db": -3})
        with self.assertRaisesRegex(D.EditError, "texts"):
            edit(doc, {"op": "delete_item", "item_id": doc["texts"][0]["id"]})
        with self.assertRaisesRegex(D.EditError, "human"):
            edit(doc, {"op": "unlock", "lock_id": doc["locks"][0]["id"]})

    def test_markers_follow_footage_but_music_marks_stay(self):
        doc = edit(doc3(), {"op": "add_marker", "t": 12, "kind": "payoff"}, {"op": "add_marker", "t": 12, "kind": "music"}, {"op": "remove_range", "start": 1, "end": 3})
        self.assertEqual([m["start"] for m in doc["markers"]], [10, 12])

    def test_bad_finishing_input_is_refused(self):
        doc = edit(doc3(), {"op": "add_text", "text": "Hi", "start": 1, "end": 3})
        c, t = doc["clips"][0]["id"], doc["texts"][0]["id"]
        for op in ({"op": "set_grade", "target_id": c, "lift": [2, 0, 0]}, {"op": "set_grade", "target_id": c, "curves": {"master": [[0, 0], [0, 1]]}},
                   {"op": "set_grade", "target_id": c, "curves": {"alpha": [[0, 0], [1, 1]]}}, {"op": "set_grade", "target_id": c, "isolate": [{"range": "x"}]},
                   {"op": "set_audio", "target_id": "bus:x"}, {"op": "set_audio", "target_id": c, "eq": [{"freq": "a", "gain": 1}]}, {"op": "set_audio", "target_id": c, "muted": True},
                   {"op": "set_volume_keyframes", "target_id": t, "keyframes": []}, {"op": "set_volume_keyframes", "target_id": c, "keyframes": [{"t": 1}]},
                   {"op": "set_keyframes", "item_id": t, "keyframes": [{"t": 0, "scale": "9;x"}]}, {"op": "set_overlay_look", "item_id": t, "blend": "screen"},
                   {"op": "lock"}, {"op": "lock", "start": 3}, {"op": "set_media_info", "media_id": "v", "tags": [1]}):
            with self.assertRaises(D.EditError, msg=op):
                edit(doc, op)


class Picture(RenderCase):
    def test_wheels_curves_and_isolation(self):
        doc = self.doc({"op": "add_solid", "color": "#808080", "duration": 1}, {"op": "add_solid", "color": "#808080", "duration": 1}, {"op": "add_clip", "media_id": "talk", "in": 0, "out": 4}, w=320, h=180)
        a, b, c = (x["id"] for x in doc["clips"])
        doc = self.edit(doc, {"op": "set_grade", "target_id": a, "gamma": [0.5, 0, -0.5]}, {"op": "set_grade", "target_id": b, "curves": {"master": [[0, 0], [0.5, 0.75], [1, 1]]}},
                        {"op": "set_grade", "target_id": c, "isolate": [{"range": "reds", "saturation": -1}]})
        out, _ = self.render(doc)
        red, _, blue = self.pixel(out, 0.5)
        self.assertGreater(red - blue, 40)
        self.assertGreater(min(self.pixel(out, 1.5)), 170)
        r, g, b_ = self.pixel(out, 3)  # red footage loses its colour, green keeps it
        self.assertLess(r - g, 90)
        self.assertColor(self.pixel(out, 5), "green")

    def test_animated_masked_overlay(self):
        doc = self.doc({"op": "add_solid", "color": "#000000", "duration": 4}, {"op": "add_overlay", "media_id": "logo", "start": 0, "duration": 4, "width": 0.2})
        ov = doc["overlays"][0]["id"]
        doc = self.edit(doc, {"op": "set_overlay_look", "item_id": ov, "mask": "ellipse"},
                        {"op": "set_keyframes", "item_id": ov, "keyframes": [{"t": 0, "x": 0.2, "y": 0.5, "ease": "linear"}, {"t": 2, "x": 0.8, "scale": 2, "ease": "hold"}, {"t": 3, "opacity": 0.3}]})
        out, _ = self.render(doc)
        self.assertColor(self.pixel(out, 0.05, 0.2), (255, 0, 255))
        self.assertColor(self.pixel(out, 0.05, 0.11, 0.34), (0, 0, 0))  # the corner is masked away
        self.assertColor(self.pixel(out, 1, 0.5), (255, 0, 255))
        self.assertColor(self.pixel(out, 1, 0.2), (0, 0, 0))
        self.assertColor(self.pixel(out, 2.5, 0.95), (255, 0, 255))  # twice as wide now
        self.assertLess(self.pixel(out, 3.5, 0.8)[0], 130)

    def test_blend_modes_and_overlay_grade(self):
        doc = self.doc({"op": "add_solid", "color": "#808000", "duration": 2}, {"op": "add_overlay", "media_id": "logo", "start": 0.5, "duration": 1, "width": 0.3})
        doc = self.edit(doc, {"op": "set_overlay_look", "item_id": doc["overlays"][0]["id"], "blend": "multiply"})
        out, _ = self.render(doc)
        self.assertColor(self.pixel(out, 1), (128, 0, 0))
        self.assertColor(self.pixel(out, 1, 0.05), (128, 128, 0))
        self.assertColor(self.pixel(out, 1.8), (128, 128, 0))

    def test_animated_title(self):
        doc = self.doc({"op": "add_solid", "color": "#000000", "duration": 3}, {"op": "add_text", "text": "████", "start": 0, "end": 3, "font": "Arial", "size": 0.3})
        doc = self.edit(doc, {"op": "set_keyframes", "item_id": doc["texts"][0]["id"], "keyframes": [{"t": 0, "x": 0.2, "y": 0.5, "scale": 0.5, "ease": "linear"}, {"t": 2, "x": 0.8}]})
        out, _ = self.render(doc)
        self.assertGreater(min(self.pixel(out, 0.05, 0.2)), 200)
        self.assertLess(max(self.pixel(out, 0.05, 0.8)), 40)
        self.assertGreater(min(self.pixel(out, 2.5, 0.8)), 200)

    def test_master_codecs(self):
        doc = self.doc({"op": "add_clip", "media_id": "talk", "out": 1}, w=1280, h=720)
        for codec in ("prores", "dnxhr"):
            r = Renderer(doc, resolve=lambda m: self.dir / doc["media"][m]["path"], cache_dir=self.dir / "cache", prof=profile(doc, "export", codec=codec))
            r.render(self.dir / f"{codec}.mov")
            self.assertEqual(M.probe(self.dir / f"{codec}.mov")["codec"], {"prores": "prores", "dnxhr": "dnxhd"}[codec])


class Hearing(RenderCase):
    def test_volume_keyframes_pan_and_eq(self):
        doc = self.doc({"op": "add_clip", "media_id": "talk", "in": 0, "out": 4}, {"op": "set_master", "target_lufs": -20}, w=320, h=180)
        c = doc["clips"][0]["id"]
        out, _ = self.render(self.edit(doc, {"op": "set_volume_keyframes", "target_id": c, "keyframes": [{"t": 1, "db": 0}, {"t": 2, "db": -30}]}))
        self.assertGreater(self.level(out, 0.1, 0.9) - self.level(out, 2.5, 3.9), 20)
        out, _ = self.render(self.edit(doc, {"op": "set_audio", "target_id": c, "pan": -1, "eq": [{"freq": 1000, "gain": -6}], "compress": 0.5, "highpass": 60}))
        log = M.run_ffmpeg(["-i", str(out), "-vn", "-af", "astats=metadata=0", "-f", "null", "-"])
        import re
        left, right = [float(x) if x != "-inf" else -99 for x in re.findall(r"RMS level dB: (-?[\d.]+|-inf)", log)[:2]]
        self.assertGreater(left - right, 30)

    def test_j_cut_brings_the_next_sound_forward(self):
        doc = self.doc({"op": "add_clip", "media_id": "talk", "in": 4.2, "out": 5.8}, {"op": "add_clip", "media_id": "talk", "in": 1, "out": 3}, {"op": "set_master", "target_lufs": -20}, w=320, h=180)
        out, _ = self.render(self.edit(doc, {"op": "split_edit", "clip_id": doc["clips"][1]["id"], "lead": 0.8}))
        self.assertLess(self.level(out, 0.1, 0.7), -50)  # the first clip is a pause
        self.assertGreater(self.level(out, 0.9, 1.5), -35)  # ...until the next voice arrives early
        self.assertColor(self.pixel(out, 1.2), "blue")

    def test_stems_add_up_and_buses_mute(self):
        doc = self.doc({"op": "add_clip", "media_id": "talk", "in": 0, "out": 4}, {"op": "add_audio", "media_id": "music", "role": "bgm", "fade_in": 0, "fade_out": 0},
                       {"op": "add_audio", "media_id": "music", "role": "sfx", "start": 1, "end": 2}, w=320, h=180)
        r = Renderer(doc, resolve=lambda m: self.dir / doc["media"][m]["path"], cache_dir=self.dir / "cache", prof=profile(doc, "preview"))
        speech, music, effects = r.stems(self.dir / "stems")
        self.assertEqual({M.probe(p)["duration"] for p in (speech, music, effects)}, {4.0})
        self.assertLess(self.level(effects, 2.5, 3.5), -80)
        self.assertGreater(self.level(effects, 1.2, 1.8), -50)
        out, _ = self.render(self.edit(doc, {"op": "set_audio", "target_id": "bus:speech", "muted": True}, {"op": "set_audio", "target_id": "bus:music", "muted": True}))
        self.assertLess(self.level(out, 2.5, 3.5), -60)


if __name__ == "__main__":
    unittest.main(verbosity=1)
