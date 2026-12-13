from collections import deque
from datetime import datetime, timedelta, timezone
from itertools import islice
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Optional

IST = timezone(timedelta(hours=5, minutes=30))
UTC = timezone.utc


class LogBus:
    """Thread-safe circular buffer for live Bot & Module Logs (DD/MM/YY HH:MM:SS UTC)."""

    __slots__ = ("_logs", "_lock", "_subscribers", "_seq")

    def __init__(self, max_entries: int = 250) -> None:
        self._logs: Deque[Dict[str, Any]] = deque(maxlen=max(1, int(max_entries)))
        self._lock = threading.Lock()
        self._subscribers: List[Callable[[Dict[str, Any]], None]] = []
        self._seq: int = 0

    def subscribe(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        with self._lock:
            if callback not in self._subscribers:
                self._subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        with self._lock:
            if callback in self._subscribers:
                self._subscribers.remove(callback)

    def push(self, bot_name: str, message: str, level: str = "info") -> None:
        now_utc = datetime.now(UTC).strftime("%d/%m/%y %H:%M:%S UTC")
        with self._lock:
            self._seq += 1
            entry: Dict[str, Any] = {
                "seq": self._seq,
                "time": now_utc,
                "bot": bot_name,
                "level": level,
                "message": message,
            }
            self._logs.appendleft(entry)
            subs = tuple(self._subscribers)
        for cb in subs:
            try:
                cb(entry)
            except Exception:
                pass

    def get_recent(
        self, limit: int = 80, level: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        if limit <= 0:
            return []
        with self._lock:
            if not level:
                return list(islice(self._logs, limit))
            lvl = level.lower()
            out: List[Dict[str, Any]] = []
            for entry in self._logs:
                if entry["level"].lower() == lvl:
                    out.append(entry)
                    if len(out) >= limit:
                        break
            return out

    def clear(self) -> None:
        with self._lock:
            self._logs.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._logs)


class BaseBot(threading.Thread):
    """Optimized autonomous daemon thread base for all Islamify Studio bots."""

    MAX_BACKOFF_SEC = 30.0

    def __init__(
        self,
        name: str,
        role: str,
        log_bus: LogBus,
        poll_interval: float = 1.0,
    ) -> None:
        super().__init__(daemon=True, name=name)
        self.bot_name = name
        self.role = role
        self.log_bus = log_bus
        self.poll_interval = max(0.05, float(poll_interval))
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._lock = threading.Lock()

        self.status: str = "idle"
        self.last_action: str = "Standing by"
        self.processed_count: int = 0
        self.queue_size: int = 0

        self._started_mono: Optional[float] = None
        self.last_tick_ms: float = 0.0
        self.avg_tick_ms: float = 0.0
        self._tick_samples: int = 0
        self.error_count: int = 0
        self.consecutive_errors: int = 0
        self.last_error: str = ""

    def set_state(self, status: str, last_action: str, queue_size: int = 0) -> None:
        with self._lock:
            self.status = status
            self.last_action = last_action
            self.queue_size = max(0, int(queue_size))

    def log(self, message: str, level: str = "info") -> None:
        self.log_bus.push(self.bot_name, message, level=level)

    def wake(self) -> None:
        self._wake_event.set()

    def stop(self, timeout: Optional[float] = None) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if (
            timeout is not None
            and self.is_alive()
            and threading.current_thread() is not self
        ):
            self.join(timeout=timeout)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            uptime = (
                round(time.monotonic() - self._started_mono, 1)
                if self._started_mono
                else 0.0
            )
            return {
                "name": self.bot_name,
                "role": self.role,
                "status": self.status,
                "last_action": self.last_action,
                "processed": self.processed_count,
                "queue": self.queue_size,
                "last_tick_ms": self.last_tick_ms,
                "avg_tick_ms": self.avg_tick_ms,
                "error_count": self.error_count,
                "consecutive_errors": self.consecutive_errors,
                "last_error": self.last_error,
                "uptime_sec": uptime,
            }

    def tick(self) -> None:
        pass

    def _record_tick_ms(self, elapsed_ms: float) -> None:
        with self._lock:
            self._tick_samples += 1
            self.last_tick_ms = round(elapsed_ms, 2)
            if self._tick_samples == 1:
                self.avg_tick_ms = self.last_tick_ms
            else:
                self.avg_tick_ms = round(
                    self.avg_tick_ms * 0.8 + self.last_tick_ms * 0.2, 2
                )

    def run(self) -> None:
        self._started_mono = time.monotonic()
        self.log(f"{self.bot_name} ({self.role}) online.")
        while not self._stop_event.is_set():
            t0 = time.perf_counter()
            wait_sec = self.poll_interval
            try:
                self.tick()
                self._record_tick_ms((time.perf_counter() - t0) * 1000.0)
                if self.consecutive_errors:
                    with self._lock:
                        self.consecutive_errors = 0
            except Exception as exc:
                self._record_tick_ms((time.perf_counter() - t0) * 1000.0)
                err_str = str(exc)
                with self._lock:
                    self.error_count += 1
                    self.consecutive_errors += 1
                    self.last_error = err_str
                    ce = self.consecutive_errors
                    qs = self.queue_size
                self.set_state("error", err_str, qs)
                self.log(f"Error (#{ce}): {err_str}", level="error")
                wait_sec = min(
                    self.MAX_BACKOFF_SEC, self.poll_interval * (2 ** min(ce, 5))
                )
            self._wake_event.wait(timeout=wait_sec)
            self._wake_event.clear()
        self.log(f"{self.bot_name} stopped cleanly.")
