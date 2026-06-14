"""Process-wide model lifecycle (PRD §6.4, risk §11 "daemon 資源佔用引發反感").

A single :data:`MANAGER` owns every loaded model (caption VLM, both embedders,
the mlx-lm summarizer) keyed by registry role, with three guarantees:

* **Lazy load** — nothing loads at import or daemon start; the first use of a role
  loads it (a failed load is not cached, so dependent work degrades per §4 while
  other roles stay usable).
* **Idle unload** — after 5 minutes with no model use, *all* models are dropped and
  Metal/MPS buffers freed, so an idle daemon returns to a few-hundred-MB baseline
  instead of squatting on GBs of weights.
* **Serialized inference** — one re-entrant lock guards every load and inference, so
  caption / embed / summarize / query-embed never run GPU work concurrently (§6.4).

Call sites wrap load+inference in ``with MANAGER.lock:`` and fetch instances via
``MANAGER.get(role, loader)``. The daemon ticks :meth:`maybe_unload`; the #027
socket server calls :meth:`touch` on each query to keep the timer fresh.
"""

from __future__ import annotations

import gc
import logging
import threading
import time
from collections.abc import Callable

log = logging.getLogger(__name__)

IDLE_UNLOAD_SECONDS = 300  # §6.4: unload after 5 idle minutes


class ModelManager:
    """Owns loaded model instances + a single idle timer and inference lock."""

    def __init__(
        self,
        *,
        idle_seconds: float = IDLE_UNLOAD_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._instances: dict[str, object] = {}
        self._last_used: float | None = None
        self._idle = idle_seconds
        self._clock = clock
        self._lock = threading.RLock()

    @property
    def lock(self) -> threading.RLock:
        """The process-wide inference lock; wrap every model call in ``with``."""
        return self._lock

    def get(self, role: str, loader: Callable[[], object]) -> object:
        """Return the loaded instance for ``role``, loading it via ``loader`` once.

        A loader exception propagates and is NOT cached (the role can be retried,
        and other roles stay usable — §4). Any successful use resets the idle timer.
        """
        with self._lock:
            if role not in self._instances:
                log.info("loading model %r", role)
                self._instances[role] = loader()  # may raise → not stored
            self._last_used = self._clock()
            return self._instances[role]

    def touch(self) -> None:
        """Reset the idle timer (e.g. on a warm query that reused loaded models)."""
        with self._lock:
            if self._instances:
                self._last_used = self._clock()

    def loaded_roles(self) -> set[str]:
        with self._lock:
            return set(self._instances)

    def maybe_unload(self, now: float | None = None) -> bool:
        """Unload everything if idle past the threshold. Returns True if it unloaded."""
        with self._lock:
            if not self._instances:
                return False
            now = self._clock() if now is None else now
            if self._last_used is not None and (now - self._last_used) < self._idle:
                return False
            self._unload_locked()
            return True

    def unload_all(self) -> bool:
        """Force-unload every model now. Returns True if anything was loaded."""
        with self._lock:
            if not self._instances:
                return False
            self._unload_locked()
            return True

    def _unload_locked(self) -> None:
        roles = sorted(self._instances)
        self._instances.clear()
        self._last_used = None
        _free_memory()
        log.info("unloaded models %s and freed memory", roles)


def _free_memory() -> None:
    """Drop Python refs and release Metal (MLX) + MPS (torch) buffers."""
    gc.collect()
    try:
        import mlx.core as mx

        mx.clear_cache()
    except Exception:  # mlx not importable / API drift — best effort
        pass
    try:
        import torch

        if torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:
        pass


# The process-wide singleton used by all model call sites.
MANAGER = ModelManager()
