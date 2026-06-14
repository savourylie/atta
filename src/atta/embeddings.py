"""Embedding stage (PRD §6.2 step 4) — text + image vectors for hybrid search.

Two embedders, both run locally on torch/MPS (the ticket-sanctioned fallback —
see the spike at the top of docs/tickets/009-embeddings-text-and-image.md):

* **Text** — BGE-M3 (multilingual, 1024-d): the foundation of zh-Hant→English
  retrieval (F5, §7.2 路徑甲). Dense vector = the CLS token, L2-normalized.
* **Image** — SigLIP 2 so400m (1152-d): its multilingual text tower lets a
  zh-Hant query embed directly against image vectors (search Route C).

All vectors are L2-normalized so cosine similarity == inner product and
sqlite-vec KNN uses a consistent distance. Models lazy-load on first use. If an
embedding model ever changes, the vec tables just rebuild via ``atta index
--force`` (disposability §1).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import numpy as np
import pillow_heif

from atta.models import registry
from atta.models.manager import MANAGER
from atta.schema import IMAGE_EMBED_DIM as IMAGE_DIM
from atta.schema import TEXT_EMBED_DIM as TEXT_DIM

# Let unsupported MPS ops fall back to CPU instead of erroring.
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
# So embed_image can open HEIC standalone (the pipeline also registers this).
pillow_heif.register_heif_opener()

log = logging.getLogger(__name__)

# Dims are the schema's single source of truth (confirmed by the TICKET-009
# spike: BGE-M3 = 1024, SigLIP 2 so400m = 1152). Re-exported here for callers.
__all__ = [
    "TEXT_DIM",
    "IMAGE_DIM",
    "OCR_TRUNCATE_CHARS",
    "compose_document",
    "embed_text",
    "embed_image",
    "embed_image_query",
]

# OCR truncation for the composite document (PRD leaves this unpinned).
OCR_TRUNCATE_CHARS = 512


def compose_document(caption: str | None, tags, ocr_text: str | None) -> str:
    """The text-side document: ``caption + "\\n" + tags + "\\n" + ocr_text[:N]`` (§6.2)."""
    tag_str = ", ".join(tags) if isinstance(tags, (list, tuple)) else (tags or "")
    ocr = (ocr_text or "")[:OCR_TRUNCATE_CHARS]
    return f"{caption or ''}\n{tag_str}\n{ocr}"


def embed_text(text: str, *, role: str = "query") -> np.ndarray:
    """Embed text with the active text-embedding model → L2-normalized ``float32[1024]``.

    ``role`` is ``"query"`` or ``"document"``: it only matters for instruction
    models like multilingual-e5 (the §10 alt-embedding ablation), which need a
    ``query:`` / ``passage:`` prefix and mean pooling. For BGE-M3 (the default)
    both roles behave identically — CLS token, no prefix — so existing vectors and
    queries are unaffected.
    """
    import torch

    repo = registry.effective_repo_id("text_embed")
    with MANAGER.lock:  # serialize GPU work + share the loaded model (§6.4)
        tokenizer, model = MANAGER.get("text_embed", _load_text)
        inputs = _to_device(
            tokenizer(
                _apply_text_prefix(repo, text, role),
                return_tensors="pt",
                truncation=True,
                max_length=512,
                padding=True,
            )
        )
        with torch.no_grad():
            output = model(**inputs)
        return _l2(_pool_text(repo, output, inputs))


def embed_image(path: Path | str) -> np.ndarray:
    """Embed an image with the SigLIP 2 image encoder → L2-normalized ``float32[1152]``."""
    import torch
    from PIL import Image

    image = Image.open(path).convert("RGB")
    with MANAGER.lock:
        processor, model = MANAGER.get("image_embed", _load_image)
        inputs = _to_device(processor(images=image, return_tensors="pt"))
        with torch.no_grad():
            # pooler_output is the MAP-attention-pooled image embedding (1152-d);
            # get_image_features returns the full output object in transformers 5.x.
            pooled = model.vision_model(**inputs).pooler_output
    return _l2(pooled[0].float().cpu().numpy())


def embed_image_query(text: str) -> np.ndarray:
    """Embed a query with the SigLIP 2 text tower → L2-normalized ``float32[1152]``.

    Same vector space as :func:`embed_image`, so a (zh-Hant) query can retrieve
    images directly (search Route C).
    """
    import torch

    with MANAGER.lock:
        processor, model = MANAGER.get("image_embed", _load_image)
        inputs = _to_device(
            processor(text=[text], return_tensors="pt", padding="max_length", max_length=64)
        )
        with torch.no_grad():
            pooled = model.text_model(**inputs).pooler_output
    return _l2(pooled[0].float().cpu().numpy())


# --- internals -------------------------------------------------------------

# e5 models (intfloat/multilingual-e5-*) require instruction prefixes and mean
# pooling; the §10 alt-embedding ablation swaps to one via ATTA_MODEL_TEXT_EMBED.
# Other models (BGE-M3 default) use no prefix and CLS pooling.
_E5_PREFIX = {"query": "query: ", "document": "passage: "}


def _is_e5(repo_id: str) -> bool:
    return "e5" in repo_id.lower()


def _apply_text_prefix(repo_id: str, text: str, role: str) -> str:
    if not _is_e5(repo_id):
        return text
    return _E5_PREFIX.get(role, _E5_PREFIX["query"]) + text


def _pool_text(repo_id: str, output, inputs) -> np.ndarray:
    """Pool token embeddings to one vector: mean (e5) or CLS token (BGE-M3)."""
    import torch

    last_hidden = output.last_hidden_state
    if _is_e5(repo_id):  # e5: attention-masked mean pooling
        mask = inputs["attention_mask"].unsqueeze(-1).type_as(last_hidden)
        summed = (last_hidden * mask).sum(dim=1)
        counts = mask.sum(dim=1).clamp(min=1e-9)
        pooled = summed / counts
    else:  # BGE-M3 dense vector = CLS token
        pooled = last_hidden[:, 0]
    with torch.no_grad():
        return pooled[0].float().cpu().numpy()


def _device() -> str:
    override = os.environ.get("ATTA_EMBED_DEVICE")
    if override:
        return override
    import torch

    return "mps" if torch.backends.mps.is_available() else "cpu"


def _to_device(inputs):
    device = _device()
    return {k: (v.to(device) if hasattr(v, "to") else v) for k, v in inputs.items()}


def _l2(vec: np.ndarray) -> np.ndarray:
    vec = vec.astype(np.float32)
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm > 0 else vec


def _load_text() -> tuple:
    """Load the text embedder (caching is the manager's job, not ours)."""
    from transformers import AutoModel, AutoTokenizer

    repo = registry.effective_repo_id("text_embed")
    tokenizer = AutoTokenizer.from_pretrained(repo)
    model = AutoModel.from_pretrained(repo).to(_device()).eval()
    return (tokenizer, model)


def _load_image() -> tuple:
    """Load the image embedder (caching is the manager's job, not ours)."""
    from transformers import AutoModel, AutoProcessor

    repo = registry.effective_repo_id("image_embed")
    processor = AutoProcessor.from_pretrained(repo)
    model = AutoModel.from_pretrained(repo).to(_device()).eval()
    return (processor, model)
