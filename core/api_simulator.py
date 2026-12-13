import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
OUTPUTS_DIR = BASE_DIR / "outputs"
YT_OUTPUTS_DIR = BASE_DIR / "youtube" / "outputs"
ENV_FILE = BASE_DIR / ".env"
SIM_LOG_FILE = DATA_DIR / "api_sim_events.jsonl"

DATA_DIR.mkdir(parents=True, exist_ok=True)
OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
YT_OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)


def is_github_actions() -> bool:
    """True when running inside a GitHub Actions runner."""
    return os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true"


def is_local_simulation() -> bool:
    """True when running in local sandbox simulation mode."""
    return os.environ.get("LOCAL_SIMULATION", "false").strip().lower() in (
        "true",
        "1",
        "yes",
    )


def _load_dotenv_file(path: Path = ENV_FILE) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        key = k.strip()
        val = v.strip().strip('"').strip("'")
        if val.startswith(f"{key}="):
            val = val.split("=", 1)[1].strip()
        values[key] = val
    return values


def get_secret(key: str, default: str = "") -> str:
    """
    Environment-aware secret resolver:
    - On GitHub Actions: reads strictly from os.environ (GitHub Repository Secrets).
    - Locally: checks os.environ first, then falls back to local .env file.
    """
    if is_github_actions():
        val = os.environ.get(key, default).strip()
        return val.split("=", 1)[1].strip() if val.startswith(f"{key}=") else val
    env_val = os.environ.get(key, "").strip()
    if env_val:
        return (
            env_val.split("=", 1)[1].strip()
            if env_val.startswith(f"{key}=")
            else env_val
        )
    return _load_dotenv_file().get(key, default).strip()


# Backwards-compatible alias for older callers
load_env_key = get_secret


def _record_event(service: str, action: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    event = {
        "ts_utc": datetime.now(timezone.utc).isoformat(),
        "env": "github_actions" if is_github_actions() else "local",
        "simulation": is_local_simulation(),
        "service": service,
        "action": action,
        "payload": payload,
    }
    with SIM_LOG_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event) + "\n")
    return event


class GitHubChannel:
    """Adapter for GitHub Contents/Workflows API across master and satellite repos."""

    def __init__(self) -> None:
        self.token = get_secret("GITHUB_TOKEN")
        self.main_repo = get_secret(
            "MAIN_REPO", get_secret("GITHUB_REPO", "adnaanzshah/islamify")
        )
        self.studio_repo = get_secret("STUDIO_REPO", "adnaanzshah/islamify-studio")
        self.reflections_repo = get_secret(
            "REFLECTIONS_REPO", "adnaanshah/islamify-reflections"
        )
        self.repo = self.main_repo

    def status(self) -> Dict[str, Any]:
        return {
            "service": "github",
            "mode": "simulated" if is_local_simulation() or not self.token else "live",
            "main_repo": self.main_repo,
            "studio_repo": self.studio_repo,
            "reflections_repo": self.reflections_repo,
            "has_token": bool(self.token),
        }

    def put_file_event(
        self, path: str, message: str, size_bytes: int = 0, repo: str = ""
    ) -> Dict[str, Any]:
        return _record_event(
            "github",
            "put_file",
            {
                "repo": repo or self.main_repo,
                "path": path,
                "message": message,
                "size_bytes": size_bytes,
            },
        )


class DiscordChannel:
    """Adapter for Discord Webhook notifications."""

    def __init__(self) -> None:
        self.webhook_url = get_secret("DISCORD_WEBHOOK_URL")

    def status(self) -> Dict[str, Any]:
        return {
            "service": "discord",
            "mode": "simulated"
            if is_local_simulation() or not self.webhook_url
            else "live",
            "has_webhook": bool(self.webhook_url),
        }

    def send(self, content: str, trigger: str = "IslamifyLab") -> Dict[str, Any]:
        return _record_event(
            "discord",
            "webhook_send",
            {"trigger": trigger, "length": len(content), "preview": content[:240]},
        )


