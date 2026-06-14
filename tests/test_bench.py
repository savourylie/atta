"""Bench harness tests (TICKET-018).

The metrics, path/folder matching, golden loading, scoring, aggregation, and
run-file writing are all pure (no models, no DB) and exercised here on synthetic
results. The model- and DB-backed path (`evaluate_case` / `run_bench`) is thin
glue verified manually against a real index.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from atta import bench
from atta.bench import (
    CaseScore,
    GoldenCase,
    aggregate,
    load_golden,
    normalize_type,
    path_matches,
    score_case,
    under_folder,
    write_run,
)
from atta.errors import AttaError

REPO_ROOT = Path(__file__).resolve().parent.parent

# --- type normalization ----------------------------------------------------


def test_normalize_type_canonical_and_aliases():
    assert normalize_type("object") == "object"
    assert normalize_type("Style") == "style"
    assert normalize_type("screenshot_text") == "screenshot"  # draft golden alias
    assert normalize_type("截圖文字") == "screenshot"  # zh-Hant label
    assert normalize_type("資料夾級") == "folder"


def test_normalize_type_unknown_and_blank():
    assert normalize_type("weird") == "weird"  # echoed back, not rejected
    assert normalize_type("  ") == "unspecified"
    assert normalize_type(None) == "unspecified"


# --- path matching ---------------------------------------------------------


def test_path_matches_basename_suffix_and_full():
    full = "/Users/x/Pictures/refs/cat_logo.png"
    assert path_matches(full, "cat_logo.png")  # bare basename
    assert path_matches(full, "refs/cat_logo.png")  # trailing segment
    assert path_matches(full, full)  # full path
    assert not path_matches(full, "dog_logo.png")
    assert not path_matches(full, "other/cat_logo.png")  # wrong segment
    assert not path_matches(full, "")


def test_path_matches_no_partial_filename():
    # "logo.png" must not match a different file ending in the same characters.
    assert not path_matches("/a/b/catlogo.png", "logo.png")


def test_under_folder():
    assert under_folder("/Users/x/refs/jrpg/001.png", "/Users/x/refs/jrpg")
    # recursive + trailing slash on the folder
    assert under_folder("/Users/x/refs/jrpg/sub/001.png", "/Users/x/refs/jrpg/")
    assert not under_folder("/Users/x/refs/other/001.png", "/Users/x/refs/jrpg")
    # the folder itself isn't "under" itself
    assert not under_folder("/Users/x/refs/jrpg", "/Users/x/refs/jrpg")
    # a sibling folder sharing a name prefix must not count
    assert not under_folder("/Users/x/refs/jrpg2/001.png", "/Users/x/refs/jrpg")


# --- golden loading & validation -------------------------------------------


def _write(tmp_path, text):
    p = tmp_path / "golden.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_load_golden_image_and_folder(tmp_path):
    cases = load_golden(
        _write(
            tmp_path,
            """
cases:
  - id: 1
    query: "紅色的圓形"
    type: object
    expected: [a.png, b.png]
  - query: "參考包"
    type: folder
    expected_folder: ~/refs/jrpg
""",
        )
    )
    assert len(cases) == 2
    assert cases[0].mode == "image"
    assert cases[0].expected == ["a.png", "b.png"]
    assert cases[0].type == "object"
    assert cases[1].mode == "folder"
    assert cases[1].expected_folder == "~/refs/jrpg"
    assert cases[1].id == 2  # fell back to 1-based index


def test_load_golden_missing_file(tmp_path):
    with pytest.raises(AttaError, match="not found"):
        load_golden(tmp_path / "nope.yaml")


def test_load_golden_empty_cases(tmp_path):
    with pytest.raises(AttaError, match="no cases"):
        load_golden(_write(tmp_path, "cases: []\n"))


def test_load_golden_missing_top_level(tmp_path):
    with pytest.raises(AttaError, match="cases:"):
        load_golden(_write(tmp_path, "something: else\n"))


def test_load_golden_case_without_query(tmp_path):
    with pytest.raises(AttaError, match="missing 'query'"):
        load_golden(_write(tmp_path, "cases:\n  - type: object\n    expected: [a.png]\n"))


def test_load_golden_case_without_expectation(tmp_path):
    with pytest.raises(AttaError, match="expected"):
        load_golden(_write(tmp_path, "cases:\n  - query: q\n    type: object\n"))


def test_load_golden_accepts_existing_draft_schema(tmp_path):
    # The TICKET-017 draft uses `en:` extras and `screenshot_text` — must load.
    cases = load_golden(
        _write(
            tmp_path,
            """
