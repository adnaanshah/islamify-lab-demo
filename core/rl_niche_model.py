from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

import joblib
import numpy as np
from sklearn.linear_model import Ridge

from core.data_hub import DataHub, RL_STATE_FILE

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
MODEL_JOBLIB = DATA_DIR / "x_ai_model.joblib"

NICHE_QUERIES = [
    "quran verse meaning shorts",
    "islamic reminder shorts",
    "surah reflection shorts",
    "hadith reminder shorts",
    "dua for peace shorts",
    "quran recitation english translation shorts",
    "prophet muhammad reminder shorts",
    "daily islamic motivation shorts",
    "quran short reminder 2026",
    "islamic shorts for heart peace",
]

NICHE_OUTLIER_PATTERNS: List[Dict[str, Any]] = [
    {
        "id": "meaning_clarity",
        "pattern": "Meaning of {ref} | Surah {name}",
        "weight": 1.45,
        "outcome": "better",
        "reason": "Top clarity hook",
    },
    {
        "id": "question_hook",
        "pattern": "Why {topic}? | Surah {name} ({ref})",
        "weight": 1.38,
        "outcome": "better",
        "reason": "Strong curiosity gap in Shorts",
    },
    {
        "id": "daily_miracle",
        "pattern": "This One Verse in Surah {name} ({ref}) | Daily Reminder",
        "weight": 1.32,
        "outcome": "better",
        "reason": "Outlier in linguistic/miracle videos",
    },
    {
        "id": "peace_comfort",
        "pattern": "When Your Heart Needs Peace | Surah {name} ({ref})",
        "weight": 1.25,
        "outcome": "better",
        "reason": "Emotional comfort performs consistently",
    },
    {
        "id": "generic_label",
        "pattern": "Surah {name} {ref}",
        "weight": 0.65,
        "outcome": "worse",
        "reason": "Too plain; avoid low-CTR bare references",
    },
]

FEATURE_NAMES = [
    "word_count",
    "char_len",
    "has_verse_ref",
    "has_question",
    "has_meaning_kw",
    "has_peace_kw",
    "has_pipe_sep",
    "has_hashtag",
    "is_short",
    "tag_count",
    "desc_len_norm",
    "duration_sec_norm",
]

_VERSE_REF_RE = re.compile(r"\d+:\d+")


