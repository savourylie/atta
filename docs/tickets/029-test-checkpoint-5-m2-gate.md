# [TICKET-029] TEST: Checkpoint 5 — M2 Gate: Autonomous Indexing, Summaries, Latency, Resources

## Status
`deferred`

> **Deferred (2026-06-14):** Manual real-machine M2 gate — needs the live daemon
> indexing a real 400-image folder, the §7.2 warm-latency measurement, and the
> §6.4 resource (RSS/idle-unload/low-QoS) observation in Activity Monitor. Cannot
> be executed by an agent. The code it gates (#022–#024, #026–#028) is implemented
> and unit/smoke-tested; ready for Calvin to run.

## Dependencies
- Requires: #027 ✅, #028 ✅

## Description
The PRD §9 M2 acceptance: "新圖落地 → 自動可搜；資料夾自動有摘要" — plus the two non-functional contracts that became testable this phase: the §7.2 warm-latency budget (socket path) and the §6.4 resource budget (idle unload, low QoS). Together with Checkpoint 4 this proves the full M2 magic moment (§2): a 400-image folder becomes a known, summarized, searchable collection with the user typing nothing.

Gates Phase 4: Raycast is a thin client over exactly the daemon+socket+JSON stack verified here.

## Acceptance Criteria
- [ ] Fresh ~400-image folder added to a watched dir → background-indexed by the daemon → its collection appears with a sensible AI title + 2–3 sentence summary + tags, zero user input (M2 magic moment); foreground apps stayed responsive during indexing (§6.4 低 QoS — subjective but note any jank)
- [ ] zh-Hant folder-level query (e.g. 「JRPG 角色設定 參考包」) returns that collection in top-3 collections; an object query for one of its images still hits at image level
- [ ] Warm latency via socket: p50 < 500 ms, p95 < 1 s over ≥20 mixed queries (§7.2) — numbers recorded here
- [ ] Resource contract: after 5+ idle minutes, daemon RSS drops to the unloaded baseline (Activity Monitor screenshot/number recorded); next query transparently re-warms (first-query latency after unload recorded — expected seconds, acceptable)
- [ ] `atta stats` truthful at rest: queue 0, counts match reality, collection summarized-count correct; `daemon.log` clean of unexpected errors over the test session

## Implementation Notes
- This is a manual test execution ticket — no code changes unless bugs are found during testing.
- Common failure modes: summarizer trigger never firing (debounce/threshold logic — check with `sqlite3 "SELECT folder_path, asset_count, summarized_at FROM collections"`), unload not releasing Metal memory (RSS stays GB-high — #026 regression), first warm query paying a cold-model penalty because a query arrived during the unload window.
- Use the golden set queries as the latency sample — doubles as an M2 quality regression spot-check against the Checkpoint-3 numbers.

## Testing
- Execute criteria in order on the real machine; check boxes, record latency percentiles + RSS numbers in this file. This data is also the §11 "daemon 資源佔用" risk sign-off.
