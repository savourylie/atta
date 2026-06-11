"""Filesystem scanner — enumerate candidate image files under watched folders.

Pure and reusable: TICKET-011 (`atta index`) and TICKET-022 (incremental daemon
scan) both consume :func:`scan_paths`. A single ``os.scandir`` walk yields
``(path, size, mtime)`` so callers can hash-diff without re-stat-ing.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

# §6.1 whitelist — exactly these, matched case-insensitively. Videos / PDFs are
# out of scope (§3.2); do not add extensions. ``.DS_Store`` etc. fall out for
# free by not being whitelisted.
IMAGE_EXTENSIONS = frozenset(
    {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".tiff", ".bmp"}
)


@dataclass(frozen=True)
class ScannedFile:
    """A candidate image discovered on disk."""

    path: Path
    size: int
    mtime: float


def is_image_path(path: Path | str) -> bool:
    """True if ``path`` has a whitelisted image extension (case-insensitive)."""
    return Path(path).suffix.lower() in IMAGE_EXTENSIONS


def scan_dir(root: Path | str) -> Iterator[ScannedFile]:
    """Recursively yield whitelisted, non-hidden, non-empty image files under ``root``.

    Skips hidden files and dot-directories, does not follow directory symlinks
    (so symlink cycles cannot hang the walk), and skips zero-byte files. A
    missing or unreadable ``root`` yields nothing rather than raising.
    """
    yield from _walk(Path(root))


def _walk(directory: Path) -> Iterator[ScannedFile]:
    try:
        entries = list(os.scandir(directory))
    except (PermissionError, FileNotFoundError, NotADirectoryError, OSError):
        return

    for entry in entries:
        if entry.name.startswith("."):
            continue  # hidden file or dot-directory

        try:
            # follow_symlinks=False: a symlink to a directory is NOT a directory
            # here, so we never recurse through it -> no cycles.
            if entry.is_dir(follow_symlinks=False):
                yield from _walk(Path(entry.path))
                continue
            if not entry.is_file():  # follows symlink; skips dir-symlinks/broken
                continue
            if Path(entry.path).suffix.lower() not in IMAGE_EXTENSIONS:
                continue
            stat = entry.stat()  # follows symlink for size/mtime
        except OSError:
            continue

        if stat.st_size == 0:
            continue  # skip zero-byte files
        yield ScannedFile(path=Path(entry.path), size=stat.st_size, mtime=stat.st_mtime)


def scan_paths(roots: Iterable[Path | str]) -> Iterator[ScannedFile]:
    """Scan multiple watched folders, de-duplicating by path.

    Watch config rejects overlapping roots (see :mod:`atta.watch`), but this
    de-dup keeps callers safe if two roots ever resolve to the same file.
    """
    seen: set[Path] = set()
    for root in roots:
        for scanned in scan_dir(root):
            if scanned.path in seen:
                continue
            seen.add(scanned.path)
            yield scanned
