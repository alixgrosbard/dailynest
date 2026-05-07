"""Lightweight experiment assignment — C5 lite.

Not a full A/B framework. Deterministic hash split for one-off cohort
experiments. When we ship something more sophisticated (proper variant
tracking, holdout groups, exit reasons), this module is the seam to
replace.

Usage:
    from experiments import is_enabled, variant_for

    if is_enabled('dismiss_filter', user_id):
        # A1 cohort
        ...

Hash is deterministic: same user_id always gets the same variant, so
across a 30-day measurement window the cohort is stable.

Per gate-2 ruling, the dismiss_filter experiment uses a 70/30 split in
favor of A1-on. With ~30 active users, that's ~21 on / ~9 off — small
but workable for directional measurement on a 30-day window. Smaller
holdout costs less learning if A1 turns out to be wrong; bigger
treatment cohort gives better signal if A1 turns out to be right.
"""

import hashlib

# Per-experiment split percentage (0-100, where the value is the
# A1-on / treatment percentage).
EXPERIMENT_SPLITS = {
    'dismiss_filter': 70,
}


def _bucket_for(experiment_name: str, user_id: str) -> int:
    """Deterministic 0-99 bucket for a (user, experiment) pair."""
    if not user_id or not experiment_name:
        return 100  # Out of range — caller treats as 'off'
    h = hashlib.sha256(f"{user_id}:{experiment_name}".encode()).hexdigest()
    return int(h, 16) % 100


def is_enabled(experiment_name: str, user_id: str) -> bool:
    """Return True if user_id is in the treatment cohort for experiment."""
    split = EXPERIMENT_SPLITS.get(experiment_name)
    if split is None:
        return False
    return _bucket_for(experiment_name, user_id) < split


def variant_for(experiment_name: str, user_id: str) -> str:
    """Return 'on' or 'off' for telemetry/logging clarity."""
    return 'on' if is_enabled(experiment_name, user_id) else 'off'
