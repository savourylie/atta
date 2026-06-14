"""CLI output formatting — the §7.3 ``--json`` contract plus human views.

The ``--json`` schema is a hard API contract consumed by the Raycast extension
(M3); it must match §7.3 exactly. The CLI sends all human/log output to stderr
so ``--json`` stdout stays clean and ``jq``-parseable. RRF scores are emitted
raw — they are small floats for sorting/display, not probabilities.
"""

from __future__ import annotations

import json
from pathlib import Path

from atta.search import SearchResults


def search_to_json(conn, results: SearchResults) -> dict:
    """Build the §7.3 search payload. ``collections`` is always present."""
    images = []
    for asset_id, score in results.images:
        entry = _image_entry(conn, asset_id, score)
        if entry is not None:
            images.append(entry)
    collections = []
    for collection_id, score in results.collections:
        entry = _collection_entry(conn, collection_id, score)
        if entry is not None:
            collections.append(entry)
    return {"images": images, "collections": collections}


def _image_entry(conn, asset_id: int, score: float) -> dict | None:
    row = conn.execute(
        "SELECT a.id, a.file_path, a.caption, a.tags, a.width, a.height, a.collection_id, c.title "
        "FROM assets a LEFT JOIN collections c ON a.collection_id = c.id WHERE a.id = ?",
        (asset_id,),
    ).fetchone()
    if row is None:
        return None
    collection = None
    if row["collection_id"] is not None:
        collection = {"id": row["collection_id"], "title": row["title"]}
    try:
        tags = json.loads(row["tags"]) if row["tags"] else []
    except (json.JSONDecodeError, TypeError):
        tags = []
    # tags/width/height are additive extensions over the §7.3 core keys — the
    # Raycast detail pane (#031) consumes them; jq consumers using the documented
    # keys are unaffected.
    return {
        "id": row["id"],
        "path": row["file_path"],
        "caption": row["caption"],
        "tags": tags,
        "width": row["width"],
        "height": row["height"],
        "score": score,
        "collection": collection,
    }


def _collection_entry(conn, collection_id: int, score: float) -> dict | None:
    row = conn.execute(
        "SELECT id, title, summary, folder_path FROM collections WHERE id = ?", (collection_id,)
    ).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "title": row["title"],
        "summary": row["summary"],
        "path": row["folder_path"],
        "score": score,
    }


def format_search_payload(payload: dict) -> list[str]:
    """Human-readable ranked results, rendered from the §7.3 JSON payload.

    Both the cold in-process path and the warm daemon socket path (#027) render
    through this one function, so their human output is byte-identical.
    """
    images = payload.get("images", [])
    collections = payload.get("collections", [])
    if not images and not collections:
        return ["No results."]
    lines = [f"Images ({len(images)}):"]
    for rank, image in enumerate(images, start=1):
        lines.append(f"  [{rank}] #{image['id']}  {image['score']:.4f}  {image['path']}")
        snippet = _snippet(image.get("caption"))
        if snippet:
            lines.append(f"        {snippet}")
    if collections:
        lines.append(f"Collections ({len(collections)}):")
        for rank, collection in enumerate(collections, start=1):
            label = collection.get("title") or collection.get("path")
            lines.append(f"  [{rank}] #{collection['id']}  {collection['score']:.4f}  {label}")
    return lines


def asset_detail(conn, asset_id: int) -> dict | None:
    """Full detail for one asset, or ``None`` if the id is unknown."""
    row = conn.execute(
        "SELECT a.id, a.file_path, a.caption, a.tags, a.ocr_text, a.status, a.error_msg, "
        "a.width, a.height, a.collection_id, c.title, c.folder_path "
        "FROM assets a LEFT JOIN collections c ON a.collection_id = c.id WHERE a.id = ?",
        (asset_id,),
    ).fetchone()
    if row is None:
        return None
    try:
        tags = json.loads(row["tags"]) if row["tags"] else []
    except (json.JSONDecodeError, TypeError):
        tags = []
    return {
        "id": row["id"],
        "path": row["file_path"],
        "caption": row["caption"],
        "tags": tags,
        "ocr_text": row["ocr_text"],
        "status": row["status"],
        "error_msg": row["error_msg"],
        "width": row["width"],
        "height": row["height"],
        "collection": (
            {"id": row["collection_id"], "title": row["title"], "path": row["folder_path"]}
            if row["collection_id"] is not None
            else None
        ),
    }


def format_asset_detail(detail: dict) -> list[str]:
    lines = [
        f"Asset #{detail['id']}  [{detail['status']}]",
        f"  path:    {detail['path']}",
        f"  size:    {detail['width']}x{detail['height']}",
        f"  caption: {detail['caption'] or '(none)'}",
        f"  tags:    {', '.join(detail['tags']) if detail['tags'] else '(none)'}",
        f"  ocr:     {(detail['ocr_text'] or '(none)').strip() or '(none)'}",
    ]
    collection = detail["collection"]
    if collection is not None:
        label = collection["title"] or collection["path"]
        lines.append(f"  folder:  #{collection['id']} {label}")
    if detail["error_msg"]:
        lines.append(f"  error:   {detail['error_msg']}")
    return lines


def gather_stats(conn) -> dict:
    """Index health: asset counts by status, queue depth, collections, DB size."""
    by_status = dict.fromkeys(("done", "pending", "processing", "error"), 0)
    for status, count in conn.execute(
        "SELECT status, COUNT(*) FROM assets GROUP BY status"
    ).fetchall():
        by_status[status] = count

    queue = dict(conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall())
    collections = conn.execute("SELECT COUNT(*) FROM collections").fetchone()[0]
    summarized = conn.execute(
        "SELECT COUNT(*) FROM collections WHERE summarized_at IS NOT NULL"
    ).fetchone()[0]

    return {
        "assets_total": sum(by_status.values()),
        "assets_by_status": by_status,
        "queue_pending": queue.get("pending", 0) + queue.get("running", 0),
        "collections": collections,
        "collections_summarized": summarized,
        "db_size_bytes": _db_size(conn),
    }


def format_stats(stats: dict) -> list[str]:
    s = stats["assets_by_status"]
    counts = " ".join(f"{name}={s[name]}" for name in ("done", "pending", "processing", "error"))
    return [
        f"Assets:      {stats['assets_total']} ({counts})",
        f"Queue:       {stats['queue_pending']} pending job(s)",
        f"Collections: {stats['collections']} ({stats['collections_summarized']} summarized)",
        f"DB size:     {human_size(stats['db_size_bytes'])}",
    ]


def human_size(num_bytes: int) -> str:
    size = float(num_bytes or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{int(size)}{unit}" if unit == "B" else f"{size:.1f}{unit}"
        size /= 1024
    return f"{size:.1f}TB"


def _snippet(caption: str | None, width: int = 70) -> str:
    text = (caption or "").strip()
    return text[:width] + ("…" if len(text) > width else "")


def _db_size(conn) -> int:
    main = None
    for _seq, name, file in conn.execute("PRAGMA database_list").fetchall():
        if name == "main" and file:
            main = file
            break
    if not main:
        return 0
    total = 0
    for suffix in ("", "-wal", "-shm"):
        try:
            total += Path(f"{main}{suffix}").stat().st_size
        except OSError:
            pass
    return total
