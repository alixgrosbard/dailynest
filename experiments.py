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

Per gate-2 ruling, the dismiss_filter experiment shipped as a 70/30
split in favor of A1-on. As of 2026-05-13 it's set to 0 — A1 is off
for every user pending a full redesign of dismiss-as-signal logic.
The gate-2 design intent (70/30 split, ~21 on / ~9 off with 30
active users) is preserved as a kill-switch comment beside the
value below.
"""

import hashlib

# Per-experiment split percentage (0-100, where the value is the
# A1-on / treatment percentage).
EXPERIMENT_SPLITS = {
    # KILL SWITCH 2026-05-13 — was 70, now 0. A1 is off for ALL users.
    # Reason: A1 silently suppressed any sender whose domain
    # accumulated >= 3 dismisses in 30 days, which catastrophically
    # over-fires on school newsletters — parents legitimately dismiss
    # irrelevant items from high-volume school senders and then lose
    # the snow-day / permission-slip emails that follow. dismiss_signals
    # writes continue uninterrupted; only the consumer (Tier 1 in
    # smart_scanner._keyword_pre_filter) is dark, so we keep
    # accumulating training data for the redesign.
    # Recovery: A1-suppressed emails were NOT marked processed in
    # smart_scanner.py:154, so the next normal Gmail scan that
    # includes them in its lookback window re-classifies them with
    # A1 off. Recent damage self-heals; older damage (outside Gmail
    # lookback) is permanent.
    # Unkill condition: full dismiss-as-signal redesign ships.
    # Tracked at https://www.notion.so/3604f2f99ec581c09f1fe32c4cedd47b
    'dismiss_filter': 0,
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
