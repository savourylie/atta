"""Shared SQLite connection helper — atta's single source of truth (PRD §4).

Every read and write in the system goes through :func:`get_db`, which opens the
one ``atta.db``, enables WAL + a busy timeout, loads the pinned sqlite-vec
extension, and verifies the runtime can actually support the schema:

* SQLite >= 3.43 — required for ``contentless_delete=1`` FTS5 tables (TICKET-002).
* sqlite-vec == 0.1.9 — pinned per PRD §8 (0.1.10-alpha has breaking changes).

The whole DB is disposable (PRD §1 可拋棄性): ``rm atta.db*`` then ``atta init``
&& ``atta index`` rebuilds everything from the original files, which are never
touched.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import sqlite_vec

__all__ = ["AttaError", "default_db_path", "get_db", "resolve_db_path"]

# sqlite-vec is pinned to 0.1.9 (PRD §8). vec_version() returns e.g. "v0.1.9".
REQUIRED_VEC_VERSION = "0.1.9"
# contentless_delete=1 FTS5 tables require SQLite 3.43+ (TICKET-002 criterion).
MIN_SQLITE_VERSION = (3, 43, 0)

_BUSY_TIMEOUT_MS = 5000


class AttaError(RuntimeError):
    """A user-facing atta failure carrying an actionable message."""


def default_db_path() -> Path:
    """The default index location under macOS Application Support."""
    return Path.home() / "Library" / "Application Support" / "atta" / "atta.db"


def resolve_db_path() -> Path:
    """Resolve the atta.db path: ``$ATTA_DB`` if set, else the default path."""
    override = os.environ.get("ATTA_DB")
    if override:
        return Path(override).expanduser()
    return default_db_path()


def _check_sqlite_version() -> None:
    if sqlite3.sqlite_version_info < MIN_SQLITE_VERSION:
        want = ".".join(str(p) for p in MIN_SQLITE_VERSION)
        raise AttaError(
            f"SQLite {want}+ is required for contentless-delete FTS5, but this "
            f"interpreter links SQLite {sqlite3.sqlite_version}. Run atta through "
            f"the uv-managed CPython (`uv run atta ...`)."
        )


def _load_sqlite_vec(conn: sqlite3.Connection) -> None:
    try:
        conn.enable_load_extension(True)
    except AttributeError as exc:  # pragma: no cover - guarded by TICKET-001
        raise AttaError(
            "This Python was built without sqlite3 extension loading "
            "(enable_load_extension). Run atta through the uv-managed CPython "
            "(`uv run atta ...`)."
        ) from exc
    try:
        sqlite_vec.load(conn)
    finally:
        # Re-disable: only sqlite-vec should ever be loaded.
        conn.enable_load_extension(False)

    version = conn.execute("SELECT vec_version()").fetchone()[0]
    if str(version).lstrip("v") != REQUIRED_VEC_VERSION:
        raise AttaError(
            f"sqlite-vec {REQUIRED_VEC_VERSION} is required (PRD §8), but "
            f"{version!r} is loaded. Pin `sqlite-vec==0.1.9`."
        )


def get_db(path: Path | str | None = None) -> sqlite3.Connection:
    """Open the atta database with WAL, busy timeout, and sqlite-vec loaded.

    The parent directory is created if missing. Raises :class:`AttaError` if the
    runtime cannot support the schema (old SQLite, missing extension loading, or
    the wrong sqlite-vec version).
    """
    _check_sqlite_version()
    db_path = Path(path).expanduser() if path is not None else resolve_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    _load_sqlite_vec(conn)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}")
    return conn
