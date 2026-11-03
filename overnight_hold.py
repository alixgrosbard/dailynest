"""A briefing never mails in the middle of the night.

Founder 2026-09-02, after Meg Roth's 7pm letter was built and re-built
three times overnight and would have landed at 1am: "sending in the
middle of the night is not good, hold it for 6 am or 7 am."

Rule: an AUTOMATIC send (scheduled slot, catch-up, recovery, and the
watchdog retries that inherit those triggers) that would go out between
22:00 and 06:00 in the family's own timezone (founder 2026-09-02, moved
from 21:00 the same night Kristin Pinnell's 7:30pm first letter finished
at 9:25pm and was parked until morning), and is NOT within 90
minutes after one of the family's own send slots, is parked instead and
released at 06:00 local. It reuses the first-letter freeze's exact-byte
transport: main stamps `sender._freeze_park` with a morning release_at,
digest_sender parks the final rendered bytes in held_digests, and the
one-minute releaser mails those bytes at release_at. Nothing is
rewritten in the morning; a rebuild is suppressed while the row is
parked (first_letter_freeze.skip_for_open_freeze).

Who is NOT held: a human pressing send (direct / manual / admin), a
first digest right after signup (onboarding / billing / connect), a
family inside their first two letters (those send the moment they are
done, whatever the clock says: Kristin was promised 7:30pm and the rule
sat on her first letter until 6am; founder: "first 2 letters must be
perfect all around"), the freeze builds that
already park, and any trigger this module does not recognise. A 9pm-slot family still gets their 9pm letter (within the
slot grace). Fail-open: any error sends as before.

Kill switch OVERNIGHT_HOLD_ENABLED, unset = ON; `0` restores the old
send-whenever-it-finishes behaviour. SUNSET: permanent product rule.
Retire the flag once ON two clean weeks; keep the rule.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

FLAG = 'OVERNIGHT_HOLD_ENABLED'

QUIET_START_HOUR = 22     # 10pm local: nothing automatic mails after this
MORNING_HOUR = 6          # 6am local: the held letter releases here
SLOT_GRACE_MINUTES = 90   # a send this soon after its own slot is on time
RELEASE_DELAY_SECONDS = 60

# Automatic sends only. A watchdog retry inherits its parent's trigger,
# so a retried catch-up is still 'catch_up' here.
HELD_TRIGGERS = frozenset({'scheduled', 'catch_up', 'recovery'})


def enabled() -> bool:
    raw = (os.environ.get(FLAG, '') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


def _tz(user):
    import pytz
    try:
        return pytz.timezone((user or {}).get('timezone') or 'America/New_York')
    except Exception:
        return pytz.timezone('America/New_York')


def in_quiet_hours(local_dt) -> bool:
    """True between QUIET_START_HOUR and MORNING_HOUR, local time."""
    hour = local_dt.hour
    return hour >= QUIET_START_HOUR or hour < MORNING_HOUR


def near_own_slot(user, local_now) -> bool:
    """True when `local_now` is within SLOT_GRACE_MINUTES after one of the
    family's own send slots (today's or yesterday's, so a 23:30 slot at
    00:15 still counts). A late-evening slot is a deliberate choice and
    is never held."""
    from digest_recovery import slot_times, localize_wall
    grace = timedelta(minutes=SLOT_GRACE_MINUTES)
    for hour, minute in slot_times(user):
        for day_offset in (0, -1):
            slot = localize_wall(
                _tz(user),
                local_now.date() + timedelta(days=day_offset), hour, minute)
            if slot <= local_now <= slot + grace:
                return True
    return False


def morning_release_at(user, now=None) -> str:
    """The next MORNING_HOUR:00 in the family's timezone (today's if it
    is still ahead, else tomorrow's), plus a small delay, as an aware-UTC
    ISO string — the shape first_letter_freeze.freeze_due reads."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = now.astimezone(_tz(user))
    import digest_recovery
    tz = _tz(user)
    target = digest_recovery.localize_wall(
        tz, local.date(), MORNING_HOUR, 0)
    if local >= target:
        target = digest_recovery.localize_wall(
            tz, local.date() + timedelta(days=1), MORNING_HOUR, 0)
    release = target + timedelta(seconds=RELEASE_DELAY_SECONDS)
    return release.astimezone(timezone.utc).isoformat()


def intended_slot_at(user, now=None) -> str:
    """Scheduled slot owned by this late automatic run, as UTC ISO."""
    import digest_recovery
    now = now or datetime.now(timezone.utc)
    start = digest_recovery.slot_window_start_utc(user, now)
    opened = datetime.strptime(start, '%Y-%m-%d %H:%M:%S').replace(
        tzinfo=timezone.utc)
    slot = opened + timedelta(minutes=digest_recovery.SLOT_GRACE_MINUTES)
    return slot.isoformat()


MORNING_SLOT_WINDOW_HOURS = 4   # a slot inside 06:00-09:59 is "soon"


def morning_slot_soon(user, local_now) -> bool:
    """True when one of the family's own slots falls between MORNING_HOUR
    and MORNING_HOUR + MORNING_SLOT_WINDOW_HOURS local. Holding a letter
    for 06:01 would mail a stale one and then block the fresh slot letter
    as a duplicate; such a family is skipped instead of held."""
    from digest_recovery import slot_times
    for hour, _minute in slot_times(user):
        if MORNING_HOUR <= hour < MORNING_HOUR + MORNING_SLOT_WINDOW_HOURS:
            return True
    return False


