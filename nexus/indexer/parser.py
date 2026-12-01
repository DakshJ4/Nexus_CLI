from __future__ import annotations

import hashlib
from pathlib import Path

from langchain_text_splitters import Language, RecursiveCharacterTextSplitter

from nexus.indexer.models import ChunkInfo

EXTENSION_TO_LANG: dict[str, Language | str] = {
    ".py": Language.PYTHON,
    ".js": Language.JS,
    ".jsx": Language.JS,
    ".ts": Language.TS,
    ".tsx": Language.TS,
    ".html": Language.HTML,
    ".md": Language.MARKDOWN,
    ".markdown": Language.MARKDOWN,
    ".rs": Language.RUST,
    ".go": Language.GO,
    ".java": Language.JAVA,
    ".c": Language.C,
    ".cpp": Language.CPP,
    ".cc": Language.CPP,
    ".h": Language.CPP,
    ".hpp": Language.CPP,
    ".cs": Language.CSHARP,
    ".php": Language.PHP,
    ".rb": Language.RUBY,
    ".sh": "shell",
    ".bash": "shell",
    ".ps1": Language.POWERSHELL,
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".sql": "sql",
}


def compute_content_hash(text: str) -> str:
    """Calculate deterministic SHA-256 hash of a string."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def detect_language(file_path: str | Path) -> str:
    ext = Path(file_path).suffix.lower()
    lang = EXTENSION_TO_LANG.get(ext)
    if isinstance(lang, Language):
        return lang.value
    elif isinstance(lang, str):
        return lang
    return "text"


def get_splitter_for_file(file_path: str | Path, chunk_size: int = 1000, chunk_overlap: int = 150):
    ext = Path(file_path).suffix.lower()
    lang = EXTENSION_TO_LANG.get(ext)

    if isinstance(lang, Language):
        try:
            return RecursiveCharacterTextSplitter.from_language(
                language=lang,
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
            )
        except Exception:
            pass

    # Generic code/text fallback
    return RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=["\n\n", "\nclass ", "\ndef ", "\nfunction ", "\n", " ", ""],
    )


def parse_and_chunk(
    file_path: str,
    content: str,
    project_id: str,
    chunk_size: int = 1000,
    chunk_overlap: int = 150,
) -> tuple[str, list[ChunkInfo]]:
    """Parse content into semantic chunks with deterministic IDs."""
    language = detect_language(file_path)
    if not content or not content.strip():
        return language, []

    splitter = get_splitter_for_file(file_path, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    raw_chunks = splitter.split_text(content)

    chunks: list[ChunkInfo] = []
    for idx, text in enumerate(raw_chunks):
        chunk_hash = compute_content_hash(text)
        # Stable chunk ID combining project, file path, chunk index and chunk content hash prefix
        chunk_id = hashlib.sha256(
            f"{project_id}:{file_path}:{idx}:{chunk_hash[:16]}".encode("utf-8")
        ).hexdigest()

        metadata = {
            "file_path": file_path,
            "language": language,
            "chunk_index": idx,
            "project_id": project_id,
            "chunk_hash": chunk_hash,
        }

        chunks.append(
            ChunkInfo(
                chunk_id=chunk_id,
                file_path=file_path,
                chunk_index=idx,
                chunk_hash=chunk_hash,
                content=text,
                metadata=metadata,
            )
        )

    return language, chunks
