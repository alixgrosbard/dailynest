"""Entitlement — the ONE definition of "is this account entitled to service".

Why this file exists (2026-07-29, Richard Brummer incident):
`Database.get_active_users` / `get_active_households` are literally
`WHERE is_active = 1` with NO entitlement check, and the scheduler's send
path only ever skipped an EXPLICIT Stripe cancellation. A correct
entitlement predicate already existed in the codebase — the win-back
segment query (`Database.disengaged_winback_segment`) — but it lived as a
SQL literal inside that one method, so the send path never got it. 14
accounts whose trial had expired with no subscription kept receiving
digests, several for 30+ days past expiry, until a customer emailed the
founder to ask us to stop.

The fix is not "write the check again in the scheduler" — that's how the
two definitions drift apart and the bug comes back. Both callers now build
their SQL from the single `_PREDICATE` template below.

ENTITLED = a live subscription OR grandfathered OR still inside the trial:
    stripe_subscription_id IS NOT NULL
    OR grandfathered = 1
    OR (trial_ends_at IS NOT NULL AND trial_ends_at > now)
NULL trial_ends_at is handled by the explicit IS NOT NULL — a user with no
subscription and no trial date is NOT entitled.

Flag: ENTITLEMENT_ENFORCEMENT_ENABLED (env, read at CALL time so a Render
flip takes effect on the next scheduler pass with no redeploy). Default OFF
= today's behavior, byte-identical: every is_active=1 household still gets
its digest. Flag ON = the scheduler skips the scheduled + catch-up send for
an unentitled household and records ONE `digest_quality_events` row per
household per local day (kind='digest_skipped_unentitled'). Rollback =
unset the env var.

Second flag: ENTITLEMENT_WARN_INTERLOCK (2026-08-07, the 11-account
incident). Default OFF = today's behavior. ON, the gate above may only stop
a digest for a customer we can PROVE was warned first
(users.trial_ending_email_sent_at / trial_ending_final_email_sent_at). With
no such evidence the digest is sent anyway and the override is recorded
(kind='digest_sent_unwarned_override'). Eleven customers were cut off for
seven days with no email and no alert because nothing required the notice
to precede the gate; this is that requirement.

This module NEVER deactivates an account, sends email, or mutates customer
data. It is a read-only predicate plus an append-only telemetry write.
"""

import os

# The single source of truth. `{a}` is the table alias, `{now}` the
# dialect's "now" expression. Change the entitlement rule HERE and both the
# win-back segment and the send-path gate move together.
_PREDICATE = (
    "{a}.stripe_subscription_id IS NOT NULL "
    "OR {a}.grandfathered = 1 "
    "OR ({a}.trial_ends_at IS NOT NULL AND {a}.trial_ends_at > {now})"
)

# database.py is SQLite; database_pg.py is Postgres. Same predicate, same
# semantics; only the clock expression differs (this mirrors the split that
# already existed between the two copies of the win-back query).
_NOW_SQL = {
    'sqlite': "datetime('now')",
    'postgres': "(NOW() AT TIME ZONE 'UTC')",
}

# digest_quality_events.kind for a deliberate entitlement skip.
SKIP_KIND = 'digest_skipped_unentitled'

# digest_quality_events.kind for a skip the WARNING INTERLOCK refused to
# perform: the account is unentitled, but we have no evidence we ever told
# them their digests were about to stop, so the digest went out anyway.
OVERRIDE_KIND = 'digest_sent_unwarned_override'


def entitled_sql(alias: str = 'u', dialect: str = 'sqlite') -> str:
    """The parenthesized entitlement predicate for `alias`, ready to drop
    into a WHERE clause. Constant text only — no caller input is
    interpolated (alias/dialect come from our own code)."""
    now = _NOW_SQL.get(dialect)
    if now is None:
        raise ValueError(f"unknown dialect {dialect!r}")
    return '(' + _PREDICATE.format(a=alias, now=now) + ')'