def _quiet_automatic(user, trigger_source, now=None):
    """(local_now, True) when this is an automatic send inside quiet
    hours and not on its own slot; (local_now, False) otherwise."""
    if not enabled():
        return None, False
    trigger = str(trigger_source or '').strip()
    if trigger not in HELD_TRIGGERS:
        return None, False
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = now.astimezone(_tz(user))
    if not in_quiet_hours(local):
        return local, False
    if near_own_slot(user, local):
        return local, False
    return local, True


def should_hold(user, trigger_source, now=None) -> bool:
    """The decision, side-effect free: hold for 06:01."""
    local, quiet = _quiet_automatic(user, trigger_source, now=now)
    if not quiet:
        return False
    return not morning_slot_soon(user, local)


def should_skip(user, trigger_source, now=None) -> bool:
    """Overnight automatic send for a family whose own slot is within a
    few hours after 06:00: do not build, their slot builds fresh."""
    local, quiet = _quiet_automatic(user, trigger_source, now=now)
    if not quiet:
        return False
    return morning_slot_soon(user, local)


def abandon_for_morning_slot(db, user, job_id=None, trigger_source=None,
                             now=None) -> bool:
    """Mark the job skipped and return True when `should_skip`. Called
    before any build so no model call is spent. Fail-open to False."""
    try:
        if not should_skip(user, trigger_source, now=now):
            return False
        if never_had_a_letter(db, user):
            return False
        email = (user or {}).get('email') or (user or {}).get('id') or ''
        print(f"[overnight-hold] {email} trigger={trigger_source}: "
              f"skipping the overnight build, their morning slot is "
              f"hours away and builds fresh (job {job_id})")
        if job_id and db is not None:
            try:
                db.complete_digest_job(
                    job_id, status='skipped',
                    error='skipped: overnight; the morning slot builds fresh')
            except Exception as mark_err:  # noqa: BLE001
                print(f"[overnight-hold] job mark failed (non-fatal): "
                      f"{mark_err}")
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[overnight-hold] morning-slot skip failed open: {e}")
        return False


FIRST_LETTERS = 2   # founder 2026-09-02: "first 2 letters must be perfect"


def first_letters_send_now_enabled() -> bool:
    """FIRST_LETTERS_SEND_NOW (default OFF, read at call time). ON = a
    family inside their first two letters is exempt from the overnight
    hold and the morning-slot skip, and a parked first letter releases
    the moment the releaser sees it (the 2026-09-02 Kristin rule). OFF =
    a first letter follows the same park-and-review rules as every other
    letter. Founder 2026-09-03, an hour after the rule shipped: "need to
    fix the new rule that a digest sends right away! That'll mess up all
    our tests" — every letter is built early, parked and checked before
    it mails, first letters included. SUNSET: delete once the parked
    review has run two clean weeks on new families; keep the code path
    only if a promised-time first letter needs the exemption back."""
    v = (os.environ.get('FIRST_LETTERS_SEND_NOW') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def never_had_a_letter(db, user) -> bool:
    """True while this family is inside their first FIRST_LETTERS letters
    AND the send-now exemption is switched on. Those are the ones we
    promised a time for; holding one until morning is the wrong kind of
    quiet. Unknown (no db, read error) = False, so the rule stays on for
    everyone else. With FIRST_LETTERS_SEND_NOW off (the default since
    2026-09-03) this is always False and first letters park like the rest."""
    try:
        if not first_letters_send_now_enabled():
            return False
        if db is None:
            return False
        from first_letter_freeze import letters_sent
        n = letters_sent(db, (user or {}).get('id'))
        return n is not None and n < FIRST_LETTERS
    except Exception:
        return False


def maybe_park(sender, db, user, job_id=None, trigger_source=None,
               now=None) -> bool:
    """Called where main builds the DigestSender, AFTER the freeze arm.
    Stamps `sender._freeze_park` with a 06:00-local release so the final
    bytes park instead of mailing at 1am. Never overrides an existing
    park. Fail-open: any error leaves the sender untouched (sends now)."""
    try:
        if getattr(sender, '_freeze_park', None):
            return False
        if not should_hold(user, trigger_source, now=now):
            return False
        if never_had_a_letter(db, user):
            print(f"[overnight-hold] {(user or {}).get('email') or ''} "
                  f"trigger={trigger_source}: one of the first two letters, sends now "
                  f"instead of waiting for the morning (job {job_id})")
            return False
        release_at = morning_release_at(user, now=now)
        sender._freeze_park = {
            'slot_at': intended_slot_at(user, now=now),
            'render_at': release_at,
            'release_at': release_at,
            'user_email': (user or {}).get('email') or '',
            'overnight_hold': True,
        }
        print(f"[overnight-hold] {(user or {}).get('email') or ''} "
              f"trigger={trigger_source} parked for the morning, "
              f"release_at={release_at} (job {job_id})")
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[overnight-hold] check failed open (sends now): {e}")
        return False
