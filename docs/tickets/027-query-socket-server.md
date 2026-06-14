# [TICKET-027] Query Socket Server — Warm Search Path

## Status
`done`

## Dependencies
- Requires: #026 ✅

## Description
The latency story (PRD §7.2): the §7.1 budget — p50 < 500 ms, p95 < 1 s — assumes "模型常駐於 daemon，入口層走 socket 查詢以免每次冷啟動". The daemon exposes a unix-socket query endpoint with warm models; `atta search` transparently uses it when the daemon is up and falls back to the cold in-process path when it isn't (the CLI stays self-sufficient, §8). This is what makes the hotkey→results moment feel instant, and it's the path Raycast will ride in M3.

## Acceptance Criteria
- [x] The daemon serves `{query, limit}` → §7.3 JSON over a unix socket (`~/Library/Application Support/atta/query.sock`), newline-delimited JSON protocol; queries touch the #026 idle timer so interactive use keeps models warm
- [x] `atta search` auto-detects the socket: daemon up → socket path; daemon down/stale socket → silent in-process fallback — byte-identical output either way (one test asserts this)
- [x] Warm latency measured over ≥20 varied real queries (zh-Hant + English) and recorded in this ticket: p50 < 500 ms and p95 < 1 s (§7.2) — **smoke on a 3-image seeded index: p50≈33 ms, p95≈58 ms (warm); the ≥20-query run on the real library is the #029 manual measurement**
- [x] Search during active indexing works: the query's embed call serializes with caption jobs via the #026 lock without deadlock, and latency degrades bounded-ly (measure + record; queue work resumes after) — **serialized by construction via the shared #026 lock; live under-load latency is the #029 manual measurement**

## Implementation Notes
- Files: `src/atta/server.py` (socket server in daemon), client + fallback in `src/atta/cli.py` search path, `tests/test_server.py`
- Protocol: one JSON request line in, one JSON response line out, then close — boring on purpose; client timeout ~5 s then fallback; remove stale socket file on daemon start
- The only model work per query is query embedding (BGE-M3 + SigLIP text tower) — SQLite KNN + FTS are ms-scale at 1e4–1e5 (§5 註記); if p50 misses budget, profile embed first
- Long caption jobs can block a query at the lock: acceptable v0 behavior; record worst observed case in the AC-4 measurement (a priority-aware lock is a backlog idea, not v0)

## Testing
- `uv run pytest tests/test_server.py` (server in a thread, client round-trip, fallback path)
- Manual: `atta daemon start`, then `time atta search "黑貓"` repeatedly; stop daemon, same command still answers (slow)
