"""`atta index` tests (TICKET-011).

The model stages are stubbed (so no weights/MLX), but the REAL pipeline writes
real asset/metadata rows — that's what makes the scan-diff and collection logic
meaningful to test.
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image
from typer.testing import CliRunner

from atta import caption as caption_mod
from atta import db, embeddings, indexer
from atta import ocr as ocr_mod
from atta.caption import Caption
from atta.cli import app
from atta.errors import AttaError
from atta.models import registry
from atta.schema import IMAGE_EMBED_DIM, TEXT_EMBED_DIM, init_db
from atta.watch import add_watch

runner = CliRunner()


@pytest.fixture
def conn(tmp_path):
    connection = db.get_db(tmp_path / "atta.db")
    init_db(connection)
    yield connection
    connection.close()


@pytest.fixture
def watched(tmp_path):
    folder = tmp_path / "Pics"
    folder.mkdir()
    for i in range(3):
        Image.new("RGB", (100, 80), (i * 40, 60, 120)).save(folder / f"img{i}.png")
    return folder


def _vec(dim):
    return np.ones(dim, dtype=np.float32)


def _stub_models(monkeypatch):
    monkeypatch.setattr(registry, "is_downloaded", lambda repo: True)
    monkeypatch.setattr(caption_mod, "caption", lambda p: Caption("a caption", ["tag1", "tag2"]))
    monkeypatch.setattr(ocr_mod, "ocr", lambda p: "")
    monkeypatch.setattr(embeddings, "embed_text", lambda t: _vec(TEXT_EMBED_DIM))
    monkeypatch.setattr(embeddings, "embed_image", lambda p: _vec(IMAGE_EMBED_DIM))


def _pending(conn):
    return conn.execute("SELECT COUNT(*) FROM jobs WHERE status='pending'").fetchone()[0]


def _fts_rowids(conn, term):
    rows = conn.execute(
        "SELECT rowid FROM assets_fts WHERE assets_fts MATCH ?", (term,)
    ).fetchall()
    return {r[0] for r in rows}


def test_indexes_drains_and_creates_collection(conn, watched, monkeypatch):
    _stub_models(monkeypatch)
    add_watch(conn, str(watched))

    summary = indexer.run_index(conn)
    assert summary.enqueued == 3
    assert summary.done == 3
    assert summary.errors == 0

    assert conn.execute("SELECT COUNT(*) FROM assets WHERE status='done'").fetchone()[0] == 3
    assert _pending(conn) == 0
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE status='done'").fetchone()[0] == 3

    coll = conn.execute("SELECT id, folder_path, asset_count FROM collections").fetchone()
    assert coll["folder_path"] == str(watched.resolve())
    assert coll["asset_count"] == 3
    linked = conn.execute(
        "SELECT COUNT(*) FROM assets WHERE collection_id=?", (coll["id"],)
    ).fetchone()[0]
    assert linked == 3
    assert _fts_rowids(conn, "tag1") == set(range(1, 4))  # all three indexed in FTS


def test_rerun_enqueues_nothing(conn, watched, monkeypatch):
    _stub_models(monkeypatch)
    add_watch(conn, str(watched))
    indexer.run_index(conn)
    second = indexer.run_index(conn)
    assert second.enqueued == 0
    assert second.done == 0


def test_changed_file_is_re_enqueued(conn, watched, monkeypatch):
    _stub_models(monkeypatch)
    add_watch(conn, str(watched))
    indexer.run_index(conn)
    # Rewrite one image at a different size -> a real content/size change.
    Image.new("RGB", (240, 160), (5, 5, 5)).save(watched / "img0.png")
    summary = indexer.run_index(conn)
    assert summary.enqueued == 1


def test_force_reset_wipes_derived_and_resets(conn, watched, monkeypatch):
    _stub_models(monkeypatch)
    add_watch(conn, str(watched))
    indexer.run_index(conn)
    assert _fts_rowids(conn, "tag1")  # populated

    indexer._force_reset(conn)
    assert _fts_rowids(conn, "tag1") == set()  # FTS cleared
    assert conn.execute("SELECT COUNT(*) FROM asset_image_vec").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM collections").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
    statuses = {r[0] for r in conn.execute("SELECT DISTINCT status FROM assets").fetchall()}
    assert statuses == {"pending"}
    # asset ids preserved
    assert conn.execute("SELECT COUNT(*) FROM assets").fetchone()[0] == 3


def test_force_reprocesses_everything(conn, watched, monkeypatch):
    _stub_models(monkeypatch)
    add_watch(conn, str(watched))
    indexer.run_index(conn)
    forced = indexer.run_index(conn, force=True)
    assert forced.enqueued == 3
    assert forced.done == 3
    assert conn.execute("SELECT COUNT(*) FROM assets WHERE status='done'").fetchone()[0] == 3
    assert _fts_rowids(conn, "tag1") == set(range(1, 4))  # FTS rebuilt


def test_unchanged_error_asset_not_retried(conn, watched, monkeypatch):
    _stub_models(monkeypatch)
    (watched / "broken.png").write_bytes(b"\x89PNG not a real image at all")
    add_watch(conn, str(watched))

    first = indexer.run_index(conn)
    assert first.errors == 1  # the corrupt file
    assert first.done == 3

    second = indexer.run_index(conn)
    assert second.enqueued == 0  # unchanged permanent error is not retried (use --force)
    assert second.errors == 0


def test_missing_models_raises(conn, watched, monkeypatch):
    monkeypatch.setattr(registry, "is_downloaded", lambda repo: False)
    add_watch(conn, str(watched))
    with pytest.raises(AttaError):
        indexer.run_index(conn)


def test_interrupted_running_job_resumes(conn, watched, monkeypatch):
    _stub_models(monkeypatch)
    add_watch(conn, str(watched))
    indexer.scan_and_enqueue(conn)
    # Simulate a crash mid-run: one job stuck 'running'.
    conn.execute("UPDATE jobs SET status='running' WHERE id=(SELECT MIN(id) FROM jobs)")
    conn.commit()
    summary = indexer.run_index(conn)  # resets running -> pending, then drains
    assert _pending(conn) == 0
    assert summary.done == 3


def test_cli_index_flow(tmp_path, watched, monkeypatch):
    monkeypatch.setenv("ATTA_DB", str(tmp_path / "support" / "atta.db"))
    _stub_models(monkeypatch)
    assert runner.invoke(app, ["init"]).exit_code == 0
    assert runner.invoke(app, ["watch", "add", str(watched)]).exit_code == 0
    result = runner.invoke(app, ["index"])
    assert result.exit_code == 0, result.output
    assert "Indexed 3 image" in result.output
