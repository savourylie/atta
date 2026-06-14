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

import json
import logging
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from atta import metadata, pipeline, scanner, watch
from atta.errors import AttaError
from atta.metadata import MetadataError

log = logging.getLogger(__name__)

ProgressFn = Callable[[int, int, str], None]


@dataclass(frozen=True)
class IndexSummary:
    enqueued: int
    done: int
    skipped: int
    errors: int
    deleted: int
    moved: int
    collections: int


def run_index(conn, *, force: bool = False, progress: ProgressFn | None = None) -> IndexSummary:
    """Scan watched folders and incrementally index. Raises AttaError if models are missing."""
    missing = pipeline.missing_models()
    if missing:
        raise AttaError(f"models not downloaded: {', '.join(missing)} — run `atta models download`")

    if force:
        _force_reset(conn)
    _reset_running_jobs(conn)

    enqueued = scan_and_enqueue(conn)
    counts = _drain(conn, progress)
    _recount_collections(conn)
    collections = conn.execute("SELECT COUNT(*) FROM collections").fetchone()[0]
    return IndexSummary(
        enqueued=enqueued,
        done=counts["done"],
        skipped=counts["skipped"],
        errors=counts["errors"],
        deleted=counts["deleted"],
        moved=counts["moved"],
        collections=collections,
    )


def scan_and_enqueue(conn, roots: Iterable[Path | str] | None = None) -> int:
    """Diff disk vs DB and enqueue add/change/delete/move jobs (§6.1). Returns count.

    ``roots`` scopes the diff to those folders (used by the watcher to react to a
    burst without rescanning the whole library); ``None`` scans all watched folders.
    """
    count = 0
    for path, kind, payload in scan_diff(conn, roots):
        if _enqueue(conn, path, kind, payload):
            count += 1
    conn.commit()
    return count


def scan_diff(conn, roots: Iterable[Path | str] | None = None) -> list[tuple[str, str, str | None]]:
    """Diff scanned files against the DB into ``(path, kind, payload)`` jobs (§6.1).

    * unknown path → ``add``
    * known path, changed size/mtime (or unfinished) → ``change`` (full reprocess)
    * known hash appearing at a new path whose old path is gone → ``move`` (payload
      carries the old path); content-identical delete+add in one scan collapses here
    * known path gone from disk → ``delete``

    When ``roots`` is given, both the disk scan and the DB ``known`` set are scoped
    to those folders, so scoping never makes out-of-scope assets look deleted.
    """
    scan_roots = list(roots) if roots is not None else watch.list_watches(conn)
    scanned = {str(s.path): s for s in scanner.scan_paths(scan_roots)}
    known = {
        row["file_path"]: row
        for row in conn.execute(
            "SELECT file_path, file_hash, file_size, modified_at, status FROM assets"
        )
    }
    if roots is not None:
        scope = [str(Path(r)) for r in scan_roots]
        known = {p: row for p, row in known.items() if _path_under_any(p, scope)}

    jobs: list[tuple[str, str, str | None]] = []

    # Changes among files present in both disk and DB.
    for path, scan in scanned.items():
        row = known.get(path)
        if row is None:
            continue
        if row["status"] in ("pending", "processing"):
            jobs.append((path, "change", None))  # unfinished work — always resume
        elif row["file_size"] != scan.size or not _mtime_close(row["modified_at"], scan.mtime):
            jobs.append((path, "change", None))  # changed on disk; pipeline re-confirms by hash

    gone_paths = [p for p in known if p not in scanned]
    # Index gone paths by content hash so a new file with matching content is a move.
    gone_by_hash: dict[str, list[str]] = {}
    for path in gone_paths:
        file_hash = known[path]["file_hash"]
        if file_hash:  # error assets can have an empty hash — never matchable
            gone_by_hash.setdefault(file_hash, []).append(path)

    matched_gone: set[str] = set()
    for path in scanned:
        if path in known:
            continue  # not new
        try:
            file_hash = metadata.hash_file(path)
        except MetadataError:
            jobs.append((path, "add", None))  # unreadable now; let the pipeline record it
            continue
        bucket = gone_by_hash.get(file_hash)
        if bucket:
            old_path = bucket.pop(0)
            matched_gone.add(old_path)
            jobs.append((path, "move", _move_payload(old_path)))
        else:
            jobs.append((path, "add", None))

    for path in gone_paths:
        if path not in matched_gone:
            jobs.append((path, "delete", None))

    return jobs


