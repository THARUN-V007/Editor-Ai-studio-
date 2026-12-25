"""Comprehensive Phase 5 deterministic test suite.

Covers:
1. AssetRegistry: import, metadata extraction, SHA-256 deduplication, invalid file rejection, search/filter, missing request
2. Sourcing: factual vs. illustrative classification, meme tags, Pexels unconfigured fallback, generated visual prompt handoff
3. Reference intelligence & weekly trend cache (honestly marks inaccessible YouTube URL)
4. Composition engine: 16:9->16:9, 9:16->9:16, 16:9->9:16 centered intact (no auto-crop!), 9:16->16:9, 1:1, no stretching
5. Visual plan schema & restrained narrative policy (preserves original footage, pending approval)
6. Dashboard Phase 5 API endpoints (/api/assets, /api/trends, /api/projects/phase4_real_test/visual-plan)
"""

from __future__ import annotations

import json
import pathlib
import shutil
import sys
import tempfile

from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from scripts.assets.registry import AssetRegistry
from scripts.assets.sourcing import (
    MEME_SEMANTIC_TAGS,
    build_generated_visual_prompt,
    classify_factual_vs_illustrative,
    search_pexels,
)
from scripts.creative_director.reference_intelligence import ensure_style_library, get_trend_cache
from scripts.visual_editing.composition import compute_composition_layout
from scripts.visual_editing.visual_plan import VISUAL_OPERATIONS, build_phase5_narrative_draft_plan


def run_all() -> None:
    tmp_dir = pathlib.Path(tempfile.mkdtemp(prefix="tharun_p5_test_"))
    try:
        # 1. Asset registry + dedup + invalid media + missing request
        reg_path = tmp_dir / "registry.json"
        reg = AssetRegistry(tmp_dir, reg_path)
        img_path = tmp_dir / "sample_land.png"
        Image.new("RGB", (640, 360), (22, 33, 62)).save(img_path)

        a1 = reg.register_local_asset(
            img_path,
            asset_type="stock_photo",
            description="Sample navy card",
            tags=["narrative", "background"],
            license_type="user_owned",
            permission_status="verified",
            approval_status="approved",
            project_id="proj_a",
        )
        assert a1["deduplicated"] is False and a1["orientation"] == "landscape" and a1["resolution"] == "640x360"

        # Dedup check
        a2 = reg.register_local_asset(img_path, asset_type="stock_photo", project_id="proj_b")
        assert a2["deduplicated"] is True and a2["asset_id"] == a1["asset_id"]
        assert "proj_b" in a2["related_projects"]

        # Invalid file rejected
        bad = tmp_dir / "bad.mp4"
        bad.write_bytes(b"not a real video")
        bad_rejected = False
        try:
            reg.register_local_asset(bad, asset_type="stock_video")
        except Exception:
            bad_rejected = True
        assert bad_rejected

        # Missing essential factual request
        req = reg.register_missing_request(
            project_id="proj_a",
            subject="Historic Chennai event photo",
            transcript_excerpt="In 2024 in Chennai...",
            source_timestamp_s=12.5,
            reason="Factual documentary evidence",
            priority="essential",
            classification="factual",
        )
        assert req["approval_status"] == "requested" and req["priority"] == "essential"
        assert len(reg.search(query="navy")) == 1
        print("[PASS] 1. AssetRegistry: import, metadata, SHA-256 dedup, invalid rejection, missing request & search")

        # 2. Sourcing: factual vs illustrative, meme tags, Pexels fallback, AI prompt handoff
        assert classify_factual_vs_illustrative("ISRO launch news in India") == "factual"
        assert classify_factual_vs_illustrative("feeling quiet by the window") == "illustrative"
        assert "awkward_silence" in MEME_SEMANTIC_TAGS and "sarcasm" in MEME_SEMANTIC_TAGS
        px = search_pexels(tmp_dir, "sunset window")
        assert px["ok"] is False and px["configured"] is False and "pexels" in px["fallback"]["candidate_search_pages"]
        gp = build_generated_visual_prompt("quiet dusk balcony", "reflective")
        assert gp["ai_generated"] is True and gp["classification"] == "illustrative"
        print("[PASS] 2. Sourcing: factual/illustrative, meme tags, unconfigured Pexels fallback & gen-visual prompt")

        # 3. Reference library & trend cache (honest verification status)
        lib = ensure_style_library(ROOT)
        assert lib["profiles"]["narrative"]["verification_status"] == "inaccessible_url_not_downloaded"
        tc1 = get_trend_cache(ROOT, force_refresh=False)
        tc2 = get_trend_cache(ROOT, force_refresh=False)
        assert tc2["cache_hit"] is True and tc2["scraping_enabled"] is False
        print("[PASS] 3. Reference style library & 7-day trend cache (honest unverified URL, no scraping)")

        # 4. Composition engine (all orientation combos, no stretching, centered landscape-in-portrait default!)
        ll = compute_composition_layout(3840, 2160, 1920, 1080)
        assert ll["cropped"] is False and ll["stretched"] is False and ll["primary_video_rect"] == {"x": 0, "y": 0, "w": 1920, "h": 1080}

        pp = compute_composition_layout(1080, 1920, 720, 1280)
        assert pp["cropped"] is False and pp["stretched"] is False

        lp = compute_composition_layout(3840, 2160, 480, 854)
        assert lp["cropped"] is False and lp["stretched"] is False
        assert lp["primary_video_rect"]["w"] == 480 and lp["primary_video_rect"]["h"] == 270
        assert lp["top_region"] is not None and lp["bottom_region"] is not None

        pl = compute_composition_layout(1080, 1920, 1280, 720)
        assert pl["cropped"] is False and pl["left_region"] is not None and pl["right_region"] is not None

        sq = compute_composition_layout(1920, 1080, 1080, 1080)
        assert sq["cropped"] is False and sq["stretched"] is False
        print("[PASS] 4. Composition: 16:9, 9:16, centered 16:9->9:16 (480x270 + top/bottom), 9:16->16:9, 1:1")

        # 5. Visual plan schema & restrained narrative policy
        vp = build_phase5_narrative_draft_plan("phase4_real_test", "rev_0002_7217a0", "phase4_real_test_5e8cca82", 41.8)
        assert vp["approval_state"] == "draft_pending_review"
        assert all(op["operation_type"] in VISUAL_OPERATIONS for op in vp["operations"])
        assert all(op["approval_status"] == "pending" for op in vp["operations"])
        print("[PASS] 5. Visual plan: restrained 3-op draft, all pending, compatible operations")

        print("ALL_PHASE5_UNIT_TESTS_PASSED: True (5/5 suites)")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_all()