cases:
  - id: 8
    query: "出口的標誌 EXIT"
    en: "an EXIT sign"
    type: screenshot_text
    expected: [001_green_rectangle.png]
""",
        )
    )
    assert cases[0].type == "screenshot"
    assert cases[0].mode == "image"


# --- scoring (image mode) --------------------------------------------------


def _img_case(expected, type_="object"):
    return GoldenCase(id=1, query="q", type=type_, type_raw=type_, mode="image", expected=expected)


def test_score_image_hit_at_rank_1():
    case = _img_case(["b.png"])
    ranked = [(10, "/x/b.png"), (11, "/x/c.png")]
    s = score_case(case, ranked, [], k=10)
    assert s.first_hit_rank == 1
    assert s.recall == 1
    assert s.rr == pytest.approx(1.0)
    assert s.hit_ids == [10]
    assert s.expected_matched == ["b.png"]


def test_score_image_hit_below_cutoff_counts_for_mrr_not_recall():
    case = _img_case(["target.png"])
    ranked = [(i, f"/x/f{i}.png") for i in range(1, 12)] + [(99, "/x/target.png")]  # rank 12
    s = score_case(case, ranked, [], k=10)
    assert s.first_hit_rank == 12
    assert s.recall == 0  # outside top-10
    assert s.rr == pytest.approx(1 / 12)  # but still contributes to MRR


def test_score_image_miss():
    s = score_case(_img_case(["target.png"]), [(1, "/x/a.png")], [], k=10)
    assert s.first_hit_rank is None
    assert s.recall == 0
    assert s.rr == 0.0
    assert s.hit_ids == []


def test_score_image_multiple_expected_any_counts():
    case = _img_case(["a.png", "b.png"])
    s = score_case(case, [(1, "/x/z.png"), (2, "/x/b.png")], [], k=10)
    assert s.first_hit_rank == 2
    assert s.recall == 1


# --- scoring (folder mode) -------------------------------------------------


def _folder_case(folder):
    return GoldenCase(
        id=1, query="q", type="folder", type_raw="folder", mode="folder", expected_folder=folder
    )


def test_score_folder_hit_via_image_under_folder():
    case = _folder_case("/refs/jrpg")
    ranked = [(1, "/refs/other/a.png"), (2, "/refs/jrpg/b.png")]
    s = score_case(case, ranked, [], k=10)
    assert s.first_hit_rank == 2
    assert s.recall == 1
    assert s.rr == pytest.approx(1 / 2)
    assert s.hit_ids == [2]


def test_score_folder_hit_via_collection_top3_even_without_image():
    case = _folder_case("/refs/jrpg")
    ranked_assets = [(1, "/refs/other/a.png")]  # no image under the folder
    ranked_collections = [(7, "/refs/jrpg")]  # but the collection itself is returned
    s = score_case(case, ranked_assets, ranked_collections, k=10)
    assert s.first_hit_rank is None
    assert s.collection_rank == 1
    assert s.recall == 1
    assert s.rr == pytest.approx(1.0)  # falls back to collection rank


def test_score_folder_miss():
    s = score_case(
        _folder_case("/refs/jrpg"), [(1, "/refs/other/a.png")], [(7, "/refs/other")], k=10
    )
    assert s.recall == 0
    assert s.rr == 0.0


# --- aggregation -----------------------------------------------------------


def _score(type_, recall, rr):
    return CaseScore(
        type=type_,
        mode="image",
        first_hit_rank=1 if recall else None,
        collection_rank=None,
        recall=recall,
        rr=rr,
        hit_ids=[],
        expected_matched=[],
        n_returned=0,
    )


def test_aggregate_overall_and_by_type():
    scores = [
        _score("object", 1, 1.0),
        _score("object", 0, 0.0),
        _score("style", 1, 0.5),
    ]
    agg = aggregate(scores, k=10)
    assert agg["overall"]["n"] == 3
    assert agg["overall"]["recall_at_k"] == pytest.approx(2 / 3)
    assert agg["overall"]["mrr"] == pytest.approx(1.5 / 3)
    assert agg["by_type"]["object"]["recall_at_k"] == pytest.approx(0.5)
    assert agg["by_type"]["style"]["mrr"] == pytest.approx(0.5)


def test_aggregate_canonical_types_always_present_even_if_empty():
    agg = aggregate([_score("object", 1, 1.0)], k=10)
    for t in ("object", "style", "screenshot", "folder"):
        assert t in agg["by_type"]
    assert agg["by_type"]["folder"]["n"] == 0
    assert agg["by_type"]["folder"]["recall_at_k"] is None


def test_aggregate_empty():
    agg = aggregate([], k=10)
    assert agg["overall"] == {"n": 0, "recall_at_k": None, "mrr": None}


# --- run-file writing ------------------------------------------------------


def test_write_run_filename_and_payload(tmp_path):
    run = {
        "label": "Path 甲 demo",
        "created_at": datetime(2026, 6, 14, 9, 30, 5, tzinfo=UTC).isoformat(),
        "golden": "docs/bench/golden.yaml",
        "config": {"recall_k": 10},
        "metrics": {"overall": {"n": 0, "recall_at_k": None, "mrr": None}, "by_type": {}},
        "cases": [],
    }
    path = write_run(run, tmp_path / "runs")
    assert path.name == "20260614T093005-path-demo.json"  # zh-Hant stripped from slug
    assert path.exists()
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded["label"] == "Path 甲 demo"
    assert loaded["created_at"] == run["created_at"]


def test_format_summary_renders_table():
    run = {
        "label": "demo",
        "created_at": "2026-06-14T09:30:05+00:00",
        "golden": "g.yaml",
        "config": {
            "models": {"caption": "C", "text_embed": "T", "image_embed": "I"},
            "routes": ["fts", "text_vec", "image_vec"],
            "rrf_k": 60,
            "recall_k": 10,
        },
        "metrics": {
            "overall": {"n": 1, "recall_at_k": 1.0, "mrr": 1.0},
            "by_type": {
                "object": {"n": 1, "recall_at_k": 1.0, "mrr": 1.0},
                "folder": {"n": 0, "recall_at_k": None, "mrr": None},
            },
        },
    }
    text = "\n".join(bench.format_summary(run))
    assert "Recall@10" in text
    assert "object" in text
    assert "overall" in text
    assert "-" in text  # empty folder row renders a dash, not a crash


# --- route ablation (pure) -------------------------------------------------


def test_filter_routes_keeps_only_selected():
    routes = {
        "fts": [(1, 1)],
        "text_vec": [(2, 1)],
        "image_vec": [(3, 1)],
        "fts(yi)": [(4, 1)],  # yi-suffixed routes match on their base name
    }
    assert set(bench._filter_routes(routes, "all")) == set(routes)
    assert set(bench._filter_routes(routes, "fts")) == {"fts", "fts(yi)"}
    assert set(bench._filter_routes(routes, "text-vec")) == {"text_vec"}
    assert set(bench._filter_routes(routes, "image-vec")) == {"image_vec"}


def test_effective_routes():
    assert bench._effective_routes("all") == ["fts", "text_vec", "image_vec"]
    assert bench._effective_routes("fts") == ["fts"]
    assert bench._effective_routes("image-vec") == ["image_vec"]


def test_example_golden_file_is_valid():
    # The shipped reference file must parse under the finalized schema.
    cases = load_golden(REPO_ROOT / "docs/bench/golden.example.yaml")
    assert len(cases) >= 3
    assert any(c.mode == "folder" for c in cases)
    assert {c.type for c in cases} <= {"object", "style", "screenshot", "folder", "unspecified"}