def _enqueue(conn, path, kind: str, payload: str | None = None) -> bool:
    """Insert a pending job unless one already exists for this path."""
    duplicate = conn.execute(
        "SELECT 1 FROM jobs WHERE file_path = ? AND status IN ('pending','running')", (str(path),)
    ).fetchone()
    if duplicate is not None:
        return False
    conn.execute(
        "INSERT INTO jobs (file_path, kind, status, payload, created_at) "
        "VALUES (?, ?, 'pending', ?, ?)",
        (str(path), kind, payload, _now_iso()),
    )
    return True


def _claim_next_job(conn):
    """Atomically claim the lowest-id pending job (§ AC4): UPDATE ... RETURNING.

    The select-and-flip is one statement, so two concurrent drainers (daemon +
    manual ``atta index``) can never claim the same job. Returns the row or None.
    """
    row = conn.execute(
        "UPDATE jobs SET status='running', updated_at=? "
        "WHERE id = (SELECT id FROM jobs WHERE status='pending' ORDER BY id LIMIT 1) "
        "RETURNING id, file_path, kind, payload",
        (_now_iso(),),
    ).fetchone()
    conn.commit()
    return row


def drain_pending(conn, progress: ProgressFn | None = None) -> dict[str, int]:
    """Drain all currently-pending jobs once; return per-kind counts.

    The daemon's worker loop (#024) calls this repeatedly between idle sleeps; it
    shares the atomic claim with a concurrent manual ``atta index``.
    """
    return _drain(conn, progress)


def _drain(conn, progress: ProgressFn | None) -> dict[str, int]:
    total = conn.execute("SELECT COUNT(*) FROM jobs WHERE status = 'pending'").fetchone()[0]
    counts = {"done": 0, "skipped": 0, "errors": 0, "deleted": 0, "moved": 0}
    seen = 0
    while True:
        job = _claim_next_job(conn)
        if job is None:
            break
        seen += 1
        file_path, kind = job["file_path"], job["kind"]
        if progress is not None:
            progress(seen, total, file_path)

        status, error = _run_job(conn, kind, file_path, job["payload"], counts)

        conn.execute(
            "UPDATE jobs SET status=?, error_msg=?, updated_at=? WHERE id=?",
            (status, error, _now_iso(), job["id"]),
        )
        conn.commit()
    return counts


def _run_job(conn, kind: str, file_path: str, payload: str | None, counts: dict[str, int]):
    """Dispatch one job by kind. Returns ``(job_status, error_msg)`` for bookkeeping."""
    if kind in ("add", "change"):
        result = pipeline.process_image(conn, file_path)
        if result.status == "done":
            counts["done"] += 1
        elif result.status == "skipped":
            counts["skipped"] += 1
        else:
            counts["errors"] += 1
        ok = result.status in ("done", "skipped")
        if ok and result.asset_id is not None:
            _assign_collection(conn, result.asset_id, file_path)
        return ("done" if ok else "error", result.error)

    if kind not in ("delete", "move"):
        counts["errors"] += 1
        return ("error", f"unknown job kind {kind!r}")
    try:
        if kind == "delete":
            _apply_delete(conn, file_path)
            counts["deleted"] += 1
        else:
            _apply_move(conn, _payload_old_path(payload), file_path)
            counts["moved"] += 1
    except Exception as exc:  # never let one bad job abort the drain (§4 降級)
        counts["errors"] += 1
        return ("error", f"{type(exc).__name__}: {exc}"[:500])
    return ("done", None)


def _move_payload(old_path: str) -> str:
    return json.dumps({"from": old_path})


def _payload_old_path(payload: str | None) -> str | None:
    if not payload:
        return None
    try:
        return json.loads(payload).get("from")
    except (json.JSONDecodeError, AttributeError):
        return None


