"""FSEvents watcher tests (TICKET-023).

The debounce/settle/routing logic is pure and tested fast with synthetic events
(no real observer). `flush` is exercised against a real temp DB + files because
it delegates to the #022 scan-diff. One `slow` test drives a real watchdog
observer end to end.
"""

from __future__ import annotations

import time

import pytest
from PIL import Image

from atta import db, metadata, watcher
from atta.schema import init_db
from atta.watch import add_watch


def _img(path, color=(10, 20, 30)):
    Image.new("RGB", (64, 64), color).save(path)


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


def _seed_asset(conn, path):
    """Insert a minimal 'done' asset row (no pipeline) so move/delete diffs have a base."""
    import os

    file_hash = metadata.hash_file(path)
    conn.execute(
        "INSERT INTO assets (file_path, file_hash, mime_type, file_size, modified_at, "
        "indexed_at, status) VALUES (?, ?, 'image/png', ?, '2026-06-14T00:00:00+00:00', "
        "'2026-06-14T00:00:00+00:00', 'done')",
        (str(path), file_hash, os.path.getsize(path)),
    )
    conn.commit()


# --- EventBatch debounce ---------------------------------------------------


def test_event_batch_debounce_and_drain():
    b = watcher.EventBatch()
    b.record("a", 0.0)
    assert b.is_due(1.0, quiet=2.0) is False  # quiet window not elapsed
    assert b.is_due(2.0, quiet=2.0) is True
    b.record("b", 2.0)  # a new event resets the window
    assert b.is_due(3.0, quiet=2.0) is False
    assert b.is_due(4.0, quiet=2.0) is True
    assert set(b.drain()) == {"a", "b"}
    assert b.paths() == []
    assert b.is_due(100.0, quiet=2.0) is False  # empty is never due


# --- settle check ----------------------------------------------------------


def test_settled_stable(tmp_path):
    a = tmp_path / "a.bin"
    a.write_bytes(b"x" * 100)
    b = tmp_path / "b.bin"
    b.write_bytes(b"y" * 50)
    assert watcher.settled([str(a), str(b)], sleep=lambda _s: None) is True


def test_settled_growing(tmp_path):
    p = tmp_path / "f.bin"
    p.write_bytes(b"x" * 100)

    def grow(_seconds):  # simulate the file still being written between samples
        p.write_bytes(b"x" * 200)

    assert watcher.settled([str(p)], sleep=grow) is False


def test_settled_ignores_missing_but_true_when_all_gone(tmp_path):
    present = tmp_path / "p.bin"
    present.write_bytes(b"z" * 10)
    # a missing path (e.g. a delete event) is ignored, not treated as unsettled
    assert (
        watcher.settled([str(present), str(tmp_path / "gone.bin")], sleep=lambda _s: None) is True
    )
    assert watcher.settled([str(tmp_path / "gone.bin")], sleep=lambda _s: None) is True


# --- affected roots --------------------------------------------------------


def test_affected_roots():
    watched = ["/a", "/b"]
    assert watcher.affected_roots(watched, ["/a/x.png"]) == ["/a"]
    assert watcher.affected_roots(watched, ["/b/sub/y.png"]) == ["/b"]
    assert watcher.affected_roots(watched, ["/c/z.png"]) == []
    assert watcher.affected_roots(watched, ["/a/x.png", "/b/y.png"]) == ["/a", "/b"]


# --- event handler filtering -----------------------------------------------


class _Event:
    def __init__(self, src, is_directory=False):
        self.src_path = src
        self.is_directory = is_directory


class _Move:
    def __init__(self, src, dest, is_directory=False):
        self.src_path = src
        self.dest_path = dest
        self.is_directory = is_directory


def test_handler_filters_hidden_and_nonimage():
    batch = watcher.EventBatch()
    handler = watcher._Handler(batch, clock=lambda: 1.0)
    handler.on_created(_Event("/w/.DS_Store"))  # hidden → ignored (AC4)
    handler.on_created(_Event("/w/notes.txt"))  # non-image → ignored
    handler.on_modified(_Event("/w/sub", is_directory=True))  # directory → ignored
    handler.on_created(_Event("/w/pic.png"))
    assert batch.paths() == ["/w/pic.png"]


