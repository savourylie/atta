# [TICKET-019] Bench Arm — Path 乙 (Query Translation)

## Status
`pending`

## Dependencies
- Requires: #018 ✅

## Description
The translation arm of the §10 comparison plan: a small local LLM (mlx-lm) translates the zh-Hant query to English, which then runs through full English retrieval — including FTS, which is the whole point: 路徑乙 adds a recall route that multilingual embeddings can't (§7.2). The §10 對照組 requires arms 2 (乙 alone) and 3 (甲+乙 in parallel), so they must be runnable in the bench harness — but production `atta search` stays pure 路徑甲 until the benchmark says otherwise (§7.2: "先實作甲，benchmark 後決定要不要加乙").

This is also where mlx-lm enters the codebase; the M2 collection summarizer (#028) reuses the same model + registry role.

## Acceptance Criteria
- [ ] `translate_query(text) -> str` translates zh-Hant → English via a small mlx-lm model pinned in the registry under a new `summarizer` role (shared with #028; temperature 0, bounded tokens, lazy-loaded)
- [ ] `atta bench --arm jia|yi|jia+yi`: 甲 = current multilingual search; 乙 = translated query through all three routes; 甲+乙 = both query forms fused with RRF as extra routes — run files record the arm label
- [ ] Production `atta search` behavior is completely unchanged by this ticket (arm logic lives in bench code only); translated queries appear in per-query bench detail for debugging bad translations
- [ ] Unit test: a mocked translator proves arm plumbing fuses the extra routes correctly; one `slow` test exercises the real model on 3 queries

## Implementation Notes
- Files: `src/atta/translate.py`, arm logic in `src/atta/bench.py`, registry addition in `src/atta/models/registry.py`
- Model: a ~3–4B instruct model 4-bit via mlx-lm (small enough to coexist with embedders; exact pin recorded in the registry with rationale — §6.3 wants the summarizer "與 caption 模型共用或更小")
- Translation prompt: "translate this image-search query to English; output the translation only" — guard against the model answering instead of translating
- If M1 results later justify 乙 in production, that's a new ticket — out of scope here

## Testing
- `uv run pytest tests/test_translate.py` (+ `-m slow`)
- Manual: `atta bench --arm jia+yi --golden docs/bench/golden.example.yaml` and inspect per-query translations
