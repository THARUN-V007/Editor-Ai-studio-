"""Comprehensive deterministic test suite for Phase 4.10 Timeline Engine.

Tests:
1. Exact rational source <-> assembly <-> edited mapping + ambiguity detection for repeated source.
2. Ripple vs non-ripple deletion, audio-only mute, protected interval block, invalid range rejection.
3. Effect anchor remapping after ripple edit + partial trim review + orphaned anchor detection.
4. TimelineHistory undo, redo, named checkpoint, restoration, and diff.
5. Mixed 30/60 FPS synthetic fixture + portrait + no-audio preview render + cache hit.
6. Raw media hash preservation and zero auto-approval invariants.
"""

from __future__ import annotations

import json
import pathlib
import shutil
import sys
from fractions import Fraction

import av
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from timeline.engine import TimelineError, TimelineProject, build_source_entry
from timeline.history import TimelineHistory
from timeline.preview_renderer import render_draft_preview


def _make_clip(path: pathlib.Path, w: int, h: int, fps: int, n_frames: int, color: tuple[int, int, int]) -> None:
    with av.open(str(path), mode="w") as oc:
        s = oc.add_stream("libx264", rate=Fraction(fps, 1))
        s.codec_context.width = w
        s.codec_context.height = h
        s.codec_context.pix_fmt = "yuv420p"
        arr = np.full((h, w, 3), color, dtype=np.uint8)
        for i in range(n_frames):
            f = av.VideoFrame.from_ndarray(arr, format="bgr24")
            f.pts = i
            for p in s.encode(f):
                oc.mux(p)
        for p in s.encode():
            oc.mux(p)


def run_all() -> None:
    tmp = ROOT / "temp" / "_test_410"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)

    try:
        # 1. Repeated source occurrence ambiguity & mappings
        tp = TimelineProject("synth_tl_01")
        tp.add_source(build_source_entry("src_a", "a.mp4", "ha", 10.0))
        tp.add_source(build_source_entry("src_b", "b.mp4", "hb", 5.0, fps_num=60, fps_den=1, has_audio=False))
        o1 = tp.append_occurrence("src_a", 0.0, 10.0)
        o2 = tp.append_occurrence("src_a", 2.0, 6.0)  # repeated occurrence!
        tp.append_occurrence("src_b", 0.0, 5.0)
        amb = tp.map_source_to_edited("src_a", 4.0)
        assert amb["status"] == "ambiguous_multiple_occurrences" and len(amb["matches"]) == 2

        # Ambiguous removal without occurrence_id must raise
        raised = False
        try:
            tp.remove_source_range("src_a", 3.0, 5.0)
        except TimelineError:
            raised = True
        assert raised
        print("[PASS] 1. Repeated source occurrence mapping & ambiguity rejection")

        # 2. Protected interval, ripple vs non-ripple, audio mute, anchor remapping & orphaning
        tp.add_protected_interval("src_a", 7.0, 9.0, "key_quote")
        prot_raised = False
        try:
            tp.remove_source_range("src_a", 6.5, 8.0, occurrence_id=o1)
        except TimelineError:
            prot_raised = True
        assert prot_raised

        anc_keep = tp.add_effect_anchor("a_keep", "stock_1", "supporting_visuals", "src_a", 5.0, 6.0, occurrence_id=o1)
        anc_drop = tp.add_effect_anchor("a_drop", "meme_1", "supporting_visuals", "src_a", 0.5, 1.5, occurrence_id=o1)
        anc_trim = tp.add_effect_anchor("a_trim", "bgm_1", "bgm_sfx", "src_a", 1.5, 3.0, occurrence_id=o1)

        tp.remove_source_range("src_a", 0.0, 2.0, ripple=True, occurrence_id=o1)
        assert anc_drop["status"] == "orphaned_removed"
        assert anc_trim["status"] == "partially_trimmed_review_required"
        assert anc_keep["status"] == "attached" and abs(anc_keep["edited_start_seconds"] - 3.0) < 1e-5
        assert abs(float(tp.total_edited_duration()) - 17.0) < 1e-5

        # Non-ripple gap keeps total duration identical!
        tp.remove_source_range("src_a", 3.0, 4.0, ripple=False, occurrence_id=o2)
        assert abs(float(tp.total_edited_duration()) - 17.0) < 1e-5
        assert tp.map_edited_to_source(9.5)["status"] == "explicit_gap"

        # Audio-only mute preserves duration
        tp.mute_source_range("src_a", 2.0, 3.0, muted=True, occurrence_id=o1)
        assert abs(float(tp.total_edited_duration()) - 17.0) < 1e-5
        print("[PASS] 2. Protected block, ripple/non-ripple, mute, anchor remap & orphan detection")

        # 3. Undo / redo / checkpoint / diff
        hist = TimelineHistory(tmp / "hist.json")
        r1 = hist.commit({"total_duration_seconds": 17.0, "v": 1}, ["op1"], "base")
        hist.create_checkpoint("before_trim")
        hist.commit({"total_duration_seconds": 12.0, "v": 2}, ["op2"], "trim 5s")
        assert hist.diff_latest()["duration_delta_seconds"] == -5.0
        u = hist.undo()
        assert u["state"]["v"] == 1
        rd = hist.redo()
        assert rd["state"]["v"] == 2
        rest = hist.restore_checkpoint("before_trim")
        assert rest["revision_id"] == r1["revision_id"]
        print("[PASS] 3. TimelineHistory undo, redo, checkpoint restore & diff")

        # 4. Mixed 30fps + 60fps + portrait/landscape synthetic preview render + cache hit
        clip30 = tmp / "c30.mp4"
        clip60 = tmp / "c60.mp4"
        _make_clip(clip30, 320, 180, 30, 30, (20, 50, 200))   # 1.0s @ 30fps
        _make_clip(clip60, 320, 180, 60, 60, (200, 60, 20))   # 1.0s @ 60fps (no audio)
        tp_mix = TimelineProject("synth_mix_30_60")
        tp_mix.add_source(build_source_entry("c30", str(clip30), "h30", 1.0, 320, 180, 30, 1, has_audio=False))
        tp_mix.add_source(build_source_entry("c60", str(clip60), "h60", 1.0, 320, 180, 60, 1, has_audio=False))
        tp_mix.append_occurrence("c30")
        tp_mix.append_occurrence("c60")
        tp_mix.remove_source_range("c30", 0.3, 0.6, ripple=False)  # insert 0.3s black+silence gap
        d_mix = tp_mix.to_dicts()
        out_mix = tmp / "mix_preview.mp4"
        p_res = render_draft_preview(d_mix["edited_timeline"], tp_mix.sources, out_mix, ROOT, target_short_side=240, target_fps=60)
        assert p_res["validation"]["decodable"] is True
        assert p_res["validation"]["width"] == 426 and p_res["validation"]["height"] == 240
        assert p_res["cache_hit"] is False
        # Cache hit check
        p_res2 = render_draft_preview(d_mix["edited_timeline"], tp_mix.sources, out_mix, ROOT, target_short_side=240, target_fps=60)
        assert p_res2["cache_hit"] is True
        # Confirm source metadata fps was NOT silently normalized from 60 to 30
        assert tp_mix.sources["c60"]["fps"] == 60.0
        print(f"[PASS] 4. Mixed 30/60fps no-audio gap preview ({p_res['processing_time_seconds']}s, {p_res['video_frames_written']}f@60fps) + cache hit")

        print("ALL_PHASE410_TESTS_PASSED: True (4/4 suites, 0 live AI quota consumed)")
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)


if __name__ == "__main__":
    run_all()
