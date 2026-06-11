"""Vector routes + RRF fusion tests (TICKET-014).

`rrf_fuse` is pure and fast. The vector-route and end-to-end `search` tests load
real BGE-M3 + SigLIP 2 weights (`slow`), seeding a mini-index whose captions are
fixed (no VLM) but whose vectors are computed for real.
"""

from __future__ import annotations

import json

import pytest
import sqlite_vec
from PIL import Image

from atta import db
from atta.models import registry
from atta.schema import init_db
from atta.search import (
    rrf_fuse,
    search,
    search_fts_assets,
    search_vec_image_assets,
    search_vec_text_assets,
)

# --- RRF fusion (pure, no models) ------------------------------------------


def test_rrf_fuse_partial_overlap():
    r1 = [(1, 1), (2, 2), (3, 3)]
    r2 = [(2, 1), (3, 2), (4, 3)]
    ids = [doc for doc, _ in rrf_fuse([r1, r2])]
    # 2 (rank2+rank1) > 3 (rank3+rank2) > 1 (rank1) > 4 (rank3)
    assert ids == [2, 3, 1, 4]


def test_rrf_fuse_stable_tie_break_by_id():
    # Equal scores -> ascending id wins, deterministically.
    assert [doc for doc, _ in rrf_fuse([[(5, 1)], [(3, 1)], [(9, 1)]])] == [3, 5, 9]


def test_rrf_fuse_disjoint():
    assert sorted(doc for doc, _ in rrf_fuse([[(1, 1)], [(2, 1)]])) == [1, 2]


def test_rrf_fuse_empty():
    assert rrf_fuse([]) == []
    assert rrf_fuse([[], []]) == []


def test_rrf_fuse_score_formula():
    fused = dict(rrf_fuse([[(1, 1)]], k=60))
    assert fused[1] == pytest.approx(1 / 61)


# --- real-embedding routes + end-to-end search (slow) ----------------------

SEED = [
    (1, "a black cat sitting on a wall calendar", ["cat", "calendar"], "", (0, 0, 0)),
    (2, "a red sports car on a city street", ["car", "vehicle"], "", (220, 20, 20)),
    (3, "a plate of sushi with chopsticks", ["food", "japanese"], "", (30, 160, 90)),
    (4, "a snow-capped mountain landscape", ["nature", "mountain"], "", (235, 235, 245)),
    (5, "a city skyline at night with lights", ["city", "night"], "", (40, 40, 90)),
]


def _seed(conn, tmp_path):
    from atta import embeddings

    for aid, caption, tags, ocr, color in SEED:
        path = tmp_path / f"img{aid}.png"
        Image.new("RGB", (384, 384), color).save(path)
        conn.execute(
            "INSERT INTO assets (id, file_path, file_hash, mime_type, indexed_at, status, "
            "caption, ocr_text, tags) VALUES (?, ?, ?, 'image/png', '2026-06-11', 'done', ?, ?, ?)",
            (aid, str(path), f"hash{aid}", caption, ocr, json.dumps(tags)),
        )
        conn.execute(
            "INSERT INTO assets_fts (rowid, caption, ocr_text, tags, file_name) VALUES (?,?,?,?,?)",
            (aid, caption, ocr, " ".join(tags), path.name),
        )
        text_vec = embeddings.embed_text(embeddings.compose_document(caption, tags, ocr))
        image_vec = embeddings.embed_image(path)
        conn.execute(
            "INSERT INTO asset_text_vec (asset_id, embedding) VALUES (?, ?)",
            (aid, sqlite_vec.serialize_float32(text_vec.tolist())),
        )
        conn.execute(
            "INSERT INTO asset_image_vec (asset_id, embedding) VALUES (?, ?)",
            (aid, sqlite_vec.serialize_float32(image_vec.tolist())),
        )
    conn.commit()


_READY = registry.is_downloaded(registry.effective_repo_id("text_embed")) and (
    registry.is_downloaded(registry.effective_repo_id("image_embed"))
)

slow_models = pytest.mark.skipif(not _READY, reason="embedding weights not downloaded")


@pytest.fixture
def seeded(tmp_path):
    conn = db.get_db(tmp_path / "atta.db")
    init_db(conn)
    _seed(conn, tmp_path)
    yield conn
    conn.close()


@pytest.mark.slow
@slow_models
def test_text_vector_route_returns_ranked_results(seeded):
    results = search_vec_text_assets(seeded, "cat")
    assert results
    assert results[0][0] == 1  # the cat caption is nearest
    assert [rank for _, rank in results] == list(range(1, len(results) + 1))


@pytest.mark.slow
@slow_models
def test_image_vector_route_returns_results(seeded):
    results = search_vec_image_assets(seeded, "a black image")
    assert results
    assert results[0][0] == 1  # the black image is nearest for a "black" query


@pytest.mark.slow
@slow_models
def test_zh_hant_retrieves_black_cat_via_vectors_though_fts_misses(seeded):
    # FTS cannot bridge the zh-Hant query to the English caption.
    assert 1 not in [aid for aid, _ in search_fts_assets(seeded, "黑貓")]
    # but the hybrid search surfaces it via the vector routes (F5).
    results = search(seeded, "黑貓")
    assert results.images, "expected image results"
    assert results.images[0][0] == 1, results.images  # (asset_id, score) — id first


@pytest.mark.slow
@slow_models
def test_search_separates_images_and_collections(seeded):
    results = search(seeded, "city at night")
    assert isinstance(results.images, list)
    assert isinstance(results.collections, list)
    assert len(results.images) <= 20
    assert len(results.collections) <= 3
