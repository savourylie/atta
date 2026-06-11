"""Shared error types for atta.

A single user-facing exception so CLI commands and the daemon can distinguish
"expected, actionable failure" (print a clean message, exit non-zero) from an
unexpected bug (let it surface as a traceback).
"""

from __future__ import annotations

__all__ = ["AttaError"]


class AttaError(RuntimeError):
    """A user-facing atta failure carrying an actionable message."""
