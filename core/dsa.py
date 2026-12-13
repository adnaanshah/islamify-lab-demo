from collections import OrderedDict
import heapq
import threading
from typing import Any, Dict, List, Optional, Set, Tuple


class LRUCache:
    """Thread-safe Least Recently Used cache for Quran ayahs and API metadata."""

    def __init__(self, capacity: int = 256) -> None:
        self.capacity = max(1, capacity)
        self._cache: OrderedDict[Any, Any] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Any) -> Optional[Any]:
        with self._lock:
            if key not in self._cache:
                return None
            self._cache.move_to_end(key)
            return self._cache[key]

    def put(self, key: Any, value: Any) -> None:
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
            self._cache[key] = value
            if len(self._cache) > self.capacity:
                self._cache.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._cache)


class _TrieNode:
    __slots__ = ("children", "items", "item_ids")

    def __init__(self) -> None:
        self.children: Dict[str, _TrieNode] = {}
        self.items: List[Dict[str, Any]] = []
        self.item_ids: Set[Any] = set()


class VideoTrie:
    """Thread-safe prefix Trie with O(1) per-node deduplication."""

    def __init__(self) -> None:
        self._root = _TrieNode()
        self._lock = threading.Lock()

    def clear(self) -> None:
        with self._lock:
            self._root = _TrieNode()

    def insert(self, key_text: str, payload: Dict[str, Any]) -> None:
        if not key_text:
            return
        normalized = key_text.lower().strip()
        keys_to_index = {normalized}
        for token in normalized.split():
            if len(token) >= 2:
                keys_to_index.add(token)
        pid = payload.get("id")

        with self._lock:
            for key in keys_to_index:
                node = self._root
                for ch in key:
                    nxt = node.children.get(ch)
                    if nxt is None:
                        nxt = _TrieNode()
                        node.children[ch] = nxt
                    node = nxt
                    if pid not in node.item_ids:
                        node.item_ids.add(pid)
                        node.items.append(payload)

    def search_prefix(self, prefix: str, limit: int = 12) -> List[Dict[str, Any]]:
        if not prefix:
            return []
        normalized = prefix.lower().strip()
        with self._lock:
            node = self._root
            for ch in normalized:
                node = node.children.get(ch)
                if node is None:
                    return []
            return list(node.items[:limit])

    def bulk_load(self, items: List[Dict[str, Any]]) -> None:
        self.clear()
        for item in items:
            self.insert(
                f"{item.get('title', '')} {item.get('surah_name', '')} {item.get('id', '')}",
                item,
            )


class ScheduleMinHeap:
    """Thread-safe min-heap ordered by earliest ISO-8601 / Unix publishAt timestamp."""

    def __init__(self) -> None:
        self._heap: List[Tuple[float, str, Dict[str, Any]]] = []
        self._lock = threading.Lock()

    def push(self, timestamp: float, item_id: str, payload: Dict[str, Any]) -> None:
        with self._lock:
            heapq.heappush(self._heap, (float(timestamp), str(item_id), payload))

    def pop(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return heapq.heappop(self._heap)[2] if self._heap else None

    def peek(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._heap[0][2] if self._heap else None

    def get_all_sorted(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [entry[2] for entry in sorted(self._heap, key=lambda x: x[0])]

    def clear(self) -> None:
        with self._lock:
            self._heap.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._heap)
