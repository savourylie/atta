# [TICKET-022] Work Queue & Incremental Indexing Semantics

## Status
`blocked`

## Dependencies
- Requires: #021

## Description
First daemonization ticket (M2): turn the M0 scan-everything indexer into true incremental semantics — add / change / delete / move (PRD §6.1) — with job claiming safe enough that the daemon and a manual `atta index` can coexist. Move detection is hash-based (§6.1: same hash at a new path = move → update `file_path` only, no reprocessing). Deletions are resolved as hard-deletes across assets + FTS + vec in one transaction: §6.1 says "標記移除" but the §5 CHECK constraint has no `removed` status, and disposability (§1) favors actually removing rows.

## Acceptance Criteria
- [ ] Scan-diff produces correct jobs: unknown path → add; known path + changed hash → change (full reprocess); path gone → delete; known hash at new path (old path gone) → move
- [ ] Delete removes the assets row, its FTS row, and both vec rows in one transaction, and decrements the collection's `asset_count` (a collection reaching 0 assets is removed — documented choice)
- [ ] Move updates `file_path` (and `collection_id`/`asset_count` when the move crosses folders) without touching caption/OCR/embeddings — `indexed_at` unchanged proves no reprocess
- [ ] Job claiming is atomic — `UPDATE jobs SET status='running' WHERE id = (SELECT … WHERE status='pending' …) RETURNING …` — so two concurrent drainers never double-process; covered by a unit test with two threads on a temp DB
- [ ] All four scenarios (add/change/delete/move) covered by tests manipulating a temp directory tree

## Implementation Notes
- Files: extend `src/atta/indexer.py`, `tests/test_incremental.py`
- Move detection needs the old row's hash: diff against all known (path → hash) pairs in one pass; a delete+add of identical content in the same scan collapses into a move
- FTS deletes require the `contentless_delete=1` option from #002 — this is where that decision pays off
- `busy_timeout` (#002) + WAL handle daemon/CLI write contention; keep transactions short
- This ticket is semantics only — no FSEvents yet (#023) and no long-running process (#024); drive it through scan-diff calls in tests

## Testing
- `uv run pytest tests/test_incremental.py`
- Manual: index a folder; then add one file, modify one, move one, delete one; re-run scan-diff and verify each path in sqlite3
