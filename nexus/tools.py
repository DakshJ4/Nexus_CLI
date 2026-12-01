from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from tools.os_tools import OSFunctions


class ReadFileInput(BaseModel):
    path: str = Field(description="Relative or absolute path of the file to read inside workspace.")


class WriteFileInput(BaseModel):
    path: str = Field(description="Relative or absolute path of the file to create or overwrite.")
    content: str = Field(description="Complete textual content to write to the file.")


class ListDirectoryInput(BaseModel):
    path: str = Field(default=".", description="Path of the directory to list (defaults to workspace root '.').")


class FileExistsInput(BaseModel):
    path: str = Field(description="Path of the file or directory to check.")


class GetFileInfoInput(BaseModel):
    path: str = Field(description="Path of the file or directory to inspect.")


class SearchCodeInput(BaseModel):
    query: str = Field(description="Text or regex to search for across files.")
    path: str = Field(default=".", description="Subdirectory to search inside (defaults to workspace root).")
    max_results: int = Field(default=20, description="Maximum number of matches to return.")


class SemanticCodeSearchInput(BaseModel):
    query: str = Field(description="Semantic / natural language description of code, logic, function or class to search for.")
    k: int = Field(default=4, description="Number of relevant code chunks to return.")


class DeleteFileInput(BaseModel):
    path: str = Field(description="Path of the file to delete.")


class CreateDirectoryInput(BaseModel):
    path: str = Field(description="Path of the directory to create.")


class NexusToolbox:
    """Provides workspace-scoped tools for agent execution."""

    def __init__(self, workspace_root: Path | str) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.os_funcs = OSFunctions(allowed_root=self.workspace_root)

    def read_file(self, path: str) -> str:
        try:
            return self.os_funcs.read_file(path)
        except Exception as e:
            return f"Error reading file '{path}': {e}"

    def write_file(self, path: str, content: str) -> str:
        try:
            result = self.os_funcs.write_file(path, content)
            # Notify auto-indexer of file modification
            try:
                from nexus.indexer import get_auto_indexer
                indexer = get_auto_indexer(self.workspace_root, start_services=False)
                indexer.mark_dirty(path)
            except Exception:
                pass
            return f"Successfully wrote {result['bytes']} bytes to {result['path']}"
        except Exception as e:
            return f"Error writing file '{path}': {e}"

    def list_directory(self, path: str = ".") -> str:
        try:
            entries = self.os_funcs.list_directory(path)
            if not entries:
                return f"Directory '{path}' is empty."
            lines = [f"{'[DIR] ' if e['type'] == 'directory' else '[FILE]'} {e['name']} ({e['size']} bytes)" for e in entries]
            return "\n".join(lines)
        except Exception as e:
            return f"Error listing directory '{path}': {e}"

    def file_exists(self, path: str) -> str:
        try:
            res = self.os_funcs.file_exists(path)
            if res["exists"]:
                return f"Path exists as a {res['type']}: {res['path']}"
            return f"Path does not exist: {res['path']}"
        except Exception as e:
            return f"Error checking file exists: {e}"

    def get_file_info(self, path: str) -> str:
        try:
            info = self.os_funcs.get_file_info(path)
            return json.dumps(info, indent=2)
        except Exception as e:
            return f"Error getting file info: {e}"

    def create_directory(self, path: str) -> str:
        try:
            res = self.os_funcs.create_directory(path)
            return f"Created directory: {res['path']}"
        except Exception as e:
            return f"Error creating directory: {e}"

    def delete_file(self, path: str) -> str:
        try:
            res = self.os_funcs.delete_file(path)
            try:
                from nexus.indexer import get_auto_indexer
                indexer = get_auto_indexer(self.workspace_root, start_services=False)
                indexer.remove_file(path)
            except Exception:
                pass
            return f"Deleted file: {res['path']}"
        except Exception as e:
            return f"Error deleting file: {e}"

    def search_code(self, query: str, path: str = ".", max_results: int = 20) -> str:
        """Search text/regex across files within the allowed root."""
        from nexus.metadata import IGNORE_DIRS, IGNORE_EXTENSIONS

        try:
            search_dir = (self.workspace_root / path).resolve()
            search_dir.relative_to(self.workspace_root)
        except ValueError:
            return f"Access denied: path '{path}' must be inside workspace {self.workspace_root}"

        matches = []
        try:
            pattern = re.compile(query, re.IGNORECASE)
        except re.error:
            pattern = re.compile(re.escape(query), re.IGNORECASE)

        for current_dir, dirnames, filenames in os_walk_filtered(search_dir, IGNORE_DIRS):
            for filename in filenames:
                file_path = Path(current_dir) / filename
                if file_path.suffix.lower() in IGNORE_EXTENSIONS:
                    continue
                try:
                    rel_path = file_path.relative_to(self.workspace_root)
                    with file_path.open("r", encoding="utf-8", errors="ignore") as f:
                        for line_num, line in enumerate(f, 1):
                            if pattern.search(line):
                                matches.append(f"{rel_path}:{line_num}: {line.strip()[:140]}")
                                if len(matches) >= max_results:
                                    return f"Found {len(matches)}+ matches (truncated):\n" + "\n".join(matches)
                except Exception:
                    continue

        if not matches:
            return f"No matches found for '{query}' in {path}."
        return f"Found {len(matches)} matches:\n" + "\n".join(matches)

    def semantic_code_search(self, query: str, k: int = 4) -> str:
        """Perform semantic search across indexed codebase chunks using vector embeddings."""
        try:
            from nexus.indexer import get_auto_indexer
            indexer = get_auto_indexer(self.workspace_root)
            results = indexer.search(query=query, k=k)
            if not results:
                return f"No semantic code matches found for '{query}'."

            formatted = []
            for i, doc in enumerate(results, 1):
                rel_file = doc.metadata.get("file_path", "unknown")
                lang = doc.metadata.get("language", "text")
                snippet = doc.page_content.strip()
                formatted.append(f"### Match {i}: {rel_file} ({lang})\n```\n{snippet}\n```")
            return "\n\n".join(formatted)
        except Exception as e:
            return f"Semantic search failed: {e}"

    def get_langchain_tools(self) -> list[StructuredTool]:
        """Convert methods into LangChain StructuredTools for tool calling."""
        return [
            StructuredTool.from_function(
                func=self.list_directory,
                name="list_directory",
                description="List files and subdirectories in a directory path within workspace.",
                args_schema=ListDirectoryInput,
            ),
            StructuredTool.from_function(
                func=self.read_file,
                name="read_file",
                description="Read and return the text content of a file in the workspace.",
                args_schema=ReadFileInput,
            ),
            StructuredTool.from_function(
                func=self.write_file,
                name="write_file",
                description="Create a new file or overwrite existing file with content.",
                args_schema=WriteFileInput,
            ),
            StructuredTool.from_function(
                func=self.file_exists,
                name="file_exists",
                description="Check if a file or directory exists at the given path.",
                args_schema=FileExistsInput,
            ),
            StructuredTool.from_function(
                func=self.get_file_info,
                name="get_file_info",
                description="Get metadata (size, type, modification time) for a file or directory.",
                args_schema=GetFileInfoInput,
            ),
            StructuredTool.from_function(
                func=self.search_code,
                name="search_code",
                description="Search for exact keywords or regex across files in the workspace.",
                args_schema=SearchCodeInput,
            ),
            StructuredTool.from_function(
                func=self.semantic_code_search,
                name="semantic_code_search",
                description="Search codebase semantically using vector embeddings to find functions, classes, and logic by conceptual description.",
                args_schema=SemanticCodeSearchInput,
            ),
            StructuredTool.from_function(
                func=self.create_directory,
                name="create_directory",
                description="Create a directory path within the workspace.",
                args_schema=CreateDirectoryInput,
            ),
            StructuredTool.from_function(
                func=self.delete_file,
                name="delete_file",
                description="Delete a file within the workspace (use carefully).",
                args_schema=DeleteFileInput,
            ),
        ]


def os_walk_filtered(top: Path, ignore_dirs: set[str]):
    import os
    for root, dirs, files in os.walk(top):
        dirs[:] = [d for d in dirs if d not in ignore_dirs]
        yield root, dirs, files
