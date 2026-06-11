# [TICKET-012] TEST: Checkpoint 1 — Pipeline Gate

## Status
`pending`

## Dependencies
- Requires: #011 ✅

## Description
Tickets 007–011 delivered the full per-image enrichment pipeline (caption → OCR → embeddings → transactional write) and the manual `atta index` command. This checkpoint runs it end-to-end on a small real folder and inspects what actually landed in the DB.

This is a gate because search (013–015) is built directly on this data: if captions are generic, OCR is empty, or vec rows are missing, retrieval quality is unfixable downstream — garbage in, garbage out. Model weights must be downloaded before starting (run `atta models download` overnight if needed).

## Acceptance Criteria
- [ ] A 20–50 image real folder containing ≥1 HEIC, ≥1 screenshot with zh-Hant text, ≥1 image <64 px, and 1 deliberately corrupt file indexes to completion with no crash
- [ ] sqlite3 spot-check of 5 random assets: captions are sensible English with concrete nouns, 5–10 tags, dimensions/hash/timestamps populated
- [ ] The screenshot's `ocr_text` contains expected zh-Hant substrings; FTS row counts and both vec-table row counts equal the number of captioned/embedded `done` assets
- [ ] The corrupt file ends `status='error'` with a readable `error_msg` while every other file ends `done`; the <64 px image is `done` with NULL caption
- [ ] Immediate re-run enqueues 0 jobs (idempotent); `atta index --force` reprocesses everything

## Implementation Notes
- This is a manual test execution ticket — no code changes unless bugs are found during testing.
- Common failure modes: HF cache misses (weights not downloaded), MLX out-of-memory with other heavy apps open, VLM emitting non-JSON (check the 007 fallback actually engages), FTS rowid mismatch vs assets.id.
- Useful inspection one-liners: `sqlite3 <db> "SELECT id,caption,tags,status FROM assets ORDER BY RANDOM() LIMIT 5;"`, `"SELECT COUNT(*) FROM asset_text_vec;"`, `"SELECT error_msg FROM assets WHERE status='error';"`
- Expect ~1–3 s/image on M-series; a 50-image folder ≈ 2–3 minutes.

## Testing
- Execute the criteria in order against a real folder; record pass/fail by checking the boxes, note observed sec/image, and file fix tickets (or fix-forward) for any failure before marking done.
