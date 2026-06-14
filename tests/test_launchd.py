"""launchd agent + daemon loop tests (TICKET-024).

``launchctl`` is mocked (the indirection point is ``launchd._run``), so nothing
touches the real system. The daemon's serve loop is tested with injected stop
events + stubbed indexer calls — no models, no long-running process.
"""

from __future__ import annotations

import plistlib
import types

from atta import daemon, indexer, launchd, summarizer


def _completed(returncode=0, stdout="", stderr=""):
    return types.SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


# --- plist generation ------------------------------------------------------


def test_render_plist_has_required_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(launchd, "log_path", lambda: tmp_path / "daemon.log")
    monkeypatch.delenv("ATTA_DB", raising=False)
    xml = launchd.render_plist(program=["/usr/local/bin/atta", "daemon", "run"])
    data = plistlib.loads(xml.encode())
    assert data["Label"] == "com.atta.daemon"
    assert data["ProgramArguments"] == ["/usr/local/bin/atta", "daemon", "run"]
    assert data["RunAtLoad"] is True
    assert data["KeepAlive"] is True
    assert data["ProcessType"] == "Background"  # low scheduling priority (§6.4)
    assert data["StandardOutPath"].endswith("daemon.log")
    assert data["StandardErrorPath"].endswith("daemon.log")
    assert "EnvironmentVariables" not in data  # no ATTA_DB set


def test_render_plist_carries_atta_db(tmp_path, monkeypatch):
    monkeypatch.setenv("ATTA_DB", "/tmp/custom/atta.db")
    monkeypatch.setattr(launchd, "log_path", lambda: tmp_path / "d.log")
    data = plistlib.loads(launchd.render_plist().encode())
    assert data["EnvironmentVariables"]["ATTA_DB"] == "/tmp/custom/atta.db"


def test_program_args_prefers_atta_then_falls_back_to_module(monkeypatch):
    monkeypatch.setattr(launchd.shutil, "which", lambda _name: "/opt/bin/atta")
    assert launchd.program_args() == ["/opt/bin/atta", "daemon", "run"]
    monkeypatch.setattr(launchd.shutil, "which", lambda _name: None)
    assert launchd.program_args()[1:] == ["-m", "atta", "daemon", "run"]


def test_write_plist_writes_file(tmp_path, monkeypatch):
    monkeypatch.setattr(launchd, "plist_path", lambda: tmp_path / "agent.plist")
    monkeypatch.setattr(launchd, "log_path", lambda: tmp_path / "d.log")
    path = launchd.write_plist(program=["/x/atta", "daemon", "run"])
    assert path.exists()
    assert plistlib.loads(path.read_bytes())["Label"] == "com.atta.daemon"


# --- status parsing --------------------------------------------------------


def test_status_stopped_when_print_fails(monkeypatch):
    monkeypatch.setattr(launchd, "_run", lambda _args: _completed(1, "", "No such process"))
    assert launchd.status() == {"loaded": False, "pid": None, "state": "stopped"}


def test_status_parses_pid_and_state(monkeypatch):
    sample = "com.atta.daemon = {\n    active count = 1\n    state = running\n    pid = 4321\n}\n"
    monkeypatch.setattr(launchd, "_run", lambda _args: _completed(0, sample, ""))
    assert launchd.status() == {"loaded": True, "pid": 4321, "state": "running"}


def test_status_handles_missing_pid(monkeypatch):
    sample = "com.atta.daemon = {\n    state = waiting\n}\n"
    monkeypatch.setattr(launchd, "_run", lambda _args: _completed(0, sample, ""))
    st = launchd.status()
    assert st["loaded"] is True
    assert st["pid"] is None
    assert st["state"] == "waiting"


# --- launchctl wiring ------------------------------------------------------


def test_start_bootstraps_with_plist(tmp_path, monkeypatch):
    monkeypatch.setattr(launchd, "plist_path", lambda: tmp_path / "agent.plist")
    monkeypatch.setattr(launchd, "log_path", lambda: tmp_path / "d.log")
    captured = {}

    def fake_run(args):
        captured["args"] = args
        return _completed(0)

    monkeypatch.setattr(launchd, "_run", fake_run)
    launchd.start()
    assert (tmp_path / "agent.plist").exists()
    assert captured["args"][:2] == ["launchctl", "bootstrap"]
    assert captured["args"][-1] == str(tmp_path / "agent.plist")


def test_stop_bootouts_the_label(monkeypatch):
    captured = {}

    def fake_run(args):
        captured["args"] = args
        return _completed(0)

    monkeypatch.setattr(launchd, "_run", fake_run)
    launchd.stop()
    assert captured["args"][:2] == ["launchctl", "bootout"]
    assert captured["args"][-1].endswith("com.atta.daemon")


# --- daemon serve loop -----------------------------------------------------


class _StopAfter:
    """A fake stop_event whose is_set() is False for the first ``n`` checks."""

    def __init__(self, n):
        self._n = n
        self._checks = 0

    def is_set(self):
        self._checks += 1
        return self._checks > self._n

    def wait(self, _timeout):
        return None


def test_serve_startup_scans_then_drains(monkeypatch):
    monkeypatch.setattr(summarizer, "run_summaries", lambda *a, **k: 0)
    events = []
    monkeypatch.setattr(indexer, "scan_and_enqueue", lambda _conn: events.append("scan") or 0)

    drains = {"n": 0}

    def fake_drain(_conn, progress=None):
        drains["n"] += 1
        return {"done": 0, "skipped": 0, "errors": 0, "deleted": 0, "moved": 0}

    monkeypatch.setattr(indexer, "drain_pending", fake_drain)
    daemon.serve(object(), stop_event=_StopAfter(1), idle=0)
    assert events == ["scan"]  # startup catch-up ran once
    assert drains["n"] == 1


def test_serve_survives_drain_exception(monkeypatch):
    monkeypatch.setattr(summarizer, "run_summaries", lambda *a, **k: 0)
    monkeypatch.setattr(indexer, "scan_and_enqueue", lambda _conn: 0)
    calls = {"n": 0}

    def boom(_conn, progress=None):
        calls["n"] += 1
        raise RuntimeError("pipeline trouble")

    monkeypatch.setattr(indexer, "drain_pending", boom)
    # must not raise — the daemon survives drain failures (§4 降級)
    daemon.serve(object(), stop_event=_StopAfter(2), idle=0)
    assert calls["n"] == 2


def test_serve_can_skip_startup_scan(monkeypatch):
    monkeypatch.setattr(summarizer, "run_summaries", lambda *a, **k: 0)
    monkeypatch.setattr(
        indexer, "scan_and_enqueue", lambda _conn: (_ for _ in ()).throw(AssertionError("scanned"))
    )
    monkeypatch.setattr(indexer, "drain_pending", lambda _conn, progress=None: {"done": 0})
    daemon.serve(object(), stop_event=_StopAfter(1), idle=0, startup_scan=False)  # no scan call
