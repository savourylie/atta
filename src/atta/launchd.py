"""launchd user-agent management for the atta daemon (PRD §7.3, §6.4).

Generates ``~/Library/LaunchAgents/com.atta.daemon.plist`` and drives it with
modern ``launchctl`` (``bootstrap`` / ``bootout`` / ``print``). The plist sets
``RunAtLoad`` + ``KeepAlive`` so the daemon starts at login and is relaunched if
it dies, and ``ProcessType=Background`` for low scheduling priority so indexing
never makes the foreground stutter (§6.4).

All ``launchctl`` calls go through :func:`_run` so tests can mock them; nothing
here touches the real system at import time.
"""

from __future__ import annotations

import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

LABEL = "com.atta.daemon"


def plist_path() -> Path:
    """Location of the launchd agent plist."""
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def log_path() -> Path:
    """Daemon log file (rotated by the daemon's logging config)."""
    return Path.home() / "Library" / "Logs" / "atta" / "daemon.log"


def program_args() -> list[str]:
    """The ``ProgramArguments`` that launch the daemon.

    Resolves the installed ``atta`` executable at generation time (never
    hardcoded); falls back to ``python -m atta`` when only the module is on PATH.
    """
    exe = shutil.which("atta")
    if exe:
        return [exe, "daemon", "run"]
    return [sys.executable, "-m", "atta", "daemon", "run"]


def render_plist(*, program: list[str] | None = None, log: Path | None = None) -> str:
    """Render the agent plist XML. Carries ``$ATTA_DB`` through so the daemon and
    the CLI share one index."""
    program = program if program is not None else program_args()
    log = log if log is not None else log_path()
    data: dict = {
        "Label": LABEL,
        "ProgramArguments": program,
        "RunAtLoad": True,
        "KeepAlive": True,  # launchd relaunches the daemon if it dies (§4)
        "ProcessType": "Background",  # low scheduling priority (§6.4)
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
    }
    db_override = os.environ.get("ATTA_DB")
    if db_override:
        data["EnvironmentVariables"] = {"ATTA_DB": db_override}
    return plistlib.dumps(data).decode("utf-8")


def write_plist(*, program: list[str] | None = None, log: Path | None = None) -> Path:
    """Write the agent plist to :func:`plist_path` and return it."""
    path = plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_plist(program=program, log=log), encoding="utf-8")
    return path


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _run(args: list[str]) -> subprocess.CompletedProcess:
    """Run a subprocess (indirection point so tests can mock launchctl)."""
    return subprocess.run(args, capture_output=True, text=True)


def start() -> subprocess.CompletedProcess:
    """Write the plist and bootstrap the agent into the user GUI domain."""
    plist = write_plist()
    return _run(["launchctl", "bootstrap", _domain(), str(plist)])


def stop() -> subprocess.CompletedProcess:
    """Bootout (unload) the agent from the user GUI domain."""
    return _run(["launchctl", "bootout", f"{_domain()}/{LABEL}"])


def status() -> dict:
    """Report the agent's load state, pid, and run state via ``launchctl print``."""
    proc = _run(["launchctl", "print", f"{_domain()}/{LABEL}"])
    if proc.returncode != 0:
        return {"loaded": False, "pid": None, "state": "stopped"}
    pid = _parse_field(proc.stdout, "pid")
    state = _parse_field(proc.stdout, "state")
    return {
        "loaded": True,
        "pid": int(pid) if pid and pid.isdigit() else None,
        "state": state or "unknown",
    }


def _parse_field(text: str, key: str) -> str | None:
    """Pull ``key = value`` out of ``launchctl print`` output."""
    match = re.search(rf"^\s*{re.escape(key)}\s*=\s*(\S+)", text, re.MULTILINE)
    return match.group(1) if match else None
