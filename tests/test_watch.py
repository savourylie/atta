"""Watch-list CRUD + `atta watch` CLI tests (TICKET-004)."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from atta import db
from atta.cli import app
from atta.errors import AttaError
from atta.schema import init_db
from atta.watch import add_watch, list_watches, remove_watch

runner = CliRunner()


@pytest.fixture
def conn(tmp_path):
    connection = db.get_db(tmp_path / "atta.db")
    init_db(connection)
    yield connection
    connection.close()


def test_add_stores_resolved_path(conn, tmp_path):
    folder = tmp_path / "Pics"
    folder.mkdir()
    result = add_watch(conn, str(folder))
    assert result == folder.resolve()
    assert list_watches(conn) == [folder.resolve()]


def test_add_nonexistent_path_errors(conn, tmp_path):
    with pytest.raises(AttaError):
        add_watch(conn, str(tmp_path / "nope"))


def test_add_file_not_directory_errors(conn, tmp_path):
    f = tmp_path / "a.png"
    f.write_bytes(b"x")
    with pytest.raises(AttaError):
        add_watch(conn, str(f))


def test_add_duplicate_rejected(conn, tmp_path):
    folder = tmp_path / "Pics"
    folder.mkdir()
    add_watch(conn, str(folder))
    with pytest.raises(AttaError):
        add_watch(conn, str(folder))


def test_add_nested_under_existing_rejected(conn, tmp_path):
    parent = tmp_path / "Pics"
    child = parent / "2024"
    child.mkdir(parents=True)
    add_watch(conn, str(parent))
    with pytest.raises(AttaError):
        add_watch(conn, str(child))


def test_add_parent_of_existing_rejected(conn, tmp_path):
    parent = tmp_path / "Pics"
    child = parent / "2024"
    child.mkdir(parents=True)
    add_watch(conn, str(child))
    with pytest.raises(AttaError):
        add_watch(conn, str(parent))


def test_remove_unregisters(conn, tmp_path):
    folder = tmp_path / "Pics"
    folder.mkdir()
    add_watch(conn, str(folder))
    removed = remove_watch(conn, str(folder))
    assert removed == folder.resolve()
    assert list_watches(conn) == []


def test_remove_not_watched_errors(conn, tmp_path):
    folder = tmp_path / "Pics"
    folder.mkdir()
    with pytest.raises(AttaError):
        remove_watch(conn, str(folder))


def test_cli_watch_requires_init(tmp_path, monkeypatch):
    monkeypatch.setenv("ATTA_DB", str(tmp_path / "atta.db"))
    folder = tmp_path / "Pics"
    folder.mkdir()
    result = runner.invoke(app, ["watch", "add", str(folder)])
    assert result.exit_code == 1  # no init yet -> friendly error, not a traceback
    assert isinstance(result.exception, SystemExit)


def test_cli_watch_add_list_remove_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("ATTA_DB", str(tmp_path / "atta.db"))
    folder = tmp_path / "Pics"
    folder.mkdir()
    resolved = str(folder.resolve())

    assert runner.invoke(app, ["init"]).exit_code == 0

    added = runner.invoke(app, ["watch", "add", str(folder)])
    assert added.exit_code == 0, added.output
    assert resolved in added.stdout

    listed = runner.invoke(app, ["watch", "list"])
    assert resolved in listed.stdout

    removed = runner.invoke(app, ["watch", "remove", str(folder)])
    assert removed.exit_code == 0

    empty = runner.invoke(app, ["watch", "list"])
    assert "No watched folders" in empty.stdout
