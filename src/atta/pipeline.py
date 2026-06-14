"""Per-image pipeline orchestrator (PRD §6.2 step 5) — the indexing heart.

Joins the stages — hash/metadata → caption → OCR → embed — and lands the result
in the DB (``assets`` + ``assets_fts`` + ``asset_text_vec`` + ``asset_image_vec``)
in a single transaction. Owns the asset status lifecycle
(``processing → done | error``) and the §4 降級 rules:

* one bad image never kills a run (its asset is marked ``error``, the run goes on);
* missing/failed models degrade gracefully (mark work ``error`` with a clear
  message) rather than crash.

Single worker by design (§4, §6.4) — no concurrency primitives yet (TICKET-026
adds the serialization lock once queries share the process). ``atta index``
(#011) and the daemon (#022/#024) both drive this module.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import sqlite_vec

from atta import caption as caption_stage
from atta import embeddings
from atta import ocr as ocr_stage
from atta.caption import Caption
from atta.metadata import MetadataError, extract
from atta.models import registry

log = logging.getLogger(__name__)

_REQUIRED_ROLES = ("caption", "text_embed", "image_embed")


@dataclass(frozen=True)
class ProcessResult:
    """Outcome of processing one image."""

    path: str
    status: str  # 'done' | 'error' | 'skipped'
    asset_id: int | None
    error: str | None = None


def process_image(conn, path: Path | str) -> ProcessResult:
    """Run the full §6.2 stage sequence for one image and write it atomically.

    Never raises for per-image problems — a bad image is recorded ``error`` and
    the result is returned so the caller can continue (§4 降級).
    """
    path = Path(path)
    file_path = str(path)

    try:
        meta = extract(path)
    except MetadataError as exc:
        asset_id = _record_error(conn, file_path, file_hash="", message=f"metadata: {_short(exc)}")
        return ProcessResult(file_path, "error", asset_id, str(exc))

    # Idempotent by hash (§4): identical content already indexed -> skip, no models.
    done = conn.execute(
        "SELECT id FROM assets WHERE file_hash = ? AND status = 'done'", (meta.file_hash,)
    ).fetchone()
    if done is not None:
        return ProcessResult(file_path, "skipped", done[0], None)

    asset_id = _begin_processing(conn, file_path, meta)

    try:
        caption_result = caption_stage.caption(path)
        caption_text = caption_result.caption if isinstance(caption_result, Caption) else None
        tags = list(caption_result.tags) if isinstance(caption_result, Caption) else []
        ocr_text = ocr_stage.ocr(path)  # never raises; "" on failure/no text

        document = embeddings.compose_document(caption_text, tags, ocr_text)
        text_vec = embeddings.embed_text(document, role="document") if document.strip() else None
        image_vec = embeddings.embed_image(path)  # runs even for tiny images (§6.2)
    except Exception as exc:  # per-image degradation (§4): mark error, keep going
        _mark_error(conn, asset_id, _short(exc))
        return ProcessResult(file_path, "error", asset_id, str(exc))

    try:
        _write_done(conn, asset_id, file_path, caption_text, tags, ocr_text, text_vec, image_vec)
    except Exception as exc:  # atomic write failed -> rolled back; record error
        _mark_error(conn, asset_id, f"write: {_short(exc)}")
        return ProcessResult(file_path, "error", asset_id, str(exc))

    return ProcessResult(file_path, "done", asset_id, None)


def process_paths(conn, paths) -> list[ProcessResult]:
    """Process many images. Pre-flights model availability for clean degradation.

    If required model weights are missing, every path is marked ``error`` with an
    actionable message and the function returns cleanly (no crash path, §4).
    """
    paths = [Path(p) for p in paths]
    missing = missing_models()
    if missing:
        message = f"models not downloaded: {', '.join(missing)} — run `atta models download`"
        log.error(message)
        results = []
        for p in paths:
            asset_id = _record_error(conn, str(p), file_hash="", message=message)
            results.append(ProcessResult(str(p), "error", asset_id, message))
        return results
    return [process_image(conn, p) for p in paths]


# --- DB writes -------------------------------------------------------------


def _begin_processing(conn, file_path: str, meta) -> int:
    """Upsert the asset in ``processing`` state and commit so it's visible mid-run."""
    row = conn.execute(
        """
        INSERT INTO assets (file_path, file_hash, mime_type, width, height, file_size,
                            created_at, modified_at, indexed_at, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'processing')
        ON CONFLICT(file_path) DO UPDATE SET
            file_hash=excluded.file_hash, mime_type=excluded.mime_type,
            width=excluded.width, height=excluded.height, file_size=excluded.file_size,
            created_at=excluded.created_at, modified_at=excluded.modified_at,
            indexed_at=excluded.indexed_at, status='processing',
            caption=NULL, ocr_text=NULL, tags=NULL, error_msg=NULL
        RETURNING id
        """,
        (
            file_path,
            meta.file_hash,
            meta.mime_type,
            meta.width,
            meta.height,
            meta.file_size,
            meta.created_at,
            meta.modified_at,
            _now_iso(),
        ),
    ).fetchone()
    conn.commit()
    return row[0]


