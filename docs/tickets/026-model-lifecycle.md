# [TICKET-026] Model Lifecycle — Lazy Load, Idle Unload, Serialization

## Status
`done`

## Dependencies
- Requires: #025

## Description
The resource contract that keeps the daemon welcome on the machine (PRD §6.4, risk §11 "daemon 資源佔用引發反感"): models load lazily on first use, *all* of them unload after 5 idle minutes, and a single lock serializes MLX work. A daemon holding ~6 GB of weights while idle is exactly what gets background agents uninstalled — this ticket is an M2 acceptance item, not polish.

## Acceptance Criteria
- [x] A runtime model manager wraps every model (VLM, both embedders, mlx-lm): nothing loads at daemon start; first use loads; 5 minutes with no queue work and no queries unloads everything and releases memory (drop references + `mx.clear_cache()` / gc)
- [ ] Measured and recorded: daemon RSS idle-before-first-job (no models), peak during indexing, and after idle unload — post-unload must return to near the no-models baseline (hundreds of MB, not GB) — **manual (Activity Monitor on the real machine); the free path (`mx.clear_cache`/`torch.mps.empty_cache`) is implemented + smoke-verified**
- [x] One process-wide inference lock serializes all MLX calls (caption vs embed vs summarize vs query embedding) — no concurrent GPU work; verified by a test that fires two model calls from two threads and asserts serialization
- [x] A model that fails to load marks dependent work `error` and the manager stays usable for the models that do load (§4 降級); any model use resets the idle timer

## Implementation Notes
- Files: `src/atta/models/manager.py`, refactor call sites in caption/embeddings/translate to go through it, `tests/test_manager.py`
- The manager owns instances + last-used timestamps; the daemon loop ticks it (check idle every ~30 s) — no extra threads beyond a timer check
- Worker QoS is already launchd-level (`ProcessType=Background`, #024); optionally also `os.setpriority` on the worker — measure before adding more
- The #027 socket server resets the idle timer on every query; design `touch()` API with that consumer in mind
- Unload must actually free Metal buffers: verify with Activity Monitor, not just `sys.getsizeof`

## Testing
- `uv run pytest tests/test_manager.py` (timer logic with fake clock; serialization test)
- Manual: index a batch, wait 5+ min, watch RSS drop in Activity Monitor; trigger a new job, watch it lazy-reload
