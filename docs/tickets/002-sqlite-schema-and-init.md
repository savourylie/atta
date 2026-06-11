# [TICKET-002] SQLite Schema & `atta init`

## Status
`pending`

## Dependencies
- Requires: #001 ✅

## Description
Create the single SQLite database that is Atta's only state ("單一真相", PRD §4): the §5 DDL verbatim (assets, collections, both FTS5 tables, three sqlite-vec `vec0` tables) plus three state tables the PRD requires but doesn't spell out — `watched_folders` (watch list), `jobs` (the work queue §4 says lives in atta.db), and `meta` (schema version + default settings, per §7.3 "`atta init` 建 DB、寫入預設設定"). Everything downstream reads and writes through this module, so decisions here (contentless-delete FTS, version pins) ripple everywhere.

The whole index is disposable by design (§1 可拋棄性): the DB can be deleted and rebuilt; original files are never touched.

## Acceptance Criteria
- [ ] `uv run atta init` creates `atta.db` (default `~/Library/Application Support/atta/atta.db`, overridable via `ATTA_DB` env var) with `journal_mode=WAL`, a `busy_timeout`, and all 10 tables: the 7 from PRD §5 + `watched_folders`, `jobs`, `meta`
- [ ] sqlite-vec is pinned `==0.1.9` (PRD §8 — no 0.1.10-alpha), loaded via `sqlite_vec.load(conn)` in the shared connection helper; init aborts with a clear error if `vec_version()` ≠ 0.1.9
- [ ] FTS5 tables are created contentless with `contentless_delete=1`; init asserts SQLite ≥ 3.43 with an actionable error otherwise (without this, M2 deletions cannot remove FTS rows)
- [ ] Re-running `atta init` is idempotent (no-op) and prints the DB path + schema version
- [ ] `meta` stores `schema_version` and defaults (result limits 20/3 per §7.1, summarizer thresholds per §6.3)

## Implementation Notes
- Files: `src/atta/db.py` (connection helper: WAL, busy_timeout, extension load, `get_db()`), `src/atta/schema.py` (DDL strings + `init_db()`), CLI wiring in `src/atta/cli.py`
- §5 DDL verbatim including indexes (`idx_assets_hash`, `idx_assets_status`) and CHECK constraint on `assets.status`
- Vector dims start at the §5 placeholders (text 1024 / image 1152); TICKET-009 confirms or adjusts them once embedding models are final — keep dims as constants in `schema.py`
- `jobs` table suggestion: `id, file_path, kind ('add'|'change'|'delete'|'move'), status ('pending'|'running'|'done'|'error'), payload, created_at` — exact shape may be refined by #011/#022
- Verify `conn.enable_load_extension(True)` works in the uv-managed interpreter (macOS system Pythons historically lack it) — fail loudly at init if not
- Disposability: document `rm atta.db*` + `atta init` + `atta index` as the full recovery path

## Testing
- `uv run atta init` twice; inspect with `sqlite3 ~/Library/Application\ Support/atta/atta.db ".tables" "PRAGMA journal_mode;" "SELECT vec_version();"`
- `uv run pytest tests/test_schema.py` (temp-dir DB via `ATTA_DB`)
