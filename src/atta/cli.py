"""atta command-line interface.

The CLI is the product's fallback entry point (PRD F6) and the API surface the
Raycast extension shells out to. Subcommands (``init``, ``watch``, ``models``,
``index``, ``search``, ...) are registered by later tickets; this module only
provides the Typer app skeleton and ``--version``.
"""

from __future__ import annotations

import os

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


def _open_index():
    """Open an already-initialized atta.db, or raise AttaError telling the user to init.

    Used by every command that reads/writes the index (but not ``init`` itself,
    which creates it). Avoids a raw "no such table" traceback on a fresh machine.
    """
    from atta import db
    from atta.errors import AttaError

    path = db.resolve_db_path()
    if not path.exists():
        raise AttaError(f"no atta index at {path} — run `atta init` first.")
    conn = db.get_db(path)
    initialized = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='watched_folders'"
    ).fetchone()
    if initialized is None:
        conn.close()
        raise AttaError(f"atta index at {path} is not initialized — run `atta init` first.")
    return conn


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


# --- `atta watch ...` -------------------------------------------------------

watch_app = typer.Typer(
    name="watch",
    help="Manage the folders atta watches and indexes.",
    no_args_is_help=True,
)
app.add_typer(watch_app)


@watch_app.command("add")
def watch_add(path: str = typer.Argument(..., help="Folder to watch (e.g. ~/Pictures).")) -> None:
    """Add a folder to the watch list. Stored absolute, ~-expanded, resolved."""
    from atta import watch
    from atta.errors import AttaError

    try:
        conn = _open_index()
        try:
            folder = watch.add_watch(conn, path)
        finally:
            conn.close()
    except AttaError as exc:
        typer.secho(f"atta watch add: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Watching {folder}")


