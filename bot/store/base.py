from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class SearchMatch:
    """A single search match result."""

    file_path: str
    line_number: int
    line_content: str


@dataclass
class FileInfo:
    """Basic file information."""

    path: str
    name: str


class ScriptStore(ABC):
    """Abstract interface for Pine Script storage backends.

    Implementations can read from local filesystem, GitHub repos, etc.
    """

    @abstractmethod
    async def list_files(self, pattern: str = "*.pine") -> list[FileInfo]:
        """List all Pine script files.

        Args:
            pattern: Glob pattern to filter files (default: *.pine)

        Returns:
            List of FileInfo objects
        """
        pass

    @abstractmethod
    async def read_file(self, path: str) -> str | None:
        """Read the contents of a file.

        Args:
            path: Relative path to the file

        Returns:
            File contents as string, or None if not found
        """
        pass

    @abstractmethod
    async def search(self, query: str) -> list[SearchMatch]:
        """Search across all .pine files for a query string.

        Args:
            query: Text to search for

        Returns:
            List of SearchMatch objects with file, line number, and content
        """
        pass

    @abstractmethod
    async def file_exists(self, path: str) -> bool:
        """Check if a file exists.

        Args:
            path: Relative path to check

        Returns:
            True if file exists
        """
        pass
