# [TICKET-016] CLI Result Actions (Quick Look / Open / Reveal / Path)

## Status
`pending`

## Dependencies
- Requires: #015 ✅

## Description
The F7 result actions on the CLI: preview (Quick Look), open, Reveal in Finder, and copy file path. PRD F6 names "CLI + Quick Look" as the fallback entry point and §8 confirms the CLI is an entry in its own right — without this ticket, F7 actions would exist only in Raycast (M3) and the M0/M1 checkpoints would have no way to actually *look at* results. Deliberately dumb: thin subprocess wrappers around macOS built-ins.

## Acceptance Criteria
- [ ] `uv run atta ql <asset_id>` opens the image in Quick Look (`qlmanage -p`)
- [ ] `uv run atta open <asset_id>` opens it in the default app; `uv run atta reveal <asset_id>` reveals it in Finder (`open -R`)
- [ ] `uv run atta path <asset_id>` prints the absolute path alone on stdout (pipeable to `pbcopy` — F7 複製檔案路徑); all four commands exit non-zero with a clear message for an unknown id or a file missing on disk

## Implementation Notes
- Files: CLI wiring in `src/atta/cli.py` (one small `_resolve_asset_path` helper), `tests/test_cli_actions.py`
- `qlmanage -p <path>` is good enough for a fallback entry (its window chrome is ugly; fine); suppress its stderr noise
- "Missing on disk" happens when files were deleted/moved after indexing — before M2's incremental handling lands, just report it honestly
- Keep it dumb: no thumbnail generation, no interactive picker — scope guard against the §3.2 "完整 DAM" direction

## Testing
- `uv run pytest tests/test_cli_actions.py` (subprocess calls mocked; id-resolution logic real)
- Manual: `atta search`, pick an id, run all four actions
