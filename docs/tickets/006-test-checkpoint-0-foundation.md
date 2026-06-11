# [TICKET-006] TEST: Checkpoint 0 — Foundation Gate

## Status
`pending`

## Dependencies
- Requires: #003 ✅, #005 ✅

## Description
Tickets 001–005 built the non-ML skeleton: package + CLI, the SQLite schema with FTS5/sqlite-vec, the model registry, the watch list + scanner, and hash/metadata extraction. This checkpoint verifies all of that plumbing end-to-end before the slow-to-iterate model tickets (007–009) begin.

This is a gate: extension loading, SQLite version, and schema shape are the things that are painful to discover broken later (every pipeline ticket writes through them). Nothing past this ticket starts until every criterion passes.

## Acceptance Criteria
- [ ] Fresh-clone flow passes: `uv sync && uv run atta init && uv run atta watch add <fixtures dir>` — then `uv run atta init` again reports already-initialized (idempotent, no error)
- [ ] `sqlite3 <db> ".tables"` shows all 10 tables (assets, collections, assets_fts, collections_fts, asset_text_vec, asset_image_vec, collection_vec, watched_folders, jobs, meta); `PRAGMA journal_mode` returns `wal`
- [ ] `SELECT vec_version()` through the app's own connection helper returns `v0.1.9`
- [ ] Scanner over the fixture tree finds exactly the whitelisted images (including an uppercase `.HEIC`), skipping hidden files and dot-directories
- [ ] `uv run pytest` and `uv run ruff check .` are green; `uv run atta models status` renders all three roles offline (downloading the weights themselves may be deferred to overnight before Checkpoint 1)

## Implementation Notes
- This is a manual test execution ticket — no code changes unless bugs are found during testing.
- Common failure modes: `enable_load_extension` unavailable (interpreter not uv-managed python-build-standalone → recreate venv), SQLite < 3.43 (same fix), sqlite-vec resolving to 0.1.10-alpha (check the `==0.1.9` pin), scanner following a symlink cycle (hangs).
- Environment: Apple Silicon Mac, no network needed except optionally for `models download`.

## Testing
- Run the commands above in order; record pass/fail per criterion in this file (check the boxes) and fix-forward any failures before marking done.
- Kick off `uv run atta models download` overnight after this gate passes so Checkpoint 1 isn't blocked on multi-GB downloads.
