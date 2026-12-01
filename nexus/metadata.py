from __future__ import annotations

import json
import os
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nexus.config import METADATA_FILE_NAME, NEXUS_DIR_NAME

# Ignore patterns for project scanning
IGNORE_DIRS = {
    ".git",
    ".nexus",
    ".venv",
    "venv",
    "env",
    ".env",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "chroma_db",
    "dist",
    "build",
    ".idea",
    ".vscode",
}

IGNORE_EXTENSIONS = {
    ".pyc",
    ".pyo",
    ".pyd",
    ".lock",
    ".sqlite3",
    ".bin",
    ".exe",
    ".dll",
    ".so",
    ".dylib",
}

EXTENSION_TO_LANGUAGE = {
    ".py": "Python",
    ".js": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript (React)",
    ".jsx": "JavaScript (React)",
    ".json": "JSON",
    ".md": "Markdown",
    ".html": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".rs": "Rust",
    ".go": "Go",
    ".java": "Java",
    ".c": "C",
    ".cpp": "C++",
    ".h": "C/C++ Header",
    ".hpp": "C++ Header",
    ".cs": "C#",
    ".php": "PHP",
    ".rb": "Ruby",
    ".sh": "Shell",
    ".bash": "Bash",
    ".ps1": "PowerShell",
    ".sql": "SQL",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".toml": "TOML",
    ".dockerfile": "Dockerfile",
}

MANIFEST_FILES = [
    "pyproject.toml",
    "setup.py",
    "requirements.txt",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "Dockerfile",
    "docker-compose.yml",
    "Makefile",
    "README.md",
    ".gitignore",
]


def _get_git_info(workspace_root: Path) -> dict[str, Any]:
    """Retrieve git branch and commit info if in a git repo."""
    git_dir = workspace_root / ".git"
    if not git_dir.exists():
        return {"is_git_repo": False}

    try:
        branch = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=workspace_root,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()

        commit = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=workspace_root,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()

        status = subprocess.check_output(
            ["git", "status", "--porcelain"],
            cwd=workspace_root,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()

        return {
            "is_git_repo": True,
            "branch": branch,
            "commit": commit,
            "has_uncommitted_changes": bool(status),
        }
    except Exception:
        return {"is_git_repo": True, "error": "Could not query git details"}


def collect_project_metadata(workspace_root: Path | str) -> dict[str, Any]:
    """Scan workspace root and gather file statistics, languages, manifests, and git status."""
    root = Path(workspace_root).resolve()

    extension_counts: Counter[str] = Counter()
    language_counts: Counter[str] = Counter()
    total_files = 0
    total_directories = 0
    total_bytes = 0
    detected_manifests = []
    top_level_structure = []

    # Check for known manifests in root
    for manifest_name in MANIFEST_FILES:
        if (root / manifest_name).is_file():
            detected_manifests.append(manifest_name)

    # Top-level entries
    for entry in sorted(root.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if entry.name in IGNORE_DIRS:
            continue
        top_level_structure.append({
            "name": entry.name,
            "type": "directory" if entry.is_dir() else "file",
        })

    # Deep scan
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS]
        total_directories += len(dirnames)

        for filename in filenames:
            file_path = Path(dirpath) / filename
            ext = file_path.suffix.lower()

            if ext in IGNORE_EXTENSIONS:
                continue

            total_files += 1
            extension_counts[ext or "[no extension]"] += 1

            lang = EXTENSION_TO_LANGUAGE.get(ext)
            if lang:
                language_counts[lang] += 1

            try:
                total_bytes += file_path.stat().st_size
            except OSError:
                pass

    # Determine primary languages with percentages
    total_lang_files = sum(language_counts.values()) or 1
    language_percentages = {
        lang: round((count / total_lang_files) * 100, 1)
        for lang, count in language_counts.most_common(5)
    }

    primary_language = language_counts.most_common(1)[0][0] if language_counts else "Unknown"

    git_info = _get_git_info(root)

    metadata: dict[str, Any] = {
        "project_name": root.name,
        "root_path": str(root),
        "scanned_at": datetime.now(timezone.utc).isoformat(),
        "stats": {
            "total_files": total_files,
            "total_directories": total_directories,
            "total_size_bytes": total_bytes,
            "formatted_size": f"{total_bytes / (1024 * 1024):.2f} MB" if total_bytes > 1024 * 1024 else f"{total_bytes / 1024:.2f} KB",
        },
        "primary_language": primary_language,
        "language_percentages": language_percentages,
        "top_extensions": dict(extension_counts.most_common(8)),
        "manifests": detected_manifests,
        "top_level_structure": top_level_structure,
        "git": git_info,
    }

    return metadata


def save_metadata(workspace_root: Path | str, metadata: dict[str, Any]) -> Path:
    """Save metadata dictionary to .nexus/metadata.json."""
    root = Path(workspace_root).resolve()
    nexus_dir = root / NEXUS_DIR_NAME
    nexus_dir.mkdir(parents=True, exist_ok=True)
    metadata_file = nexus_dir / METADATA_FILE_NAME
    metadata_file.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    return metadata_file


def load_metadata(workspace_root: Path | str | None = None) -> dict[str, Any] | None:
    """Load metadata dictionary from .nexus/metadata.json if available."""
    from nexus.config import find_workspace_root

    root = find_workspace_root(workspace_root)
    metadata_file = root / NEXUS_DIR_NAME / METADATA_FILE_NAME
    if not metadata_file.is_file():
        return None
    try:
        return json.loads(metadata_file.read_text(encoding="utf-8"))
    except Exception:
        return None
