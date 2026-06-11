"""Smoke tests for the atta CLI skeleton (TICKET-001)."""

from __future__ import annotations

from typer.testing import CliRunner

from atta import __version__
from atta.cli import app

runner = CliRunner()


def test_version_string_is_set() -> None:
    assert __version__
    assert isinstance(__version__, str)


def test_version_flag_reports_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout


def test_help_shows_app_name_and_version() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "atta" in result.stdout.lower()
    assert __version__ in result.stdout
