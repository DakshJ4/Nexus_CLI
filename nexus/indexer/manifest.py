from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nexus.indexer.models import ChunkInfo, FileIndexRecord, FileStatus


class IndexingManifest:
    """Thread-safe SQLite persistent manifest tracking files and indexed chunks."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA synchronous = NORMAL")
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._init_db()

    def close(self) -> None:
        """Close database connection."""
        with self._lock:
            if self._conn:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    def _init_db(self) -> None:
        with self._lock:
            with self._conn:
                self._conn.executescript("""
                    CREATE TABLE IF NOT EXISTS files (
                        project_id TEXT NOT NULL,
                        file_path TEXT PRIMARY KEY,
                        content_hash TEXT NOT NULL,
                        last_indexed_hash TEXT,
                        language TEXT NOT NULL,
                        last_indexed_at TEXT,
                        status TEXT NOT NULL,
                        retry_count INTEGER DEFAULT 0,
                        error_message TEXT,
                        index_version INTEGER DEFAULT 1
                    );

                    CREATE INDEX IF NOT EXISTS idx_files_status ON files(status);

                    CREATE TABLE IF NOT EXISTS chunks (
                        chunk_id TEXT PRIMARY KEY,
                        file_path TEXT NOT NULL,
                        chunk_index INTEGER NOT NULL,
                        chunk_hash TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY(file_path) REFERENCES files(file_path) ON DELETE CASCADE
                    );

                    CREATE INDEX IF NOT EXISTS idx_chunks_file_path ON chunks(file_path);

                    CREATE TABLE IF NOT EXISTS sync_state (
                        key TEXT PRIMARY KEY,
                        value TEXT,
                        updated_at TEXT
                    );
                """)

    def recover_crashed_states(self) -> int:
        """Reset any files left in 'processing' state back to 'pending' after a restart."""
        with self._lock:
            with self._conn:
                cursor = self._conn.execute(
                    "UPDATE files SET status = ? WHERE status = ?",
                    (FileStatus.PENDING.value, FileStatus.PROCESSING.value),
                )
                return cursor.rowcount

    def get_file(self, file_path: str) -> FileIndexRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM files WHERE file_path = ?", (file_path,)
            ).fetchone()
            if not row:
                return None
            return FileIndexRecord(
                project_id=row["project_id"],
                file_path=row["file_path"],
                content_hash=row["content_hash"],
                last_indexed_hash=row["last_indexed_hash"],
                language=row["language"],
                last_indexed_at=row["last_indexed_at"],
                status=FileStatus(row["status"]),
                retry_count=row["retry_count"],
                error_message=row["error_message"],
                index_version=row["index_version"],
            )

    def upsert_file_record(self, record: FileIndexRecord) -> None:
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO files (
                        project_id, file_path, content_hash, last_indexed_hash,
                        language, last_indexed_at, status, retry_count,
                        error_message, index_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(file_path) DO UPDATE SET
                        project_id = excluded.project_id,
                        content_hash = excluded.content_hash,
                        last_indexed_hash = excluded.last_indexed_hash,
                        language = excluded.language,
                        last_indexed_at = excluded.last_indexed_at,
                        status = excluded.status,
                        retry_count = excluded.retry_count,
                        error_message = excluded.error_message,
                        index_version = excluded.index_version
                    """,
                    (
                        record.project_id,
                        record.file_path,
                        record.content_hash,
                        record.last_indexed_hash,
                        record.language,
                        record.last_indexed_at,
                        record.status.value,
                        record.retry_count,
                        record.error_message,
                        record.index_version,
                    ),
                )

    def update_status(
        self,
        file_path: str,
        status: FileStatus,
        error_message: str | None = None,
        increment_retry: bool = False,
    ) -> None:
        with self._lock:
            with self._conn:
                if increment_retry:
                    self._conn.execute(
                        """
                        UPDATE files
                        SET status = ?, error_message = ?, retry_count = retry_count + 1
                        WHERE file_path = ?
                        """,
                        (status.value, error_message, file_path),
                    )
                else:
                    self._conn.execute(
                        "UPDATE files SET status = ?, error_message = ? WHERE file_path = ?",
                        (status.value, error_message, file_path),
                    )

    def get_chunks_for_file(self, file_path: str) -> list[tuple[str, str]]:
        """Return list of (chunk_id, chunk_hash) for a given file."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT chunk_id, chunk_hash FROM chunks WHERE file_path = ? ORDER BY chunk_index",
                (file_path,),
            ).fetchall()
            return [(r["chunk_id"], r["chunk_hash"]) for r in rows]

    def record_indexed_chunks(
        self,
        file_path: str,
        content_hash: str,
        chunks_to_add: list[ChunkInfo],
        chunk_ids_to_remove: list[str],
        project_id: str = "",
        language: str = "text",
    ) -> None:
        """Atomically update chunk records and set file status to INDEXED."""
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            with self._conn:
                # 1. Ensure file row exists FIRST (prevent Foreign Key violation)
                self._conn.execute(
                    """
                    INSERT INTO files (
                        project_id, file_path, content_hash, last_indexed_hash,
                        language, last_indexed_at, status, retry_count, error_message, index_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, NULL, 1)
                    ON CONFLICT(file_path) DO UPDATE SET
                        content_hash = excluded.content_hash,
                        last_indexed_hash = excluded.last_indexed_hash,
                        last_indexed_at = excluded.last_indexed_at,
                        status = excluded.status,
                        error_message = NULL,
                        retry_count = 0
                    """,
                    (
                        project_id,
                        file_path,
                        content_hash,
                        content_hash,
                        language,
                        now,
                        FileStatus.INDEXED.value,
                    ),
                )

                # 2. Remove obsolete chunks
                if chunk_ids_to_remove:
                    placeholders = ",".join("?" for _ in chunk_ids_to_remove)
                    self._conn.execute(
                        f"DELETE FROM chunks WHERE chunk_id IN ({placeholders})",
                        chunk_ids_to_remove,
                    )

                # 3. Add new chunks
                for chunk in chunks_to_add:
                    self._conn.execute(
                        """
                        INSERT OR REPLACE INTO chunks (
                            chunk_id, file_path, chunk_index, chunk_hash, created_at
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            chunk.chunk_id,
                            file_path,
                            chunk.chunk_index,
                            chunk.chunk_hash,
                            now,
                        ),
                    )

    def delete_file_record(self, file_path: str) -> list[str]:
        """Delete file record and associated chunks, returning deleted chunk IDs."""
        with self._lock:
            with self._conn:
                rows = self._conn.execute(
                    "SELECT chunk_id FROM chunks WHERE file_path = ?", (file_path,)
                ).fetchall()
                chunk_ids = [r["chunk_id"] for r in rows]

                self._conn.execute("DELETE FROM chunks WHERE file_path = ?", (file_path,))
                self._conn.execute("DELETE FROM files WHERE file_path = ?", (file_path,))
                return chunk_ids

    def get_all_tracked_files(self) -> dict[str, FileIndexRecord]:
        """Return a mapping of file_path -> FileIndexRecord."""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM files").fetchall()
            result = {}
            for r in rows:
                result[r["file_path"]] = FileIndexRecord(
                    project_id=r["project_id"],
                    file_path=r["file_path"],
                    content_hash=r["content_hash"],
                    last_indexed_hash=r["last_indexed_hash"],
                    language=r["language"],
                    last_indexed_at=r["last_indexed_at"],
                    status=FileStatus(r["status"]),
                    retry_count=r["retry_count"],
                    error_message=r["error_message"],
                    index_version=r["index_version"],
                )
            return result

    def get_stats(self) -> dict[str, int]:
        with self._lock:
            total_files = self._conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
            indexed = self._conn.execute(
                "SELECT COUNT(*) FROM files WHERE status = ?",
                (FileStatus.INDEXED.value,),
            ).fetchone()[0]
            pending = self._conn.execute(
                "SELECT COUNT(*) FROM files WHERE status = ?",
                (FileStatus.PENDING.value,),
            ).fetchone()[0]
            processing = self._conn.execute(
                "SELECT COUNT(*) FROM files WHERE status = ?",
                (FileStatus.PROCESSING.value,),
            ).fetchone()[0]
            failed = self._conn.execute(
                "SELECT COUNT(*) FROM files WHERE status = ?",
                (FileStatus.FAILED.value,),
            ).fetchone()[0]
            total_chunks = self._conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]

            return {
                "total_files": total_files,
                "indexed": indexed,
                "pending": pending,
                "processing": processing,
                "failed": failed,
                "total_chunks": total_chunks,
            }

    def set_state(self, key: str, value: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO sync_state (key, value, updated_at) VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                    """,
                    (key, value, now),
                )

    def get_state(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM sync_state WHERE key = ?", (key,)
            ).fetchone()
            return row["value"] if row else None
