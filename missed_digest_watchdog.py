"""Missed-digest watchdog check (brief B3, 2026-07-29).

Runs inside the EXISTING stale-digest watchdog sweep
(web_server.run_watchdog_sweep, hit by the dailynest-watchdog Render cron
every 10 minutes, and by the in-process APScheduler backup). For each active
household it computes today's expected send time in the household's OWN
timezone, mirroring scheduler.py's computation (_schedule_household_digest +
_catch_up_missed_household_digests), and when the send is more than
GRACE_MINUTES late with no success row in digest_jobs for the household's
PRIMARY member today, emails NOTIFY_EMAIL via notifications.send_alert_email.

Design constraints (docs/execution/SONNET_BRIEFS_2026-07-29.md, B3):
- No new cron / service / table. The dedup marker is a digest_quality_events
  row of kind='digest_missed_alert' (at most ONE alert per household per
  local day; markers are only written after a successful send, so a failed
  alert send retries on the next sweep).
- Partner-role members have no digests of their own (the household's one
  digest is recorded under the primary's user_id — see digest_qa.py's
  household-aware silence check). This check keys on primary_user_id only,
  so a partner can never false-alarm.
- Fail-soft everywhere: any error skips that household (recorded in the
  returned dict) and never raises into the sweep.
- Ships dark: MISSED_DIGEST_ALERT_ENABLED (env, read at CALL time so a
  Render flip needs no redeploy) gates the email + dedup marker. Default
  OFF = shadow mode: the sweep JSON reports would-alert households under
  'missed' but nothing is sent and no marker is written. Rollback = unset
  the env var.

Deliberate scope choices:
- Only the FIRST send of a twice_daily schedule is watched (one success row
  today counts the household as covered). Smallest correct change; a missed
  second send is out of scope here.
- A household the scheduler would never schedule (bad timezone, not
  onboarded, weekly on another day) has NO expected send today, so the
  watchdog abstains rather than false-alarms — mirroring the scheduler is
  the contract.
- Reauth-paused households (scheduler deliberately skips them) are NOT
  alerted (skip reason 'reauth_required', changed 2026-09-02). They used to
  be, on the theory that they were exactly the silently-dark class this
  watchdog exists for, but a dead Gmail connection is intentional quiet —
  the same state digest_recovery._intentionally_quiet calls "needs to
  reconnect Gmail" — and it already has its own reconnect-rescue emails;
  paging the founder here was a second, noisier alarm for the same thing.
- Entitlement-skipped households are NOT alerted (skip reason
  'not_entitled'). When ENTITLEMENT_ENFORCEMENT_ENABLED is on, the scheduler
  deliberately skips unentitled households, so a missing success row is the
  intended state, not an outage. With the flag OFF this check is a no-op, so
  a genuinely missed digest for an unentitled household still alerts exactly
  as it does today.
- Holder-stopped households are NOT alerted (skip reason 'digests_stopped',
  2026-07-30): the account holder pressed "stop my daily digests" on the
  HOLDER_UNSUBSCRIBE_FIX ladder, which sets users.digests_stopped_at instead
  of is_active (is_active would lock them out of the one-click undo). The
  send paths deliberately skip them, so quiet is the intended state. While
  the column is NULL everywhere (flag never flipped on), this check is a
  no-op and genuinely missed sends alert exactly as today.
- Brand-new signups are NOT alerted for a send whose expected time had
  already PASSED before the account existed (skip reason
  'not_yet_a_customer_at_expected_time', 2026-08-03, the beckygorlin false
  alarm: she signed up at 5:55pm local with a 6am digest_time; there was no
  account at 6am for the scheduler to have missed). This is a pure
  household['created_at'] vs expected-send-time comparison, checked right
  after the before_grace check (no DB round-trip needed — created_at is
  already on the household dict from get_active_households, and is written
  in the same create_user() transaction as the primary's own users.created_at,
  so it's an accurate stand-in without an extra lookup). It is deliberately
  NOT "skip anyone created today": a household created at 2am local with a
  6am digest_time still alerts if 6am passes with nothing sent, because they
  existed in time for today's send. Only "created strictly after today's
  expected send" is skipped. Fail-open: a missing/unparsable created_at
  falls through to the normal alert logic rather than suppressing a real
  miss.
"""

