from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILE = BASE_DIR / "studio_config.txt"
CHANNEL_FILE = BASE_DIR / "channel.txt"

_BRAND_CACHE: Tuple[Tuple[float, float], Dict[str, str]] = ((0.0, 0.0), {})


def _load_channel_branding() -> Dict[str, str]:
    """Read dynamic channel branding with mtime caching (channel.txt overrides studio_config.txt)."""
    global _BRAND_CACHE
    c_mt = CONFIG_FILE.stat().st_mtime if CONFIG_FILE.exists() else 0.0
    ch_mt = CHANNEL_FILE.stat().st_mtime if CHANNEL_FILE.exists() else 0.0
    sig = (c_mt, ch_mt)
    if _BRAND_CACHE[1] and _BRAND_CACHE[0] == sig:
        return dict(_BRAND_CACHE[1])

    branding = {
        "name": "Islamify",
        "handle": "@islamify-ai",
        "hashtag": "#islamify-ai",
    }
    for path in (CONFIG_FILE, CHANNEL_FILE):
        if not path.exists():
            continue
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if not s or s.startswith("#") or s.startswith("[") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k, v = k.strip().upper(), v.strip()
                if k == "CHANNEL_NAME" and v:
                    branding["name"] = v
                elif k == "CHANNEL_HANDLE" and v:
                    branding["handle"] = v if v.startswith("@") else f"@{v}"
                elif k == "CHANNEL_HASHTAG" and v:
                    branding["hashtag"] = v if v.startswith("#") else f"#{v}"
        except Exception:
            pass
    _BRAND_CACHE = (sig, dict(branding))
    return branding


