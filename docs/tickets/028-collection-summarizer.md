# [TICKET-028] Collection Summarizer

## Status
`done`

## Dependencies
- Requires: #025

## Description
The other half of the M2 magic moment (PRD §2 M2, F3): folders acquire AI-generated meaning with zero user input. After the queue drains, folders that crossed the §6.3 thresholds get their captions+tags fed to the local LLM (mlx-lm, the #019 `summarizer` role) producing a title, a 2–3 sentence summary, and 5–10 tags — written to `collections`, `collections_fts`, and `collection_vec`. This is what makes a 400-image dump searchable as "JRPG character reference pack" — collection-level meaning is co-equal with image-level by principle (§1 #3).

Runs parallel to #026/#027 (depends only on Checkpoint 4).

## Acceptance Criteria
- [x] Trigger per §6.3: a folder qualifies when (new `done` assets ≥ 10 OR ≥ 20% of its assets are new since last summary) AND last summarize > 10 min ago; evaluated after queue drain, debounced — unit-tested with a fake clock
- [x] Input: up to 200 of the folder's captions+tags (random sample beyond 200) + the folder name; output parsed as `{title, summary (2–3 sentences), tags (5–10)}` with the #007-style retry-then-degrade JSON handling
- [x] Results written to `collections` + `collections_fts` + `collection_vec` (text embedding of title+summary) in one transaction; `summarized_at` set; re-summarize updates in place
- [x] Backfill: folders indexed before this ticket (never summarized) qualify on next daemon start — existing M0/M1 index data gains summaries without re-indexing
- [x] End-to-end check: after summarizing a real reference-pack folder, a zh-Hant folder-level query (e.g. 「JRPG 角色 設定 參考」) returns that collection in top-3 collections via `atta search` — verified live

## Implementation Notes
- Files: `src/atta/summarizer.py`, daemon-loop hook in `src/atta/daemon.py`, `tests/test_summarizer.py`
- Track "new since last summary" via a `summarized_asset_count` (or last-summary asset snapshot) on `collections` — small schema addition, keep in `schema.py`
- Prompt: feed folder name + caption lines; demand JSON; summaries in English (consistent with captions; zh-Hant folder queries hit via the multilingual vector route, same as F5)
- Model access goes through the #026 manager when present (it lands in parallel — integrate via the registry's runtime hook either way)
- Folder-level golden queries (#018) can now hit collections directly — note for any M2 re-bench

## Testing
- `uv run pytest tests/test_summarizer.py` (trigger logic + parsing mocked-fast; one `slow` real-model test)
- Manual: point the daemon at a real 100+ image folder, wait for drain + trigger, `atta show`-style sqlite inspection of the collection row, then the zh-Hant folder query
