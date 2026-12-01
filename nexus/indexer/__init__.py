"""Project Auto-Indexer Subsystem for Nexus.

Incremental, self-maintaining codebase indexing and semantic search.
"""

from nexus.indexer.models import FileStatus, IndexerStatus, Priority
from nexus.indexer.service import AutoIndexer, get_auto_indexer

__all__ = [
    "AutoIndexer",
    "get_auto_indexer",
    "Priority",
    "FileStatus",
    "IndexerStatus",
]
