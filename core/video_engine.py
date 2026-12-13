import asyncio
import json
import math
import os
import random
import re
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import arabic_reshaper
from bidi.algorithm import get_display
import edge_tts
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from core.db_store import StudioDBStore
from core.quran_api import QuranAPI

BASE_DIR = Path(__file__).resolve().parent.parent
AMIRI_DIR = BASE_DIR / "Amiri"
FONTS_DIR = BASE_DIR / "fonts"
OUTPUT_DIR = BASE_DIR / "outputs"
SPRITE_DIR = BASE_DIR / "assets" / "sprites"
DYNAMIC_SPRITE_DIR = SPRITE_DIR / "dynamic"
BROLL_DIR = BASE_DIR / "assets" / "broll"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
SPRITE_DIR.mkdir(parents=True, exist_ok=True)
DYNAMIC_SPRITE_DIR.mkdir(parents=True, exist_ok=True)
BROLL_DIR.mkdir(parents=True, exist_ok=True)

AVAILABLE_VOICES = [
    {"id": "en-US-AndrewNeural", "label": "Andrew (Deep, Calm — US)"},
    {"id": "en-US-BrianNeural", "label": "Brian (Warm, Reflective — US)"},
    {"id": "en-GB-RyanNeural", "label": "Ryan (Clear, Measured — UK)"},
    {"id": "en-US-GuyNeural", "label": "Guy (Narrative — US)"},
    {"id": "en-AU-WilliamNeural", "label": "William (Gentle — AU)"},
]

GOLD_ACCENT = (255, 220, 128)

THEME_PALETTES: Dict[str, Dict[str, Any]] = {
    "royal_black_gold": {
        "core": (44, 36, 20),
        "edge": (10, 8, 6),
        "accent": (255, 218, 124),
        "text": (255, 250, 232),
        "sub": (245, 232, 204),
        "style": "stars",
    },
    "dawn_gold": {
        "core": (162, 114, 48),
        "edge": (38, 24, 12),
        "accent": (255, 226, 138),
        "text": (255, 255, 255),
        "sub": (250, 238, 214),
        "style": "arch",
    },
    "sky_serenity": {
        "core": (52, 132, 212),
        "edge": (16, 36, 72),
        "accent": (195, 238, 255),
        "text": (255, 255, 255),
        "sub": (232, 246, 255),
        "style": "stars",
    },
    "emerald_light": {
        "core": (34, 158, 116),
        "edge": (12, 46, 36),
        "accent": (245, 218, 136),
        "text": (255, 255, 255),
        "sub": (232, 252, 242),
        "style": "lattice",
    },
    "amber_glow": {
        "core": (182, 98, 36),
        "edge": (46, 20, 10),
        "accent": (255, 228, 148),
        "text": (255, 255, 255),
        "sub": (252, 236, 212),
        "style": "mosque",
    },
    "midnight_sapphire": {
        "core": (62, 96, 186),
        "edge": (14, 24, 56),
        "accent": (252, 224, 156),
        "text": (255, 255, 255),
        "sub": (232, 240, 255),
        "style": "stars",
    },
    "rose_dusk": {
        "core": (164, 74, 110),
        "edge": (40, 18, 30),
        "accent": (255, 222, 198),
        "text": (255, 255, 255),
        "sub": (252, 234, 240),
        "style": "arch",
    },
    "ocean_calm": {
        "core": (32, 148, 178),
        "edge": (10, 38, 52),
        "accent": (192, 250, 255),
        "text": (255, 255, 255),
        "sub": (228, 250, 252),
        "style": "lattice",
    },
}