import os
from datetime import datetime, timedelta

import pytz

ALERT_KIND = 'digest_missed_alert'
# LEGACY value, kept only for LATE_LETTER_GUARD=0 (byte-for-byte rollback).
# See late_letter_guard.py: the founder's 2026-09-26 rule ("late means
# late, 15 minutes after the promised time") lowered this to
# late_letter_guard.LATE_LETTER_MINUTES for everyone by default.
GRACE_MINUTES = 30
_DAY_TOKENS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
_SENT_STATUSES = ('success', 'duplicate_blocked')


def _grace_minutes() -> int:
    """Minutes of lateness before an ordinary (non-parked) letter alerts.
    Read at call time via the LATE_LETTER_GUARD kill switch (unset = ON
    = 15 minutes; '0' = the legacy 30-minute grace, byte-identical)."""
    try:
        import late_letter_guard as _llg
        if _llg.enabled():
            return _llg.LATE_LETTER_MINUTES
    except Exception:                             # noqa: BLE001 — fail-soft
        pass
    return GRACE_MINUTES


def alerts_enabled() -> bool:
    """Env kill switch, read at call time. Default OFF (shadow mode)."""
    v = (os.environ.get('MISSED_DIGEST_ALERT_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def expected_send_local(household: dict, now_utc: datetime):
    """Today's expected FIRST send as an aware local datetime, or None.

    None means today is not a send day for this household, or the
    schedule/timezone is unusable — in scheduler.py those households get no
    cron job, so no send is expected and the watchdog abstains.

    Mirrors scheduler.py exactly:
    - timezone default 'America/New_York'; unparseable tz -> no job (None).
    - digest_time '19:00' or '07:00,19:00'; first PARSEABLE entry wins;
      none parseable -> (7, 0).
    - weekly frequency -> only digest_days' day (invalid token -> 'mon');
      digest_days 'weekdays' -> mon-fri; else every day.
    - The expected datetime is built with now_local.replace(hour, minute),
      the same pattern the scheduler's catch-up uses (including its DST
      edge behavior on transition days).
    """
    tz_str = household.get('timezone') or 'America/New_York'
    try:
        tz = pytz.timezone(tz_str)
    except Exception:
        return None
    now_local = now_utc.astimezone(tz)

    freq = household.get('digest_frequency') or 'daily'
    days = household.get('digest_days') or 'everyday'
    today_token = _DAY_TOKENS[now_local.weekday()]
    if freq == 'weekly':
        day_of_week = days if days in _DAY_TOKENS else 'mon'
        if today_token != day_of_week:
            return None
    elif days == 'weekdays':
        if today_token in ('sat', 'sun'):
            return None

    raw = household.get('digest_time') or '07:00'
    parsed = []
    for t in [p.strip() for p in str(raw).split(',')]:
        try:
            h, m = map(int, t.split(':'))
            parsed.append((h, m))
        except (ValueError, TypeError):
            continue
    if not parsed:
        parsed = [(7, 0)]
    h, m = parsed[0]
    try:
        return now_local.replace(hour=h, minute=m, second=0, microsecond=0)
    except Exception:
        return None


def _parse_created_at_local(raw, tz):
    """Parse a households.created_at value into an aware datetime in tz.

    raw is normally a naive 'YYYY-MM-DD HH:MM:SS' string (SQLite's
    CURRENT_TIMESTAMP, stored as UTC — the same convention this module
    already uses for since_utc). Also tolerates a datetime object (naive ->
    assumed UTC, aware -> converted). Returns None for anything falsy or
    unparsable; callers treat None as 'unknown, do not skip' (fail-open).
    """
    if not raw:
        return None
    if isinstance(raw, datetime):
        dt = raw if raw.tzinfo is not None else pytz.utc.localize(raw)
        return dt.astimezone(tz)
    s = str(raw).strip().replace('T', ' ')
    if '.' in s:
        s = s.split('.', 1)[0]      # drop fractional seconds if present
    dt = datetime.strptime(s, '%Y-%m-%d %H:%M:%S')
    return pytz.utc.localize(dt).astimezone(tz)


def _billing_canceled(primary_uid: str) -> bool:
    """Only explicit cancellations suppress the alert (mirrors the
    scheduler's skip). Fail-open to 'not canceled' so a Stripe hiccup never
    silences a real miss."""
    try:
        from billing import get_subscription_status
        return (get_subscription_status(primary_uid) or {}).get('status') == 'canceled'
    except Exception as e:                        # noqa: BLE001 — fail-soft
        print(f"[missed-digest] billing check failed (treating as active): {e}")
        return False


def _entitlement_skipped(db, primary_uid: str, household_id=None) -> bool:
    """True iff the scheduler DELIBERATELY skipped this household's send for
    entitlement (ENTITLEMENT_ENFORCEMENT_ENABLED on + primary not entitled).

    Added 2026-07-29 alongside the entitlement send gate. Without it, every
    unentitled household would look like a missed digest the moment the flag
    flips and this watchdog would alert on all of them daily — the watchdog
    would be reporting the fix as an outage.

    Re-evaluates the SAME predicate the scheduler used rather than reading
    the scheduler's telemetry marker, so it stays correct even if the marker
    write failed. Fail-open (False) so a check error KEEPS the alert."""
    try:
        import entitlement
        return entitlement.should_skip_send(db, primary_uid,
                                            household_id=household_id)
    except Exception as e:                        # noqa: BLE001 — fail-open
        print(f"[missed-digest] entitlement check failed "
              f"(treating as entitled): {e}")
        return False


def _check_household(db, household: dict, now_utc: datetime):
    """Evaluate one household. Returns a dict: either {'_skip': reason} or a
    would-alert record. Raises nothing on the happy path; the caller wraps
    the whole call anyway."""
    hh_id = household.get('id')
    primary_uid = household.get('primary_user_id')
    if not primary_uid:
        return {'_skip': 'no_primary'}

    expected = expected_send_local(household, now_utc)
    if expected is None:
        return {'_skip': 'not_a_send_day'}

    now_local = now_utc.astimezone(expected.tzinfo)
    if now_local <= expected + timedelta(minutes=_grace_minutes()):
        return {'_skip': 'before_grace'}

    # The household did not exist yet at today's expected send time (the
    # beckygorlin false alarm, 2026-08-03 — see module docstring). Pure
    # timestamp comparison, no DB round-trip: created_at is already on the
    # household dict. Boundary is inclusive of "existed in time": a
    # created_at exactly equal to expected is NOT skipped, only
    # strictly-after is. Fail-open on any parse error.
    try:
        created_local = _parse_created_at_local(household.get('created_at'),
                                                  expected.tzinfo)
        if created_local is not None and created_local > expected:
            return {'_skip': 'not_yet_a_customer_at_expected_time'}
    except Exception:                             # noqa: BLE001 — fail-open
        pass

    # 'Today' window: local midnight converted to the UTC string format both
    # digest_jobs.created_at and digest_quality_events.created_at store
    # (SQLite CURRENT_TIMESTAMP, 'YYYY-MM-DD HH:MM:SS' UTC).
    midnight_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    since_utc = midnight_local.astimezone(pytz.utc).strftime('%Y-%m-%d %H:%M:%S')

    # FIRST DIGEST STILL PENDING (FIRST_DIGEST_ON_SCHEDULE_ENABLED,
    # 2026-08-04). Under the first-touch redesign a brand-new signup's first
    # send deliberately waits for her signup backfill: the scheduled run
    # records a gate skip (status='skipped'), and catch-up sends within ~30
    # minutes of the backfill completing. In that gap there is no success
    # row today, which would read as a missed digest. Mirror of the existing
    # intentional-quiet taxonomy: no prior send EVER (no digest_history row)
    # + an initial_scan job created today = the redesign working, not an
    # outage. Deliberately narrow — any household with even one prior send
    # falls through to the normal alert logic, and with the flag OFF this
    # block is a no-op (byte-identical). Fail-open: any error falls through
    # and KEEPS the alert.
    try:
        import digest_safety_gate as _dsg_fd
        if _dsg_fd.first_digest_on_schedule_enabled():
            # 2026-09-09: was two raw SELECTs against a raw SQLite handle
            # (SQLite-only placeholders); now real methods on both backends.
            _fd_history = db.has_digest_history(primary_uid)
            _fd_backfill = False
            if not _fd_history:
                _fd_backfill = bool(db.count_digest_jobs_since(
                    primary_uid, 'initial_scan', since_utc))
            if not _fd_history and _fd_backfill:
                return {'_skip': 'first_digest_pending'}
    except Exception:                             # noqa: BLE001 — fail-open
        pass

    # LETTER PARKED FOR A LATER SLOT (first-letter freeze, 2026-08-30/31,
    # widened 2026-09-01 with FREEZE_COHORT_HOURS). A pre-built letter
    # waits in held_digests for its OWN release_at, not a missed send —
    # the 1-minute releaser (web_server._release_expired_review_holds)
    # only mints a success digest_jobs row once it actually sends, so
    # while a letter is correctly parked there is nothing yet in
    # digest_jobs to say so and the checks below would read "no success
    # job today" and false-alarm on a family whose letter is sitting
    # there exactly as designed, waiting for their slot (norafmurphy@,
    # karyn.marciniak@, 2026-09-01, hold 271/272).
    #
    # "PARKED" IS FINE ONLY WHILE ITS RELEASE TIME IS STILL COMING
    # (LATE_LETTER_GUARD, 2026-09-26). Commit 288e0dd9 (2026-09-01) made
    # this skip unconditional the moment a freeze hold existed and had
    # not yet started releasing, with no upper bound on how long a STUCK
    # hold could keep exempting the household — that is how ypearse went
    # 27 hours with no letter and no alert (2026-09-21/22). With the
    # guard on, a hold stops being "fine" once it is more than
    # LATE_PARK_GRACE_MINUTES past its own release_at and still unsent;
    # past that it falls through to the normal alert logic below, same
    # as any other missed digest. Flag off restores the exact old rule
    # (freeze_due alone, no upper bound). Fail-open: any error here falls
    # through to the normal alert logic.
    try:
        import first_letter_freeze as _flf_mdw
        import late_letter_guard as _llg_mdw
        _open_hold = db.get_open_hold_for_user(primary_uid)
        if _open_hold and _flf_mdw.is_freeze_hold(_open_hold.get('reasons')):
            _reason = _open_hold.get('reasons')
            if _llg_mdw.enabled() and _flf_mdw.parked_too_far_out(
                    _reason, now=now_utc):
                # Parked days out (or a source-contract review hold): not
                # a letter waiting for its slot, so it never exempts.
                _still_fine = False
            elif _llg_mdw.enabled():
                _still_fine = not _flf_mdw.freeze_overdue_by(
                    _reason, _llg_mdw.LATE_PARK_GRACE_MINUTES, now=now_utc,
                    user=(_flf_mdw._user_for_dst(db, primary_uid)
                          if (_open_hold.get('status') or '') == 'held'
                          else None))
            else:
                _still_fine = not _flf_mdw.freeze_due(
                    _reason, now=now_utc,
                    user=(_flf_mdw._user_for_dst(db, primary_uid)
                          if (_open_hold.get('status') or '') == 'held'
                          else None))
            if _still_fine:
                return {'_skip': 'letter_parked_for_later_slot'}
    except Exception:                             # noqa: BLE001 — fail-open
        pass

    # "Sent today" and "still running" are both asked over the SLOT window
    # (digest_recovery.slot_window_start_utc), the same per-slot question
    # has_letter_today asks elsewhere, not local midnight. A 7pm family's
    # retried letter landing at 00:46 local the next calendar day used to
    # fall outside "since local midnight" on the evening it actually
    # mattered; the slot window follows the slot instead of the clock.
    # Fail-open: a computation error falls back to the midnight window.
    try:
        import digest_recovery as _drec_mdw
        slot_since_utc = _drec_mdw.slot_window_start_utc(household, now_utc)
        slot_identity = _drec_mdw.slot_identity_utc(household, now_utc)
    except Exception:                             # noqa: BLE001 — fail-open
        slot_since_utc = since_utc
        slot_identity = None

    if slot_identity:
        no_send = db.has_horizon_empty_proof_for_slot(
            primary_uid, slot_identity)
        if no_send is None:
            return {'_skip': 'jobs_query_error'}
        if no_send:
            return {'_skip': 'sent_today'}

    sent = db.has_digest_job_since(
        primary_uid, slot_since_utc, statuses=_SENT_STATUSES,
        exclude_triggers=('horizon_empty',))
    if sent is None:
        return {'_skip': 'jobs_query_error'}
    if sent:
        return {'_skip': 'sent_today'}

    # A run started today and still in flight (catch-up or retry) resolves
    # within the stale-job TTL; let the next sweep judge it.
    running = db.has_digest_job_since(primary_uid, slot_since_utc, statuses=('running',))
    if running:
        return {'_skip': 'job_running_today'}

    already = db.has_quality_event_since(primary_uid, ALERT_KIND, since_utc)
    if already is None:
        # Dedup unreadable: abstain rather than risk an alert loop. The
        # skip bucket keeps the failure visible in the sweep JSON.
        return {'_skip': 'dedup_query_error'}
    if already:
        return {'_skip': 'already_alerted_today'}

    email = ''
    try:
        email = (db.get_user(primary_uid) or {}).get('email') or ''
    except Exception:                             # noqa: BLE001 — fail-soft
        pass

    # The founder's own test accounts never page her (2026-11-01: "you keep
    # emailing me about alix@luckieluckie which was a test account").
    try:
        import founder_quiet_accounts as _fqa
        if _fqa.is_quiet(email):
            return {'_skip': 'founder_test_account'}
    except Exception:                             # noqa: BLE001 — fail-open
        pass

    # Intentional-quiet states, checked LAST (cheapest path first; these run
    # only for a household that would otherwise alert). Each is fail-open:
    # a check error keeps the alert rather than silencing it.
    try:
        if not db.household_is_onboarded(hh_id):
            # Scheduler never schedules these -> no send was expected.
            return {'_skip': 'not_onboarded'}
    except Exception:                             # noqa: BLE001 — fail-soft
        pass
    try:
        import digest_safety_gate as _dsg
        if _dsg.digests_paused() and not _dsg.is_exempt(email):
            return {'_skip': 'digests_paused'}
    except Exception:                             # noqa: BLE001 — fail-soft
        pass
    try:
        if db.is_paused(primary_uid, today_iso=now_local.strftime('%Y-%m-%d')):
            return {'_skip': 'vacation_paused'}
    except Exception:                             # noqa: BLE001 — fail-soft
        pass
    try:
        # The holder pressed "stop my daily digests" (holder unsubscribe
        # ladder, users.digests_stopped_at). Intentional quiet, same class
        # as the entitlement skip: a missing success row is the intended
        # state, not an outage. Fail-open: a check error KEEPS the alert.
        if db.digests_stopped(primary_uid):
            return {'_skip': 'digests_stopped'}
    except Exception:                             # noqa: BLE001 — fail-open
        pass
    try:
        # A dead/expired Gmail connection — the same "needs to reconnect
        # Gmail" state digest_recovery._intentionally_quiet treats as
        # intentional quiet, not an outage to page on (changed 2026-09-02;
        # this used to alert with reason='reauth_required' on the theory
        # that it was exactly the silently-dark class the watchdog exists
        # for, but that made it a duplicate, noisier alarm for a state the
        # reconnect-rescue emails already own). Fail-open: a check error
        # KEEPS the alert.
        if db.is_reauth_required(primary_uid):
            return {'_skip': 'reauth_required'}
    except Exception:                             # noqa: BLE001 — fail-open
        pass
    if _billing_canceled(primary_uid):
        return {'_skip': 'billing_canceled'}
    if _entitlement_skipped(db, primary_uid, household_id=hh_id):
        return {'_skip': 'not_entitled'}

    reason = 'no_success_job_today'

    last_job = None
    try:
        lj = db.get_latest_digest_job(primary_uid) or {}
        if lj:
            last_job = (f"{lj.get('status')} at {lj.get('created_at')} "
                        f"({lj.get('trigger_source')})")
    except Exception:                             # noqa: BLE001 — fail-soft
        pass

    return {
        'household_id': hh_id,
        'primary_user_id': primary_uid,
        'email': email,
        'expected_local': expected.strftime('%Y-%m-%d %H:%M'),
        'timezone': tz_str_of(household),
        'reason': reason,
        'last_job': last_job,
    }


def tz_str_of(household: dict) -> str:
    return str(household.get('timezone') or 'America/New_York')


def _send_alert(db, missed: list, send_alert_fn=None):
    """One aggregated email for every newly-missed household, then one dedup
    marker per household. Returns (alerted_count, error_or_None). Markers are
    written only after a successful send so a failed send retries next sweep."""
    if send_alert_fn is None:
        from notifications import send_alert_email as send_alert_fn
    n = len(missed)
    subject = (f"Action needed: {n} household"
               f"{'s' if n != 1 else ''} missed today's briefing")
    lines = [
        "The digest watchdog found households whose scheduled digest is more "
        f"than {_grace_minutes()} minutes late with no successful send recorded "
        "today (their local day).",
        "",
    ]
    for m in missed:
        lines.append(
            f"- {m.get('email') or m.get('primary_user_id')}: expected "
            f"{m.get('expected_local')} {m.get('timezone')}; "
            f"reason: {m.get('reason')}; last job: {m.get('last_job') or 'none on record'}"
        )
    lines += [
        "",
        "What to do: review the work record and confirm whether each household "
        "needs a safe rerun. This alert is sent at most once per household "
        "per day.",
        "Work record: https://app.notion.com/p/3d94f2f99ec581a7a7e0c199a26c41e4",
    ]
    try:
        send_alert_fn(subject, "\n".join(lines))
    except Exception as e:                        # noqa: BLE001 — fail-soft
        return 0, f"alert send failed: {e}"
    for m in missed:
        try:
            db.log_quality_event(
                user_id=m.get('primary_user_id'),
                user_email=m.get('email') or None,
                kind=ALERT_KIND,
                detail=(f"household={m.get('household_id')} "
                        f"expected={m.get('expected_local')} {m.get('timezone')} "
                        f"reason={m.get('reason')}"),
            )
        except Exception as e:                    # noqa: BLE001 — fail-soft
            # log_quality_event is itself fail-soft; belt and suspenders.
            print(f"[missed-digest] dedup marker write failed: {e}")
    return n, None


def check_missed_digests(db, now_utc=None, send_alert_fn=None, enabled=None) -> dict:
    """Run the missed-digest check across all active households.

    Never raises. Returns a JSON-safe summary the sweep endpoint exposes:
    {enabled, households_checked, missed: [...], alerts_sent, deduped,
     skipped: {reason: count}, errors: [...]}.

    now_utc / send_alert_fn / enabled are injectable for tests; production
    callers pass nothing.
    """
    out = {'enabled': None, 'households_checked': 0, 'missed': [],
           'alerts_sent': 0, 'deduped': 0, 'skipped': {}, 'errors': []}
    try:
        if now_utc is None:
            now_utc = datetime.now(pytz.utc)
        elif now_utc.tzinfo is None:
            now_utc = pytz.utc.localize(now_utc)
        if enabled is None:
            enabled = alerts_enabled()
        out['enabled'] = bool(enabled)

        households = db.get_active_households() or []
        for household in households:
            try:
                out['households_checked'] += 1
                rec = _check_household(db, household, now_utc)
                skip = rec.get('_skip')
                if skip:
                    out['skipped'][skip] = out['skipped'].get(skip, 0) + 1
                    if skip == 'already_alerted_today':
                        out['deduped'] += 1
                    continue
                out['missed'].append(rec)
            except Exception as e:                # noqa: BLE001 — fail-soft
                out['errors'].append(f"household {household.get('id')}: {e}")

        if out['missed'] and enabled:
            alerted, err = _send_alert(db, out['missed'], send_alert_fn)
            out['alerts_sent'] = alerted
            if err:
                out['errors'].append(err)
    except Exception as e:                        # noqa: BLE001 — fail-soft
        out['errors'].append(f"check error: {e}")
    return out
