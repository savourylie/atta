# [TICKET-020] Bench Ablations & Comparison Report

## Status
`pending`

## Dependencies
- Requires: #019 ✅

## Description
Completes the §10 benchmark plan: route ablations, model-swap hooks for the 變因隔離 protocol, and a markdown comparison report. The report is both the M1 go/no-go evidence and the raw material for the planned zh-Hant multimodal-retrieval write-up (§10 產出 — the benchmark doubles as content).

## Acceptance Criteria
- [ ] `atta bench --routes fts|text-vec|image-vec|all` ablates retrieval routes (each route alone, plus full RRF) and labels run files accordingly
- [ ] `--label <name>` names runs; `atta bench report` aggregates saved runs from `docs/bench/runs/` into a markdown table at `docs/bench/<date>-report.md` — Recall@10 / MRR rows by run, columns by query type, covering the §10 對照組 (甲 / 乙 / 甲+乙 / route ablations; the Spotlight manual baseline is a hand-filled row in the same table)
- [ ] Alt text-embedding flag wired through the registry override (e.g. `--text-embed multilingual-e5-large`, also 1024-d per §8) so embeddings can be compared with caption model fixed
- [ ] The caption-model comparison protocol is documented in the report header: pin embedding → swap caption model via the #007 registry override → `atta index --force` → re-bench under a new label (§10 變因隔離; re-captioning cost noted)

## Implementation Notes
- Files: extend `src/atta/bench.py` (+ report generation, possibly `src/atta/bench_report.py`), `tests/test_bench_report.py`
- Run JSON already carries label + config snapshot (#018) — report is a pure aggregation, no re-running
- Swapping the text-embedding model invalidates `asset_text_vec` (and e5 needs its `query:`/`passage:` prefixes — handle in the embeddings layer when the override is active); the report must warn when comparing runs whose index configs differ
- Keep the report plain markdown tables — it gets pasted into a blog draft

## Testing
- `uv run pytest tests/test_bench_report.py` (aggregate two synthetic run files)
- Manual: produce a report from two real labeled runs and read it
