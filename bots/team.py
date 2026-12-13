from datetime import datetime, timedelta
from pathlib import Path
from queue import Empty, Queue
import threading
from typing import Any, Dict, List, Optional, Tuple

from bots.base_bot import BaseBot, IST, LogBus, UTC
from bots.bot_manager import BotManager


def _ref(ayah_data: Dict[str, Any]) -> str:
    return ayah_data.get(
        "reference", f"{ayah_data.get('surah', '?')}:{ayah_data.get('ayah', '?')}"
    )


class ScoutBot(BaseBot):
    """Researcher: fetches authenticated Quran ayahs via BotManager."""

    def __init__(self, manager: BotManager) -> None:
        super().__init__("ScoutBot", "Researcher", manager.log_bus, poll_interval=1.5)
        self.manager = manager
        self.jobs: Queue[Dict[str, Any]] = Queue()

    def enqueue_job(self, surah: int, start_ayah: int, count: int = 1) -> None:
        self.jobs.put(
            {"surah": int(surah), "start_ayah": int(start_ayah), "count": int(count)}
        )
        self.set_state(
            "queued", f"Queued Surah {surah}:{start_ayah} (+{count})", self.jobs.qsize()
        )
        self.wake()

    def fetch_batch(
        self, surah: int, start_ayah: int, count: int
    ) -> List[Dict[str, Any]]:
        self.set_state(
            "working", f"Fetching Surah {surah}:{start_ayah} (+{count})", count
        )
        items = self.manager.fetch_ayahs(surah, start_ayah, count)
        self.processed_count += len(items)
        self.set_state(
            "idle",
            f"Fetched {len(items)} ayah(s) from Surah {surah}",
            self.jobs.qsize(),
        )
        self.log(
            f"Scouted {len(items)} authentic ayah(s) starting at {surah}:{start_ayah}."
        )
        return items

    def tick(self) -> None:
        try:
            job = self.jobs.get_nowait()
        except Empty:
            return
        self.fetch_batch(job["surah"], job["start_ayah"], job["count"])


class ScriptBot(BaseBot):
    """Writer: structures peaceful narration via BotManager."""

    def __init__(self, manager: BotManager) -> None:
        super().__init__("ScriptBot", "Writer", manager.log_bus, poll_interval=1.5)
        self.manager = manager

    def build_script(
        self, ayah_data: Dict[str, Any], duration: int = 15
    ) -> Dict[str, Any]:
        ref = _ref(ayah_data)
        self.set_state("working", f"Drafting script for {ref}", 1)
        generated = self.manager.generate_script(ayah_data, duration=duration)
        self.processed_count += 1
        self.set_state("idle", f"Script ready ({generated['source']}) for {ref}", 0)
        return {
            "reference": ref,
            "intro_text": generated["intro_text"],
            "english_text": generated["english_text"],
            "prompt": generated["prompt"],
            "source": generated["source"],
        }


