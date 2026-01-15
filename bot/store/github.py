import fnmatch
from base64 import b64decode
from urllib.parse import quote

import httpx

from .base import FileInfo, ScriptStore, SearchMatch


class GitHubScriptStore(ScriptStore):
    """ScriptStore implementation for GitHub repositories.

    Uses GitHub Trees API for fast recursive listing.
    Uses GitHub Code Search API for searching (with fallback to local scan).
    """

    API_BASE = "https://api.github.com"

    def __init__(
        self,
        owner: str,
        repo: str,
        ref: str = "main",
        root_path: str = "",
        token: str | None = None,
    ):
        """Initialize GitHub store.

        Args:
            owner: Repository owner (user or org)
            repo: Repository name
            ref: Branch, tag, or commit SHA (default: main)
            root_path: Subdirectory to treat as root (e.g., "strategies")
            token: GitHub personal access token (required for private repos)
        """
        self.owner = owner
        self.repo = repo
        self.ref = ref
        self.root_path = root_path.strip("/")
        self.token = token

        self._headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if token:
            self._headers["Authorization"] = f"Bearer {token}"

    def _make_url(self, endpoint: str) -> str:
        """Build full API URL."""
        return f"{self.API_BASE}/repos/{self.owner}/{self.repo}/{endpoint}"

    def _filter_path(self, path: str) -> str | None:
        """Filter and strip root_path prefix. Returns None if outside root."""
        if self.root_path:
            if not path.startswith(self.root_path + "/"):
                return None
            return path[len(self.root_path) + 1 :]
        return path

    def _full_path(self, rel_path: str) -> str:
        """Convert relative path back to full repo path."""
        if self.root_path:
            return f"{self.root_path}/{rel_path}"
        return rel_path

    async def list_files(self, pattern: str = "*.pine") -> list[FileInfo]:
        """List files using GitHub Trees API (recursive)."""
        url = self._make_url(f"git/trees/{self.ref}?recursive=1")

        async with httpx.AsyncClient() as client:
            resp = await client.get(url, headers=self._headers, timeout=30)
            resp.raise_for_status()
            data = resp.json()

        results = []
        for item in data.get("tree", []):
            if item.get("type") != "blob":
                continue

            path = item["path"]
            rel_path = self._filter_path(path)
            if rel_path is None:
                continue

            filename = rel_path.rsplit("/", 1)[-1]
            if fnmatch.fnmatch(filename, pattern):
                results.append(FileInfo(path=rel_path, name=filename))

        return sorted(results, key=lambda f: f.path)

    async def read_file(self, path: str) -> str | None:
        """Read file contents via Contents API."""
        full_path = self._full_path(path)
        url = self._make_url(f"contents/{quote(full_path, safe='/')}?ref={self.ref}")

        async with httpx.AsyncClient() as client:
            resp = await client.get(url, headers=self._headers, timeout=30)
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            data = resp.json()

        if data.get("type") != "file":
            return None

        encoding = data.get("encoding")
        content = data.get("content", "")

        if encoding == "base64":
            return b64decode(content).decode("utf-8")
        return content

    async def search(self, query: str) -> list[SearchMatch]:
        """Search for query string.

        Tries GitHub Code Search first (faster, but limited).
        Falls back to downloading and scanning files if needed.
        """
        matches = []

        # Try GitHub Code Search API first
        if self.token:
            matches = await self._github_code_search(query)
            if matches:
                return matches

        # Fallback: scan files locally
        return await self._local_scan_search(query)

    async def _github_code_search(self, query: str) -> list[SearchMatch]:
        """Use GitHub Code Search API."""
        # Build search query
        repo_qualifier = f"repo:{self.owner}/{self.repo}"
        path_qualifier = f"path:{self.root_path}/" if self.root_path else ""
        ext_qualifier = "extension:pine"
        search_query = f"{query} {repo_qualifier} {path_qualifier} {ext_qualifier}"

        url = f"{self.API_BASE}/search/code?q={quote(search_query)}&per_page=50"

        async with httpx.AsyncClient() as client:
            resp = await client.get(url, headers=self._headers, timeout=30)
            if resp.status_code != 200:
                return []  # Fall back to local scan
            data = resp.json()

        matches = []
        query_lower = query.lower()

        # GitHub search returns file matches, we need to fetch actual lines
        for item in data.get("items", []):
            file_path = item.get("path", "")
            rel_path = self._filter_path(file_path)
            if rel_path is None:
                continue

            # Fetch file content to get actual line numbers
            content = await self.read_file(rel_path)
            if content:
                for line_num, line in enumerate(content.splitlines(), start=1):
                    if query_lower in line.lower():
                        matches.append(
                            SearchMatch(
                                file_path=rel_path,
                                line_number=line_num,
                                line_content=line.strip(),
                            )
                        )

        return matches

    async def _local_scan_search(self, query: str) -> list[SearchMatch]:
        """Fallback: list all files and scan contents."""
        matches = []
        query_lower = query.lower()

        files = await self.list_files("*.pine")
        for file_info in files:
            content = await self.read_file(file_info.path)
            if not content:
                continue

            for line_num, line in enumerate(content.splitlines(), start=1):
                if query_lower in line.lower():
                    matches.append(
                        SearchMatch(
                            file_path=file_info.path,
                            line_number=line_num,
                            line_content=line.strip(),
                        )
                    )

        return matches

    async def file_exists(self, path: str) -> bool:
        """Check if file exists via Contents API."""
        full_path = self._full_path(path)
        url = self._make_url(f"contents/{quote(full_path, safe='/')}?ref={self.ref}")

        async with httpx.AsyncClient() as client:
            resp = await client.get(url, headers=self._headers, timeout=30)
            return resp.status_code == 200
