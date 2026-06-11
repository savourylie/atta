"""Search routes (PRD §7). Route A here (FTS5/BM25); Routes B/C + RRF land in #014.

FTS is the precision route for exact words — filenames, OCR'd screenshot text,
English caption terms. Raw user text is escaped so no MATCH query can raise a
syntax error: each whitespace token is wrapped in a double-quoted phrase (with
internal quotes doubled), which makes every FTS5 operator (AND/OR/NEAR/``*``,
parentheses, ...) inert. Empty / all-punctuation queries return ``[]``.

Routes return ``(id, rank)`` with rank 1-based and best-first — RRF (#014)
consumes rank order, not raw scores (§7.2: RRF is robust to heterogeneous scores).
"""

from __future__ import annotations

import sqlite3

# Per-route candidate pool. The final top-20 / top-3 (§7.1) is applied after RRF
# fusion in #014, so each route returns a generous pool of ranked candidates.
DEFAULT_LIMIT = 50


def build_fts_match(query: str) -> str | None:
    """Turn raw user text into a safe FTS5 MATCH expression, or ``None`` if empty.

    Each whitespace token becomes a double-quoted phrase so user-supplied FTS
    operators are treated as literal text and cannot raise a syntax error.
    """
    if not query:
        return None
    phrases = []
    for token in query.split():
        if not any(ch.isalnum() for ch in token):
            continue  # all-punctuation token (e.g. "()", "--") — nothing to match
        escaped = token.replace('"', '""')  # double internal quotes per FTS5 rules
        phrases.append(f'"{escaped}"')
    if not phrases:
        return None
    return " ".join(phrases)


def search_fts_assets(conn, query: str, limit: int = DEFAULT_LIMIT) -> list[tuple[int, int]]:
    """BM25 search over ``assets_fts`` (caption, ocr_text, tags, file_name).

    Returns ``[(asset_id, rank)]`` with rank 1-based, best match first.
    """
    return _fts_search(conn, "assets_fts", query, limit)


def search_fts_collections(conn, query: str, limit: int = DEFAULT_LIMIT) -> list[tuple[int, int]]:
    """BM25 search over ``collections_fts`` (title, summary, tags, folder_path).

    Returns little before M2 (only folder_path is populated until the summarizer
    runs) — that is expected.
    """
    return _fts_search(conn, "collections_fts", query, limit)


def _fts_search(conn, table: str, query: str, limit: int) -> list[tuple[int, int]]:
    match = build_fts_match(query)
    if match is None:
        return []
    # `table` is an internal constant (never user input); bm25() orders best-first.
    sql = f"SELECT rowid FROM {table} WHERE {table} MATCH ? ORDER BY bm25({table}) LIMIT ?"
    try:
        rows = conn.execute(sql, (match, limit)).fetchall()
    except sqlite3.OperationalError:
        # Any residual FTS5 syntax edge degrades to "no results", never an error.
        return []
    return [(row[0], rank) for rank, row in enumerate(rows, start=1)]
