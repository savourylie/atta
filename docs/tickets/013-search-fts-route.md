# [TICKET-013] Search Route A — FTS5/BM25

## Status
`pending`

## Dependencies
- Requires: #012 ✅

## Description
The first of three retrieval routes (PRD §7.1 Route A): BM25 full-text search over `assets_fts` (caption, ocr_text, tags, file_name) and `collections_fts` (title, summary, tags, folder_path). FTS is the precision route for exact words — filenames, OCR'd screenshot text, English caption terms. It deliberately ships before the vector routes so each route can be validated in isolation (and later ablated in the §10 benchmark).

## Acceptance Criteria
- [ ] `search_fts_assets(conn, query, limit) -> [(asset_id, rank)]` returns BM25-ranked matches over all four asset FTS columns; `search_fts_collections(...)` does the same over collections_fts
- [ ] Raw user text is safely escaped/quoted for FTS5 MATCH — queries containing quotes, parentheses, hyphens, or CJK never raise FTS syntax errors; an empty or all-punctuation query returns `[]`, not an exception
- [ ] English query "black cat" matches the black-cat fixture caption; a filename fragment query matches via `file_name`
- [ ] Documented-by-test: a pure zh-Hant semantic query may miss in FTS (unicode61 splits CJK per character — §5 註記 accepts this; the vector routes carry zh-Hant)

## Implementation Notes
- Files: `src/atta/search.py` (new — Routes B/C and fusion extend this file in #014), `tests/test_search_fts.py`
- Use `bm25(assets_fts)` ordering; return rank positions (1-based) alongside ids — RRF (#014) consumes rank order, not raw scores (§7.2: RRF is robust to heterogeneous scores)
- Escape strategy: wrap each whitespace token in double quotes (`"tok1" "tok2"`), which disables FTS operators from user input
- Collections search will return little before M2 (only folder_path is populated) — that's expected and fine

## Testing
- `uv run pytest tests/test_search_fts.py` against a seeded temp DB
- Manual: a couple of queries through a REPL against the Checkpoint-1 index
