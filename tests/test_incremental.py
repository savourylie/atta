"""Incremental scan-diff semantics + atomic job claiming (TICKET-022).

Model stages are stubbed (no weights), but metadata/hashing and all the DB
mutations run for real, which is what makes add/change/delete/move and the
two-thread claim race meaningful. Each scenario manipulates a temp directory.
"""

from __future__ import annotations

import threading

import numpy as np
import pytest
from PIL import Image

from atta import caption as caption_mod
from atta import db, embeddings, indexer
from atta import ocr as ocr_mod
from atta.caption import Caption
from atta.models import registry
from atta.schema import IMAGE_EMBED_DIM, TEXT_EMBED_DIM, init_db
from atta.watch import add_watch


def _vec(dim):
    return np.ones(dim, dtype=np.float32)


def _stub_models(monkeypatch):
    monkeypatch.setattr(registry, "is_downloaded", lambda repo: True)
    monkeypatch.setattr(caption_mod, "caption", lambda p: Caption("a caption", ["tag1", "tag2"]))
    monkeypatch.setattr(ocr_mod, "ocr", lambda p: "")
    monkeypatch.setattr(embeddings, "embed_text", lambda t, **kw: _vec(TEXT_EMBED_DIM))
    monkeypatch.setattr(embeddings, "embed_image", lambda p: _vec(IMAGE_EMBED_DIM))


def _img(path, color=(10, 20, 30), size=(64, 64)):
    Image.new("RGB", size, color).save(path)


@pytest.fixture
def conn(tmp_path):
    c = db.get_db(tmp_path / "atta.db")
    init_db(c)
    yield c
    c.close()


@pytest.fixture
def watched(tmp_path):
    folder = tmp_path / "Pics"
    folder.mkdir()
    return folder


def _diff_kinds(conn):
    return {(path, kind) for path, kind, _ in indexer.scan_diff(conn)}


def _asset(conn, path):
    return conn.execute(
        "SELECT id, caption, indexed_at, collection_id FROM assets WHERE file_path = ?",
        (str(path),),
    ).fetchone()


def _vec_count(conn, table, asset_id):
    return conn.execute(f"SELECT COUNT(*) FROM {table} WHERE asset_id = ?", (asset_id,)).fetchone()[
        0
    ]


# --- add -------------------------------------------------------------------


def test_unknown_path_is_added(conn, watched, monkeypatch):
    _stub_models(monkeypatch)
    add_watch(conn, str(watched))
    _img(watched / "a.png", (10, 20, 30))
    indexer.run_index(conn)

    _img(watched / "b.png", (90, 90, 90))
    assert (str(watched / "b.png"), "add") in _diff_kinds(conn)

    summary = indexer.run_index(conn)
    assert summary.done == 1
    assert _asset(conn, watched / "b.png") is not None


# --- change ----------------------------------------------------------------


def test_changed_hash_reprocesses_in_place(conn, watched, monkeypatch):
    _stub_models(monkeypatch)
    add_watch(conn, str(watched))
    p = watched / "a.png"
    _img(p, (10, 20, 30))
    indexer.run_index(conn)
    before = _asset(conn, p)

    _img(p, (200, 10, 10), size=(128, 64))  # different content + size → change
    assert (str(p), "change") in _diff_kinds(conn)

    summary = indexer.run_index(conn)
    assert summary.done == 1
    after = _asset(conn, p)
    assert after["id"] == before["id"]  # same row, reprocessed in place
    assert conn.execute("SELECT COUNT(*) FROM assets").fetchone()[0] == 1


# --- delete ----------------------------------------------------------------


def test_deleted_path_removes_asset_fts_vecs_and_collection(conn, watched, monkeypatch):
    _stub_models(monkeypatch)
    add_watch(conn, str(watched))
    p = watched / "a.png"
    _img(p)
    indexer.run_index(conn)
    asset = _asset(conn, p)
    aid, cid = asset["id"], asset["collection_id"]
    assert _vec_count(conn, "asset_text_vec", aid) == 1

    p.unlink()
    assert (str(p), "delete") in _diff_kinds(conn)

    summary = indexer.run_index(conn)
    assert summary.deleted == 1
    assert _asset(conn, p) is None
    assert conn.execute("SELECT COUNT(*) FROM assets_fts WHERE rowid=?", (aid,)).fetchone()[0] == 0
    assert _vec_count(conn, "asset_text_vec", aid) == 0
    assert _vec_count(conn, "asset_image_vec", aid) == 0
    # collection held only this asset → removed (documented choice)
    assert conn.execute("SELECT COUNT(*) FROM collections WHERE id=?", (cid,)).fetchone()[0] == 0


