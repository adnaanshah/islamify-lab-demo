from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "studio.db"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

HARD_LIMIT_MB = 500
CAP_MB = int(HARD_LIMIT_MB * 0.75)  # 375 MB hard ceiling

# Complete 114 Surahs ordered strictly by verse count (shortest -> longest), then Surah number
ALL_114_SURAHS_BY_LENGTH: List[Tuple[int, str, int]] = [
    (103, "Al-Asr", 3),
    (108, "Al-Kawthar", 3),
    (110, "An-Nasr", 3),
    (106, "Quraysh", 4),
    (112, "Al-Ikhlas", 4),
    (97, "Al-Qadr", 5),
    (105, "Al-Fil", 5),
    (111, "Al-Masad", 5),
    (113, "Al-Falaq", 5),
    (109, "Al-Kafirun", 6),
    (114, "An-Nas", 6),
    (1, "Al-Fatihah", 7),
    (107, "Al-Ma'un", 7),
    (94, "Ash-Sharh", 8),
    (95, "At-Tin", 8),
    (98, "Al-Bayyinah", 8),
    (99, "Az-Zalzalah", 8),
    (102, "At-Takathur", 8),
    (104, "Al-Humazah", 9),
    (100, "Al-Adiyat", 11),
    (101, "Al-Qari'ah", 11),
    (93, "Ad-Duhaa", 11),
    (62, "Al-Jumu'ah", 11),
    (63, "Al-Munafiqun", 11),
    (65, "At-Talaq", 12),
    (66, "At-Tahrim", 12),
    (60, "Al-Mumtahanah", 13),
    (61, "As-Saf", 14),
    (91, "Ash-Shams", 15),
    (86, "At-Tariq", 17),
    (64, "At-Taghabun", 18),
    (73, "Al-Muzzammil", 20),
    (90, "Al-Balad", 20),
    (92, "Al-Layl", 21),
    (87, "Al-A'la", 19),
    (96, "Al-Alaq", 19),
    (82, "Al-Infitar", 19),
    (85, "Al-Buruj", 22),
    (58, "Al-Mujadila", 22),
    (59, "Al-Hashr", 24),
    (84, "Al-Inshiqaq", 25),
    (88, "Al-Ghashiyah", 26),
    (72, "Al-Jinn", 28),
    (71, "Nuh", 28),
    (57, "Al-Hadid", 29),
    (48, "Al-Fath", 29),
    (81, "At-Takwir", 29),
    (32, "As-Sajdah", 30),
    (67, "Al-Mulk", 30),
    (89, "Al-Fajr", 30),
    (76, "Al-Insan", 31),
    (31, "Luqman", 34),
    (45, "Al-Jathiyah", 37),
    (46, "Al-Ahqaf", 35),
    (83, "Al-Mutaffifin", 36),
    (47, "Muhammad", 38),
    (75, "Al-Qiyamah", 40),
    (78, "An-Naba", 40),
    (44, "Ad-Dukhan", 59),
    (49, "Al-Hujurat", 18),
    (50, "Qaf", 45),
    (35, "Fatir", 45),
    (79, "An-Nazi'at", 46),
    (80, "Abasa", 42),
    (13, "Ar-Ra'd", 43),
    (70, "Al-Ma'arij", 44),
    (52, "At-Tur", 49),
    (77, "Al-Mursalat", 50),
    (14, "Ibrahim", 52),
    (68, "Al-Qalam", 52),
    (69, "Al-Haqqah", 52),
    (42, "Ash-Shuraa", 53),
    (74, "Al-Muddaththir", 56),
    (34, "Saba", 54),
    (54, "Al-Qamar", 55),
    (51, "Adh-Dhariyat", 60),
    (30, "Ar-Rum", 60),
    (29, "Al-Ankabut", 69),
    (53, "An-Najm", 62),
    (24, "An-Nur", 64),
    (41, "Fussilat", 54),
    (33, "Al-Ahzab", 73),
    (39, "Az-Zumar", 75),
    (22, "Al-Hajj", 78),
    (55, "Ar-Rahman", 78),
    (25, "Al-Furqan", 77),
    (36, "Ya-Sin", 83),
    (40, "Ghafir", 85),
    (38, "Sad", 88),
    (43, "Az-Zukhruf", 89),
    (27, "An-Naml", 93),
    (28, "Al-Qasas", 88),
    (56, "Al-Waqi'ah", 96),
    (19, "Maryam", 98),
    (15, "Al-Hijr", 99),
    (10, "Yunus", 109),
    (18, "Al-Kahf", 110),
    (17, "Al-Isra", 111),
    (12, "Yusuf", 111),
    (21, "Al-Anbya", 112),
    (23, "Al-Mu'minun", 118),
    (5, "Al-Ma'idah", 120),
    (11, "Hud", 123),
    (16, "An-Nahl", 128),
    (20, "Taha", 135),
    (6, "Al-An'am", 165),
    (4, "An-Nisa", 176),
    (37, "As-Saffat", 182),
    (3, "Ali 'Imran", 200),
    (7, "Al-A'raf", 206),
    (26, "Ash-Shu'ara", 227),
    (2, "Al-Baqarah", 286),
    (8, "Al-Anfal", 75),
    (9, "At-Tawbah", 129),
]
ALL_114_SURAHS_BY_LENGTH.sort(key=lambda x: (x[2], x[0]))