def _write_done(conn, asset_id, file_path, caption_text, tags, ocr_text, text_vec, image_vec):
    """Atomically write assets + FTS + both vec rows (single transaction)."""
    tags_json = json.dumps(tags, ensure_ascii=False) if tags else None
    fts_tags = " ".join(tags)  # space-joined plain words, no JSON punctuation (§ criterion 5)
    file_name = Path(file_path).name
    ocr_value = ocr_text or None

    with conn:  # commits on success; rolls the whole write back on any exception
        conn.execute(
            "UPDATE assets SET caption=?, ocr_text=?, tags=?, status='done', error_msg=NULL "
            "WHERE id=?",
            (caption_text, ocr_value, tags_json, asset_id),
        )
        # FTS (contentless, rowid == asset_id); delete-then-insert makes re-index idempotent.
        conn.execute("DELETE FROM assets_fts WHERE rowid=?", (asset_id,))
        conn.execute(
            "INSERT INTO assets_fts(rowid, caption, ocr_text, tags, file_name) VALUES (?,?,?,?,?)",
            (asset_id, caption_text or "", ocr_text or "", fts_tags, file_name),
        )
        conn.execute("DELETE FROM asset_text_vec WHERE asset_id=?", (asset_id,))
        if text_vec is not None:
            conn.execute(
                "INSERT INTO asset_text_vec(asset_id, embedding) VALUES (?,?)",
                (asset_id, sqlite_vec.serialize_float32(text_vec.tolist())),
            )
        conn.execute("DELETE FROM asset_image_vec WHERE asset_id=?", (asset_id,))
        conn.execute(
            "INSERT INTO asset_image_vec(asset_id, embedding) VALUES (?,?)",
            (asset_id, sqlite_vec.serialize_float32(image_vec.tolist())),
        )


def _record_error(conn, file_path: str, file_hash: str, message: str) -> int:
    """Upsert an ``error`` asset for a file that failed before/around processing.

    Records file_size + modified_at (best-effort) so the indexer can tell an
    unchanged permanent error from a changed file and avoid retrying it forever.
    """
    size, modified = _stat_best_effort(file_path)
    row = conn.execute(
        """
        INSERT INTO assets (file_path, file_hash, mime_type, file_size, modified_at,
                            indexed_at, status, error_msg)
        VALUES (?, ?, 'application/octet-stream', ?, ?, ?, 'error', ?)
        ON CONFLICT(file_path) DO UPDATE SET
            status='error', error_msg=excluded.error_msg, indexed_at=excluded.indexed_at,
            file_size=excluded.file_size, modified_at=excluded.modified_at
        RETURNING id
        """,
        (file_path, file_hash, size, modified, _now_iso(), message[:500]),
    ).fetchone()
    conn.commit()
    return row[0]


def _stat_best_effort(file_path: str) -> tuple[int | None, str | None]:
    try:
        st = Path(file_path).stat()
    except OSError:
        return None, None
    return st.st_size, datetime.fromtimestamp(st.st_mtime, UTC).isoformat()


def _mark_error(conn, asset_id: int, message: str) -> None:
    conn.execute(
        "UPDATE assets SET status='error', error_msg=? WHERE id=?", (message[:500], asset_id)
    )
    conn.commit()


# --- helpers ---------------------------------------------------------------


def missing_models() -> list[str]:
    """Roles whose weights aren't downloaded yet — empty list means ready to index."""
    return [r for r in _REQUIRED_ROLES if not registry.is_downloaded(registry.effective_repo_id(r))]


def _short(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"[:500]


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()
