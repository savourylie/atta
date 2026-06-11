# [TICKET-015] Search CLI, `--json` Contract, `show`, `stats`

## Status
`pending`

## Dependencies
- Requires: #014 ✅

## Description
The user-facing query surface (PRD §7.3): `atta search` with human and JSON output, `atta show` for single-asset detail, and `atta stats` for index health. The `--json` schema is a hard contract — it is the API the Raycast extension (M3) consumes — so it must match §7.3 exactly from day one. This completes the CLI needed for the M0 acceptance run.

## Acceptance Criteria
- [ ] `uv run atta search "黑貓日曆 logo" --limit 20` prints ranked human-readable results (id, score, path, caption snippet); zh-Hant accepted as-is
- [ ] `--json` emits exactly the §7.3 schema: `{"images": [{"id", "path", "caption", "score", "collection": {"id", "title"}}], "collections": [{"id", "title", "summary", "path", "score"}]}` — `collections` is always present (an empty array pre-M2; a collection `title` may be `null` before summarization), output is `jq`-parseable, nothing extra on stdout
- [ ] `uv run atta show <asset_id>` prints caption, tags, OCR text, file path, collection, status, and error_msg (debugging surface for error rows)
- [ ] `uv run atta stats` prints: asset counts by status (done/pending/processing/error), queue depth from `jobs`, collection count (and how many summarized), DB file size

## Implementation Notes
- Files: CLI wiring in `src/atta/cli.py`, output formatting in `src/atta/output.py` (or inline), `tests/test_cli_search.py`
- All logs/progress to stderr so `--json` stdout stays clean for Raycast
- Scores: RRF scores are small floats; emit them raw (Raycast only sorts/displays) — document that they are not probabilities
- Unknown asset id → exit code 1 + clear stderr message
- `search` here is the cold in-process path (loads models per invocation, seconds) — the warm daemon socket path arrives in TICKET-027; do not promise §7.2 latency yet

## Testing
- `uv run pytest tests/test_cli_search.py` (subprocess the CLI against a seeded temp DB, `json.loads` the output, assert schema keys)
- Manual: `atta search "..." --json | jq .` against the Checkpoint-1 index
