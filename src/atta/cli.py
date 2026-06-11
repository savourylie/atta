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


if __name__ == "__main__":
    app()
