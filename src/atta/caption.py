"""VLM captioner — PRD §6.2 step 2: one English caption + 5-10 tags per image.

Uses the registry's ``caption`` model (Qwen2.5-VL-7B-Instruct 4-bit) via mlx-vlm.
Captions are the backbone of text-side retrieval; their value is judged by
retrieval contribution, not benchmark scores (§8).

The model is **lazy-loaded** on the first :func:`caption` call — importing this
module loads nothing. The caption model id is read through the registry, so the
``ATTA_MODEL_CAPTION`` override enables §10 caption-model comparisons (e.g.
Qwen3-VL) without touching this code.

``CAPTION_PROMPT`` is fixed: changing it changes every caption, so it requires
``atta index --force`` to re-caption the library.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from atta.models import registry

log = logging.getLogger(__name__)

MIN_DIMENSION = 64  # px; images smaller than this on either side are skipped (§6.2)
# Headroom so the JSON object closes before the cap on text-heavy images (memes,
# screenshots). Normal images stop at EOS well under this, so it costs nothing there.
_MAX_TOKENS = 384
_TEMPERATURE = 0.0

# Fixed prompt. CHANGING THIS REQUIRES `atta index --force` to re-caption.
CAPTION_PROMPT = (
    "Describe this image for a search index. Respond with ONLY a JSON object and "
    "no other text, in exactly this form:\n"
    '{"caption": "<one sentence naming the concrete, searchable objects, text, '
    'people, and visual style>", "tags": ["tag1", "tag2", "..."]}\n'
    "Give 5 to 10 short lowercase tags (objects, style, colours, setting). Name "
    "specific nouns (e.g. \"black cat\", \"wall calendar\", \"logo\") rather than "
    "vague descriptions, and do not invent text that is not visible."
)


@dataclass(frozen=True)
class Caption:
    """A successful caption result written to the ``assets`` row (caption + tags)."""

    caption: str
    tags: list[str]
    degraded: bool = False  # True if JSON parsing failed and we fell back to raw text


@dataclass(frozen=True)
class Skipped:
    """Typed marker: the image was not captioned (e.g. too small). Not an error."""

    reason: str


CaptionResult = Caption | Skipped

# Cache of (model, processor, config) keyed by resolved repo id (lazy-loaded).
_loaded: dict[str, tuple] = {}


def caption(path: Path | str) -> CaptionResult:
    """Caption one image. Returns :class:`Caption`, or :class:`Skipped` if too small.

    Never raises on malformed model output: it retries once, then degrades to a
    plain-text caption with empty tags (§6.2).
    """
    p = Path(path)
    width, height = _image_size(p)
    if width < MIN_DIMENSION or height < MIN_DIMENSION:
        return Skipped(reason=f"image too small ({width}x{height} < {MIN_DIMENSION}px)")

    repo_id = registry.effective_repo_id("caption")

    raw_first = _generate(repo_id, p)
    parsed = _parse_caption(raw_first)
    if parsed is not None:
        return parsed

    raw_retry = _generate(repo_id, p)  # one retry (§6.2)
    parsed = _parse_caption(raw_retry)
    if parsed is not None:
        return parsed

    log.warning("caption JSON parse failed for %s after retry; degrading to plain text", p)
    text = _clean_text(raw_retry) or _clean_text(raw_first)
    return Caption(caption=text, tags=[], degraded=True)


def _image_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as img:  # lazy header read; first frame for animations
        return img.size


def _load(repo_id: str) -> tuple:
    cached = _loaded.get(repo_id)
    if cached is None:
        from mlx_vlm import load
        from mlx_vlm.utils import load_config

        model, processor = load(repo_id)
        config = load_config(repo_id)
        cached = (model, processor, config)
        _loaded[repo_id] = cached
    return cached


def _generate(repo_id: str, path: Path) -> str:
    """Run the VLM once and return its raw text output."""
    model, processor, config = _load(repo_id)
    from mlx_vlm import generate
    from mlx_vlm.prompt_utils import apply_chat_template

    formatted = apply_chat_template(processor, config, CAPTION_PROMPT, num_images=1)
    result = generate(
        model,
        processor,
        formatted,
        image=[str(path)],  # str path; PIL reads the first frame of animations
        max_tokens=_MAX_TOKENS,
        temperature=_TEMPERATURE,
        verbose=False,
    )
    return getattr(result, "text", str(result))


def _parse_caption(raw: str) -> Caption | None:
    obj = _extract_json(raw)
    if obj is not None:
        caption_text = obj.get("caption")
        if isinstance(caption_text, str) and caption_text.strip():
            raw_tags = obj.get("tags", [])
            if not isinstance(raw_tags, list):
                raw_tags = []
            # Honor the documented 5-10 upper bound (§6.2); the model occasionally over-emits.
            tags = [str(t).strip() for t in raw_tags if str(t).strip()][:10]
            return Caption(caption=caption_text.strip(), tags=tags)
    # Salvage a caption from malformed/truncated JSON (common on text-heavy images
    # like memes that overflow max_tokens mid-object) so we never store raw JSON.
    return _salvage_caption(raw)


# Salvage regexes for truncated/invalid caption JSON.
_CAPTION_CLOSED = re.compile(r'"caption"\s*:\s*"((?:[^"\\]|\\.)*)"', re.DOTALL)
_CAPTION_OPEN = re.compile(r'"caption"\s*:\s*"(.*)$', re.DOTALL)
_TAGS_BLOCK = re.compile(r'"tags"\s*:\s*\[(.*?)(?:\]|$)', re.DOTALL)
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')


def _salvage_caption(raw: str) -> Caption | None:
    """Recover a clean caption (+ any parseable tags) from truncated/invalid JSON.

    Returns a degraded :class:`Caption` with plain-text content, or ``None`` if
    no caption field is present (the caller then degrades to cleaned raw text).
    """
    if not raw:
        return None
    closed = _CAPTION_CLOSED.search(raw)
    if closed is not None:
        caption = _unescape(closed.group(1))  # caption value closed; tags likely truncated
    else:
        opened = _CAPTION_OPEN.search(raw)  # caption value itself was cut off
        if opened is None:
            return None
        caption = _unescape(opened.group(1))
    if not caption:
        return None
    tags: list[str] = []
    block = _TAGS_BLOCK.search(raw)
    if block is not None:
        tags = [t for t in (_unescape(q) for q in _QUOTED.findall(block.group(1))) if t][:10]
    return Caption(caption=caption, tags=tags, degraded=True)


def _unescape(text: str) -> str:
    return (
        text.replace('\\"', '"')
        .replace("\\n", " ")
        .replace("\\t", " ")
        .replace("\\/", "/")
        .strip()
    )


def _extract_json(raw: str) -> dict | None:
    """Parse the first JSON object out of ``raw``, tolerating code fences / prose."""
    if not raw:
        return None
    candidates = [raw]
    match = re.search(r"\{.*\}", raw, re.DOTALL)  # first {...} block
    if match:
        candidates.append(match.group(0))
    for candidate in candidates:
        try:
            obj = json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            return obj
    return None


def _clean_text(raw: str) -> str:
    if not raw:
        return ""
    text = re.sub(r"```[a-zA-Z]*", "", raw).replace("```", "")
    return text.strip()
