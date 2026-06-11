"""Regenerate the OCR test fixtures (TICKET-008).

Run: ``uv run python tests/fixtures/generate_ocr_fixtures.py``

Draws clean, high-contrast text screenshots that Apple Vision reliably reads.
The PNGs it produces are committed; this script documents their provenance and
the exact text the tests assert on. macOS-only (uses a system CJK font).
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FIXTURES = Path(__file__).parent
# Arial Unicode ships with macOS, renders both CJK and Latin, and (unlike the
# PingFang .ttc) opens cleanly in PIL's FreeType.
FONT_PATH = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"

# (filename, lines of text) — tests assert substrings of these.
SAMPLES = {
    "ocr_zh_hant.png": ["黑貓日曆 logo", "繁體中文測試"],
    "ocr_en.png": ["Hello World", "Screenshot Test 123"],
}


def _render(path: Path, lines: list[str], size: int = 72) -> None:
    font = ImageFont.truetype(FONT_PATH, size)
    img = Image.new("RGB", (1000, 360), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.multiline_text((50, 50), "\n".join(lines), fill=(0, 0, 0), font=font, spacing=30)
    img.save(path, "PNG")


def main() -> None:
    for name, lines in SAMPLES.items():
        out = FIXTURES / name
        _render(out, lines)
        print(f"wrote {out}")


if __name__ == "__main__":
    main()
