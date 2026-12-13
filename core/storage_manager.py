import os
from pathlib import Path
import threading
from typing import Any, Dict, List

BASE_DIR = Path(__file__).resolve().parent.parent
TOTAL_BUDGET_MB = 1024.0  # 1 GB hard project ceiling


class DynamicStorageManager:
    """
    Dynamic 1 GB (1,024 MB) storage governor.
    Tracks consolidated v2 /data files (rl_state.json, runtime_state.json, studio.db).
    """

    DEPARTMENTS: List[Dict[str, Any]] = [
        {
            "key": "sprites",
            "name": "Sprites, B-Roll & Graphics",
            "paths": [BASE_DIR / "assets" / "sprites", BASE_DIR / "assets" / "broll"],
            "base_mb": 40.0,
            "buffer_mb": 30.0,
            "priority": 1,
        },
        {
            "key": "renders",
            "name": "Rendered Videos & Posts",
            "paths": [BASE_DIR / "outputs", BASE_DIR / "youtube" / "outputs"],
            "base_mb": 200.0,
            "buffer_mb": 100.0,
            "priority": 2,
        },
        {
            "key": "database",
            "name": "Studio Database (SQLite)",
            "paths": [BASE_DIR / "data" / "studio.db"],
            "base_mb": 50.0,
            "buffer_mb": 25.0,
            "priority": 3,
        },
        {
            "key": "x_ai_models",
            "name": "X AI Models & Runtime State",
            "paths": [
                BASE_DIR / "data" / "x_ai_model.joblib",
                BASE_DIR / "data" / "rl_state.json",
                BASE_DIR / "data" / "runtime_state.json",
                BASE_DIR / "data" / "video_ideas.json",
            ],
            "base_mb": 5.0,
            "buffer_mb": 5.0,
            "priority": 4,
        },
        {
            "key": "fonts_assets",
            "name": "Fonts & Static Assets",
            "paths": [BASE_DIR / "Amiri", BASE_DIR / "static", BASE_DIR / "templates"],
            "base_mb": 25.0,
            "buffer_mb": 10.0,
            "priority": 5,
        },
        {
            "key": "core_code",
            "name": "Core Code & Bots",
            "paths": [
                BASE_DIR / "core",
                BASE_DIR / "bots",
                BASE_DIR / "cloud_runner.py",
                BASE_DIR / "master_run.py",
            ],
            "base_mb": 10.0,
            "buffer_mb": 5.0,
            "priority": 6,
        },
    ]

    def __init__(self, total_budget_mb: float = TOTAL_BUDGET_MB) -> None:
        self.total_budget_mb = float(total_budget_mb)
        self._lock = threading.RLock()

    @classmethod
    def _measure_path_bytes(cls, path: Path) -> int:
        if not path.exists():
            return 0
        if path.is_file():
            try:
                return path.stat().st_size
            except OSError:
                return 0
        total = 0
        stack = [str(path)]
        while stack:
            current = stack.pop()
            try:
                with os.scandir(current) as it:
                    for entry in it:
                        try:
                            if entry.is_file(follow_symlinks=False):
                                total += entry.stat(follow_symlinks=False).st_size
                            elif entry.is_dir(follow_symlinks=False):
                                stack.append(entry.path)
                        except OSError:
                            pass
            except OSError:
                pass
        return total

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            dept_rows: List[Dict[str, Any]] = []
            total_used_mb = 0.0

            for dept in self.DEPARTMENTS:
                used_bytes = sum(self._measure_path_bytes(p) for p in dept["paths"])
                used_mb = round(used_bytes / (1024 * 1024), 3)
                total_used_mb += used_mb
                soft_alloc = round(dept["base_mb"] + dept["buffer_mb"], 1)
                dept_rows.append(
                    {
                        "key": dept["key"],
                        "name": dept["name"],
                        "used_mb": used_mb,
                        "base_mb": dept["base_mb"],
                        "buffer_mb": dept["buffer_mb"],
                        "allocated_mb": soft_alloc,
                        "borrowed_mb": 0.0,
                        "priority": dept["priority"],
                    }
                )

            total_used_mb = round(total_used_mb, 2)
            free_pool_mb = round(max(0.0, self.total_budget_mb - total_used_mb), 2)

            available_to_divert = free_pool_mb
            for row in sorted(dept_rows, key=lambda r: r["priority"]):
                needed = row["used_mb"] + row["buffer_mb"]
                if needed > row["allocated_mb"] and available_to_divert > 0:
                    extra = round(
                        min(available_to_divert, needed - row["allocated_mb"]), 2
                    )
                    row["allocated_mb"] = round(row["allocated_mb"] + extra, 2)
                    row["borrowed_mb"] = extra
                    available_to_divert = round(available_to_divert - extra, 2)

            used_pct = round(
                (total_used_mb / max(1.0, self.total_budget_mb)) * 100.0, 1
            )
            return {
                "total_budget_mb": self.total_budget_mb,
                "total_used_mb": total_used_mb,
                "free_mb": free_pool_mb,
                "pct": used_pct,
                "departments": dept_rows,
            }

    def can_store(self, extra_mb: float) -> bool:
        snap = self.snapshot()
        return (snap["total_used_mb"] + extra_mb) <= self.total_budget_mb
