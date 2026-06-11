# [TICKET-004] Watch Config & Filesystem Scanner

## Status
`pending`

## Dependencies
- Requires: #002 ✅

## Description
The DB-backed watch list (`atta watch add|list|remove`, PRD §7.3) and the filesystem scanner that enumerates candidate images under watched folders. The scanner is a pure, reusable function: TICKET-011 (`atta index`) and TICKET-022 (incremental daemon scan) both consume it. Watch config goes in the `watched_folders` table — never a separate config file (§4 單一真相).

## Acceptance Criteria
- [ ] `uv run atta watch add ~/Pictures` stores the absolute, `~`-expanded, resolved path in `watched_folders`; adding a duplicate or nested-already-covered path is rejected with a friendly message; a nonexistent path errors clearly
- [ ] `uv run atta watch list` prints watched folders; `uv run atta watch remove <path>` unregisters one — already-indexed assets are retained, the folder just stops being watched (PRD leaves this undefined; documented choice)
- [ ] Scanner yields every file under watched folders matching the §6.1 whitelist — jpg/jpeg/png/gif/webp/heic/tiff/bmp, case-insensitive — recursively
- [ ] Hidden files and dot-directories are skipped; directory symlinks are not followed (no cycles); unit tests cover whitelist, hidden-skip, and case-insensitivity against a fixture tree

## Implementation Notes
- Files: `src/atta/scanner.py`, watch CLI in `src/atta/cli.py`, `tests/test_scanner.py`
- Whitelist exactly per §6.1 — videos/PDFs are out of scope (§3.2), do not add extensions
- Scanner returns `(path, size, mtime)` tuples cheaply (one `os.scandir` walk) so callers can hash-diff without re-stat-ing
- Skip `.DS_Store` implicitly via whitelist; skip zero-byte files

## Testing
- `uv run pytest tests/test_scanner.py`
- Manual: `atta watch add` a real folder, `atta watch list`, then a quick REPL run of the scanner over it
