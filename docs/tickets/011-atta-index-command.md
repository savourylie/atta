# [TICKET-011] `atta index` Command

## Status
`pending`

## Dependencies
- Requires: #010 ✅

## Description
The manual full-scan entry point (PRD §7.3): scan watched folders, diff against the DB, enqueue work into the `jobs` table, and drain it synchronously through the pipeline. Routing even the manual command through the queue makes `atta stats` queue-depth truthful from M0 and means the M2 daemon reuses this exact path (§4: the work queue lives in atta.db). Also creates collection rows — folders are first-class from day one (§1: collection-level meaning equals image-level) even though AI summaries only arrive in M2.

## Acceptance Criteria
- [ ] `uv run atta index` scans watched folders, diffs by (path, hash), enqueues only new/changed files as jobs, then drains the queue with progress output (`[n/total] path`)
- [ ] Every indexed image's folder gets a `collections` row (folder_path = immediate parent dir), `assets.collection_id` is set, and `asset_count` is accurate after the run
- [ ] `uv run atta index --force` wipes derived data (caption/tags/ocr/FTS/vec rows), resets statuses to `pending`, and reprocesses everything — the §4 "全量重建" path (hidden alias `atta reindex` accepted, since §4 uses that wording)
- [ ] Ctrl-C mid-run leaves the DB consistent (WAL + per-image transactions); re-running resumes pending jobs without redoing `done` work
- [ ] Queue depth is observable live: while indexing in one terminal, `sqlite3 <db> "SELECT COUNT(*) FROM jobs WHERE status='pending'"` from another shows it draining

## Implementation Notes
- Files: `src/atta/indexer.py` (scan-diff + enqueue + drain), CLI wiring in `src/atta/cli.py`, `tests/test_indexer.py`
- Diff rule for M0: unknown path → add; known path + changed mtime/size → re-hash → changed hash = change job. Full move/delete semantics arrive in TICKET-022 — keep the diff function shaped for that extension
- `--force` wipes derived columns + FTS/vec rows but keeps asset ids stable where possible; simplest correct alternative (delete all rows, re-add) is acceptable — document the choice (disposability §1 makes both fine)
- Progress: plain stderr lines (no TUI dependency)

## Testing
- `uv run pytest tests/test_indexer.py` (pipeline mocked)
- Manual: index a ~20-image folder; re-run (expect 0 jobs); `--force` (expect full rework)
