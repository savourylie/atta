"""Query socket server + CLI fallback tests (TICKET-027).

The server runs in a thread against a seeded temp DB; `search.search` is stubbed
so no models load. Covers the round-trip, the missing/stale-socket fallback, bad
requests, and the byte-identical cold-vs-warm CLI output (AC2).
"""

from __future__ import annotations

import shutil
import socket
import tempfile
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from atta import db, server
from atta import search as search_mod
from atta.cli import app
from atta.models import registry
from atta.schema import init_db
from atta.search import SearchResults

runner = CliRunner()


@pytest.fixture
def short_base():
    # AF_UNIX paths are capped (~104 chars on macOS) and pytest's tmp dirs blow
    # past that — use a short /tmp dir for both the DB and the socket.
    base = Path(tempfile.mkdtemp(prefix="atta", dir="/tmp"))
    yield base
    shutil.rmtree(base, ignore_errors=True)


def _seed(conn):
    conn.execute(
        "INSERT INTO collections (id, folder_path, title, summary, asset_count) "
        "VALUES (1, '/Pics/cats', 'Cat Photos', 'a folder of cats', 1)"
    )
    conn.execute(
        "INSERT INTO assets (id, file_path, file_hash, mime_type, indexed_at, status, "
        "caption, tags, collection_id, width, height) "
        "VALUES (1, '/Pics/cats/black.jpg', 'h1', 'image/png', '2026-06-14', 'done', "
        "'a black cat on a calendar', '[\"cat\"]', 1, 100, 80)"
    )
    conn.commit()


def _make_db(base):
    path = base / "atta.db"
    conn = db.get_db(path)
    init_db(conn)
    _seed(conn)
    conn.close()
    return path


def _wait_for_socket(path, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return True
        time.sleep(0.02)
    return False


def _fixed_results(*_a, **_k):
    return SearchResults(images=[(1, 0.5)], collections=[(1, 0.9)])


# --- server round-trip -----------------------------------------------------


def test_server_roundtrip_returns_payload(short_base, monkeypatch):
    path = _make_db(short_base)
    monkeypatch.setattr(search_mod, "search", _fixed_results)
    sock = short_base / "query.sock"
    srv = server.QueryServer(lambda: db.get_db(path), path=sock)
    srv.start()
    try:
        assert _wait_for_socket(sock)
        payload = server.query("黑貓", 20, path=sock)
    finally:
        srv.stop()

    assert payload is not None
    assert [img["id"] for img in payload["images"]] == [1]
    assert payload["images"][0]["path"].endswith("black.jpg")
    assert payload["images"][0]["caption"] == "a black cat on a calendar"
    assert payload["collections"][0]["id"] == 1


def test_server_removes_socket_on_stop(short_base, monkeypatch):
    path = _make_db(short_base)
    monkeypatch.setattr(search_mod, "search", _fixed_results)
    sock = short_base / "query.sock"
    srv = server.QueryServer(lambda: db.get_db(path), path=sock)
    srv.start()
    assert _wait_for_socket(sock)
    srv.stop()
    assert not sock.exists()  # cleaned up so it isn't mistaken for a live daemon


def test_server_replies_error_to_bad_request(short_base, monkeypatch):
    path = _make_db(short_base)
    monkeypatch.setattr(search_mod, "search", _fixed_results)
    sock = short_base / "query.sock"
    srv = server.QueryServer(lambda: db.get_db(path), path=sock)
    srv.start()
    try:
        assert _wait_for_socket(sock)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(5)
            client.connect(str(sock))
            client.sendall(b"not valid json\n")
            reply = client.recv(4096).decode()
    finally:
        srv.stop()
    assert "error" in reply


# --- client fallback -------------------------------------------------------


def test_query_returns_none_when_socket_missing(tmp_path):
    assert server.query("x", path=tmp_path / "nope.sock") is None


def test_query_returns_none_on_stale_socket_file(tmp_path):
    stale = tmp_path / "query.sock"
    stale.write_text("")  # a regular file, nothing listening
    assert server.query("x", path=stale) is None


# --- byte-identical cold vs warm CLI output (AC2) --------------------------


def test_cli_output_identical_cold_and_warm(short_base, monkeypatch):
    path = short_base / "atta.db"
    monkeypatch.setenv("ATTA_DB", str(path))
    conn = db.get_db(path)
    init_db(conn)
    _seed(conn)
    conn.close()
    monkeypatch.setattr(registry, "is_downloaded", lambda _repo: True)  # cold pre-flight passes
    monkeypatch.setattr(search_mod, "search", _fixed_results)

    # cold: no daemon socket → in-process fallback
    cold_human = runner.invoke(app, ["search", "黑貓"])
    cold_json = runner.invoke(app, ["search", "黑貓", "--json"])
    assert cold_human.exit_code == 0, cold_human.output
    assert cold_json.exit_code == 0, cold_json.output

    # warm: daemon socket up at the resolved path
    srv = server.QueryServer(lambda: db.get_db(path), path=server.socket_path())
    srv.start()
    try:
        assert _wait_for_socket(server.socket_path())
        warm_human = runner.invoke(app, ["search", "黑貓"])
        warm_json = runner.invoke(app, ["search", "黑貓", "--json"])
    finally:
        srv.stop()

    assert warm_human.exit_code == 0, warm_human.output
    assert warm_human.stdout == cold_human.stdout  # byte-identical human output
    assert warm_json.stdout == cold_json.stdout  # byte-identical JSON output
