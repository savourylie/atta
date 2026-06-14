"""Step 1 of the per-image pipeline (PRD §6.2): content hash + cheap metadata.

The BLAKE3 hash is the idempotency key (§4 冪等 — "以 file_hash 判斷是否處理過")
and the move-detection key (§6.1: the same hash at a new path is a move, not a
reprocess), so it is computed over the raw file bytes. Image dimensions come
from a lazy header read — no full pixel decode. Any unreadable or corrupt input
raises :class:`MetadataError` so the pipeline can record the failure and carry
on (§4 降級) rather than crash.

Explicitly content hash only — NO perceptual hash; similarity/dedupe is out of
scope (§3.2).
"""

from __future__ import annotations

import mimetypes
import warnings
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pillow_heif
from blake3 import blake3
from PIL import Image, UnidentifiedImageError

from atta.errors import AttaError

# Register the HEIF/HEIC opener so Image.open handles .heic (PRD §6.1 whitelist).
pillow_heif.register_heif_opener()

__all__ = ["Metadata", "MetadataError", "extract", "hash_file"]

_HASH_CHUNK = 1 << 20  # 1 MiB

# Fallback mime by extension for formats PIL's format->MIME map may not cover
# (notably HEIC). Covers the entire §6.1 whitelist.
_EXT_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".tiff": "image/tiff",
    ".bmp": "image/bmp",
}

# EXIF tag ids: the Exif sub-IFD pointer and DateTimeOriginal within it.
_EXIF_IFD = 0x8769
_DATETIME_ORIGINAL = 0x9003


class MetadataError(AttaError):
    """A file could not be hashed or its metadata read (corrupt/unreadable)."""


@dataclass(frozen=True)
class Metadata:
    """Per-image facts written to the ``assets`` row (PRD §5)."""

    file_hash: str  # BLAKE3 hex digest of the file bytes
    width: int | None
    height: int | None
    mime_type: str
    file_size: int
    created_at: str | None  # filesystem birthtime, ISO 8601 (UTC)
    modified_at: str  # filesystem mtime, ISO 8601 (UTC)
    exif_datetime_original: str | None  # supplementary; birthtime stays canonical


def extract(path: Path | str) -> Metadata:
    """Hash ``path`` and read its metadata.

    Raises :class:`MetadataError` for anything the pipeline should skip — a
    missing/unreadable file or one PIL cannot decode.
    """
    p = Path(path)
    try:
        st = p.stat()
    except OSError as exc:
        raise MetadataError(f"cannot stat {p}: {exc}") from exc

    file_hash = _hash_file(p)
    width, height, pil_format, exif_dt = _read_header(p)
    return Metadata(
        file_hash=file_hash,
        width=width,
        height=height,
        mime_type=_mime_for(p, pil_format),
        file_size=st.st_size,
        created_at=_birthtime_iso(st),
        modified_at=_ts_iso(st.st_mtime),
        exif_datetime_original=exif_dt,
    )


def hash_file(path: Path | str) -> str:
    """BLAKE3 hex digest of a file's bytes — the §6.1 move-detection key.

    Cheaper than :func:`extract` (no header/EXIF read), so the incremental
    scan-diff (TICKET-022) can hash candidate-new files to spot moves. Raises
    :class:`MetadataError` if the file can't be read.
    """
    return _hash_file(Path(path))


def _hash_file(path: Path) -> str:
    hasher = blake3()
    try:
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(_HASH_CHUNK), b""):
                hasher.update(chunk)
    except OSError as exc:
        raise MetadataError(f"cannot read {path}: {exc}") from exc
    return hasher.hexdigest()


def _read_header(path: Path) -> tuple[int | None, int | None, str | None, str | None]:
    try:
        # PIL emits a UserWarning for corrupt-but-recoverable EXIF blocks; the image
        # still reads fine, so silence the noise rather than spam it per file.
        with warnings.catch_warnings(), Image.open(path) as img:
            warnings.simplefilter("ignore")
            width, height = img.size  # lazy header read; first frame for animations
            pil_format = img.format
            exif_dt = _exif_datetime_original(img)
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise MetadataError(f"cannot read image {path}: {exc}") from exc
    return width, height, pil_format, exif_dt


def _exif_datetime_original(img: Image.Image) -> str | None:
    try:
        exif = img.getexif()
        if not exif:
            return None
        sub_ifd = exif.get_ifd(_EXIF_IFD)
        return _normalize_exif_datetime(sub_ifd.get(_DATETIME_ORIGINAL))
    except Exception:
        # EXIF is best-effort supplementary data — never fail extract over it.
        return None


def _normalize_exif_datetime(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode("ascii", "ignore")
    text = str(value).replace("\x00", "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y:%m:%d %H:%M:%S").isoformat()
    except ValueError:
        return text  # keep whatever the camera wrote


def _mime_for(path: Path, pil_format: str | None) -> str:
    if pil_format and pil_format in Image.MIME:
        return Image.MIME[pil_format]  # content-based, most accurate
    ext = path.suffix.lower()
    if ext in _EXT_MIME:
        return _EXT_MIME[ext]  # covers HEIC when PIL's map doesn't
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def _birthtime_iso(st: object) -> str | None:
    birthtime = getattr(st, "st_birthtime", None)
    return _ts_iso(birthtime) if birthtime is not None else None


def _ts_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).isoformat()
