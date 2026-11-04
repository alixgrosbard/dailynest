"""First-letter freeze — build the letter early, let a person check it,
send those exact bytes at their time. FIRST_LETTER_FREEZE, default OFF.

DIGEST_PREBUILD_ENABLED (default OFF, chained to FIRST_LETTER_FREEZE)
widens the same park-and-send path to every active onboarded family,
every day, morning and evening. The 7:00 / 7:00pm job must not write a
new letter. See docs/plans/2026-08-30-no-send-time-rebuild.md.

WHY (founder, 2026-08-30, the night both new signups got an empty "Quiet
so far"): "no more render-time surprises — build the digest, review it,
and send THAT ONE." The checkers are probabilistic; what a person
reviewed must be byte-for-byte what sends. Today the letter is rendered
AT send time, so nothing a person saw beforehand is the thing that ships.

SCOPE (founder 2026-08-31): a family's first FIRST_LETTER_FREEZE_COUNT
letters only (default 2). Not every customer.

WIDENED (founder 2026-09-01, after Meg Roth's 8pm letter died four
times in one evening): FREEZE_COHORT_HOURS names LOCAL send hours whose
families also pre-build — "7" is every family whose slot is 7am where
they live. That is the separate yes the paragraph above asked for, and
it is per-wave rather than fleet-wide, so unsetting it is the one-flip
rollback. Empty (default) keeps the first-letters-only behaviour
byte-identical. The widening is SCOPE ONLY: every customer-protecting
guard in eligible() still runs, and each still fails toward building
normally at the slot.

WHAT IT DOES:

1. BUILD EARLY. A watchdog-sweep rider (freeze_tick) finds families in
   their first-letters window whose send time is FREEZE_LEAD_HOURS
   (default 3) away or less and dispatches the NORMAL pipeline with
   trigger_source='freeze_build' — same writer, same checkers, same
   deep read, nothing forked.
2. PARK, DON'T SEND. digest_sender parks the final rendered bytes in
   held_digests (reasons='first_letter_freeze|{meta}') instead of
   sending. Review is the app log (`[freeze-review]`), not an email to
   the founder.
3. HAND-FIX. /admin/freeze lists open frozen letters; view shows the
   exact HTML; edit replaces it. What is stored is what sends.
4. SEND THE FROZEN BYTES. The existing 1-minute releaser sends the row
   at release_at (their slot plus a small margin) via
   _send_held_digest_snapshot — the same exact-snapshot path manual
   review holds have always used — and writes the same history row.
5. THE SLOT DOES NOT REBUILD. abandon_rebuild sits on
   run_digest_for_user (before the 2.0 live branch) AND
   run_digest_for_household. Sunday 2026-08-30 Felicia and Rachel's
   7am jobs went through run_digest_for_user (watchdog retry / 2.0
   live path) and never hit the household skip, so 7am rebuilt and
   mailed a different letter than the parked one. DIGEST_PREBUILD_ENABLED
   also skips scheduled/catch_up even with no hold — freeze_build (or a
   parked recovery) is the only writer.

WASTED MAY-1 LOOKBACK (the 2026-08-26..30 Anthropic outage): a new
family's one-per-life May 1 deep look ran while the classifier was dead,
persisted ~nothing, and was SPENT (Maisie: 233 emails -> 0 rows;
Felicia: 230 -> 0). Before dispatching a freeze build for a family whose
store is still empty, the sweep releases that claim so the build re-runs
the full lookback on a working vendor. Guarded to first-letters families
with an empty store — an account with real rows never re-spends it.

FAILURE DIRECTIONS, chosen deliberately:
- Sweep/eligibility errors -> no freeze build -> the slot builds
  normally (today's behavior). A missed freeze is never a missed letter.
  DIGEST_PREBUILD_ENABLED changes this: scheduled/catch_up never write,
  so a missed freeze is recovered by one freeze-shaped recovery write
  that parks, then the releaser. Never a third scheduled render.
- Park marker lost mid-build, FIRST_LETTER_FREEZE only -> the letter
  SENDS at build time (early, unreviewed) rather than parking wrong —
  delivery outranks review.
- Park marker lost mid-build, DIGEST_PREBUILD_ENABLED on -> the job
  FAILS and does not send. Next tick retries. Hours-early is also a
  surprise.
- Releaser cannot parse release_at -> due immediately. A frozen letter
  must never strand past its morning.
- A letter already delivered today (manual send) -> the frozen row is
  marked superseded, never double-sent.

Read at call time; rollback = unset. OFF = byte-identical everywhere
(tick returns idle, sender never parks, skip never fires).
SUNSET: first two until the letter ledger is the live memory notebook.
Do not make this every family's every morning without a new founder
yes. Retire the flag when the ledger (or B7) is the only write-early
path, or keep as the first-two kill switch.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone

REASON_PREFIX = 'first_letter_freeze'
ADVANCE_SNAPSHOT_PREFIX = 'advance_snapshot'

# Don't start a freeze build inside this margin — too close to the slot
# to finish + be reviewed; the normal scheduled path owns it instead.
MIN_LEAD_MINUTES = 15
ADVANCE_SNAPSHOT_MAX_LAG_HOURS = 6

# Release slightly AFTER the slot, on purpose. At slot time the scheduled
# cron fires first, hits the open-hold skip deterministically (the hold is
# still 'held'), and records a 'skipped' job; the releaser then sends
# within the next minute and mints a success 'freeze_release' job row —
# which is what keeps the 30-minute catch-up loop satisfied that today's
# letter went out. Releasing BEFORE the slot would stamp that row earlier
# than the slot the catch-up compares against, and it would re-fire (and
# lean on the duplicate-send guard) every pass for the rest of the day.
RELEASE_DELAY_SECONDS = 60

# At most this many freeze builds dispatched per sweep tick — one
# gunicorn worker; same posture as digest_recovery's one-at-a-time rule.
MAX_DISPATCH_PER_TICK = 2

# A store with this many open rows or fewer counts as "empty" for the
# wasted-lookback release. 2, not 0: the outage letters persisted a
# stray row or two (Alix Anfang's scan persisted exactly 1).
EMPTY_STORE_MAX_ROWS = 2

_in_flight_lock = threading.Lock()
_in_flight: set = set()


def build_in_flight(user_id=None) -> bool:
    """Whether this worker is already building an advance letter.

    Read-only coordination seam for other bounded background work. Passing a
    user id narrows the question; omitting it asks whether this worker is busy
    with any family's advance build.
    """
    with _in_flight_lock:
        if user_id is None:
            return bool(_in_flight)
        return user_id in _in_flight


# ------------------------------------------------------------------ flags


RECENT_LETTER_HOURS = 4


def _letter_within_hours(db, user, now, hours):
    """True when digest_history has a row in the last `hours`. Fails
    closed (an unreadable read counts as a letter), like has_letter_today."""
    from datetime import timedelta as _td
    try:
        rows = db.get_user_digest_history(user['id'], limit=1) or []
    except Exception:
        return True
    if not rows:
        return False
    import digest_recovery as _dr
    stamp = _dr._parse_stamp((rows[0] or {}).get('sent_at'))
    if stamp is None:
        return True
    return (now - stamp) < _td(hours=hours)

def _truthy(raw) -> bool:
    return (raw or '').strip().lower() in ('1', 'true', 'yes', 'on')


def freeze_enabled() -> bool:
    return _truthy(os.environ.get('FIRST_LETTER_FREEZE'))


def prebuild_enabled() -> bool:
    """Every-family early write. Chained to FIRST_LETTER_FREEZE in
    code and on /admin/flags — flipping this alone with freeze off
    is a no-op, same as the dashboard's effective:false."""
    return freeze_enabled() and _truthy(
        os.environ.get('DIGEST_PREBUILD_ENABLED'))