class SpriteManager:
    """SQLite-backed dynamic sprite downloader & bright LRU rotator."""

    @staticmethod
    def _extract_nouns_from_text(text: str, max_words: int = 4) -> List[str]:
        stop = {
            "the",
            "and",
            "that",
            "this",
            "with",
            "from",
            "have",
            "will",
            "your",
            "they",
            "what",
            "when",
            "where",
            "which",
            "their",
            "them",
            "been",
            "were",
            "into",
            "more",
            "some",
            "such",
            "than",
            "then",
            "also",
            "only",
            "over",
            "very",
            "allah",
            "lord",
            "surah",
            "ayah",
            "verse",
            "quran",
            "shorts",
            "islam",
            "islamify",
            "reflections",
            "there",
            "reached",
            "those",
            "whose",
        }
        words = re.findall(r"[a-z]{4,14}", (text or "").lower())
        out: List[str] = []
        for w in words:
            if w not in stop and w not in out:
                out.append(w)
            if len(out) >= max_words:
                break
        return out

    @classmethod
    def _brighten_rgba(cls, img: Image.Image) -> Image.Image:
        """Keep downloaded sprites crisp, vibrant, and clearly visible."""
        img = img.convert("RGBA")
        r, g, b, a = img.split()
        rgb = Image.merge("RGB", (r, g, b))
        rgb = ImageEnhance.Brightness(rgb).enhance(1.22)
        rgb = ImageEnhance.Color(rgb).enhance(1.25)
        r2, g2, b2 = rgb.split()
        # High visibility alpha (capped at ~90% instead of dull 56%)
        a2 = a.point(lambda p: min(230, int(p * 0.90)))
        return Image.merge("RGBA", (r2, g2, b2, a2))

    @classmethod
    def _create_procedural_sprite(
        cls, key: str, out_path: Path, accent: Tuple[int, int, int]
    ) -> Path:
        rng = random.Random(hash(key) & 0xFFFFFFFF)
        size = 260
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        cx, cy = size // 2, size // 2
        shape = rng.choice(["orb", "diamond", "crescent", "starburst"])
        # Brighter core accent
        bright = tuple(min(255, int(c * 1.15 + 20)) for c in accent)
        if shape == "crescent":
            draw.ellipse([cx - 64, cy - 64, cx + 64, cy + 64], fill=(*bright, 235))
            draw.ellipse([cx - 34, cy - 76, cx + 88, cy + 48], fill=(0, 0, 0, 0))
        elif shape == "orb":
            for r in range(96, 10, -10):
                a = int(42 + (1.0 - r / 96.0) * 195)
                draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(*bright, a))
        elif shape == "diamond":
            for r in range(86, 12, -12):
                a = int(50 + (1.0 - r / 86.0) * 190)
                draw.polygon(
                    [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)],
                    outline=(*bright, a),
                    width=3,
                )
        else:
            for i in range(10):
                ang = math.radians(i * 36 + rng.randint(-6, 6))
                r = rng.randint(58, 104)
                draw.line(
                    [
                        (cx, cy),
                        (cx + int(r * math.cos(ang)), cy + int(r * math.sin(ang))),
                    ],
                    fill=(*bright, 225),
                    width=5,
                )
            draw.ellipse(
                [cx - 18, cy - 18, cx + 18, cy + 18], fill=(255, 255, 245, 240)
            )
        img = img.filter(ImageFilter.GaussianBlur(radius=0.6))
        img.save(str(out_path), "PNG")
        return out_path

    @classmethod
    def download_and_register(
        cls,
        topic: str,
        db_store: StudioDBStore,
        accent: Tuple[int, int, int] = GOLD_ACCENT,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> Optional[Tuple[str, Path]]:
        safe = re.sub(r"[^a-z0-9_]+", "", topic.lower()).strip("_")
        if not safe:
            return None
        path = DYNAMIC_SPRITE_DIR / f"sprite_{safe}.png"
        if path.exists():
            db_store.register_sprite(safe, str(path), source="cached")
            return safe, path

        if progress_cb:
            progress_cb(f"Downloading bright sprite for '{safe}'...")

        try:
            q = urllib.parse.quote(f"{safe} icon OR silhouette png")
            api_url = (
                f"https://commons.wikimedia.org/w/api.php?action=query&generator=search"
                f"&gsrsearch=filetype:bitmap+{q}&gsrlimit=6&prop=imageinfo&iiprop=url|mime"
                f"&iiurlwidth=320&format=json"
            )
            req = urllib.request.Request(
                api_url, headers={"User-Agent": "IslamifyStudio/2.0"}
            )
            with urllib.request.urlopen(req, timeout=7) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            pages = (data.get("query") or {}).get("pages") or {}
            for page in pages.values():
                ii = (page.get("imageinfo") or [{}])[0]
                if "png" in str(ii.get("mime", "")).lower():
                    img_url = ii.get("thumburl") or ii.get("url")
                    if img_url:
                        img_req = urllib.request.Request(
                            img_url, headers={"User-Agent": "IslamifyStudio/2.0"}
                        )
                        with urllib.request.urlopen(img_req, timeout=8) as img_resp:
                            raw = img_resp.read()
                        if len(raw) > 800:
                            path.write_bytes(raw)
                            sp = Image.open(str(path)).convert("RGBA")
                            sp.thumbnail((300, 300))
                            cls._brighten_rgba(sp).save(str(path), "PNG")
                            db_store.register_sprite(
                                safe, str(path), source="wikimedia"
                            )
                            return safe, path
        except Exception:
            pass

        cls._create_procedural_sprite(safe, path, accent=accent)
        db_store.register_sprite(safe, str(path), source="procedural")
        return safe, path

    @classmethod
    def pick_unique_sprites_from_db(
        cls,
        ayah_data: Dict[str, Any],
        db_store: StudioDBStore,
        accent: Tuple[int, int, int],
        extra_topics: Optional[List[str]] = None,
        count: int = 3,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> List[Tuple[str, Path]]:
        raw_text = f"{ayah_data.get('english', '')} {ayah_data.get('surah_name', '')} {' '.join(extra_topics or [])}"
        discovered = cls._extract_nouns_from_text(raw_text, max_words=3)
        fresh_found: List[Tuple[str, Path]] = []
        for term in discovered:
            res = cls.download_and_register(
                term, db_store, accent=accent, progress_cb=progress_cb
            )
            if res and res[1].exists():
                fresh_found.append(res)

        lru_rows = db_store.get_sprites_lru(limit=24)
        valid_rows = [r for r in lru_rows if Path(r["file_path"]).exists()]

        # Prefer freshly topic-matched sprites first, then fill with LRU variety
        chosen_map: Dict[str, Path] = {}
        for key, p in fresh_found:
            chosen_map[key] = p
            db_store.mark_sprite_used(key)
            if len(chosen_map) >= count:
                break

        if len(chosen_map) < count and valid_rows:
            candidates = [r for r in valid_rows if r["sprite_key"] not in chosen_map]
            random.shuffle(candidates)
            for row in candidates:
                chosen_map[row["sprite_key"]] = Path(row["file_path"])
                db_store.mark_sprite_used(row["sprite_key"])
                if len(chosen_map) >= count:
                    break

        while len(chosen_map) < count:
            fallback_seed = f"motif_{random.randint(100, 999)}"
            res = cls.download_and_register(
                fallback_seed, db_store, accent=accent, progress_cb=progress_cb
            )
            if res:
                chosen_map[res[0]] = res[1]
                db_store.mark_sprite_used(res[0])
            else:
                break

        return list(chosen_map.items())[:count]

    @staticmethod
    def _blend_circle(
        img: Image.Image,
        draw: ImageDraw.ImageDraw,
        px: int,
        py: int,
        pr: int,
        color: Tuple[int, int, int],
        alpha: int,
    ) -> None:
        if px < 0 or py < 0 or px >= img.width or py >= img.height:
            return
        bg = img.getpixel((px, py))
        a = alpha / 255.0
        mix = tuple(int(bg[i] * (1.0 - a) + color[i] * a) for i in range(3))
        draw.ellipse([px - pr, py - pr, px + pr, py + pr], fill=mix)

    @staticmethod
    def _draw_geometric_lattice(
        draw: ImageDraw.ImageDraw, width: int, height: int, color: Tuple[int, int, int]
    ) -> None:
        step = max(90, min(width, height) // 7)
        r = int(step * 0.44)
        for cy in range(0, height + step, step):
            for cx in range(0, width + step, step):
                pts_a, pts_b = [], []
                for i in range(4):
                    ang_a = math.radians(i * 90)
                    ang_b = math.radians(i * 90 + 45)
                    pts_a.append(
                        (cx + int(r * math.cos(ang_a)), cy + int(r * math.sin(ang_a)))
                    )
                    pts_b.append(
                        (cx + int(r * math.cos(ang_b)), cy + int(r * math.sin(ang_b)))
                    )
                draw.polygon(pts_a, outline=color)
                draw.polygon(pts_b, outline=color)

    @staticmethod
    def _draw_crescent(
        draw: ImageDraw.ImageDraw,
        cx: int,
        cy: int,
        r: int,
        sky_color: Tuple[int, int, int],
    ) -> None:
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 246, 218))
        draw.ellipse(
            [
                cx - r + int(r * 0.36),
                cy - r - int(r * 0.14),
                cx + r + int(r * 0.36),
                cy + r - int(r * 0.14),
            ],
            fill=sky_color,
        )

    @staticmethod
    def _draw_mosque_silhouette(
        draw: ImageDraw.ImageDraw, width: int, height: int, fill: Tuple[int, int, int]
    ) -> None:
        base_y = height - int(height * 0.08)
        draw.rectangle([0, base_y, width, height], fill=fill)
        draw.ellipse(
            [
                -int(width * 0.15),
                base_y - int(height * 0.04),
                int(width * 0.55),
                base_y + int(height * 0.08),
            ],
            fill=fill,
        )
        draw.ellipse(
            [
                int(width * 0.45),
                base_y - int(height * 0.035),
                int(width * 1.15),
                base_y + int(height * 0.08),
            ],
            fill=fill,
        )
        dome_w = int(min(width, height) * 0.22)
        dome_h = int(dome_w * 0.68)
        cx = width // 2
        draw.pieslice(
            [cx - dome_w // 2, base_y - dome_h, cx + dome_w // 2, base_y + dome_h],
            start=180,
            end=360,
            fill=fill,
        )
        draw.line(
            [(cx, base_y - dome_h), (cx, base_y - dome_h - int(dome_h * 0.26))],
            fill=fill,
            width=max(2, width // 360),
        )
        min_w = max(8, int(dome_w * 0.08))
        min_h = int(dome_h * 1.35)
        for sign in (-1, 1):
            mx = cx + sign * int(dome_w * 0.78)
            draw.rectangle(
                [mx - min_w // 2, base_y - min_h, mx + min_w // 2, base_y], fill=fill
            )
            draw.polygon(
                [
                    (mx - min_w, base_y - min_h),
                    (mx + min_w, base_y - min_h),
                    (mx, base_y - min_h - int(min_h * 0.22)),
                ],
                fill=fill,
            )

    @classmethod
    def get_backdrop(
        cls,
        width: int,
        height: int,
        theme: str = "royal_black_gold",
        pal: Optional[Dict[str, Any]] = None,
    ) -> Path:
        pal = pal or THEME_PALETTES.get(theme, THEME_PALETTES["royal_black_gold"])
        path = SPRITE_DIR / f"backdrop_v4_{theme}_{width}x{height}.png"
        if path.exists():
            return path

        core, edge, accent, style = (
            pal["core"],
            pal["edge"],
            pal["accent"],
            pal["style"],
        )
        img = Image.new("RGB", (width, height), edge)
        draw = ImageDraw.Draw(img)
        cx, cy = width // 2, int(height * 0.45)
        max_r = int(math.hypot(width, height) * 0.72)

        for r in range(max_r, 0, -14):
            t = 1.0 - (r / max_r)
            curve = t**1.15
            draw.ellipse(
                [cx - r, cy - r, cx + r, cy + r],
                fill=tuple(
                    int(edge[i] + (core[i] - edge[i]) * curve) for i in range(3)
                ),
            )

        rng = random.Random(hash(theme) & 0xFFFF)
        if style == "stars":
            for _ in range(180):
                cls._blend_circle(
                    img,
                    draw,
                    rng.randint(0, width - 1),
                    rng.randint(0, int(height * 0.78)),
                    rng.randint(1, 4),
                    (255, 252, 238) if rng.random() > 0.35 else accent,
                    rng.randint(120, 240),
                )
            moon_x, moon_y = int(width * 0.78), int(height * 0.16)
            cls._draw_crescent(
                draw,
                moon_x,
                moon_y,
                max(24, int(min(width, height) * 0.044)),
                img.getpixel((moon_x, moon_y)),
            )
            cls._draw_mosque_silhouette(
                draw, width, height, fill=tuple(max(0, c - 6) for c in edge)
            )
        elif style == "lattice":
            cls._draw_geometric_lattice(
                draw, width, height, color=tuple(min(255, c + 42) for c in core)
            )
            for _ in range(140):
                cls._blend_circle(
                    img,
                    draw,
                    rng.randint(0, width - 1),
                    rng.randint(0, height - 1),
                    rng.randint(1, 3),
                    accent,
                    rng.randint(100, 210),
                )
        elif style == "arch":
            arch_pad = int(width * 0.07)
            arch_col = tuple(
                min(255, int(accent[i] * 0.75 + core[i] * 0.25)) for i in range(3)
            )
            draw.rounded_rectangle(
                [
                    arch_pad,
                    int(height * 0.14),
                    width - arch_pad,
                    height - int(height * 0.11),
                ],
                radius=int(width * 0.22),
                outline=arch_col,
                width=max(4, width // 260),
            )
            for _ in range(150):
                cls._blend_circle(
                    img,
                    draw,
                    rng.randint(0, width - 1),
                    rng.randint(0, height - 1),
                    rng.randint(1, 3),
                    accent,
                    rng.randint(105, 215),
                )
        else:
            for _ in range(155):
                cls._blend_circle(
                    img,
                    draw,
                    rng.randint(0, width - 1),
                    rng.randint(0, height - 1),
                    rng.randint(1, 3),
                    accent if rng.random() > 0.3 else (255, 255, 255),
                    rng.randint(105, 220),
                )
            cls._draw_mosque_silhouette(
                draw, width, height, fill=tuple(max(0, c - 6) for c in edge)
            )

        img = img.filter(ImageFilter.GaussianBlur(radius=0.4))
        img.save(str(path), "PNG")
        return path


class VideoEngine:
    """Dynamic 1x-speed renderer: Surah-locked theme & loopable B-roll, bright moving sprites in ALL modes."""

    def __init__(self) -> None:
        self.db_store = StudioDBStore()
        self.nvenc_available = self._detect_nvenc()
        self.arabic_font_path = self._find_font(
            AMIRI_DIR, preferred=["Amiri-Bold.ttf", "Amiri-Regular.ttf"]
        )
        self.english_bold_path = self._find_english_font(bold=True)
        self.english_reg_path = self._find_english_font(bold=False)

    @staticmethod
    def _list_broll_clips() -> List[Path]:
        if not BROLL_DIR.exists():
            return []
        return sorted(
            p
            for p in BROLL_DIR.glob("*.mp4")
            if p.is_file() and p.stat().st_size > 1_000
        )

    @classmethod
    def _pick_broll_for_surah(cls, surah: int) -> Optional[Path]:
        """Same Surah -> same uninterrupted loopable B-roll clip; different Surah -> different clip."""
        clips = cls._list_broll_clips()
        if not clips:
            return None
        return clips[int(surah) % len(clips)]

    def _pick_theme_for_surah_and_voice(
        self, surah: int, requested_voice: str
    ) -> Tuple[Dict[str, Any], str]:
        """Same Surah -> same theme; different Surah -> different theme; voice rotates fresh."""
        theme_keys = sorted(THEME_PALETTES.keys())
        chosen_key = theme_keys[int(surah) % len(theme_keys)]
        pal = {"theme_key": chosen_key, **THEME_PALETTES[chosen_key]}
        self.db_store.mark_theme_used(chosen_key)

        recent = self.db_store.get_recent_render_history(limit=6)
        if not requested_voice or requested_voice == "random":
            recent_voices = {r["voice"] for r in recent[:2]}
            all_voices = [v["id"] for v in AVAILABLE_VOICES]
            fresh_voices = [
                v for v in all_voices if v not in recent_voices
            ] or all_voices
            voice = random.choice(fresh_voices)
        else:
            voice = requested_voice
        return pal, voice

    @staticmethod
    def _build_sprite_motion_filters(
        sp1_w: int, sp2_w: int, style_idx: int
    ) -> Tuple[str, str]:
        """Return varied dynamic overlay coordinate expressions for 2 moving sprites."""
        v1, v2 = random.randint(42, 82), random.randint(32, 68)
        y1, y2 = (
            round(random.uniform(0.16, 0.30), 2),
            round(random.uniform(0.64, 0.78), 2),
        )
        off1, off2 = random.randint(0, 480), random.randint(120, 680)

        if style_idx == 0:
            # Cross-drift with wave
            m1 = f"x='mod(t*{v1}+{off1},W+{sp1_w})-{sp1_w}':y='H*{y1}+sin(t*1.6)*36'"
            m2 = f"x='W-mod(t*{v2}+{off2},W+{sp2_w})':y='H*{y2}+cos(t*1.3)*38'"
        elif style_idx == 1:
            # Diagonal float
            m1 = f"x='mod(t*{v1}+{off1},W+{sp1_w})-{sp1_w}':y='mod(H*{y1}+t*22,H*0.42)'"
            m2 = f"x='W-mod(t*{v2}+{off2},W+{sp2_w})':y='H*{y2}-sin(t*1.1)*44'"
        else:
            # Orbital sway
            m1 = f"x='W*0.22+sin(t*1.2)*110':y='H*{y1}+cos(t*1.5)*42'"
            m2 = f"x='W*0.72+cos(t*1.1)*115':y='H*{y2}+sin(t*1.4)*46'"
        return m1, m2

    @staticmethod
    def _detect_nvenc() -> bool:
        try:
            res = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=256x256:d=0.1",
                    "-frames:v",
                    "1",
                    "-c:v",
                    "h264_nvenc",
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
                text=True,
                timeout=8,
            )
            return res.returncode == 0
        except Exception:
            return False

    @staticmethod
    def _find_font(folder: Path, preferred: List[str]) -> Optional[str]:
        if not folder.exists():
            return None
        for name in preferred:
            c = folder / name
            if c.exists():
                return str(c)
        for ttf in folder.rglob("*.ttf"):
            return str(ttf)
        return None

    @classmethod
    def _find_english_font(cls, bold: bool = True) -> Optional[str]:
        preferred_names = (
            [
                "Inter-Bold.ttf",
                "Montserrat-Bold.ttf",
                "Poppins-Bold.ttf",
                "Roboto-Bold.ttf",
                "JetBrainsMono-Bold.ttf",
                "DejaVuSans-Bold.ttf",
                "segoeuib.ttf",
                "arialbd.ttf",
                "calibrib.ttf",
                "verdanab.ttf",
            ]
            if bold
            else [
                "Inter-Regular.ttf",
                "Montserrat-Regular.ttf",
                "Poppins-Regular.ttf",
                "Roboto-Regular.ttf",
                "JetBrainsMono-Regular.ttf",
                "DejaVuSans.ttf",
                "segoeui.ttf",
                "arial.ttf",
                "calibri.ttf",
            ]
        )
        if FONTS_DIR.exists():
            for name in preferred_names:
                c = FONTS_DIR / name
                if c.exists():
                    return str(c)
            for ttf in FONTS_DIR.rglob("*.ttf"):
                return str(ttf)
        for folder in [
            BASE_DIR / ".cache" / "fonts",
            Path.home() / ".local" / "share" / "fonts",
            Path("/usr/share/fonts/truetype/dejavu"),
            Path("/usr/share/fonts/truetype/liberation"),
            Path("/usr/share/fonts/truetype"),
            Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
        ]:
            if not folder.exists():
                continue
            for name in preferred_names:
                c = folder / name
                if c.exists():
                    return str(c)
        return None

    def _load_font(self, path: Optional[str], size: int) -> ImageFont.FreeTypeFont:
        if path and Path(path).exists():
            return ImageFont.truetype(path, size=size)
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            return ImageFont.load_default()

    @staticmethod
    def _reshape_arabic(text: str) -> str:
        return get_display(arabic_reshaper.reshape(text))

    @staticmethod
    def _wrap_text(
        draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int
    ) -> List[str]:
        words = text.split()
        lines: List[str] = []
        current = ""
        for word in words:
            test = f"{current} {word}".strip()
            bbox = draw.textbbox((0, 0), test, font=font)
            if (bbox[2] - bbox[0]) <= max_width or not current:
                current = test
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
        return lines

    def _fit_text_block(
        self,
        draw: ImageDraw.ImageDraw,
        text: str,
        font_path: Optional[str],
        max_width: int,
        max_height: int,
        start_size: int,
        min_size: int,
        is_arabic: bool = False,
    ) -> Tuple[ImageFont.FreeTypeFont, List[str], List[int], List[int], int]:
        size = start_size
        while size >= min_size:
            font = self._load_font(font_path, size)
            raw_lines = self._wrap_text(draw, text, font, max_width)
            lines = (
                [self._reshape_arabic(ln) for ln in raw_lines]
                if is_arabic
                else raw_lines
            )
            line_widths, line_heights = [], []
            for ln in lines:
                bbox = draw.textbbox((0, 0), ln, font=font)
                line_widths.append(bbox[2] - bbox[0])
                line_heights.append(max(size // 2, bbox[3] - bbox[1]))
            gap = max(12, int(size * (0.42 if is_arabic else 0.36)))
            if (
                sum(line_heights) + gap * max(0, len(lines) - 1) <= max_height
                or size == min_size
            ):
                return font, lines, line_widths, line_heights, gap
            size -= 3
        font = self._load_font(font_path, min_size)
        return font, [text], [0], [min_size], 10

    def _draw_watermark(
        self,
        img: Image.Image,
        watermark: str = "@islamify-ai",
        keep_alpha: bool = False,
    ) -> Image.Image:
        base = img.convert("RGBA")
        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(overlay)
        w, h = base.size
        wm_font = self._load_font(
            self.english_bold_path, max(18, int(min(w, h) * 0.024))
        )
        wb = d.textbbox((0, 0), watermark, font=wm_font)
        tw = wb[2] - wb[0]
        d.text(
            (w - tw - int(w * 0.05), int(h * 0.03)),
            watermark,
            font=wm_font,
            fill=(255, 255, 255, 160),
        )
        composited = Image.alpha_composite(base, overlay)
        return composited if keep_alpha else composited.convert("RGB")

    def _render_scene_frame(
        self,
        out_path: Path,
        width: int,
        height: int,
        kicker: str,
        main_text: str,
        sub_text: str = "",
        is_arabic: bool = False,
        footer: Optional[str] = None,
        watermark: str = "@islamify-ai",
        theme: str = "royal_black_gold",
        pal: Optional[Dict[str, Any]] = None,
        y_bias: float = 0.5,
        transparent: bool = False,
    ) -> None:
        pal = pal or THEME_PALETTES.get(theme, THEME_PALETTES["royal_black_gold"])
        accent = pal["accent"]
        footer_text = footer or f"ISLAMIFY • {watermark}"

        if transparent:
            img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            accent_fill = (*accent, 255)
            text_fill = (*pal["text"], 255)
            sub_fill = (*pal["sub"], 255)
            shadow_fill = (0, 0, 0, 225)
            shadow_soft = (0, 0, 0, 170)
        else:
            img = Image.open(
                str(SpriteManager.get_backdrop(width, height, theme=theme, pal=pal))
            ).convert("RGB")
            draw = ImageDraw.Draw(img)
            accent_fill = accent
            text_fill = pal["text"]
            sub_fill = pal["sub"]
            shadow_fill = (0, 0, 0)
            shadow_soft = (0, 0, 0)

        min_dim = min(width, height)
        max_text_w = width - int(width * 0.12)
        font_kicker = self._load_font(
            self.english_bold_path, max(24, int(min_dim * 0.032))
        )
        font_footer = self._load_font(
            self.english_reg_path, max(18, int(min_dim * 0.023))
        )
        font_sub = self._load_font(self.english_reg_path, max(24, int(min_dim * 0.031)))

        bar_w = int(width * 0.18)
        bar_y = int(height * 0.09)
        bar_h = max(4, int(min_dim * 0.005))
        draw.rectangle(
            [(width - bar_w) // 2, bar_y, (width + bar_w) // 2, bar_y + bar_h],
            fill=accent_fill,
        )

        safe_top = bar_y + bar_h + int(height * 0.025)
        if kicker:
            has_arabic = any("\u0600" <= ch <= "\u06ff" for ch in kicker)
            kicker_font = (
                self._load_font(self.arabic_font_path, max(26, int(min_dim * 0.038)))
                if has_arabic
                else font_kicker
            )
            kicker_draw = self._reshape_arabic(kicker) if has_arabic else kicker.upper()
            kb = draw.textbbox((0, 0), kicker_draw, font=kicker_font)
            draw.text(
                ((width - (kb[2] - kb[0])) // 2, safe_top),
                kicker_draw,
                font=kicker_font,
                fill=accent_fill,
            )
            safe_top += (kb[3] - kb[1]) + int(height * 0.030)

        foot_y = height - int(height * 0.08)
        draw.rectangle(
            [
                (width - int(bar_w * 0.6)) // 2,
                foot_y - 16,
                (width + int(bar_w * 0.6)) // 2,
                foot_y - 14,
            ],
            fill=accent_fill,
        )
        fb = draw.textbbox((0, 0), footer_text, font=font_footer)
        draw.text(
            ((width - (fb[2] - fb[0])) // 2, foot_y),
            footer_text,
            font=font_footer,
            fill=sub_fill,
        )

        safe_height = max(
            180,
            (foot_y - 36 - (int(height * 0.11) if sub_text else int(height * 0.03)))
            - safe_top,
        )

        if is_arabic:
            start_sz = max(44, int(min_dim * 0.088 * random.uniform(0.95, 1.04)))
            min_sz = 28
        else:
            start_sz = max(48, int(min_dim * 0.072))
            min_sz = max(36, int(min_dim * 0.042))

        font_main, lines, line_widths, line_heights, gap = self._fit_text_block(
            draw,
            main_text,
            self.arabic_font_path if is_arabic else self.english_bold_path,
            max_text_w,
            safe_height,
            start_sz,
            min_sz,
            is_arabic=is_arabic,
        )

        total_h = sum(line_heights) + gap * max(0, len(lines) - 1)
        cur_y = safe_top + int(
            max(0, safe_height - total_h) * max(0.25, min(0.75, y_bias))
        )
        for idx, ln in enumerate(lines):
            x = (width - line_widths[idx]) // 2
            draw.text((x + 3, cur_y + 3), ln, font=font_main, fill=shadow_fill)
            draw.text((x + 1, cur_y + 1), ln, font=font_main, fill=shadow_soft)
            draw.text((x, cur_y), ln, font=font_main, fill=text_fill)
            cur_y += line_heights[idx] + gap

        if sub_text:
            sub_lines = self._wrap_text(draw, sub_text, font_sub, max_text_w)
            sub_y = min(
                cur_y + int(height * 0.022), foot_y - 46 - (len(sub_lines[:3]) * 38)
            )
            for sln in sub_lines[:3]:
                sb = draw.textbbox((0, 0), sln, font=font_sub)
                sx = (width - (sb[2] - sb[0])) // 2
                draw.text((sx + 2, sub_y + 2), sln, font=font_sub, fill=shadow_fill)
                draw.text((sx, sub_y), sln, font=font_sub, fill=sub_fill)
                sub_y += (sb[3] - sb[1]) + 10

        self._draw_watermark(img, watermark, keep_alpha=transparent).save(
            str(out_path), "PNG"
        )

    async def _synthesize_tts(self, text: str, voice: str, out_mp3: Path) -> None:
        candidates = [voice] + [v["id"] for v in AVAILABLE_VOICES if v["id"] != voice]
        last_err: Optional[Exception] = None
        for attempt in range(3):
            chosen_voice = candidates[attempt % len(candidates)]
            try:
                await edge_tts.Communicate(text=text, voice=chosen_voice).save(
                    str(out_mp3)
                )
                if out_mp3.exists() and out_mp3.stat().st_size > 200:
                    return
            except Exception as exc:
                last_err = exc
                await asyncio.sleep(2.5 * (attempt + 1))
        if last_err:
            raise last_err

    @staticmethod
    def _probe_duration(path: Path) -> float:
        try:
            res = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            return max(0.0, float(res.stdout.strip()))
        except Exception:
            return 0.0

    def render_post_card(
        self,
        ayah_data: Dict[str, Any],
        width: int = 1080,
        height: int = 1350,
        output_filename: Optional[str] = None,
        channel_name: str = "Islamify",
        channel_handle: str = "@islamify-ai",
    ) -> Path:
        fname = output_filename or f"post_{ayah_data['surah']}_{ayah_data['ayah']}.png"
        out_path = OUTPUT_DIR / fname
        pal, _ = self._pick_theme_for_surah_and_voice(ayah_data["surah"], "random")
        theme = pal.get("theme_key", "royal_black_gold")
        surah_ar = (ayah_data.get("surah_name_ar") or "").strip()
        kicker = (
            f"{surah_ar} • {ayah_data['surah']}:{ayah_data['ayah']}"
            if surah_ar
            else f"SURAH {ayah_data['surah_name']} • {ayah_data['surah']}:{ayah_data['ayah']}"
        )
        self._render_scene_frame(
            out_path,
            width,
            height,
            kicker=kicker,
            main_text=ayah_data["arabic"],
            sub_text=ayah_data["english"],
            is_arabic=True,
            footer=f"{channel_name.upper()} • {channel_handle}",
            watermark=channel_handle,
            theme=theme,
            pal=pal,
            y_bias=random.uniform(0.35, 0.65),
        )
        return out_path

    def render_video(
        self,
        ayah_data: Dict[str, Any],
        quran_api: QuranAPI,
        content_type: str = "short",
        width: int = 1080,
        height: int = 1920,
        target_duration: int = 15,
        strict_duration: bool = True,
        voice: str = "random",
        reciter: str = "ar.shaatree",
        intro_text: Optional[str] = None,
        english_text: Optional[str] = None,
        extra_sprite_topics: Optional[List[str]] = None,
        channel_name: str = "Islamify",
        channel_handle: str = "@islamify-ai",
        video_mode: str = "native",
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> Tuple[Path, float]:
        surah = ayah_data["surah"]
        ayah = ayah_data["ayah"]
        surah_name = ayah_data["surah_name"]
        surah_ar = (ayah_data.get("surah_name_ar") or "").strip()
        header_kicker = (
            f"{surah_ar} • {surah}:{ayah}"
            if surah_ar
            else f"SURAH {surah_name} • {surah}:{ayah}"
        )
        footer_text = f"{channel_name.upper()} • {channel_handle}"
        brand_sub = f"{channel_name} • {channel_handle}"
        target_dur = max(10, int(target_duration))

        pal, voice = self._pick_theme_for_surah_and_voice(surah, voice)
        theme = pal.get("theme_key", "royal_black_gold")

        slug = (
            re.sub(r"[^a-z0-9]+", "_", channel_handle.lstrip("@").lower()).strip("_")
            or "islamify"
        )
        out_mp4 = OUTPUT_DIR / f"{slug}_{content_type}_s{surah}_a{ayah}.mp4"

        def log(msg: str) -> None:
            if progress_cb:
                progress_cb(msg)

        requested_mode = (video_mode or "native").strip().lower()
        surah_clip = (
            self._pick_broll_for_surah(surah)
            if requested_mode in ("broll", "hybrid")
            else None
        )
        if requested_mode in ("broll", "hybrid") and surah_clip is None:
            log(
                f"VIDEO_MODE={requested_mode} requested, but assets/broll/ has no .mp4 clips -> falling back to native."
            )
            active_mode = "native"
        else:
            active_mode = (
                requested_mode if requested_mode in ("broll", "hybrid") else "native"
            )

        if surah_clip is not None:
            log(
                f"Surah {surah} locked -> theme={theme} | loopable broll={surah_clip.name} (mode={active_mode})"
            )
        else:
            log(f"Surah {surah} locked -> theme={theme} | mode=native")

        picked_sprites = SpriteManager.pick_unique_sprites_from_db(
            ayah_data=ayah_data,
            db_store=self.db_store,
            accent=pal["accent"],
            extra_topics=extra_sprite_topics,
            count=2,
            progress_cb=log,
        )
        sprite_keys = [p[0] for p in picked_sprites]
        sprite_paths = [p[1] for p in picked_sprites]
        log(f"Dynamic bright sprites -> {sprite_keys}")

        combo_key = f"{theme}|{active_mode}|{','.join(sorted(sprite_keys))}|{voice}"
        self.db_store.record_render_combo(
            combo_key, theme, ",".join(sprite_keys), voice, f"{surah}:{ayah}"
        )

        y_bias = random.uniform(0.38, 0.60)
        intro_line = intro_text or "Take a moment for a calm reminder from the Quran."
        english_line = english_text or ayah_data["english"]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            raw_mp4 = tmp_dir / "raw_concat.mp4"

            scenes = [
                {
                    "img": tmp_dir / "scene_1.png",
                    "mp3": tmp_dir / "audio_1.mp3",
                    "clip": tmp_dir / "clip_1.mp4",
                    "type": "tts",
                    "narration": intro_line,
                    "kicker": header_kicker,
                    "main": ayah_data["arabic"],
                    "sub": ayah_data["english"],
                    "is_arabic": True,
                    "pad": 0.35,
                },
                {
                    "img": tmp_dir / "scene_2.png",
                    "mp3": tmp_dir / "audio_2.mp3",
                    "clip": tmp_dir / "clip_2.mp4",
                    "type": "arabic_reciter",
                    "narration": "",
                    "kicker": header_kicker,
                    "main": ayah_data["arabic"],
                    "sub": ayah_data["english"],
                    "is_arabic": True,
                    "pad": 0.45,
                },
                {
                    "img": tmp_dir / "scene_3.png",
                    "mp3": tmp_dir / "audio_3.mp3",
                    "clip": tmp_dir / "clip_3.mp4",
                    "type": "tts",
                    "narration": english_line,
                    "kicker": f"MEANING • {surah}:{ayah}",
                    "main": f'"{ayah_data["english"]}"',
                    "sub": brand_sub,
                    "is_arabic": False,
                    "pad": 0.45,
                },
            ]

            fps = 30
            codec = "h264_nvenc" if self.nvenc_available else "libx264"
            preset_args = (
                ["-preset", "p4", "-cq", "20"]
                if codec == "h264_nvenc"
                else ["-preset", "medium", "-crf", "18"]
            )

            for idx, sc in enumerate(scenes, start=1):
                use_broll = (active_mode == "broll" and surah_clip is not None) or (
                    active_mode == "hybrid" and surah_clip is not None and idx in (1, 3)
                )
                scene_tag = (
                    f"broll:{surah_clip.name}" if use_broll and surah_clip else "native"
                )
                log(
                    f"Scene {idx}/3 [{scene_tag} | {theme} | {voice} | {reciter}]: rendering 1x..."
                )

                if sc["type"] == "arabic_reciter":
                    try:
                        quran_api.download_ayah_audio(surah, ayah, reciter, sc["mp3"])
                    except Exception:
                        subprocess.run(
                            [
                                "ffmpeg",
                                "-y",
                                "-hide_banner",
                                "-loglevel",
                                "error",
                                "-f",
                                "lavfi",
                                "-i",
                                "anullsrc=r=44100:cl=mono",
                                "-t",
                                "3.0",
                                str(sc["mp3"]),
                            ],
                            check=True,
                        )
                else:
                    asyncio.run(self._synthesize_tts(sc["narration"], voice, sc["mp3"]))

                audio_len = max(1.0, self._probe_duration(sc["mp3"]))
                clip_dur = round(audio_len + sc["pad"], 2)
                frames = max(30, int(clip_dur * fps))
                fade_out_start = max(0.2, clip_dur - 0.35)
                a_fade_out = max(0.15, clip_dur - 0.40)
                audio_filter = f"apad,afade=t=in:st=0:d=0.30,afade=t=out:st={a_fade_out:.2f}:d=0.35,loudnorm=I=-16:TP=-1.5:LRA=11"

                sp1_w, sp2_w = random.randint(145, 240), random.randint(125, 210)
                m1, m2 = self._build_sprite_motion_filters(
                    sp1_w, sp2_w, (idx + surah) % 3
                )

                rendered_broll = False
                if use_broll and surah_clip is not None:
                    self._render_scene_frame(
                        sc["img"],
                        width,
                        height,
                        sc["kicker"],
                        sc["main"],
                        sc["sub"],
                        sc["is_arabic"],
                        footer=footer_text,
                        watermark=channel_handle,
                        theme=theme,
                        pal=pal,
                        y_bias=y_bias,
                        transparent=True,
                    )
                    broll_filter = (
                        f"[0:v]split[fwd][rev_in];[rev_in]reverse[rev];"
                        f"[fwd][rev]concat=n=2:v=1:a=0,loop=loop=-1:size=32767:start=0,"
                        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                        f"crop={width}:{height},fps={fps},"
                        f"eq=brightness=-0.04:saturation=1.18:contrast=1.06[bg];"
                        f"[1:v]format=rgba[fg];"
                        f"[2:v]format=rgba,scale={sp1_w}:-1[sp1];"
                        f"[3:v]format=rgba,scale={sp2_w}:-1[sp2];"
                        f"[bg][sp1]overlay={m1}:shortest=1[b1];"
                        f"[b1][sp2]overlay={m2}:shortest=1[b2];"
                        f"[b2][fg]overlay=0:0:shortest=1,"
                        f"fade=t=in:st=0:d=0.35,fade=t=out:st={fade_out_start:.2f}:d=0.35,format=yuv420p[v]"
                    )
                    broll_cmd = [
                        "ffmpeg",
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-i",
                        str(surah_clip),
                        "-loop",
                        "1",
                        "-i",
                        str(sc["img"]),
                        "-loop",
                        "1",
                        "-i",
                        str(sprite_paths[0]),
                        "-loop",
                        "1",
                        "-i",
                        str(sprite_paths[1]),
                        "-i",
                        str(sc["mp3"]),
                        "-filter_complex",
                        broll_filter,
                        "-map",
                        "[v]",
                        "-map",
                        "4:a",
                        "-af",
                        audio_filter,
                        "-t",
                        f"{clip_dur:.2f}",
                        "-c:v",
                        codec,
                        *preset_args,
                        "-c:a",
                        "aac",
                        "-b:a",
                        "192k",
                        "-ar",
                        "44100",
                        "-ac",
                        "2",
                        str(sc["clip"]),
                    ]
                    try:
                        subprocess.run(broll_cmd, check=True, timeout=180)
                        rendered_broll = True
                    except Exception as exc:
                        log(
                            f"B-roll scene {idx} failed ({exc}) -> falling back to native."
                        )
                        rendered_broll = False

                if not rendered_broll:
                    self._render_scene_frame(
                        sc["img"],
                        width,
                        height,
                        sc["kicker"],
                        sc["main"],
                        sc["sub"],
                        sc["is_arabic"],
                        footer=footer_text,
                        watermark=channel_handle,
                        theme=theme,
                        pal=pal,
                        y_bias=y_bias,
                        transparent=False,
                    )
                    filter_complex = (
                        f"[0:v]scale={width * 2}:{height * 2},"
                        f"zoompan=z='min(zoom+0.00045,1.06)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps}[bg];"
                        f"[1:v]format=rgba,scale={sp1_w}:-1[sp1];"
                        f"[2:v]format=rgba,scale={sp2_w}:-1[sp2];"
                        f"[bg][sp1]overlay={m1}:shortest=1[tmpv];"
                        f"[tmpv][sp2]overlay={m2}:shortest=1,"
                        f"fade=t=in:st=0:d=0.35,fade=t=out:st={fade_out_start:.2f}:d=0.35,format=yuv420p[v]"
                    )
                    cmd = [
                        "ffmpeg",
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-loop",
                        "1",
                        "-i",
                        str(sc["img"]),
                        "-loop",
                        "1",
                        "-i",
                        str(sprite_paths[0]),
                        "-loop",
                        "1",
                        "-i",
                        str(sprite_paths[1]),
                        "-i",
                        str(sc["mp3"]),
                        "-filter_complex",
                        filter_complex,
                        "-map",
                        "[v]",
                        "-map",
                        "3:a",
                        "-af",
                        audio_filter,
                        "-t",
                        f"{clip_dur:.2f}",
                        "-c:v",
                        codec,
                        *preset_args,
                        "-c:a",
                        "aac",
                        "-b:a",
                        "192k",
                        "-ar",
                        "44100",
                        "-ac",
                        "2",
                        str(sc["clip"]),
                    ]
                    subprocess.run(cmd, check=True, timeout=180)

            concat_txt = tmp_dir / "concat.txt"
            concat_txt.write_text(
                "\n".join(f"file '{sc['clip'].as_posix()}'" for sc in scenes),
                encoding="utf-8",
            )
            log("Joining 1x-speed scenes...")
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(concat_txt),
                    "-c",
                    "copy",
                    "-movflags",
                    "+faststart",
                    str(raw_mp4),
                ],
                check=True,
                timeout=120,
            )

            actual_dur = self._probe_duration(raw_mp4)
            if strict_duration and actual_dur < target_dur - 0.15:
                pad_extra = round(target_dur - actual_dur, 2)
                log(f"Padding outro +{pad_extra:.2f}s at natural 1x speed...")
                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-i",
                        str(raw_mp4),
                        "-vf",
                        f"tpad=stop_mode=clone:stop_duration={pad_extra:.2f}",
                        "-af",
                        f"apad=pad_dur={pad_extra:.2f}",
                        "-t",
                        f"{target_dur:.2f}",
                        "-c:v",
                        codec,
                        *preset_args,
                        "-c:a",
                        "aac",
                        "-b:a",
                        "192k",
                        "-movflags",
                        "+faststart",
                        str(out_mp4),
                    ],
                    check=True,
                    timeout=120,
                )
                return out_mp4, float(target_dur)

            raw_mp4.replace(out_mp4)
            return out_mp4, round(actual_dur, 1)
