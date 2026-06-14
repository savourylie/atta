# [TICKET-025] TEST: Checkpoint 4 — Daemon Incremental Gate

## Status
`deferred`

> **Deferred (2026-06-14):** Manual real-machine gate — requires loading the
> launchd agent, logout/login + reboot checks, TCC / Full Disk Access grants, a
> live `kill -9` relaunch, and Activity-Monitor observation. Cannot be executed
> by an agent. The infrastructure it gates (#022–#024) is implemented and unit-
> tested; this is ready for Calvin to run on his machine. Downstream M2 code
> (#026–#028) was built ahead per the working directive.

## Dependencies
- Requires: #024 ✅

## Description
Tickets 022–024 made Atta autonomous: incremental semantics, live FSEvents, and a launchd-managed daemon. This checkpoint verifies the "new image lands → automatically searchable" loop on the real machine — the infrastructural half of the M2 magic moment (the summarizer half comes next).

Gates the rest of Phase 3: model lifecycle (#026), the warm query socket (#027), and the summarizer (#028) all run *inside* this daemon, so its stability and TCC permissions must be proven first.

## Acceptance Criteria
- [ ] `atta daemon start` → `status` shows running; after logout/login (or reboot), the agent is running again (`RunAtLoad` verified)
- [ ] Copy a new image into a watched folder → within ~1 minute it is `done` and findable via `atta search`, with zero manual commands
- [ ] Move a file between watched folders → `file_path` + collection updated, `indexed_at` unchanged (no reprocess); delete a file → it disappears from search results and its FTS/vec rows are gone (sqlite3 count check)
- [ ] Drop a corrupt file → `error` row with message, daemon alive, queue drains to 0 (`atta stats`); `kill -9` the daemon → launchd restarts it and the startup scan-diff catches a file added while it was down
- [ ] TCC grants done and documented: the daemon reads ~/Pictures (or the chosen watched folders) without permission errors, following the steps from #024

## Implementation Notes
- This is a manual test execution ticket — no code changes unless bugs are found during testing.
- Common failure modes: TCC silently returning empty directory listings (looks like "no events" — check `daemon.log` first), launchctl bootstrap failing on a stale agent (bootout first), Finder copies firing events before the file settles (the #023 settle check should absorb this — verify with a large file).
- Keep Activity Monitor open during the run: the daemon should sit near-idle CPU when the queue is empty.

## Testing
- Execute the criteria in order on the real machine; check boxes and paste relevant `daemon.log` snippets for the degradation cases into this file.
