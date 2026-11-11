"""Bounded per-process caches for rendered images and their Telegram file IDs.

Keys identify the exact image content (every rendered value, or an immutable stored asset), so
a hit can never show a stale balance, count or banner. Telegram file IDs are reusable by the
bot that uploaded them; a rejected ID is forgotten and the image is uploaded again.
"""

import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass


@dataclass(frozen=True)
class Photo:
    """An image identified by `key`; `load` runs in a worker thread only on a cache miss.

    `keep` stores the bytes too (small rendered images); large banners keep only a file ID.
    """

    key: Hashable
    load: Callable[[], bytes]
    filename: str = "dashboard.png"
    keep: bool = True


class _Bounded[V]:
    """Thread-safe LRU bounded by entry count and, optionally, by total byte size."""

    def __init__(self, capacity: int, *, max_bytes: int | None = None) -> None:
        self._capacity, self._max_bytes, self._bytes = capacity, max_bytes, 0
        self._items: OrderedDict[Hashable, V] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _size(value: object) -> int:
        return len(value) if isinstance(value, bytes | str) else 0

    def get(self, key: Hashable) -> V | None:
        with self._lock:
            value = self._items.get(key)
            if value is not None:
                self._items.move_to_end(key)
            return value

    def put(self, key: Hashable, value: V) -> None:
        size = self._size(value)
        if self._max_bytes is not None and size > self._max_bytes:
            return
        with self._lock:
            previous = self._items.pop(key, None)
            self._bytes += size - (self._size(previous) if previous is not None else 0)
            self._items[key] = value
            while len(self._items) > self._capacity or (
                self._max_bytes is not None and self._bytes > self._max_bytes
            ):
                _, evicted = self._items.popitem(last=False)
                self._bytes -= self._size(evicted)

    def discard(self, key: Hashable) -> None:
        with self._lock:
            value = self._items.pop(key, None)
            if value is not None:
                self._bytes -= self._size(value)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._bytes = 0

    def __len__(self) -> int:
        return len(self._items)


class PhotoCache:
    def __init__(
        self, *, images: int = 256, image_bytes: int = 4 * 1024 * 1024, file_ids: int = 2048
    ) -> None:
        self.images: _Bounded[bytes] = _Bounded(images, max_bytes=image_bytes)
        self.file_ids: _Bounded[str] = _Bounded(file_ids)
        # Issue #95: the file_unique_id of each image, to recognise a message already showing it.
        self.unique_ids: _Bounded[str] = _Bounded(file_ids)
        # Rendering is GIL-bound, so one lock costs no throughput and stops duplicate
        # concurrent renders of the same image.
        self._render = threading.Lock()

    def content(self, photo: Photo) -> bytes:
        cached = self.images.get(photo.key)
        if cached is not None:
            return cached
        if not photo.keep:
            return photo.load()
        with self._render:
            cached = self.images.get(photo.key)
            if cached is None:
                cached = photo.load()
                self.images.put(photo.key, cached)
            return cached

    def clear(self) -> None:
        self.images.clear()
        self.file_ids.clear()
        self.unique_ids.clear()


photos = PhotoCache()
