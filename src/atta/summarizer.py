"""Collection summarizer (PRD §6.3, F3) — folders gain AI meaning, zero input.

After the work queue drains, folders that crossed the §6.3 thresholds get up to
200 of their captions+tags (random sample beyond that) plus the folder name fed
to the local LLM (the ``summarizer`` role, via :mod:`atta.llm`), producing a
title, a 2–3 sentence summary, and 5–10 tags. The result is written to
``collections`` + ``collections_fts`` + ``collection_vec`` (text embedding of
title+summary) in one transaction. Summaries are English (consistent with
captions); zh-Hant folder queries hit them via the multilingual vector route, the
same way image-level F5 works.

Collection-level meaning is co-equal with image-level by principle (§1 #3): this
is what makes a 400-image dump searchable as "JRPG character reference pack".
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import sqlite_vec

from atta import embeddings, llm
from atta.schema import get_meta

log = logging.getLogger(__name__)

SUMMARY_MAX_TOKENS = 512

SUMMARY_PROMPT = (
    "You are labeling a folder of images for a search index. Folder name: {folder}\n"
    "Captions of images in this folder:\n{captions}\n\n"
    "Respond with ONLY a JSON object and no other text, in exactly this form:\n"
    '{{"title": "<a short descriptive title>", "summary": "<2 to 3 sentences on '
    'what this folder collects>", "tags": ["tag1", "tag2", "..."]}}\n'
    "Give 5 to 10 short lowercase tags. Write in English."
)


@dataclass(frozen=True)
class Summary:
    """A folder summary written to the ``collections`` row."""

    title: str
    summary: str
    tags: list[str]
    degraded: bool = False  # True if JSON parsing failed and we fell back


def qualifies(
    *,
    done_count: int,
    summarized_count: int,
    summarized_at: str | None,
    now: datetime,
    min_assets: int,
    min_ratio: float,
    debounce: timedelta,
) -> bool:
    """§6.3 trigger: enough new done assets AND past the debounce window.

    A folder qualifies when (new done assets ≥ ``min_assets`` OR ≥ ``min_ratio`` of
    the folder is new since the last summary) AND the last summary is older than the
    debounce window. A never-summarized folder qualifies as soon as it has new work
    (the backfill path).
    """
    new = done_count - summarized_count
    if new <= 0:
        return False
    enough = new >= min_assets or (done_count > 0 and new / done_count >= min_ratio)
    if not enough:
        return False
    if not summarized_at:
        return True  # never summarized → backfill
    try:
        last = datetime.fromisoformat(summarized_at)
    except ValueError:
        return True
    try:
        return (now - last) >= debounce
    except TypeError:  # a legacy naive timestamp — just allow it
        return True


def run_summaries(conn, *, now: datetime | None = None) -> int:
    """Summarize every qualifying collection. Returns how many were summarized.

    Read of thresholds from ``meta`` (§6.3 defaults). Each collection is wrapped so
    one failure never stops the pass (or the daemon, §4). Read-mostly: only the
    summarized collections are written.
    """
    now = now or datetime.now(UTC)
    min_assets = int(get_meta(conn, "summarizer_min_assets", "10"))
    min_ratio = float(get_meta(conn, "summarizer_min_ratio", "0.2"))
    debounce = timedelta(minutes=float(get_meta(conn, "summarizer_debounce_minutes", "10")))
    sample_cap = int(get_meta(conn, "summarizer_sample_cap", "200"))

    rows = conn.execute(
        "SELECT id, folder_path, summarized_at, summarized_asset_count FROM collections"
    ).fetchall()
    summarized = 0
    for row in rows:
        done_count = conn.execute(
            "SELECT COUNT(*) FROM assets WHERE collection_id = ? AND status = 'done'", (row["id"],)
        ).fetchone()[0]
        if not qualifies(
            done_count=done_count,
            summarized_count=row["summarized_asset_count"],
            summarized_at=row["summarized_at"],
            now=now,
            min_assets=min_assets,
            min_ratio=min_ratio,
            debounce=debounce,
        ):
            continue
        try:
            summarize_collection(
                conn, row["id"], row["folder_path"], done_count, sample_cap=sample_cap, now=now
            )
            summarized += 1
        except Exception:  # one bad folder must not stop the pass or the daemon (§4)
            log.exception("summarizing %s failed; continuing", row["folder_path"])
    return summarized


def summarize_collection(
    conn, collection_id: int, folder_path: str, done_count: int, *, sample_cap: int, now: datetime
) -> Summary:
    """Summarize one collection and write it (collections + FTS + vec) atomically."""
    caption_lines = _gather_captions(conn, collection_id, sample_cap)
    result = summarize_captions(folder_path, caption_lines)
    vec = embeddings.embed_text(f"{result.title}\n{result.summary}", role="document")
    fts_tags = " ".join(result.tags)
    tags_json = json.dumps(result.tags, ensure_ascii=False) if result.tags else None

    with conn:
        conn.execute(
            "UPDATE collections SET title=?, summary=?, tags=?, summarized_at=?, "
            "summarized_asset_count=? WHERE id=?",
            (result.title, result.summary, tags_json, now.isoformat(), done_count, collection_id),
        )
        conn.execute("DELETE FROM collections_fts WHERE rowid=?", (collection_id,))
        conn.execute(
            "INSERT INTO collections_fts(rowid, title, summary, tags, folder_path) "
            "VALUES (?,?,?,?,?)",
            (collection_id, result.title, result.summary, fts_tags, folder_path),
        )
        conn.execute("DELETE FROM collection_vec WHERE collection_id=?", (collection_id,))
        conn.execute(
            "INSERT INTO collection_vec(collection_id, embedding) VALUES (?,?)",
            (collection_id, sqlite_vec.serialize_float32(vec.tolist())),
        )
    return result


def summarize_captions(folder_path: str, caption_lines: list[str]) -> Summary:
    """Run the LLM (retry once, then degrade) over a folder's captions → :class:`Summary`."""
    folder = Path(folder_path).name or folder_path
    if not caption_lines:
        return Summary(title=folder, summary="", tags=[], degraded=True)
    prompt = SUMMARY_PROMPT.format(folder=folder, captions="\n".join(caption_lines))
    for _ in range(2):  # one retry (#007-style)
        parsed = _parse(llm.complete(prompt, max_tokens=SUMMARY_MAX_TOKENS))
        if parsed is not None:
            return parsed
    log.warning("collection summary JSON parse failed for %s; degrading to folder name", folder)
    return Summary(title=folder, summary="", tags=[], degraded=True)


