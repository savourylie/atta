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
from dataclasses import dataclass

import sqlite_vec

from atta.schema import get_meta

# Per-route candidate pool. The final top-20 / top-3 (§7.1) is applied after RRF
# fusion, so each route returns a generous pool of ranked candidates.
DEFAULT_LIMIT = 50

# RRF fusion constant (§7.2 starting value — robust, no weight tuning).
RRF_K = 60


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


# --- Route B (text vectors) and Route C (image vectors) — sqlite-vec KNN -----


@dataclass(frozen=True)
class SearchResults:
    """Hybrid search output — image and collection results kept separate (§7.2).

    Each entry is ``(id, rrf_score)`` ordered best-first. RRF scores are small
    floats, not probabilities — for display/sorting only.
    """

    images: list[tuple[int, float]]  # (asset_id, score), top-20
    collections: list[tuple[int, float]]  # (collection_id, score), top-3


def search_vec_text_assets(conn, query: str, limit: int = DEFAULT_LIMIT) -> list[tuple[int, int]]:
    """Route B (assets): BGE-M3 query embedding → KNN over ``asset_text_vec``."""
    from atta import embeddings

    return _knn(conn, "asset_text_vec", "asset_id", embeddings.embed_text(query), limit)


def search_vec_text_collections(
    conn, query: str, limit: int = DEFAULT_LIMIT
) -> list[tuple[int, int]]:
    """Route B (collections): BGE-M3 query embedding → KNN over ``collection_vec``."""
    from atta import embeddings

    return _knn(conn, "collection_vec", "collection_id", embeddings.embed_text(query), limit)


def search_vec_image_assets(conn, query: str, limit: int = DEFAULT_LIMIT) -> list[tuple[int, int]]:
    """Route C: SigLIP 2 text-tower query embedding → KNN over ``asset_image_vec``."""
    from atta import embeddings

    return _knn(conn, "asset_image_vec", "asset_id", embeddings.embed_image_query(query), limit)


def _knn(conn, table: str, id_col: str, qvec, limit: int) -> list[tuple[int, int]]:
    """Brute-force KNN (sqlite-vec 0.1.9). Vectors are L2-normalized, so L2 nearest
    == cosine most-similar. Returns ``[(id, rank)]`` rank 1-based, nearest first."""
    if qvec is None or limit < 1:
        return []
    blob = sqlite_vec.serialize_float32(qvec.tolist() if hasattr(qvec, "tolist") else list(qvec))
    # `table`/`id_col` are internal constants (never user input).
    sql = f"SELECT {id_col} FROM {table} WHERE embedding MATCH ? AND k = ? ORDER BY distance"
    try:
        rows = conn.execute(sql, (blob, limit)).fetchall()
    except sqlite3.OperationalError:
        return []
    return [(row[0], rank) for rank, row in enumerate(rows, start=1)]


def rrf_fuse(rankings: list[list[tuple[int, int]]], k: int = RRF_K) -> list[tuple[int, float]]:
    """Reciprocal Rank Fusion: ``score(d) = Σ_routes 1/(k + rank_r(d))``.

    Merges heterogeneous per-route rank lists with no weight tuning (§7.2).
    Returns ``[(id, score)]`` sorted by score descending, stable tie-broken by
    ascending id (deterministic).
    """
    scores: dict[int, float] = {}
    for ranking in rankings:
        for doc_id, rank in ranking:
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


# Route names used as keys in the per-route rankings (also the "route provenance"
# labels in the §10 benchmark run files — TICKET-018).
ROUTE_FTS = "fts"
ROUTE_TEXT_VEC = "text_vec"
ROUTE_IMAGE_VEC = "image_vec"


def _gather_route_rankings(
    conn, query: str, limit: int = DEFAULT_LIMIT
) -> tuple[dict[str, list[tuple[int, int]]], dict[str, list[tuple[int, int]]]]:
    """Run every route once and return named ``(asset_routes, collection_routes)``.

    Single source of truth for which routes feed images vs. collections, so both
    :func:`search` and :func:`search_detailed` stay in sync. The query is embedded
    once and shared across the text/image routes.
    """
    from atta import embeddings

    text_qvec = embeddings.embed_text(query)
    image_qvec = embeddings.embed_image_query(query)

    asset_routes = {
        ROUTE_FTS: search_fts_assets(conn, query, limit),  # Route A
        ROUTE_TEXT_VEC: _knn(conn, "asset_text_vec", "asset_id", text_qvec, limit),  # Route B
        ROUTE_IMAGE_VEC: _knn(conn, "asset_image_vec", "asset_id", image_qvec, limit),  # Route C
    }
    # Collections have no image vectors — Routes A + B only.
    collection_routes = {
        ROUTE_FTS: search_fts_collections(conn, query, limit),
        ROUTE_TEXT_VEC: _knn(conn, "collection_vec", "collection_id", text_qvec, limit),
    }
    return asset_routes, collection_routes


@dataclass(frozen=True)
class DetailedSearch:
    """:func:`search` output plus the per-route candidate rankings behind it.

    ``asset_routes`` / ``collection_routes`` map a route name (``fts`` /
    ``text_vec`` / ``image_vec``) to its ``[(id, rank)]`` candidate pool — the raw
    material the benchmark (§10) uses to attribute each hit to the routes that
    surfaced it (route provenance).
    """

    results: SearchResults
    asset_routes: dict[str, list[tuple[int, int]]]
    collection_routes: dict[str, list[tuple[int, int]]]


def _resolve_limits(conn, image_limit: int | None, collection_limit: int | None) -> tuple[int, int]:
    if image_limit is None:
        image_limit = int(get_meta(conn, "result_limit_images", "20"))
    if collection_limit is None:
        collection_limit = int(get_meta(conn, "result_limit_collections", "3"))
    return image_limit, collection_limit


def search(
    conn, query: str, *, image_limit: int | None = None, collection_limit: int | None = None
) -> SearchResults:
    """Hybrid search: fuse Routes A+B+C for images and A+B for collections (§7.1).

    The query is embedded once. Image and collection results are fused and
    truncated independently (defaults from ``meta``) and never interleaved.
    """
    if not query or not query.strip():
        return SearchResults(images=[], collections=[])
    image_limit, collection_limit = _resolve_limits(conn, image_limit, collection_limit)

    asset_routes, collection_routes = _gather_route_rankings(conn, query)
    fused_images = rrf_fuse(list(asset_routes.values()))
    fused_collections = rrf_fuse(list(collection_routes.values()))
    return SearchResults(
        images=fused_images[:image_limit],
        collections=fused_collections[:collection_limit],
    )


def search_detailed(
    conn, query: str, *, image_limit: int | None = None, collection_limit: int | None = None
) -> DetailedSearch:
    """Like :func:`search`, but also returns the per-route candidate rankings.

    Used by the §10 benchmark harness (TICKET-018) to record route provenance.
    Fusion and truncation are identical to :func:`search`.
    """
    if not query or not query.strip():
        empty = SearchResults(images=[], collections=[])
        return DetailedSearch(results=empty, asset_routes={}, collection_routes={})
    image_limit, collection_limit = _resolve_limits(conn, image_limit, collection_limit)

    asset_routes, collection_routes = _gather_route_rankings(conn, query)
    fused_images = rrf_fuse(list(asset_routes.values()))
    fused_collections = rrf_fuse(list(collection_routes.values()))
    results = SearchResults(
        images=fused_images[:image_limit],
        collections=fused_collections[:collection_limit],
    )
    return DetailedSearch(
        results=results, asset_routes=asset_routes, collection_routes=collection_routes
    )
