# [TICKET-003] Model Registry & Prefetch

## Status
`pending`

## Dependencies
- Requires: #001 ✅

## Description
One module that pins every model the system uses, plus CLI commands to prefetch and inspect them. Atta needs at least three multi-GB weight sets (caption VLM, text embedding, image embedding; later a small summarizer/translator LLM). Without this ticket, the first `atta index` run stalls for tens of minutes downloading weights, and each model ticket (007–009) reinvents download/error plumbing. Centralizing here also gives §10 benchmarking a single place to register alternative candidates (Qwen3-VL, multilingual-e5) later.

Downloading weights is not a cloud dependency: PRD §1 forbids uploading images and cloud inference APIs, not fetching open weights once.

## Acceptance Criteria
- [ ] `src/atta/models/registry.py` maps logical roles → pinned HF repo ids per PRD §8: `caption` → Qwen2.5-VL-7B-Instruct 4-bit (mlx-community), `text_embed` → BGE-M3, `image_embed` → SigLIP 2; the mapping is data, so roles/candidates can be added without touching callers
- [ ] `uv run atta models download` prefetches all registered models into the local HF cache with progress output; re-running skips models already present
- [ ] `uv run atta models status` lists each role: repo id, downloaded yes/no, on-disk size, cache path — and works fully offline
- [ ] With weights missing and network off, commands fail with one clear actionable message (download command to run), not a stack trace

## Implementation Notes
- Files: `src/atta/models/registry.py`, `src/atta/models/__init__.py`, CLI wiring in `src/atta/cli.py`
- Use `huggingface_hub.snapshot_download`; detect presence via `huggingface_hub.scan_cache_dir()` (no network)
- Registry is ids + metadata only — actual model loading code lives in the consuming tickets (007/008/009/019); a config override hook (env var or `meta` table once #002 lands) lets §10 benchmarks swap candidates per role
- The `summarizer` role is registered in TICKET-019 when mlx-lm lands
- Exact SigLIP 2 checkpoint (so400m, multilingual text tower) is confirmed by the TICKET-009 spike; registry value may be updated there

## Testing
- `uv run atta models status` before/after `uv run atta models download` (expect several GB; do it on good wifi)
- Unit test: registry returns pinned ids; status renders with a mocked cache scan
