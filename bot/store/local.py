import fnmatch
import os
from pathlib import Path

from .base import FileInfo, ScriptStore, SearchMatch


class LocalScriptStore(ScriptStore):
    """ScriptStore implementation for local filesystem."""

    def __init__(self, base_path: str | Path):
        """Initialize with a base directory path.

        Args:
            base_path: Root directory containing Pine scripts
        """
        self.base_path = Path(base_path).expanduser().resolve()
        if not self.base_path.exists():
            raise ValueError(f"Base path does not exist: {self.base_path}")

    def _resolve_path(self, path: str) -> Path:
        """Resolve a relative path to absolute, ensuring it's within base_path."""
        resolved = (self.base_path / path).resolve()
        # Security: ensure path doesn't escape base directory
        if not str(resolved).startswith(str(self.base_path)):
            raise ValueError(f"Path escapes base directory: {path}")
        return resolved

    async def list_files(self, pattern: str = "*.pine") -> list[FileInfo]:
        """List all files matching the pattern."""
        results = []
        for root, _, files in os.walk(self.base_path):
            for filename in files:
                if fnmatch.fnmatch(filename, pattern):
                    full_path = Path(root) / filename
                    rel_path = full_path.relative_to(self.base_path)
                    results.append(FileInfo(path=str(rel_path), name=filename))
        return sorted(results, key=lambda f: f.path)

    async def read_file(self, path: str) -> str | None:
        """Read file contents."""
        try:
            resolved = self._resolve_path(path)
            if not resolved.is_file():
                return None
            return resolved.read_text(encoding="utf-8")
        except (ValueError, OSError):
            return None

    async def search(self, query: str) -> list[SearchMatch]:
        """Search for query string across all .pine files."""
        matches = []
        query_lower = query.lower()

        for root, _, files in os.walk(self.base_path):
            for filename in files:
                if not filename.endswith(".pine"):
                    continue

                full_path = Path(root) / filename
                rel_path = str(full_path.relative_to(self.base_path))

                try:
                    content = full_path.read_text(encoding="utf-8")
                    for line_num, line in enumerate(content.splitlines(), start=1):
                        if query_lower in line.lower():
                            matches.append(
                                SearchMatch(
                                    file_path=rel_path,
                                    line_number=line_num,
                                    line_content=line.strip(),
                                )
                            )
                except OSError:
                    continue

        return matches

    async def file_exists(self, path: str) -> bool:
        """Check if file exists."""
        try:
            resolved = self._resolve_path(path)
            return resolved.is_file()
        except ValueError:
            return False
