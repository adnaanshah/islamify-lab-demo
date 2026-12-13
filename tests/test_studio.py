from datetime import datetime, timezone
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cloud_runner
from core.db_store import StudioDBStore
from core.script_engine import soften_translation
from core.seo_engine import SEOEngine
from core.video_engine import VideoEngine


def test_ist_slots_rounded_to_30_min() -> None:
    now_utc = datetime.now(timezone.utc)
    for _ in range(20):
        slots = cloud_runner.build_daily_slots_ist(now_utc)
        assert len(slots) == 3, f"Expected 3 slots, got {len(slots)}"
        for s in slots:
            assert s.minute in (0, 30), f"Slot not rounded to 30 min: {s}"
        assert 10 <= slots[0].hour <= 13, f"Slot 1 out of range: {slots[0]}"
        assert 14 <= slots[1].hour <= 17, f"Slot 2 out of range: {slots[1]}"
        assert 18 <= slots[2].hour <= 21, f"Slot 3 out of range: {slots[2]}"
    print("[PASS] IST 30-min rounded slots (10 AM-10 PM)")


def test_safety_filter() -> None:
    assert (
        cloud_runner.is_content_safe("With every hardship comes ease and mercy.")
        is True
    )
    assert (
        cloud_runner.is_content_safe("Spread peace and kindness to your parents.")
        is True
    )
    assert cloud_runner.is_content_safe("A dark ritual of blood and satan.") is False
    assert (
        cloud_runner.is_content_safe("Destroy the enemy with war and slaughter.")
        is False
    )
    print("[PASS] Content safety filter")


def test_peaceful_translation_sanitizer() -> None:
    raw = "Did We not expand for you, [O Muhammad], your breast?"
    cleaned = soften_translation(raw)
    assert "breast" not in cleaned.lower(), f"Failed to replace 'breast': {cleaned}"
    assert "[O Muhammad]" not in cleaned, f"Failed to strip bracket note: {cleaned}"
    assert "heart" in cleaned.lower(), f"Expected 'heart' in output: {cleaned}"
    assert ",," not in cleaned and " ?" not in cleaned, f"Bad punctuation: {cleaned}"
    print(f"[PASS] Peaceful sanitizer -> '{cleaned}'")


def test_db_store_themes() -> None:
    db = StudioDBStore()
    themes = db.get_themes_lru()
    assert isinstance(themes, list), "get_themes_lru must return a list"
    if themes:
        t = themes[0]
        for key in ("theme_key", "core", "edge", "accent", "text", "sub", "style"):
            assert key in t, f"Missing theme key: {key}"
    print(f"[PASS] SQLite theme_palettes ({len(themes)} theme(s) loaded)")


def test_surah_locked_theme_and_broll() -> None:
    eng = VideoEngine()
    pal_a1, _ = eng._pick_theme_for_surah_and_voice(94, "en-US-AndrewNeural")
    pal_a2, _ = eng._pick_theme_for_surah_and_voice(94, "en-US-AndrewNeural")
    pal_b, _ = eng._pick_theme_for_surah_and_voice(95, "en-US-AndrewNeural")
    assert pal_a1["theme_key"] == pal_a2["theme_key"], (
        "Same Surah must lock to same theme"
    )
    assert pal_a1["theme_key"] != pal_b["theme_key"], (
        "Different Surahs must get different themes"
    )

    c_a1 = eng._pick_broll_for_surah(94)
    c_a2 = eng._pick_broll_for_surah(94)
    if c_a1 is not None:
        assert c_a1 == c_a2, "Same Surah must lock to same B-roll clip"
    print(
        f"[PASS] Surah-locked theme & B-roll (94->{pal_a1['theme_key']}, 95->{pal_b['theme_key']})"
    )


def test_sprite_motion_filters() -> None:
    for style_idx in (0, 1, 2):
        m1, m2 = VideoEngine._build_sprite_motion_filters(160, 140, style_idx)
        assert m1.startswith("x='") and "y='" in m1, f"Bad motion filter m1: {m1}"
        assert m2.startswith("x='") and "y='" in m2, f"Bad motion filter m2: {m2}"
    print("[PASS] Dynamic sprite motion filters (3 styles)")


def test_config_reader() -> None:
    cfg = cloud_runner.read_config()
    for key in (
        "UPLOADS_PER_DAY",
        "UPLOAD_MODE",
        "SCHEDULE_AHEAD_DAYS",
        "SERIES_INDEX",
        "SERIES_NEXT_AYAH",
        "VIDEO_MODE",
    ):
        assert key in cfg, f"Missing config key: {key}"
    print("[PASS] studio_config.txt / channel.txt reader")


def test_seo_channel_branding() -> None:
    seo = SEOEngine()
    signed = seo.ensure_signature(
        "Meaning of 1:1 | Surah Al-Fatihah", content_type="short"
    )
    assert "#islamify-lab" in signed.lower() or "#" in signed, (
        f"Missing hashtag signature: {signed}"
    )
    print(f"[PASS] SEO channel branding -> '{signed}'")


def test_gemini_json_sync() -> None:
    db = StudioDBStore()
    count = cloud_runner.sync_gemini_json_ideas_to_db(db)
    assert isinstance(count, int) and count >= 0
    print(f"[PASS] Gemini JSON -> SQLite sync ({count} idea(s) in DB)")


if __name__ == "__main__":
    test_ist_slots_rounded_to_30_min()
    test_safety_filter()
    test_peaceful_translation_sanitizer()
    test_db_store_themes()
    test_surah_locked_theme_and_broll()
    test_sprite_motion_filters()
    test_config_reader()
    test_seo_channel_branding()
    test_gemini_json_sync()
    print("\nALL ISLAMIFYLAB V2 TESTS PASSED.")
