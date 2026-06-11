# [TICKET-018] Bench Harness & Golden Set Format

## Status
`pending`

## Dependencies
- Requires: #017 ✅

## Description
`atta bench` (PRD §10): the measurement harness that decides the project's central open question (O2 — whether zh-Hant queries align well enough with English captions). Defines the golden-set file format and computes Recall@10 + MRR overall and per query type. M1 is benchmark-driven by design; this harness is also the raw material for the planned write-up (§10 產出).

## Acceptance Criteria
- [ ] Golden-set format documented + example file at `docs/bench/golden.example.yaml`: entries of `{query: <zh-Hant>, type: object|style|screenshot|folder, expected: [asset paths…]}` or `{…, expected_folder: <path>}` — multiple correct answers supported (§10)
- [ ] `uv run atta bench --golden docs/bench/golden.yaml` runs every query through the search module and reports Recall@10 and MRR, overall and broken down by the four §10 query types (物件/風格/截圖文字/資料夾級)
- [ ] Folder-level expectations score a hit if any returned image lies under the folder OR the collection itself ranks in top-3 collections — collection summaries don't exist until M2, so the any-asset rule keeps folder queries measurable at M1
- [ ] Results saved as a per-run JSON file under `docs/bench/runs/` with per-query detail (rank of first hit, hit ids, route provenance), plus a console summary table; the index itself is never modified (read-only)

## Implementation Notes
- Files: `src/atta/bench.py`, CLI wiring, `tests/test_bench.py` (metrics unit-tested on synthetic results), `docs/bench/golden.example.yaml`
- Golden set: Calvin's real library, real queries — explicitly no public datasets (§10); expected answers referenced by file path (stable across `--force` rebuilds, unlike asset ids)
- Recall@10 = fraction of queries with ≥1 expected hit in top 10; MRR over rank of first expected hit; document both formulas in module docstring
- Bench artifacts are deliverables (files), not system state — they don't violate §4's single-source rule, which governs runtime state
- Run files need a `label` + config snapshot (model ids, routes) so TICKET-020 can compare runs

## Testing
- `uv run pytest tests/test_bench.py`
- Manual: run against the example golden file (3–5 seed entries pointing at Checkpoint-2 fixtures) and read the table
