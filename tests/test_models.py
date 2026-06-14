"""Model registry + `atta models` tests (TICKET-003).

The HF cache is always mocked so these run fully offline and never download.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from atta.cli import app
from atta.errors import AttaError
from atta.models import registry

runner = CliRunner()


class _FakeRepo:
    def __init__(self, repo_id, size, path, repo_type="model"):
        self.repo_id = repo_id
        self.repo_type = repo_type
        self.size_on_disk = size
        self.repo_path = Path(path)


class _FakeCache:
    def __init__(self, repos):
        self.repos = repos


def _all_output(result) -> str:
    text = result.output or ""
    try:
        if result.stderr:
            text += result.stderr
    except (ValueError, AttributeError):
        pass  # stderr was mixed into output, or not captured separately
    return text


def test_registry_pins_expected_ids():
    specs = {s.role: s for s in registry.all_specs()}
    assert set(specs) == {"caption", "text_embed", "image_embed", "summarizer"}
    assert specs["caption"].repo_id == "mlx-community/Qwen2.5-VL-7B-Instruct-4bit"
    assert specs["text_embed"].repo_id == "BAAI/bge-m3"
    assert specs["image_embed"].repo_id.startswith("google/siglip2")
    assert specs["summarizer"].repo_id == "mlx-community/Qwen2.5-3B-Instruct-4bit"


def test_effective_repo_id_uses_env_override(monkeypatch):
    monkeypatch.setenv("ATTA_MODEL_TEXT_EMBED", "intfloat/multilingual-e5-large")
    assert registry.effective_repo_id("text_embed") == "intfloat/multilingual-e5-large"
    monkeypatch.delenv("ATTA_MODEL_TEXT_EMBED", raising=False)
    assert registry.effective_repo_id("text_embed") == "BAAI/bge-m3"


def test_blank_env_override_is_ignored(monkeypatch):
    monkeypatch.setenv("ATTA_MODEL_CAPTION", "   ")
    assert registry.effective_repo_id("caption") == "mlx-community/Qwen2.5-VL-7B-Instruct-4bit"


def test_get_spec_unknown_role_raises():
    with pytest.raises(AttaError):
        registry.get_spec("nonexistent")


def test_status_reflects_mocked_cache(monkeypatch):
    fake = _FakeCache([_FakeRepo("BAAI/bge-m3", 2_000_000_000, "/cache/bge-m3")])
    monkeypatch.setattr("huggingface_hub.scan_cache_dir", lambda: fake)
    statuses = {s.role: s for s in registry.status_all()}
    assert statuses["text_embed"].downloaded is True
    assert statuses["text_embed"].size_bytes == 2_000_000_000
    assert statuses["text_embed"].cache_path == "/cache/bge-m3"
    assert statuses["caption"].downloaded is False
    assert statuses["caption"].size_bytes is None
    assert registry.is_downloaded("BAAI/bge-m3") is True
    assert registry.is_downloaded("mlx-community/Qwen2.5-VL-7B-Instruct-4bit") is False


def test_status_handles_missing_cache(monkeypatch):
    from huggingface_hub.utils import CacheNotFound

    def _raise():
        raise CacheNotFound("no cache", Path("/nope"))

    monkeypatch.setattr("huggingface_hub.scan_cache_dir", _raise)
    assert all(not s.downloaded for s in registry.status_all())
    assert registry.is_downloaded("BAAI/bge-m3") is False


def test_cli_models_status_runs_offline(monkeypatch):
    fake = _FakeCache(
        [_FakeRepo("mlx-community/Qwen2.5-VL-7B-Instruct-4bit", 5_000_000_000, "/cache/qwen")]
    )
    monkeypatch.setattr("huggingface_hub.scan_cache_dir", lambda: fake)
    result = runner.invoke(app, ["models", "status"])
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "caption" in out
    assert "text_embed" in out
    assert "image_embed" in out
    # caption present but the others are missing → actionable hint is shown.
    assert "atta models download" in out


def test_cli_models_download_reports_actionable_error(monkeypatch):
    monkeypatch.setattr("huggingface_hub.scan_cache_dir", lambda: _FakeCache([]))

    def _boom(*args, **kwargs):
        raise OSError("Network is unreachable")

    monkeypatch.setattr("huggingface_hub.snapshot_download", _boom)
    result = runner.invoke(app, ["models", "download"])
    assert result.exit_code == 1
    # Clean exit (typer.Exit -> SystemExit), not an uncaught stack trace.
    assert isinstance(result.exception, SystemExit)
    assert "re-run `atta models download`" in _all_output(result)
