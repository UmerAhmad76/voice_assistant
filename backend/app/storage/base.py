"""Audio storage interface: content-addressed keys (audio/<2-hex>/<sha256>.wav) and URIs (local://<key>)."""
import re
from typing import Iterator, Protocol

_KEY_RE = re.compile(r"^audio/([0-9a-f]{2})/([0-9a-f]{64})\.wav$")


def audio_key(sha256_hex: str) -> str:
    return f"audio/{sha256_hex[:2]}/{sha256_hex}.wav"


def key_from_uri(uri: str) -> str:
    prefix = "local://"
    if not uri.startswith(prefix):
        raise ValueError(f"unsupported storage uri: {uri}")
    return uri[len(prefix):]


def validate_key(key: str) -> str:
    m = _KEY_RE.match(key)
    if not m or m.group(2)[:2] != m.group(1):
        raise ValueError(f"invalid storage key: {key!r}")
    return key


class AudioStorage(Protocol):
    def put(self, key: str, data: bytes) -> str: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...
    def iter_keys(self) -> Iterator[tuple[str, float]]: ...