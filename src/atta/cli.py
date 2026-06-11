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


if __name__ == "__main__":
    app()
