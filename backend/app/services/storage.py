"""Private file storage. Files live under data/uploads and are never served directly."""
from __future__ import annotations

import re
import secrets
import shutil
from pathlib import Path

from app.config import Settings

_KEY_RE = re.compile(r"^[0-9a-f]{32}\.(pdf|png|jpg)$")


class Storage:
    def __init__(self, settings: Settings) -> None:
        self.uploads_dir = settings.uploads_dir
        self.pages_dir = settings.pages_dir

    def save(self, data: bytes, extension: str) -> str:
        """Write bytes under a random internal file name and return the storage key."""
        ext = extension.lower()
        if ext == ".jpeg":
            ext = ".jpg"
        if ext not in (".pdf", ".png", ".jpg"):
            raise ValueError("Unsupported storage extension.")
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        for _ in range(5):
            key = f"{secrets.token_hex(16)}{ext}"
            path = self.uploads_dir / key
            try:
                with open(path, "xb") as handle:
                    handle.write(data)
                return key
            except FileExistsError:
                continue
        raise RuntimeError("Could not allocate a storage file name.")

    def path_for(self, storage_key: str) -> Path:
        if not _KEY_RE.match(storage_key):
            raise ValueError("Invalid storage key.")
        return self.uploads_dir / storage_key

    def exists(self, storage_key: str) -> bool:
        try:
            return self.path_for(storage_key).is_file()
        except ValueError:
            return False

    def read(self, storage_key: str) -> bytes:
        return self.path_for(storage_key).read_bytes()

    def delete(self, storage_key: str) -> bool:
        """Delete the stored file. A missing file is not an error."""
        try:
            path = self.path_for(storage_key)
        except ValueError:
            return False
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False

    def pages_dir_for(self, storage_key: str) -> Path:
        try:
            stem = Path(storage_key).stem
        except ValueError:
            return self.pages_dir
        return self.pages_dir / stem

    def delete_derived_pages(self, storage_key: str) -> None:
        """Remove derived page images for a document if any exist."""
        shutil.rmtree(self.pages_dir_for(storage_key), ignore_errors=True)
