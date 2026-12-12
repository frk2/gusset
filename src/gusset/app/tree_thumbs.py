"""The model tree's part thumbnails, fetched off the UI thread (``part_thumbnails.py`` says how they are drawn).

The tree asks for a row's image when it builds the row (``request``): an image read before this session is handed back
at once; otherwise one thread reads it from the project's cache, or has the kernel worker draw it there first (a part
it has not drawn before: a new or changed part, the first open), and ``ready`` gives it to the tree, which paints it.
Cached files go before renders, so a reopened project's images all come in a moment; a render waits for the kernel
like any other request, so a build the user started is held up by at most one of them. Without a kernel or a project
(``kernel``, ``cache_dir``) nothing is asked for and the rows keep their empty slot."""

from __future__ import annotations

import itertools
import os
import queue
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from ..part_thumbnails import settings, thumbnail_path

MEMORY_LIMIT = 600  # images kept for this session (the oldest go first)


class TreeThumbs(QObject):
    ready = Signal(str, QImage)  # the image's key (its PNG's path) and the image, sized for ``size`` logical pixels
    _done = Signal(str, object)  # from the thread: the key, and the PNG's bytes or None

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.kernel = None
        self.cache_dir: Path | None = None  # the open project's ``shared_cache_dir``
        cfg = settings()
        self.cfg = cfg
        self.size = int(cfg.get("size", 30))
        self.images: dict[str, QImage] = {}
        self.failed: set[str] = set()
        self.pending: set[str] = set()
        self.renders = 0  # drawn by the kernel this session (the rest were read from the cache)
        self._queue: queue.PriorityQueue = queue.PriorityQueue()
        self._order = itertools.count()
        self._thread: threading.Thread | None = None
        self.closed = False
        self._done.connect(self._on_done)

    def request(self, brep_hash: str | None, brep: str | None, finish: dict[str, Any]) -> tuple[str | None,
                                                                                                QImage | None]:
        """The key of this body's image, and the image when it is here already (else it comes by ``ready``)."""
        if not brep_hash or not brep or self.cache_dir is None or self.closed:
            return None, None
        path = thumbnail_path(self.cache_dir, brep_hash, finish, self.cfg)
        key = str(path)
        if key in self.images:
            return key, self.images[key]
        if key in self.failed or key in self.pending:
            return key, None
        if self.kernel is None and not path.is_file():
            return None, None
        self.pending.add(key)
        self._queue.put((0 if path.is_file() else 1, next(self._order), key, brep, finish))
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, daemon=True, name="tree-thumbs")
            self._thread.start()
        return key, None

    def shutdown(self) -> None:
        self.closed = True
        self._queue.put((-1, -1, None, None, None))

    # -------------------------------------------------------------- the thread
    def _work(self) -> None:
        while True:
            _first, _n, key, brep, finish = self._queue.get()
            if key is None or self.closed:
                return
            path = Path(key)
            data = None
            try:
                if path.is_file():
                    os.utime(path)  # recently used: the cache keeps it (``part_thumbnails.LIMIT``)
                elif self.kernel is not None and Path(brep).is_file():
                    self.kernel.part_thumbnail(brep, finish, path)
                    self.renders += 1
                data = path.read_bytes()  # only bytes here: Qt decodes it on the UI thread (``_on_done``)
            except Exception:  # noqa: BLE001 - a row without its image, never an error
                data = None
            if self.closed:
                return
            try:
                self._done.emit(key, data)
            except RuntimeError:  # the tree went away while it drew
                return

    # -------------------------------------------------------------- results (UI thread)
    def _on_done(self, key: str, data: bytes | None) -> None:
        """A thumbnail's PNG in, decoded here on the UI thread (a 72 px PNG: a fraction of a millisecond). Decoded on
        the thread, a probe hung with the thread inside QImage.fromData and the UI thread blocked in its event loop."""
        self.pending.discard(key)
        img = QImage.fromData(data, "PNG") if data else None
        if img is None or img.isNull():
            self.failed.add(key)
            return
        img.setDevicePixelRatio(max(1.0, img.width() / self.size))
        self.images[key] = img
        while len(self.images) > MEMORY_LIMIT:
            self.images.pop(next(iter(self.images)))
        self.ready.emit(key, img)
