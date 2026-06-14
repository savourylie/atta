# [TICKET-024] Daemon Process & launchd Agent

## Status
`done`

## Dependencies
- Requires: #023 ✅

## Description
The long-running process (PRD F1, §4): on startup a full scan-diff (§6.1 — catch everything missed while down), then the FSEvents watcher feeds the queue while a single low-QoS worker drains it. Managed as a launchd user agent via `atta daemon start|stop|status`. The §4 降級 contract is absolute here: a poisoned image, a failed model load, repeated errors — the daemon logs, marks, skips, and keeps running. It must never die from pipeline trouble, and if it does die, launchd restarts it.

## Acceptance Criteria
- [x] `atta daemon start|stop|status` generate/bootstrap/bootout a launchd user agent (`~/Library/LaunchAgents/com.atta.daemon.plist` with `RunAtLoad`, `KeepAlive`, `ProcessType=Background` for low scheduling priority, §6.4); `status` reports running/stopped, pid, and current queue depth
- [x] Daemon lifecycle: startup scan-diff → watcher events → single worker drains jobs sequentially; new images become searchable with no manual command (F1 end-to-end at module level)
- [x] Degradation (§4): a corrupt file marks `error` and the loop continues; a model-load failure logs + marks affected jobs and the daemon stays alive serving everything else; an induced crash (kill -9) is restarted by launchd (KeepAlive configured; live kill-9 verification is #025)
- [x] `atta daemon run` runs the same loop in the foreground with verbose logging (debug mode); background logs go to `~/Library/Logs/atta/daemon.log` with rotation

## Implementation Notes
- Files: `src/atta/daemon.py`, plist template + launchctl wiring in `src/atta/launchd.py`, CLI wiring
- launchctl modern syntax: `launchctl bootstrap gui/$UID <plist>` / `bootout`; plist `ProgramArguments` invokes the project's `atta` (uv-installed path — resolve at plist-generation time, not hardcoded)
- TCC: ~/Pictures, ~/Downloads, ~/Desktop are privacy-protected; the daemon (i.e. the python binary) may need Full Disk Access or per-folder grants — write the granting steps into Checkpoint 4 (#025) and surface a readable permission-denied error in `daemon.log`
- Idle behavior here is just "sleep when queue empty"; model unloading is #026 — don't half-build it here
- In-daemon logging: stdlib `logging` + `RotatingFileHandler`

## Testing
- `uv run pytest tests/test_launchd.py` (plist generation + status parsing; launchctl mocked)
- Manual: `atta daemon start`, drop a file into a watched folder, watch the log process it; `kill -9` the pid and verify relaunch; `atta daemon stop`
