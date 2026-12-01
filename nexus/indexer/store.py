from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from langchain_core.documents import Document

from nexus.indexer.models import ChunkInfo
from rag.store import Store

logger = logging.getLogger("nexus.indexer.store")


class CodebaseVectorStore:
    """Vector database adapter for codebase chunk embeddings."""

    def __init__(
        self,
        persist_dir: Path | str,
        collection_name: str = "codebase",
        embedding_model: str = "mxbai-embed-large:latest",
    ) -> None:
        self.persist_dir = str(Path(persist_dir).resolve())
        self.collection_name = collection_name
        self.embedding_model = embedding_model
        self._store = Store(
            collection_name=self.collection_name,
            embedding_model=self.embedding_model,
            persist_directory=self.persist_dir,
        )

    def upsert_chunks(self, chunks: list[ChunkInfo]) -> int:
        """Upsert semantic chunks into Chroma with deterministic IDs."""
        if not chunks:
            return 0

        documents = []
        ids = []

        for chunk in chunks:
            content = f"// File: {chunk.file_path} (Language: {chunk.metadata.get('language', 'text')})\n{chunk.content}"
            documents.append(
                Document(
                    page_content=content,
                    metadata=chunk.metadata,
                )
            )
            ids.append(chunk.chunk_id)

        try:
            return self._store.add(documents=documents, ids=ids)
        except Exception as e:
            logger.error("Failed to upsert chunks into vector store: %s", e)
            raise

    def delete_chunks(self, chunk_ids: list[str]) -> int:
        """Delete obsolete chunk vectors from Chroma."""
        if not chunk_ids:
            return 0
        try:
            self._store.delete(ids=chunk_ids)
            return len(chunk_ids)
        except Exception as e:
            logger.error("Failed to delete chunks from vector store: %s", e)
            raise

    def search(
        self,
        query: str,
        k: int = 5,
        filter_path: str | None = None,
    ) -> list[Document]:
        """Perform semantic similarity search on the codebase."""
        try:
            return self._store.search(query=query, k=k)
        except Exception as e:
            logger.error("Vector search failed: %s", e)
            return []

    def search_with_scores(
        self,
        query: str,
        k: int = 5,
    ) -> list[tuple[Document, float]]:
        try:
            return self._store.search_with_scores(query=query, k=k)
        except Exception as e:
            logger.error("Vector search with score failed: %s", e)
            return []
