"""Warm query socket for the daemon (PRD §7.2 latency budget).

The §7.1 budget — p50 < 500 ms — assumes "模型常駐於 daemon，入口層走 socket 查詢
以免每次冷啟動". The daemon exposes a unix-domain socket whose models stay warm;
``atta search`` uses it when the daemon is up and silently falls back to the cold
in-process path when it isn't (the CLI stays self-sufficient, §8).

Protocol (boring on purpose): one JSON request line in
(``{"query": ..., "limit": ...}``), one §7.3 JSON response line out, then close.
Each query :meth:`touch`es the #026 idle timer so interactive use keeps models
warm. The server runs single-request-at-a-time on its own thread + connection
(SQLite is single-thread); the per-query model work is already serialized by the
#026 lock, so concurrency buys nothing here.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import threading
from pathlib import Path

from atta import db, output
from atta import search as search_mod
from atta.models.manager import MANAGER

log = logging.getLogger(__name__)

_ACCEPT_TIMEOUT = 0.5  # how often the accept loop checks the stop flag
_MAX_REQUEST_BYTES = 1 << 16  # a query line is tiny; cap to avoid unbounded reads
_RECV_CHUNK = 4096
DEFAULT_CLIENT_TIMEOUT = 5.0  # client waits this long, then falls back to cold path


def socket_path() -> Path:
    """The query socket, alongside the index (so ``$ATTA_DB`` overrides move it too)."""
    return db.resolve_db_path().parent / "query.sock"


def _read_line(sock: socket.socket, *, limit: int = _MAX_REQUEST_BYTES) -> str:
    """Read bytes up to the first newline (or ``limit``) and return them decoded."""
    chunks: list[bytes] = []
    total = 0
    while total < limit:
        chunk = sock.recv(_RECV_CHUNK)
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if b"\n" in chunk:
            break
    data = b"".join(chunks)
    return data.split(b"\n", 1)[0].decode("utf-8", "replace")


class QueryServer:
    """A unix-socket server that answers ``{query, limit}`` with §7.3 JSON.

    ``conn_factory`` returns a fresh DB connection used only by the server thread.
    """

    def __init__(self, conn_factory, *, path: Path | None = None) -> None:
        self._conn_factory = conn_factory
        self._path = path or socket_path()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def path(self) -> Path:
        return self._path

    def start(self) -> None:
        self._thread = threading.Thread(target=self._serve, name="atta-query", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _serve(self) -> None:
        conn = self._conn_factory()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        _unlink_quietly(self._path)  # clear a stale socket from a previous run
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(str(self._path))
            server.listen(16)
            server.settimeout(_ACCEPT_TIMEOUT)
        except OSError:
            # e.g. AF_UNIX path too long — disable warm search, keep the daemon alive
            # (queries fall back to the cold in-process path, §4/§8).
            log.exception("could not bind query socket at %s; warm search disabled", self._path)
            server.close()
            conn.close()
            return
        try:
            log.info("query socket listening at %s", self._path)
            while not self._stop.is_set():
                try:
                    client, _ = server.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                with client:
                    try:
                        self._handle(conn, client)
                    except Exception:  # one bad query must never down the socket (§4)
                        log.exception("query handler failed")
        finally:
            server.close()
            _unlink_quietly(self._path)
            conn.close()

    def _handle(self, conn, client: socket.socket) -> None:
        line = _read_line(client)
        if not line.strip():
            return
        try:
            request = json.loads(line)
            query = str(request.get("query", ""))
            limit = int(request.get("limit", 20))
        except (json.JSONDecodeError, TypeError, ValueError):
            client.sendall(b'{"error": "bad request"}\n')
            return
        MANAGER.touch()  # an interactive query keeps the models warm (§6.4)
        results = search_mod.search(conn, query, image_limit=limit)
        payload = output.search_to_json(conn, results)
        client.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))


def query(
    query_text: str,
    limit: int = 20,
    *,
    path: Path | None = None,
    timeout: float = DEFAULT_CLIENT_TIMEOUT,
) -> dict | None:
    """Ask the daemon's warm socket for results. Return the §7.3 payload, or None.

    None means "no live daemon" (missing/stale socket, refused connection, timeout,
    or a malformed reply) — the caller should fall back to the cold in-process path.
    """
    sock_path = path or socket_path()
    if not sock_path.exists():
        return None
    request = json.dumps({"query": query_text, "limit": limit}) + "\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(timeout)
            client.connect(str(sock_path))
            client.sendall(request.encode("utf-8"))
            line = _read_line(client)
    except (OSError, TimeoutError):
        return None
    if not line.strip():
        return None
    try:
        payload = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or "images" not in payload or "collections" not in payload:
        return None  # an error reply or anything off-contract → fall back
    return payload


def _unlink_quietly(path: Path) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass
