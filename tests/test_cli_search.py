"""Search/show/stats CLI tests (TICKET-015).

Fast tests stub `search.search` (no models) to exercise the §7.3 JSON contract,
human output, `show`, and `stats`. One `slow` test subprocesses the real CLI to
prove model-load noise never pollutes `--json` stdout.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from atta import db, output
from atta import search as search_mod
from atta.cli import app
from atta.models import registry
from atta.schema import init_db
from atta.search import SearchResults

runner = CliRunner()

_READY = registry.is_downloaded(registry.effective_repo_id("text_embed")) and (
    registry.is_downloaded(registry.effective_repo_id("image_embed"))
)


def _seed(conn):
    conn.execute(
        "INSERT INTO collections (id, folder_path, title, summary, asset_count, summarized_at) "
        "VALUES (1, '/Pics/cats', 'Cat Photos', 'a folder of cat pictures', 2, '2026-06-11')"
    )
    rows = [
        (1, "/Pics/cats/black.jpg", "a black cat on a calendar",
         '["cat","calendar"]', "", "done", None, 1),
        (2, "/Pics/cats/red.jpg", "a red sports car",
         '["car","red"]', "PLATE 123", "done", None, 1),
        (3, "/Pics/broken.png", None, None, None, "error",
         "metadata: cannot read image", None),
    ]
    for aid, path, cap, tags, ocr, status, err, coll in rows:
        conn.execute(
            "INSERT INTO assets (id, file_path, file_hash, mime_type, indexed_at, status, "
            "caption, tags, ocr_text, error_msg, collection_id, width, height) "
            "VALUES (?, ?, ?, 'image/png', '2026-06-11', ?, ?, ?, ?, ?, ?, 100, 80)",
            (aid, path, f"hash{aid}", status, cap, tags, ocr, err, coll),
        )
    conn.execute(
        "INSERT INTO assets_fts (rowid, caption, ocr_text, tags, file_name) "
        "VALUES (1, 'a black cat on a calendar', '', 'cat calendar', 'black.jpg')"
    )
    conn.execute(
        "INSERT INTO assets_fts (rowid, caption, ocr_text, tags, file_name) "
        "VALUES (2, 'a red sports car', 'PLATE 123', 'car red', 'red.jpg')"
    )
    conn.execute(
        "INSERT INTO jobs (file_path, kind, status, created_at) "
        "VALUES ('/Pics/queued.png', 'add', 'pending', '2026-06-11')"
    )
    conn.commit()


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "support" / "atta.db"
    monkeypatch.setenv("ATTA_DB", str(path))
    connection = db.get_db(path)
    init_db(connection)
    _seed(connection)
    connection.close()
    return path


def _stub_search(monkeypatch, results):
    monkeypatch.setattr(registry, "is_downloaded", lambda repo: True)  # pre-flight passes
    monkeypatch.setattr(search_mod, "search", lambda conn, query, **kw: results)


# --- search --json contract ------------------------------------------------


def test_search_json_matches_schema(db_path, monkeypatch):
    results = SearchResults(images=[(1, 0.033), (2, 0.016)], collections=[(1, 0.05)])
    _stub_search(monkeypatch, results)
    result = runner.invoke(app, ["search", "黑貓日曆 logo", "--json", "--limit", "20"])
    assert result.exit_code == 0, result.output

    payload = json.loads(result.stdout)
    assert set(payload) == {"images", "collections"}

    image = payload["images"][0]
    # core §7.3 keys + additive detail fields (tags/width/height) for the Raycast
    # detail pane (#031); jq consumers using the documented keys are unaffected.
    assert set(image) == {"id", "path", "caption", "tags", "width", "height", "score", "collection"}
    assert image["id"] == 1
    assert image["path"] == "/Pics/cats/black.jpg"
    assert image["score"] == 0.033
    assert image["tags"] == ["cat", "calendar"]
    assert image["width"] == 100 and image["height"] == 80
    assert image["collection"] == {"id": 1, "title": "Cat Photos"}

    collection = payload["collections"][0]
    assert set(collection) == {"id", "title", "summary", "path", "score"}
    assert collection["title"] == "Cat Photos"
    assert collection["path"] == "/Pics/cats"


def test_json_collections_always_present_when_empty(db_path, monkeypatch):
    _stub_search(monkeypatch, SearchResults(images=[(1, 0.03)], collections=[]))
    payload = json.loads(runner.invoke(app, ["search", "x", "--json"]).stdout)
    assert payload["collections"] == []  # always present, even pre-M2


def test_search_human_output(db_path, monkeypatch):
    _stub_search(monkeypatch, SearchResults(images=[(1, 0.033)], collections=[]))
    result = runner.invoke(app, ["search", "cat"])
    assert result.exit_code == 0
    assert "#1" in result.stdout
    assert "black cat" in result.stdout


def test_search_errors_when_models_missing(db_path, monkeypatch):
    monkeypatch.setattr(registry, "is_downloaded", lambda repo: False)
    result = runner.invoke(app, ["search", "cat"])
    assert result.exit_code == 1


# --- show ------------------------------------------------------------------


def test_show_done_asset(db_path):
    result = runner.invoke(app, ["show", "2"])
    assert result.exit_code == 0
    out = result.stdout
    assert "red sports car" in out  # caption
    assert "PLATE 123" in out  # ocr
    assert "car" in out  # tag


def test_show_error_asset_surfaces_error_msg(db_path):
    result = runner.invoke(app, ["show", "3"])
    assert result.exit_code == 0
    assert "error" in result.stdout.lower()
    assert "metadata: cannot read image" in result.stdout


def test_show_unknown_id_exits_1(db_path):
    result = runner.invoke(app, ["show", "999"])
    assert result.exit_code == 1


# --- stats -----------------------------------------------------------------


def test_stats(db_path):
    result = runner.invoke(app, ["stats"])
    assert result.exit_code == 0
    out = result.stdout
    assert "done=2" in out
    assert "error=1" in out
    assert "1 pending job" in out
    assert "Collections: 1 (1 summarized)" in out
    assert "DB size:" in out


# --- output unit -----------------------------------------------------------


def test_search_to_json_unit(db_path):
    conn = db.get_db(db_path)
    try:
        payload = output.search_to_json(
            conn, SearchResults(images=[(1, 0.5), (2, 0.4)], collections=[(1, 0.9)])
        )
        assert [i["id"] for i in payload["images"]] == [1, 2]
        assert payload["images"][0]["score"] == 0.5
        assert payload["images"][0]["collection"]["title"] == "Cat Photos"
        assert payload["collections"][0]["path"] == "/Pics/cats"
    finally:
        conn.close()


# --- real CLI subprocess (slow): --json stdout must be clean ---------------


@pytest.mark.slow
@pytest.mark.skipif(not _READY, reason="embedding weights not downloaded")
def test_real_search_json_stdout_is_clean(db_path):
    env = dict(os.environ, ATTA_DB=str(db_path))
    proc = subprocess.run(
        [sys.executable, "-m", "atta", "search", "cat", "--json"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 0, proc.stderr[-800:]
    payload = json.loads(proc.stdout)  # pure JSON despite model-load noise on stderr
    assert set(payload) == {"images", "collections"}
    assert payload["images"], "FTS route should still match 'cat'"
