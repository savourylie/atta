"""Pipeline orchestrator tests (TICKET-010).

Fast tests stub the model stages (caption / ocr / embeddings) so they run with
no weights; one `slow` test drives a real image through the full pipeline.
"""

from __future__ import annotations

import json

import numpy as np
import pytest
from PIL import Image, ImageDraw

from atta import caption as caption_mod
from atta import db, embeddings, pipeline
from atta import ocr as ocr_mod
from atta.caption import Caption
from atta.schema import IMAGE_EMBED_DIM, TEXT_EMBED_DIM, init_db


@pytest.fixture
def conn(tmp_path):
    connection = db.get_db(tmp_path / "atta.db")
    init_db(connection)
    yield connection
    connection.close()


@pytest.fixture
def img(tmp_path):
    p = tmp_path / "scene.png"
    Image.new("RGB", (128, 96), (40, 80, 160)).save(p)
    return p


def _unit(dim):
    return np.ones(dim, dtype=np.float32) / np.sqrt(dim)


def _stub(monkeypatch, *, caption_result=None, ocr_text="some text"):
    if caption_result is None:
        caption_result = Caption(caption="a blue rectangle", tags=["azure", "shape"])
    monkeypatch.setattr(caption_mod, "caption", lambda p: caption_result)
    monkeypatch.setattr(ocr_mod, "ocr", lambda p: ocr_text)
    monkeypatch.setattr(embeddings, "embed_text", lambda t, **kw: _unit(TEXT_EMBED_DIM))
    monkeypatch.setattr(embeddings, "embed_image", lambda p: _unit(IMAGE_EMBED_DIM))


def _count(conn, table, asset_id):
    col = "rowid" if table == "assets_fts" else "asset_id"
    return conn.execute(f"SELECT count(*) FROM {table} WHERE {col}=?", (asset_id,)).fetchone()[0]


def test_writes_all_four_tables(conn, img, monkeypatch):
    _stub(monkeypatch)
    result = pipeline.process_image(conn, img)
    assert result.status == "done"
    aid = result.asset_id

    row = conn.execute(
        "SELECT caption, tags, ocr_text, status FROM assets WHERE id=?", (aid,)
    ).fetchone()
    assert row["status"] == "done"
    assert row["caption"] == "a blue rectangle"
    assert json.loads(row["tags"]) == ["azure", "shape"]  # JSON array form in assets.tags
    assert row["ocr_text"] == "some text"

    # assets_fts is contentless (content=''): it indexes text for MATCH but stores
    # no retrievable column values, so verify each field is searchable by column.
    def matched(query):
        rows = conn.execute(
            "SELECT rowid FROM assets_fts WHERE assets_fts MATCH ?", (query,)
        ).fetchall()
        return {r[0] for r in rows}

    assert aid in matched("caption:blue")
    assert aid in matched("tags:azure")  # tags went in as space-joined plain words
    assert aid in matched("tags:shape")
    assert aid in matched("file_name:scene")  # basename
    assert aid in matched("ocr_text:some")

    assert _count(conn, "asset_text_vec", aid) == 1
    assert _count(conn, "asset_image_vec", aid) == 1


def test_idempotent_by_hash_skips_models(conn, img, monkeypatch):
    calls = []

    def counting_caption(p):
        calls.append(1)
        return Caption("c", ["t"])

    monkeypatch.setattr(caption_mod, "caption", counting_caption)
    monkeypatch.setattr(ocr_mod, "ocr", lambda p: "")
    monkeypatch.setattr(embeddings, "embed_text", lambda t, **kw: _unit(TEXT_EMBED_DIM))
    monkeypatch.setattr(embeddings, "embed_image", lambda p: _unit(IMAGE_EMBED_DIM))

    first = pipeline.process_image(conn, img)
    second = pipeline.process_image(conn, img)
    assert first.status == "done"
    assert second.status == "skipped"
    assert len(calls) == 1  # the model ran only once


def test_tiny_image_skips_caption_but_runs_ocr_and_image(conn, tmp_path, monkeypatch):
    tiny = tmp_path / "tiny.png"
    Image.new("RGB", (40, 40), (10, 10, 10)).save(tiny)
    # real caption.caption returns Skipped for <64px (no model) — not stubbed here.
    monkeypatch.setattr(ocr_mod, "ocr", lambda p: "INVOICE 2024")
    monkeypatch.setattr(embeddings, "embed_text", lambda t, **kw: _unit(TEXT_EMBED_DIM))
    image_calls = []
    monkeypatch.setattr(
        embeddings, "embed_image", lambda p: (image_calls.append(1), _unit(IMAGE_EMBED_DIM))[1]
    )

    result = pipeline.process_image(conn, tiny)
    assert result.status == "done"
    row = conn.execute(
        "SELECT caption, tags, ocr_text FROM assets WHERE id=?", (result.asset_id,)
    ).fetchone()
    assert row["caption"] is None
    assert row["tags"] is None
    assert row["ocr_text"] == "INVOICE 2024"
    assert len(image_calls) == 1  # image embedding ran for the tiny image
    assert _count(conn, "asset_text_vec", result.asset_id) == 1  # there was OCR text
    assert _count(conn, "asset_image_vec", result.asset_id) == 1


