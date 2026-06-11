# [TICKET-009] Embeddings — Text & Image

## Status
`pending`

## Dependencies
- Requires: #006 ✅

## Description
The embedding stage (PRD §6.2 step 4) and the foundation of zh-Hant→English retrieval (F5, §7.2 路徑甲): a multilingual text embedder (BGE-M3, 1024-d) over the composite document text, and SigLIP 2 for image vectors — chosen specifically for its multilingual text tower (§8), which lets a zh-Hant query embed directly against image vectors (search Route C).

Highest-uncertainty ticket in Phase 1: SigLIP 2 availability in the MLX ecosystem must be spiked before implementation, with a documented local fallback (transformers on MPS — still fully local) if no usable MLX port exists.

## Acceptance Criteria
- [ ] Spike result recorded at the top of this ticket file before implementation proceeds: chosen SigLIP 2 checkpoint (so400m-class, multilingual text tower), MLX vs transformers/MPS decision, and final vector dims; §5 DDL dim constants in `schema.py` confirmed or adjusted to match (text 1024 / image 1152 placeholders)
- [ ] `embed_text(text) -> float32[1024]` (BGE-M3, L2-normalized); document text composed exactly as `caption + "\n" + tags + "\n" + ocr_text[:N]` with N a documented constant (default 512 chars — PRD leaves truncation unpinned)
- [ ] `embed_image(path)` (SigLIP 2 image encoder) and `embed_image_query(text)` (SigLIP 2 text tower) return same-dim L2-normalized vectors
- [ ] zh-Hant→English sanity test: in a ~10-item fixture set, `embed_text("黑貓")` ranks the "black cat …" caption above unrelated captions, and `embed_image_query("黑貓")` ranks the black-cat image above unrelated images
- [ ] All models lazy-load; embedding tests marked `slow`

## Implementation Notes
- Files: `src/atta/embeddings.py`, `tests/test_embeddings.py` (+ dim-constant touch in `src/atta/schema.py` if the spike changes dims)
- Text side: try `mlx-embeddings` for BGE-M3 first (§8 pins MLX); fallback `sentence-transformers` on MPS — record the choice
- Normalize all vectors so cosine similarity == inner product; sqlite-vec KNN then uses consistent distance
- If the embedding model ever changes, vec tables must be rebuilt — that's just `atta index --force` (disposability §1)
- multilingual-e5-large (also 1024-d) is the §8 alternate; it gets wired as a bench flag in TICKET-020, not here

## Testing
- `uv run pytest tests/test_embeddings.py -m slow`
- Manual REPL: cosine similarities for a few zh-Hant query / English caption pairs; sane (>0.4) for matches, lower for non-matches
