# [TICKET-001] Project Scaffolding

## Status
`pending`

## Dependencies
- Requires: None

## Description
Bootstrap the `atta` Python project so every later ticket has a place to land. This is a greenfield repo (only `docs/PRD.md` exists). Sets up a uv-managed Python 3.12 package with a src layout, a typer-based CLI entry point stub, and quality tooling (ruff + pytest). Heavy ML dependencies (mlx-vlm, embeddings, pyobjc) are deliberately NOT added here — each lands in the ticket that uses it, keeping early iteration fast.

Per PRD §8 the pipeline and search layers are Python (MLX ecosystem); the CLI is the product's fallback entry point (F6), so it is wired from day one.

## Acceptance Criteria
- [ ] `uv sync` creates the venv and installs dev dependencies without error on Apple Silicon macOS
- [ ] `uv run atta --help` prints CLI help (typer app registered via `[project.scripts]` in pyproject.toml), showing the app name and version
- [ ] `uv run pytest` passes with at least one placeholder test, and `uv run ruff check .` passes clean
- [ ] `.gitignore` covers the venv, `__pycache__`, `*.db`/`*.db-wal`/`*.db-shm`, and local artifacts; README stub describes the project in one paragraph

## Implementation Notes
- Files: `pyproject.toml`, `src/atta/__init__.py`, `src/atta/cli.py`, `tests/test_smoke.py`, `.gitignore`, `README.md`
- Pin `requires-python = ">=3.12"`; use uv-managed CPython (python-build-standalone) — this matters later for SQLite version and `enable_load_extension` support (TICKET-002)
- CLI: typer; subcommands are added by later tickets (`init`, `watch`, `models`, `index`, `search`, …) — here only the app skeleton + `--version`
- Keep runtime deps minimal: `typer` only. Dev deps: `ruff`, `pytest`

## Testing
- `uv sync && uv run atta --help && uv run pytest && uv run ruff check .`
