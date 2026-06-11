"""Apple Vision OCR tests (TICKET-008).

These exercise the real system framework against committed screenshot fixtures
(regenerate with tests/fixtures/generate_ocr_fixtures.py). macOS-only.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from atta.ocr import ocr

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision is macOS-only")

FIXTURES = Path(__file__).parent / "fixtures"


def test_ocr_english_screenshot():
    text = ocr(FIXTURES / "ocr_en.png")
    assert "Hello World" in text
    assert "Screenshot" in text


def test_ocr_zh_hant_screenshot():
    text = ocr(FIXTURES / "ocr_zh_hant.png")
    # Traditional Chinese kept verbatim (§5) — no translation/normalization.
    assert "黑貓" in text
    assert "日曆" in text
    assert "繁體中文" in text


def test_no_text_image_returns_empty(tmp_path):
    from PIL import Image

    blank = tmp_path / "blank.png"
    Image.new("RGB", (200, 200), (130, 130, 130)).save(blank)
    assert ocr(blank) == ""


def test_missing_file_returns_empty_not_raise(tmp_path):
    assert ocr(tmp_path / "does-not-exist.png") == ""


def test_corrupt_file_returns_empty_not_raise(tmp_path):
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"\x89PNG\r\n\x1a\n not a real png")
    assert ocr(broken) == ""
