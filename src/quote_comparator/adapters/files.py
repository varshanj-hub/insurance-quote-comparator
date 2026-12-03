"""Local file storage (S3-ready interface)."""

from __future__ import annotations

from pathlib import Path


class LocalFileStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, relative_path: str, data: bytes) -> str:
        target = self.path(relative_path)
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_bytes(data)
        return target

    def path(self, relative_path: str) -> str:
        root = self.root.resolve()
        resolved = (root / relative_path).resolve()
        # compare path components, not string prefixes: "<root>_other" must not pass as inside "<root>"
        if resolved == root or not resolved.is_relative_to(root):
            raise ValueError("Path escapes the file store")
        return str(resolved)
