import random
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.db_store import StudioDBStore

DEFAULT_MAX_STACK_SIZE = 120


class TopicStackStore:
    """SQLite-backed bounded topic stack scored by X AI and replenished by Gemini."""

    def __init__(
        self,
        db_store: StudioDBStore,
        max_stack_size: int = DEFAULT_MAX_STACK_SIZE,
        gemini_fetcher: Optional[Callable[[], Dict[str, Any]]] = None,
    ) -> None:
        self.db_store = db_store
        self.max_stack_size = max(10, int(max_stack_size))
        self.gemini_fetcher = gemini_fetcher

    def _enforce_stack_cap(self) -> int:
        """Pop the oldest entries when content_ideas exceeds max_stack_size."""
        if not self.db_store.available:
            return 0
        try:
            conn = self.db_store._connect()
            try:
                total = int(
                    conn.execute("SELECT COUNT(*) FROM content_ideas").fetchone()[0]
                )
                overflow = total - self.max_stack_size
                if overflow <= 0:
                    return 0
                conn.execute(
                    """
                    DELETE FROM content_ideas
                    WHERE idea_key IN (
                        SELECT idea_key FROM content_ideas
                        ORDER BY created_utc ASC, COALESCE(last_used_utc, '1970-01-01') ASC
                        LIMIT ?
                    )
                    """,
                    (overflow,),
                )
                conn.commit()
                return overflow
            finally:
                conn.close()
        except Exception:
            return 0

    def push_topic(
        self,
        topic_key: str,
        title: str,
        surah: int,
        ayah: int = 1,
        english: str = "",
        pillar: str = "x_ai",
        source: str = "x_ai",
        score: float = 0.0,
    ) -> None:
        """Insert or update a topic in SQLite, then enforce FIFO cap."""
        self.db_store.upsert_content_ideas(
            [
                {
                    "idea_key": topic_key,
                    "pillar": pillar,
                    "surah": max(1, min(114, int(surah))),
                    "ayah": max(1, int(ayah)),
                    "title": title.strip(),
                    "arabic": "",
                    "english": (english or title).strip(),
                    "source": source,
                }
            ]
        )
        if score > 0:
            self.db_store.upsert_topic_dictionary(
                [
                    {
                        "topic_key": topic_key,
                        "label": title.strip(),
                        "category": "sunnah" if pillar == "sunnah" else "quran",
                        "avg_views": float(score),
                        "sample_count": 1,
                        "surah_hint": max(1, min(114, int(surah))),
                        "sample_title": (english or title).strip(),
                    }
                ]
            )
        self._enforce_stack_cap()

    def replenish_from_gemini(self) -> int:
        """Ask Gemini for fresh topics (when configured) and push them into SQLite."""
        if self.gemini_fetcher is None:
            return 0
        try:
            res = self.gemini_fetcher() or {}
            if not res.get("ok"):
                return 0
            added = int(res.get("added_ideas", 0))
            self._enforce_stack_cap()
            return added
        except Exception:
            return 0

    def _get_scored_db_topics(self, limit: int = 25) -> List[Dict[str, Any]]:
        """Read X AI scored topics directly from ai_topic_dictionary (highest score first)."""
        rows = self.db_store.get_topic_dictionary(limit=limit)
        if rows:
            return rows
        # Fallback to content_ideas pool (already synced from Gemini / X AI)
        ideas = self.db_store.get_ideas_for_pillar("x_ai", limit=limit)
        return [
            {
                "topic_key": i["idea_key"],
                "label": i["title"],
                "avg_views": 0.0,
                "surah_hint": i["surah"],
                "ayah_hint": i["ayah"],
                "sample_title": i["english"],
            }
            for i in ideas
        ]

    def pick_auto_surah_ayah(
        self,
        rl_pattern: str = "",
        rl_winning_tags: Optional[List[str]] = None,
        allow_gemini_replenish: bool = True,
    ) -> Tuple[int, int, str]:
        """Choose the best (surah, ayah, reason) strictly from SQLite (X AI score -> Gemini)."""
        candidates = self._get_scored_db_topics(limit=25)
        if not candidates and allow_gemini_replenish:
            self.replenish_from_gemini()
            candidates = self._get_scored_db_topics(limit=25)

        hint_words = set(
            re.findall(
                r"[a-z]{3,}",
                f"{rl_pattern} {' '.join(rl_winning_tags or [])}".lower(),
            )
        )

        if candidates:
            # Rank by X AI score (avg_views) + keyword match boost
            def _rank(row: Dict[str, Any]) -> float:
                label_words = set(
                    re.findall(r"[a-z]{3,}", str(row.get("label", "")).lower())
                )
                overlap = len(hint_words & label_words)
                return float(row.get("avg_views", 0.0)) + (overlap * 50.0)

            candidates.sort(key=_rank, reverse=True)
            chosen = random.choice(candidates[: max(1, min(3, len(candidates)))])
            s_hint = int(chosen.get("surah_hint") or 0)
            if 1 <= s_hint <= 114:
                s_num = s_hint
            else:
                s_num, _, _ = self.db_store.get_surah_by_seq(
                    random.randint(
                        0, max(0, self.db_store.get_surah_catalog_count() - 1)
                    )
                )
            a_num = int(chosen.get("ayah_hint") or 1)
            reason = f"DB:{chosen.get('label', 'topic')} (score={chosen.get('avg_views', 0.0)})"
            self.db_store.mark_idea_used(str(chosen.get("topic_key", "")))
            return s_num, max(1, a_num), reason

        # Ultimate fallback only if DB is completely empty: pick from 114-Surah catalog in SQLite
        total_surahs = max(1, self.db_store.get_surah_catalog_count())
        s_num, s_name, s_total = self.db_store.get_surah_by_seq(
            random.randint(0, total_surahs - 1)
        )
        a_num = random.randint(1, max(1, min(10, s_total)))
        now_tag = datetime.now(timezone.utc).strftime("%Y%m%d")
        return s_num, a_num, f"Catalog fallback: Surah {s_name} ({now_tag})"
