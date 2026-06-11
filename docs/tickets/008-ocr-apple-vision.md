# [TICKET-008] OCR via Apple Vision

## Status
`pending`

## Dependencies
- Requires: #006 ✅

## Description
The OCR stage (PRD §6.2 step 3): Apple Vision's `VNRecognizeTextRequest` through pyobjc, recognizing zh-Hant + English, keeping the original language (§5 `ocr_text` comment). Screenshots are a huge share of a real image library and their retrieval hits come mostly from OCR text (§6.2), so this cheap, fully-offline system framework punches far above its weight.

## Acceptance Criteria
- [ ] `ocr(path)` returns the recognized text (newline-joined observations) using `VNRecognizeTextRequest` with `recognitionLanguages = ["zh-Hant", "en"]`, accurate recognition level, and language correction enabled
- [ ] A zh-Hant screenshot fixture yields its expected substrings; an English screenshot fixture likewise (fixtures checked into `tests/fixtures/`)
- [ ] Any Vision/IO failure returns an empty string with a logged warning — never raises into the pipeline
- [ ] Works fully offline with no model download (system framework); a photo with no text returns an empty string, not noise

## Implementation Notes
- Files: `src/atta/ocr.py`, `tests/test_ocr.py` + two screenshot fixtures
- Deps: `pyobjc-framework-Vision`, `pyobjc-framework-Quartz` (load image via `CGImageSourceCreateWithURL` / `CIImage`)
- Keep original language as-is — no translation, no normalization (§5); zh-Hant text under FTS5 `unicode61` tokenizes per-character with limited hit-rate, which is accepted: the vector route carries zh-Hant semantics, and `trigram` is only reconsidered if the M1 benchmark demands it (§5 註記)
- HEIC/TIFF are supported natively by ImageIO; no Pillow round-trip needed

## Testing
- `uv run pytest tests/test_ocr.py`
- Manual: run over a real zh-Hant UI screenshot and confirm the text content lands