def automatic_advance_enabled_for(user, db=None) -> bool:
    """The live-ledger build clock, independent of the review experiment."""
    if not _truthy(os.environ.get('LETTER_LEDGER_LIVE_ENABLED')):
        return False
    try:
        import letter_ledger_live
        return letter_ledger_live.enabled_for(
            (user or {}).get('email'), user=user, db=db)
    except Exception as e:  # noqa: BLE001
        print(f"[advance-snapshot] scope check failed: {e}")
        return False


def automatic_advance_scope() -> set:
    if not _truthy(os.environ.get('LETTER_LEDGER_LIVE_ENABLED')):
        return set()
    try:
        import letter_ledger_live
        if not _truthy(os.environ.get('ONESHOT_ONE_BRAIN_TWO_LAYER')):
            return set()
        return set(letter_ledger_live.scope())
    except Exception:
        return set()


def freeze_count() -> int:
    try:
        n = int(os.environ.get('FIRST_LETTER_FREEZE_COUNT') or 2)
    except (TypeError, ValueError):
        n = 2
    return max(0, min(n, 5))


def lead_hours() -> int:
    try:
        n = int(os.environ.get('FREEZE_LEAD_HOURS') or 3)
    except (TypeError, ValueError):
        n = 3
    return max(1, min(n, 12))


def morning_lead_hours() -> int:
    """Quiet-night lead for a morning slot when prebuild is on.
    Default 6 so 7am ET letters start inside 02:00-08:00 UTC."""
    try:
        n = int(os.environ.get('PREBUILD_MORNING_LEAD_HOURS') or 6)
    except (TypeError, ValueError):
        n = 6
    return max(1, min(n, 12))


def _digest_hour(user) -> int:
    raw = ((user or {}).get('digest_time') or '07:00').split(',')[0].strip()
    try:
        return int(raw.split(':')[0])
    except (TypeError, ValueError):
        return 7


def lead_hours_for(user) -> int:
    """Evening letters (hour >= 17) stay ~3h so that day's school mail
    is in them. Morning letters may look 6h back into the quiet night.
    First-letter-only mode always uses FREEZE_LEAD_HOURS."""
    if prebuild_enabled() and user_on_prebuild(user) and _digest_hour(user) < 17:
        return morning_lead_hours()
    return lead_hours()


def freeze_accounts() -> list:
    """Optional comma list. Set = only these addresses freeze (narrow
    rollout). Unset = every family in their first-letters window.
    Prebuild uses DIGEST_PREBUILD_ACCOUNTS, never this list — a leftover
    first-two list must not block the fleet."""
    raw = (os.environ.get('FIRST_LETTER_FREEZE_ACCOUNTS') or '').strip()
    return [e.strip().lower() for e in raw.split(',') if e.strip()]


def prebuild_accounts() -> list:
    """Optional comma list. Set = only these addresses prebuild (narrow
    only). Unset = every active onboarded family. An address outside the
    list is ignored, never admitted."""
    raw = (os.environ.get('DIGEST_PREBUILD_ACCOUNTS') or '').strip()
    return [e.strip().lower() for e in raw.split(',') if e.strip()]


def user_on_prebuild(user) -> bool:
    if not prebuild_enabled():
        return False
    email = (user.get('email') or '').strip().lower() if user else ''
    accounts = prebuild_accounts()
    if accounts and email not in accounts:
        return False
    return True


# Set True only when listing households itself failed. skip_scheduled_write
# then fails open so 7:00 still writes. A legacy-row blip must never
# flip this — those families are extra, not the fleet.
_household_list_failed = False


def cohort_hours() -> set:
    """FREEZE_COHORT_HOURS — pre-build past the first-letters window.

    A comma list of LOCAL send hours (e.g. "7" = every family whose slot
    is 7am in their own timezone). Those families get the same
    build-early-park-release treatment a first letter gets, so a crash
    during the send wave costs a mail-out instead of a whole letter.

    Empty (the default) = today's behaviour, byte-identical: only the
    first-letters window freezes. This is the widening the module header
    says needs its own yes; the env var IS that yes, per-wave, and
    unsetting it is the one-flip rollback.

    Widening the SCOPE only. Every customer-protecting guard in
    eligible() still runs and still fails toward building normally.
    """
    raw = (os.environ.get('FREEZE_COHORT_HOURS') or '').strip()
    out = set()
    for part in raw.replace(' ', '').split(','):
        if not part:
            continue
        try:
            hour = int(part)
        except (TypeError, ValueError):
            continue
        if 0 <= hour <= 23:
            out.add(hour)
    return out


def in_cohort(user, now=None) -> bool:
    """True when this family's LOCAL send hour is in FREEZE_COHORT_HOURS.

    Reads their own slot through their own timezone, so "the 7am wave"
    means 7am where each family lives, not one UTC hour. Fails closed to
    False — an unreadable slot means they simply build normally.
    """
    hours = cohort_hours()
    if not hours:
        return False
    # An explicit stored slot is required. scheduled_send_local()
    # defaults a missing digest_time to 07:00, so trusting it here would
    # sweep every row with a NULL/blank digest_time into the 7am wave by
    # accident — asserting a slot we cannot prove (north star Q2). No
    # stated time means this family simply builds normally.
    if not ((user or {}).get('digest_time') or '').strip():
        return False
    try:
        import digest_recovery
        now = now or datetime.now(timezone.utc)
        return digest_recovery.scheduled_send_local(user, now).hour in hours
    except Exception as e:  # noqa: BLE001 — fail toward normal build
        print(f"[freeze] cohort check failed for "
              f"{(user or {}).get('email')}: {e}")
        return False


# ------------------------------------------------------------- hold shape

def is_freeze_hold(reason) -> bool:
    """Rows released at the family's slot by the exact-byte transport.

    `first_letter_freeze` is the legacy reviewable first-letter product.
    `advance_snapshot` is automatic and cannot be edited, approved, or
    discarded by that review surface. Both share only the timed releaser.
    """
    raw = str(reason or '')
    return (raw.startswith(REASON_PREFIX)
            or raw.startswith(ADVANCE_SNAPSHOT_PREFIX))


def is_reviewable_freeze_hold(reason) -> bool:
    """True only for the legacy human-review row, never live-ledger bytes."""
    return str(reason or '').startswith(REASON_PREFIX)


def freeze_meta(reason) -> dict:
    raw = str(reason or '')
    if '|' not in raw:
        return {}
    try:
        meta = json.loads(raw.split('|', 1)[1])
        return meta if isinstance(meta, dict) else {}
    except (TypeError, ValueError):
        return {}


