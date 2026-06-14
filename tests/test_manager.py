"""Model lifecycle manager tests (TICKET-026).

Timer logic uses a fake clock; serialization is verified with two real threads.
No real model weights are loaded — loaders are trivial stand-ins.
"""

from __future__ import annotations

import threading
import time

import pytest

from atta.models.manager import ModelManager


def _clock_from(box):
    return lambda: box[0]


# --- lazy load + caching ---------------------------------------------------


def test_nothing_loaded_until_first_use():
    mgr = ModelManager()
    assert mgr.loaded_roles() == set()


def test_get_loads_once_and_caches():
    mgr = ModelManager()
    calls = {"n": 0}

    def loader():
        calls["n"] += 1
        return object()

    first = mgr.get("caption", loader)
    second = mgr.get("caption", loader)
    assert first is second  # same cached instance
    assert calls["n"] == 1  # loaded exactly once
    assert mgr.loaded_roles() == {"caption"}


def test_failed_load_is_not_cached_and_other_roles_work():
    mgr = ModelManager()

    def boom():
        raise RuntimeError("weights missing")

    with pytest.raises(RuntimeError):
        mgr.get("caption", boom)
    assert mgr.loaded_roles() == set()  # not cached → retryable (§4)

    sentinel = object()
    assert mgr.get("text_embed", lambda: sentinel) is sentinel  # manager still usable


# --- idle unload -----------------------------------------------------------


def test_idle_unload_after_threshold():
    now = [0.0]
    mgr = ModelManager(idle_seconds=300, clock=_clock_from(now))
    mgr.get("caption", object)  # used at t=0

    now[0] = 299
    assert mgr.maybe_unload() is False  # not idle long enough
    assert mgr.loaded_roles() == {"caption"}

    now[0] = 301
    assert mgr.maybe_unload() is True  # 5+ idle minutes → unloaded
    assert mgr.loaded_roles() == set()


def test_use_resets_idle_timer():
    now = [0.0]
    mgr = ModelManager(idle_seconds=300, clock=_clock_from(now))
    mgr.get("caption", object)

    now[0] = 250
    mgr.get("caption", object)  # use at 250 resets the timer
    now[0] = 400
    assert mgr.maybe_unload() is False  # 400-250 = 150 < 300
    now[0] = 600
    assert mgr.maybe_unload() is True  # now idle long enough


def test_touch_resets_idle_timer():
    now = [0.0]
    mgr = ModelManager(idle_seconds=300, clock=_clock_from(now))
    mgr.get("caption", object)
    now[0] = 250
    mgr.touch()  # the warm-query path (#027) keeps models alive
    now[0] = 400
    assert mgr.maybe_unload() is False


def test_maybe_unload_noop_when_empty():
    mgr = ModelManager(idle_seconds=0)
    assert mgr.maybe_unload() is False
    assert mgr.unload_all() is False


def test_unload_all_clears():
    mgr = ModelManager()
    mgr.get("caption", object)
    mgr.get("text_embed", object)
    assert mgr.unload_all() is True
    assert mgr.loaded_roles() == set()


# --- serialized inference --------------------------------------------------


def test_inference_lock_serializes_two_threads():
    mgr = ModelManager()
    intervals: list[tuple[float, float]] = []
    lock = threading.Lock()  # protects the intervals list only

    def worker():
        with mgr.lock:  # the inference lock under test
            start = time.monotonic()
            time.sleep(0.05)  # simulate GPU work
            end = time.monotonic()
        with lock:
            intervals.append((start, end))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(intervals) == 2
    a, b = sorted(intervals)
    # the second critical section must start only after the first finished — no overlap
    assert b[0] >= a[1] - 1e-3, f"GPU work overlapped: {intervals}"
