# [TICKET-023] FSEvents Watcher

## Status
`pending`

## Dependencies
- Requires: #022 ✅

## Description
Live filesystem watching (PRD F1, §6.1 執行中): FSEvents — via the `watchdog` library's native FSEvents backend — monitors watched folders and feeds the job queue. The hard part isn't watching, it's noise: a 400-image folder drop produces an event storm, files are still being written when their first event fires, and editors create temp files. Coalescing + settle checks keep the queue clean so #022's semantics receive sane input.

## Acceptance Criteria
- [ ] A watchdog observer (FSEvents backend) watches all `watched_folders`; whitelist-filtered create/modify/delete/move events become the corresponding #022 jobs
- [ ] Burst coalescing: dropping a many-file folder is debounced (events accumulate until a ~2 s quiet window) into one batch of enqueues with no duplicate jobs per file
- [ ] Settle check: a file still growing (size changing between two samples) is re-checked rather than enqueued mid-copy; partial files never reach the pipeline
- [ ] watchdog-reported renames map to move jobs; a delete+create pair of the same content within one batch also resolves to a move (hash rule, §6.1); `.DS_Store` and hidden files produce no jobs
- [ ] Watch-list changes are picked up: `atta watch add` while the watcher runs starts watching the new folder (or the documented behavior is an automatic watcher restart)

## Implementation Notes
- Files: `src/atta/watcher.py`, `tests/test_watcher.py`
- Dep: `watchdog` (pinned) — its FSEventsObserver is the macOS-native path; do not hand-roll pyobjc FSEvents
- The watcher only enqueues — it never touches the pipeline directly; the daemon's drain loop (#024) consumes
- Tests: drive the debounce/settle logic with synthetic events (fast); one integration test with a real observer on a temp dir marked `slow`
- Watch-list pickup: simplest is polling `watched_folders` every ~30 s and rescheduling observers — document whichever is chosen

## Testing
- `uv run pytest tests/test_watcher.py` (+ `-m slow` for the real-observer test)
- Manual: run the watcher in foreground (debug hook), drop/rename/delete files, watch jobs appear once each
