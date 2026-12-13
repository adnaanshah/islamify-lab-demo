import os
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional, Tuple

from bots.base_bot import LogBus
from bots.topics import TopicStackStore
from core.api_simulator import APISimulatorHub, is_local_simulation
from core.data_hub import DataHub
from core.db_store import StudioDBStore
from core.dsa import ScheduleMinHeap, VideoTrie
from core.gemini_helper import generate_batch_ideas_and_broll_prompts
from core.quran_api import QuranAPI
from core.script_engine import ScriptEngine
from core.seo_engine import SEOEngine
from core.video_engine import OUTPUT_DIR, VideoEngine
from core.youtube_api import YouTubeAPI

BASE_DIR = Path(__file__).resolve().parent.parent
YT_OUTPUTS_DIR = BASE_DIR / "youtube" / "outputs"


class BotManager:
    """Single bridge connecting all bots to core engines, DataHub (/data), SQLite DB, and APISimulatorHub."""

    def __init__(self, log_bus: Optional[LogBus] = None) -> None:
        self.log_bus = log_bus or LogBus()
        self.api_hub = APISimulatorHub()
        self.data_hub = DataHub()
        self.db_store = StudioDBStore()
        self.quran_api = QuranAPI()
        self.script_engine = ScriptEngine()
        self.seo_engine = SEOEngine()
        self.video_engine = VideoEngine()
        self.youtube_api = YouTubeAPI()

        self.video_trie = VideoTrie()
        self.schedule_heap = ScheduleMinHeap()

        self.topic_store = TopicStackStore(
            db_store=self.db_store,
            gemini_fetcher=generate_batch_ideas_and_broll_prompts,
        )

    def fetch_ayahs(
        self, surah: int, start_ayah: int, count: int
    ) -> List[Dict[str, Any]]:
        return self.quran_api.get_ayah_range(surah, start_ayah, count)

    def pick_auto_topic(
        self, rl_pattern: str = "", rl_winning_tags: Optional[List[str]] = None
    ) -> Tuple[int, int, str]:
        return self.topic_store.pick_auto_surah_ayah(
            rl_pattern=rl_pattern, rl_winning_tags=rl_winning_tags
        )

    def get_rl_state(self) -> Dict[str, Any]:
        return self.data_hub.load_rl_state()

    def get_runtime_state(self) -> Dict[str, Any]:
        return self.data_hub.load_runtime_state()

    def record_upload_state(
        self,
        title: str,
        publish_at: str,
        publish_mode: str,
        url: str,
        destination: str,
        timing_ist: str = "",
        status: str = "OK",
        summary: str = "",
    ) -> Dict[str, Any]:
        return self.data_hub.update_last_upload(
            title=title,
            publish_at=publish_at,
            publish_mode=publish_mode,
            url=url,
            destination=destination,
            timing_ist=timing_ist,
            status=status,
            summary=summary,
        )

    def generate_script(
        self, ayah_data: Dict[str, Any], duration: int = 15
    ) -> Dict[str, str]:
        return self.script_engine.generate_narration(ayah_data, duration=duration)

    def build_seo(
        self,
        ayah_data: Dict[str, Any],
        content_type: str = "short",
        custom_title: str = "",
        rl_pattern: str = "",
        rl_avoid_pattern: str = "",
        rl_winning_tags: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        return self.seo_engine.build_metadata(
            ayah_data,
            content_type=content_type,
            custom_title=custom_title,
            rl_pattern=rl_pattern,
            rl_avoid_pattern=rl_avoid_pattern,
            rl_winning_tags=rl_winning_tags,
        )

    def render_post(self, ayah_data: Dict[str, Any], width: int, height: int) -> Path:
        return self.video_engine.render_post_card(
            ayah_data=ayah_data, width=width, height=height
        )

    def render_video(self, **kwargs: Any) -> Tuple[Path, float]:
        kwargs.setdefault("quran_api", self.quran_api)
        return self.video_engine.render_video(**kwargs)

    def deliver_upload(self, task: Dict[str, Any]) -> Dict[str, Any]:
        video_path = Path(task["path"])
        channel = str(task.get("channel", "studio"))
        publish_iso = str(task.get("publish_at_ist") or "")
        mode = str(task.get("mode", "unlisted"))

        if is_local_simulation():
            YT_OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
            dest = YT_OUTPUTS_DIR / video_path.name
            if video_path.exists():
                shutil.move(str(video_path), str(dest))
            self.api_hub.youtube.upload(
                title=task["title"],
                file_path=str(dest),
                publish_mode=mode,
                publish_at_iso=publish_iso,
                channel=channel,
            )
            self.record_upload_state(
                title=task["title"],
                publish_at=publish_iso,
                publish_mode=mode,
                url=str(dest),
                destination="youtube/outputs",
                summary=f"Simulated upload -> youtube/outputs/{dest.name}",
            )
            return {"ok": True, "simulated": True, "url": str(dest), "name": dest.name}

        result = self.youtube_api.upload_video(
            video_path=video_path,
            title=task["title"],
            description=task["description"],
            tags=task.get("tags", []),
            mode=mode,
            publish_at_ist=task.get("publish_at_ist"),
            playlist_title=task.get("playlist_title"),
        )
        if result.get("ok"):
            self.record_upload_state(
                title=task["title"],
                publish_at=publish_iso,
                publish_mode=mode,
                url=result.get("url", ""),
                destination="youtube",
                summary=f"Uploaded live -> {result.get('url', '')}",
            )
        return result

    def sync_channel_state(self) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        if is_local_simulation():
            yt_count = (
                len(list(YT_OUTPUTS_DIR.glob("*.mp4")))
                if YT_OUTPUTS_DIR.exists()
                else 0
            )
            return (
                {
                    "connected": False,
                    "subscribers": 0,
                    "views": 0,
                    "videos": yt_count,
                    "title": "IslamifyLab (Simulated)",
                },
                [],
            )
        return (
            self.youtube_api.get_channel_stats(),
            self.youtube_api.list_videos(max_results=50),
        )

    @staticmethod
    def list_local_outputs() -> List[str]:
        if not OUTPUT_DIR.exists():
            return []
        entries: List[Tuple[float, str]] = []
        with os.scandir(OUTPUT_DIR) as it:
            for entry in it:
                if entry.is_file() and entry.name.lower().endswith((".mp4", ".png")):
                    try:
                        entries.append((entry.stat().st_mtime, entry.name))
                    except OSError:
                        pass
        entries.sort(key=lambda x: x[0], reverse=True)
        return [name for _, name in entries]

    def full_status_snapshot(self) -> Dict[str, Any]:
        return {
            "apis": self.api_hub.status_all(),
            "runtime": self.get_runtime_state(),
            "rl": {
                "weekly_score": self.get_rl_state()
                .get("weekly", {})
                .get("combined_x_score", 0.0),
                "golden_score": self.get_rl_state()
                .get("golden", {})
                .get("combined_x_score", 0.0),
            },
            "db_ideas_count": self.db_store.count_content_ideas(),
            "local_outputs": self.list_local_outputs(),
        }
