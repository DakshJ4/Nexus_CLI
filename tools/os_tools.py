from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable


class OSFunctions:
    """A registry of safe, text-callable filesystem operations bounded to an allowed root."""

    def __init__(self, allowed_root: str | Path | None = None) -> None:
        self._root = Path(allowed_root or Path.cwd()).expanduser().resolve()
        if not self._root.exists() or not self._root.is_dir():
            raise NotADirectoryError(f"Allowed root is not a directory: {self._root}")

        # Public registry: key = operation name, value = bound function.
        self.registry: dict[str, Callable[..., Any]] = {
            "list_directory": self.__list_directory,
            "read_file": self.__read_file,
            "write_file": self.__write_file,
            "create_directory": self.__create_directory,
            "delete_file": self.__delete_file,
            "copy_file": self.__copy_file,
            "move_file": self.__move_file,
            "file_exists": self.__file_exists,
            "get_file_info": self.__get_file_info,
        }

    @property
    def root(self) -> Path:
        return self._root

    def __resolve_path(self, raw_path: str, *, must_exist: bool = False) -> Path:
        """Resolve a path and reject traversal or symlink escape outside root."""
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError("path must be a non-empty string")

        candidate = Path(raw_path).expanduser()
        if not candidate.is_absolute():
            candidate = self._root / candidate

        resolved = candidate.resolve(strict=must_exist)
        try:
            resolved.relative_to(self._root)
        except ValueError:
            raise PermissionError(
                f"Access denied: path must remain inside workspace scope {self._root}"
            ) from None
        return resolved

    @staticmethod
    def __entry_info(path: Path) -> dict[str, Any]:
        stat = path.stat()
        return {
            "name": path.name,
            "path": str(path),
            "type": "directory" if path.is_dir() else "file",
            "size": stat.st_size,
            "modified_time": stat.st_mtime,
        }

    def __list_directory(self, path: str = ".") -> list[dict[str, Any]]:
        """List files and directories inside path."""
        directory = self.__resolve_path(path, must_exist=True)
        if not directory.is_dir():
            raise NotADirectoryError(str(directory))
        return [
            self.__entry_info(item)
            for item in sorted(directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        ]

    def __read_file(self, path: str) -> str:
        """Read a UTF-8 text file."""
        file_path = self.__resolve_path(path, must_exist=True)
        if not file_path.is_file():
            raise IsADirectoryError(str(file_path))
        return file_path.read_text(encoding="utf-8")

    def __write_file(self, path: str, content: str) -> dict[str, Any]:
        """Create or overwrite a UTF-8 text file."""
        if not isinstance(content, str):
            raise TypeError("content must be a string")
        file_path = self.__resolve_path(path)
        if file_path.exists() and file_path.is_dir():
            raise IsADirectoryError(str(file_path))
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding="utf-8")
        return {"status": "written", "path": str(file_path), "bytes": file_path.stat().st_size}

    def __create_directory(self, path: str) -> dict[str, Any]:
        """Create a directory, including missing parent directories."""
        directory = self.__resolve_path(path)
        directory.mkdir(parents=True, exist_ok=True)
        return {"status": "created", "path": str(directory), "type": "directory"}

    def __delete_file(self, path: str) -> dict[str, Any]:
        """Delete a file. Directories are deliberately not accepted."""
        file_path = self.__resolve_path(path, must_exist=True)
        if not file_path.is_file():
            raise IsADirectoryError(f"delete_file only deletes files: {file_path}")
        file_path.unlink()
        return {"status": "deleted", "path": str(file_path)}

    def __copy_file(self, source: str, destination: str) -> dict[str, Any]:
        """Copy a file and preserve its metadata."""
        src = self.__resolve_path(source, must_exist=True)
        dst = self.__resolve_path(destination)
        if not src.is_file():
            raise IsADirectoryError(f"copy_file requires a file source: {src}")
        if not dst.parent.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() and dst.is_dir():
            raise IsADirectoryError(str(dst))
        shutil.copy2(src, dst)
        return {"status": "copied", "source": str(src), "destination": str(dst)}

    def __move_file(self, source: str, destination: str) -> dict[str, Any]:
        """Move or rename a file."""
        src = self.__resolve_path(source, must_exist=True)
        dst = self.__resolve_path(destination)
        if not src.is_file():
            raise IsADirectoryError(f"move_file requires a file source: {src}")
        if not dst.parent.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() and dst.is_dir():
            raise IsADirectoryError(str(dst))
        shutil.move(str(src), str(dst))
        return {"status": "moved", "source": str(src), "destination": str(dst)}

    def __file_exists(self, path: str) -> dict[str, Any]:
        """Check whether a file or directory exists."""
        target = self.__resolve_path(path)
        exists = target.exists()
        return {
            "exists": exists,
            "path": str(target),
            "type": "directory" if (exists and target.is_dir()) else ("file" if exists else "none"),
        }

    def __get_file_info(self, path: str) -> dict[str, Any]:
        """Get metadata about a file or directory."""
        target = self.__resolve_path(path, must_exist=True)
        return self.__entry_info(target)

    def execute(self, func_name: str, **kwargs) -> Any:
        """Execute a tool from registry by name."""
        if func_name not in self.registry:
            raise ValueError(f"Unknown operation '{func_name}'. Available: {list(self.registry.keys())}")
        return self.registry[func_name](**kwargs)

    # Public convenience methods
    def list_directory(self, path: str = ".") -> list[dict[str, Any]]:
        return self.__list_directory(path)

    def read_file(self, path: str) -> str:
        return self.__read_file(path)

    def write_file(self, path: str, content: str) -> dict[str, Any]:
        return self.__write_file(path, content)

    def create_directory(self, path: str) -> dict[str, Any]:
        return self.__create_directory(path)

    def delete_file(self, path: str) -> dict[str, Any]:
        return self.__delete_file(path)

    def copy_file(self, source: str, destination: str) -> dict[str, Any]:
        return self.__copy_file(source, destination)

    def move_file(self, source: str, destination: str) -> dict[str, Any]:
        return self.__move_file(source, destination)

    def file_exists(self, path: str) -> dict[str, Any]:
        return self.__file_exists(path)

    def get_file_info(self, path: str) -> dict[str, Any]:
        return self.__get_file_info(path)