def dst_corrected_release_at(meta, user):
    """Read-time repair for a hold parked by the pre-fix slot math.

    Old code kept the offset of the day it ran on, so a letter parked on
    Oct 31 for the 07:00 slot on Nov 1 carries a release one hour early
    (06:01 EST). Returns the corrected aware-UTC release time, or None
    when the stored one should be trusted. Narrow on purpose: the user's
    zone must have changed offset in the 25 hours before the stored
    release, and the stored time must be exactly one hour away from the
    customer's own slot (slot holds) or from the 06:00-local morning
    release (overnight holds). Nothing is written back."""
    import digest_recovery
    import overnight_hold
    stamp = (meta or {}).get('release_at')
    if not stamp:
        return None
    release = datetime.fromisoformat(str(stamp))
    if release.tzinfo is None:
        release = release.replace(tzinfo=timezone.utc)
    tz = digest_recovery._tz(user)
    if (release.astimezone(tz).utcoffset()
            == (release - timedelta(hours=25)).astimezone(tz).utcoffset()):
        return None
    one_hour = timedelta(hours=1)
    if meta.get('overnight_hold'):
        local_day = release.astimezone(tz).date()
        delay = timedelta(seconds=overnight_hold.RELEASE_DELAY_SECONDS)
        for offset in (0, -1, 1):
            target = digest_recovery.localize_wall(
                tz, local_day + timedelta(days=offset),
                overnight_hold.MORNING_HOUR, 0) + delay
            if abs(target - release) == one_hour:
                return target.astimezone(timezone.utc)
        return None
    slot_stamp = meta.get('slot_at')
    if not slot_stamp:
        return None
    slot = datetime.fromisoformat(str(slot_stamp))
    if slot.tzinfo is None:
        slot = slot.replace(tzinfo=timezone.utc)
    if not timedelta(0) <= release - slot <= timedelta(minutes=10):
        return None
    slot_local = slot.astimezone(tz)
    times = digest_recovery.slot_times(user)
    if (slot_local.hour, slot_local.minute) in times:
        return None
    for hour, minute in times:
        for offset in (0, -1, 1):
            cand = digest_recovery.localize_wall(
                tz, slot_local.date() + timedelta(days=offset), hour, minute)
            if abs(cand - slot) == one_hour:
                return (release + (cand - slot)).astimezone(timezone.utc)
    return None


