# [TICKET-009] Embeddings — Text & Image

## Status
`done`

## Dependencies
- Requires: #006 ✅

## Spike Result (recorded 2026-06-11)
- **Text embedder**: BGE-M3 (`BAAI/bge-m3`), **1024-d**. Dense vector = the CLS token's last hidden state, L2-normalized.
- **Image embedder**: SigLIP 2 **so400m-`patch14-384`** (`google/siglip2-so400m-patch14-384`), **1152-d**. Switched from the `-naflex` checkpoint: its variable-resolution `get_image_features` returns per-patch features `(1,256,1152)` rather than a pooled vector. patch14-384 is the same so400m class with the same multilingual text tower; image/text vectors come from `vision_model(...).pooler_output` / `text_model(...).pooler_output` (the MAP-attention head), L2-normalized.
- **MLX vs transformers**: **transformers on torch/MPS** (the ticket's sanctioned fully-local fallback). No usable MLX SigLIP 2 port exists; since SigLIP 2 forces torch regardless, BGE-M3 runs on the same unified torch/MPS path rather than splitting runtimes via mlx-embeddings. `PYTORCH_ENABLE_MPS_FALLBACK=1` lets any unsupported op fall back to CPU. The §8 MLX pin still holds for the inference-heavy caption model (mlx-vlm).
- **Dims**: text 1024 / image 1152 — **match** the §5 DDL placeholders; `schema.py` constants unchanged (and `embeddings.py` now imports them so they can't drift).
- **Sanity (real models, on this machine)**: `embed_text("黑貓")` ranks "a black cat …" #1 (cos 0.581 vs ~0.42 next). `embed_image_query("黑色")` and `embed_image_query("黑貓")` both rank a black image above red/green/blue. zh-Hant→English (text) and zh-Hant→image (SigLIP 2 text tower) both confirmed.

## Description
The embedding stage (PRD §6.2 step 4) and the foundation of zh-Hant→English retrieval (F5, §7.2 路徑甲): a multilingual text embedder (BGE-M3, 1024-d) over the composite document text, and SigLIP 2 for image vectors — chosen specifically for its multilingual text tower (§8), which lets a zh-Hant query embed directly against image vectors (search Route C).

Highest-uncertainty ticket in Phase 1: SigLIP 2 availability in the MLX ecosystem must be spiked before implementation, with a documented local fallback (transformers on MPS — still fully local) if no usable MLX port exists.

## Acceptance Criteria
- [x] Spike result recorded at the top of this ticket file before implementation proceeds: chosen SigLIP 2 checkpoint (so400m-class, multilingual text tower), MLX vs transformers/MPS decision, and final vector dims; §5 DDL dim constants in `schema.py` confirmed or adjusted to match (text 1024 / image 1152 placeholders)
- [x] `embed_text(text) -> float32[1024]` (BGE-M3, L2-normalized); document text composed exactly as `caption + "\n" + tags + "\n" + ocr_text[:N]` with N a documented constant (default 512 chars — PRD leaves truncation unpinned)
- [x] `embed_image(path)` (SigLIP 2 image encoder) and `embed_image_query(text)` (SigLIP 2 text tower) return same-dim L2-normalized vectors
- [x] zh-Hant→English sanity test: in a ~10-item fixture set, `embed_text("黑貓")` ranks the "black cat …" caption above unrelated captions, and `embed_image_query("黑貓")` ranks the black-cat image above unrelated images
- [x] All models lazy-load; embedding tests marked `slow`

## Implementation Notes
- Files: `src/atta/embeddings.py`, `tests/test_embeddings.py` (+ dim-constant touch in `src/atta/schema.py` if the spike changes dims)
- Text side: try `mlx-embeddings` for BGE-M3 first (§8 pins MLX); fallback `sentence-transformers` on MPS — record the choice
- Normalize all vectors so cosine similarity == inner product; sqlite-vec KNN then uses consistent distance
- If the embedding model ever changes, vec tables must be rebuilt — that's just `atta index --force` (disposability §1)
- multilingual-e5-large (also 1024-d) is the §8 alternate; it gets wired as a bench flag in TICKET-020, not here

## Testing
- `uv run pytest tests/test_embeddings.py -m slow`
- Manual REPL: cosine similarities for a few zh-Hant query / English caption pairs; sane (>0.4) for matches, lower for non-matches
