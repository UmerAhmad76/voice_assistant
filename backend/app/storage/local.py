"""Local-disk AudioStorage (dev). Idempotent writes, path-traversal-safe keys."""
import os
from functools import lru_cache
from pathlib import Path
from typing import Iterator

from app.core.config import get_settings
from app.storage.base import validate_key


class LocalAudioStorage:
    def __init__(self, root) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.root / validate_key(key)

    def put(self, key: str, data: bytes) -> str:
        p = self._path(key)
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(f".tmp{os.getpid()}")
            tmp.write_bytes(data)
            os.replace(tmp, p)
        return f"local://{key}"

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def iter_keys(self) -> Iterator[tuple[str, float]]:
        for p in (self.root / "audio").glob("*/*.wav"):
            yield p.relative_to(self.root).as_posix(), p.stat().st_mtime


@lru_cache
def get_storage() -> LocalAudioStorage:
    return LocalAudioStorage(get_settings().audio_storage_dir)