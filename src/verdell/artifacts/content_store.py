"""Content-addressed bytes. An artifact row points here by hash; the bytes outlive any workspace or transcript."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path


class ContentStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, digest: str) -> Path:
        return self.root / "sha256" / digest[:2] / digest

    def put(self, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        path = self._path(digest)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=path.parent)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, path)
        return f"sha256:{digest}"

    def put_stream(self, chunks, *, limit: int) -> tuple[str, int]:
        """Store bytes as they arrive (an upload), hashing on the way, never holding the whole file in memory.
        Raises ``ValueError`` past ``limit`` bytes (the partial file is removed)."""
        writer = self.writer(limit=limit)
        try:
            for chunk in chunks:
                writer.write(chunk)
        except BaseException:
            writer.abort()
            raise
        return writer.finish()

    def writer(self, *, limit: int) -> "StreamWriter":
        (self.root / "incoming").mkdir(parents=True, exist_ok=True)
        return StreamWriter(self, limit)

    def head(self, content_hash: str, size: int = 65536) -> bytes:
        with open(self.path_of(content_hash), "rb") as fh:
            return fh.read(size)

    def path_of(self, content_hash: str) -> Path:
        """Where the bytes are, for streaming a large file in ranges. Written once and verified on write; callers
        that need the verified bytes use :meth:`get`."""
        algo, _, digest = content_hash.partition(":")
        if algo != "sha256" or not digest or not all(c in "0123456789abcdef" for c in digest):
            raise ValueError(f"unsupported content hash {content_hash!r}")
        return self._path(digest)

    def get(self, content_hash: str) -> bytes:
        algo, _, digest = content_hash.partition(":")
        if algo != "sha256" or not digest:
            raise ValueError(f"unsupported content hash {content_hash!r}")
        data = self._path(digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise IOError(f"content store corruption for {content_hash}")
        return data


class StreamWriter:
    """One upload arriving in pieces: written to a private temporary file and hashed as it comes, then moved to its
    content address. Past the limit it stops, removes what it wrote, and raises ``ValueError``."""

    def __init__(self, store: ContentStore, limit: int) -> None:
        self._store, self._limit = store, limit
        self._hash = hashlib.sha256()
        self.size = 0
        fd, self._tmp = tempfile.mkstemp(dir=store.root / "incoming")
        self._fh = os.fdopen(fd, "wb")

    def write(self, chunk: bytes) -> None:
        if not chunk:
            return
        self.size += len(chunk)
        if self.size > self._limit:
            self.abort()
            raise ValueError(f"Files over {self._limit // 1_000_000} MB are not accepted.")
        self._hash.update(chunk)
        self._fh.write(chunk)

    def abort(self) -> None:
        if not self._fh.closed:
            self._fh.close()
        if os.path.exists(self._tmp):
            os.unlink(self._tmp)

    def finish(self) -> tuple[str, int]:
        self._fh.close()
        digest = self._hash.hexdigest()
        path = self._store._path(digest)
        if path.exists():
            os.unlink(self._tmp)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(self._tmp, path)
        return f"sha256:{digest}", self.size
