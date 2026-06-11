# atta

**あった！— 找到了。** A local-first AI image asset search tool for macOS. Atta
watches your image folders (e.g. `~/Pictures`, `~/Downloads`), captions and OCRs
every picture with on-device models (MLX), and builds a disposable SQLite index
(FTS5 + sqlite-vec) so you can find any image by what's *in* it — a natural-language
query in Traditional Chinese or English, answered in under half a second. Nothing
is uploaded, no cloud APIs are called, and your original files are never moved,
renamed, or modified. The entry point is a Raycast extension (or the `atta` CLI as
fallback); if the index ever breaks, delete it and rebuild.

## Status

Pre-alpha / v0. Built ticket-by-ticket from [`docs/PRD.md`](docs/PRD.md); see
[`docs/tickets/INDEX.md`](docs/tickets/INDEX.md) for progress.

## Development

```bash
uv sync              # create the venv + install dev dependencies
uv run atta --help   # show the CLI
uv run pytest        # run the test suite
uv run ruff check .  # lint
```