def freeze_due(reason, now=None, user=None) -> bool:
    """True when the frozen letter should send. An unreadable release_at
    is DUE — a frozen letter must never strand past its morning. `now`
    may be naive (the releaser's utcnow) and is treated as UTC.

    With `user`, a hold parked by the pre-fix slot math (release an hour
    off across a clock change) is judged against its corrected release
    time; any error there falls back to the stored one."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    meta = freeze_meta(reason)
    stamp = meta.get('release_at')
    if not stamp:
        return True
    try:
        release_at = datetime.fromisoformat(str(stamp))
        if release_at.tzinfo is None:
            release_at = release_at.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return True
    if user:
        try:
            corrected = dst_corrected_release_at(meta, user)
        except Exception:  # noqa: BLE001 - fail open to the stored time
            corrected = None
        if corrected is not None:
            print(f"[freeze] dst-corrected release hold release_at="
                  f"{release_at.isoformat()} -> {corrected.isoformat()}")
            return now >= corrected
    return now >= release_at


def _user_for_dst(db, user_id):
    """The account row for the clock-change correction, or None (fail-open
    to the stored release time)."""
    try:
        return db.get_user(user_id) or None
    except Exception:  # noqa: BLE001
        return None


# A real parked letter waits for a slot hours away, never days. The
# longest honest park is a letter built the evening before for tomorrow's
# slot (under a day). A hold parked further out than this is not waiting
# for a slot: it is stuck, and nothing should treat it as "scheduled".
# jfasbender, Oct 19 - Nov 1 2026: a source-contract review hold parked a
# year out exempted her from the missed-letter alarm for 13 days.
PARK_HORIZON_HOURS = 36


def parked_too_far_out(reason, now=None) -> bool:
    """True when this hold cannot be an ordinary letter waiting for its
    slot: a source-contract review hold, or a release time more than
    PARK_HORIZON_HOURS away. Unreadable release times are left to
    freeze_overdue_by (which already calls them overdue)."""
    meta = freeze_meta(reason)
    if meta.get('source_contract_hold'):
        return True
    stamp = meta.get('release_at')
    if not stamp:
        return False
    try:
        release_at = datetime.fromisoformat(str(stamp))
        if release_at.tzinfo is None:
            release_at = release_at.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return False
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return release_at > now + timedelta(hours=PARK_HORIZON_HOURS)


def freeze_overdue_by(reason, minutes, now=None, user=None) -> bool:
    """True when a freeze/advance-snapshot hold's OWN release_at is more
    than `minutes` in the past. Unlike `freeze_due` (which only asks
    "has release started"), this measures HOW overdue a still-unsent
    hold is, for the late-letter guard (LATE_LETTER_GUARD, 2026-09-26):
    the missed-digest watchdog stops exempting a parked family once it
    is this overdue, and the scheduler's catch-up loop stops deferring
    to a hold this stale.

    An unreadable/missing release_at is treated as overdue (matching
    `freeze_due`'s own "unreadable is DUE" rule) rather than exempt
    forever — a hold with no readable release_at is already being
    treated as immediately sendable everywhere else, so there is no
    stamp here to be lenient about.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    stamp = freeze_meta(reason).get('release_at')
    if not stamp:
        return True
    try:
        release_at = datetime.fromisoformat(str(stamp))
        if release_at.tzinfo is None:
            release_at = release_at.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return True
    if user is not None:
        # Same clock-change correction as freeze_due, so a legacy hold
        # parked an hour early is not called late (or discarded) an hour
        # before the releaser will actually send it.
        try:
            corrected = dst_corrected_release_at(freeze_meta(reason), user)
        except Exception:  # noqa: BLE001
            corrected = None
        if corrected is not None:
            release_at = corrected
    return now > release_at + timedelta(minutes=minutes)


def first_letters_hold_due_now(db, user_id, reason) -> bool:
    """An OVERNIGHT-HELD row (overnight_hold.maybe_park) for a family inside
    their first two letters is due the moment the releaser sees it. The
    rule that parked it no longer applies to those letters (founder
    2026-09-02, Kristin Pinnell: promised 7:30pm, parked until 6am), and
    a row parked before that rule shipped must not sit until morning
    either. A freeze pre-build (release at the slot) and an advance
    snapshot are untouched. Fail-closed to False (waits as before)."""
    try:
        meta = freeze_meta(reason)
        if not meta.get('overnight_hold'):
            return False
        if str(reason or '').startswith(ADVANCE_SNAPSHOT_PREFIX):
            return False
        import overnight_hold
        return overnight_hold.never_had_a_letter(db, {'id': user_id})
    except Exception:
        return False


def automatic_snapshot_expired(reason, now=None) -> bool:
    """Fail closed when an automatic snapshot missed its delivery day.

    A malformed legacy first-letter hold keeps its historical send-now
    behavior. Automatic ledger snapshots cannot safely send without a valid
    slot or more than one bounded recovery window after that slot.
    """
    if not str(reason or '').startswith(ADVANCE_SNAPSHOT_PREFIX):
        return False
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    stamp = freeze_meta(reason).get('release_at')
    try:
        release_at = datetime.fromisoformat(str(stamp or ''))
        if release_at.tzinfo is None:
            release_at = release_at.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return True
    return now > release_at + timedelta(
        hours=ADVANCE_SNAPSHOT_MAX_LAG_HOURS)


def automatic_snapshot_has_rendered_rows(reason, html) -> bool:
    """A live-ledger snapshot may release only if its saved body has a row.

    The one-brain renderer stamps every operational row with this marker.
    Reading the final stored HTML also protects snapshots built before the
    build-time zero-row interlock existed; metadata can overcount rows that
    the renderer later removed.
    """
    if not str(reason or '').startswith(ADVANCE_SNAPSHOT_PREFIX):
        return True
    body = str(html or '')
    return ('data-dn-one-brain-row="1"' in body
            or 'data-dn-classroom-opening="1"' in body)


def automatic_snapshot_is_no_send(reason) -> bool:
    """A timed marker reserves a slot whose known rows all begin after 90d."""
    return (str(reason or '').startswith(ADVANCE_SNAPSHOT_PREFIX)
            and freeze_meta(reason).get('no_send') == 'horizon_empty')


def horizon_empty_marker_state(reason, user, now=None):
    """Return (pending|due|stale|invalid, intended slot ISO).

    A service proof belongs to one scheduled slot. The marker must carry two
    valid aware instants, preserve the one-minute release offset, and, once
    due, name the user's current scheduled slot. Malformed or prior-slot
    markers never become today's proof.
    """
    if not automatic_snapshot_is_no_send(reason):
        return 'invalid', None
    if not isinstance(user, dict) or not user.get('id'):
        return 'invalid', None
    meta = freeze_meta(reason)
    try:
        slot_at = datetime.fromisoformat(
            str(meta.get('slot_at') or '').replace('Z', '+00:00'))
        release_at = datetime.fromisoformat(
            str(meta.get('release_at') or '').replace('Z', '+00:00'))
        if slot_at.tzinfo is None or release_at.tzinfo is None:
            return 'invalid', None
    except (TypeError, ValueError):
        return 'invalid', None
    slot_utc = slot_at.astimezone(timezone.utc)
    release_utc = release_at.astimezone(timezone.utc)
    overnight = bool(meta.get('overnight_hold'))
    if overnight:
        try:
            import overnight_hold
            release_local = release_utc.astimezone(overnight_hold._tz(user))
            morning_release = release_local.replace(
                hour=overnight_hold.MORNING_HOUR,
                minute=0,
                second=0,
                microsecond=0,
            ) + timedelta(seconds=overnight_hold.RELEASE_DELAY_SECONDS)
            valid_morning = release_local == morning_release
        except Exception:
            valid_morning = False
        if (not valid_morning
                or not (timedelta(0) < release_utc - slot_utc
                        <= timedelta(hours=24))):
            return 'invalid', None
        stale_after = release_utc + timedelta(
            hours=ADVANCE_SNAPSHOT_MAX_LAG_HOURS)
    else:
        earliest_release = slot_utc + timedelta(
            seconds=RELEASE_DELAY_SECONDS)
        stale_after = slot_utc + timedelta(
            hours=ADVANCE_SNAPSHOT_MAX_LAG_HOURS)
        if not (earliest_release <= release_utc <= stale_after):
            return 'invalid', None
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now_utc = now.astimezone(timezone.utc)
    slot_iso = slot_utc.isoformat()
    if now_utc < release_utc:
        return 'pending', slot_iso
    if now_utc > stale_after:
        return 'stale', slot_iso
    try:
        import digest_recovery
        local_slot = slot_utc.astimezone(digest_recovery._tz(user))
        configured = set(digest_recovery.slot_times(user))
        valid_slot = (
            (local_slot.hour, local_slot.minute) in configured
            and local_slot.second == 0
            and local_slot.microsecond == 0)
    except Exception:
        return 'invalid', slot_iso
    if not valid_slot:
        return 'stale', slot_iso
    return 'due', slot_iso


def slot_and_release_at_for(user, now=None):
    """Return one intended slot and its release time from the same decision."""
    import digest_recovery
    now = now or datetime.now(timezone.utc)
    slot = digest_recovery.scheduled_send_local(user, now)
    local_now = now.astimezone(slot.tzinfo)
    intended_slot = slot
    if slot <= local_now:
        if prebuild_enabled() and user_on_prebuild(user):
            release = now + timedelta(seconds=RELEASE_DELAY_SECONDS)
        else:
            intended_slot = digest_recovery.next_day_slot_local(user, slot)
            release = intended_slot + timedelta(seconds=RELEASE_DELAY_SECONDS)
    else:
        release = intended_slot + timedelta(seconds=RELEASE_DELAY_SECONDS)
    return (intended_slot.astimezone(timezone.utc).isoformat(),
            release.astimezone(timezone.utc).isoformat())


def release_at_for(user, now=None) -> str:
    """The customer's next send slot, plus the small post-slot delay,
    as an aware-UTC ISO string.

    Today's slot if still ahead. If today's slot already passed:
    FIRST_LETTER_FREEZE only waits until tomorrow (byte-identical);
    DIGEST_PREBUILD_ENABLED releases in RELEASE_DELAY_SECONDS so a
    late recovery is not parked until tomorrow morning."""
    return slot_and_release_at_for(user, now)[1]


def slot_at_for(user, now=None) -> str:
    """The scheduled slot today's normal/recovery run is serving."""
    return slot_and_release_at_for(user, now)[0]


def _utc_stamp(value):
    if isinstance(value, datetime):
        parsed = value
    else:
        raw = str(value or '').strip().replace('Z', '+00:00')
        if not raw:
            raise RuntimeError('advance build job has no creation time')
        try:
            parsed = datetime.fromisoformat(raw)
        except (TypeError, ValueError) as err:
            raise RuntimeError(
                'advance build job has an invalid creation time') from err
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def require_advance_build_context(db, user, job_id, now=None):
    """Bind an automatic build to the slot it was dispatched to serve."""
    if not db or not job_id or not hasattr(db, 'get_digest_job'):
        raise RuntimeError('advance build job cannot be verified')
    job = db.get_digest_job(job_id)
    if not job:
        raise RuntimeError('advance build job does not exist')
    if str(job.get('trigger_source') or '').strip() != 'freeze_build':
        raise RuntimeError('job is not an advance snapshot build')

    import digest_recovery
    created_at = _utc_stamp(job.get('created_at'))
    now = _utc_stamp(now or datetime.now(timezone.utc))
    slot = digest_recovery.scheduled_send_local(user, created_at)
    created_local = created_at.astimezone(slot.tzinfo)
    if created_local < slot - timedelta(hours=lead_hours()):
        raise RuntimeError('advance build job started outside its lead window')
    if created_local >= slot - timedelta(minutes=MIN_LEAD_MINUTES):
        raise RuntimeError('advance build job started too close to its slot')
    if now >= slot.astimezone(timezone.utc):
        raise RuntimeError('advance build scheduled slot has passed')
    release_at = slot + timedelta(seconds=RELEASE_DELAY_SECONDS)
    return {
        'delivery_day': slot.strftime('%Y-%m-%d'),
        'slot_at': slot.astimezone(timezone.utc).isoformat(),
        'release_at': release_at.astimezone(timezone.utc).isoformat(),
        'job_id': str(job_id),
    }


def alert_advance_failure(subject, body):
    """Advance delivery failures are never hidden by the legacy alert flag."""
    try:
        from notifications import send_alert_email
        send_alert_email(str(subject or ''), str(body or ''))
        return True
    except Exception as err:  # noqa: BLE001
        print(f'[advance-snapshot] founder alert failed: {err}')
        return False


# ------------------------------------------------------------ eligibility

def letters_sent(db, user_id):
    """digest_history rows for this user. None on a read error — the
    caller treats unknown as NOT a first-letters family (fail toward
    today's behavior; the deep read fails the other way on purpose,
    because its harm direction is the opposite)."""
    # 2026-09-09: was a raw SELECT against a raw SQLite handle (SQLite-only
    # placeholders); now database.py/database_pg.py's count_digest_history,
    # which already returns None on a read error the same way this did.
    return db.count_digest_history(user_id)


def within_first_letters(db, user_id) -> bool:
    n = letters_sent(db, user_id)
    return n is not None and n < freeze_count()


def open_freeze_hold(db, user_id):
    """The newest parked or releasing row IF it is a timed snapshot."""
    try:
        getter = getattr(db, 'get_active_hold_for_user', None)
        row = (getter(user_id) if getter
               else db.get_open_hold_for_user(user_id))
    except Exception:
        return None
    if row and is_freeze_hold(row.get('reasons')):
        if _retire_source_contract_hold(db, row):
            return None
        return row
    return None


def _retire_source_contract_hold(db, row) -> bool:
    """A source-contract review hold (a letter parked because one of its
    See email links failed the delivery check) is never a letter that will
    send: it waits on a person, with a release time a year out. It must not
    block the family's next letters. Seen by any later build, a still-waiting
    one is retired (held -> superseded, the same CAS the reject lever uses)
    and True is returned, so the caller builds a fresh letter. A hold that
    is releasing or partly sent is left alone. Fail-safe: False on any error.

    jfasbender, Oct 19 - Nov 1 2026: one over-long link parked her letter
    for review and that hold blocked every scheduled and catch-up build for
    13 days with no alert (the watchdog read the year-out release time as
    'parked, not late')."""
    try:
        if (row.get('status') or '') != 'held':
            return False
        if not freeze_meta(row.get('reasons')).get('source_contract_hold'):
            return False
        if db.transition_held_digest_status(row.get('id'), 'held', 'superseded'):
            print(f"[freeze] hold_id={row.get('id')} retired: a source-contract "
                  "review hold never blocks the family's next letter")
            return True
        return False
    except Exception as e:  # noqa: BLE001
        print(f"[freeze] source-contract hold retire check failed: {e}")
        return False


def _store_row_count(db, user_id, today_iso):
    try:
        actions = list(db.get_open_action_items(user_id, as_of=today_iso) or [])
    except Exception:
        actions = []
    try:
        events = list(db.get_week_ahead_events(user_id, as_of=today_iso) or [])
    except Exception:
        events = []
    return len(actions) + len(events)


def maybe_release_wasted_lookback(db, user, now=None):
    """Give a first-letters family with an EMPTY store their May 1 deep
    look back. The claim is one-per-life and theirs was spent on a build
    that persisted ~nothing (the 2026-08-26..30 vendor outage). Only
    fires inside the freeze sweep, only for first-letters families, only
    when the store is empty — an account with real rows keeps its spent
    claim. Fail-soft: any error leaves the claim alone."""
    try:
        import oneshot_digest
        now = now or datetime.now(timezone.utc)
        user_id = user.get('id')
        today_iso = now.astimezone(
            timezone.utc).strftime('%Y-%m-%d')
        if not oneshot_digest._lookback_already_claimed(db, user_id):
            return False
        rows = _store_row_count(db, user_id, today_iso)
        if rows > EMPTY_STORE_MAX_ROWS:
            return False
        oneshot_digest._release_may1_lookback(db, user_id)
        print(f"[freeze] released wasted May-1 lookback for "
              f"{user.get('email')} (store rows={rows}) — the freeze "
              f"build will re-run the deep look")
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[freeze] lookback release skipped (non-fatal): {e}")
        return False


def _freeze_jobs_today(db, user, now):
    """How many freeze_build jobs this user already has today (their
    local day). Fail-CLOSED to the cap — an unreadable answer must not
    mint unbounded builds."""
    import digest_recovery
    try:
        day_start = digest_recovery.local_day_start_utc(user, now)
        # A pre-build the duplicate guard SKIPPED never built anything and
        # must not spend one of the two attempts — on 2026-09-02 ten 7am
        # families burned both attempts on skips inside an hour and lost
        # their early build for the day. 2026-09-09: was a raw SELECT
        # against a raw SQLite handle (SQLite-only placeholders); now
        # count_digest_jobs_since's exclude_status parameter.
        count = db.count_digest_jobs_since(
            user.get('id'), 'freeze_build', day_start,
            exclude_status='skipped_duplicate')
        if count is None:
            print(f"[freeze] jobs-today unreadable for {user.get('email')}")
            return 99
        return count
    except Exception as e:  # noqa: BLE001
        print(f"[freeze] jobs-today read failed for "
              f"{user.get('email')}: {e}")
        return 99


def eligible(db, user, now=None):
    """(True, '') when this family should get a freeze build now, else
    (False, why). Every guard fails toward NOT freezing — without
    prebuild the slot then builds normally, which is today's behavior.
    With prebuild on, scheduled will not write, so too-close / past-slot
    still freeze (cap 2 per local day)."""
    import digest_recovery
    now = now or datetime.now(timezone.utc)
    email = (user.get('email') or '').lower()
    on_prebuild = user_on_prebuild(user)

    automatic = automatic_advance_enabled_for(user, db=db)
    legacy = freeze_enabled()
    if not automatic and not legacy:
        return False, 'legacy freeze flag off'

    if on_prebuild:
        accounts = prebuild_accounts()
        if accounts and email not in accounts:
            return False, 'not in DIGEST_PREBUILD_ACCOUNTS'
        if not _is_digest_owner(db, user):
            return False, 'paired partner (primary owns the letter)'
    else:
        accounts = freeze_accounts()
        if not automatic and accounts and email not in accounts:
            return False, 'not in FIRST_LETTER_FREEZE_ACCOUNTS'
        if (not automatic and not within_first_letters(db, user.get('id'))
                and not in_cohort(user, now)):
            return False, 'past the first-letters window'

    quiet = digest_recovery._intentionally_quiet(db, user)
    if quiet:
        return False, f'intentionally quiet ({quiet})'
    if on_prebuild:
        if digest_recovery.has_letter_today(db, user, now):
            return False, 'already has a letter today'
    elif digest_recovery.has_letter_today(db, user, now, upcoming=True):
        return False, 'already has a letter today'
    if open_freeze_hold(db, user.get('id')):
        return False, 'frozen letter already waiting'
    if digest_recovery._job_running(db, user):
        return False, 'a digest job is already running'
    if _freeze_jobs_today(db, user, now) >= 2:
        return False, 'freeze attempts for today spent'

    slot = digest_recovery.scheduled_send_local(user, now)
    local_now = now.astimezone(slot.tzinfo)
    too_close = local_now >= slot - timedelta(minutes=MIN_LEAD_MINUTES)
    if too_close and not on_prebuild:
        return False, 'too close to (or past) the slot'
    if not too_close and local_now < slot - timedelta(hours=lead_hours_for(user)):
        return False, 'slot still outside the lead window'
    if not on_prebuild and _letter_within_hours(db, user, now, RECENT_LETTER_HOURS):
        return False, 'already has a letter today'
    return True, ''


# ------------------------------------------------------------------ sweep

def _is_digest_owner(db, user) -> bool:
    """True when this user is the one the scheduler would run a digest
    for. A paired partner shares the primary's letter — dispatching
    them too would send a second copy. No household = they are the
    only writer (legacy per-user cron). Fail toward True so a
    unreadable household row does not drop a solo family."""
    try:
        hh_id = (user or {}).get('household_id')
        if not hh_id:
            return True
        hh = db.fetch_household(hh_id) or {}
        primary = hh.get('primary_user_id')
        if not primary:
            return True
        return primary == (user or {}).get('id')
    except Exception:
        return True


def prebuild_covers(db, user) -> bool:
    """True when prebuild will actually write this family's letter.
    skip_scheduled_write must match this, or a family we skip at 7:00
    and never freeze gets nothing. Same onboarded test as the
    scheduler (flag OR a prior send), primary only."""
    if not user or not user_on_prebuild(user):
        return False
    if not _is_digest_owner(db, user):
        return False
    hh_id = user.get('household_id')
    if hh_id:
        try:
            return bool(db.household_is_onboarded(hh_id))
        except Exception:
            return False
    if user.get('onboarding_complete'):
        return True
    n = letters_sent(db, user.get('id'))
    return bool(n)


def _prebuild_candidates(db):
    """Primaries of every household the scheduler would load.

    A blip on a leftover NULL-household row must not throw away the
    household primaries already collected, and must not leave skip
    blocking 7:00 for a fleet freeze never saw."""
    global _household_list_failed
    ids = []
    seen = set()
    try:
        households = db.get_active_households() or []
        _household_list_failed = False
    except Exception as e:  # noqa: BLE001
        print(f"[freeze] household candidate list failed: {e}")
        _household_list_failed = True
        return ids
    for hh in households:
        uid = hh.get('primary_user_id')
        hh_id = hh.get('id')
        if not uid or uid in seen:
            continue
        try:
            if not db.household_is_onboarded(hh_id):
                continue
        except Exception:
            continue
        ids.append(uid)
        seen.add(uid)
    try:
        # 2026-09-11: was a raw SELECT against a raw SQLite handle; now a
        # real method on both backends (plain equality filter, no dialect
        # gotchas).
        legacy_ids = db.legacy_active_user_ids_without_household()
        for uid in legacy_ids:
            try:
                if uid in seen:
                    continue
                user = db.get_user(uid)
                if prebuild_covers(db, user):
                    ids.append(uid)
                    seen.add(uid)
            except Exception as e:  # noqa: BLE001
                print(f"[freeze] legacy candidate skipped (non-fatal): {e}")
    except Exception as e:  # noqa: BLE001
        print(f"[freeze] legacy candidate scan skipped (non-fatal): {e}")
    return ids


def _candidates(db):
    """Users who could be in their first-letters window. One indexed
    query; per-user guards run in eligible(). 30-day recency keeps this
    from scanning dormant accounts forever.

    When FREEZE_COHORT_HOURS is set, active families are added too — the
    hour test needs each user's own timezone, so it cannot be done in
    SQL; in_cohort() does it per user inside eligible(). Order is
    preserved with first-letters families FIRST, because
    MAX_DISPATCH_PER_TICK is small and a brand-new customer's first
    letter must never queue behind the wave."""
    if prebuild_enabled():
        return _prebuild_candidates(db)
    ids = []
    seen = set()
    try:
        # 2026-09-09: was two raw SELECTs against a raw SQLite handle (one
        # using SQLite's datetime('now', ...), which has no Postgres
        # equivalent by that name); now real methods on both backends.
        if freeze_enabled():
            for uid in db.first_letters_candidate_user_ids(
                    freeze_count(), recent_days=30):
                if uid not in seen:
                    seen.add(uid)
                    ids.append(uid)
            if cohort_hours():
                for uid in db.active_onboarded_user_ids():
                    if uid not in seen:
                        seen.add(uid)
                        ids.append(uid)
        for email in automatic_advance_scope():
            try:
                user = db.get_user_by_email_ci(email) or {}
            except Exception:
                user = {}
            user_id = user.get('id')
            if (user_id and user_id not in seen
                    and user.get('is_active', 1)
                    and automatic_advance_enabled_for(user, db=db)):
                seen.add(user_id)
                ids.append(user_id)
        return ids
    except Exception as e:  # noqa: BLE001
        print(f"[freeze] candidate query failed: {e}")
        return ids


def _dispatch(db, user_id):
    """Run the real pipeline with trigger_source='freeze_build', same
    household-vs-user shape as digest_recovery._dispatch."""
    job_id = db.create_digest_job(user_id, trigger_source='freeze_build')

    hh_id = None
    try:
        user = db.get_user(user_id) or {}
        candidate = user.get('household_id')
        if candidate:
            hh = db.fetch_household(candidate) or {}
            if hh.get('primary_user_id') == user_id:
                hh_id = candidate
    except Exception:
        hh_id = None

    def _run():
        try:
            if hh_id:
                from main import run_digest_for_household
                run_digest_for_household(
                    hh_id, job_id=job_id,
                    _job_trigger_source='freeze_build')
            else:
                from main import run_digest_for_user
                run_digest_for_user(
                    user_id, job_id=job_id,
                    _job_trigger_source='freeze_build')
        except Exception as e:  # noqa: BLE001
            print(f"[freeze] build {job_id} failed: {e}")
        finally:
            with _in_flight_lock:
                _in_flight.discard(user_id)

    threading.Thread(target=_run, daemon=True).start()
    return job_id


def freeze_tick(db, now=None):
    """Watchdog-sweep rider. Never raises."""
    out = {'checked': 0, 'dispatched': 0, 'skips': []}
    try:
        if not freeze_enabled() and not automatic_advance_scope():
            out['skips'].append('flag off')
            return out
        now = now or datetime.now(timezone.utc)
        # Reviewer rejects first: a discarded row frees the family to
        # rebuild on this same tick.
        out['discarded'] = discard_rejected_holds(db)
        for user_id in _candidates(db):
            if out['dispatched'] >= MAX_DISPATCH_PER_TICK:
                break
            user = db.get_user(user_id)
            if not user:
                continue
            out['checked'] += 1
            ok, why = eligible(db, user, now)
            if not ok:
                out['skips'].append(f"{user.get('email')}: {why}")
                continue
            with _in_flight_lock:
                if user_id in _in_flight:
                    continue
                _in_flight.add(user_id)
            # First-letters-only rescue: an established cohort family
            # has a full store and must never spend a deep-lookback.
            if within_first_letters(db, user_id):
                maybe_release_wasted_lookback(db, user, now)
            job_id = _dispatch(db, user_id)
            out['dispatched'] += 1
            automatic = automatic_advance_enabled_for(user, db=db)
            label = ('stores an automatic snapshot' if automatic
                     else 'parks for review')
            print(f"[freeze] build dispatched for {user.get('email')} "
                  f"(job {job_id}) — {label}, sends at their slot")
        # ONE LINE PER PASS, even when nothing happened. A tick that skips
        # every candidate was previously silent, which is
        # indistinguishable from a tick that never ran — and "did the
        # freeze fire?" is the only question that matters on the morning
        # a new family's letter is due. The skip reasons carry each
        # family's own window, so this line also answers "what timezone
        # are they in" without a database read.
        if out['checked'] or out['skips']:
            print(f"[freeze] tick checked={out['checked']} "
                  f"dispatched={out['dispatched']} "
                  f"discarded={out.get('discarded') or 0} "
                  f"skips={'; '.join(out['skips'][:6]) or 'none'}")
    except Exception as e:  # noqa: BLE001
        print(f"[freeze] tick failed (non-fatal): {e}")
        out['skips'].append(f'tick error: {e}')
    return out


# --------------------------------------------------- pipeline integration

FOUNDER_TEST_EMAIL = 'alixgrosbard@gmail.com'
_founder_test_users = set()
_founder_test_lock = threading.Lock()


def request_founder_test(user):
    """Mark the founder's NEXT freeze build as a test park (2026-09-02):
    the letter is built from her real inbox and parked with every normal
    review surface, but the releaser NEVER mails it; at release time it
    is superseded. Only the founder's own account may be marked. The
    marker lives in this process, so a watchdog retry of a killed test
    build has no marker and fails closed (no early send)."""
    if (user or {}).get('email', '').strip().lower() != FOUNDER_TEST_EMAIL:
        return False
    with _founder_test_lock:
        _founder_test_users.add(user['id'])
    return True


def _take_founder_test(user) -> bool:
    if (user or {}).get('email', '').strip().lower() != FOUNDER_TEST_EMAIL:
        return False
    with _founder_test_lock:
        if user.get('id') in _founder_test_users:
            _founder_test_users.discard(user['id'])
            return True
    return False


def is_founder_test_hold(reason) -> bool:
    """A parked letter that exists to be looked at and edited, never
    mailed. Reviewable in every surface; the releaser supersedes it."""
    return (is_reviewable_freeze_hold(reason)
            and bool(freeze_meta(reason).get('founder_test')))


def maybe_mark_sender(sender, db, user, job_id, trigger_source=None):
    """Called where main builds the DigestSender.

    freeze_build: park when the family is in the first-letters window,
    its configured advance-build cohort, or on prebuild (every family).
    recovery: park when they are on prebuild — a miss must not send
    live at recovery time; the releaser owns the send.

    Fail-open without prebuild = no stamp = the build sends immediately
    (early but delivered). With prebuild, stamp `_freeze_must_park` so
    digest_sender refuses to send if the park itself fails."""
    on_prebuild = False
    try:
        if not freeze_enabled() or not job_id:
            return False
        on_prebuild = user_on_prebuild(user)
        if trigger_source is None:
            job = db.get_digest_job(job_id) if hasattr(
                db, 'get_digest_job') else None
            trigger = ((job or {}).get('trigger_source') or '').strip()
        else:
            trigger = str(trigger_source or '').strip()
        if trigger == 'freeze_build':
            if _take_founder_test(user):
                _slot_at, _release_at = slot_and_release_at_for(user)
                sender._freeze_park = {
                    'slot_at': _slot_at,
                    'release_at': _release_at,
                    'user_email': user.get('email') or '',
                    'founder_test': True,
                }
                print(f"[freeze] founder TEST park armed for job {job_id}: "
                      "parks for review, never mails")
                return True
            if on_prebuild:
                if not _is_digest_owner(db, user):
                    return False
            elif (not within_first_letters(db, user.get('id'))
                  and not in_cohort(user)):
                return False
            _slot_at, _release_at = slot_and_release_at_for(user)
            sender._freeze_park = {
                'slot_at': _slot_at,
                'release_at': _release_at,
                'user_email': user.get('email') or '',
            }
            if on_prebuild:
                sender._freeze_must_park = True
            return True
        if trigger == 'recovery' and on_prebuild:
            if not prebuild_covers(db, user):
                return False
            _slot_at, _release_at = slot_and_release_at_for(user)
            sender._freeze_must_park = True
            sender._freeze_park = {
                'slot_at': _slot_at,
                'release_at': _release_at,
                'user_email': user.get('email') or '',
            }
            return True
        return False
    except Exception as e:  # noqa: BLE001
        if on_prebuild:
            try:
                sender._freeze_must_park = True
            except Exception:
                pass
            print(f"[freeze] sender mark failed closed (must not send): {e}")
        else:
            print(f"[freeze] sender mark failed open (sends now): {e}")
        return False


def maybe_mark_advance_sender(sender, db, user, job_id,
                              advance_context=None):
    """Arm an automatic advance snapshot for the live ledger.

    The caller owns the founder-only live flag. This function proves only the
    delivery fact it can know: the job was created by the hours-early builder.
    It does not consult the legacy review flag, first-letter count, or cohort
    window, and it never creates a human approval dependency.
    """
    context = advance_context or require_advance_build_context(
        db, user, job_id)
    if datetime.now(timezone.utc) >= _utc_stamp(context.get('slot_at')):
        raise RuntimeError('advance build finished after its scheduled slot')
    sender._freeze_park = {
        'slot_at': context['slot_at'],
        'release_at': context['release_at'],
        'user_email': user.get('email') or '',
        'automatic_advance_snapshot': True,
    }
    return True


def is_advance_build_job(db, job_id) -> bool:
    """True when this job was explicitly created to build before send time."""
    if not db or not job_id or not hasattr(db, 'get_digest_job'):
        return False
    job = db.get_digest_job(job_id) or {}
    return str(job.get('trigger_source') or '').strip() == 'freeze_build'


def _job_trigger_source(db, job_id, trigger_source=None) -> str:
    if trigger_source is not None:
        return str(trigger_source or '').strip()
    if not db or not job_id or not hasattr(db, 'get_digest_job'):
        return ''
    job = db.get_digest_job(job_id) or {}
    return str(job.get('trigger_source') or '').strip()


def arm_sender_for_job(sender, db, user, job_id, automatic=False,
                       advance_context=None, trigger_source=None):
    """Arm a pre-build snapshot or refuse the early-send path entirely.

    Feature flags may change after the scheduler creates a freeze_build job.
    That race can disable the intended marker, but it may never turn an early
    build into an early customer send. Ordinary jobs remain untouched.
    """
    try:
        trigger = _job_trigger_source(
            db, job_id, trigger_source=trigger_source)
    except Exception:
        if not automatic and not freeze_enabled():
            return False
        raise
    if trigger == 'recovery':
        try:
            return maybe_mark_sender(
                sender, db, user, job_id, trigger_source=trigger)
        except Exception as e:  # noqa: BLE001
            print(f"[freeze] recovery park mark skipped (non-fatal): {e}")
            return False
    try:
        advance_job = (
            trigger == 'freeze_build'
            if trigger_source is not None
            else is_advance_build_job(db, job_id))
    except Exception:
        # An ordinary flag-off send did not opt into the advance subsystem.
        # Preserve its historical fail-open behavior when the optional job
        # lookup is temporarily unavailable. Once either advance mode is
        # active, or this call already knows it is automatic, uncertainty must
        # remain fail-closed so an early build can never become an early send.
        if not automatic and not freeze_enabled():
            return False
        raise
    if not advance_job:
        return False
    if automatic:
        marked = maybe_mark_advance_sender(
            sender, db, user, job_id,
            advance_context=advance_context)
    else:
        marked = maybe_mark_sender(
            sender, db, user, job_id, trigger_source=trigger_source)
    if not (marked and getattr(sender, '_freeze_park', None)):
        raise RuntimeError(
            'advance build cannot arm a parked snapshot; refusing early send')
    return True


def skip_for_open_freeze(db, user_id, job_id=None) -> bool:
    """True when this run should NOT rebuild because a frozen letter is
    already parked for this user — the releaser owns the send. Never
    skips the freeze build itself. A legacy review row is active only while
    its legacy flag is on. An automatic advance snapshot is already the
    sendable letter, so it suppresses a second build even if either feature
    flag changes after parking. Fail-open to False (build as today)."""
    try:
        if job_id:
            try:
                job = db.get_digest_job(job_id)
                if ((job or {}).get('trigger_source') or '') == 'freeze_build':
                    return False
            except Exception:
                pass
        hold = open_freeze_hold(db, user_id)
        if not hold:
            return False
        reason = hold.get('reasons') or ''
        if is_founder_test_hold(reason):
            # A test park never mails, so it must never stop the real
            # letter from being built (and, same reason, must never be
            # treated as a stale park to discard below -- it already
            # retires itself at its own slot, never mailed).
            return False
        # STALE PARK, DISCARD (LATE_LETTER_GUARD, 2026-09-26): the
        # catch-up loop used to defer to an open freeze/advance hold
        # forever, however long past its own release_at it sat. Past
        # STALE_PARK_MINUTES, stop waiting on it -- it is stuck, not
        # "about to send any minute" -- and discard it with the same
        # atomic supersede CAS the reviewer's reject lever
        # (FREEZE_DISCARD_HOLDS / /freeze/discard) already uses, so it
        # cannot release later, behind a fresh catch-up letter, and
        # double-send. Flag off = the exact old behavior (defer
        # forever). Fail-open to deferring on any error.
        #
        # Only a hold that is still just WAITING ('held') with a readable
        # release_at is ever discarded. The lookup above also returns rows
        # that are 'releasing' or partly sent ('released_partial',
        # 'releasing_partial'); superseding one of those and building a
        # fresh letter would mail some recipients twice, so those keep
        # the old deferral. The CAS is always from 'held', so a releaser
        # that claims the row a moment earlier wins and nothing is lost.
        try:
            import late_letter_guard as _llg
            if (_llg.enabled()
                    and (hold.get('status') or '') == 'held'
                    and freeze_meta(reason).get('release_at')
                    and freeze_overdue_by(
                        reason, _llg.STALE_PARK_MINUTES,
                        user=_user_for_dst(db, user_id))):
                if db.transition_held_digest_status(
                        hold.get('id'), 'held', 'superseded'):
                    print(f"[freeze] hold_id={hold.get('id')} discarded: "
                          f"stale parked letter more than "
                          f"{_llg.STALE_PARK_MINUTES}m past its own "
                          "release time; catch-up will build fresh")
                return False
        except Exception as _stale_err:  # noqa: BLE001
            print(f"[freeze] stale-park discard check failed open "
                  f"(deferring as before): {_stale_err}")
        if str(reason).startswith(ADVANCE_SNAPSHOT_PREFIX):
            return True
        return freeze_enabled() and is_reviewable_freeze_hold(reason)
    except Exception as e:  # noqa: BLE001
        print(f"[freeze] open-hold check failed open: {e}")
        return False


def _freeze_build_running(db, user_id) -> bool:
    """True when a freeze write for this family is still in the air.
    Unreadable -> True so 7:00 does not race it into a second letter."""
    if user_id in _in_flight:
        return True
    try:
        # 2026-09-11: was a raw SELECT against a raw SQLite handle; now a
        # real method on both backends.
        return db.has_running_freeze_build_job(user_id)
    except Exception:
        return True


def skip_scheduled_write(db, user_id, job_id=None, user=None) -> bool:
    """True when scheduled/catch_up must not call the writer.

    Flag off, or prebuild off: same as skip_for_open_freeze
    (byte-identical). Prebuild on for this family: scheduled and
    catch_up never write, even with no hold. freeze_build, recovery,
    admin, and direct still write. Fail-open to False."""
    if skip_for_open_freeze(db, user_id, job_id):
        return True
    try:
        if not prebuild_enabled():
            return False
        if user is None:
            user = db.get_user(user_id)
        if not user_on_prebuild(user):
            return False
        if _household_list_failed:
            if _freeze_build_running(db, user_id):
                print("[freeze] scheduled skip — freeze write still in flight")
                return True
            print("[freeze] scheduled skip failed open — "
                  "household candidate list failed")
            return False
        if not job_id:
            return False
        job = db.get_digest_job(job_id) if hasattr(db, 'get_digest_job') \
            else None
        trigger = ((job or {}).get('trigger_source') or '').strip()
        if trigger not in ('scheduled', 'catch_up'):
            return False
        if not _is_digest_owner(db, user):
            return True
        if not prebuild_covers(db, user):
            return False
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[freeze] scheduled-write skip failed open: {e}")
        return False


def abandon_rebuild(db, user_id, job_id=None, where='', user=None):
    """If a frozen letter is parked, or prebuild owns the slot, mark
    this job skipped and return True so the caller returns without
    building. Fail-open to False (build as today) on any error.

    This is the one skip seam. Both run_digest_for_household and
    run_digest_for_user must call it — and the user-path call must sit
    BEFORE the 2.0 live branch, because that branch never returns to
    the household skip.
    """
    try:
        if user is None:
            try:
                user = db.get_user(user_id)
            except Exception:
                user = None
        if not skip_scheduled_write(db, user_id, job_id, user=user):
            return False
        if not job_id:
            job_id = db.create_digest_job(user_id, trigger_source='direct')
        loc = where or f'user {user_id}'
        print(f"[freeze] skipping {loc} digest build (job {job_id}) "
              f"— freeze/prebuild owns this letter")
        try:
            db.complete_digest_job(
                job_id, status='skipped',
                error='skipped: freeze/prebuild owns this letter')
        except Exception as mark_err:  # noqa: BLE001
            print(f"[freeze] job mark failed (non-fatal): {mark_err}")
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[freeze] skip check failed open (building): {e}")
        return False


# ---------------------------------------------------------- founder note

def log_review_manifest(hold_id, user_email, subject, release_at_iso,
                        parsed_data=None, html=''):
    """Log COUNTS ONLY for a parked letter, never its contents.

    This used to print every row title, kid tag, opener and description
    of every parked letter into the Render log. On 2026-09-01 that log
    carried medication notes and insurance codes from customers'
    letters. A hosting provider's log pipeline is a third party; a kid's
    medical detail does not belong there. The reviewer reads the letter
    itself at /admin/freeze/view (or the parked-letter review email);
    the log only says that a letter was parked and how big it is.

    Prefixed `[freeze-review]`, BEGIN/END kept so existing greps still
    find the run. Fail-soft; the park stands even if this logging
    fails."""
    try:
        pd = parsed_data or {}
        events = len(pd.get('events') or [])
        todos = len(pd.get('action_items') or [])
        rows = (events + todos
                + len(pd.get('schedule_changes') or [])
                + len(pd.get('items_to_bring') or []))
        localpart = (user_email or '').split('@')[0]
        print(f"[freeze-review] BEGIN hold_id={hold_id} "
              f"user={localpart} releases_at={release_at_iso}")
        print(f"[freeze-review] hold_id={hold_id} user={localpart} "
              f"rows={rows} events={events} todos={todos} "
              f"html_bytes={len(html or '')} "
              f"emails_read={pd.get('_email_count')} "
              f"subject_len={len(subject or '')}")
        print(f"[freeze-review] END hold_id={hold_id}")
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[freeze] review manifest failed (non-fatal): {e}")
        return False


def discard_hold_ids() -> set:
    """FREEZE_DISCARD_HOLDS — the reviewer's reject lever.

    A comma list of hold ids the sweep must throw away instead of
    releasing. Set it (Render env) after reading a `[freeze-review]`
    manifest that is wrong; the sweep marks those rows superseded, and
    because no open hold remains the next tick rebuilds the letter from
    scratch. Read at call time; an id that no longer exists is a no-op.

    This is the reject half of review. There is deliberately no approve
    half: silence releases the letter at her slot, because a reviewer
    who never got to it must never cost a customer her briefing."""
    raw = (os.environ.get('FREEZE_DISCARD_HOLDS') or '').strip()
    out = set()
    for part in raw.replace(' ', '').split(','):
        if part:
            out.add(part)
    return out


def discard_rejected_holds(db) -> int:
    """Supersede every held freeze row named in FREEZE_DISCARD_HOLDS so
    it never sends and the next tick rebuilds. Returns how many."""
    ids = discard_hold_ids()
    if not ids:
        return 0
    dropped = 0
    try:
        for row in (db.list_held_digests(status='held', limit=200) or []):
            if not is_reviewable_freeze_hold(row.get('reasons')):
                continue
            if str(row.get('id')) not in ids:
                continue
            if db.transition_held_digest_status(
                    row['id'], 'held', 'superseded'):
                dropped += 1
                print(f"[freeze] hold_id={row['id']} DISCARDED by reviewer "
                      f"(FREEZE_DISCARD_HOLDS); will rebuild")
    except Exception as e:  # noqa: BLE001
        print(f"[freeze] discard pass failed (non-fatal): {e}")
    return dropped
