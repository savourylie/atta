"""Live filesystem watcher (PRD F1, §6.1 執行中) — feeds the work queue.

Watches every ``watched_folders`` root with ``watchdog``'s native FSEvents
backend. The hard part is noise, not watching: a 400-image folder drop is an
event storm, files are still being written when their first event fires, and
editors spew temp files. Two defenses keep the queue clean:

* **Coalescing** — events accumulate in an :class:`EventBatch`; a batch only
  flushes after a quiet window (no new events for ~2 s), so a burst becomes one
  enqueue pass.
* **Settle check** — before flushing, any still-growing file (size changing
  between two samples) defers the whole batch, so partial files never reach the
  pipeline.

On flush the watcher does NOT trust individual event types. It re-derives jobs
through :func:`atta.indexer.scan_diff` scoped to the affected roots, so renames,
delete+create-of-identical-content, and missed/duplicate events all resolve to
correct add/change/delete/move jobs via #022's hash rules. The watcher only
enqueues; the daemon's drain loop (#024) consumes.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from atta import indexer, scanner, watch

log = logging.getLogger(__name__)

QUIET_WINDOW = 2.0  # seconds of no new events before a batch flushes (§ coalescing)
SETTLE_INTERVAL = 0.5  # seconds between the two size samples of the settle check
WATCH_REFRESH = 30.0  # seconds between re-reading watched_folders (AC5)
LOOP_TICK = 0.25  # how often the flush loop wakes


class EventBatch:
    """Thread-safe set of affected paths with each path's last-event time.

    The observer thread records; the flush loop reads/drains. ``is_due`` is true
    once no new event has arrived for ``quiet`` seconds.
    """

    def __init__(self) -> None:
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def record(self, path: str, now: float) -> None:
        with self._lock:
            self._last[str(path)] = now

    def paths(self) -> list[str]:
        with self._lock:
            return list(self._last)

    def is_due(self, now: float, quiet: float = QUIET_WINDOW) -> bool:
        with self._lock:
            return bool(self._last) and (now - max(self._last.values())) >= quiet

    def drain(self) -> list[str]:
        with self._lock:
            paths = list(self._last)
            self._last.clear()
            return paths


def settled(paths: Iterable[str], *, interval: float = SETTLE_INTERVAL, sleep=time.sleep) -> bool:
    """True if every still-present file in ``paths`` has a size stable across two
    samples taken ``interval`` apart.

    Sizes are sampled for the whole batch, then a *single* sleep, then re-sampled —
    so a 400-file drop costs one quiet interval, not one per file. Missing paths are
    ignored here (deletes are handled by their absence in the scan-diff). A file that
    vanishes mid-check counts as unsettled, deferring the batch one more window.
    """
    first: dict[str, int] = {}
    for path in paths:
        try:
            first[path] = os.path.getsize(path)
        except OSError:
            continue  # missing now (e.g. a delete) — not a partial-write concern
    if not first:
        return True
    sleep(interval)
    for path, size in first.items():
        try:
            if os.path.getsize(path) != size:
                return False  # still growing
        except OSError:
            return False  # disappeared mid-check — re-check next window
    return True


def affected_roots(watched: Iterable[Path | str], paths: Iterable[str]) -> list[Path | str]:
    """The subset of watched roots that contain at least one of ``paths``."""
    path_list = list(paths)
    hits = []
    for root in watched:
        root_str = str(root)
        prefix = root_str.rstrip(os.sep) + os.sep
        if any(p == root_str or p.startswith(prefix) for p in path_list):
            hits.append(root)
    return hits


def flush(
    conn,
    batch: EventBatch,
    watched: Iterable[Path | str],
    now: float,
    *,
    quiet: float = QUIET_WINDOW,
    settle_interval: float = SETTLE_INTERVAL,
    sleep=time.sleep,
) -> int | None:
    """Flush a due, settled batch into jobs. Returns enqueued count, or None.

    Returns None when the batch isn't due yet, or when a file is still being
    written (the whole batch is deferred another quiet window). Otherwise drains
    the batch and enqueues via a scan-diff scoped to the affected roots.
    """
    if not batch.is_due(now, quiet):
        return None

    paths = batch.paths()
    if not settled(paths, interval=settle_interval, sleep=sleep):
        for path in paths:  # something is still growing — wait another window
            batch.record(path, now)
        return None

    drained = batch.drain()
    watched_list = list(watched)
    roots = affected_roots(watched_list, drained) or watched_list
    return indexer.scan_and_enqueue(conn, roots)


class _Handler(FileSystemEventHandler):
    """Records whitelisted, non-hidden file events into an :class:`EventBatch`."""

    def __init__(self, batch: EventBatch, clock: Callable[[], float] = time.monotonic) -> None:
        self._batch = batch
        self._clock = clock

    def _record(self, raw_path) -> None:
        path = Path(os.fsdecode(raw_path))
        if path.name.startswith("."):  # .DS_Store and other hidden files (AC4)
            return
        if not scanner.is_image_path(path):
            return
        self._batch.record(str(path), self._clock())

    def on_created(self, event) -> None:
        if not event.is_directory:
            self._record(event.src_path)

    def on_modified(self, event) -> None:
        if not event.is_directory:
            self._record(event.src_path)

    def on_deleted(self, event) -> None:
        if not event.is_directory:
            self._record(event.src_path)

    def on_moved(self, event) -> None:
        if event.is_directory:
            return
        self._record(event.src_path)  # old path → may become a delete/move
        dest = getattr(event, "dest_path", None)
        if dest:
            self._record(dest)  # new path → may become an add/move


class Watcher:
    """Runs the FSEvents observer + flush loop. Enqueues only; never processes.

    ``conn_factory`` returns a fresh DB connection used solely by the watcher's
    own thread (SQLite connections are single-thread). Watch-list changes are
    picked up by re-reading ``watched_folders`` every ``poll`` seconds (AC5).
    """

    def __init__(
        self,
        conn_factory: Callable[[], object],
        *,
        quiet: float = QUIET_WINDOW,
        poll: float = WATCH_REFRESH,
    ) -> None:
        self._conn_factory = conn_factory
        self._quiet = quiet
        self._poll = poll
        self._batch = EventBatch()
        self._observer = Observer()
        self._handler = _Handler(self._batch)
        self._scheduled: dict[str, object] = {}  # root path → watchdog watch handle
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._observer.start()
        self._thread = threading.Thread(target=self._run, name="atta-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._observer.stop()
        self._observer.join(timeout=5)

    def _run(self) -> None:
        conn = self._conn_factory()
        try:
            self._reschedule(conn)
            last_refresh = time.monotonic()
            while not self._stop.is_set():
                now = time.monotonic()
                try:
                    flush(conn, self._batch, watch.list_watches(conn), now, quiet=self._quiet)
                    if now - last_refresh >= self._poll:
                        self._reschedule(conn)
                        last_refresh = now
                except Exception:  # the watcher must never crash the daemon (§4)
                    log.exception("watcher flush/refresh failed; continuing")
                self._stop.wait(LOOP_TICK)
        finally:
            conn.close()

    def _reschedule(self, conn) -> None:
        """Schedule observers for newly-watched folders; drop removed ones (AC5)."""
        current = {str(r) for r in watch.list_watches(conn)}
        for root in list(self._scheduled):
            if root not in current:
                self._observer.unschedule(self._scheduled.pop(root))
        for root in current:
            if root not in self._scheduled and os.path.isdir(root):
                self._scheduled[root] = self._observer.schedule(self._handler, root, recursive=True)