def enforcement_enabled() -> bool:
    """Env kill switch, read at call time. Default OFF."""
    v = (os.environ.get('ENTITLEMENT_ENFORCEMENT_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def warn_interlock_enabled() -> bool:
    """THE WARNING INTERLOCK kill switch (ENTITLEMENT_WARN_INTERLOCK), read at
    call time. Default OFF = today's behavior exactly.

    Accepted ON values are exactly '1', 'true', 'yes', 'on' (the house idiom).
    Anything else — 'y', 'enabled', 'ON ' with a stray character — reads as
    OFF, which means the gate keeps cutting customers off while whoever set
    it believes the interlock is running. There is no typo-tolerant parse
    anywhere in this codebase and this is not the place to invent one; the
    check is `/admin/flags`, where such a value shows as set-but-off."""
    v = (os.environ.get('ENTITLEMENT_WARN_INTERLOCK') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def silence_visibility_enabled() -> bool:
    """ENTITLEMENT_SILENCE_VISIBILITY, read at call time. Default OFF.

    ONE flag for BOTH reporting halves — the founder's daily roll-up
    (morning_report.entitlement_gate_state) and digest_qa's known-silence
    suppression — so they can never be half-on. Suppressing gated accounts
    from the nightly mystery list while the roll-up stays dark would be
    strictly worse than the incident it fixes.
    """
    v = (os.environ.get('ENTITLEMENT_SILENCE_VISIBILITY') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def warning_evidence(db, user_id: str, household_id=None):
    """(warned, when) — did we ever TELL this customer their digests were
    about to stop?

    ONE definition, used by both the interlock below and the founder's daily
    roll-up (morning_report.entitlement_gate_state), so the two can never
    disagree about who was warned. Evidence is
    `users.trial_ending_email_sent_at` / `trial_ending_final_email_sent_at`
    (drip_scheduler.process_trial_ending_emails stamps them), evaluated over
    the HOUSEHOLD when one is given because that is the billing unit and the
    trial clock sits on whichever member's row carries it.

    Fail-open IN THE CUSTOMER'S FAVOUR: an unreadable row, a missing column,
    or any error returns (False, None) = "no evidence", which makes the
    interlock KEEP sending. We would rather send one extra digest to an
    expired trial than cut off a customer who was never told.

    PORTING NOTE FOR database_pg (dual_write.py Phase 3): `database_pg` has
    no `entitlement_warning_evidence`. On that backend every account would
    read NEVER WARNED, which with the interlock on turns the entitlement gate
    into a total no-op — and `record_override_if_applicable` swallows its own
    exception before writing, so it would send forever with no audit row and
    no visible reason. The direction is the safe one, but it is a NEW SILENT
    STATE. Port this method with the Postgres schema, not after it.
    """
    try:
        ev = db.entitlement_warning_evidence(user_id, household_id=household_id)
    except Exception as e:                        # noqa: BLE001 — fail-open
        print(f"[entitlement] warning-evidence read failed for {user_id} "
              f"(treating as NOT warned): {e}")
        return (False, None)
    if not ev:
        return (False, None)
    return (bool(ev.get('warned')), ev.get('at'))


def should_skip_send(db, user_id: str, household_id=None) -> bool:
    """True iff the scheduled send should be skipped because the account is
    not entitled AND enforcement is on.

    Household-level when a household_id is given, because the HOUSEHOLD is
    the billing unit: a paired household's Stripe subscription can sit on
    either member's user row (or be mirrored onto the households row), so a
    primary-only check could go dark on a household that is actually paying.
    Falls back to the per-user check when there's no household.

    THE WARNING INTERLOCK (2026-08-07, the 11-account incident): with
    ENTITLEMENT_WARN_INTERLOCK on, an unentitled account is skipped ONLY if
    we have evidence we told them first. Eleven customers who had been
    getting digests for weeks went silent on 29-31 July with no email, no
    alert, and no way to tell it from a breakage; the trial-ending notice
    that exists precisely so "the customer's first signal isn't the product
    going quiet" had never been sent to any of them (TRIAL_ENDING_EMAIL_
    ENABLED off + CRM_EMAILS_PAUSED on). Nothing in the code required the
    two to be in that order. Now something does. It lives HERE, not in the
    scheduler, so every caller moves together — including
    missed_digest_watchdog._entitlement_skipped, which suppresses the
    missed-digest alert for a household this function says was deliberately
    skipped; if the interlock makes us send, a real miss must still alert.

    Fully fail-open: enforcement off, an unreadable row, or ANY error
    returns False (= send it). We would rather over-send than silently go
    dark on a paying customer.
    """
    try:
        if not enforcement_enabled():
            return False
        try:
            import complimentary
            u = db.get_user(user_id)
            if complimentary.is_complimentary((u or {}).get('email')):
                return False
        except Exception:                              # noqa: BLE001
            pass
        if household_id:
            unentitled = not db.is_household_entitled(household_id)
        else:
            unentitled = not db.is_user_entitled(user_id)
        if not unentitled:
            return False
        if warn_interlock_enabled():
            warned, _at = warning_evidence(db, user_id, household_id)
            if not warned:
                return False                      # never told -> keep sending
        return True
    except Exception as e:                        # noqa: BLE001 — fail-open
        print(f"[entitlement] gate check failed for {user_id} "
              f"(treating as entitled): {e}")
        return False


def _local_day_start_utc(timezone_str, now_utc=None) -> str:
    """Start of the household's local day as the UTC string SQLite's
    CURRENT_TIMESTAMP writes ('YYYY-MM-DD HH:MM:SS'). Falls back to a
    24-hour lookback if the timezone is unusable, which keeps the dedup
    window conservative (at most one row per day either way)."""
    from datetime import datetime, timedelta
    try:
        import pytz
        now = now_utc or datetime.now(pytz.utc)
        if now.tzinfo is None:
            now = pytz.utc.localize(now)
        tz = pytz.timezone(str(timezone_str or 'America/New_York'))
        local = now.astimezone(tz)
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        return midnight.astimezone(pytz.utc).strftime('%Y-%m-%d %H:%M:%S')
    except Exception:                             # noqa: BLE001 — fail-soft
        base = now_utc or datetime.utcnow()
        try:
            base = base.replace(tzinfo=None)
        except Exception:                         # noqa: BLE001
            pass
        return (base - timedelta(hours=24)).strftime('%Y-%m-%d %H:%M:%S')


def record_skip(db, user_id: str, household_id=None, timezone_str=None,
                user_email=None, now_utc=None) -> bool:
    """Append ONE `digest_quality_events` row for a deliberate entitlement
    skip, at most once per user per LOCAL day.

    The dedup matters: the scheduler's catch-up loop runs every 30 minutes,
    so an undeduped write would be ~48 rows/day/user. Returns True iff a row
    was written. Never raises — telemetry must not break a scheduler pass.
    """
    try:
        since = _local_day_start_utc(timezone_str, now_utc)
        already = db.has_quality_event_since(user_id, SKIP_KIND, since)
        if already:
            return False
        # `already is None` means the dedup read failed. Write anyway: a
        # recorded skip is the whole point (silent skipping is the failure
        # class), and a duplicate telemetry row is harmless.
        db.log_quality_event(
            user_id=user_id,
            user_email=user_email or None,
            kind=SKIP_KIND,
            detail=(f"household={household_id} "
                    "reason=not_entitled (no live subscription, not "
                    "grandfathered, trial ended) — scheduled digest skipped "
                    "by ENTITLEMENT_ENFORCEMENT_ENABLED"),
            severity='info',
        )
        return True
    except Exception as e:                        # noqa: BLE001 — fail-soft
        print(f"[entitlement] skip-record failed for {user_id}: {e}")
        return False


def record_override_if_applicable(db, user_id: str, household_id=None,
                                  timezone_str=None, user_email=None,
                                  now_utc=None) -> bool:
    """Called on the SEND path. Appends ONE `digest_quality_events` row (per
    user per LOCAL day, same dedup as record_skip) when this send only
    happened because THE WARNING INTERLOCK refused an otherwise-valid skip:
    enforcement on, account not entitled, no evidence we ever warned them.

    Returns True iff a row was written. Never raises, and never sends,
    emails or mutates anything — it is the record that the interlock did
    something, which is what makes the override auditable rather than a
    second kind of silence.

    Cheap when the flag is off: the env read short-circuits before any
    query, so with ENTITLEMENT_WARN_INTERLOCK unset this costs one
    string compare and touches no rows.
    """
    try:
        if not (warn_interlock_enabled() and enforcement_enabled()):
            return False
        if household_id:
            entitled = db.is_household_entitled(household_id)
        else:
            entitled = db.is_user_entitled(user_id)
        if entitled:
            return False                          # ordinary paying send
        warned, _at = warning_evidence(db, user_id, household_id)
        if warned:
            # Unreachable from the scheduler (should_skip_send would have
            # returned True and we'd never be on the send path), kept so this
            # function is safe to call from anywhere.
            return False
        since = _local_day_start_utc(timezone_str, now_utc)
        if db.has_quality_event_since(user_id, OVERRIDE_KIND, since):
            return False
        if not user_email:
            try:
                user_email = (db.get_user(user_id) or {}).get('email') or None
            except Exception:                     # noqa: BLE001 — fail-soft
                user_email = None
        db.log_quality_event(
            user_id=user_id,
            user_email=user_email or None,
            kind=OVERRIDE_KIND,
            detail=(f"household={household_id} "
                    "reason=not_entitled_but_never_warned (trial ended, no "
                    "live subscription, and no trial-ending notice on file) "
                    "— digest SENT anyway by ENTITLEMENT_WARN_INTERLOCK"),
            severity='warning',
        )
        print(f"[entitlement] interlock kept the digest for "
              f"{user_email or user_id}: unentitled but never warned")
        return True
    except Exception as e:                        # noqa: BLE001 — fail-soft
        print(f"[entitlement] override-record failed for {user_id}: {e}")
        return False
