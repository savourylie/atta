# [TICKET-014] Search Routes B/C — Vectors + RRF Fusion

## Status
`pending`

## Dependencies
- Requires: #013 ✅

## Description
The remaining retrieval routes and the fusion that makes search hybrid (PRD §7.1): Route B embeds the query with BGE-M3 and KNNs `asset_text_vec` + `collection_vec`; Route C embeds the query with SigLIP 2's multilingual text tower and KNNs `asset_image_vec`. Reciprocal Rank Fusion (k=60) merges the three routes — pinned by §7.2 as the starting fusion precisely because it needs no weight tuning and is robust to heterogeneous scores. This ticket completes F4 (hybrid search) and the machinery behind F5 (zh-Hant queries hitting English captions).

## Acceptance Criteria
- [ ] Route B: `query → embed_text → KNN` over `asset_text_vec` and `collection_vec` using sqlite-vec 0.1.9 syntax (`WHERE embedding MATCH ? AND k = ?`, query serialized via `serialize_float32`)
- [ ] Route C: `query → embed_image_query (SigLIP 2 text tower) → KNN` over `asset_image_vec`
- [ ] `rrf_fuse(rankings, k=60)` merges per-route rank lists deterministically (stable tie-break by id); unit-tested on synthetic rankings including partial overlap and disjoint lists
- [ ] `search(conn, query)` returns top-20 images and top-3 collections (§7.1 defaults from `meta`), grouped separately — image and collection results are never interleaved (§7.2)
- [ ] zh-Hant fixture test: query 「黑貓」 retrieves the black-cat image via the vector routes even though FTS misses it (F5 end-to-end at module level)

## Implementation Notes
- Files: extend `src/atta/search.py`, `tests/test_search_hybrid.py`
- Per-route retrieval depth: fetch ~50 per route before fusion (≥ final limit; constant, documented)
- RRF: `score(d) = Σ_routes 1/(k + rank_r(d))`, k=60 — no per-route weights yet; weighted fusion is a post-benchmark decision (§7.2)
- Collection-level fusion uses Routes A+B only (collections have no image vectors)
- Brute-force KNN is fine at the 1e4–1e5 scale (§5 註記) — do NOT reach for ANN indexes (0.1.10-alpha is explicitly banned, §8)

## Testing
- `uv run pytest tests/test_search_hybrid.py -m slow` (real embeddings over a seeded mini-index)
- Manual REPL: 「黑貓日曆 logo」-style queries against the Checkpoint-1 index, verify plausible ordering