def test_tiny_image_no_text_skips_text_vector(conn, tmp_path, monkeypatch):
    tiny = tmp_path / "tiny.png"
    Image.new("RGB", (40, 40), (0, 0, 0)).save(tiny)
    monkeypatch.setattr(ocr_mod, "ocr", lambda p: "")  # no text at all
    monkeypatch.setattr(
        embeddings,
        "embed_text",
        lambda t, **kw: pytest.fail("text embed must not run with no text"),
    )
    monkeypatch.setattr(embeddings, "embed_image", lambda p: _unit(IMAGE_EMBED_DIM))

    result = pipeline.process_image(conn, tiny)
    assert result.status == "done"
    assert _count(conn, "asset_text_vec", result.asset_id) == 0
    assert _count(conn, "asset_image_vec", result.asset_id) == 1


def test_per_image_error_is_recorded_not_raised(conn, img, monkeypatch):
    monkeypatch.setattr(caption_mod, "caption", lambda p: Caption("c", ["t"]))
    monkeypatch.setattr(ocr_mod, "ocr", lambda p: "")
    monkeypatch.setattr(embeddings, "embed_text", lambda t, **kw: _unit(TEXT_EMBED_DIM))

    def boom(p):
        raise RuntimeError("MPS exploded")

    monkeypatch.setattr(embeddings, "embed_image", boom)

    result = pipeline.process_image(conn, img)  # must not raise
    assert result.status == "error"
    row = conn.execute(
        "SELECT status, error_msg FROM assets WHERE id=?", (result.asset_id,)
    ).fetchone()
    assert row["status"] == "error"
    assert "MPS exploded" in row["error_msg"]


def test_atomic_write_rolls_back_on_failure(conn, img, monkeypatch):
    monkeypatch.setattr(caption_mod, "caption", lambda p: Caption("c", ["t"]))
    monkeypatch.setattr(ocr_mod, "ocr", lambda p: "text")
    monkeypatch.setattr(embeddings, "embed_text", lambda t, **kw: _unit(TEXT_EMBED_DIM))
    # Wrong-dimension image vector -> the vec0 INSERT fails inside the transaction.
    monkeypatch.setattr(embeddings, "embed_image", lambda p: np.ones(7, dtype=np.float32))

    result = pipeline.process_image(conn, img)
    assert result.status == "error"
    aid = result.asset_id
    row = conn.execute("SELECT status, caption FROM assets WHERE id=?", (aid,)).fetchone()
    assert row["status"] == "error"
    assert row["caption"] is None  # the UPDATE was rolled back with the rest
    assert _count(conn, "assets_fts", aid) == 0
    assert _count(conn, "asset_text_vec", aid) == 0
    assert _count(conn, "asset_image_vec", aid) == 0


def test_corrupt_file_recorded_as_error(conn, tmp_path):
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"\x89PNG not a real image")
    result = pipeline.process_image(conn, broken)
    assert result.status == "error"
    row = conn.execute(
        "SELECT status, error_msg FROM assets WHERE id=?", (result.asset_id,)
    ).fetchone()
    assert row["status"] == "error"
    assert "metadata" in row["error_msg"]


def test_process_paths_preflights_missing_models(conn, img, monkeypatch):
    monkeypatch.setattr(pipeline.registry, "is_downloaded", lambda repo: False)
    results = pipeline.process_paths(conn, [img])
    assert len(results) == 1
    assert results[0].status == "error"
    assert "atta models download" in results[0].error
    row = conn.execute(
        "SELECT status, error_msg FROM assets WHERE id=?", (results[0].asset_id,)
    ).fetchone()
    assert row["status"] == "error"
    assert "atta models download" in row["error_msg"]


# --- real end-to-end (slow; auto-skips without weights) --------------------

_MODELS_READY = not pipeline.missing_models()


@pytest.mark.slow
@pytest.mark.skipif(not _MODELS_READY, reason="models not downloaded")
def test_real_end_to_end(conn, tmp_path):
    p = tmp_path / "real.png"
    image = Image.new("RGB", (400, 300), (240, 240, 240))
    draw = ImageDraw.Draw(image)
    draw.rectangle([50, 50, 350, 250], fill=(20, 20, 20))
    draw.text((70, 70), "INVOICE 2024", fill=(255, 255, 255))
    image.save(p)

    result = pipeline.process_image(conn, p)
    assert result.status == "done", result.error
    aid = result.asset_id
    row = conn.execute("SELECT caption, status FROM assets WHERE id=?", (aid,)).fetchone()
    assert row["status"] == "done"
    assert row["caption"]  # a non-empty caption was generated
    assert _count(conn, "asset_image_vec", aid) == 1
    assert _count(conn, "assets_fts", aid) == 1
