from __future__ import annotations

import heapq
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

from nexus.indexer.models import Priority


@dataclass(order=True)
class QueueItem:
    priority: int
    timestamp: float
    file_path: str = field(compare=False)
    retry_count: int = field(default=0, compare=False)


class PriorityIndexingQueue:
    """Thread-safe, deduplicating priority queue for indexing tasks."""

    def __init__(self) -> None:
        self._heap: list[QueueItem] = []
        self._enqueued_priorities: dict[str, int] = {}  # file_path -> priority
        self._processing: set[str] = set()
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._closed = False

    def enqueue(self, file_path: str, priority: Priority = Priority.P1, retry_count: int = 0) -> bool:
        """Enqueue a file path with priority. Upgrades priority if already present."""
        with self._cond:
            if self._closed:
                return False

            pri_val = int(priority)

            # If already enqueued, upgrade priority if higher (lower numeric value)
            if file_path in self._enqueued_priorities:
                current_pri = self._enqueued_priorities[file_path]
                if pri_val < current_pri:
                    self._enqueued_priorities[file_path] = pri_val
                    heapq.heappush(self._heap, QueueItem(pri_val, time.time(), file_path, retry_count))
                    self._cond.notify_all()
                    return True
                return False

            self._enqueued_priorities[file_path] = pri_val
            heapq.heappush(self._heap, QueueItem(pri_val, time.time(), file_path, retry_count))
            self._cond.notify_all()
            return True

    def pop(self, timeout: float | None = None) -> Optional[tuple[str, Priority, int]]:
        """Pop the highest priority file not currently being processed."""
        end_time = time.time() + timeout if timeout is not None else None

        with self._cond:
            while True:
                if self._closed:
                    return None

                # Clean up any items that are stale or already processing
                temp_skipped = []
                found_item: QueueItem | None = None

                while self._heap:
                    item = heapq.heappop(self._heap)
                    # If this is an outdated entry from a priority upgrade, skip it
                    if self._enqueued_priorities.get(item.file_path) != item.priority:
                        continue
                    # If another worker is currently processing this exact file, skip for now
                    if item.file_path in self._processing:
                        temp_skipped.append(item)
                        continue

                    found_item = item
                    break

                # Put back any skipped items
                for skipped in temp_skipped:
                    heapq.heappush(self._heap, skipped)

                if found_item is not None:
                    file_path = found_item.file_path
                    self._enqueued_priorities.pop(file_path, None)
                    self._processing.add(file_path)
                    return file_path, Priority(found_item.priority), found_item.retry_count

                # Wait for new items or timeout
                if timeout is not None:
                    remaining = end_time - time.time()
                    if remaining <= 0:
                        return None
                    self._cond.wait(remaining)
                else:
                    self._cond.wait()

    def mark_completed(self, file_path: str) -> None:
        """Mark a file as finished processing."""
        with self._cond:
            self._processing.discard(file_path)
            self._cond.notify_all()

    def is_empty(self) -> bool:
        with self._lock:
            return len(self._enqueued_priorities) == 0 and len(self._processing) == 0

    def size(self) -> int:
        with self._lock:
            return len(self._enqueued_priorities)

    def processing_count(self) -> int:
        with self._lock:
            return len(self._processing)

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()