@watch_app.command("list")
def watch_list() -> None:
    """List watched folders."""
    from atta import watch
    from atta.errors import AttaError

    try:
        conn = _open_index()
        try:
            folders = watch.list_watches(conn)
        finally:
            conn.close()
    except AttaError as exc:
        typer.secho(f"atta watch list: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    if not folders:
        typer.echo("No watched folders. Add one with `atta watch add <path>`.")
        return
    for folder in folders:
        typer.echo(str(folder))


@watch_app.command("remove")
def watch_remove(
    path: str = typer.Argument(..., help="Folder to stop watching."),
) -> None:
    """Stop watching a folder. Already-indexed assets are retained."""
    from atta import watch
    from atta.errors import AttaError

    try:
        conn = _open_index()
        try:
            folder = watch.remove_watch(conn, path)
        finally:
            conn.close()
    except AttaError as exc:
        typer.secho(f"atta watch remove: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Stopped watching {folder}")


# --- `atta index` -----------------------------------------------------------


def _index_progress(seen: int, total: int, path: str) -> None:
    typer.echo(f"[{seen}/{total}] {path}", err=True)


def _run_index(force: bool) -> None:
    from atta import indexer
    from atta.errors import AttaError

    try:
        conn = _open_index()
    except AttaError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    try:
        summary = indexer.run_index(conn, force=force, progress=_index_progress)
    except AttaError as exc:
        typer.secho(f"atta index: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except KeyboardInterrupt:
        typer.secho(
            "\nInterrupted — DB is consistent; re-run `atta index` to resume.",
            fg=typer.colors.YELLOW,
            err=True,
        )
        raise typer.Exit(code=130) from None
    finally:
        conn.close()

    typer.echo(
        f"Indexed {summary.done} image(s), {summary.skipped} unchanged, "
        f"{summary.moved} moved, {summary.deleted} removed, "
        f"{summary.errors} error(s) across {summary.collections} folder(s)."
    )


@app.command()
def index(
    force: bool = typer.Option(
        False, "--force", help="Wipe derived data and reprocess everything (§4 全量重建)."
    ),
) -> None:
    """Scan watched folders and index new/changed images through the pipeline."""
    _run_index(force=force)


@app.command(hidden=True)
def reindex() -> None:
    """Alias for `atta index --force` (§4 全量重建)."""
    _run_index(force=True)


# --- `atta search` / `show` / `stats` ---------------------------------------


@app.command()
def search(
    query: str = typer.Argument(..., help="Search query (繁中 or English)."),
    limit: int = typer.Option(20, "--limit", help="Max image results."),
    json_output: bool = typer.Option(False, "--json", help="Emit the §7.3 JSON contract."),
) -> None:
    """Hybrid search (FTS + vectors) over the index.

    Warm path: if the daemon is up, query its socket with models already resident
    (sub-second, §7.2). Cold fallback: load models in-process (seconds). Output is
    byte-identical either way.
    """
    import json as _json

    from atta import output
    from atta import server as server_mod

    payload = server_mod.query(query, limit)  # warm daemon socket, or None
    if payload is None:
        payload = _search_in_process(query, limit)  # cold fallback (may exit on error)

    if json_output:
        # Only the JSON goes to stdout — keep it jq-parseable for Raycast.
        typer.echo(_json.dumps(payload, ensure_ascii=False))
    else:
        for line in output.format_search_payload(payload):
            typer.echo(line)


def _search_in_process(query: str, limit: int) -> dict:
    """Cold search path: load models, run search, return the §7.3 payload."""
    from atta import output, pipeline
    from atta import search as search_mod
    from atta.errors import AttaError

    try:
        conn = _open_index()
    except AttaError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    try:
        missing = pipeline.missing_models()
        if missing:
            typer.secho(
                f"models not downloaded: {', '.join(missing)} — run `atta models download`",
                fg=typer.colors.RED,
                err=True,
            )
            raise typer.Exit(code=1)
        results = search_mod.search(conn, query, image_limit=limit)
        return output.search_to_json(conn, results)
    finally:
        conn.close()


@app.command()
def show(asset_id: int = typer.Argument(..., help="Asset id (from search results).")) -> None:
    """Show full detail for one asset (caption, tags, OCR, path, status, error)."""
    from atta import output
    from atta.errors import AttaError

    try:
        conn = _open_index()
    except AttaError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    try:
        detail = output.asset_detail(conn, asset_id)
    finally:
        conn.close()

    if detail is None:
        typer.secho(f"no asset with id {asset_id}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    for line in output.format_asset_detail(detail):
        typer.echo(line)


@app.command()
def stats() -> None:
    """Show index health: asset counts by status, queue depth, collections, DB size."""
    from atta import output
    from atta.errors import AttaError

    try:
        conn = _open_index()
    except AttaError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    try:
        summary = output.gather_stats(conn)
    finally:
        conn.close()
    for line in output.format_stats(summary):
        typer.echo(line)


# --- `atta bench` — §10 retrieval-quality benchmark --------------------------


# Short aliases for the §10 alt text-embedding ablation (--text-embed). Anything
# not listed is passed through as a raw Hugging Face repo id.
_TEXT_EMBED_ALIASES = {
    "bge-m3": "BAAI/bge-m3",
    "multilingual-e5-large": "intfloat/multilingual-e5-large",
    "e5-large": "intfloat/multilingual-e5-large",
}


@app.command()
def bench(
    action: str = typer.Argument(
        None, help="Omit to run the benchmark, or `report` to aggregate saved runs."
    ),
    golden: str = typer.Option(
        "docs/bench/golden.yaml", "--golden", help="Golden-set YAML (PRD §10)."
    ),
    arm: str = typer.Option(
        "jia", "--arm", help="Benchmark arm: jia (路徑甲) | yi (路徑乙) | jia+yi (§10)."
    ),
    routes: str = typer.Option(
        "all", "--routes", help="Route ablation: all | fts | text-vec | image-vec (§10 變因隔離)."
    ),
    text_embed: str = typer.Option(
        "", "--text-embed", help="Override the text-embedding model (alias or repo id; §10)."
    ),
    label: str = typer.Option(
        "", "--label", help="Run label (defaults to arm[-routes]); recorded in the run file."
    ),
    limit: int = typer.Option(
        20, "--limit", help="Per-query retrieval depth (Recall@10 always uses the top 10)."
    ),
    out: str = typer.Option(
        "docs/bench/runs", "--out", help="Directory for per-run JSON result files."
    ),
    report_out: str = typer.Option(
        "docs/bench", "--report-out", help="Directory for the `report` markdown output."
    ),
) -> None:
    """Run the §10 benchmark (Recall@10 + MRR), or `atta bench report` to aggregate runs.

    Run mode is read-only — the index is never modified. It needs the embedding
    models (and the summarizer for `--arm yi|jia+yi`); run `atta models download`
    first. A summary table prints to the console and full per-query detail is
    saved under `--out`. `atta bench report` aggregates the saved runs into a
    markdown table under `--report-out` and touches neither the index nor models.
    """
    from atta import bench as bench_mod
    from atta.errors import AttaError

    if action == "report":
        from datetime import UTC, datetime

        from atta import bench_report

        runs = bench_report.load_runs(out)
        date = datetime.now(UTC).strftime("%Y-%m-%d")
        report_path = bench_report.write_report(runs, report_out, date=date)
        typer.echo(f"Aggregated {len(runs)} run(s) → {report_path}")
        return
    if action is not None:
        typer.secho(
            f"atta bench: unknown action {action!r}. Omit it to run, or pass `report`.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    from atta import pipeline
    from atta.models import registry

    if arm not in bench_mod.ARMS:
        typer.secho(
            f"atta bench: unknown --arm {arm!r}. Choose: {', '.join(bench_mod.ARMS)}.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)
    if routes not in bench_mod.ROUTE_CHOICES:
        choices = ", ".join(bench_mod.ROUTE_CHOICES)
        typer.secho(
            f"atta bench: unknown --routes {routes!r}. Choose: {choices}.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)
    label = label.strip() or (arm if routes == "all" else f"{arm}-{routes}")

    # §10 alt-embedding ablation: point the registry at a different text encoder for
    # this run. The index must already have been rebuilt with it (`atta index --force`).
    if text_embed.strip():
        repo = _TEXT_EMBED_ALIASES.get(text_embed.strip(), text_embed.strip())
        os.environ["ATTA_MODEL_TEXT_EMBED"] = repo

    try:
        cases = bench_mod.load_golden(golden)
    except AttaError as exc:
        typer.secho(f"atta bench: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    try:
        conn = _open_index()
    except AttaError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    try:
        missing = pipeline.missing_models()
        # 路徑乙 also needs the translation (summarizer) model.
        if arm in ("yi", "jia+yi") and not registry.is_downloaded(
            registry.effective_repo_id("summarizer")
        ):
            missing = [*missing, "summarizer"]
        if missing:
            typer.secho(
                f"models not downloaded: {', '.join(missing)} — run `atta models download`",
                fg=typer.colors.RED,
                err=True,
            )
            raise typer.Exit(code=1)
        run = bench_mod.run_bench(
            conn, cases, golden_path=golden, label=label, arm=arm, routes=routes, retrieve=limit
        )
    finally:
        conn.close()

    run_path = bench_mod.write_run(run, out)
    for line in bench_mod.format_summary(run):
        typer.echo(line)
    typer.echo("")
    typer.echo(f"Run saved: {run_path}")


# --- `atta daemon ...` — launchd-managed background indexer ------------------

daemon_app = typer.Typer(
    name="daemon",
    help="Manage the atta background indexer (launchd user agent).",
    no_args_is_help=True,
)
app.add_typer(daemon_app)


def _queue_depth() -> int | None:
    """Pending-job count for `daemon status`, or None if the index isn't ready."""
    from atta.errors import AttaError

    try:
        conn = _open_index()
    except AttaError:
        return None
    try:
        return conn.execute("SELECT COUNT(*) FROM jobs WHERE status='pending'").fetchone()[0]
    finally:
        conn.close()


@daemon_app.command("start")
def daemon_start() -> None:
    """Install + bootstrap the launchd agent so atta indexes in the background."""
    from atta import launchd

    result = launchd.start()
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        typer.secho(f"atta daemon start failed: {detail}", fg=typer.colors.RED, err=True)
        typer.secho(
            "(already running? `atta daemon stop` first, then start.)",
            fg=typer.colors.YELLOW,
            err=True,
        )
        raise typer.Exit(code=1)
    typer.echo(f"atta daemon started — launchd agent {launchd.LABEL}")
    typer.echo(f"Logs: {launchd.log_path()}")


@daemon_app.command("stop")
def daemon_stop() -> None:
    """Bootout (unload) the launchd agent."""
    from atta import launchd

    result = launchd.stop()
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        typer.secho(
            f"atta daemon stop: {detail or 'not running'}", fg=typer.colors.YELLOW, err=True
        )
        raise typer.Exit(code=1)
    typer.echo("atta daemon stopped")


@daemon_app.command("status")
def daemon_status() -> None:
    """Report whether the agent is running, its pid, and the queue depth."""
    from atta import launchd

    st = launchd.status()
    queue = _queue_depth()
    queue_str = "n/a (run `atta init`)" if queue is None else str(queue)
    if st["loaded"]:
        pid = st["pid"] if st["pid"] is not None else "?"
        typer.echo(f"atta daemon: running (state={st['state']}, pid={pid})")
    else:
        typer.echo("atta daemon: stopped")
    typer.echo(f"Queue depth: {queue_str} pending job(s)")


@daemon_app.command("run")
def daemon_run() -> None:
    """Run the daemon loop in the foreground with verbose logging (debug mode).

    This is also what the launchd agent invokes. Ctrl-C stops it cleanly.
    """
    from atta import daemon
    from atta.errors import AttaError

    try:
        daemon.run(foreground=True)
    except AttaError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc


# --- `atta ql` / `open` / `reveal` / `path` — F7 result actions --------------


def _resolve_asset_path(asset_id: int):
    """Return the on-disk Path for an asset, or raise AttaError (unknown id / missing file)."""
    from pathlib import Path

    from atta.errors import AttaError

    conn = _open_index()
    try:
        row = conn.execute("SELECT file_path FROM assets WHERE id = ?", (asset_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise AttaError(f"no asset with id {asset_id}")
    path = Path(row[0])
    if not path.exists():
        raise AttaError(f"file missing on disk (deleted/moved since indexing): {path}")
    return path


def _action_path(asset_id: int):
    """Resolve an asset's path, or print a clear error to stderr and exit 1."""
    from atta.errors import AttaError

    try:
        return _resolve_asset_path(asset_id)
    except AttaError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc


def _run_action(cmd: list[str], *, suppress_stderr: bool = False) -> None:
    import subprocess

    stderr = subprocess.DEVNULL if suppress_stderr else None
    try:
        subprocess.run(cmd, stderr=stderr, check=False)
    except FileNotFoundError as exc:
        typer.secho(f"command not found: {cmd[0]}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc


@app.command()
def ql(asset_id: int = typer.Argument(..., help="Asset id to preview.")) -> None:
    """Preview the asset in Quick Look (qlmanage -p)."""
    path = _action_path(asset_id)
    _run_action(["qlmanage", "-p", str(path)], suppress_stderr=True)


@app.command("open")
def open_asset(asset_id: int = typer.Argument(..., help="Asset id to open.")) -> None:
    """Open the asset in the default app (open)."""
    path = _action_path(asset_id)
    _run_action(["open", str(path)])


@app.command()
def reveal(asset_id: int = typer.Argument(..., help="Asset id to reveal in Finder.")) -> None:
    """Reveal the asset in Finder (open -R)."""
    path = _action_path(asset_id)
    _run_action(["open", "-R", str(path)])


@app.command()
def path(asset_id: int = typer.Argument(..., help="Asset id.")) -> None:
    """Print the asset's absolute path alone on stdout (pipe to pbcopy)."""
    asset_path = _action_path(asset_id)
    typer.echo(str(asset_path))


if __name__ == "__main__":
    app()