class StudioDBStore:
    """Self-contained SQLite persistence store with 30-day niche history, sprite_registry, render_history, upload_audit, reciter_health, surah_catalog, content_ideas & 375 MB cap."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.available = DB_PATH.exists()
        self.last_error = ""
        self._init_extra_tables()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(DB_PATH), timeout=5.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_extra_tables(self) -> None:
        if not DB_PATH.exists():
            return
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS niche_videos_30d (
                            video_id TEXT PRIMARY KEY,
                            title TEXT NOT NULL,
                            description TEXT,
                            tags_json TEXT,
                            duration_sec INTEGER NOT NULL DEFAULT 0,
                            views INTEGER NOT NULL DEFAULT 0,
                            likes INTEGER NOT NULL DEFAULT 0,
                            query_topic TEXT,
                            upload_date TEXT,
                            week_key TEXT NOT NULL,
                            fetched_utc TEXT NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS ai_topic_dictionary (
                            topic_key TEXT PRIMARY KEY,
                            label TEXT NOT NULL,
                            category TEXT NOT NULL,
                            avg_views REAL NOT NULL DEFAULT 0,
                            sample_count INTEGER NOT NULL DEFAULT 1,
                            surah_hint INTEGER NOT NULL DEFAULT 0,
                            sample_title TEXT,
                            updated_utc TEXT NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS sprite_registry (
                            sprite_key TEXT PRIMARY KEY,
                            file_path TEXT NOT NULL,
                            source TEXT NOT NULL DEFAULT 'wikimedia',
                            use_count INTEGER NOT NULL DEFAULT 0,
                            last_used_utc TEXT
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS theme_palettes (
                            theme_key TEXT PRIMARY KEY,
                            core_rgb TEXT NOT NULL,
                            edge_rgb TEXT NOT NULL,
                            accent_rgb TEXT NOT NULL,
                            text_rgb TEXT NOT NULL,
                            sub_rgb TEXT NOT NULL,
                            style TEXT NOT NULL,
                            use_count INTEGER NOT NULL DEFAULT 0,
                            last_used_utc TEXT
                        )
                        """
                    )
                    cnt = conn.execute(
                        "SELECT COUNT(*) FROM theme_palettes"
                    ).fetchone()[0]
                    if cnt == 0:
                        seed_themes = [
                            (
                                "royal_black_gold",
                                "26,22,14",
                                "6,5,4",
                                "250,210,120",
                                "255,248,225",
                                "235,222,195",
                                "stars",
                            ),
                            (
                                "dawn_gold",
                                "132,92,42",
                                "28,18,10",
                                "255,214,132",
                                "255,255,255",
                                "245,232,210",
                                "arch",
                            ),
                            (
                                "sky_serenity",
                                "42,110,178",
                                "12,28,56",
                                "185,230,255",
                                "255,255,255",
                                "228,242,255",
                                "stars",
                            ),
                            (
                                "emerald_light",
                                "28,130,96",
                                "10,36,28",
                                "232,204,128",
                                "255,255,255",
                                "225,248,238",
                                "lattice",
                            ),
                            (
                                "amber_glow",
                                "152,82,30",
                                "36,16,8",
                                "255,218,142",
                                "255,255,255",
                                "248,230,205",
                                "mosque",
                            ),
                            (
                                "midnight_sapphire",
                                "48,76,152",
                                "10,18,42",
                                "245,214,152",
                                "255,255,255",
                                "226,234,250",
                                "stars",
                            ),
                            (
                                "rose_dusk",
                                "136,62,92",
                                "30,14,24",
                                "255,210,188",
                                "255,255,255",
                                "246,228,234",
                                "arch",
                            ),
                            (
                                "ocean_calm",
                                "26,122,146",
                                "8,30,40",
                                "178,245,250",
                                "255,255,255",
                                "222,246,248",
                                "lattice",
                            ),
                        ]
                        conn.executemany(
                            """
                            INSERT INTO theme_palettes
                                (theme_key, core_rgb, edge_rgb, accent_rgb, text_rgb, sub_rgb, style, use_count, last_used_utc)
                            VALUES (?, ?, ?, ?, ?, ?, ?, 0, NULL)
                            """,
                            seed_themes,
                        )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS surah_catalog (
                            seq_order INTEGER PRIMARY KEY,
                            surah_num INTEGER NOT NULL UNIQUE,
                            surah_name TEXT NOT NULL,
                            total_ayahs INTEGER NOT NULL
                        )
                        """
                    )
                    scnt = conn.execute(
                        "SELECT COUNT(*) FROM surah_catalog"
                    ).fetchone()[0]
                    if scnt < 114:
                        conn.executemany(
                            """
                            INSERT OR REPLACE INTO surah_catalog (seq_order, surah_num, surah_name, total_ayahs)
                            VALUES (?, ?, ?, ?)
                            """,
                            [
                                (i, s_num, s_name, s_tot)
                                for i, (s_num, s_name, s_tot) in enumerate(
                                    ALL_114_SURAHS_BY_LENGTH
                                )
                            ],
                        )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS content_ideas (
                            idea_key TEXT PRIMARY KEY,
                            pillar TEXT NOT NULL,
                            surah INTEGER NOT NULL,
                            ayah INTEGER NOT NULL,
                            title TEXT NOT NULL,
                            arabic TEXT DEFAULT '',
                            english TEXT NOT NULL,
                            source TEXT DEFAULT 'x_ai',
                            use_count INTEGER NOT NULL DEFAULT 0,
                            last_used_utc TEXT,
                            created_utc TEXT NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS render_history (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            combo_key TEXT NOT NULL,
                            theme TEXT NOT NULL,
                            sprites_csv TEXT NOT NULL,
                            voice TEXT NOT NULL,
                            surah_ref TEXT,
                            rendered_utc TEXT NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS upload_audit (
                            video_id TEXT PRIMARY KEY,
                            reciter TEXT NOT NULL,
                            title TEXT NOT NULL,
                            description TEXT,
                            tags_json TEXT,
                            uploaded_utc TEXT NOT NULL,
                            check_after_utc TEXT NOT NULL,
                            status TEXT NOT NULL DEFAULT 'pending',
                            reason TEXT DEFAULT ''
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS reciter_health (
                            reciter_id TEXT PRIMARY KEY,
                            status TEXT NOT NULL DEFAULT 'active',
                            clean_count INTEGER NOT NULL DEFAULT 0,
                            flag_count INTEGER NOT NULL DEFAULT 0,
                            last_reason TEXT DEFAULT '',
                            updated_utc TEXT NOT NULL
                        )
                        """
                    )
                    conn.commit()
                finally:
                    conn.close()
            except Exception as exc:
                self.last_error = str(exc)

    def _enforce_cap(self, conn: sqlite3.Connection) -> float:
        size_mb = (DB_PATH.stat().st_size / (1024 * 1024)) if DB_PATH.exists() else 0.0
        if size_mb >= CAP_MB:
            conn.execute(
                """
                DELETE FROM studio_snapshots
                WHERE id IN (SELECT id FROM studio_snapshots ORDER BY id ASC LIMIT 250)
                """
            )
            conn.commit()
            conn.execute("VACUUM")
            size_mb = (
                (DB_PATH.stat().st_size / (1024 * 1024)) if DB_PATH.exists() else 0.0
            )
        return round(size_mb, 3)

    # ---------------- Full 114-Surah Catalog (Shortest -> Longest) ----------------
    def get_surah_by_seq(self, seq_index: int) -> Tuple[int, str, int]:
        if not DB_PATH.exists():
            return ALL_114_SURAHS_BY_LENGTH[seq_index % len(ALL_114_SURAHS_BY_LENGTH)]
        try:
            conn = self._connect()
            try:
                total = conn.execute("SELECT COUNT(*) FROM surah_catalog").fetchone()[0]
                if not total:
                    return ALL_114_SURAHS_BY_LENGTH[
                        seq_index % len(ALL_114_SURAHS_BY_LENGTH)
                    ]
                row = conn.execute(
                    "SELECT surah_num, surah_name, total_ayahs FROM surah_catalog WHERE seq_order = ?",
                    (seq_index % total,),
                ).fetchone()
            finally:
                conn.close()
            if row:
                return int(row[0]), str(row[1]), int(row[2])
        except Exception:
            pass
        return ALL_114_SURAHS_BY_LENGTH[seq_index % len(ALL_114_SURAHS_BY_LENGTH)]

    def get_surah_catalog_count(self) -> int:
        if not DB_PATH.exists():
            return len(ALL_114_SURAHS_BY_LENGTH)
        try:
            conn = self._connect()
            try:
                return int(
                    conn.execute("SELECT COUNT(*) FROM surah_catalog").fetchone()[0]
                )
            finally:
                conn.close()
        except Exception:
            return len(ALL_114_SURAHS_BY_LENGTH)

    # ---------------- X AI Content Ideas Pool (Quran + Sunnah) ----------------
    def upsert_content_ideas(self, ideas: List[Dict[str, Any]]) -> int:
        if not DB_PATH.exists() or not ideas:
            return 0
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock:
            try:
                conn = self._connect()
                try:
                    for item in ideas:
                        key = str(item.get("idea_key", "")).strip()
                        if not key:
                            continue
                        conn.execute(
                            """
                            INSERT INTO content_ideas
                                (idea_key, pillar, surah, ayah, title, arabic, english, source, use_count, last_used_utc, created_utc)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?)
                            ON CONFLICT(idea_key) DO UPDATE SET
                                title = excluded.title,
                                arabic = COALESCE(NULLIF(excluded.arabic, ''), content_ideas.arabic),
                                english = excluded.english,
                                source = excluded.source
                            """,
                            (
                                key,
                                str(item.get("pillar", "x_ai")),
                                int(item.get("surah", 1)),
                                int(item.get("ayah", 1)),
                                str(item.get("title", "")),
                                str(item.get("arabic", "")),
                                str(item.get("english", "")),
                                str(item.get("source", "x_ai")),
                                now_str,
                            ),
                        )
                    conn.commit()
                    return int(
                        conn.execute("SELECT COUNT(*) FROM content_ideas").fetchone()[0]
                    )
                finally:
                    conn.close()
            except Exception as exc:
                self.last_error = str(exc)
                return 0

    def get_ideas_for_pillar(
        self, pillar: str, exclude_refs: Optional[set] = None, limit: int = 20
    ) -> List[Dict[str, Any]]:
        if not DB_PATH.exists():
            return []
        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT idea_key, pillar, surah, ayah, title, arabic, english, source, use_count
                    FROM content_ideas
                    WHERE pillar = ?
                    ORDER BY COALESCE(last_used_utc, '1970-01-01') ASC, use_count ASC
                    LIMIT ?
                    """,
                    (pillar, limit),
                ).fetchall()
            finally:
                conn.close()
            out = [
                {
                    "idea_key": r[0],
                    "pillar": r[1],
                    "surah": int(r[2]),
                    "ayah": int(r[3]),
                    "title": r[4],
                    "arabic": r[5] or "",
                    "english": r[6],
                    "source": r[7],
                    "use_count": int(r[8]),
                }
                for r in rows
            ]
            if exclude_refs:
                filtered = [
                    x for x in out if f"{x['surah']}:{x['ayah']}" not in exclude_refs
                ]
                if filtered:
                    return filtered
            return out
        except Exception:
            return []

    def mark_idea_used(self, idea_key: str) -> None:
        if not DB_PATH.exists() or not idea_key:
            return
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        "UPDATE content_ideas SET use_count = use_count + 1, last_used_utc = ? WHERE idea_key = ?",
                        (now_str, idea_key),
                    )
                    conn.commit()
                finally:
                    conn.close()
            except Exception as exc:
                self.last_error = str(exc)

    def count_content_ideas(self, pillar: Optional[str] = None) -> int:
        if not DB_PATH.exists():
            return 0
        try:
            conn = self._connect()
            try:
                if pillar:
                    return int(
                        conn.execute(
                            "SELECT COUNT(*) FROM content_ideas WHERE pillar = ?",
                            (pillar,),
                        ).fetchone()[0]
                    )
                return int(
                    conn.execute("SELECT COUNT(*) FROM content_ideas").fetchone()[0]
                )
            finally:
                conn.close()
        except Exception:
            return 0

    # ---------------- Dynamic Sprite Registry ----------------
    def register_sprite(
        self, sprite_key: str, file_path: str, source: str = "wikimedia"
    ) -> None:
        if not DB_PATH.exists():
            return
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO sprite_registry (sprite_key, file_path, source, use_count, last_used_utc)
                        VALUES (?, ?, ?, 0, NULL)
                        ON CONFLICT(sprite_key) DO UPDATE SET
                            file_path = excluded.file_path,
                            source = excluded.source
                        """,
                        (sprite_key, file_path, source),
                    )
                    conn.commit()
                finally:
                    conn.close()
            except Exception as exc:
                self.last_error = str(exc)

    def mark_sprite_used(self, sprite_key: str) -> None:
        if not DB_PATH.exists():
            return
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        "UPDATE sprite_registry SET use_count = use_count + 1, last_used_utc = ? WHERE sprite_key = ?",
                        (now_str, sprite_key),
                    )
                    conn.commit()
                finally:
                    conn.close()
            except Exception as exc:
                self.last_error = str(exc)

    def get_sprites_lru(self, limit: int = 30) -> List[Dict[str, Any]]:
        if not DB_PATH.exists():
            return []
        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT sprite_key, file_path, source, use_count, last_used_utc
                    FROM sprite_registry
                    ORDER BY COALESCE(last_used_utc, '1970-01-01') ASC, use_count ASC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            finally:
                conn.close()
            return [
                {
                    "sprite_key": r[0],
                    "file_path": r[1],
                    "source": r[2],
                    "use_count": int(r[3]),
                    "last_used_utc": r[4],
                }
                for r in rows
            ]
        except Exception:
            return []

    # ---------------- Anti-Repetition Render History ----------------
    def record_render_combo(
        self,
        combo_key: str,
        theme: str,
        sprites_csv: str,
        voice: str,
        surah_ref: str = "",
    ) -> None:
        if not DB_PATH.exists():
            return
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        "INSERT INTO render_history (combo_key, theme, sprites_csv, voice, surah_ref, rendered_utc) VALUES (?, ?, ?, ?, ?, ?)",
                        (combo_key, theme, sprites_csv, voice, surah_ref, now_str),
                    )
                    conn.execute(
                        "DELETE FROM render_history WHERE id NOT IN (SELECT id FROM render_history ORDER BY id DESC LIMIT 200)"
                    )
                    conn.commit()
                finally:
                    conn.close()
            except Exception as exc:
                self.last_error = str(exc)

    def get_recent_render_history(self, limit: int = 12) -> List[Dict[str, Any]]:
        if not DB_PATH.exists():
            return []
        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT combo_key, theme, sprites_csv, voice, surah_ref, rendered_utc FROM render_history ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            finally:
                conn.close()
            return [
                {
                    "combo_key": r[0],
                    "theme": r[1],
                    "sprites_csv": r[2],
                    "voice": r[3],
                    "surah_ref": r[4],
                    "rendered_utc": r[5],
                }
                for r in rows
            ]
        except Exception:
            return []

    # ---------------- Upload Audit & Reciter Health (Cross-Run Loop) ----------------
    def log_upload_audit(
        self,
        video_id: str,
        reciter: str,
        title: str,
        description: str,
        tags: List[str],
        delay_hours: int = 0,
    ) -> None:
        if not DB_PATH.exists() or not video_id:
            return
        now_utc = datetime.now(timezone.utc)
        check_utc = now_utc + timedelta(hours=delay_hours)
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO upload_audit
                            (video_id, reciter, title, description, tags_json, uploaded_utc, check_after_utc, status, reason)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', '')
                        """,
                        (
                            video_id,
                            reciter,
                            title,
                            description[:1000],
                            json.dumps(tags),
                            now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                            check_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        ),
                    )
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO reciter_health
                            (reciter_id, status, clean_count, flag_count, last_reason, updated_utc)
                        VALUES (?, 'active', 0, 0, '', ?)
                        """,
                        (reciter, now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")),
                    )
                    conn.commit()
                finally:
                    conn.close()
            except Exception as exc:
                self.last_error = str(exc)

    def get_due_upload_audits(self) -> List[Dict[str, Any]]:
        if not DB_PATH.exists():
            return []
        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT video_id, reciter, title, check_after_utc FROM upload_audit WHERE status = 'pending' ORDER BY uploaded_utc ASC LIMIT 25"
                ).fetchall()
            finally:
                conn.close()
            return [
                {
                    "video_id": r[0],
                    "reciter": r[1],
                    "title": r[2],
                    "check_after_utc": r[3],
                }
                for r in rows
            ]
        except Exception:
            return []

    def resolve_upload_audit(
        self, video_id: str, reciter: str, is_flagged: bool, reason: str = ""
    ) -> None:
        if not DB_PATH.exists():
            return
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        status = "flagged" if is_flagged else "clean"
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        "UPDATE upload_audit SET status = ?, reason = ? WHERE video_id = ?",
                        (status, reason[:200], video_id),
                    )
                    if is_flagged:
                        conn.execute(
                            "UPDATE reciter_health SET status = 'banned', flag_count = flag_count + 1, last_reason = ?, updated_utc = ? WHERE reciter_id = ?",
                            (reason[:200], now_str, reciter),
                        )
                    else:
                        conn.execute(
                            "UPDATE reciter_health SET clean_count = clean_count + 1, updated_utc = ? WHERE reciter_id = ?",
                            (now_str, reciter),
                        )
                    conn.commit()
                finally:
                    conn.close()
            except Exception as exc:
                self.last_error = str(exc)

    def get_active_reciters(self, fallback_pool: List[str]) -> List[str]:
        if not DB_PATH.exists():
            return fallback_pool
        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT reciter_id, status FROM reciter_health"
                ).fetchall()
            finally:
                conn.close()
            banned = {r[0] for r in rows if r[1] == "banned"}
            active = [r for r in fallback_pool if r not in banned]
            return active if active else fallback_pool
        except Exception:
            return fallback_pool

    # ---------------- Topic Dictionary ----------------
    def upsert_topic_dictionary(self, topics: List[Dict[str, Any]]) -> int:
        if not DB_PATH.exists() or not topics:
            return 0
        now_str = datetime.now(timezone.utc).strftime("%d/%m/%y %H:%M:%S UTC")
        with self._lock:
            try:
                conn = self._connect()
                try:
                    for t in topics:
                        conn.execute(
                            """
                            INSERT INTO ai_topic_dictionary
                                (topic_key, label, category, avg_views, sample_count, surah_hint, sample_title, updated_utc)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(topic_key) DO UPDATE SET
                                label = excluded.label,
                                category = excluded.category,
                                avg_views = excluded.avg_views,
                                sample_count = excluded.sample_count,
                                surah_hint = excluded.surah_hint,
                                sample_title = excluded.sample_title,
                                updated_utc = excluded.updated_utc
                            """,
                            (
                                str(t.get("topic_key", "")),
                                str(t.get("label", "")),
                                str(t.get("category", "quran")),
                                float(t.get("avg_views", 0.0)),
                                int(t.get("sample_count", 1)),
                                int(t.get("surah_hint", 0)),
                                str(t.get("sample_title", ""))[:120],
                                now_str,
                            ),
                        )
                    conn.commit()
                    return int(
                        conn.execute(
                            "SELECT COUNT(*) FROM ai_topic_dictionary"
                        ).fetchone()[0]
                    )
                finally:
                    conn.close()
            except Exception as exc:
                self.last_error = str(exc)
                return 0

    def get_topic_dictionary(self, limit: int = 20) -> List[Dict[str, Any]]:
        if not DB_PATH.exists():
            return []
        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT topic_key, label, category, avg_views, sample_count, surah_hint, sample_title, updated_utc FROM ai_topic_dictionary ORDER BY avg_views DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            finally:
                conn.close()
            return [
                {
                    "topic_key": r[0],
                    "label": r[1],
                    "category": r[2],
                    "avg_views": float(r[3]),
                    "sample_count": int(r[4]),
                    "surah_hint": int(r[5]),
                    "sample_title": r[6] or "",
                    "updated_utc": r[7],
                }
                for r in rows
            ]
        except Exception:
            return []

    def upsert_niche_videos(self, rows: List[Dict[str, Any]], week_key: str) -> int:
        if not DB_PATH.exists() or not rows:
            return 0
        now_utc = datetime.now(timezone.utc)
        now_str = now_utc.strftime("%d/%m/%y %H:%M:%S UTC")
        cutoff_str = (now_utc - timedelta(days=30)).strftime("%d/%m/%y %H:%M:%S UTC")
        with self._lock:
            try:
                conn = self._connect()
                try:
                    for r in rows:
                        conn.execute(
                            """
                            INSERT INTO niche_videos_30d
                                (video_id, title, description, tags_json, duration_sec, views, likes,
                                 query_topic, upload_date, week_key, fetched_utc)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(video_id) DO UPDATE SET
                                title = excluded.title,
                                description = excluded.description,
                                tags_json = excluded.tags_json,
                                duration_sec = excluded.duration_sec,
                                views = excluded.views,
                                likes = excluded.likes,
                                query_topic = excluded.query_topic,
                                upload_date = excluded.upload_date,
                                week_key = excluded.week_key,
                                fetched_utc = excluded.fetched_utc
                            """,
                            (
                                str(r.get("id", "")),
                                str(r.get("title", "")),
                                str(r.get("description", ""))[:1000],
                                str(r.get("tags_json", "[]")),
                                int(r.get("duration_sec", 0)),
                                int(r.get("views", 0)),
                                int(r.get("likes", 0)),
                                str(r.get("query", "")),
                                str(r.get("upload_date", "")),
                                week_key,
                                now_str,
                            ),
                        )
                    conn.execute(
                        "DELETE FROM niche_videos_30d WHERE fetched_utc < ?",
                        (cutoff_str,),
                    )
                    conn.commit()
                    self._enforce_cap(conn)
                    return int(
                        conn.execute(
                            "SELECT COUNT(*) FROM niche_videos_30d"
                        ).fetchone()[0]
                    )
                finally:
                    conn.close()
            except Exception as exc:
                self.last_error = str(exc)
                return 0

    def get_niche_videos_30d(self) -> List[Dict[str, Any]]:
        if not DB_PATH.exists():
            return []
        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT video_id, title, description, tags_json, duration_sec, views, likes, query_topic, upload_date, week_key, fetched_utc FROM niche_videos_30d ORDER BY views DESC"
                ).fetchall()
            finally:
                conn.close()
            return [
                {
                    "id": r[0],
                    "title": r[1],
                    "description": r[2],
                    "tags_json": r[3],
                    "duration_sec": int(r[4]),
                    "views": int(r[5]),
                    "likes": int(r[6]),
                    "query": r[7],
                    "upload_date": r[8],
                    "week_key": r[9],
                    "fetched_utc": r[10],
                }
                for r in rows
            ]
        except Exception:
            return []

    def sync_channel_videos(
        self, videos: List[Dict[str, Any]], stats: Dict[str, Any]
    ) -> None:
        if not DB_PATH.exists() or not videos:
            return
        self.available = True
        now_utc = datetime.now(timezone.utc).strftime("%d/%m/%y %H:%M:%S UTC")
        scheduled_count = sum(1 for v in videos if v.get("is_scheduled"))
        with self._lock:
            try:
                conn = self._connect()
                try:
                    for v in videos:
                        conn.execute(
                            """
                            INSERT INTO channel_videos
                                (video_id, title, privacy, is_scheduled, publish_at_utc, views, likes, updated_utc)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(video_id) DO UPDATE SET
                                title = excluded.title,
                                privacy = excluded.privacy,
                                is_scheduled = excluded.is_scheduled,
                                publish_at_utc = excluded.publish_at_utc,
                                views = excluded.views,
                                likes = excluded.likes,
                                updated_utc = excluded.updated_utc
                            """,
                            (
                                v.get("id", ""),
                                v.get("title", ""),
                                v.get("privacy", "private"),
                                1 if v.get("is_scheduled", False) else 0,
                                v.get("publish_at", "") or v.get("published_at", ""),
                                int(v.get("views", 0)),
                                int(v.get("likes", 0)),
                                now_utc,
                            ),
                        )
                    conn.execute(
                        "INSERT INTO studio_snapshots (captured_utc, subscribers, total_views, public_videos, scheduled_videos) VALUES (?, ?, ?, ?, ?)",
                        (
                            now_utc,
                            int(stats.get("subscribers", 0)),
                            int(stats.get("views", 0)),
                            int(stats.get("videos", 0)),
                            scheduled_count,
                        ),
                    )
                    conn.commit()
                    self._enforce_cap(conn)
                finally:
                    conn.close()
            except Exception as exc:
                self.last_error = str(exc)

    def upsert_rl_model(
        self,
        role: str,
        label: str,
        avg_views: float,
        combined_x: float,
        best_pattern: str,
    ) -> None:
        if not DB_PATH.exists():
            return
        now_utc = datetime.now(timezone.utc).strftime("%d/%m/%y %H:%M:%S UTC")
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO rl_models (model_role, label, avg_views, combined_x_score, best_pattern, updated_utc)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(model_role) DO UPDATE SET
                            label = excluded.label,
                            avg_views = excluded.avg_views,
                            combined_x_score = excluded.combined_x_score,
                            best_pattern = excluded.best_pattern,
                            updated_utc = excluded.updated_utc
                        """,
                        (
                            role,
                            label,
                            float(avg_views),
                            float(combined_x),
                            best_pattern,
                            now_utc,
                        ),
                    )
                    conn.commit()
                    self._enforce_cap(conn)
                finally:
                    conn.close()
            except Exception as exc:
                self.last_error = str(exc)

    def get_themes_lru(self) -> List[Dict[str, Any]]:
        if not DB_PATH.exists():
            return []
        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT theme_key, core_rgb, edge_rgb, accent_rgb, text_rgb, sub_rgb, style
                    FROM theme_palettes
                    ORDER BY COALESCE(last_used_utc, '1970-01-01') ASC, use_count ASC
                    """
                ).fetchall()
            finally:
                conn.close()

            def _rgb(s: str) -> tuple:
                parts = [int(x.strip()) for x in s.split(",")]
                return (parts[0], parts[1], parts[2])

            return [
                {
                    "theme_key": r[0],
                    "core": _rgb(r[1]),
                    "edge": _rgb(r[2]),
                    "accent": _rgb(r[3]),
                    "text": _rgb(r[4]),
                    "sub": _rgb(r[5]),
                    "style": r[6],
                }
                for r in rows
            ]
        except Exception:
            return []

    def mark_theme_used(self, theme_key: str) -> None:
        if not DB_PATH.exists():
            return
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        "UPDATE theme_palettes SET use_count = use_count + 1, last_used_utc = ? WHERE theme_key = ?",
                        (now_str, theme_key),
                    )
                    conn.commit()
                finally:
                    conn.close()
            except Exception as exc:
                self.last_error = str(exc)

    def get_benchmarks(self) -> List[Dict[str, Any]]:
        if not DB_PATH.exists():
            return []
        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT pattern_id, pattern_template, source, weight, avg_outlier_views, outcome, notes FROM niche_benchmarks ORDER BY weight DESC"
                ).fetchall()
            finally:
                conn.close()
            return [
                {
                    "id": r[0],
                    "pattern": r[1],
                    "source": r[2],
                    "weight": float(r[3]),
                    "outlier_views": int(r[4]),
                    "outcome": r[5],
                    "notes": r[6],
                }
                for r in rows
            ]
        except Exception:
            return []

    def get_usage_summary(self) -> str:
        if not DB_PATH.exists():
            return "SQLite DB not initialized (run setup_db.py once)"
        try:
            size_mb = round(DB_PATH.stat().st_size / (1024 * 1024), 3)
            conn = self._connect()
            try:
                v_cnt = conn.execute("SELECT COUNT(*) FROM channel_videos").fetchone()[
                    0
                ]
                b_cnt = conn.execute(
                    "SELECT COUNT(*) FROM niche_benchmarks"
                ).fetchone()[0]
                n_cnt = conn.execute(
                    "SELECT COUNT(*) FROM niche_videos_30d"
                ).fetchone()[0]
                sp_cnt = conn.execute(
                    "SELECT COUNT(*) FROM sprite_registry"
                ).fetchone()[0]
                rh_cnt = conn.execute("SELECT COUNT(*) FROM render_history").fetchone()[
                    0
                ]
                s_cnt = conn.execute(
                    "SELECT COUNT(*) FROM studio_snapshots"
                ).fetchone()[0]
                au_cnt = conn.execute(
                    "SELECT COUNT(*) FROM upload_audit WHERE status = 'pending'"
                ).fetchone()[0]
                ci_cnt = conn.execute("SELECT COUNT(*) FROM content_ideas").fetchone()[
                    0
                ]
            finally:
                conn.close()
            return (
                f"SQLite: {size_mb} MB / {CAP_MB} MB cap [75% of {HARD_LIMIT_MB} MB] | "
                f"Rows: {v_cnt} channel, {n_cnt} niche_30d, {sp_cnt} sprites, {rh_cnt} renders, "
                f"{b_cnt} bench, {s_cnt} snaps, {ci_cnt} ideas, {au_cnt} pending_audits."
            )
        except Exception as exc:
            return f"SQLite status error: {exc}"
