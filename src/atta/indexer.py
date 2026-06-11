"""`atta index` — manual full scan: scan → diff → enqueue jobs → drain.

Routes even the manual command through the ``jobs`` table so ``atta stats`` queue
depth is truthful from M0 and the M2 daemon reuses this exact path (§4: the work
queue lives in atta.db). Creates ``collections`` rows so folders are first-class
from day one (§1), though AI summaries only arrive in M2.

Crash-safe by construction: every image is its own transaction and each job
flips state with its own commit, so Ctrl-C leaves the DB consistent. Re-running
resets interrupted ``running`` jobs to ``pending`` and resumes; ``done`` work is
skipped by the pipeline's hash idempotency.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from atta import pipeline, scanner, watch
from atta.errors import AttaError

log = logging.getLogger(__name__)

ProgressFn = Callable[[int, int, str], None]


@dataclass(frozen=True)
class IndexSummary:
    enqueued: int
    done: int
    skipped: int
    errors: int
    collections: int


def run_index(conn, *, force: bool = False, progress: ProgressFn | None = None) -> IndexSummary:
    """Scan watched folders and index new/changed images. Raises AttaError if models are missing."""
    missing = pipeline.missing_models()
    if missing:
        raise AttaError(
            f"models not downloaded: {', '.join(missing)} — run `atta models download`"
        )

    if force:
        _force_reset(conn)
    _reset_running_jobs(conn)

    enqueued = scan_and_enqueue(conn)
    done, skipped, errors = _drain(conn, progress)
    _recount_collections(conn)
    collections = conn.execute("SELECT COUNT(*) FROM collections").fetchone()[0]
    return IndexSummary(enqueued, done, skipped, errors, collections)


def scan_and_enqueue(conn) -> int:
    """Diff scanned files against the DB and enqueue add/change jobs. Returns count."""
    count = 0
    for scanned in scanner.scan_paths(watch.list_watches(conn)):
        kind = _diff(conn, scanned)
        if kind and _enqueue(conn, scanned.path, kind):
            count += 1
    conn.commit()
    return count


def _diff(conn, scanned) -> str | None:
    """Decide the job kind for a scanned file (M0 rules; TICKET-022 adds move/delete)."""
    row = conn.execute(
        "SELECT file_size, modified_at, status FROM assets WHERE file_path = ?",
        (str(scanned.path),),
    ).fetchone()
    if row is None:
        return "add"
    if row["status"] in ("pending", "processing"):
        return "change"  # unfinished work (e.g. interrupted run) — always resume
    # Terminal states (done, error): re-enqueue only if the file changed on disk, so a
    # plain re-run is idempotent and a permanent error isn't retried forever (use --force).
    if row["file_size"] != scanned.size or not _mtime_close(row["modified_at"], scanned.mtime):
        return "change"  # mtime/size changed — pipeline re-confirms by hash and skips if unchanged
    return None


def _enqueue(conn, path, kind: str) -> bool:
    """Insert a pending job unless one already exists for this path."""
    duplicate = conn.execute(
        "SELECT 1 FROM jobs WHERE file_path = ? AND status IN ('pending','running')", (str(path),)
    ).fetchone()
    if duplicate is not None:
        return False
    conn.execute(
        "INSERT INTO jobs (file_path, kind, status, created_at) VALUES (?, ?, 'pending', ?)",
        (str(path), kind, _now_iso()),
    )
    return True


def _drain(conn, progress: ProgressFn | None) -> tuple[int, int, int]:
    total = conn.execute("SELECT COUNT(*) FROM jobs WHERE status = 'pending'").fetchone()[0]
    done = skipped = errors = 0
    seen = 0
    while True:
        job = conn.execute(
            "SELECT id, file_path FROM jobs WHERE status = 'pending' ORDER BY id LIMIT 1"
        ).fetchone()
        if job is None:
            break
        seen += 1
        job_id, file_path = job["id"], job["file_path"]
        conn.execute(
            "UPDATE jobs SET status='running', updated_at=? WHERE id=?", (_now_iso(), job_id)
        )
        conn.commit()
        if progress is not None:
            progress(seen, total, file_path)

        result = pipeline.process_image(conn, file_path)
        ok = result.status in ("done", "skipped")
        if result.status == "done":
            done += 1
        elif result.status == "skipped":
            skipped += 1
        else:
            errors += 1

        conn.execute(
            "UPDATE jobs SET status=?, error_msg=?, updated_at=? WHERE id=?",
            ("done" if ok else "error", result.error, _now_iso(), job_id),
        )
        if ok and result.asset_id is not None:
            _assign_collection(conn, result.asset_id, file_path)
        conn.commit()
    return done, skipped, errors


def _assign_collection(conn, asset_id: int, file_path: str) -> None:
    """Attach the asset to its immediate-parent folder collection (created if new)."""
    folder = str(Path(file_path).parent)
    conn.execute(
        "INSERT INTO collections (folder_path, asset_count) VALUES (?, 0) "
        "ON CONFLICT(folder_path) DO NOTHING",
        (folder,),
    )
    collection_id = conn.execute(
        "SELECT id FROM collections WHERE folder_path = ?", (folder,)
    ).fetchone()[0]
    conn.execute("UPDATE assets SET collection_id = ? WHERE id = ?", (collection_id, asset_id))


def _recount_collections(conn) -> None:
    conn.execute(
        "UPDATE collections SET asset_count = "
        "(SELECT COUNT(*) FROM assets WHERE assets.collection_id = collections.id)"
    )
    conn.commit()


def _force_reset(conn) -> None:
    """§4 全量重建: wipe derived data, reset assets to pending, keep asset ids stable."""
    with conn:
        # Contentless FTS5 tables are cleared with the 'delete-all' command, not DELETE.
        conn.execute("INSERT INTO assets_fts(assets_fts) VALUES('delete-all')")
        conn.execute("INSERT INTO collections_fts(collections_fts) VALUES('delete-all')")
        for table in ("asset_text_vec", "asset_image_vec", "collection_vec", "collections"):
            conn.execute(f"DELETE FROM {table}")
        conn.execute(
            "UPDATE assets SET caption=NULL, ocr_text=NULL, tags=NULL, "
            "collection_id=NULL, status='pending', error_msg=NULL"
        )
        conn.execute("DELETE FROM jobs")


def _reset_running_jobs(conn) -> None:
    """An interrupted run leaves jobs 'running'; re-queue them so the next run resumes."""
    conn.execute("UPDATE jobs SET status='pending' WHERE status='running'")
    conn.commit()


def _mtime_close(stored_iso: str | None, mtime: float, tol: float = 1.0) -> bool:
    if not stored_iso:
        return False
    try:
        stored = datetime.fromisoformat(stored_iso).timestamp()
    except ValueError:
        return False
    return abs(stored - mtime) <= tol


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()
