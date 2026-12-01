from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable

from watchfiles import Change, watch

from nexus.indexer.exclusions import is_ignored_path, load_gitignore_patterns
from nexus.indexer.models import Priority

logger = logging.getLogger("nexus.indexer.watcher")


class FilesystemWatcher:
    """Background filesystem watcher feeding dirty files to the AutoIndexer."""

    def __init__(
        self,
        workspace_root: Path | str,
        on_dirty_callback: Callable[[str, Priority], None],
        on_delete_callback: Callable[[str], None],
        debounce_ms: int = 1500,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.on_dirty = on_dirty_callback
        self.on_delete = on_delete_callback
        self.debounce_ms = debounce_ms
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._gitignore_patterns = load_gitignore_patterns(self.workspace_root)

    def _filter_path(self, change: Change, path_str: str) -> bool:
        path = Path(path_str)
        # If deleted, path might not exist on disk, but check if path string is ignored
        return not is_ignored_path(path, self.workspace_root, self._gitignore_patterns)

    def _run(self) -> None:
        logger.info("FilesystemWatcher started for %s (debounce: %sms)", self.workspace_root, self.debounce_ms)

        try:
            for changes in watch(
                self.workspace_root,
                watch_filter=self._filter_path,
                debounce=self.debounce_ms,
                stop_event=self._stop_event,
                recursive=True,
            ):
                if self._stop_event.is_set():
                    break

                for change_type, path_str in changes:
                    path = Path(path_str)
                    try:
                        rel_path = path.relative_to(self.workspace_root).as_posix()
                    except ValueError:
                        continue

                    if change_type == Change.deleted:
                        logger.debug("Detected file deletion: %s", rel_path)
                        self.on_delete(rel_path)
                    elif change_type in (Change.added, Change.modified):
                        logger.debug("Detected file change (%s): %s", change_type.name, rel_path)
                        self.on_dirty(rel_path, Priority.P1)

        except Exception as e:
            if not self._stop_event.is_set():
                logger.error("Watcher encountered error: %s", e)

        logger.info("FilesystemWatcher stopped.")

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="NexusFSWatcher", daemon=True)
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
