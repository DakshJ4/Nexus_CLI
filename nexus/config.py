from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

NEXUS_DIR_NAME = ".nexus"
CONFIG_FILE_NAME = "config.json"
METADATA_FILE_NAME = "metadata.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "version": "0.1.0",
    "model": "qwen2.5-coder:7b",
    "embedding_model": "mxbai-embed-large:latest",
    "temperature": 0.1,
    "max_iterations": 10,
}


def find_workspace_root(start_path: Path | str | None = None) -> Path:
    """Find the registered Nexus workspace root by checking start_path and parents.

    Falls back to current working directory if no .nexus configuration is found.
    """
    current = Path(start_path or Path.cwd()).expanduser().resolve()
    for directory in [current, *current.parents]:
        nexus_dir = directory / NEXUS_DIR_NAME
        config_file = nexus_dir / CONFIG_FILE_NAME
        if nexus_dir.is_dir() and config_file.is_file():
            return directory

    return current


def is_nexus_initialized(workspace_root: Path | str) -> bool:
    """Check if the given workspace has been initialized with Nexus."""
    root = Path(workspace_root).resolve()
    config_file = root / NEXUS_DIR_NAME / CONFIG_FILE_NAME
    return config_file.is_file()


def save_config(workspace_root: Path | str, config_updates: dict[str, Any] | None = None) -> Path:
    """Save configuration to .nexus/config.json in the specified workspace root."""
    root = Path(workspace_root).resolve()
    nexus_dir = root / NEXUS_DIR_NAME
    nexus_dir.mkdir(parents=True, exist_ok=True)

    config_file = nexus_dir / CONFIG_FILE_NAME

    config = DEFAULT_CONFIG.copy()
    if config_file.is_file():
        try:
            existing = json.loads(config_file.read_text(encoding="utf-8"))
            config.update(existing)
        except Exception:
            pass

    if config_updates:
        config.update(config_updates)

    config["root_path"] = str(root)
    config["updated_at"] = datetime.now(timezone.utc).isoformat()
    if "created_at" not in config:
        config["created_at"] = datetime.now(timezone.utc).isoformat()

    config_file.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return config_file

def load_config(workspace_root: Path | str | None = None) -> dict[str, Any]:
    """Load configuration from the workspace root or return defaults."""
    root = find_workspace_root(workspace_root)
    config_file = root / NEXUS_DIR_NAME / CONFIG_FILE_NAME

    if not config_file.is_file():
        cfg = DEFAULT_CONFIG.copy()
        cfg["root_path"] = str(root)
        cfg["initialized"] = False
        return cfg

    try:
        data = json.loads(config_file.read_text(encoding="utf-8"))
        merged = DEFAULT_CONFIG.copy()
        merged.update(data)
        merged["root_path"] = str(root)
        merged["initialized"] = True
        return merged
    except Exception:
        cfg = DEFAULT_CONFIG.copy()
        cfg["root_path"] = str(root)
        cfg["initialized"] = False
        return cfg