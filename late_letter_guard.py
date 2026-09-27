"""Late-letter guard (founder rule, 2026-09-26): "Every letter has a
promised send time. If it has not actually sent 15 minutes after that
time, it is late, whatever the cause."

Piece 1 of the stuck-letter guard design. One kill switch,
`LATE_LETTER_GUARD` (read at call time; unset = ON), governs three
things:

1. `missed_digest_watchdog.py` alerts the founder about an ordinary
   (non-parked) late letter after `LATE_LETTER_MINUTES` (15) instead of
   the old `LEGACY_GRACE_MINUTES` (30).
2. `missed_digest_watchdog.py`'s parked-letter skip: a pre-built letter
   sitting in `held_digests` (`first_letter_freeze.py`) is "fine" only
   while its own `release_at` is still in the future, plus
   `LATE_PARK_GRACE_MINUTES` (15) for the once-a-minute releaser to
   actually send it. Past that, the watchdog stops exempting the
   household forever and alerts exactly as it would for any other
   missed digest. Commit 288e0dd9 (2026-09-01, "no STILL HELD for
   parked letters") taught the watchdog that "parked" always reads as
   "fine," with no upper bound on how long that can stay true — that is
   how ypearse went unalerted for 27 hours (2026-09-21/22).
3. `first_letter_freeze.skip_for_open_freeze`: the scheduler's catch-up
   loop stops DEFERRING to a parked letter once it is more than
   `STALE_PARK_MINUTES` (60) past its own `release_at`, and discards
   that stale hold with the same atomic supersede transition the
   reviewer's reject lever (`FREEZE_DISCARD_HOLDS` / `/freeze/discard`)
   already uses, so it cannot release later behind a fresh catch-up
   letter and cause a double send.

Kill switch: `LATE_LETTER_GUARD`, read at call time (a Render flip
needs no redeploy). Unset / `1` / `true` / `yes` / `on` = ON (the new
rule). `0` / `false` / `no` / `off` = the exact PRE-2026-09-26
behavior, byte for byte: 30-minute grace, a parked hold is exempt for
as long as `first_letter_freeze.freeze_due()` alone says it has not
started releasing yet (no upper bound), and the catch-up loop defers to
any open freeze hold indefinitely.

SUNSET: this is a permanent product rule ("late means late"), not a
rollout flag. Retire the switch after two clean weeks with no
wrongly-early and no wrongly-late alert, and keep the 15-minute rule
(and the stale-park discard) as the only behavior.
"""

import os

# The founder's new number (2026-09-26): a letter is late 15 minutes
# after its promised send time, full stop.
LATE_LETTER_MINUTES = 15

# The exact pre-2026-09-26 number, kept only so LATE_LETTER_GUARD=0
# restores it byte for byte.
LEGACY_GRACE_MINUTES = 30

# How much slack the once-a-minute releaser gets past a parked letter's
# own release_at before the missed-digest watchdog stops treating the
# household as merely "waiting its turn."
LATE_PARK_GRACE_MINUTES = 15

# A parked letter this far past its own release_at is not "about to
# send any minute" any more; the scheduler's catch-up loop stops
# deferring to it and discards the stale hold.
STALE_PARK_MINUTES = 60


def enabled() -> bool:
    """LATE_LETTER_GUARD kill switch, read at call time. Unset = ON.

    Mirrors the same OFFISH wordlist /admin/flags uses for every other
    'killsw'-kind entry, so the dashboard's `effective` reading and this
    function never disagree.
    """
    raw = (os.environ.get('LATE_LETTER_GUARD') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')
