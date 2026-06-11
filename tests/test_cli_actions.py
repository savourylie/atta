"""CLI result-action tests (TICKET-016). Subprocess calls mocked; id resolution real."""

from __future__ import annotations

import pytest
from PIL import Image
from typer.testing import CliRunner

from atta import db
from atta.cli import app
from atta.schema import init_db

runner = CliRunner()


@pytest.fixture
def index(tmp_path, monkeypatch):
    """A seeded index: asset 1 has a real file, asset 2's file is missing on disk."""
    db_file = tmp_path / "db" / "atta.db"
    monkeypatch.setenv("ATTA_DB", str(db_file))
    real = tmp_path / "photo.png"
    Image.new("RGB", (12, 8), (10, 20, 30)).save(real)

    conn = db.get_db(db_file)
    init_db(conn)
    conn.execute(
        "INSERT INTO assets (id, file_path, file_hash, mime_type, indexed_at, status) "
        "VALUES (1, ?, 'h1', 'image/png', '2026-06-11', 'done')",
        (str(real),),
    )
    conn.execute(
        "INSERT INTO assets (id, file_path, file_hash, mime_type, indexed_at, status) "
        "VALUES (2, ?, 'h2', 'image/png', '2026-06-11', 'done')",
        (str(tmp_path / "gone.png"),),
    )
    conn.commit()
    conn.close()
    return {"real": str(real)}


@pytest.fixture
def captured(monkeypatch):
    calls = []
    monkeypatch.setattr("subprocess.run", lambda cmd, **kw: calls.append((cmd, kw)))
    return calls


def test_ql_invokes_qlmanage(index, captured):
    result = runner.invoke(app, ["ql", "1"])
    assert result.exit_code == 0, result.output
    assert captured[0][0] == ["qlmanage", "-p", index["real"]]


def test_open_invokes_open(index, captured):
    result = runner.invoke(app, ["open", "1"])
    assert result.exit_code == 0, result.output
    assert captured[0][0] == ["open", index["real"]]


def test_reveal_invokes_open_dash_r(index, captured):
    result = runner.invoke(app, ["reveal", "1"])
    assert result.exit_code == 0, result.output
    assert captured[0][0] == ["open", "-R", index["real"]]


def test_path_prints_absolute_path_alone(index, captured):
    result = runner.invoke(app, ["path", "1"])
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == index["real"]  # path alone, pipeable to pbcopy
    assert captured == []  # no subprocess for `path`


def test_unknown_id_exits_nonzero(index, captured):
    for command in ("ql", "open", "reveal", "path"):
        result = runner.invoke(app, [command, "999"])
        assert result.exit_code == 1, command
    assert captured == []  # never launched anything for a bad id


def test_missing_file_exits_nonzero(index, captured):
    result = runner.invoke(app, ["ql", "2"])  # asset 2's file was never created
    assert result.exit_code == 1
    assert captured == []