class SEOEngine:
    """VidIQ-style SEO scorer (0-100) and metadata builder with cached channel branding + X AI injection."""

    SIGNATURE_TAG = "#islamify-ai"

    HIGH_CTR_KEYWORDS = (
        "quran",
        "allah",
        "surah",
        "ayah",
        "reminder",
        "peace",
        "islam",
        "sunnah",
        "dua",
        "mercy",
        "heart",
        "daily",
        "recitation",
        "translation",
        "meaning",
        "wisdom",
        "reflection",
    )

    POWER_WORDS = (
        "powerful",
        "emotional",
        "authentic",
        "essential",
        "calm",
        "healing",
        "listen",
        "remember",
        "truth",
        "guidance",
        "light",
    )

    def __init__(
        self,
        channel_name: Optional[str] = None,
        channel_handle: Optional[str] = None,
        channel_hashtag: Optional[str] = None,
    ) -> None:
        cfg = _load_channel_branding()
        self.channel_name = (channel_name or cfg["name"]).strip()
        self.channel_handle = (channel_handle or cfg["handle"]).strip()
        self.channel_hashtag = (channel_hashtag or cfg["hashtag"]).strip()
        self.SIGNATURE_TAG = self.channel_hashtag

    @classmethod
    def ensure_signature(
        cls,
        title: str,
        content_type: str = "short",
        signature_tag: Optional[str] = None,
    ) -> str:
        sig = (signature_tag or _load_channel_branding()["hashtag"]).strip()
        cleaned = " ".join(title.strip().split()) or "Daily Quran Reminder"
        if sig.lower() in cleaned.lower():
            return cleaned[:100].rstrip()
        suffix = (
            f" #Shorts {sig}"
            if (content_type == "short" and "#shorts" not in cleaned.lower())
            else f" {sig}"
        )
        max_base = 100 - len(suffix)
        if len(cleaned) > max_base:
            cleaned = cleaned[: max_base - 3].rstrip() + "..."
        return f"{cleaned}{suffix}"

    @staticmethod
    def _derive_topic_hook(english: str) -> str:
        text = (english or "").lower()
        if any(k in text for k in ("peace", "heart", "calm", "tranquil", "comfort")):
            return "Your Heart Needs This Peace"
        if any(k in text for k in ("mercy", "forgiv", "compassion", "grace")):
            return "Allah's Mercy Never Fails"
        if any(k in text for k in ("patience", "hardship", "ease", "trial", "burden")):
            return "With Hardship Comes Ease"
        if any(k in text for k in ("guide", "path", "light", "truth")):
            return "Allah Guides Whom He Wills"
        if any(k in text for k in ("praise", "lord", "grateful", "thank")):
            return "Why We Praise Allah First"
        return "This Ayah Changes Everything"

    @classmethod
    def _apply_rl_pattern(
        cls,
        pattern: str,
        avoid_pattern: str,
        surah: int,
        ayah: int,
        surah_name: str,
        english: str,
        content_type: str,
    ) -> Tuple[str, str]:
        ref = f"{surah}:{ayah}"
        topic = cls._derive_topic_hook(english)
        chosen = (pattern or "").strip()
        if chosen and avoid_pattern and chosen.lower() == avoid_pattern.strip().lower():
            chosen = ""
        if chosen and any(tok in chosen for tok in ("{ref}", "{name}", "{topic}")):
            title = (
                chosen.replace("{ref}", ref)
                .replace("{name}", surah_name)
                .replace("{topic}", topic)
            )
            return " ".join(title.split()), f"Applied X AI pattern: {chosen}"
        if content_type == "short":
            return (
                f"Meaning of {ref} | Surah {surah_name}",
                "Default high-clarity Shorts hook",
            )
        return (
            f"Surah {surah_name} Ayah {ayah} — Authentic Quran Reflection & Translation",
            "Default long-form reflection title",
        )

    def build_metadata(
        self,
        ayah_data: Dict[str, Any],
        content_type: str = "short",
        custom_title: str = "",
        rl_pattern: str = "",
        rl_avoid_pattern: str = "",
        rl_winning_tags: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        cfg = _load_channel_branding()
        ch_name, ch_handle, ch_hashtag = cfg["name"], cfg["handle"], cfg["hashtag"]
        ch_tag_plain = ch_hashtag.lstrip("#")
        ch_brand_slug = re.sub(r"[^A-Za-z0-9]", "", ch_name) or "Islamify"

        surah, ayah = ayah_data["surah"], ayah_data["ayah"]
        surah_name, english, arabic = (
            ayah_data["surah_name"],
            ayah_data["english"],
            ayah_data["arabic"],
        )

        if custom_title.strip():
            raw_title = custom_title.strip()
            x_note = "Custom title override used (X AI winning tags still merged)."
        else:
            raw_title, x_note = self._apply_rl_pattern(
                rl_pattern,
                rl_avoid_pattern,
                surah,
                ayah,
                surah_name,
                english,
                content_type,
            )

        title = self.ensure_signature(
            raw_title, content_type=content_type, signature_tag=ch_hashtag
        )
        tags = [
            f"Surah {surah_name}",
            f"Surah {surah_name} Ayah {ayah}",
            "Quran",
            "Quran reminder",
            "Sahih International",
            ch_name,
            ch_tag_plain,
            "Islamic reminder",
            "Daily Quran",
            "Sunnah",
            "Quran with English translation",
        ]
        if content_type == "short":
            tags.insert(0, "Shorts")
            tags.append("Islamic Shorts")

        existing_lower = {t.lower() for t in tags}
        added_x_tags: List[str] = []
        for wt in rl_winning_tags or []:
            clean_wt = str(wt).strip()
            if clean_wt and clean_wt.lower() not in existing_lower and len(tags) < 18:
                tags.append(clean_wt)
                existing_lower.add(clean_wt.lower())
                added_x_tags.append(clean_wt)

        hashtags = (
            f"#Quran #Islam #IslamicReminder #Sunnah #{ch_brand_slug} {ch_hashtag}"
        )
        if content_type == "short":
            hashtags = "#Shorts " + hashtags
        for wt in added_x_tags[:3]:
            slug = "".join(ch for ch in wt if ch.isalnum())
            if slug and f"#{slug.lower()}" not in hashtags.lower():
                hashtags += f" #{slug}"

        description = (
            f"Surah {surah_name} ({surah}:{ayah})\n\n"
            f"{arabic}\n\n"
            f'"{english}" (Sahih International)\n\n'
            f"Subscribe to {ch_name} ({ch_handle}) for daily authentic Quran & Sunnah reminders.\n\n"
            f"{hashtags}"
        )

        score_report = self.score(
            title=title, description=description, tags=tags, content_type=content_type
        )
        notes = list(score_report["notes"])
        if x_note:
            notes.insert(0, f"X AI: {x_note}")
        if added_x_tags:
            notes.insert(1, f"X AI Tags Added: {', '.join(added_x_tags)}")

        return {
            "title": title,
            "description": description,
            "tags": tags,
            "seo_score": score_report["score"],
            "notes": notes,
            "breakdown": score_report["breakdown"],
        }

    def score(
        self,
        title: str,
        description: str,
        tags: List[str],
        content_type: str = "short",
    ) -> Dict[str, Any]:
        notes: List[str] = []
        breakdown: Dict[str, int] = {}
        t_lower, d_lower = title.lower(), description.lower()
        handle_lower = _load_channel_branding()["handle"].lower()

        t_len = len(title.strip())
        if 35 <= t_len <= 78:
            t_score = 25
        elif 20 <= t_len <= 95:
            t_score = 18
            notes.append(
                "Title length is good; ideal CTR sweet spot is 35-78 characters."
            )
        else:
            t_score = 8
            notes.append("Adjust title length to 35-78 characters for stronger CTR.")
        breakdown["title_length"] = t_score

        kw_hits = sum(1 for kw in self.HIGH_CTR_KEYWORDS if kw in t_lower)
        breakdown["keywords"] = min(25, kw_hits * 9)
        if kw_hits < 2:
            notes.append(
                "Add core keywords like 'Quran', 'Surah', or 'Reminder' to the title."
            )

        hook_score = 8 if any(pw in t_lower for pw in self.POWER_WORDS) else 0
        if content_type == "short" and "#shorts" in t_lower:
            hook_score += 7
        elif content_type != "short" and ("—" in title or "|" in title or ":" in title):
            hook_score += 7
        breakdown["ctr_hook"] = min(15, hook_score)

        desc_score = (10 if len(description.strip()) >= 140 else 0) + (
            5 if "#" in description else 0
        )
        if "subscribe" in d_lower or handle_lower in d_lower:
            desc_score += 5
        breakdown["description"] = desc_score

        tag_count = sum(1 for t in tags if t.strip())
        breakdown["tags"] = 15 if tag_count >= 8 else (10 if tag_count >= 4 else 4)

        total = min(100, sum(breakdown.values()))
        if not notes:
            notes.append("Strong SEO alignment. Ready for high-retention publishing.")
        return {"score": total, "notes": notes, "breakdown": breakdown}
