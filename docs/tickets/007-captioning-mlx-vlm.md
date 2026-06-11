# [TICKET-007] Captioning via mlx-vlm

## Status
`pending`

## Dependencies
- Requires: #006 ✅

## Description
The VLM captioner (PRD §6.2 step 2): for each image, one English caption focused on searchable concrete nouns + style words, plus 5–10 tags, from the pinned Qwen2.5-VL-7B-Instruct 4-bit via mlx-vlm. Captions are the backbone of text-side retrieval — their quality is judged solely by retrieval contribution, not benchmark scores (§8). This is the slowest pipeline stage (≤3 s/image budget, §6.4) and the first MLX model integration.

## Acceptance Criteria
- [ ] `caption(path)` returns `{"caption": str, "tags": [str]}` (5–10 tags) using the registry's `caption` model and a fixed prompt that demands one sentence of concrete searchable nouns + style descriptors, output as JSON (§6.2)
- [ ] Images smaller than 64 px on either side are skipped without a model call, returning a typed skip marker (§6.2)
- [ ] Malformed model output: one retry, then degrade to plain-text caption with empty tags (logged warning) — the function never raises on bad JSON
- [ ] Model is lazy-loaded on first call (importing the module loads nothing); the caption model id can be overridden through the registry hook (enables §10 caption-model comparisons, e.g. Qwen3-VL)
- [ ] Manual timing on this machine is recorded in the ticket: seconds/image over ≥10 real images, compared against the ≤3 s soft budget (§6.4)

## Implementation Notes
- Files: `src/atta/caption.py`, `tests/test_caption.py` (model tests marked `slow`)
- Deps: `mlx-vlm` (pulls mlx). Generation: temperature 0, bounded max tokens (~200)
- Prompt is a module constant — changing it implies `atta index --force` to re-caption; note that in the docstring
- JSON extraction: tolerate code fences / leading text (regex for first `{…}` block); GIF/animated → first frame
- Memory: 7B 4-bit ≈ ~5 GB; load/unload management arrives in TICKET-026 — here just lazy-load

## Testing
- `uv run pytest tests/test_caption.py -m slow` with weights present
- Manual: caption 10 diverse real images; eyeball that captions name concrete objects (the 黑貓日曆 logo test image should yield "black cat", "calendar", "logo"-type terms)
