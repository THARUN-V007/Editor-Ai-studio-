"""Edit engine tests (no media needed). Run: python scripts/agent_studio/test_document.py"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_studio import document as D


def project(clips: int = 1) -> dict:
    doc = D.new_document(1280, 720, 30)
    doc["media"] = {
        "v": {"kind": "video", "path": "raw/v.mp4", "sha256": "a", "duration": 60.0, "width": 1920, "height": 1080, "has_audio": True},
        "m": {"kind": "audio", "path": "raw/m.mp3", "sha256": "b", "duration": 20.0, "has_audio": True},
        "i": {"kind": "image", "path": "raw/i.png", "sha256": "c", "duration": 0.0, "width": 800, "height": 600, "has_audio": False}}
    return edit(doc, *[{"op": "add_clip", "media_id": "v", "in": k * 10, "out": k * 10 + 10} for k in range(clips)])


def edit(doc: dict, *ops: dict, **kw) -> dict:
    return D.apply_operations(doc, list(ops), **kw)[0]


class Cutting(unittest.TestCase):
    def test_split_and_range_cut(self):
        doc = edit(project(), {"op": "remove_range", "start": 2, "end": 5})
        self.assertEqual([(c["in"], c["out"]) for c in doc["clips"]], [(0, 2), (5, 10)])
        self.assertEqual(D.duration(doc), 7)
        gap = edit(project(), {"op": "remove_range", "start": 2, "end": 5, "ripple": False})
        self.assertEqual(D.duration(gap), 10)

    def test_range_cut_across_clips(self):
        doc = edit(project(3), {"op": "remove_range", "start": 8, "end": 22})
        self.assertEqual([(c["in"], c["out"]) for c in doc["clips"]], [(0, 8), (22, 30)])

    def test_source_ranges(self):
        doc = edit(project(), {"op": "remove_source_ranges", "media_id": "v", "ranges": [[7, 8], [1, 2], [9.5, 30]]})
        self.assertEqual([(c["in"], c["out"]) for c in doc["clips"]], [(0, 1), (2, 7), (8, 9.5)])

    def test_source_cut_respects_speed_and_reverse(self):
        doc = edit(project(), {"op": "set_clip", "clip_id": "all", "speed": 2, "reverse": True}, {"op": "remove_range", "start": 0, "end": 1})
        self.assertEqual([(c["in"], c["out"]) for c in doc["clips"]], [(0, 8)])

    def test_transition_overlap(self):
        doc = project(2)
        doc = edit(doc, {"op": "set_transition", "clip_id": doc["clips"][1]["id"], "duration": 1})
        self.assertEqual(D.duration(doc), 19)
        with self.assertRaisesRegex(D.EditError, "inside the transition"):
            edit(doc, {"op": "split_clip", "at": 9.5})

    def test_ntsc_timing_does_not_drift(self):
        doc = edit(project(), {"op": "set_output", "fps": 29.97}, *[{"op": "split_clip", "at": t / 2} for t in range(1, 20)])
        self.assertEqual(sum(r["frames"] for r in D.layout(doc)), D.layout(project())[0]["frames"])

    def test_protected_footage(self):
        doc = edit(project(), {"op": "protect_range", "media_id": "v", "start": 3, "end": 4})
        cid = doc["clips"][0]["id"]
        for op in ({"op": "remove_range", "start": 2, "end": 5}, {"op": "remove_source_ranges", "media_id": "v", "ranges": [[3.5, 6]]},
                   {"op": "trim_clip", "clip_id": cid, "in": 3.5}, {"op": "delete_clip", "clip_id": cid}):
            with self.subTest(op["op"]), self.assertRaisesRegex(D.EditError, "protected"):
                edit(doc, op)
        unlock = {"op": "unprotect_range", "protection_id": doc["protected"][0]["id"]}
        with self.assertRaisesRegex(D.EditError, "admin"):
            edit(doc, unlock)
        self.assertEqual(edit(doc, unlock, admin=True)["protected"], [])


class AttachedItems(unittest.TestCase):
    def test_items_follow_footage(self):
        doc = edit(project(), {"op": "add_text", "text": "Hi", "start": 6, "end": 8}, {"op": "add_audio", "media_id": "m", "role": "bgm"},
                   {"op": "add_audio", "media_id": "m", "role": "sfx", "start": 7}, {"op": "remove_range", "start": 1, "end": 3})
        self.assertEqual((doc["texts"][0]["start"], doc["texts"][0]["end"]), (4, 6))
        self.assertEqual([a["start"] for a in doc["audio"]], [0, 5])

    def test_items_on_cut_footage_are_removed_with_warning(self):
        doc = edit(project(), {"op": "add_text", "text": "Hi", "start": 2, "end": 3})
        new, _, warnings = D.apply_operations(doc, [{"op": "remove_range", "start": 1, "end": 4}])
        self.assertEqual(new["texts"], [])
        self.assertEqual(len(warnings), 1)

    def test_partly_cut_item_is_shortened(self):
        doc = edit(project(), {"op": "add_text", "text": "Hi", "start": 2, "end": 6}, {"op": "remove_range", "start": 4, "end": 8})
        self.assertEqual((doc["texts"][0]["start"], doc["texts"][0]["end"]), (2, 4))

    def test_items_move_with_reordered_clip(self):
        doc = edit(project(2), {"op": "add_overlay", "media_id": "i", "start": 12, "duration": 2})
        doc = edit(doc, {"op": "move_clip", "clip_id": doc["clips"][1]["id"], "index": 0})
        self.assertEqual(doc["overlays"][0]["start"], 2)

    def test_zoom_stays_on_the_same_footage_after_split(self):
        doc = edit(project(), {"op": "punch_in", "start": 6, "end": 8}, {"op": "split_clip", "at": 5})
        self.assertEqual([k["t"] for k in doc["clips"][1]["zoom"]], [-5, 1, 3])


class Captions(unittest.TestCase):
    SEGS = [{"start": 1, "end": 3, "text": "one two three four"}, {"start": 6, "end": 8, "text": "five six"}]

    def test_captions_match_the_cut(self):
        doc = edit(project(), {"op": "remove_range", "start": 3, "end": 6}, {"op": "generate_captions", "words_per_card": 2}, transcript=lambda m: self.SEGS)
        self.assertEqual([c["text"] for c in doc["captions"]], ["one two", "three four", "five six"])
        self.assertAlmostEqual(doc["captions"][2]["start"], 3, places=3)

    def test_cut_words_are_dropped(self):
        doc = edit(project(), {"op": "remove_range", "start": 5, "end": 9}, {"op": "generate_captions"}, transcript=lambda m: self.SEGS)
        self.assertEqual([c["text"] for c in doc["captions"]], ["one two three four"])

    def test_last_word_is_not_left_alone(self):
        segs = [{"start": 1, "end": 4, "text": "one two three four five six seven."}]
        doc = edit(project(), {"op": "generate_captions", "words_per_card": 3}, transcript=lambda m: segs)
        self.assertEqual([c["text"] for c in doc["captions"]], ["one two three", "four five six seven."])

    def test_needs_a_transcript(self):
        with self.assertRaisesRegex(D.EditError, "no transcript"):
            edit(project(), {"op": "generate_captions"})

    def test_cards_break_at_commas(self):
        segs = [{"start": 1, "end": 5, "text": "the AI can look at footage, cut it, and check its own work."}]
        doc = edit(project(), {"op": "generate_captions"}, transcript=lambda m: segs)
        self.assertEqual([c["text"] for c in doc["captions"]], ["the AI can look", "at footage,", "cut it,", "and check its own work."])

    def test_sentence_stays_together_across_a_cut(self):
        words = [{"text": t, "start": a, "end": a + 0.3} for t, a in (("Now", 1), ("um", 1.5), ("we", 2), ("can", 2.4), ("go.", 2.8), ("Next", 3.2), ("one", 3.5))]
        doc = edit(project(), {"op": "remove_range", "start": 1.4, "end": 1.9}, {"op": "generate_captions"}, transcript=lambda m: [{"start": 1, "end": 4, "text": "", "words": words}])
        self.assertEqual([c["text"] for c in doc["captions"]], ["Now we can go.", "Next one"])


class Validation(unittest.TestCase):
    def test_failed_batch_changes_nothing(self):
        doc = project()
        before = D.copy.deepcopy(doc)
        with self.assertRaisesRegex(D.EditError, "Operation 1"):
            edit(doc, {"op": "split_clip", "at": 5}, {"op": "delete_clip", "clip_id": "nope"})
        self.assertEqual(doc, before)

    def test_bad_input_is_rejected(self):
        for op in ({"op": "explode"}, {"op": "split_clip"}, {"op": "split_clip", "at": "5"}, {"op": "split_clip", "at": float("nan")},
                   {"op": "split_clip", "at": 5, "x": 1}, {"op": "add_clip", "media_id": "v", "in": 50, "out": 99}, {"op": "add_clip", "media_id": "i"},
                   {"op": "add_solid", "color": "red;[x]", "duration": 1}, {"op": "set_output", "width": 721}, "nope",
                   {"op": "add_text", "text": "x", "start": 0, "end": 1, "font": "A,B\n"}, {"op": "add_text", "text": "x", "start": 0, "end": 1, "animation": "spin"}):
            with self.subTest(op=op), self.assertRaises(D.EditError):
                edit(project(), op)

    def test_every_operation_has_handler_and_schema(self):
        self.assertEqual({s["title"] for s in D.ops_json_schema()}, set(D.OPS))
        self.assertEqual(set(D._HANDLERS), set(D.OPS))


if __name__ == "__main__":
    unittest.main()
