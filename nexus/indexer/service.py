from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from langchain_core.documents import Document

from nexus.indexer.chrono import ChronoScheduler
from nexus.indexer.exclusions import (
    is_ignored_path,
    load_gitignore_patterns,
    normalize_rel_path,
)
from nexus.indexer.manifest import IndexingManifest
from nexus.indexer.models import (
    ChunkInfo,
    FileIndexRecord,
    FileStatus,
    IndexerStatus,
    Priority,
)
from nexus.indexer.parser import compute_content_hash, detect_language, parse_and_chunk
from nexus.indexer.queue import PriorityIndexingQueue
from nexus.indexer.store import CodebaseVectorStore
from nexus.indexer.watcher import FilesystemWatcher

logger = logging.getLogger("nexus.indexer.service")


class AutoIndexer:
    """Central subsystem managing codebase change detection, indexing queues, parsing, chunking, and vector synchronization."""

    def __init__(
        self,
        workspace_root: Path | str,
        embedding_model: str = "mxbai-embed-large:latest",
        enable_watcher: bool = True,
        enable_chrono: bool = True,
        num_workers: int = 1,
        vector_store: CodebaseVectorStore | None = None,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.project_id = self.workspace_root.name
        self.embedding_model = embedding_model

        # 1. Manifest (SQLite)
        db_path = self.workspace_root / ".nexus" / "indexer.db"
        self.manifest = IndexingManifest(db_path)

        # 2. Vector Store (Chroma)
        if vector_store is not None:
            self.store = vector_store
        else:
            chroma_dir = self.workspace_root / ".nexus" / "chroma_db"
            self.store = CodebaseVectorStore(
                persist_dir=chroma_dir,
                collection_name="codebase",
                embedding_model=self.embedding_model,
            )

        # 3. Priority Queue
        self.queue = PriorityIndexingQueue()

        # 4. Gitignore rules
        self._gitignore_patterns = load_gitignore_patterns(self.workspace_root)

        # 5. Concurrency & Workers
        self.num_workers = max(1, num_workers)
        self._workers: list[threading.Thread] = []
        self._stop_event = threading.Event()
        self._active_status = "idle"

        # 6. Watcher & Chrono
        self.enable_watcher = enable_watcher
        self.enable_chrono = enable_chrono
        self.watcher: FilesystemWatcher | None = None
        self.chrono: ChronoScheduler | None = None

        # 7. State tracking
        self._last_successful_sync: str | None = self.manifest.get_state("last_successful_sync")
        self._last_full_reconciliation: str | None = self.manifest.get_state("last_full_reconciliation")
        self._last_git_branch: str | None = self.manifest.get_state("last_git_branch")

        self._initialized = False

    def initialize(self) -> None:
        """Startup validation, crash recovery, git state check, initial scan and service startup."""
        if self._initialized:
            return

        logger.info("Initializing AutoIndexer for workspace: %s", self.workspace_root)
        self._active_status = "initializing"

        # A. Crash recovery: reset interrupted 'processing' files to 'pending'
        recovered = self.manifest.recover_crashed_states()
        if recovered > 0:
            logger.warning("Recovered %d files left in processing state from previous crash/restart", recovered)

        # B. Git branch change detection
        current_branch = self._get_current_git_branch()
        if current_branch and self._last_git_branch and current_branch != self._last_git_branch:
            logger.info("Git branch change detected ('%s' -> '%s'). Triggering reconciliation.", self._last_git_branch, current_branch)
            self.manifest.set_state("last_git_branch", current_branch)
            self._last_git_branch = current_branch
        elif current_branch:
            self.manifest.set_state("last_git_branch", current_branch)
            self._last_git_branch = current_branch

        # C. Initial scan: discover files in project root
        self._initial_filesystem_scan()

        # D. Start background indexing workers
        self._stop_event.clear()
        for i in range(self.num_workers):
            t = threading.Thread(target=self._worker_loop, name=f"NexusIndexerWorker-{i}", daemon=True)
            t.start()
            self._workers.append(t)

        # E. Start filesystem watcher
        if self.enable_watcher:
            self.watcher = FilesystemWatcher(
                workspace_root=self.workspace_root,
                on_dirty_callback=self.mark_dirty,
                on_delete_callback=self.remove_file,
            )
            self.watcher.start()

        # F. Start Chrono scheduler
        if self.enable_chrono:
            self.chrono = ChronoScheduler(
                on_dirty_check=self._chrono_dirty_check,
                on_reconcile=self._chrono_reconcile,
                on_consistency_check=self._chrono_consistency_check,
            )
            self.chrono.start()

        self._initialized = True
        self._active_status = "ready"
        logger.info("AutoIndexer initialization complete.")

    def _get_current_git_branch(self) -> str | None:
        try:
            return subprocess.check_output(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=self.workspace_root,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=2,
            ).strip()
        except Exception:
            return None

    def _initial_filesystem_scan(self) -> None:
        """Scan workspace to populate manifest and enqueue newly discovered files."""
        tracked_files = self.manifest.get_all_tracked_files()
        discovered_count = 0

        for root, dirs, files in os.walk(self.workspace_root):
            # Prune ignored directories in-place for efficiency
            dirs[:] = [
                d for d in dirs
                if not is_ignored_path(Path(root) / d, self.workspace_root, self._gitignore_patterns)
            ]

            for file_name in files:
                file_path = Path(root) / file_name
                if is_ignored_path(file_path, self.workspace_root, self._gitignore_patterns):
                    continue

                try:
                    rel_path = normalize_rel_path(file_path, self.workspace_root)
                except Exception:
                    continue

                discovered_count += 1
                rec = tracked_files.get(rel_path)

                # If never indexed or content hash changed on disk, enqueue
                if rec is None or rec.status in (FileStatus.PENDING, FileStatus.FAILED):
                    self.mark_dirty(rel_path, Priority.P2)
                else:
                    # Check if modified since last index
                    try:
                        content = file_path.read_text(encoding="utf-8", errors="ignore")
                        current_hash = compute_content_hash(content)
                        if current_hash != rec.last_indexed_hash:
                            self.mark_dirty(rel_path, Priority.P1)
                    except Exception:
                        pass

        logger.info("Initial filesystem scan discovered %d candidate files.", discovered_count)

    def mark_dirty(self, path: str | Path, priority: Priority = Priority.P1) -> None:
        """Mark a file as dirty and enqueue indexing work. Does not directly embed."""
        try:
            rel_path = normalize_rel_path(path, self.workspace_root)
        except Exception as e:
            logger.debug("Cannot mark dirty for '%s': %s", path, e)
            return

        full_path = self.workspace_root / rel_path
        if is_ignored_path(full_path, self.workspace_root, self._gitignore_patterns):
            return

        # Record in manifest as PENDING
        rec = self.manifest.get_file(rel_path)
        lang = detect_language(rel_path)
        content_hash = ""
        if full_path.is_file():
            try:
                content_hash = compute_content_hash(full_path.read_text(encoding="utf-8", errors="ignore"))
            except Exception:
                pass

        new_rec = FileIndexRecord(
            project_id=self.project_id,
            file_path=rel_path,
            content_hash=content_hash,
            last_indexed_hash=rec.last_indexed_hash if rec else None,
            language=lang,
            status=FileStatus.PENDING,
            retry_count=rec.retry_count if rec else 0,
        )
        self.manifest.upsert_file_record(new_rec)
        self.queue.enqueue(rel_path, priority=priority)

    def remove_file(self, path: str | Path) -> bool:
        """Remove a deleted file and delete its associated vectors."""
        try:
            rel_path = normalize_rel_path(path, self.workspace_root)
        except Exception:
            return False

        chunk_ids = self.manifest.delete_file_record(rel_path)
        if chunk_ids:
            try:
                self.store.delete_chunks(chunk_ids)
                logger.info("Removed %d obsolete vectors for deleted file '%s'", len(chunk_ids), rel_path)
            except Exception as e:
                logger.error("Failed to delete vectors for '%s': %s", rel_path, e)

        return True

    def index_file(self, rel_path: str, priority: Priority = Priority.P1) -> bool:
        """Execute the incremental indexing pipeline for a single file."""
        full_path = self.workspace_root / rel_path

        # 1. Check existence
        if not full_path.exists() or not full_path.is_file():
            self.remove_file(rel_path)
            return True

        # Check exclusions
        if is_ignored_path(full_path, self.workspace_root, self._gitignore_patterns):
            self.remove_file(rel_path)
            return True

        self.manifest.update_status(rel_path, FileStatus.PROCESSING)

        try:
            # 2. Read content and compute hash
            content = full_path.read_text(encoding="utf-8", errors="ignore")
            content_hash = compute_content_hash(content)

            rec = self.manifest.get_file(rel_path)

            # 3. Unchanged-file skipping: skip if content hash matches last indexed hash
            if rec and rec.last_indexed_hash == content_hash and rec.status == FileStatus.INDEXED:
                logger.debug("Skipping unchanged file: %s", rel_path)
                return True

            # 4. AST / Syntax-aware semantic chunking
            lang, new_chunks = parse_and_chunk(rel_path, content, self.project_id)

            # 5. Compare existing and new chunk identities
            existing_chunks = self.manifest.get_chunks_for_file(rel_path)
            existing_chunk_map = {cid: chash for cid, chash in existing_chunks}

            new_chunk_ids = {c.chunk_id for c in new_chunks}
            old_chunk_ids = set(existing_chunk_map.keys())

            chunks_to_add = [c for c in new_chunks if c.chunk_id not in old_chunk_ids]
            chunk_ids_to_remove = list(old_chunk_ids - new_chunk_ids)

            # 6. Delete obsolete chunks
            if chunk_ids_to_remove:
                self.store.delete_chunks(chunk_ids_to_remove)
                logger.debug("Deleted %d obsolete chunks for %s", len(chunk_ids_to_remove), rel_path)

            # 7. Embed & Upsert ONLY new or changed chunks
            if chunks_to_add:
                self.store.upsert_chunks(chunks_to_add)
                logger.debug("Embedded %d new chunks for %s", len(chunks_to_add), rel_path)

            # 8. Concurrency check: verify file did not change during embedding
            try:
                latest_content = full_path.read_text(encoding="utf-8", errors="ignore")
                latest_hash = compute_content_hash(latest_content)
                if latest_hash != content_hash:
                    logger.warning("File '%s' changed during indexing; re-enqueuing.", rel_path)
                    self.mark_dirty(rel_path, Priority.P1)
                    return False
            except Exception:
                pass

            # 9. Atomically record indexed state in manifest
            self.manifest.record_indexed_chunks(
                file_path=rel_path,
                content_hash=content_hash,
                chunks_to_add=chunks_to_add,
                chunk_ids_to_remove=chunk_ids_to_remove,
                project_id=self.project_id,
                language=lang,
            )

            now_str = datetime.now(timezone.utc).isoformat()
            self._last_successful_sync = now_str
            self.manifest.set_state("last_successful_sync", now_str)

            logger.info("Successfully indexed '%s' (%d total chunks, %d added, %d deleted)",
                        rel_path, len(new_chunks), len(chunks_to_add), len(chunk_ids_to_remove))
            return True

        except Exception as e:
            logger.error("Failed to index '%s': %s", rel_path, e, exc_info=True)
            self.manifest.update_status(rel_path, FileStatus.FAILED, error_message=str(e), increment_retry=True)
            return False

    def _worker_loop(self) -> None:
        """Background thread picking indexing tasks from the priority queue."""
        while not self._stop_event.is_set():
            item = self.queue.pop(timeout=0.5)
            if not item:
                continue

            rel_path, priority, retry_count = item
            self._active_status = f"indexing {rel_path}"

            try:
                success = self.index_file(rel_path, priority)
                if not success and retry_count < 3:
                    # Exponential backoff retry: 2, 4, 8s
                    backoff = 2 ** retry_count
                    time.sleep(backoff)
                    self.queue.enqueue(rel_path, priority=priority, retry_count=retry_count + 1)
            finally:
                self.queue.mark_completed(rel_path)
                self._active_status = "idle"

    def ensure_freshness(self, relevant_files: list[str] | None = None, timeout: float = 10.0) -> bool:
        """Nexus on-demand freshness check before task execution."""
        start = time.time()

        if relevant_files:
            # P0: High priority on-demand sync for specific relevant files
            for path in relevant_files:
                try:
                    rel_path = normalize_rel_path(path, self.workspace_root)
                    self.mark_dirty(rel_path, Priority.P0)
                except Exception:
                    continue

            # Process synchronously or wait until relevant files are indexed
            for path in relevant_files:
                try:
                    rel_path = normalize_rel_path(path, self.workspace_root)
                    rec = self.manifest.get_file(rel_path)
                    if not rec or rec.status != FileStatus.INDEXED:
                        self.index_file(rel_path, Priority.P0)
                except Exception:
                    continue
            return True

        # If general check, drain pending P0/P1 items up to timeout
        while time.time() - start < timeout:
            if self.queue.size() == 0 and self.queue.processing_count() == 0:
                return True
            time.sleep(0.1)

        return False

    def sync(self, timeout: float | None = None) -> bool:
        """Wait until all pending queued tasks are finished processing."""
        start = time.time()
        while True:
            if self.queue.is_empty():
                return True
            if timeout is not None and (time.time() - start) > timeout:
                return False
            time.sleep(0.1)

    def reconcile(self) -> dict[str, Any]:
        """Perform reliable periodic reconciliation between filesystem and manifest."""
        self._active_status = "reconciling"
        tracked = self.manifest.get_all_tracked_files()
        existing_on_disk: set[str] = set()

        added = 0
        modified = 0
        deleted = 0

        # Scan filesystem
        for root, dirs, files in os.walk(self.workspace_root):
            dirs[:] = [
                d for d in dirs
                if not is_ignored_path(Path(root) / d, self.workspace_root, self._gitignore_patterns)
            ]
            for f in files:
                full_path = Path(root) / f
                if is_ignored_path(full_path, self.workspace_root, self._gitignore_patterns):
                    continue
                try:
                    rel = normalize_rel_path(full_path, self.workspace_root)
                    existing_on_disk.add(rel)

                    rec = tracked.get(rel)
                    content = full_path.read_text(encoding="utf-8", errors="ignore")
                    curr_hash = compute_content_hash(content)

                    if rec is None:
                        added += 1
                        self.mark_dirty(rel, Priority.P2)
                    elif rec.last_indexed_hash != curr_hash or rec.status in (FileStatus.PENDING, FileStatus.FAILED):
                        modified += 1
                        self.mark_dirty(rel, Priority.P1)
                except Exception:
                    continue

        # Detect files in manifest that are deleted on disk
        for tracked_path in tracked.keys():
            if tracked_path not in existing_on_disk:
                deleted += 1
                self.remove_file(tracked_path)

        now_str = datetime.now(timezone.utc).isoformat()
        self._last_full_reconciliation = now_str
        self.manifest.set_state("last_full_reconciliation", now_str)
        self._active_status = "idle"

        logger.info("Reconciliation complete: %d added, %d modified, %d deleted.", added, modified, deleted)
        return {"added": added, "modified": modified, "deleted": deleted}

    def _chrono_dirty_check(self) -> None:
        """Chrono 30s check: process pending files."""
        stats = self.manifest.get_stats()
        if stats["pending"] > 0 and self.queue.size() == 0:
            logger.debug("Chrono dirty check: re-enqueuing %d pending files.", stats["pending"])
            for rel_path, rec in self.manifest.get_all_tracked_files().items():
                if rec.status == FileStatus.PENDING:
                    self.queue.enqueue(rel_path, Priority.P2)

    def _chrono_reconcile(self) -> None:
        """Chrono 5m check: reconcile filesystem changes against manifest."""
        self.reconcile()

    def _chrono_consistency_check(self) -> None:
        """Chrono 30m check: consistency checks between manifest and vector store."""
        logger.debug("Running Chrono 30m consistency check.")
        stats = self.manifest.get_stats()
        if stats["failed"] > 0:
            logger.info("Re-enqueuing %d failed files for retry.", stats["failed"])
            for rel_path, rec in self.manifest.get_all_tracked_files().items():
                if rec.status == FileStatus.FAILED:
                    self.mark_dirty(rel_path, Priority.P3)

    def search(
        self,
        query: str,
        k: int = 5,
        filter_path: str | None = None,
    ) -> list[Document]:
        """Perform semantic search across indexed codebase chunks."""
        return self.store.search(query=query, k=k, filter_path=filter_path)

    def get_status(self) -> IndexerStatus:
        """Expose observability status."""
        stats = self.manifest.get_stats()
        return IndexerStatus(
            total_discovered_files=stats["total_files"],
            total_indexed_files=stats["indexed"],
            pending_files=stats["pending"],
            currently_processing_files=stats["processing"] + self.queue.processing_count(),
            failed_files=stats["failed"],
            total_chunks=stats["total_chunks"],
            last_successful_sync=self._last_successful_sync,
            last_full_reconciliation=self._last_full_reconciliation,
            queue_size=self.queue.size(),
            is_running=not self._stop_event.is_set(),
            is_watcher_active=self.watcher.is_alive if self.watcher else False,
            current_activity=self._active_status,
        )

    def shutdown(self) -> None:
        """Graceful shutdown of watcher, chrono, and worker threads."""
        logger.info("Shutting down AutoIndexer...")
        self._stop_event.set()
        self.queue.close()

        if self.watcher:
            self.watcher.stop()
            self.watcher = None

        if self.chrono:
            self.chrono.stop()
            self.chrono = None

        for t in self._workers:
            t.join(timeout=2.0)
        self._workers.clear()

        self.manifest.close()
        self._active_status = "stopped"
        logger.info("AutoIndexer shutdown complete.")


# Global cache of AutoIndexer instances keyed by workspace root
_INDEXER_INSTANCES: dict[str, AutoIndexer] = {}
_INSTANCES_LOCK = threading.Lock()


def get_auto_indexer(
    workspace_root: Path | str,
    embedding_model: str = "mxbai-embed-large:latest",
    start_services: bool = True,
) -> AutoIndexer:
    """Get or create singleton AutoIndexer for the given workspace root."""
    resolved = Path(workspace_root).resolve()
    key = str(resolved)

    with _INSTANCES_LOCK:
        if key not in _INDEXER_INSTANCES:
            indexer = AutoIndexer(
                workspace_root=resolved,
                embedding_model=embedding_model,
                enable_watcher=start_services,
                enable_chrono=start_services,
            )
            if start_services:
                indexer.initialize()
            _INDEXER_INSTANCES[key] = indexer

        return _INDEXER_INSTANCES[key]
