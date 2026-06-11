"""Schema + `atta init` tests (TICKET-002). DB lives in a pytest tmp dir."""

from __future__ import annotations

import sqlite3

import pytest
from typer.testing import CliRunner

from atta import db
from atta.cli import app
from atta.schema import (
    IMAGE_EMBED_DIM,
    SCHEMA_VERSION,
    TEXT_EMBED_DIM,
    get_meta,
    init_db,
    set_meta,
)

runner = CliRunner()

# All 10 tables: 7 from PRD §5 + watched_folders, jobs, meta.
EXPECTED_TABLES = {
    "assets",
    "collections",
    "assets_fts",
    "collections_fts",
    "asset_text_vec",
    "asset_image_vec",
    "collection_vec",
    "watched_folders",
    "jobs",
    "meta",
}


@pytest.fixture
def conn(tmp_path):
    connection = db.get_db(tmp_path / "atta.db")
    init_db(connection)
    yield connection
    connection.close()


def test_get_db_loads_pinned_sqlite_vec(tmp_path):
    connection = db.get_db(tmp_path / "atta.db")
    try:
        version = connection.execute("SELECT vec_version()").fetchone()[0]
        assert str(version).lstrip("v") == "0.1.9"
    finally:
        connection.close()


def test_init_creates_all_ten_tables(conn):
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    names = {r[0] for r in rows}
    missing = EXPECTED_TABLES - names
    assert not missing, f"missing tables: {missing}"


def test_journal_mode_is_wal(conn):
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"


def test_busy_timeout_is_set(conn):
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] > 0


def test_assets_status_check_constraint(conn):
    conn.execute(
        "INSERT INTO assets (file_path, file_hash, mime_type, indexed_at) "
        "VALUES ('/a.png', 'h', 'image/png', '2026-06-11')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO assets (file_path, file_hash, mime_type, indexed_at, status) "
            "VALUES ('/b.png', 'h', 'image/png', '2026-06-11', 'bogus')"
        )


def test_fts_contentless_delete_allows_delete(conn):
    # On a plain content='' FTS5 table DELETE raises; contentless_delete=1 allows it.
    conn.execute("INSERT INTO assets_fts (rowid, caption) VALUES (1, 'black cat logo')")
    conn.execute("DELETE FROM assets_fts WHERE rowid = 1")
    conn.commit()


def test_vec_tables_accept_declared_dimensions(conn):
    text_vec = "[" + ",".join("0.1" for _ in range(TEXT_EMBED_DIM)) + "]"
    image_vec = "[" + ",".join("0.2" for _ in range(IMAGE_EMBED_DIM)) + "]"
    conn.execute(
        "INSERT INTO asset_text_vec (asset_id, embedding) VALUES (1, ?)", (text_vec,)
    )
    conn.execute(
        "INSERT INTO asset_image_vec (asset_id, embedding) VALUES (1, ?)", (image_vec,)
    )
    conn.commit()
    # A wrong-dimension vector must be rejected.
    with pytest.raises(sqlite3.OperationalError):
        conn.execute(
            "INSERT INTO asset_text_vec (asset_id, embedding) VALUES (2, ?)", ("[0.1,0.2]",)
        )


def test_meta_defaults_seeded(conn):
    assert get_meta(conn, "schema_version") == str(SCHEMA_VERSION)
    assert get_meta(conn, "result_limit_images") == "20"
    assert get_meta(conn, "result_limit_collections") == "3"
    assert get_meta(conn, "summarizer_min_assets") == "10"
    assert get_meta(conn, "summarizer_sample_cap") == "200"


def test_set_meta_upserts(conn):
    set_meta(conn, "result_limit_images", "50")
    assert get_meta(conn, "result_limit_images") == "50"
    assert get_meta(conn, "missing_key", "fallback") == "fallback"


def test_init_is_idempotent(tmp_path):
    path = tmp_path / "atta.db"
    connection = db.get_db(path)
    try:
        init_db(connection)
        # Mutate a default, then re-init: INSERT OR IGNORE must not clobber it.
        set_meta(connection, "result_limit_images", "99")
        init_db(connection)
        assert get_meta(connection, "result_limit_images") == "99"
    finally:
        connection.close()


def test_cli_init_creates_then_verifies(tmp_path, monkeypatch):
    db_file = tmp_path / "app-support" / "atta.db"
    monkeypatch.setenv("ATTA_DB", str(db_file))

    first = runner.invoke(app, ["init"])
    assert first.exit_code == 0, first.output
    assert "Created" in first.stdout
    assert str(db_file) in first.stdout
    assert f"Schema version: {SCHEMA_VERSION}" in first.stdout
    assert db_file.exists()

    second = runner.invoke(app, ["init"])
    assert second.exit_code == 0, second.output
    assert "Verified" in second.stdout