def _apply_delete(conn, path: str) -> None:
    """Hard-delete an asset and its derived rows in one transaction (§6.1, §1)."""
    with conn:
        row = conn.execute(
            "SELECT id, collection_id FROM assets WHERE file_path = ?", (path,)
        ).fetchone()
        if row is None:
            return  # already gone — idempotent
        asset_id = row["id"]
        conn.execute("DELETE FROM assets_fts WHERE rowid = ?", (asset_id,))
        conn.execute("DELETE FROM asset_text_vec WHERE asset_id = ?", (asset_id,))
        conn.execute("DELETE FROM asset_image_vec WHERE asset_id = ?", (asset_id,))
        conn.execute("DELETE FROM assets WHERE id = ?", (asset_id,))
        _refresh_collection_count(conn, row["collection_id"])


def _apply_move(conn, old_path: str | None, new_path: str) -> None:
    """Relocate an asset to a new path without reprocessing (§6.1: same hash = move).

    Only ``file_path`` (and collection, on a cross-folder move) and the FTS
    file_name change; caption/OCR/embeddings and ``indexed_at`` are untouched.
    """
    if not old_path:
        return
    with conn:
        row = conn.execute(
            "SELECT id, collection_id, caption, ocr_text, tags FROM assets WHERE file_path = ?",
            (old_path,),
        ).fetchone()
        if row is None:
            return  # old path already gone — move likely already applied (idempotent)
        asset_id = row["id"]
        conn.execute("UPDATE assets SET file_path = ? WHERE id = ?", (new_path, asset_id))
        _refresh_fts_filename(conn, asset_id, new_path, row)
        if str(Path(old_path).parent) != str(Path(new_path).parent):
            new_cid = _ensure_collection(conn, str(Path(new_path).parent))
            conn.execute("UPDATE assets SET collection_id = ? WHERE id = ?", (new_cid, asset_id))
            _refresh_collection_count(conn, new_cid)
            if row["collection_id"] is not None and row["collection_id"] != new_cid:
                _refresh_collection_count(conn, row["collection_id"])


def _refresh_fts_filename(conn, asset_id: int, new_path: str, row) -> None:
    """Re-point the FTS row's file_name to the new path, reusing stored derived text."""
    try:
        tags = json.loads(row["tags"]) if row["tags"] else []
    except (json.JSONDecodeError, TypeError):
        tags = []
    fts_tags = " ".join(str(t) for t in tags)
    conn.execute("DELETE FROM assets_fts WHERE rowid = ?", (asset_id,))
    conn.execute(
        "INSERT INTO assets_fts(rowid, caption, ocr_text, tags, file_name) VALUES (?,?,?,?,?)",
        (asset_id, row["caption"] or "", row["ocr_text"] or "", fts_tags, Path(new_path).name),
    )


def _refresh_collection_count(conn, collection_id: int | None) -> None:
    """Recount a collection; remove it (and its FTS/vec rows) if it hits 0 assets."""
    if collection_id is None:
        return
    remaining = conn.execute(
        "SELECT COUNT(*) FROM assets WHERE collection_id = ?", (collection_id,)
    ).fetchone()[0]
    if remaining == 0:
        conn.execute("DELETE FROM collections WHERE id = ?", (collection_id,))
        conn.execute("DELETE FROM collections_fts WHERE rowid = ?", (collection_id,))
        conn.execute("DELETE FROM collection_vec WHERE collection_id = ?", (collection_id,))
    else:
        conn.execute(
            "UPDATE collections SET asset_count = ? WHERE id = ?", (remaining, collection_id)
        )


def _ensure_collection(conn, folder: str) -> int:
    """Return the collection id for ``folder``, creating the row if needed."""
    conn.execute(
        "INSERT INTO collections (folder_path, asset_count) VALUES (?, 0) "
        "ON CONFLICT(folder_path) DO NOTHING",
        (folder,),
    )
    return conn.execute("SELECT id FROM collections WHERE folder_path = ?", (folder,)).fetchone()[0]


def _assign_collection(conn, asset_id: int, file_path: str) -> None:
    """Attach the asset to its immediate-parent folder collection (created if new)."""
    collection_id = _ensure_collection(conn, str(Path(file_path).parent))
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


def _path_under_any(path: str, roots: list[str]) -> bool:
    """True if ``path`` equals or sits under any folder in ``roots``."""
    return any(path == root or path.startswith(root.rstrip(os.sep) + os.sep) for root in roots)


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
