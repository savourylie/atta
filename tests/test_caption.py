"""Captioner tests (TICKET-007).

Fast tests stub the model seam (`atta.caption._generate`) so they run with no
weights and no MLX. The `slow` test loads the real Qwen2.5-VL model and is
skipped automatically when the weights aren't downloaded.
"""

from __future__ import annotations

import pytest
from PIL import Image

import atta.caption as cap
from atta.caption import Caption, Skipped, caption
from atta.models import registry


def _make_image(path, size=(96, 96)):
    Image.new("RGB", size, (120, 90, 60)).save(path, "PNG")
    return path


# --- pure JSON-extraction / parsing (no model) -----------------------------


def test_extract_json_plain():
    assert cap._extract_json('{"caption": "a cat", "tags": ["cat"]}') == {
        "caption": "a cat",
        "tags": ["cat"],
    }


def test_extract_json_with_code_fence_and_prose():
    raw = 'Sure!\n```json\n{"caption": "a dog", "tags": ["dog", "pet"]}\n```\nHope that helps'
    assert cap._extract_json(raw) == {"caption": "a dog", "tags": ["dog", "pet"]}


def test_extract_json_malformed_returns_none():
    assert cap._extract_json('{"caption": "oops') is None
    assert cap._extract_json("no json here") is None
    assert cap._extract_json("") is None


def test_parse_caption_valid():
    result = cap._parse_caption('{"caption": "black cat calendar logo", "tags": ["cat","logo"]}')
    assert isinstance(result, Caption)
    assert result.caption == "black cat calendar logo"
    assert result.tags == ["cat", "logo"]
    assert result.degraded is False


def test_parse_caption_missing_caption_is_none():
    assert cap._parse_caption('{"tags": ["x"]}') is None


def test_parse_caption_non_list_tags_become_empty():
    result = cap._parse_caption('{"caption": "x", "tags": "not-a-list"}')
    assert result is not None
    assert result.tags == []


def test_parse_caption_clamps_tags_to_ten():
    many = ", ".join(f'"t{i}"' for i in range(15))
    result = cap._parse_caption(f'{{"caption": "x", "tags": [{many}]}}')
    assert result is not None
    assert len(result.tags) == 10


# --- salvage of truncated JSON (text-heavy images overflow max_tokens) ------


def test_parse_caption_salvages_truncated_tags():
    # caption value closed, tags array cut off mid-list (real meme failure mode).
    raw = '{\n  "caption": "a joker meme about braces", "tags": ["joker", "batman"'
    result = cap._parse_caption(raw)
    assert result is not None
    assert result.caption == "a joker meme about braces"
    assert result.tags == ["joker", "batman"]
    assert result.degraded is True
    assert "{" not in result.caption and "caption" not in result.caption


def test_parse_caption_salvages_truncated_caption_value():
    # the caption string itself was cut off (no closing quote).
    raw = '{\n  "caption": "deadpool, captain america, iron man, comic book, captain'
    result = cap._parse_caption(raw)
    assert result is not None
    assert result.caption.startswith("deadpool, captain america")
    assert "{" not in result.caption and '"caption"' not in result.caption
    assert result.degraded is True


def test_salvage_returns_none_without_caption_field():
    assert cap._salvage_caption("total garbage, no json here") is None
    assert cap._salvage_caption('{"tags": ["a"]}') is None


# --- skip / retry / degrade (model seam stubbed) ---------------------------


def test_small_image_skipped_without_loading_model(tmp_path, monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("model must not be loaded for a sub-64px image")

    monkeypatch.setattr(cap, "_generate", _boom)
    small = _make_image(tmp_path / "tiny.png", size=(40, 40))
    result = caption(small)
    assert isinstance(result, Skipped)
    assert "too small" in result.reason
    assert "caption" not in cap.MANAGER.loaded_roles()  # nothing was loaded


def test_good_json_first_try(tmp_path, monkeypatch):
    monkeypatch.setattr(
        cap, "_generate", lambda repo, p: '{"caption": "a red square", "tags": ["red","square"]}'
    )
    result = caption(_make_image(tmp_path / "img.png"))
    assert isinstance(result, Caption)
    assert result.caption == "a red square"
    assert result.tags == ["red", "square"]
    assert result.degraded is False


def test_retry_then_success(tmp_path, monkeypatch):
    calls = []

    def _gen(repo, p):
        calls.append(1)
        return "garbage" if len(calls) == 1 else '{"caption": "ok", "tags": ["a","b"]}'

    monkeypatch.setattr(cap, "_generate", _gen)
    result = caption(_make_image(tmp_path / "img.png"))
    assert isinstance(result, Caption) and result.caption == "ok"
    assert len(calls) == 2  # retried exactly once


def test_degrade_after_retry(tmp_path, monkeypatch):
    calls = []

    def _gen(repo, p):
        calls.append(1)
        return "```\nthis is not json, just a black cat on a calendar\n```"

    monkeypatch.setattr(cap, "_generate", _gen)
    result = caption(_make_image(tmp_path / "img.png"))
    assert isinstance(result, Caption)
    assert result.degraded is True
    assert result.tags == []
    assert "black cat" in result.caption
    assert len(calls) == 2  # one retry, then degrade — never raises


def test_caption_uses_registry_override(tmp_path, monkeypatch):
    seen = {}

    def _gen(repo, p):
        seen["repo"] = repo
        return '{"caption": "x", "tags": ["x"]}'

    monkeypatch.setattr(cap, "_generate", _gen)
    monkeypatch.setenv("ATTA_MODEL_CAPTION", "some/other-vlm")
    caption(_make_image(tmp_path / "img.png"))
    assert seen["repo"] == "some/other-vlm"


# --- real model (slow; auto-skips without weights) -------------------------

_CAPTION_PRESENT = registry.is_downloaded(registry.effective_repo_id("caption"))


@pytest.mark.slow
@pytest.mark.skipif(not _CAPTION_PRESENT, reason="caption model weights not downloaded")
def test_real_caption_smoke(tmp_path):
    img = tmp_path / "scene.png"
    Image.new("RGB", (256, 256), (10, 10, 10)).save(img, "PNG")
    result = caption(img)
    assert isinstance(result, Caption)
    assert isinstance(result.caption, str) and result.caption
    assert isinstance(result.tags, list)
