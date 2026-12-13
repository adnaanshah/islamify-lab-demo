import json
from pathlib import Path
from typing import Dict, List, Tuple

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CHANNEL_FILE = BASE_DIR / "channel.txt"
DEFAULT_BROLL_DIR = BASE_DIR / "assets" / "broll"

VALID_MODES = ("native", "hybrid", "broll")

_CFG_CACHE: Dict[str, Tuple[float, int, Dict[str, str]]] = {}


def load_channel_config(channel_file: Path = DEFAULT_CHANNEL_FILE) -> Dict[str, str]:
    """Reads KEY=VALUE pairs from channel.txt with (mtime, size) caching."""
    if not channel_file.exists():
        return {}
    key = str(channel_file.resolve())
    st = channel_file.stat()
    cached = _CFG_CACHE.get(key)
    if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
        return dict(cached[2])

    cfg: Dict[str, str] = {}
    for raw_line in channel_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("[") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        cfg[k.strip().upper()] = v.strip().strip('"').strip("'")
    _CFG_CACHE[key] = (st.st_mtime, st.st_size, dict(cfg))
    return cfg


def get_video_mode(channel_file: Path = DEFAULT_CHANNEL_FILE) -> str:
    """Returns normalized VIDEO_MODE ('native', 'hybrid', or 'broll'), defaulting to 'native'."""
    mode = load_channel_config(channel_file).get("VIDEO_MODE", "native").strip().lower()
    return mode if mode in VALID_MODES else "native"


def list_broll_clips(broll_dir: Path = DEFAULT_BROLL_DIR) -> List[Path]:
    """Returns sorted available B-roll MP4 files."""
    if not broll_dir.exists():
        return []
    return sorted(
        p for p in broll_dir.glob("*.mp4") if p.is_file() and p.stat().st_size > 0
    )


def describe_mode_plan(channel_file: Path = DEFAULT_CHANNEL_FILE) -> Dict[str, object]:
    """Summarizes active VIDEO_MODE and available B-roll assets."""
    mode = get_video_mode(channel_file)
    clips = list_broll_clips()
    return {
        "channel_file": str(channel_file),
        "video_mode": mode,
        "use_broll": mode in ("hybrid", "broll") and bool(clips),
        "broll_clip_count": len(clips),
        "broll_clips": [c.name for c in clips],
    }


if __name__ == "__main__":
    print(json.dumps(describe_mode_plan(), indent=2))
