"""The long-running atta daemon (PRD F1, §4).

Lifecycle: a startup scan-diff catches everything that changed while the daemon
was down (§6.1), then the FSEvents watcher feeds the work queue while a single
low-QoS worker drains it sequentially. Idle = sleep when the queue is empty
(model unloading is #026, deliberately not here).

The §4 降級 contract is absolute: a poisoned image, a failed model load, or a
burst of errors is logged, marked, and skipped — the loop keeps running. The
daemon must never die from pipeline trouble; if the *process* dies, launchd's
``KeepAlive`` relaunches it.
"""

from __future__ import annotations

import logging
import signal
import threading
from logging.handlers import RotatingFileHandler

from atta import db, indexer, launchd, server, summarizer, watcher
from atta.errors import AttaError
from atta.models.manager import MANAGER

log = logging.getLogger("atta.daemon")

IDLE_SECONDS = 2.0  # nap between drains when the queue is empty
_LOG_MAX_BYTES = 5_000_000
_LOG_BACKUPS = 3


def serve(conn, *, stop_event, idle: float = IDLE_SECONDS, startup_scan: bool = True) -> None:
    """Run the drain loop until ``stop_event`` is set. Pure of process/signal setup.

    A startup scan-diff enqueues catch-up work, then each iteration drains all
    pending jobs and sleeps when there was nothing to do. Every step is wrapped so
    a single failure never breaks the loop (§4).
    """
    if startup_scan:
        try:
            enqueued = indexer.scan_and_enqueue(conn)
            log.info("startup scan-diff enqueued %d job(s)", enqueued)
        except Exception:
            log.exception("startup scan-diff failed; continuing")

    while not stop_event.is_set():
        try:
            counts = indexer.drain_pending(conn)
        except Exception:
            log.exception("drain iteration failed; continuing")
            counts = {}

        try:  # §6.3: summarize folders that crossed the thresholds after the drain
            n = summarizer.run_summaries(conn)
            if n:
                log.info("summarized %d collection(s)", n)
        except Exception:
            log.exception("summary pass failed; continuing")

        if sum(counts.values()) == 0:
            if MANAGER.maybe_unload():  # free GPU/RAM after 5 idle minutes (§6.4)
                log.info("idle — unloaded models")
            stop_event.wait(idle)  # queue empty — nap, woken early by stop


def run(*, foreground: bool = False) -> None:
    """Process entry point for ``atta daemon run`` (and the launchd agent).

    Configures logging, starts the watcher, and serves the drain loop until a
    SIGTERM/SIGINT (launchd sends SIGTERM on ``bootout``) stops it cleanly.
    """
    _configure_logging(foreground)
    path = db.resolve_db_path()
    if not path.exists():
        raise AttaError(f"no atta index at {path} — run `atta init` first.")

    stop_event = threading.Event()
    _install_signal_handlers(stop_event)

    watch_daemon = watcher.Watcher(lambda: db.get_db(path))
    watch_daemon.start()
    query_server = server.QueryServer(lambda: db.get_db(path))
    query_server.start()
    conn = db.get_db(path)
    log.info("atta daemon started (db=%s, query socket=%s)", path, query_server.path)
    try:
        serve(conn, stop_event=stop_event)
    finally:
        query_server.stop()
        watch_daemon.stop()
        conn.close()
        log.info("atta daemon stopped")


def _install_signal_handlers(stop_event: threading.Event) -> None:
    def handler(_signum, _frame):
        stop_event.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, handler)


def _configure_logging(foreground: bool) -> None:
    root = logging.getLogger("atta")
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    if foreground:
        handler: logging.Handler = logging.StreamHandler()
        root.setLevel(logging.DEBUG)
    else:
        log_file = launchd.log_path()
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(log_file, maxBytes=_LOG_MAX_BYTES, backupCount=_LOG_BACKUPS)
        root.setLevel(logging.INFO)
    handler.setFormatter(fmt)
    root.addHandler(handler)
