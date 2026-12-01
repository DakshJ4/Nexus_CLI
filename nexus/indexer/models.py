from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Any


class Priority(IntEnum):
    """Indexing queue priorities."""
    P0 = 0  # Critical: required for current Nexus task / on-demand freshness
    P1 = 1  # High: recently modified files from watcher or agent edits
    P2 = 2  # Normal: pending files from initial scan
    P3 = 3  # Low: full reconciliation and maintenance


class FileStatus(str, Enum):
    """Status of a file in the indexing manifest."""
    PENDING = "pending"
    PROCESSING = "processing"
    INDEXED = "indexed"
    FAILED = "failed"
    DELETED = "deleted"


@dataclass
class ChunkInfo:
    """Represents an indexed semantic chunk of code or text."""
    chunk_id: str
    file_path: str
    chunk_index: int
    chunk_hash: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class FileIndexRecord:
    """Metadata record for a tracked file in the SQLite manifest."""
    project_id: str
    file_path: str
    content_hash: str
    last_indexed_hash: str | None = None
    language: str = "text"
    last_indexed_at: str | None = None
    status: FileStatus = FileStatus.PENDING
    retry_count: int = 0
    error_message: str | None = None
    index_version: int = 1


@dataclass
class IndexerStatus:
    """Observability status of the auto-indexing subsystem."""
    total_discovered_files: int = 0
    total_indexed_files: int = 0
    pending_files: int = 0
    currently_processing_files: int = 0
    failed_files: int = 0
    total_chunks: int = 0
    last_successful_sync: str | None = None
    last_full_reconciliation: str | None = None
    queue_size: int = 0
    is_running: bool = False
    is_watcher_active: bool = False
    current_activity: str = "idle"