class _SilentLogger:
    def debug(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        pass

    def error(self, msg: str) -> None:
        pass


def extract_meta_features(
    title: str, description: str = "", tags_count: int = 0, duration_sec: int = 0
) -> List[float]:
    t = (title or "").strip()
    tl = t.lower()
    return [
        float(len(t.split())),
        float(len(t)),
        1.0 if _VERSE_REF_RE.search(t) else 0.0,
        1.0 if "?" in t or any(k in tl for k in ("why ", "how ", "what ")) else 0.0,
        1.0 if any(k in tl for k in ("meaning", "explained", "translation")) else 0.0,
        1.0
        if any(
            k in tl
            for k in ("peace", "heart", "comfort", "calm", "healing", "mercy", "dua")
        )
        else 0.0,
        1.0 if "|" in t else 0.0,
        1.0 if "#" in t else 0.0,
        1.0 if "#short" in tl or (0 < duration_sec <= 65) else 0.0,
        float(min(30, tags_count)) / 10.0,
        float(min(1000, len(description or ""))) / 250.0,
        float(min(180, duration_sec or 30)) / 60.0,
    ]


def _classify_pattern(title: str) -> Tuple[str, str]:
    tl = (title or "").lower()
    if any(k in tl for k in ("meaning", "explained", "translation")):
        return "meaning_clarity", "Meaning of {ref} | Surah {name}"
    if "?" in title or any(k in tl for k in ("why ", "how ", "what ")):
        return "question_hook", "Why {topic}? | Surah {name} ({ref})"
    if any(
        k in tl
        for k in ("peace", "heart", "comfort", "calm", "healing", "mercy", "dua")
    ):
        return "peace_comfort", "When Your Heart Needs Peace | Surah {name} ({ref})"
    if any(k in tl for k in ("daily", "reminder", "verse", "hadith")):
        return (
            "daily_miracle",
            "This One Verse in Surah {name} ({ref}) | Daily Reminder",
        )
    return "generic_label", "Surah {name} {ref}"


def _parse_upload_date(yyyymmdd: str) -> Optional[datetime]:
    if not yyyymmdd or len(yyyymmdd) != 8:
        return None
    try:
        return datetime.strptime(yyyymmdd, "%Y%m%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _short_title(t: str, limit: int = 58) -> str:
    clean = " ".join((t or "").split()).strip()
    return clean if len(clean) <= limit else clean[: limit - 1].rstrip() + "…"


class WeeklyRLModelManager:
    """
    X AI: Real scikit-learn Ridge Regression persisted via DataHub (data/rl_state.json).
    Zero legacy rl_weekly_model.json / rl_golden_model.json / rl_checkpoint.json files created.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        state = DataHub.load_rl_state()
        self.weekly = state.get("weekly") or self._default_model("Weekly Active")
        self.golden = state.get("golden") or self._default_model("Golden Backup")
        self._checkpoint = state.get("checkpoint") or self._default_checkpoint()
        self.ml_model = self._load_joblib()

        self.training_status = self._checkpoint.get("status", "idle")
        self.progress_pct = int(self._checkpoint.get("progress_pct", 0))
        self.current_job = self._checkpoint.get("current_job", "Standing by")
        self.last_train_note = self._checkpoint.get(
            "last_train_note", "Standing by (auto-trains every Thursday UTC)"
        )
        self.observations = self._checkpoint.get("observations", "")
        self.top_real_examples: List[str] = self._checkpoint.get(
            "top_real_examples", []
        )
        self.weak_real_examples: List[str] = self._checkpoint.get(
            "weak_real_examples", []
        )
        self.winning_tags: List[str] = self._checkpoint.get("winning_tags", [])
        self.last_trained_utc = self._checkpoint.get(
            "last_trained_utc", self.weekly.get("updated_utc", "Never")
        )
        self.last_trained_week_key = self._checkpoint.get("last_trained_week_key", "")
        self._is_running = False

    @staticmethod
    def _default_model(label: str) -> Dict[str, Any]:
        return {
            "label": label,
            "model_file": "rl_state.json",
            "engine": "scikit-learn Ridge + doubled 30d yt-dlp",
            "created_utc": datetime.now(timezone.utc).strftime("%d/%m/%y %H:%M:%S UTC"),
            "updated_utc": "Never",
            "avg_views": 0.0,
            "combined_x_score": 0.0,
            "r2_fit": 0.0,
            "samples_used": 0,
            "web_samples_fetched": 0,
            "best_pattern": NICHE_OUTLIER_PATTERNS[0]["pattern"],
            "avoid_pattern": NICHE_OUTLIER_PATTERNS[-1]["pattern"],
            "feature_weights": {name: 0.0 for name in FEATURE_NAMES},
            "window_label": "Target 96: 50%+ this week / 25%+ last week / rest 30d (no live)",
            "active_cycle": "Applied Fri -> Thu",
        }

    @staticmethod
    def _default_checkpoint() -> Dict[str, Any]:
        return {
            "status": "idle",
            "progress_pct": 0,
            "current_job": "Standing by",
            "last_train_note": "Standing by (auto-trains every Thursday UTC)",
            "observations": "",
            "top_real_examples": [],
            "weak_real_examples": [],
            "winning_tags": [],
            "last_trained_utc": "Never",
            "last_trained_week_key": "",
        }

    @staticmethod
    def _load_joblib() -> Any:
        if MODEL_JOBLIB.exists():
            try:
                return joblib.load(str(MODEL_JOBLIB))
            except Exception:
                return None
        return None

    def _persist_all(self, debug_mode: bool = False) -> None:
        if debug_mode:
            return
        state = DataHub.load_rl_state()
        state["weekly"] = self.weekly
        state["golden"] = self.golden
        state["checkpoint"] = self._checkpoint
        DataHub.save_rl_state(state)

    def _save_checkpoint(self, debug_mode: bool) -> None:
        self._checkpoint = {
            "status": self.training_status,
            "progress_pct": self.progress_pct,
            "current_job": self.current_job,
            "last_train_note": self.last_train_note,
            "observations": self.observations,
            "top_real_examples": self.top_real_examples,
            "weak_real_examples": self.weak_real_examples,
            "winning_tags": self.winning_tags,
            "last_trained_utc": self.last_trained_utc,
            "last_trained_week_key": self.last_trained_week_key,
            "saved_utc": datetime.now(timezone.utc).strftime("%d/%m/%y %H:%M:%S UTC"),
        }
        self._persist_all(debug_mode)

    @staticmethod
    def _window_dates_utc(now_utc: datetime) -> Dict[str, Any]:
        start = now_utc - timedelta(days=7)
        iso_year, iso_week, _ = now_utc.isocalendar()
        return {
            "start_dt": start,
            "start": start.strftime("%d/%m/%y %H:%M:%S UTC"),
            "end": now_utc.strftime("%d/%m/%y %H:%M:%S UTC"),
            "week_key": f"{iso_year}-W{iso_week:02d}",
            "is_thursday": now_utc.weekday() == 3,
        }

    def should_auto_train_thursday(self) -> bool:
        win = self._window_dates_utc(datetime.now(timezone.utc))
        return (
            win["is_thursday"]
            and self.last_trained_week_key != win["week_key"]
            and not self._is_running
        )

    def _set_stage(self, status: str, pct: int, job: str, debug_mode: bool) -> None:
        with self._lock:
            self.training_status = status
            self.progress_pct = max(0, min(100, pct))
            self.current_job = job
            self._save_checkpoint(debug_mode)

    def _fetch_stratified_niche_via_ytdlp(
        self, max_per_query: int = 24, debug_mode: bool = False
    ) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
        counts = {"this_week": 0, "last_week": 0, "older_30d": 0}
        try:
            import yt_dlp
        except ImportError:
            return [], counts

        now_utc = datetime.now(timezone.utc)
        cutoff_7d = now_utc - timedelta(days=7)
        cutoff_14d = now_utc - timedelta(days=14)
        cutoff_30d = now_utc - timedelta(days=30)

        common_opts = {
            "quiet": True,
            "no_warnings": True,
            "ignoreerrors": True,
            "logger": _SilentLogger(),
            "skip_download": True,
            "socket_timeout": 12,
        }
        flat_opts = {**common_opts, "extract_flat": True}

        bucket_this_week: List[Dict[str, Any]] = []
        bucket_last_week: List[Dict[str, Any]] = []
        bucket_older_30d: List[Dict[str, Any]] = []
        seen_ids = set()

        try:
            candidate_ids: List[Tuple[str, str]] = []
            with yt_dlp.YoutubeDL(flat_opts) as ydl:
                for q_idx, q in enumerate(NICHE_QUERIES, 1):
                    pct = 5 + int((q_idx / len(NICHE_QUERIES)) * 15)
                    self._set_stage(
                        "training",
                        pct,
                        f"Stage 1/4: Searching '{q}' ({q_idx}/{len(NICHE_QUERIES)})",
                        debug_mode,
                    )
                    info = ydl.extract_info(
                        f"ytsearch{max_per_query}:{q}", download=False
                    )
                    for entry in (info or {}).get("entries") or []:
                        if not entry:
                            continue
                        if entry.get("live_status") in (
                            "is_live",
                            "is_upcoming",
                            "was_live",
                        ):
                            continue
                        if entry.get("is_live") or entry.get("duration") is None:
                            continue
                        vid_id = str(entry.get("id") or "")
                        if vid_id and vid_id not in seen_ids:
                            seen_ids.add(vid_id)
                            candidate_ids.append((vid_id, q))

            target_slice = candidate_ids[:120]
            with yt_dlp.YoutubeDL(common_opts) as ydl:
                for idx, (vid_id, q) in enumerate(target_slice, 1):
                    if idx % 3 == 0 or idx == len(target_slice):
                        pct = 20 + int((idx / max(1, len(target_slice))) * 45)
                        self._set_stage(
                            "training",
                            pct,
                            f"Stage 2/4: Full metadata {idx}/{len(target_slice)} (live excluded)",
                            debug_mode,
                        )
                    try:
                        info = ydl.extract_info(
                            f"https://www.youtube.com/watch?v={vid_id}", download=False
                        )
                        if not info or info.get("is_live") or info.get("was_live"):
                            continue
                        if info.get("live_status") not in (None, "not_live"):
                            continue
                        duration = int(info.get("duration") or 0)
                        title = str(info.get("title") or "").strip()
                        views = int(info.get("view_count") or 0)
                        if duration <= 0 or not title or views <= 0:
                            continue

                        up_str = str(info.get("upload_date") or "")
                        up_dt = _parse_upload_date(up_str)
                        tags = info.get("tags") or []
                        row = {
                            "id": vid_id,
                            "title": title,
                            "description": str(info.get("description") or "")[:1000],
                            "tags_json": json.dumps(tags[:20]),
                            "tags": tags[:20],
                            "duration_sec": duration,
                            "views": views,
                            "likes": int(info.get("like_count") or 0),
                            "query": q,
                            "upload_date": up_str,
                        }
                        if up_dt and up_dt >= cutoff_7d:
                            bucket_this_week.append(row)
                        elif up_dt and up_dt >= cutoff_14d:
                            bucket_last_week.append(row)
                        elif not up_dt or up_dt >= cutoff_30d:
                            bucket_older_30d.append(row)
                    except Exception:
                        continue
        except Exception:
            pass

        bucket_this_week.sort(key=lambda r: r["views"], reverse=True)
        bucket_last_week.sort(key=lambda r: r["views"], reverse=True)
        bucket_older_30d.sort(key=lambda r: r["views"], reverse=True)

        target_total = 96
        pick_this = bucket_this_week[: max(50, int(target_total * 0.55))]
        pick_last = bucket_last_week[: max(24, int(target_total * 0.27))]
        remaining = max(0, target_total - len(pick_this) - len(pick_last))
        pick_older = (
            bucket_older_30d[:remaining] if remaining > 0 else bucket_older_30d[:12]
        )

        counts["this_week"] = len(pick_this)
        counts["last_week"] = len(pick_last)
        counts["older_30d"] = len(pick_older)
        return pick_this + pick_last + pick_older, counts

    def train_now(
        self,
        videos: List[Dict[str, Any]],
        benchmarks: List[Dict[str, Any]],
        history_30d: Optional[List[Dict[str, Any]]] = None,
        debug_mode: bool = False,
        manual: bool = False,
        on_benchmarks_updated: Optional[Callable[[List[Dict[str, Any]]], None]] = None,
        on_niche_saved: Optional[Callable[[List[Dict[str, Any]], str], int]] = None,
    ) -> Dict[str, Any]:
        now_utc = datetime.now(timezone.utc)
        week_key = self._window_dates_utc(now_utc)["week_key"]

        if not manual and self.last_trained_week_key == week_key:
            with self._lock:
                self.current_job = (
                    f"Already trained for {week_key} — skipping duplicate run"
                )
                return self.status()

        with self._lock:
            if self._is_running:
                return self.status()
            self._is_running = True

        try:
            live_web, b_counts = self._fetch_stratified_niche_via_ytdlp(
                max_per_query=24, debug_mode=debug_mode
            )
            self._set_stage(
                "training",
                72,
                "Stage 3/4: Saving rolling 30d Shorts to SQLite...",
                debug_mode,
            )
            total_30d = len(history_30d or [])
            if live_web and on_niche_saved and not debug_mode:
                try:
                    total_30d = on_niche_saved(live_web, week_key)
                except Exception:
                    pass

            combined_web_map: Dict[str, Dict[str, Any]] = {}
            for r in history_30d or []:
                combined_web_map[r["id"]] = r
            for r in live_web:
                combined_web_map[r["id"]] = r
            all_web = list(combined_web_map.values())

            self._set_stage(
                "training",
                80,
                f"Stage 3/4: Extracting winning topics & tags from {len(all_web)} Shorts...",
                debug_mode,
            )
            sorted_web = sorted(
                all_web, key=lambda r: int(r.get("views", 0)), reverse=True
            )
            top_real = [
                _short_title(f"{w['title']} ({w['views']:,}v)") for w in sorted_web[:2]
            ]
            weak_real = (
                [
                    _short_title(f"{w['title']} ({w['views']:,}v)")
                    for w in sorted_web[-2:]
                ]
                if len(sorted_web) >= 4
                else []
            )

            tag_views: Dict[str, List[int]] = {}
            topic_views: Dict[str, List[int]] = {}
            this_week_views: List[int] = []
            prev_weeks_views: List[int] = []
            for w in all_web:
                vw = int(w.get("views", 0))
                topic_views.setdefault(w.get("query", "general"), []).append(vw)
                (
                    this_week_views
                    if w.get("week_key") == week_key
                    else prev_weeks_views
                ).append(vw)
                try:
                    tags_list = (
                        w.get("tags")
                        if isinstance(w.get("tags"), list)
                        else json.loads(w.get("tags_json") or "[]")
                    )
                except Exception:
                    tags_list = []
                for tg in tags_list[:10]:
                    tl = str(tg).strip().lower()
                    if tl:
                        tag_views.setdefault(tl, []).append(vw)

            top_topics = sorted(
                ((k, sum(v) / max(1, len(v))) for k, v in topic_views.items()),
                key=lambda x: x[1],
                reverse=True,
            )
            best_topic = (
                top_topics[0][0] if top_topics else "quran verse meaning shorts"
            )
            weak_topic = top_topics[-1][0] if len(top_topics) > 1 else "none"
            top_tags_ranked = sorted(
                (
                    (k, sum(v) / max(1, len(v)))
                    for k, v in tag_views.items()
                    if len(v) >= 2
                ),
                key=lambda x: x[1],
                reverse=True,
            )[:6]
            winning_tags = [t[0] for t in top_tags_ranked] or [
                "quran",
                "islam",
                "shorts",
            ]

            if this_week_views and prev_weeks_views:
                tw_avg = sum(this_week_views) / len(this_week_views)
                pw_avg = sum(prev_weeks_views) / len(prev_weeks_views)
                raw_delta = ((tw_avg - pw_avg) / max(1.0, pw_avg)) * 100.0
                delta_pct = round(max(-99.9, min(999.9, raw_delta)), 1)
                wow_note = f"WoW: {delta_pct:+.1f}% vs older 30d history."
            else:
                wow_note = "Baseline 30d history stored."

            self._set_stage(
                "training",
                88,
                f"Stage 3/4: Fitting Ridge on {len(videos)} channel + {len(all_web)} Shorts...",
                debug_mode,
            )

            X_rows: List[List[float]] = []
            y_vals: List[float] = []
            avg_views = (
                round(
                    sum(int(v.get("views", 0)) for v in videos) / max(1, len(videos)), 1
                )
                if videos
                else 250.0
            )
            for v in videos:
                X_rows.append(
                    extract_meta_features(
                        v.get("title", ""), v.get("description", ""), 5, 30
                    )
                )
                y_vals.append(float(np.log1p(max(0, int(v.get("views", 0))))))

            if all_web:
                web_vals = sorted(int(w.get("views", 0)) for w in all_web)
                median_web = float(web_vals[len(web_vals) // 2]) if web_vals else 1.0
                for w in all_web:
                    try:
                        tc = (
                            len(w.get("tags"))
                            if isinstance(w.get("tags"), list)
                            else len(json.loads(w.get("tags_json") or "[]"))
                        )
                    except Exception:
                        tc = 0
                    ratio = max(
                        0.3, min(3.0, float(w.get("views", 0)) / max(1.0, median_web))
                    )
                    X_rows.append(
                        extract_meta_features(
                            w.get("title", ""),
                            w.get("description", ""),
                            tc,
                            int(w.get("duration_sec", 0)),
                        )
                    )
                    y_vals.append(float(np.log1p(avg_views * ratio)))

            X = np.array(X_rows, dtype=float)
            y = np.array(y_vals, dtype=float)
            model = Ridge(alpha=2.0)
            if len(y) >= 2:
                model.fit(X, y)
                r2 = round(float(model.score(X, y)), 3)
                coefs = {
                    FEATURE_NAMES[i]: round(float(model.coef_[i]), 4)
                    for i in range(len(FEATURE_NAMES))
                }
            else:
                r2 = 0.0
                coefs = {name: 0.0 for name in FEATURE_NAMES}

            self._set_stage(
                "training",
                95,
                "Stage 4/4: Scoring patterns & saving model weights...",
                debug_mode,
            )

            updated_benchmarks = list(benchmarks)
            buckets: Dict[str, List[int]] = {}
            templates: Dict[str, str] = {}
            for w in all_web:
                pid, tmpl = _classify_pattern(w.get("title", ""))
                buckets.setdefault(pid, []).append(int(w.get("views", 0)))
                templates[pid] = tmpl
            if buckets:
                overall_avg = sum(v for vals in buckets.values() for v in vals) / max(
                    1, sum(len(vals) for vals in buckets.values())
                )
                for pid, vals in buckets.items():
                    pat_avg = sum(vals) / max(1, len(vals))
                    weight = round(
                        max(0.55, min(1.85, pat_avg / max(1.0, overall_avg))), 2
                    )
                    updated_benchmarks.append(
                        {
                            "id": pid,
                            "pattern": templates[pid],
                            "source": "yt-dlp-30d",
                            "weight": weight,
                            "outlier_views": int(max(vals)),
                            "outcome": "better" if weight >= 1.0 else "worse",
                            "notes": f"30d yt-dlp ({len(vals)} videos, avg {int(pat_avg)} views)",
                        }
                    )
                if on_benchmarks_updated and not debug_mode:
                    try:
                        on_benchmarks_updated(updated_benchmarks)
                    except Exception:
                        pass

            scored = []
            for item in NICHE_OUTLIER_PATTERNS:
                feat = np.array(
                    [extract_meta_features(item["pattern"], "", len(winning_tags), 30)],
                    dtype=float,
                )
                pred = (
                    float(np.expm1(model.predict(feat)[0]))
                    if len(y) >= 2
                    else float(avg_views)
                )
                scored.append((pred, item))
            scored.sort(key=lambda pair: pair[0], reverse=True)
            best_pattern = (
                scored[0][1]["pattern"]
                if scored
                else NICHE_OUTLIER_PATTERNS[0]["pattern"]
            )
            avoid_pattern = (
                scored[-1][1]["pattern"]
                if scored
                else NICHE_OUTLIER_PATTERNS[-1]["pattern"]
            )
            combined_x = round(float(scored[0][0]) if scored else avg_views, 1)

            obs_text = (
                f"Top topic: '{best_topic}' | Weakest: '{weak_topic}' | "
                f"Buckets (0-7d/7-14d/14-30d): {b_counts['this_week']}/{b_counts['last_week']}/{b_counts['older_30d']} | "
                f"Tags: {', '.join(winning_tags[:5])} | {wow_note}"
            )

            with self._lock:
                self.ml_model = model
                self.observations = obs_text
                self.top_real_examples = top_real
                self.weak_real_examples = weak_real
                self.winning_tags = winning_tags
                self.weekly.update(
                    {
                        "engine": "scikit-learn Ridge + doubled 30d yt-dlp",
                        "avg_views": avg_views,
                        "combined_x_score": combined_x,
                        "r2_fit": r2,
                        "samples_used": int(len(y)),
                        "web_samples_fetched": len(live_web),
                        "total_30d_entries": max(len(all_web), total_30d),
                        "best_pattern": best_pattern,
                        "avoid_pattern": avoid_pattern,
                        "winning_tags": winning_tags,
                        "feature_weights": coefs,
                        "updated_utc": now_utc.strftime("%d/%m/%y %H:%M:%S UTC"),
                    }
                )
                promoted = combined_x >= float(self.golden.get("combined_x_score", 0.0))
                if promoted:
                    self.golden = dict(self.weekly)
                    self.golden["label"] = "Golden Backup"

                if not debug_mode:
                    joblib.dump(model, str(MODEL_JOBLIB))

                self.last_trained_utc = now_utc.strftime("%d/%m/%y %H:%M:%S UTC")
                self.last_trained_week_key = week_key
                trigger = "manual override" if manual else "auto Thursday"
                mode_note = " [DEBUG: not saved]" if debug_mode else ""
                self.training_status = "trained"
                self.progress_pct = 100
                self.current_job = (
                    f"Stage 4/4: Complete ({week_key}) — {len(live_web)} fresh / {len(all_web)} total 30d Shorts "
                    f"(0-7d:{b_counts['this_week']} 7-14d:{b_counts['last_week']} 14-30d:{b_counts['older_30d']})"
                )
                self.last_train_note = (
                    f"Trained ({trigger}){mode_note} | X={combined_x} | R2={r2} | "
                    f"Samples={len(y)} (30d={len(all_web)}, fresh={len(live_web)}) | Golden: {'Yes' if promoted else 'No'}"
                )
                self._save_checkpoint(debug_mode)
                return self.status()
        finally:
            with self._lock:
                self._is_running = False

    def evaluate(
        self, videos: List[Dict[str, Any]], debug_mode: bool = False
    ) -> Dict[str, Any]:
        if not videos:
            return self.status()
        with self._lock:
            total_views = sum(int(v.get("views", 0)) for v in videos)
            self.weekly["avg_views"] = round(total_views / max(1, len(videos)), 1)
            self.weekly["updated_utc"] = datetime.now(timezone.utc).strftime(
                "%d/%m/%y %H:%M:%S UTC"
            )
            self._persist_all(debug_mode)
            return self.status()

    def fallback_to_golden(self, debug_mode: bool = False) -> Dict[str, Any]:
        with self._lock:
            self.weekly = dict(self.golden)
            self.weekly["label"] = "Weekly Active (Restored from Golden)"
            self.training_status = "idle"
            self.progress_pct = 100
            self.current_job = "Restored Weekly model from Golden Backup"
            self.last_train_note = "Restored Weekly model from Golden Backup"
            self._save_checkpoint(debug_mode)
            return self.status()

    def get_recommendations(self, benchmarks: List[Dict[str, Any]]) -> Dict[str, Any]:
        do_more = (
            [{"pattern": t} for t in self.top_real_examples]
            if self.top_real_examples
            else [
                {"pattern": b.get("pattern", "")}
                for b in benchmarks
                if b.get("outcome") == "better"
            ][:2]
        )
        avoid = (
            [{"pattern": t} for t in self.weak_real_examples]
            if self.weak_real_examples
            else [{"pattern": "Low-CTR bare references (no hook/meaning)"}]
        )
        return {
            "do_more": do_more,
            "avoid": avoid,
            "best_pattern": self.golden.get(
                "best_pattern", NICHE_OUTLIER_PATTERNS[0]["pattern"]
            ),
            "avoid_pattern": self.golden.get(
                "avoid_pattern", NICHE_OUTLIER_PATTERNS[-1]["pattern"]
            ),
            "winning_tags": self.winning_tags,
            "observations": self.observations,
            "feature_weights": self.weekly.get("feature_weights", {}),
        }

    def status(self) -> Dict[str, Any]:
        with self._lock:
            s_kb = (
                round(RL_STATE_FILE.stat().st_size / 1024, 1)
                if RL_STATE_FILE.exists()
                else 0.0
            )
            j_kb = (
                round(MODEL_JOBLIB.stat().st_size / 1024, 1)
                if MODEL_JOBLIB.exists()
                else 0.0
            )
            return {
                "training_status": self.training_status,
                "progress_pct": self.progress_pct,
                "current_job": self.current_job,
                "last_train_note": self.last_train_note,
                "observations": self.observations,
                "winning_tags": self.winning_tags,
                "last_trained_utc": self.last_trained_utc,
                "last_trained_week_key": self.last_trained_week_key,
                "schedule": "Collect Thu->Wed • Auto-Train Thu • Apply Fri->Thu",
                "weekly": {
                    **self.weekly,
                    "size_kb": s_kb,
                    "path": "data/rl_state.json",
                },
                "golden": {
                    **self.golden,
                    "size_kb": s_kb,
                    "path": "data/rl_state.json",
                },
                "joblib_kb": j_kb,
                "checkpoint_kb": s_kb,
            }
