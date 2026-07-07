"""Shared test-cohort allowlist (formerly ``radar_preview.PREVIEW_ALLOWLIST``).

The Radar entity-resolution rebuild was scratched and its modules deleted
(2026-07-06), but several LIVE consumers still reference the old "friendly
test cohort" as an EXCLUSION set: the post-send critic sweep, the durable-
judgment sweep, the digest safety gate, the code-test-send queue, and a couple
of ops scripts. This constant is kept so those consumers keep a stable import
after ``radar_preview`` was removed.

It is deliberately EMPTY. Radar is not coming back; do NOT re-add addresses
here to revive a preview email. If a future effort wants a new-engine preview,
build it fresh under a new name.
"""

PREVIEW_ALLOWLIST = frozenset()