class KaggleChannel:
    """Adapter for Kaggle GPU B-roll worker dispatch across acc1 and acc2."""

    def __init__(self) -> None:
        self.accounts: Dict[str, Dict[str, str]] = {
            "acc1": {
                "username": get_secret(
                    "KAGGLE_ACC1_USERNAME", get_secret("KAGGLE_USERNAME")
                ),
                "token": get_secret("KAGGLE_ACC1_TOKEN", get_secret("KAGGLE_KEY")),
            },
            "acc2": {
                "username": get_secret("KAGGLE_ACC2_USERNAME"),
                "token": get_secret("KAGGLE_ACC2_TOKEN"),
            },
        }

    def status(self) -> Dict[str, Any]:
        ready = {
            name: bool(acc["username"] and acc["token"])
            for name, acc in self.accounts.items()
        }
        return {
            "service": "kaggle",
            "mode": "simulated"
            if is_local_simulation() or not any(ready.values())
            else "live",
            "accounts": {
                name: {"username": acc["username"], "has_token": bool(acc["token"])}
                for name, acc in self.accounts.items()
            },
        }

    def push_kernel(
        self, kernel_slug: str, prompt_names: List[str], account: str = "acc1"
    ) -> Dict[str, Any]:
        acc = self.accounts.get(account, self.accounts["acc1"])
        return _record_event(
            "kaggle",
            "push_kernel",
            {
                "account": account,
                "username": acc["username"],
                "kernel": kernel_slug,
                "prompts": prompt_names,
            },
        )


class YouTubeChannel:
    """Multi-channel adapter for YouTube Data API v3 (@islamify-ai and @islamify-reflections)."""

    def __init__(self) -> None:
        self.channels: Dict[str, Dict[str, str]] = {
            "studio": {
                "handle": "@islamify-ai",
                "client_secret_json": get_secret(
                    "YT_STUDIO_CLIENT_SECRET_JSON", get_secret("YT_CLIENT_SECRET_JSON")
                ),
                "token_json": get_secret(
                    "YT_STUDIO_TOKEN_JSON", get_secret("YT_TOKEN_JSON")
                ),
            },
            "reflections": {
                "handle": "@islamify-reflections",
                "client_secret_json": get_secret("YT_REFLECTIONS_CLIENT_SECRET_JSON"),
                "token_json": get_secret("YT_REFLECTIONS_TOKEN_JSON"),
            },
        }

    def get_credentials(self, channel: str = "studio") -> Dict[str, str]:
        key = "reflections" if "reflect" in channel.lower() else "studio"
        return self.channels[key]

    def status(self) -> Dict[str, Any]:
        return {
            "service": "youtube_v3",
            "mode": "simulated" if is_local_simulation() else "live",
            "local_queue_count": len(list(YT_OUTPUTS_DIR.glob("*.mp4"))),
            "channels": {
                name: {
                    "handle": ch["handle"],
                    "has_client_secret": bool(ch["client_secret_json"]),
                    "has_oauth_token": bool(ch["token_json"]),
                }
                for name, ch in self.channels.items()
            },
        }

    def upload(
        self,
        title: str,
        file_path: str,
        publish_mode: str = "schedule",
        publish_at_iso: str = "",
        channel: str = "studio",
    ) -> Dict[str, Any]:
        ch = self.get_credentials(channel)
        return _record_event(
            "youtube_v3",
            "upload_video",
            {
                "channel": ch["handle"],
                "title": title,
                "file_path": file_path,
                "publish_mode": publish_mode,
                "publish_at_iso": publish_at_iso,
            },
        )


class GeminiChannel:
    """Adapter for Gemini ideation & prompt generation."""

    def __init__(self) -> None:
        self.api_key = get_secret("GEMINI_API_KEY")

    def status(self) -> Dict[str, Any]:
        return {
            "service": "gemini",
            "mode": "simulated"
            if is_local_simulation() or not self.api_key
            else "live",
            "has_api_key": bool(self.api_key),
        }

    def generate_ideas(self, count: int = 2) -> Dict[str, Any]:
        return _record_event(
            "gemini",
            "generate_ideas",
            {"requested_count": count},
        )


class APISimulatorHub:
    """Unified entry point for all 5 external API channels."""

    def __init__(self) -> None:
        self.github = GitHubChannel()
        self.discord = DiscordChannel()
        self.kaggle = KaggleChannel()
        self.youtube = YouTubeChannel()
        self.gemini = GeminiChannel()

    def status_all(self) -> Dict[str, Any]:
        return {
            "environment": "github_actions" if is_github_actions() else "local",
            "local_simulation": is_local_simulation(),
            "channels": {
                "github": self.github.status(),
                "discord": self.discord.status(),
                "kaggle": self.kaggle.status(),
                "youtube_v3": self.youtube.status(),
                "gemini": self.gemini.status(),
            },
        }


if __name__ == "__main__":
    print(json.dumps(APISimulatorHub().status_all(), indent=2))