def test_handler_records_move_src_and_dest():
    batch = watcher.EventBatch()
    handler = watcher._Handler(batch, clock=lambda: 1.0)
    handler.on_moved(_Move("/w/a.png", "/w/b.png"))
    assert set(batch.paths()) == {"/w/a.png", "/w/b.png"}


def test_handler_records_delete():
    batch = watcher.EventBatch()
    handler = watcher._Handler(batch, clock=lambda: 1.0)
    handler.on_deleted(_Event("/w/gone.png"))
    assert batch.paths() == ["/w/gone.png"]


# --- flush (delegates to the #022 scan-diff) -------------------------------


_NO_SLEEP = lambda _s: None  # noqa: E731 — settle with no real wait, files don't change


def test_flush_not_due_returns_none(conn, watched):
    batch = watcher.EventBatch()
    batch.record(str(watched / "x.png"), 0.0)
    assert watcher.flush(conn, batch, [watched], now=1.0, quiet=2.0, sleep=_NO_SLEEP) is None


def test_flush_enqueues_add_for_new_file(conn, watched):
    p = watched / "new.png"
    _img(p)
    batch = watcher.EventBatch()
    batch.record(str(p), 0.0)
    n = watcher.flush(conn, batch, [watched], now=5.0, quiet=2.0, sleep=_NO_SLEEP)
    assert n == 1
    job = conn.execute(
        "SELECT kind FROM jobs WHERE file_path=? AND status='pending'", (str(p),)
    ).fetchone()
    assert job["kind"] == "add"
    assert batch.paths() == []  # drained


def test_flush_defers_while_file_growing(conn, watched):
    p = watched / "big.png"
    _img(p)
    batch = watcher.EventBatch()
    batch.record(str(p), 0.0)

    def grow(_seconds):  # the file is still being written between size samples
        with open(p, "ab") as fh:
            fh.write(b"\x00" * 1024)

    n = watcher.flush(conn, batch, [watched], now=5.0, quiet=2.0, sleep=grow)
    assert n is None  # still being written → deferred
    assert batch.paths() == [str(p)]  # re-queued for the next window
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0


def test_flush_resolves_rename_to_move(conn, watched):
    p = watched / "a.png"
    _img(p, (1, 2, 3))
    _seed_asset(conn, p)  # pretend it was already indexed
    q = watched / "b.png"
    p.rename(q)  # identical bytes at a new path

    batch = watcher.EventBatch()
    batch.record(str(p), 0.0)
    batch.record(str(q), 0.0)
    n = watcher.flush(conn, batch, [watched], now=5.0, quiet=2.0, sleep=_NO_SLEEP)
    assert n == 1
    job = conn.execute("SELECT kind FROM jobs WHERE file_path=?", (str(q),)).fetchone()
    assert job["kind"] == "move"  # not add+delete (hash rule, §6.1)


# --- real observer (slow) --------------------------------------------------


@pytest.mark.slow
def test_real_observer_enqueues_a_job(tmp_path):
    db_path = tmp_path / "atta.db"
    setup = db.get_db(db_path)
    init_db(setup)
    folder = tmp_path / "Pics"
    folder.mkdir()
    add_watch(setup, str(folder))
    setup.close()

    w = watcher.Watcher(lambda: db.get_db(db_path), quiet=0.3, poll=100)
    w.start()
    try:
        time.sleep(1.0)  # let the FSEvents stream go live before we create the file
        target = folder / "shot.png"
        _img(target)
        check = db.get_db(db_path)
        try:
            deadline = time.monotonic() + 10
            found = False
            while time.monotonic() < deadline:
                row = check.execute(
                    "SELECT kind FROM jobs WHERE file_path=? AND status='pending'", (str(target),)
                ).fetchone()
                if row is not None:
                    found = True
                    break
                time.sleep(0.2)
            assert found, "watcher did not enqueue a job for the new file"
        finally:
            check.close()
    finally:
        w.stop()
