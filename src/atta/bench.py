"""`atta bench` — the PRD §10 retrieval-quality harness.

This is the measurement tool that decides the project's central open question
(O2): do zh-Hant queries align well enough with English captions to be useful?
M1 is benchmark-driven by design (PRD §9), and these run files are also the raw
material for the planned write-up (§10 產出).

It runs every golden-set query through the real search module (read-only — the
index is never modified) and reports two metrics, overall and per query type:

* **Recall@10** — fraction of queries with at least one expected hit in the top
  10 results.  ``recall = 1`` for a query iff its first expected hit lands at
  rank ≤ 10, else 0; the overall figure is the mean over queries.
* **MRR** — mean reciprocal rank: ``1 / rank_of_first_expected_hit`` per query
  (0 if no expected hit is retrieved at all), averaged over queries.

Golden-set format (see ``docs/bench/golden.example.yaml``)::

    cases:
      - query: "黑貓日曆 logo"      # the zh-Hant (or English) query
        type: object               # object | style | screenshot | folder (§10 四類)
        expected: [cat_logo.png]   # image paths — multiple correct answers OK (§10 正解可多張)
      - query: "JRPG 角色設定參考"
        type: folder
        expected_folder: ~/refs/jrpg   # folder-level expectation (see below)

Expected images are referenced **by file path** — basename, any path suffix, or
the full absolute path all match — because paths are stable across ``atta index
--force`` rebuilds, unlike asset ids.

Folder-level expectations (``expected_folder``) score a hit if *any* returned
image lies under the folder (top-10) **or** the folder's collection ranks in the
top-3 collections.  Collection summaries don't exist until M2, so at M1 the
any-asset rule is what keeps folder queries measurable.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePath

import yaml

from atta import search as _search
from atta.errors import AttaError
from atta.models import registry
from atta.schema import get_meta

# Recall@K cutoff (PRD §10 specifies Recall@10) and the per-query retrieval pool
# depth (deeper than K so MRR has room and folder/any-asset hits below 10 are
# still recorded in the run file for inspection).
DEFAULT_RECALL_K = 10
DEFAULT_RETRIEVE = 20

# §10 comparison arms. 甲 (jia) = multilingual search on the raw query (production
# behavior); 乙 (yi) = translate to English first; 甲+乙 = both, fused.
ARMS = ("jia", "yi", "jia+yi")
DEFAULT_ARM = "jia"

# The four §10 query types, in report order. Aliases (incl. the zh-Hant labels
# and the draft golden set's ``screenshot_text``) normalize onto these.
CANONICAL_TYPES = ("object", "style", "screenshot", "folder")
_TYPE_ALIASES: dict[str, str] = {
    "object": "object",
    "物件": "object",
    "物件描述": "object",
    "style": "style",
    "風格": "style",
    "風格描述": "style",
    "screenshot": "screenshot",
    "screenshot_text": "screenshot",
    "ocr": "screenshot",
    "截圖": "screenshot",
    "截圖文字": "screenshot",
    "folder": "folder",
    "collection": "folder",
    "資料夾": "folder",
    "資料夾級": "folder",
    "資料夾級查詢": "folder",
}

# Routes fused for image retrieval (recorded in the run config for TICKET-020).
ASSET_ROUTES = ("fts", "text_vec", "image_vec")

# Route-ablation choices (§10 變因隔離): each route alone vs. the full RRF fusion.
# CLI uses hyphenated names; internal route keys use underscores.
ROUTE_ALL = "all"
ROUTE_CHOICES = ("all", "fts", "text-vec", "image-vec")
_ROUTE_INTERNAL = {"fts": "fts", "text-vec": "text_vec", "image-vec": "image_vec"}


def normalize_type(raw: object) -> str:
    """Map a free-form ``type`` onto a canonical §10 type, else echo it back.

    Unknown types are kept verbatim (and simply get their own row in the per-type
    table) rather than rejected — the harness stays tolerant of hand-written
    golden files.  Missing/blank type becomes ``"unspecified"``.
    """
    if raw is None:
        return "unspecified"
    key = str(raw).strip()
    if not key:
        return "unspecified"
    return _TYPE_ALIASES.get(key.lower()) or _TYPE_ALIASES.get(key) or key


# --- path matching ---------------------------------------------------------


def path_matches(asset_path: str, expected: str) -> bool:
    """True if ``expected`` identifies ``asset_path``.

    ``expected`` may be a bare basename (``cat.png``), any trailing path segment
    (``refs/cat.png``), or the full absolute path — all match. ``~`` is expanded.
    """
    expected = os.path.expanduser(expected.strip())
    if not expected:
        return False
    if asset_path == expected:
        return True
    a_parts = PurePath(asset_path).parts
    e_parts = PurePath(expected).parts
    if not e_parts or len(e_parts) > len(a_parts):
        return False
    return a_parts[-len(e_parts) :] == e_parts


def _norm_folder(path: str) -> str:
    return os.path.abspath(os.path.expanduser(path.strip())).rstrip(os.sep)


def under_folder(asset_path: str, folder: str) -> bool:
    """True if ``asset_path`` is a file strictly inside ``folder`` (recursively)."""
    if not folder:
        return False
    root = _norm_folder(folder)
    return os.path.abspath(asset_path).startswith(root + os.sep)


def _same_folder(a: str, b: str) -> bool:
    return bool(a) and bool(b) and _norm_folder(a) == _norm_folder(b)


# --- golden-set loading ----------------------------------------------------


@dataclass(frozen=True)
class GoldenCase:
    """One validated golden-set entry."""

    id: object  # user-supplied id or 1-based index — opaque label, kept for the report
    query: str
    type: str  # normalized (§10 canonical when recognized)
    type_raw: object
    mode: str  # "image" (expected paths) or "folder" (expected_folder)
    expected: list[str] = field(default_factory=list)
    expected_folder: str | None = None


def load_golden(path: str | Path) -> list[GoldenCase]:
    """Parse + validate a golden-set YAML file into :class:`GoldenCase` records.

    Raises :class:`AttaError` (not a raw traceback) on a missing file, malformed
    YAML, an empty case list, or a case missing ``query``/expectations.
    """
    p = Path(path).expanduser()
    if not p.exists():
        raise AttaError(f"golden set not found: {p}")
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise AttaError(f"could not parse golden set {p}: {exc}") from exc
    if not isinstance(raw, dict) or "cases" not in raw:
        raise AttaError(f"golden set {p} must have a top-level 'cases:' list")
    cases_raw = raw["cases"]
    if not isinstance(cases_raw, list) or not cases_raw:
        raise AttaError(f"golden set {p} has no cases")
    return [_normalize_case(c, i) for i, c in enumerate(cases_raw)]


def _normalize_case(case: object, index: int) -> GoldenCase:
    fallback_id = index + 1
    if not isinstance(case, dict):
        raise AttaError(f"golden case #{fallback_id}: each case must be a mapping")
    case_id = case.get("id", fallback_id)
    where = f"golden case #{case_id}"

    query = case.get("query")
    if query is None or not str(query).strip():
        raise AttaError(f"{where}: missing 'query'")

    folder_raw = case.get("expected_folder")
    has_folder = folder_raw is not None and str(folder_raw).strip() != ""

    expected_raw = case.get("expected") or []
    if not isinstance(expected_raw, list):
        raise AttaError(f"{where}: 'expected' must be a list of image paths")
    expected = [str(e).strip() for e in expected_raw if str(e).strip()]

    if has_folder:
        mode = "folder"
        expected_folder: str | None = str(folder_raw).strip()
        expected = []  # folder mode is evaluated against the folder, not paths
    else:
        if not expected:
            raise AttaError(
                f"{where}: needs a non-empty 'expected' (image paths) or an 'expected_folder'"
            )
        mode = "image"
        expected_folder = None

    return GoldenCase(
        id=case_id,
        query=str(query).strip(),
        type=normalize_type(case.get("type")),
        type_raw=case.get("type"),
        mode=mode,
        expected=expected,
        expected_folder=expected_folder,
    )


# --- scoring (pure — unit-tested without models) ---------------------------


@dataclass(frozen=True)
class CaseScore:
    """The scored outcome of one query against one ranked result list."""

    type: str
    mode: str
    first_hit_rank: int | None  # 1-based rank of the first expected hit (image scale)
    collection_rank: int | None  # folder mode: rank of the matching collection, else None
    recall: int  # 0/1 — at least one expected hit within the Recall@K cutoff
    rr: float  # reciprocal rank (0.0 if no hit retrieved)
    hit_ids: list[int]  # asset ids in the pool that matched an expectation
    expected_matched: list[str]  # which 'expected' entries were matched (image mode)
    n_returned: int


def score_case(
    case: GoldenCase,
    ranked_assets: list[tuple[int, str]],
    ranked_collections: list[tuple[int, str]],
    *,
    k: int = DEFAULT_RECALL_K,
) -> CaseScore:
    """Score one case against a best-first result list. Pure; no DB or models.

    ``ranked_assets`` is ``[(asset_id, file_path)]`` best-first (the full pool);
    ``ranked_collections`` is ``[(collection_id, folder_path)]`` (top-3).
    """
    if case.mode == "folder":
        return _score_folder(case, ranked_assets, ranked_collections, k)
    return _score_image(case, ranked_assets, k)


def _score_image(case: GoldenCase, ranked_assets: list[tuple[int, str]], k: int) -> CaseScore:
    hit_ids: list[int] = []
    matched: set[str] = set()
    first_hit_rank: int | None = None
    for rank, (asset_id, path) in enumerate(ranked_assets, start=1):
        hits = [e for e in case.expected if path_matches(path, e)]
        if hits:
            hit_ids.append(asset_id)
            matched.update(hits)
            if first_hit_rank is None:
                first_hit_rank = rank
    recall = 1 if (first_hit_rank is not None and first_hit_rank <= k) else 0
    rr = 1.0 / first_hit_rank if first_hit_rank is not None else 0.0
    return CaseScore(
        type=case.type,
        mode=case.mode,
        first_hit_rank=first_hit_rank,
        collection_rank=None,
        recall=recall,
        rr=rr,
        hit_ids=hit_ids,
        expected_matched=sorted(matched),
        n_returned=len(ranked_assets),
    )


def _score_folder(
    case: GoldenCase,
    ranked_assets: list[tuple[int, str]],
    ranked_collections: list[tuple[int, str]],
    k: int,
) -> CaseScore:
    folder = case.expected_folder or ""
    hit_ids: list[int] = []
    first_hit_rank: int | None = None
    for rank, (asset_id, path) in enumerate(ranked_assets, start=1):
        if under_folder(path, folder):
            hit_ids.append(asset_id)
            if first_hit_rank is None:
                first_hit_rank = rank

    collection_rank: int | None = None
    for crank, (_cid, cfolder) in enumerate(ranked_collections, start=1):
        if _same_folder(cfolder, folder):
            collection_rank = crank
            break

    image_hit = first_hit_rank is not None and first_hit_rank <= k
    recall = 1 if (image_hit or collection_rank is not None) else 0
    # RR uses the image rank when an image hit exists; otherwise it falls back to
    # the collection rank (folder hits can come from either side per §10).
    if first_hit_rank is not None:
        rr = 1.0 / first_hit_rank
    elif collection_rank is not None:
        rr = 1.0 / collection_rank
    else:
        rr = 0.0
    return CaseScore(
        type=case.type,
        mode=case.mode,
        first_hit_rank=first_hit_rank,
        collection_rank=collection_rank,
        recall=recall,
        rr=rr,
        hit_ids=hit_ids,
        expected_matched=[],
        n_returned=len(ranked_assets),
    )


# --- aggregation -----------------------------------------------------------


def _metric_block(scores: list[CaseScore]) -> dict:
    n = len(scores)
    if n == 0:
        return {"n": 0, "recall_at_k": None, "mrr": None}
    return {
        "n": n,
        "recall_at_k": sum(s.recall for s in scores) / n,
        "mrr": sum(s.rr for s in scores) / n,
    }


def aggregate(scores: list[CaseScore], k: int = DEFAULT_RECALL_K) -> dict:
    """Overall + per-type Recall@K and MRR. Canonical §10 types always appear."""
    extra = sorted({s.type for s in scores} - set(CANONICAL_TYPES))
    by_type: dict[str, dict] = {}
    for t in (*CANONICAL_TYPES, *extra):
        items = [s for s in scores if s.type == t]
        if items or t in CANONICAL_TYPES:
            by_type[t] = _metric_block(items)
    return {"k": k, "overall": _metric_block(scores), "by_type": by_type}


# --- evaluation (wires search + DB) ----------------------------------------


def _fetch_map(conn, table: str, id_col: str, value_col: str, ids: list[int]) -> dict[int, str]:
    """``{id: value}`` for the given ids from ``table`` (id_col/value_col are constants)."""
    if not ids:
        return {}
    placeholders = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT {id_col}, {value_col} FROM {table} WHERE {id_col} IN ({placeholders})", ids
    ).fetchall()
    return {row[0]: row[1] for row in rows}


def _base_route(name: str) -> str:
    """Strip the ``(yi)`` provenance suffix to get the underlying route name."""
    return name[:-4] if name.endswith("(yi)") else name


def _filter_routes(routes: dict, selected: str) -> dict:
    """Keep only the routes for the selected ablation (``all`` keeps everything)."""
    if selected == ROUTE_ALL:
        return routes
    internal = _ROUTE_INTERNAL[selected]
    return {name: ranking for name, ranking in routes.items() if _base_route(name) == internal}


def _gather_arm_routes(conn, case: GoldenCase, arm: str, *, retrieve: int):
    """Collect the raw per-route candidate pools for an arm (unfused).

    Returns ``(asset_routes, collection_routes, translated)``. ``translated`` is
    the 乙 English query (``None`` for 甲). For ``jia+yi`` both query forms' routes
    are merged; yi routes get a ``(yi)`` suffix so provenance shows which query
    form surfaced each hit.
    """
    if arm == "jia":
        detailed = _search.search_detailed(conn, case.query, image_limit=retrieve)
        return dict(detailed.asset_routes), dict(detailed.collection_routes), None

    from atta import translate as translate_mod

    translated = translate_mod.translate_query(case.query)
    if arm == "yi":
        detailed = _search.search_detailed(conn, translated, image_limit=retrieve)
        return dict(detailed.asset_routes), dict(detailed.collection_routes), translated

    jia = _search.search_detailed(conn, case.query, image_limit=retrieve)
    yi = _search.search_detailed(conn, translated, image_limit=retrieve)
    asset_routes = dict(jia.asset_routes)
    asset_routes.update({f"{name}(yi)": ranking for name, ranking in yi.asset_routes.items()})
    collection_routes = dict(jia.collection_routes)
    collection_routes.update(
        {f"{name}(yi)": ranking for name, ranking in yi.collection_routes.items()}
    )
    return asset_routes, collection_routes, translated


def evaluate_case(
    conn,
    case: GoldenCase,
    *,
    arm: str = DEFAULT_ARM,
    routes: str = ROUTE_ALL,
    k: int = DEFAULT_RECALL_K,
    retrieve: int = DEFAULT_RETRIEVE,
) -> tuple[CaseScore, dict[int, list[str]], str | None]:
    """Run one case through an arm (with optional route ablation) and score it.

    Returns ``(score, provenance, translated)`` — provenance maps each hit asset
    id to the routes that surfaced it; ``translated`` is the 乙 English query (or
    ``None``). Read-only: only SELECTs run against ``conn``.
    """
    collection_limit = int(get_meta(conn, "result_limit_collections", "3"))
    asset_routes, collection_routes, translated = _gather_arm_routes(
        conn, case, arm, retrieve=retrieve
    )
    asset_routes = _filter_routes(asset_routes, routes)
    collection_routes = _filter_routes(collection_routes, routes)

    fused_images = _search.rrf_fuse(list(asset_routes.values()))[:retrieve]
    fused_collections = _search.rrf_fuse(list(collection_routes.values()))[:collection_limit]

    image_ids = [aid for aid, _ in fused_images]
    paths = _fetch_map(conn, "assets", "id", "file_path", image_ids)
    ranked_assets = [(aid, paths.get(aid, "")) for aid in image_ids]

    collection_ids = [cid for cid, _ in fused_collections]
    folders = _fetch_map(conn, "collections", "id", "folder_path", collection_ids)
    ranked_collections = [(cid, folders.get(cid, "")) for cid in collection_ids]

    score = score_case(case, ranked_assets, ranked_collections, k=k)

    route_members = {name: {rid for rid, _ in ranking} for name, ranking in asset_routes.items()}
    provenance = {
        aid: [name for name in asset_routes if aid in route_members[name]] for aid in score.hit_ids
    }
    return score, provenance, translated


def _effective_routes(selected: str) -> list[str]:
    """The route names actually used, given the ablation selection."""
    return list(ASSET_ROUTES) if selected == ROUTE_ALL else [_ROUTE_INTERNAL[selected]]


def _config_snapshot(arm: str, routes: str, k: int, retrieve: int) -> dict:
    return {
        "arm": arm,
        "models": {
            "caption": registry.effective_repo_id("caption"),
            "text_embed": registry.effective_repo_id("text_embed"),
            "image_embed": registry.effective_repo_id("image_embed"),
            "summarizer": registry.effective_repo_id("summarizer"),
        },
        "routes": _effective_routes(routes),
        "rrf_k": _search.RRF_K,
        "recall_k": k,
        "retrieve_depth": retrieve,
    }


def run_bench(
    conn,
    cases: list[GoldenCase],
    *,
    golden_path: str | Path,
    label: str,
    arm: str = DEFAULT_ARM,
    routes: str = ROUTE_ALL,
    k: int = DEFAULT_RECALL_K,
    retrieve: int = DEFAULT_RETRIEVE,
    now: datetime | None = None,
) -> dict:
    """Evaluate every case under ``arm`` (+ route ablation) and assemble the run record.

    The record carries a ``label`` + arm + config snapshot (model ids, routes,
    RRF k) so TICKET-020 can compare runs, plus per-query detail (first-hit rank,
    hit ids, route provenance, and the 乙 translated query). The index is never
    modified.
    """
    if arm not in ARMS:
        raise AttaError(f"unknown bench arm {arm!r}. Choose one of: {', '.join(ARMS)}.")
    if routes not in ROUTE_CHOICES:
        raise AttaError(f"unknown routes {routes!r}. Choose one of: {', '.join(ROUTE_CHOICES)}.")

    scores: list[CaseScore] = []
    case_records: list[dict] = []
    for case in cases:
        score, provenance, translated = evaluate_case(
            conn, case, arm=arm, routes=routes, k=k, retrieve=retrieve
        )
        scores.append(score)
        case_records.append(
            {
                "id": case.id,
                "query": case.query,
                "translated": translated,
                "type": case.type,
                "type_raw": case.type_raw,
                "mode": case.mode,
                "expected": case.expected,
                "expected_folder": case.expected_folder,
                "recall_at_k": score.recall,
                "rr": score.rr,
                "first_hit_rank": score.first_hit_rank,
                "collection_rank": score.collection_rank,
                "hit_ids": score.hit_ids,
                "expected_matched": score.expected_matched,
                "provenance": {str(aid): routes for aid, routes in provenance.items()},
                "n_returned": score.n_returned,
            }
        )

    created_at = (now or datetime.now(UTC)).isoformat()
    return {
        "label": label,
        "arm": arm,
        "routes": routes,
        "created_at": created_at,
        "golden": str(golden_path),
        "config": _config_snapshot(arm, routes, k, retrieve),
        "metrics": aggregate(scores, k),
        "cases": case_records,
    }


# --- run-file output -------------------------------------------------------


def _slugify(text: str) -> str:
    # ASCII-only so run filenames are portable; non-ASCII labels still live in
    # full inside the file's "label" field.
    out = "".join(ch if (ch.isascii() and ch.isalnum()) else "-" for ch in text.strip().lower())
    return "-".join(filter(None, out.split("-"))) or "run"


def _fs_stamp(created_at: str) -> str:
    """ISO timestamp → filesystem-safe ``YYYYMMDDTHHMMSS``."""
    base = created_at[:19]  # drop sub-second / tz offset
    return base.replace("-", "").replace(":", "")


def write_run(run: dict, out_dir: str | Path) -> Path:
    """Write the run record as ``<timestamp>-<label>.json`` under ``out_dir``."""
    out = Path(out_dir).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    fname = f"{_fs_stamp(run['created_at'])}-{_slugify(run['label'])}.json"
    path = out / fname
    path.write_text(json.dumps(run, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _fmt_metric(value: float | None) -> str:
    return f"{value:.3f}" if value is not None else "-"


def format_summary(run: dict) -> list[str]:
    """The console summary table for a run record."""
    cfg = run["config"]
    metrics = run["metrics"]
    k = cfg["recall_k"]
    models = cfg["models"]
    recall_header = f"Recall@{k}"

    arm = run.get("arm") or cfg.get("arm", DEFAULT_ARM)
    lines = [
        f"Bench: {run['label']}    arm={arm}    golden={run['golden']}    "
        f"cases={metrics['overall']['n']}",
        f"Models: caption={models['caption']}  text_embed={models['text_embed']}  "
        f"image_embed={models['image_embed']}",
        f"Routes: {','.join(cfg['routes'])}    RRF k={cfg['rrf_k']}    {recall_header}",
        "",
        f"{'Type':<14}{'N':>4}{recall_header:>12}{'MRR':>9}",
        f"{'-' * 12:<14}{'-' * 3:>4}{'-' * 10:>12}{'-' * 7:>9}",
    ]

    def row(label: str, block: dict) -> str:
        return (
            f"{label:<14}{block['n']:>4}"
            f"{_fmt_metric(block['recall_at_k']):>12}{_fmt_metric(block['mrr']):>9}"
        )

    for type_name, block in metrics["by_type"].items():
        lines.append(row(type_name, block))
    lines.append(f"{'-' * 12:<14}{'-' * 3:>4}{'-' * 10:>12}{'-' * 7:>9}")
    lines.append(row("overall", metrics["overall"]))
    return lines
