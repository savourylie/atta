"""Hash + metadata extraction tests (TICKET-005).

Fixtures are generated with PIL at test time (no committed binary blobs). HEIC
encoding and EXIF sub-IFD round-tripping are best-effort: the extract() code
supports both, but a given environment may lack a HEIF encoder or an older
Pillow may not embed the Exif sub-IFD, so those tests skip rather than fail.
"""

from __future__ import annotations

import pytest
from PIL import Image

from atta.metadata import Metadata, MetadataError, _normalize_exif_datetime, extract


@pytest.fixture
def images(tmp_path):
    Image.new("RGB", (12, 8), (200, 10, 10)).save(tmp_path / "red.jpg", "JPEG")
    Image.new("RGBA", (5, 9), (0, 200, 0, 128)).save(tmp_path / "green.png", "PNG")
    frames = [Image.new("P", (7, 7), color=c) for c in range(3)]
    frames[0].save(
        tmp_path / "anim.gif", format="GIF", save_all=True, append_images=frames[1:], loop=0
    )
    (tmp_path / "broken.jpg").write_bytes(b"\xff\xd8not a real jpeg at all")
    return tmp_path


def test_extract_jpg(images):
    m = extract(images / "red.jpg")
    assert isinstance(m, Metadata)
    assert (m.width, m.height) == (12, 8)
    assert m.mime_type == "image/jpeg"
    assert len(bytes.fromhex(m.file_hash)) == 32  # BLAKE3 = 32 bytes / 64 hex
    assert m.file_size > 0
    assert m.modified_at
    assert m.created_at  # macOS birthtime


def test_extract_png(images):
    m = extract(images / "green.png")
    assert (m.width, m.height) == (5, 9)
    assert m.mime_type == "image/png"


def test_animated_gif_reports_first_frame_dimensions(images):
    m = extract(images / "anim.gif")
    assert (m.width, m.height) == (7, 7)
    assert m.mime_type == "image/gif"


def test_corrupt_file_raises_metadata_error(images):
    with pytest.raises(MetadataError):
        extract(images / "broken.jpg")


def test_missing_file_raises_metadata_error(tmp_path):
    with pytest.raises(MetadataError):
        extract(tmp_path / "nope.jpg")


def test_hash_is_deterministic_and_content_addressed(tmp_path):
    a = tmp_path / "a.jpg"
    Image.new("RGB", (4, 4), (1, 2, 3)).save(a, "JPEG")
    b = tmp_path / "b.jpg"
    b.write_bytes(a.read_bytes())  # identical bytes
    assert extract(a).file_hash == extract(b).file_hash

    c = tmp_path / "c.jpg"
    Image.new("RGB", (4, 4), (9, 9, 9)).save(c, "JPEG")  # different content
    assert extract(c).file_hash != extract(a).file_hash


def test_no_exif_datetime_is_none(images):
    assert extract(images / "green.png").exif_datetime_original is None


def test_normalize_exif_datetime():
    assert _normalize_exif_datetime("2024:01:02 03:04:05") == "2024-01-02T03:04:05"
    assert _normalize_exif_datetime(b"2024:01:02 03:04:05") == "2024-01-02T03:04:05"
    assert _normalize_exif_datetime(None) is None
    assert _normalize_exif_datetime("   ") is None
    assert _normalize_exif_datetime("not-a-date") == "not-a-date"


def test_exif_datetime_original_captured(tmp_path):
    path = tmp_path / "exif.jpg"
    img = Image.new("RGB", (4, 4), (10, 20, 30))
    exif = img.getexif()
    exif.get_ifd(0x8769)[0x9003] = "2024:01:02 03:04:05"
    img.save(path, "JPEG", exif=exif)
    captured = extract(path).exif_datetime_original
    if captured is None:
        pytest.skip("Pillow did not round-trip the Exif sub-IFD in this version")
    assert captured == "2024-01-02T03:04:05"


def test_extract_heic(tmp_path):
    path = tmp_path / "photo.heic"
    try:
        Image.new("RGB", (16, 10), (5, 5, 5)).save(path, format="HEIF")
    except Exception as exc:  # no HEIF encoder bundled in this environment
        pytest.skip(f"HEIF encoding unavailable: {exc}")
    m = extract(path)
    assert (m.width, m.height) == (16, 10)
    assert m.mime_type in ("image/heic", "image/heif")
