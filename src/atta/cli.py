"""atta command-line interface.

The CLI is the product's fallback entry point (PRD F6) and the API surface the
Raycast extension shells out to. Subcommands (``init``, ``watch``, ``models``,
``index``, ``search``, ...) are registered by later tickets; this module only
provides the Typer app skeleton and ``--version``.
"""

from __future__ import annotations

import typer

from atta import __version__

app = typer.Typer(
    name="atta",
    help="Local-first AI image asset search for macOS.",
    epilog=f"atta {__version__}",
    no_args_is_help=True,
    add_completion=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"atta {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        help="Show the atta version and exit.",
        callback=_version_callback,
        is_eager=True,
    ),
) -> None:
    """atta — find your images by what's in them, not what they're named."""


@app.command()
def init() -> None:
    """Create (or verify) the atta index database. Idempotent.

    Builds atta.db at $ATTA_DB (default
    ~/Library/Application Support/atta/atta.db). If the index ever breaks, the
    full recovery path is: rm atta.db* && atta init && atta index.
    """
    # Lazy imports keep `atta --help` from loading sqlite_vec (and, later,
    # heavier model deps in other commands).
    from atta import db
    from atta.schema import SCHEMA_VERSION, init_db

    path = db.resolve_db_path()
    existed = path.exists()
    try:
        conn = db.get_db(path)
    except db.AttaError as exc:
        typer.secho(f"atta init failed: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    try:
        init_db(conn)
    finally:
        conn.close()

    typer.echo(f"{'Verified' if existed else 'Created'} atta index: {path}")
    typer.echo(f"Schema version: {SCHEMA_VERSION}")


# --- `atta models ...` ------------------------------------------------------

models_app = typer.Typer(
    name="models",
    help="Manage atta's local model weights (download / status).",
    no_args_is_help=True,
)
app.add_typer(models_app)


def _human_size(num_bytes: int | None) -> str:
    if not num_bytes:
        return "-"
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f}{unit}" if unit != "B" else f"{int(size)}B"
        size /= 1024
    return f"{size:.1f}TB"


@models_app.command("download")
def models_download() -> None:
    """Prefetch all registered models into the local Hugging Face cache.

    Models already present are skipped. Expect several GB on first run — do it
    on good wifi.
    """
    from atta.errors import AttaError
    from atta.models import registry

    failed = False
    for spec in registry.all_specs():
        repo_id = registry.effective_repo_id(spec.role)
        if registry.is_downloaded(repo_id):
            typer.echo(f"✓ {spec.role:<12} {repo_id}  (already present)")
            continue
        typer.echo(f"↓ {spec.role:<12} {repo_id}  downloading …")
        try:
            registry.download(repo_id)
        except AttaError as exc:
            typer.secho(f"✗ {spec.role:<12} {exc}", fg=typer.colors.RED, err=True)
            failed = True
            continue
        typer.echo(f"✓ {spec.role:<12} {repo_id}  done")

    if failed:
        raise typer.Exit(code=1)


@models_app.command("status")
def models_status() -> None:
    """List each model role: repo id, downloaded?, on-disk size, cache path.

    Works fully offline — it only scans the local Hugging Face cache.
    """
    from atta.models import registry

    rows = registry.status_all()
    for row in rows:
        mark = "✓" if row.downloaded else "·"
        flag = "yes" if row.downloaded else "no"
        typer.echo(
            f"{mark} {row.role:<12} {row.repo_id:<48} {flag:<3} "
            f"{_human_size(row.size_bytes):>9}  {row.cache_path or ''}"
        )
    if any(not row.downloaded for row in rows):
        typer.echo("")
        typer.echo("Some models are not downloaded. Run `atta models download` to fetch them.")


if __name__ == "__main__":
    app()