class SEOBot(BaseBot):
    """Optimizer: generates VidIQ-style metadata & score via BotManager."""

    def __init__(self, manager: BotManager) -> None:
        super().__init__("SEOBot", "Optimizer", manager.log_bus, poll_interval=1.5)
        self.manager = manager

    def optimize(
        self,
        ayah_data: Dict[str, Any],
        content_type: str = "short",
        custom_title: str = "",
        rl_pattern: str = "",
        rl_avoid_pattern: str = "",
        rl_winning_tags: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        ref = _ref(ayah_data)
        self.set_state("working", f"Scoring SEO for {ref}", 1)
        meta = self.manager.build_seo(
            ayah_data,
            content_type=content_type,
            custom_title=custom_title,
            rl_pattern=rl_pattern,
            rl_avoid_pattern=rl_avoid_pattern,
            rl_winning_tags=rl_winning_tags,
        )
        self.processed_count += 1
        self.set_state("idle", f"SEO {meta['seo_score']}/100 for {ref}", 0)
        return meta


class UploadBot(BaseBot):
    """Channel Manager: routes uploads via BotManager (live YouTube or local youtube/outputs/)."""

    def __init__(self, manager: BotManager) -> None:
        super().__init__(
            "UploadBot", "Channel Manager", manager.log_bus, poll_interval=2.0
        )
        self.manager = manager
        self.queue: Queue[Dict[str, Any]] = Queue()

    def enqueue_upload(self, task: Dict[str, Any]) -> None:
        self.queue.put(task)
        self.set_state(
            "queued",
            f"Queued upload: {task.get('title', 'Video')[:32]}",
            self.queue.qsize(),
        )
        self.wake()

    def tick(self) -> None:
        try:
            task = self.queue.get_nowait()
        except Empty:
            if self.status != "idle":
                self.set_state("idle", self.last_action, 0)
            return

        remaining = self.queue.qsize()
        title = task["title"]
        mode = task.get("mode", "unlisted")
        publish_dt = task.get("publish_at_ist")

        self.set_state("working", f"Uploading: {title[:32]}", remaining + 1)
        result = self.manager.deliver_upload(task)
        if result.get("ok"):
            self.processed_count += 1
            if result.get("simulated"):
                self.log(
                    f"[SIM] Delivered to youtube/outputs/{result.get('name')} (mode={mode})",
                    level="success",
                )
                self.set_state("idle", f"[SIM] Queued {result.get('name')}", remaining)
            else:
                msg = f"Uploaded OK -> {result.get('url', '')}"
                if mode == "schedule" and publish_dt:
                    msg += (
                        f" (Scheduled "
                        f"{publish_dt.astimezone(UTC).strftime('%d/%m/%y %H:%M:%S UTC')})"
                    )
                self.log(msg, level="success")
                self.set_state("idle", f"Uploaded {title[:28]}", remaining)
        else:
            err = str(result.get("error", "Unknown error"))
            self.log(f"Upload failed for '{title}': {err}", level="error")
            self.set_state("error", f"Failed: {err[:40]}", remaining)


class RenderBot(BaseBot):
    """Video Editor: renders batch queues (1-50 videos) using DB-backed topics from BotManager."""

    def __init__(
        self,
        manager: BotManager,
        scout_bot: ScoutBot,
        script_bot: ScriptBot,
        seo_bot: SEOBot,
        upload_bot: UploadBot,
    ) -> None:
        super().__init__(
            "RenderBot", "Video Editor", manager.log_bus, poll_interval=1.0
        )
        self.manager = manager
        self.scout_bot = scout_bot
        self.script_bot = script_bot
        self.seo_bot = seo_bot
        self.upload_bot = upload_bot
        self.queue: Queue[Dict[str, Any]] = Queue()
        self.last_preview: Optional[Dict[str, Any]] = None
        self._preview_lock = threading.Lock()

    def _pick_auto_surah_ayah(
        self, rl_pattern: str, rl_winning_tags: List[str]
    ) -> Tuple[int, int, str]:
        return self.manager.pick_auto_topic(rl_pattern, rl_winning_tags)

    def enqueue_batch(self, config: Dict[str, Any]) -> Dict[str, Any]:
        generation_mode = str(config.get("generation_mode", "manual")).lower()
        rl_pattern = str(config.get("rl_pattern", "") or "")
        rl_avoid_pattern = str(config.get("rl_avoid_pattern", "") or "")
        rl_winning_tags = list(config.get("rl_winning_tags") or [])

        count = max(1, min(50, int(config.get("count", 1))))
        picked_reason = ""
        if generation_mode == "auto":
            surah, start_ayah, picked_reason = self._pick_auto_surah_ayah(
                rl_pattern, rl_winning_tags
            )
            custom_title = ""
            self.log(
                f"X AI / DB Auto-Pick selected Surah {surah}:{start_ayah} ({picked_reason}).",
                level="info",
            )
        else:
            surah = int(config["surah"])
            start_ayah = int(config["start_ayah"])
            custom_title = config.get("custom_title", "") if count == 1 else ""

        content_type = config.get("content_type", "short")
        width = int(config.get("width", 1080))
        height = int(config.get("height", 1920))
        duration = max(10, int(config.get("duration", 15)))
        strict_duration = bool(config.get("strict_duration", True))
        voice = config.get("voice", "random")
        reciter = config.get("reciter", "ar.shaatree")
        video_mode = str(config.get("video_mode", "hybrid")).strip().lower()
        upload_mode = config.get("upload_mode", "schedule")
        gap_minutes = max(0, int(config.get("gap_minutes", 60)))
        start_utc_str = config.get("start_ist", "")
        auto_upload = bool(config.get("auto_upload", False))

        base_dt: Optional[datetime] = None
        now_utc = datetime.now(UTC)
        if auto_upload and upload_mode == "schedule":
            if start_utc_str:
                try:
                    parsed_utc = datetime.fromisoformat(start_utc_str).replace(
                        tzinfo=UTC
                    )
                except ValueError:
                    parsed_utc = now_utc + timedelta(minutes=30)
            else:
                parsed_utc = now_utc + timedelta(minutes=30)

            if parsed_utc <= now_utc + timedelta(minutes=5):
                parsed_utc = now_utc + timedelta(minutes=15)
                self.log(
                    f"Schedule time was in the past; auto-bumped to "
                    f"{parsed_utc.strftime('%d/%m/%y %H:%M:%S UTC')}.",
                    level="warning",
                )
            base_dt = parsed_utc.astimezone(IST)

        ayahs = self.scout_bot.fetch_batch(surah, start_ayah, count)
        for idx, ayah_data in enumerate(ayahs):
            publish_dt = (
                (base_dt + timedelta(minutes=gap_minutes * idx)) if base_dt else None
            )
            self.queue.put(
                {
                    "ayah_data": ayah_data,
                    "content_type": content_type,
                    "width": width,
                    "height": height,
                    "duration": duration,
                    "strict_duration": strict_duration,
                    "voice": voice,
                    "reciter": reciter,
                    "video_mode": video_mode,
                    "upload_mode": upload_mode,
                    "publish_at_ist": publish_dt,
                    "custom_title": custom_title,
                    "auto_upload": auto_upload,
                    "rl_pattern": rl_pattern,
                    "rl_avoid_pattern": rl_avoid_pattern,
                    "rl_winning_tags": rl_winning_tags,
                }
            )

        self.set_state("queued", f"Queued {len(ayahs)} item(s)", self.queue.qsize())
        self.log(
            f"Batch queued ({generation_mode.upper()} | {video_mode}): "
            f"{len(ayahs)} {content_type}(s) starting Surah {surah}:{start_ayah}."
        )
        self.wake()
        return {
            "queued": len(ayahs),
            "first_ref": ayahs[0]["reference"] if ayahs else "",
            "generation_mode": generation_mode,
            "picked_reason": picked_reason,
        }

    def get_last_preview(self) -> Optional[Dict[str, Any]]:
        with self._preview_lock:
            return dict(self.last_preview) if self.last_preview else None

    def tick(self) -> None:
        try:
            job = self.queue.get_nowait()
        except Empty:
            if self.status == "working":
                self.set_state("idle", self.last_action, 0)
            return

        remaining = self.queue.qsize()
        ayah_data = job["ayah_data"]
        ref = ayah_data["reference"]
        ctype = job["content_type"]

        self.set_state("working", f"Rendering {ctype} {ref}", remaining + 1)
        script = self.script_bot.build_script(ayah_data, duration=job["duration"])
        seo_meta = self.seo_bot.optimize(
            ayah_data,
            content_type=ctype,
            custom_title=job.get("custom_title", ""),
            rl_pattern=job.get("rl_pattern", ""),
            rl_avoid_pattern=job.get("rl_avoid_pattern", ""),
            rl_winning_tags=job.get("rl_winning_tags", []),
        )

        if ctype == "post":
            out_path = self.manager.render_post(
                ayah_data=ayah_data, width=job["width"], height=job["height"]
            )
            dur = 0.0
            self.log(f"Rendered Post Card {out_path.name}", level="success")
        else:
            out_path, dur = self.manager.render_video(
                ayah_data=ayah_data,
                content_type=ctype,
                width=job["width"],
                height=job["height"],
                target_duration=job["duration"],
                strict_duration=job["strict_duration"],
                voice=job["voice"],
                reciter=job["reciter"],
                intro_text=script["intro_text"],
                english_text=script["english_text"],
                extra_sprite_topics=job.get("rl_winning_tags", []),
                video_mode=job.get("video_mode", "hybrid"),
                progress_cb=lambda msg: self.set_state("working", msg, remaining + 1),
            )
            self.log(f"Rendered {out_path.name} ({dur}s)", level="success")

        preview_obj = {
            "filename": out_path.name,
            "media_type": "image" if ctype == "post" else "video",
            "url": f"/outputs/{out_path.name}",
            "duration": dur,
            "title": seo_meta["title"],
            "description": seo_meta["description"],
            "tags": seo_meta["tags"],
            "seo_score": seo_meta["seo_score"],
            "notes": seo_meta["notes"],
            "reference": ref,
            "surah_name": ayah_data["surah_name"],
        }
        with self._preview_lock:
            self.last_preview = preview_obj

        self.processed_count += 1
        self.set_state("idle", f"Done {out_path.name}", remaining)

        if job.get("auto_upload") and ctype != "post":
            self.upload_bot.enqueue_upload(
                {
                    "path": str(out_path),
                    "title": seo_meta["title"],
                    "description": seo_meta["description"],
                    "tags": seo_meta["tags"],
                    "mode": job["upload_mode"],
                    "publish_at_ist": job.get("publish_at_ist"),
                    "playlist_title": f"Surah {ayah_data['surah_name']} — Islamify",
                }
            )


class SyncBot(BaseBot):
    """Analyst: syncs stats, YouTube list, Trie & future-only MinHeap via BotManager."""

    def __init__(self, manager: BotManager) -> None:
        super().__init__("SyncBot", "Analyst", manager.log_bus, poll_interval=45.0)
        self.manager = manager
        self._lock = threading.Lock()
        self.stats: Dict[str, Any] = {
            "connected": False,
            "subscribers": 0,
            "views": 0,
            "videos": 0,
            "title": "Islamify",
        }
        self.videos: List[Dict[str, Any]] = []
        self.last_sync_utc: str = "Never"

    def sync_now(self) -> Dict[str, Any]:
        self.set_state("working", "Syncing YouTube & local renders...", 1)
        now_utc = datetime.now(UTC)
        stats, videos = self.manager.sync_channel_state()

        self.manager.schedule_heap.clear()
        for v in videos:
            if v.get("is_scheduled") and v.get("publish_at"):
                try:
                    dt = datetime.fromisoformat(v["publish_at"].replace("Z", "+00:00"))
                    if dt > now_utc:
                        self.manager.schedule_heap.push(dt.timestamp(), v["id"], v)
                except ValueError:
                    pass

        trie_items: List[Dict[str, Any]] = [
            {
                "id": v["id"],
                "title": v["title"],
                "source": "youtube",
                "url": v["url"],
                "status": "scheduled"
                if v.get("is_scheduled")
                else v.get("privacy", ""),
            }
            for v in videos
        ]
        for fname in self.manager.list_local_outputs():
            trie_items.append(
                {
                    "id": fname,
                    "title": fname,
                    "source": "local",
                    "url": f"/outputs/{fname}",
                    "status": "local",
                }
            )
        self.manager.video_trie.bulk_load(trie_items)

        with self._lock:
            self.stats = stats
            self.videos = videos
            self.last_sync_utc = now_utc.strftime("%H:%M:%S UTC")

        self.processed_count += 1
        self.set_state("idle", f"Synced ({len(videos)} YT videos)", 0)
        return self.get_cached_state()

    def get_cached_state(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "stats": dict(self.stats),
                "videos": list(self.videos),
                "next_up": self.manager.schedule_heap.peek(),
                "last_sync_utc": self.last_sync_utc,
            }

    def tick(self) -> None:
        self.sync_now()


class StudioOrchestrator:
    """Master orchestrator connecting BotManager, all 6 bots, and backwards-compatible attributes."""

    def __init__(self) -> None:
        self.manager = BotManager()

        # Backwards-compatible aliases used by cloud_runner.py and external callers
        self.log_bus = self.manager.log_bus
        self.quran_api = self.manager.quran_api
        self.script_engine = self.manager.script_engine
        self.seo_engine = self.manager.seo_engine
        self.video_engine = self.manager.video_engine
        self.youtube_api = self.manager.youtube_api
        self.video_trie = self.manager.video_trie
        self.schedule_heap = self.manager.schedule_heap

        self.scout_bot = ScoutBot(self.manager)
        self.script_bot = ScriptBot(self.manager)
        self.seo_bot = SEOBot(self.manager)
        self.upload_bot = UploadBot(self.manager)
        self.render_bot = RenderBot(
            manager=self.manager,
            scout_bot=self.scout_bot,
            script_bot=self.script_bot,
            seo_bot=self.seo_bot,
            upload_bot=self.upload_bot,
        )
        self.sync_bot = SyncBot(self.manager)

        self.all_bots: List[BaseBot] = [
            self.scout_bot,
            self.script_bot,
            self.render_bot,
            self.seo_bot,
            self.upload_bot,
            self.sync_bot,
        ]

    def start_all(self) -> None:
        try:
            self.sync_bot.sync_now()
        except Exception:
            pass
        for bot in self.all_bots:
            if not bot.is_alive():
                bot.start()

    def stop_all(self, timeout: float = 2.0) -> None:
        for bot in self.all_bots:
            bot.stop()
        for bot in self.all_bots:
            if bot.is_alive():
                bot.join(timeout=timeout)

    def get_team_snapshot(self) -> List[Dict[str, Any]]:
        return [bot.snapshot() for bot in self.all_bots]