def test_delete_decrements_collection_with_survivors(conn, watched, monkeypatch):
    _stub_models(monkeypatch)
    add_watch(conn, str(watched))
    _img(watched / "a.png", (1, 2, 3))
    _img(watched / "b.png", (4, 5, 6))
    indexer.run_index(conn)
    cid = _asset(conn, watched / "a.png")["collection_id"]
    assert conn.execute("SELECT asset_count FROM collections WHERE id=?", (cid,)).fetchone()[0] == 2

    (watched / "a.png").unlink()
    indexer.run_index(conn)
    assert conn.execute("SELECT asset_count FROM collections WHERE id=?", (cid,)).fetchone()[0] == 1


# --- move ------------------------------------------------------------------


def test_move_same_folder_relocates_without_reprocess(conn, watched, monkeypatch):
    _stub_models(monkeypatch)
    add_watch(conn, str(watched))
    p = watched / "a.png"
    _img(p, (12, 34, 56))
    indexer.run_index(conn)
    before = _asset(conn, p)

    q = watched / "renamed.png"
    p.rename(q)  # identical bytes at a new path → move, not add+delete
    diff = [(path, kind, payload) for path, kind, payload in indexer.scan_diff(conn)]
    moves = [d for d in diff if d[1] == "move"]
    assert len(moves) == 1 and moves[0][0] == str(q)

    summary = indexer.run_index(conn)
    assert summary.moved == 1
    after = _asset(conn, q)
    assert after is not None
    assert after["id"] == before["id"]  # same asset row
    assert after["caption"] == before["caption"]  # not reprocessed
    assert after["indexed_at"] == before["indexed_at"]  # indexed_at unchanged proves no reprocess
    assert _asset(conn, p) is None
    assert conn.execute("SELECT COUNT(*) FROM assets").fetchone()[0] == 1  # no duplicate add
    # FTS file_name follows the move
    rows = conn.execute(
        "SELECT rowid FROM assets_fts WHERE assets_fts MATCH 'file_name:renamed'"
    ).fetchall()
    assert {r[0] for r in rows} == {before["id"]}


def test_move_across_folders_updates_collection(conn, tmp_path, monkeypatch):
    _stub_models(monkeypatch)
    root = tmp_path / "Pics"
    (root / "A").mkdir(parents=True)
    (root / "B").mkdir()
    add_watch(conn, str(root))
    p = root / "A" / "a.png"
    _img(p, (1, 2, 3))
    indexer.run_index(conn)
    before = _asset(conn, p)
    old_cid = before["collection_id"]

    q = root / "B" / "a.png"
    p.rename(q)
    indexer.run_index(conn)

    after = _asset(conn, q)
    assert after["id"] == before["id"]
    assert after["indexed_at"] == before["indexed_at"]  # still no reprocess
    assert after["collection_id"] != old_cid
    # old collection emptied → removed; new collection holds the asset
    assert (
        conn.execute("SELECT COUNT(*) FROM collections WHERE id=?", (old_cid,)).fetchone()[0] == 0
    )
    new_count = conn.execute(
        "SELECT asset_count FROM collections WHERE id=?", (after["collection_id"],)
    ).fetchone()[0]
    assert new_count == 1


# --- atomic job claiming ---------------------------------------------------


def test_atomic_claim_never_double_processes(tmp_path):
    db_path = tmp_path / "atta.db"
    setup = db.get_db(db_path)
    init_db(setup)
    n_jobs = 60
    for i in range(n_jobs):
        setup.execute(
            "INSERT INTO jobs (file_path, kind, status, created_at) "
            "VALUES (?, 'add', 'pending', '2026-06-14')",
            (f"/x/{i}.png",),
        )
    setup.commit()
    setup.close()

    claimed: list[int] = []
    lock = threading.Lock()

    def drain_claims():
        conn = db.get_db(db_path)
        try:
            while True:
                row = indexer._claim_next_job(conn)
                if row is None:
                    break
                with lock:
                    claimed.append(row["id"])
        finally:
            conn.close()

    threads = [threading.Thread(target=drain_claims) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # every job claimed exactly once across both drainers — no double-claim
    assert sorted(claimed) == list(range(1, n_jobs + 1))
    assert len(claimed) == len(set(claimed))
