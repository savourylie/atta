# [TICKET-010] Pipeline Orchestrator & Transactional Write

## Status
`pending`

## Dependencies
- Requires: #007 ✅, #008 ✅, #009 ✅

## Description
Joins the per-image stages (hash/metadata → caption → OCR → embed) and lands results in the DB — assets row, FTS row, and both vec rows — in a single transaction (PRD §6.2 step 5). Owns the asset status lifecycle (`pending → processing → done | error`) and the §4 降級 rules: one bad image must never kill a run, and a model that fails to load must degrade gracefully (record errors, skip, continue) rather than crash. This module is the heart that `atta index` (#011) and the daemon (#022/#024) both drive.

## Acceptance Criteria
- [ ] `process_image(conn, path)` runs the full §6.2 stage sequence and writes assets + assets_fts + asset_text_vec + asset_image_vec atomically — a failure mid-write rolls back everything and records `status='error'` + `error_msg`
- [ ] Idempotent by hash (§4): a file whose `file_hash` already has a `done` asset is skipped without model calls; status transitions are persisted (`processing` visible mid-run)
- [ ] Degradation (§4): a per-image exception marks that asset `error` and the run continues to the next image; a model-load failure marks remaining work `error` with a clear message and returns cleanly — no crash path
- [ ] Tiny-image path (<64 px): caption/tags stay NULL (skip per §6.2), OCR + image embedding still run, text embedding only if there is any text — asset ends `done`
- [ ] FTS row carries: caption, ocr_text, tags as space-joined plain words (stripped of JSON punctuation), file_name = basename; `assets.tags` keeps the JSON array form

## Implementation Notes
- Files: `src/atta/pipeline.py`, `tests/test_pipeline.py` (model stages mocked for fast tests; one `slow` end-to-end test)
- Single worker by design (§4, §6.4) — no concurrency primitives needed yet; TICKET-026 adds the serialization lock when queries share the process
- Contentless FTS insert: `INSERT INTO assets_fts(rowid, caption, ocr_text, tags, file_name) VALUES (asset_id, …)` — rowid must equal `assets.id`; same pattern for vec tables (`asset_id` PK)
- Vectors serialized with `sqlite_vec.serialize_float32`
- Error messages should be short + actionable (`error_msg` column is user-visible via `atta show`)

## Testing
- `uv run pytest tests/test_pipeline.py` (mocked) and `-m slow` (one real image end-to-end)
- Manual: process one real image, inspect all four tables for its rows
