from __future__ import annotations

import logging
import threading
import time
from typing import Callable

logger = logging.getLogger("nexus.indexer.chrono")


class ChronoScheduler:
    """Periodic scheduler triggering background synchronization, reconciliation and consistency checks."""

    def __init__(
        self,
        on_dirty_check: Callable[[], None],
        on_reconcile: Callable[[], None],
        on_consistency_check: Callable[[], None],
        dirty_interval_sec: float = 30.0,
        reconcile_interval_sec: float = 300.0,      # 5 minutes
        consistency_interval_sec: float = 1800.0,   # 30 minutes
    ) -> None:
        self.on_dirty_check = on_dirty_check
        self.on_reconcile = on_reconcile
        self.on_consistency_check = on_consistency_check

        self.dirty_interval = dirty_interval_sec
        self.reconcile_interval = reconcile_interval_sec
        self.consistency_interval = consistency_interval_sec

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._last_dirty_time = time.time()
        self._last_reconcile_time = time.time()
        self._last_consistency_time = time.time()

    def _loop(self) -> None:
        logger.info("Chrono scheduler started.")

        while not self._stop_event.is_set():
            now = time.time()

            # 1. Every 30s: Process pending dirty files
            if now - self._last_dirty_time >= self.dirty_interval:
                self._last_dirty_time = now
                try:
                    self.on_dirty_check()
                except Exception as e:
                    logger.error("Chrono dirty check failed: %s", e)

            # 2. Every 5m: Reconcile filesystem changes against manifest
            if now - self._last_reconcile_time >= self.reconcile_interval:
                self._last_reconcile_time = now
                try:
                    self.on_reconcile()
                except Exception as e:
                    logger.error("Chrono reconciliation failed: %s", e)

            # 3. Every 30m: Broader index consistency checks
            if now - self._last_consistency_time >= self.consistency_interval:
                self._last_consistency_time = now
                try:
                    self.on_consistency_check()
                except Exception as e:
                    logger.error("Chrono consistency check failed: %s", e)

            # Sleep 1s between ticks to allow prompt shutdown
            self._stop_event.wait(1.0)

        logger.info("Chrono scheduler stopped.")

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="NexusChrono", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if not self._thread or not self._thread.is_alive():
            return
        self._stop_event.set()
        self._thread.join(timeout=3.0)
        self._thread = None

    @property
    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()
