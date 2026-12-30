"""Private file storage. Files live under data/uploads and are never served directly."""
from __future__ import annotations

import os
import re
import secrets
import shutil
import tempfile
from pathlib import Path

from app.config import Settings

_KEY_RE = re.compile(r"\A[0-9a-f]{32}\.(pdf|png|jpg)\Z")


def validate_storage_key(storage_key: str) -> str:
    if not isinstance(storage_key, str) or not _KEY_RE.fullmatch(storage_key):
        raise ValueError("Invalid storage key.")
    return storage_key


def ensure_contained(root: Path, candidate: Path) -> Path:
    """Resolve both paths and ensure candidate stays strictly inside root."""
    root_resolved = root.resolve()
    candidate_resolved = candidate.resolve()
    if candidate_resolved == root_resolved or not candidate_resolved.is_relative_to(root_resolved):
        raise ValueError("Path escapes its storage root.")
    return candidate_resolved


def atomic_write_bytes(target: Path, data: bytes) -> None:
    """Atomically write bytes via a sibling temp file and os.replace()."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".tmp-", suffix=".part")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp_path, target)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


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
            path = ensure_contained(self.uploads_dir, self.uploads_dir / key)
            try:
                with open(path, "xb") as handle:
                    handle.write(data)
                return key
            except FileExistsError:
                continue
        raise RuntimeError("Could not allocate a storage file name.")

    def path_for(self, storage_key: str) -> Path:
        key = validate_storage_key(storage_key)
        return ensure_contained(self.uploads_dir, self.uploads_dir / key)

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
        key = validate_storage_key(storage_key)
        stem = key.split(".", 1)[0]
        return ensure_contained(self.pages_dir, self.pages_dir / stem)

    def delete_derived_pages(self, storage_key: str) -> bool:
        """Remove derived page images for a valid document storage key only.

        Returns True if the directory was removed, False if it did not exist or
        the key was invalid. Raises OSError if removal fails.
        """
        try:
            target = self.pages_dir_for(storage_key)
        except ValueError:
            return False
        if not target.exists():
            return False
        shutil.rmtree(target)
        return True
