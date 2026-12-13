import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

RL_STATE_FILE = DATA_DIR / "rl_state.json"
RUNTIME_STATE_FILE = DATA_DIR / "runtime_state.json"

_LOCK = threading.RLock()


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(path)


def _read_json(path: Path, default: Dict[str, Any]) -> Dict[str, Any]:
    if not path.exists():
        return dict(default)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else dict(default)
    except Exception:
        return dict(default)


class DataHub:
    """Thread-safe atomic manager for consolidated /data state files."""

    @staticmethod
    def load_rl_state() -> Dict[str, Any]:
        with _LOCK:
            return _read_json(
                RL_STATE_FILE,
                {
                    "schema_version": 2,
                    "active_cycle": "Applied Fri -> Thu",
                    "weekly": {},
                    "golden": {},
                },
            )

    @staticmethod
    def save_rl_state(state: Dict[str, Any]) -> None:
        with _LOCK:
            state["schema_version"] = 2
            _atomic_write_json(RL_STATE_FILE, state)

    @staticmethod
    def update_rl_model(role: str, model_data: Dict[str, Any]) -> Dict[str, Any]:
        """Atomically update either 'weekly' or 'golden' inside rl_state.json."""
        key = "golden" if "gold" in role.lower() else "weekly"
        with _LOCK:
            state = DataHub.load_rl_state()
            state[key] = model_data
            if model_data.get("active_cycle"):
                state["active_cycle"] = model_data["active_cycle"]
            if model_data.get("window_label"):
                state["window_label"] = model_data["window_label"]
            DataHub.save_rl_state(state)
            return state

    @staticmethod
    def load_runtime_state() -> Dict[str, Any]:
        with _LOCK:
            return _read_json(
                RUNTIME_STATE_FILE,
                {
                    "schema_version": 2,
                    "last_updated_utc": datetime.now(timezone.utc).strftime(
                        "%Y-%m-%d %H:%M UTC"
                    ),
                    "last_upload": {},
                    "sections": {},
                    "buffer": {},
                    "quotas": {},
                },
            )

    @staticmethod
    def save_runtime_state(state: Dict[str, Any]) -> None:
        with _LOCK:
            state["schema_version"] = 2
            state["last_updated_utc"] = datetime.now(timezone.utc).strftime(
                "%Y-%m-%d %H:%M UTC"
            )
            _atomic_write_json(RUNTIME_STATE_FILE, state)

    @staticmethod
    def update_section(
        section: str,
        status: str,
        summary: str,
        note: str = "",
        last_upload: Optional[Dict[str, Any]] = None,
        buffer: Optional[Dict[str, Any]] = None,
        quotas: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        with _LOCK:
            state = DataHub.load_runtime_state()
            state.setdefault("sections", {})[section] = {
                "status": status.upper(),
                "summary": summary.strip(),
                "note": note.strip(),
                "updated_utc": now_iso,
            }
            if last_upload is not None:
                state["last_upload"] = last_upload
            if buffer is not None:
                state["buffer"] = buffer
            if quotas is not None:
                state["quotas"] = quotas
            state["last_updated_utc"] = now_iso
            state["schema_version"] = 2
            _atomic_write_json(RUNTIME_STATE_FILE, state)
            return state

    @staticmethod
    def update_last_upload(
        title: str,
        publish_at: str,
        publish_mode: str,
        url: str,
        destination: str,
        timing_ist: str = "",
        status: str = "OK",
        summary: str = "",
        buffer: Optional[Dict[str, Any]] = None,
        quotas: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        now_iso = now.strftime("%Y-%m-%d %H:%M UTC")
        with _LOCK:
            state = DataHub.load_runtime_state()
            state["last_updated_utc"] = now_iso
            state["last_upload"] = {
                "title": title,
                "publish_at": publish_at,
                "publish_mode": publish_mode,
                "url": url,
                "destination": destination,
                "timing_ist": timing_ist,
                "updated_utc": now.isoformat(),
            }
            state.setdefault("sections", {})["upload"] = {
                "status": status,
                "summary": summary or f"Updated {destination}",
                "note": "",
                "updated_utc": now_iso,
            }
            if buffer is not None:
                state["buffer"] = buffer
            if quotas is not None:
                state["quotas"] = quotas
            state["schema_version"] = 2
            _atomic_write_json(RUNTIME_STATE_FILE, state)
            return state