def _gather_captions(conn, collection_id: int, sample_cap: int) -> list[str]:
    rows = conn.execute(
        "SELECT caption, tags FROM assets WHERE collection_id = ? AND status = 'done' "
        "AND caption IS NOT NULL AND caption != '' ORDER BY RANDOM() LIMIT ?",
        (collection_id, sample_cap),
    ).fetchall()
    lines = []
    for row in rows:
        try:
            tags = json.loads(row["tags"]) if row["tags"] else []
        except (json.JSONDecodeError, TypeError):
            tags = []
        tag_str = f" [{', '.join(str(t) for t in tags)}]" if tags else ""
        lines.append(f"- {row['caption']}{tag_str}")
    return lines


def _parse(raw: str) -> Summary | None:
    obj = _extract_json(raw)
    if obj is None:
        return None
    title = obj.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    summary = obj.get("summary", "")
    summary = summary.strip() if isinstance(summary, str) else ""
    raw_tags = obj.get("tags", [])
    raw_tags = raw_tags if isinstance(raw_tags, list) else []
    tags = [str(t).strip() for t in raw_tags if str(t).strip()][:10]
    return Summary(title=title.strip(), summary=summary, tags=tags)


def _extract_json(raw: str) -> dict | None:
    if not raw:
        return None
    candidates = [raw]
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if match:
        candidates.append(match.group(0))
    for candidate in candidates:
        try:
            obj = json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            return obj
    return None
