"""Bench report aggregation tests (TICKET-020).

Pure aggregation over synthetic run dicts — no models, no search. Verifies the
markdown table, the Spotlight baseline row, the mixed-index-config warning, and
the caption-comparison protocol section.
"""

from __future__ import annotations

import json

from atta import bench_report
from atta.bench_report import build_report, load_runs, write_report


def _run(
    label,
    arm,
    *,
    text_embed="BAAI/bge-m3",
    caption="mlx-community/Qwen2.5-VL-7B-Instruct-4bit",
    routes=("fts", "text_vec", "image_vec"),
    overall=(0.8, 0.6),
    object_=(1.0, 1.0),
):
    return {
        "label": label,
        "arm": arm,
        "config": {
            "arm": arm,
            "routes": list(routes),
            "models": {"text_embed": text_embed, "caption": caption},
        },
        "metrics": {
            "overall": {"n": 5, "recall_at_k": overall[0], "mrr": overall[1]},
            "by_type": {
                "object": {"n": 3, "recall_at_k": object_[0], "mrr": object_[1]},
                "style": {"n": 0, "recall_at_k": None, "mrr": None},
                "screenshot": {"n": 2, "recall_at_k": 0.5, "mrr": 0.4},
                "folder": {"n": 0, "recall_at_k": None, "mrr": None},
            },
        },
    }


def test_cell_formats_and_handles_missing():
    assert bench_report._cell({"recall_at_k": 0.8, "mrr": 0.6}) == "0.80 / 0.60"
    assert bench_report._cell({"recall_at_k": None, "mrr": None}) == "—"
    assert bench_report._cell(None) == "—"


def test_build_report_has_rows_types_and_spotlight():
    md = build_report([_run("jia", "jia"), _run("yi", "yi")], date="2026-06-14")
    assert "# Atta §10 Benchmark Report — 2026-06-14" in md
    assert "Recall@10" not in md or "Recall@10 / MRR" in md  # header phrasing
    # one row per run, plus the hand-fill Spotlight baseline
    assert "| jia |" in md
    assert "| yi |" in md
    assert "Spotlight (manual baseline)" in md
    # query-type columns present
    for col in ("object", "style", "screenshot", "folder", "Overall"):
        assert col in md
    # a filled cell and an empty-type dash
    assert "0.80 / 0.60" in md
    assert "—" in md
    # protocol section documents the §10 變因隔離 workflow
    assert "Caption-model comparison protocol" in md
    assert "index --force" in md


def test_build_report_warns_on_mixed_index_configs():
    runs = [
        _run("bge", "jia", text_embed="BAAI/bge-m3"),
        _run("e5", "jia", text_embed="intfloat/multilingual-e5-large"),
    ]
    md = build_report(runs, date="2026-06-14")
    assert "Mixed index configs" in md
    assert "bge-m3" in md and "multilingual-e5-large" in md


def test_build_report_no_warning_for_single_config():
    md = build_report([_run("a", "jia"), _run("b", "yi")], date="2026-06-14")
    assert "Mixed index configs" not in md


def test_build_report_empty():
    md = build_report([], date="2026-06-14")
    assert "No run files found" in md


def test_load_runs_skips_malformed(tmp_path):
    (tmp_path / "good.json").write_text(json.dumps(_run("jia", "jia")), encoding="utf-8")
    (tmp_path / "bad.json").write_text("{not valid json", encoding="utf-8")
    (tmp_path / "other.json").write_text(json.dumps({"unrelated": True}), encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignore me", encoding="utf-8")
    runs = load_runs(tmp_path)
    assert [r["label"] for r in runs] == ["jia"]
    assert runs[0]["_file"] == "good.json"


def test_load_runs_missing_dir(tmp_path):
    assert load_runs(tmp_path / "nope") == []


def test_write_report_path_and_content(tmp_path):
    path = write_report([_run("jia", "jia")], tmp_path / "reports", date="2026-06-14")
    assert path.name == "2026-06-14-report.md"
    assert path.exists()
    assert "Atta §10 Benchmark Report" in path.read_text(encoding="utf-8")
