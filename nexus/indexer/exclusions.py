from __future__ import annotations

import fnmatch
from pathlib import Path

# Directories that must never be scanned or indexed
IGNORE_DIRS: set[str] = {
    ".git",
    ".nexus",
    ".venv",
    "venv",
    "env",
    ".env",
    "node_modules",
    "vendor",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "chroma_db",
    "dist",
    "build",
    "wheels",
    ".idea",
    ".vscode",
    ".next",
    ".nuxt",
    "target",
    "bin",
    "obj",
}

# Non-code or binary file extensions
IGNORE_EXTENSIONS: set[str] = {
    # Binaries / Bytecode
    ".pyc", ".pyo", ".pyd", ".exe", ".dll", ".so", ".dylib", ".bin",
    ".class", ".o", ".a", ".lib", ".obj",
    # Databases / Locks / Archives
    ".sqlite3", ".db", ".lock", ".zip", ".tar", ".gz", ".7z", ".rar",
    # Media
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".webp", ".bmp",
    ".mp3", ".mp4", ".wav", ".avi", ".mov", ".flac",
    # Fonts
    ".ttf", ".otf", ".woff", ".woff2", ".eot",
    # Documents / Binaries
    ".pdf", ".docx", ".xlsx", ".pptx",
}

# Sensitive credential / secret file patterns
IGNORE_FILE_PATTERNS: list[str] = [
    ".env*",
    "*credentials*.json",
    "*secret*.json",
    "*id_rsa*",
    "*.pem",
    "*.key",
    "*.pfx",
    "*.p12",
]


def load_gitignore_patterns(workspace_root: Path) -> list[str]:
    """Read .gitignore rules from workspace root if present."""
    gitignore_path = workspace_root / ".gitignore"
    if not gitignore_path.is_file():
        return []

    patterns = []
    try:
        lines = gitignore_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            # Strip trailing slash
            if line.endswith("/"):
                line = line[:-1]
            patterns.append(line)
    except Exception:
        pass
    return patterns


def is_binary_file(file_path: Path) -> bool:
    """Check if file appears to be binary by inspecting first 1024 bytes."""
    try:
        with file_path.open("rb") as f:
            chunk = f.read(1024)
            # Null byte in first 1024 bytes strongly indicates binary content
            if b"\x00" in chunk:
                return True
    except Exception:
        return True
    return False


def is_ignored_path(
    candidate: Path | str,
    workspace_root: Path,
    custom_patterns: list[str] | None = None,
) -> bool:
    """Check whether a path should be excluded from auto-indexing."""
    path = Path(candidate)
    if not path.is_absolute():
        path = (workspace_root / path).resolve()
    else:
        path = path.resolve()

    try:
        rel_path = path.relative_to(workspace_root)
    except ValueError:
        return True  # Outside workspace root is always ignored

    rel_str = rel_path.as_posix()
    parts = rel_path.parts

    # 1. Directory component check
    for part in parts:
        if part in IGNORE_DIRS or part.endswith(".egg-info"):
            return True

    # 2. Extension check
    if path.suffix.lower() in IGNORE_EXTENSIONS:
        return True

    # 3. Secret patterns check
    file_name = path.name
    for pattern in IGNORE_FILE_PATTERNS:
        if fnmatch.fnmatch(file_name, pattern):
            return True

    # 4. Custom / .gitignore patterns check
    if custom_patterns:
        for pat in custom_patterns:
            if fnmatch.fnmatch(file_name, pat) or fnmatch.fnmatch(rel_str, pat):
                return True

    # 5. Binary inspection for existing files
    if path.is_file():
        if path.stat().st_size == 0:
            return True  # Skip 0-byte files
        if path.stat().st_size > 2 * 1024 * 1024:  # 2MB cutoff
            return True
        if is_binary_file(path):
            return True

    return False


def normalize_rel_path(path: str | Path, workspace_root: Path) -> str:
    """Normalize path to a forward-slash relative string, bounded to root."""
    p = Path(path)
    if not p.is_absolute():
        p = (workspace_root / p).resolve()
    else:
        p = p.resolve()

    try:
        rel = p.relative_to(workspace_root)
        return rel.as_posix()
    except ValueError:
        raise PermissionError(f"Path '{path}' escapes workspace scope '{workspace_root}'")
