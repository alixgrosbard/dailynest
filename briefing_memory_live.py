"""Narrow feature gate for the current-engine memory normal path.

This gate is deliberately separate from the existing one-brain writer flag.
The global switch must be explicitly enabled, and the account list can only
reduce the hard-coded founder pilot.  An unset list therefore cannot widen
the pilot to the fleet.
"""

from __future__ import annotations

import os


ENABLED_ENV = "BRIEFING_MEMORY_NORMAL_PATH_ENABLED"
ACCOUNTS_ENV = "BRIEFING_MEMORY_NORMAL_PATH_ACCOUNTS"
NORMAL_PATH_ALLOWLIST = frozenset({"alixgrosbard@gmail.com"})


def _truthy(value):
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _normalized_email(value):
    return str(value or "").strip().lower()


def normal_path_enabled_for(email):
    """Return whether the reviewed memory path may run for this account."""
    if not _truthy(os.environ.get(ENABLED_ENV)):
        return False
    address = _normalized_email(email)
    if not address or address not in NORMAL_PATH_ALLOWLIST:
        return False
    configured = (os.environ.get(ACCOUNTS_ENV) or "").strip()
    if not configured:
        return True
    selected = {
        _normalized_email(item)
        for item in configured.split(",")
        if _normalized_email(item)
    }
    return address in selected

