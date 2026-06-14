"""Pinned model registry — every weight set atta uses, keyed by logical role.

The registry is *data* (``role -> ModelSpec``), so PRD §10 benchmarks can add
candidate models and swap the per-role choice without touching any caller. Each
role has an environment-variable override (``ATTA_MODEL_<ROLE>``) — the benchmark
swap hook from the ticket.

Downloading open weights once is allowed: PRD §1 forbids uploading images and
cloud *inference*, not fetching models. Presence is detected against the local
Hugging Face cache with ``scan_cache_dir`` (no network), so ``atta models
status`` works fully offline.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from atta.errors import AttaError

__all__ = [
    "ModelSpec",
    "ModelStatus",
    "all_specs",
    "get_spec",
    "effective_repo_id",
    "is_downloaded",
    "download",
    "status_all",
]


@dataclass(frozen=True)
class ModelSpec:
    """A pinned model: its logical role, default HF repo id, and override env var."""

    role: str
    repo_id: str
    description: str
    env_override: str


@dataclass(frozen=True)
class ModelStatus:
    """The local-cache state of one role's (possibly overridden) model."""

    role: str
    repo_id: str
    downloaded: bool
    size_bytes: int | None
    cache_path: str | None


# Default pinned ids (PRD §8). The text/image embedding ids may be confirmed or
# updated by the TICKET-009 MLX-availability spike; the `summarizer` role is
# registered by TICKET-019 when mlx-lm lands. Roles are data — add freely.
_DEFAULTS: dict[str, ModelSpec] = {
    "caption": ModelSpec(
        role="caption",
        repo_id="mlx-community/Qwen2.5-VL-7B-Instruct-4bit",
        description="Caption VLM — Qwen2.5-VL-7B-Instruct 4-bit (PRD §8 baseline)",
        env_override="ATTA_MODEL_CAPTION",
    ),
    "text_embed": ModelSpec(
        role="text_embed",
        repo_id="BAAI/bge-m3",
        description="Multilingual text embedding — BGE-M3 (PRD §8 candidate)",
        env_override="ATTA_MODEL_TEXT_EMBED",
    ),
    "image_embed": ModelSpec(
        role="image_embed",
        repo_id="google/siglip2-so400m-patch14-384",
        description="Image embedding — SigLIP 2 so400m, multilingual text tower (PRD §8)",
        env_override="ATTA_MODEL_IMAGE_EMBED",
    ),
    # Small text LLM (mlx-lm). Same Qwen2.5 family as the caption VLM, 3B 4-bit so
    # it coexists with the embedders in RAM. Used for §10 路徑乙 query translation
    # (#019, bench-only) and the M2 collection summarizer (#028) — §6.3 wants the
    # summarizer "與 caption 模型共用或更小".
    "summarizer": ModelSpec(
        role="summarizer",
        repo_id="mlx-community/Qwen2.5-3B-Instruct-4bit",
        description="Text LLM — Qwen2.5-3B-Instruct 4-bit; query translation (路徑乙) + summaries",
        env_override="ATTA_MODEL_SUMMARIZER",
    ),
}


def all_specs() -> list[ModelSpec]:
    """Every registered model spec, in registration order."""
    return list(_DEFAULTS.values())


def get_spec(role: str) -> ModelSpec:
    """The spec for ``role``, or raise :class:`AttaError` for an unknown role."""
    try:
        return _DEFAULTS[role]
    except KeyError:
        known = ", ".join(_DEFAULTS)
        raise AttaError(f"unknown model role {role!r}. Known roles: {known}.") from None


def effective_repo_id(role: str) -> str:
    """The repo id for ``role`` after applying any ``ATTA_MODEL_<ROLE>`` override."""
    spec = get_spec(role)
    override = os.environ.get(spec.env_override)
    return override.strip() if override and override.strip() else spec.repo_id


def _scan_cache():
    """Return the HF cache info, or ``None`` if the cache dir doesn't exist."""
    from huggingface_hub import scan_cache_dir
    from huggingface_hub.utils import CacheNotFound

    try:
        return scan_cache_dir()
    except CacheNotFound:
        return None


def _cached_repo(repo_id: str):
    """The cached repo record for ``repo_id`` (model type), or ``None``."""
    cache = _scan_cache()
    if cache is None:
        return None
    for repo in cache.repos:
        if repo.repo_id == repo_id and repo.repo_type == "model":
            return repo
    return None


def is_downloaded(repo_id: str) -> bool:
    """True if ``repo_id`` is present in the local HF cache. No network."""
    return _cached_repo(repo_id) is not None


def download(repo_id: str) -> Path:
    """Fetch ``repo_id`` into the local HF cache, returning its snapshot path.

    ``snapshot_download`` resumes/skips files already present. Any failure
    (network down, repo unavailable) is wrapped in an actionable
    :class:`AttaError` instead of surfacing as a raw stack trace.
    """
    from huggingface_hub import snapshot_download

    try:
        path = snapshot_download(repo_id=repo_id)
    except Exception as exc:  # network / availability / cache errors
        raise AttaError(
            f"could not download {repo_id} ({exc.__class__.__name__}: {exc}). "
            f"Check your network connection and re-run `atta models download`."
        ) from exc
    return Path(path)


def status_all() -> list[ModelStatus]:
    """Local-cache status for every registered role. No network."""
    rows: list[ModelStatus] = []
    for spec in all_specs():
        repo_id = effective_repo_id(spec.role)
        repo = _cached_repo(repo_id)
        rows.append(
            ModelStatus(
                role=spec.role,
                repo_id=repo_id,
                downloaded=repo is not None,
                size_bytes=repo.size_on_disk if repo is not None else None,
                cache_path=str(repo.repo_path) if repo is not None else None,
            )
        )
    return rows
