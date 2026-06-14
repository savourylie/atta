"""Embedding tests (TICKET-009).

Fast tests cover the pure document composition. The `slow` tests load the real
BGE-M3 + SigLIP 2 models and are skipped automatically when the weights aren't
downloaded.
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from atta import embeddings
from atta.embeddings import (
    IMAGE_DIM,
    OCR_TRUNCATE_CHARS,
    TEXT_DIM,
    compose_document,
)
from atta.models import registry

# --- pure document composition (no model) ----------------------------------


def test_compose_document_shape():
    doc = compose_document("a black cat", ["cat", "calendar"], "JANUARY 2024")
    assert doc == "a black cat\ncat, calendar\nJANUARY 2024"


def test_compose_document_truncates_ocr():
    long_ocr = "x" * (OCR_TRUNCATE_CHARS + 500)
    doc = compose_document("cap", ["t"], long_ocr)
    # caption + newline + tags + newline + exactly OCR_TRUNCATE_CHARS of OCR
    assert doc.count("x") == OCR_TRUNCATE_CHARS


def test_compose_document_handles_none_and_empty():
    assert compose_document(None, [], None) == "\n\n"
    assert compose_document("cap", None, "") == "cap\n\n"
    assert compose_document("cap", "raw-tag-string", "ocr") == "cap\nraw-tag-string\nocr"


# --- e5 alt-embedding prefix + pooling (TICKET-020; pure) ------------------


def test_e5_detection_and_prefix():
    assert embeddings._is_e5("intfloat/multilingual-e5-large")
    assert not embeddings._is_e5("BAAI/bge-m3")
    # e5 gets role-specific prefixes; non-e5 models are left untouched.
    assert (
        embeddings._apply_text_prefix("intfloat/multilingual-e5-large", "貓", "query")
        == "query: 貓"
    )
    assert (
        embeddings._apply_text_prefix("intfloat/multilingual-e5-large", "貓", "document")
        == "passage: 貓"
    )
    assert embeddings._apply_text_prefix("BAAI/bge-m3", "貓", "document") == "貓"


def test_pool_text_mean_for_e5_cls_for_bge():
    import types

    import torch

    # two tokens; CLS (row 0) vs mean of both rows differ, so pooling choice shows.
    last_hidden = torch.tensor([[[1.0, 0.0], [3.0, 4.0]]])  # (batch=1, seq=2, dim=2)
    output = types.SimpleNamespace(last_hidden_state=last_hidden)
    inputs = {"attention_mask": torch.tensor([[1, 1]])}

    bge = embeddings._pool_text("BAAI/bge-m3", output, inputs)
    assert bge.tolist() == [1.0, 0.0]  # CLS token

    e5 = embeddings._pool_text("intfloat/multilingual-e5-large", output, inputs)
    assert e5.tolist() == [2.0, 2.0]  # mean of the two tokens


# --- real models (slow; auto-skip without weights) -------------------------

_TEXT_PRESENT = registry.is_downloaded(registry.effective_repo_id("text_embed"))
_IMAGE_PRESENT = registry.is_downloaded(registry.effective_repo_id("image_embed"))

needs_text = pytest.mark.skipif(not _TEXT_PRESENT, reason="BGE-M3 weights not downloaded")
needs_image = pytest.mark.skipif(not _IMAGE_PRESENT, reason="SigLIP 2 weights not downloaded")

CAPTIONS = [
    "a black cat sitting on a wall calendar",
    "a red sports car parked on a street",
    "a plate of sushi with chopsticks",
    "a snow-capped mountain landscape at sunset",
    "a cup of coffee on a wooden table",
    "a golden retriever puppy playing in grass",
    "an old library full of bookshelves",
    "a sailboat on a calm blue ocean",
]


def _is_unit(vec: np.ndarray) -> bool:
    return abs(float(np.linalg.norm(vec)) - 1.0) < 1e-3


@pytest.mark.slow
@needs_text
def test_embed_text_dim_and_norm():
    vec = embeddings.embed_text("a test document")
    assert vec.shape == (TEXT_DIM,)
    assert vec.dtype == np.float32
    assert _is_unit(vec)


@pytest.mark.slow
@needs_text
def test_zh_hant_query_ranks_matching_english_caption():
    query = embeddings.embed_text("黑貓")
    sims = [(float(np.dot(query, embeddings.embed_text(c))), c) for c in CAPTIONS]
    top = max(sims)[1]
    assert "black cat" in top, f"top was {top!r}"


@pytest.mark.slow
@needs_image
def test_embed_image_dim_and_norm(tmp_path):
    img = tmp_path / "img.png"
    Image.new("RGB", (384, 384), (10, 10, 10)).save(img)
    vec = embeddings.embed_image(img)
    assert vec.shape == (IMAGE_DIM,)
    assert vec.dtype == np.float32
    assert _is_unit(vec)


@pytest.mark.slow
@needs_image
def test_embed_image_query_same_space(tmp_path):
    qvec = embeddings.embed_image_query("黑色")
    assert qvec.shape == (IMAGE_DIM,)
    assert _is_unit(qvec)


@pytest.mark.slow
@needs_image
def test_zh_hant_image_query_ranks_black(tmp_path):
    colors = {
        "black": (0, 0, 0),
        "red": (220, 20, 20),
        "green": (20, 200, 60),
        "blue": (30, 60, 220),
    }
    vecs = {}
    for name, rgb in colors.items():
        p = tmp_path / f"{name}.png"
        Image.new("RGB", (384, 384), rgb).save(p)
        vecs[name] = embeddings.embed_image(p)
    query = embeddings.embed_image_query("黑色")
    ranking = sorted(((float(np.dot(query, v)), name) for name, v in vecs.items()), reverse=True)
    assert ranking[0][1] == "black", ranking
