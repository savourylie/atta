"""Query-translation + bench-arm tests (TICKET-019).

The arm plumbing (`bench._arm_detailed`) and the output cleaner (`translate._clean`)
are pure and tested here with a mocked translator + mocked search — no model
weights. One `slow` test exercises the real summarizer model on a few queries.
"""

from __future__ import annotations

import pytest

from atta import bench, search, translate
from atta.models import registry

# --- output cleaning (pure) ------------------------------------------------


def test_clean_strips_label_and_quotes():
    assert translate._clean('Translation: "black cat logo"') == "black cat logo"
    assert translate._clean("English: a red car") == "a red car"
    assert translate._clean("'a mountain'") == "a mountain"


def test_clean_takes_first_nonempty_line():
    assert translate._clean("\n  black cat  \n(some note)") == "black cat"


def test_clean_empty():
    assert translate._clean("") == ""
    assert translate._clean("\n  \n") == ""


def test_translate_query_blank_returns_input():
    assert translate.translate_query("") == ""
    assert translate.translate_query("   ") == "   "


def test_translate_query_falls_back_to_original_on_error(monkeypatch):
    def boom(_repo, _query):
        raise RuntimeError("model exploded")

    monkeypatch.setattr(translate, "_generate", boom)
    # Failure must degrade to the original query, never abort a bench run.
    assert translate.translate_query("黑貓") == "黑貓"


# --- bench arm plumbing (mocked translator + mocked search) ----------------


def _detailed(images, asset_routes):
    return search.DetailedSearch(
        results=search.SearchResults(images=images, collections=[]),
        asset_routes=asset_routes,
        collection_routes={},
    )


def _case(query="黑貓"):
    return bench.GoldenCase(
        id=1, query=query, type="object", type_raw="object", mode="image", expected=["x.png"]
    )


def test_arm_jia_uses_raw_query_and_never_translates(monkeypatch):
    translated_called = {"hit": False}

    def fake_sd(_conn, query, image_limit=None, collection_limit=None):
        assert query == "黑貓"  # 甲 searches the original query
        return _detailed([(1, 0.9)], {"fts": [(1, 1)]})

    def boom(_text):
        translated_called["hit"] = True
        return "should not be used"

    monkeypatch.setattr(search, "search_detailed", fake_sd)
    monkeypatch.setattr(translate, "translate_query", boom)

    asset_routes, _collection_routes, translated = bench._gather_arm_routes(
        None, _case(), "jia", retrieve=20
    )
    assert translated is None
    assert translated_called["hit"] is False
    assert set(asset_routes) == {"fts"}


def test_arm_yi_searches_the_translated_query(monkeypatch):
    seen = {}

    def fake_sd(_conn, query, image_limit=None, collection_limit=None):
        seen["query"] = query
        return _detailed([(2, 0.9)], {"fts": [(2, 1)]})

    monkeypatch.setattr(search, "search_detailed", fake_sd)
    monkeypatch.setattr(translate, "translate_query", lambda _t: "black cat")

    asset_routes, _collection_routes, translated = bench._gather_arm_routes(
        None, _case(), "yi", retrieve=20
    )
    assert seen["query"] == "black cat"  # searched the translation, not the original
    assert translated == "black cat"
    assert asset_routes["fts"] == [(2, 1)]


def test_arm_jia_yi_merges_and_fuses_both_query_forms(monkeypatch):
    def fake_sd(_conn, query, image_limit=None, collection_limit=None):
        if query == "黑貓":  # 甲: original query surfaces asset 1
            return _detailed(
                [(1, 0.9)], {"fts": [(1, 1)], "text_vec": [(1, 1)], "image_vec": [(1, 1)]}
            )
        return _detailed(  # 乙: translated query surfaces asset 2
            [(2, 0.9)], {"fts": [(2, 1)], "text_vec": [(2, 1)], "image_vec": [(2, 1)]}
        )

    monkeypatch.setattr(search, "search_detailed", fake_sd)
    monkeypatch.setattr(translate, "translate_query", lambda _t: "black cat")

    asset_routes, _collection_routes, translated = bench._gather_arm_routes(
        None, _case(), "jia+yi", retrieve=20
    )
    assert translated == "black cat"
    # yi routes are suffixed so provenance distinguishes the two query forms.
    assert set(asset_routes) == {
        "fts",
        "text_vec",
        "image_vec",
        "fts(yi)",
        "text_vec(yi)",
        "image_vec(yi)",
    }
    # fusing the merged routes surfaces candidates from both query forms.
    fused_ids = {i for i, _ in search.rrf_fuse(list(asset_routes.values()))}
    assert fused_ids == {1, 2}


def test_run_bench_rejects_unknown_arm():
    with pytest.raises(Exception, match="unknown bench arm"):
        bench.run_bench(None, [], golden_path="g.yaml", label="x", arm="bogus")


# --- real model (slow) -----------------------------------------------------

_READY = registry.is_downloaded(registry.effective_repo_id("summarizer"))
slow_models = pytest.mark.skipif(not _READY, reason="summarizer weights not downloaded")


@pytest.mark.slow
@slow_models
def test_translate_real_model_zh_hant_to_english():
    for zh in ("黑貓日曆", "紅色的汽車", "一座覆蓋著雪的山"):
        out = translate.translate_query(zh)
        assert out and out.strip(), f"empty translation for {zh!r}"
        assert out != zh, f"query {zh!r} was not translated"
        # the output should contain ASCII letters (i.e. English)
        assert any(c.isascii() and c.isalpha() for c in out), f"no English in {out!r}"
