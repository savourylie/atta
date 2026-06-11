"""Watch-list management — the DB-backed list of folders atta indexes.

Watch config lives in the ``watched_folders`` table, never a separate config
file (PRD §4 單一真相). Paths are stored absolute, ``~``-expanded, and
symlink-resolved so the scanner and incremental indexer compare apples to apples.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from atta.errors import AttaError

__all__ = ["normalize_folder", "add_watch", "list_watches", "remove_watch"]


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def normalize_folder(path: Path | str) -> Path:
    """Absolute, ``~``-expanded, symlink-resolved path. Existence not required."""
    return Path(path).expanduser().resolve()


def _is_within(child: Path, parent: Path) -> bool:
    """True if ``child`` equals ``parent`` or is nested under it."""
    return child == parent or parent in child.parents


def list_watches(conn: sqlite3.Connection) -> list[Path]:
    """All watched folders, sorted by path."""
    rows = conn.execute(
        "SELECT folder_path FROM watched_folders ORDER BY folder_path"
    ).fetchall()
    return [Path(row[0]) for row in rows]


def add_watch(conn: sqlite3.Connection, path: Path | str) -> Path:
    """Register a folder to watch, returning its normalized path.

    Rejects (with an actionable :class:`AttaError`): nonexistent paths,
    non-directories, exact duplicates, and paths that overlap an existing watch
    in either direction (nested under, or containing, an already-watched folder).
    """
    folder = normalize_folder(path)
    if not folder.exists():
        raise AttaError(f"path does not exist: {folder}")
    if not folder.is_dir():
        raise AttaError(f"not a directory: {folder}")

    for other in list_watches(conn):
        if folder == other:
            raise AttaError(f"already watching {folder}")
        if _is_within(folder, other):
            raise AttaError(f"{folder} is already covered by watched folder {other}")
        if _is_within(other, folder):
            raise AttaError(
                f"{folder} contains already-watched folder {other}; remove that first"
            )

    conn.execute(
        "INSERT INTO watched_folders (folder_path, added_at) VALUES (?, ?)",
        (str(folder), _now_iso()),
    )
    conn.commit()
    return folder


def remove_watch(conn: sqlite3.Connection, path: Path | str) -> Path:
    """Unregister a watched folder, returning its normalized path.

    Already-indexed assets are retained — removing a watch only stops future
    scanning (PRD leaves this undefined; this is the documented choice). Raises
    :class:`AttaError` if the path is not currently watched.
    """
    folder = normalize_folder(path)
    cursor = conn.execute(
        "DELETE FROM watched_folders WHERE folder_path = ?", (str(folder),)
    )
    conn.commit()
    if cursor.rowcount == 0:
        raise AttaError(f"not currently watching {folder}")
    return folder
