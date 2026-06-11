"""OCR stage (PRD §6.2 step 3) — Apple Vision ``VNRecognizeTextRequest`` via pyobjc.

Recognizes zh-Hant + English and keeps the original language verbatim (§5
``ocr_text`` comment — no translation, no normalization). Screenshots are a
large share of a real library and their retrieval hits come mostly from this
text, so this free, fully-offline system framework punches above its weight.
ImageIO decodes HEIC/TIFF natively, so there is no Pillow round-trip.

Any Vision/IO failure returns ``""`` with a logged warning — OCR never raises
into the pipeline (§4 降級).
"""

from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger(__name__)

# zh-Hant first so Traditional Chinese is preferred over Simplified on ties.
RECOGNITION_LANGUAGES = ["zh-Hant", "en"]


def ocr(path: Path | str) -> str:
    """Return recognized text (newline-joined observations), or ``""`` on failure.

    Never raises: any Vision, pyobjc, or IO error is logged and yields ``""`` so
    the pipeline can continue (§4 降級). A photo with no text yields ``""``.
    """
    try:
        return _recognize(Path(path))
    except Exception as exc:  # degrade, never raise into the pipeline (§4 降級)
        log.warning("OCR failed for %s: %s", path, exc)
        return ""


def _recognize(path: Path) -> str:
    import Quartz
    import Vision
    from Foundation import NSURL

    url = NSURL.fileURLWithPath_(str(path))
    source = Quartz.CGImageSourceCreateWithURL(url, None)
    if source is None:
        log.warning("OCR: cannot open image %s", path)
        return ""
    cg_image = Quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
    if cg_image is None:
        log.warning("OCR: cannot decode image %s", path)
        return ""

    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLanguages_(RECOGNITION_LANGUAGES)
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(True)

    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg_image, None)
    success, error = handler.performRequests_error_([request], None)
    if not success:
        log.warning("OCR: Vision request failed for %s: %s", path, error)
        return ""

    lines: list[str] = []
    for observation in request.results() or []:
        candidates = observation.topCandidates_(1)
        if candidates and len(candidates) > 0:
            lines.append(str(candidates[0].string()))
    return "\n".join(lines)
