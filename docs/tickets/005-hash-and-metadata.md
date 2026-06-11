# [TICKET-005] Hash & Metadata Extraction

## Status
`pending`

## Dependencies
- Requires: #004 ✅

## Description
Step 1 of the per-image pipeline (PRD §6.2): BLAKE3 content hash plus cheap metadata. The hash is the system's idempotency key (§4 冪等 — "以 file_hash 判斷是否處理過") and later the move-detection key (§6.1: same hash at a new path = move, not reprocess), so correctness here protects every later stage from rework.

## Acceptance Criteria
- [ ] `extract(path)` returns: BLAKE3 hex digest of file bytes, width/height, mime type, file size, `created_at` = filesystem birthtime (ISO 8601, per §5 DDL comment), `modified_at` = mtime (ISO 8601)
- [ ] HEIC dimensions are correct (via pillow-heif); animated GIF/WebP report first-frame dimensions
- [ ] EXIF `DateTimeOriginal` is captured when present as supplementary data (birthtime stays canonical — §5 vs §6.2 wording resolved in favor of the DDL)
- [ ] Unreadable/corrupt files raise a single typed exception (`MetadataError`) the pipeline can catch — never an uncaught PIL/OS error; unit tests cover jpg, png, heic, and a corrupt fixture

## Implementation Notes
- Files: `src/atta/metadata.py`, `tests/test_metadata.py` (+ tiny binary fixtures under `tests/fixtures/`)
- Deps: `blake3`, `Pillow`, `pillow-heif` (registered opener); read dimensions via `Image.open` lazy header parse — do not decode full pixels
- Birthtime: `os.stat(path).st_birthtime` (macOS-only is fine — this product is macOS-only)
- Mime: map from PIL format (fallback `mimetypes.guess_type`)
- Content hash only — explicitly NO perceptual hash; similarity/dedupe is out of scope (§3.2)

## Testing
- `uv run pytest tests/test_metadata.py`
- Manual spot-check one real HEIC from Photos export
