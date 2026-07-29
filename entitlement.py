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


def should_skip_send(db, user_id: str, household_id=None) -> bool:
    """True iff the scheduled send should be skipped because the account is
    not entitled AND enforcement is on.

    Household-level when a household_id is given, because the HOUSEHOLD is
    the billing unit: a paired household's Stripe subscription can sit on
    either member's user row (or be mirrored onto the households row), so a
    primary-only check could go dark on a household that is actually paying.
    Falls back to the per-user check when there's no household.

    Fully fail-open: enforcement off, an unreadable row, or ANY error
    returns False (= send it). We would rather over-send than silently go
    dark on a paying customer.
    """
    try:
        if not enforcement_enabled():
            return False
        if household_id:
            return not db.is_household_entitled(household_id)
        return not db.is_user_entitled(user_id)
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
