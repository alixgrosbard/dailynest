"""Private, read-only Gmail renewal coverage. No provider calls or writes.

The source is a bounded set of metadata SELECTs. The builder also accepts an
in-memory snapshot for audits and tests. Returned data contains no tokens,
message bodies, raw provider payloads, signed URLs, or administration keys.
Authentication belongs to the route rendering this private report.
"""
import json
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import gmail_renewal_outreach as sender
from gmail_renewal_tracking import grant_tracking_rows, six_month_date


HELP_CAMPAIGN = 'gmail_renewal_personal_help'
LEGACY_CAMPAIGN = 'reconnect'
CAMPAIGNS = (sender.CAMPAIGN, sender.RECOVERY_CAMPAIGN, HELP_CAMPAIGN, LEGACY_CAMPAIGN)


def _stamp(value):
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp
    except (ValueError, TypeError, OverflowError):
        return None


def _text(value):
    return str(value) if value is not None else None


def _group(rows, key='user_id'):
    grouped = defaultdict(list)
    for row in rows:
        grouped[str(row.get(key))].append(row)
    return grouped


def _read(conn, sql):
    cursor = conn.execute(sql)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _begin_consistent_read(conn, dialect):
    """Pin all source SELECTs to one snapshot without owning caller commits.

    SQLite needs explicit BEGIN because SELECT alone does not open a lasting
    transaction. PostgreSQL must use repeatable read or stronger isolation.
    An existing weaker PostgreSQL transaction cannot safely be upgraded after
    a caller's earlier queries, so it fails closed instead of mixing snapshots.
    """
    if dialect == 'sqlite':
        if not conn.in_transaction:
            conn.execute('BEGIN')
        return
    from psycopg2.extensions import TRANSACTION_STATUS_IDLE, TRANSACTION_STATUS_INTRANS
    status = conn.get_transaction_status()
    if status == TRANSACTION_STATUS_IDLE:
        statement = ('BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'
                     if conn.autocommit else
                     'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute(statement)
        return
    if status == TRANSACTION_STATUS_INTRANS:
        isolation = conn.execute('SHOW transaction_isolation').fetchone()[0]
        if str(isolation).lower() in ('repeatable read', 'serializable'):
            return
    raise RuntimeError('Customer coverage requires a consistent read transaction')


def _event_matches_account(event, user_id, email):
    """Reject conflicting identities; a missing recipient needs a bound user."""
    event_user = event.get('user_id')
    if event_user is not None and str(event_user) != str(user_id):
        return False
    recipient = str(event.get('recipient_email') or '').strip().lower()
    account_email = str(email or '').strip().lower()
    if recipient:
        return bool(account_email and recipient == account_email)
    return event_user is not None and str(event_user) == str(user_id)


def load_customer_tracker_source(db):
    """Read ALL local accounts in eight SELECTs, independent of forecast horizon.

    Local billing entitlement is evidence of stored app state. It is not a
    Stripe reconciliation. Errors propagate so incomplete reads cannot look
    like a clean account census. Caller must provide an existing database;
    this function never constructs one or initializes/migrates its schema.
    """
    from entitlement import entitled_sql
    import complimentary
    dialect = 'postgres' if getattr(db, 'dsn', None) else 'sqlite'
    entitlement = entitled_sql('u', dialect)
    member_entitlement = entitled_sql('m', dialect)
    with db._connection() as conn:
        _begin_consistent_read(conn, dialect)
        users = _read(conn, f"""
            SELECT u.id, u.email, u.display_name, u.google_id, u.timezone,
                   u.created_at, u.is_active, u.onboarding_complete,
                   u.household_id, u.email_unsubscribed_at, u.reauth_required_at,
                   u.reauth_email_sent_at, u.digests_stopped_at,
                   CASE WHEN ({entitlement}
                     OR EXISTS (SELECT 1 FROM households h WHERE h.id=u.household_id
                                AND h.stripe_subscription_id IS NOT NULL)
                     OR EXISTS (SELECT 1 FROM users m WHERE m.household_id=u.household_id
                                AND m.is_active=1 AND {member_entitlement}))
                     THEN 1 ELSE 0 END AS billing_entitled
              FROM users u ORDER BY u.id
        """)
        tokens = _read(conn, """
            SELECT user_id, CASE WHEN refresh_token IS NOT NULL AND refresh_token != ''
                   THEN 1 ELSE 0 END AS has_refresh_token, updated_at,
                   gmail_consent_completed_at, gmail_grant_status,
                   gmail_grant_expires_in_seconds FROM user_tokens
        """)
        cycles = _read(conn, """SELECT user_id, expiry_date, notice_received_at,
            detected_at, link_opened_at, consent_completed_at, deadline_verified_at
            FROM gmail_renewal_cycles""")
        outreach = _read(conn, """SELECT user_id, expiry_date, link_opened_at,
            consent_completed_at FROM gmail_renewal_outreach""")
        sends = _read(conn, """SELECT user_id, campaign, step, episode_id,
            send_status, provider_message_id, template_version, trigger, created_at,
            CASE WHEN campaign='gmail_access_reservation' THEN eligibility ELSE NULL END AS reservation_evidence
            FROM lifecycle_sends
            WHERE campaign IN ('gmail_renewal','gmail_renewal_recovery','gmail_renewal_personal_help','reconnect','gmail_access_reservation')""")
        # Build receipt IDs once, then use the existing provider-message index.
        events = _read(conn, """SELECT e.resend_message_id, e.user_id, e.recipient_email,
            e.event_type, e.occurred_at FROM email_events e
            WHERE e.resend_message_id IN (SELECT s.provider_message_id FROM lifecycle_sends s
               WHERE s.campaign IN ('gmail_renewal','gmail_renewal_recovery','gmail_renewal_personal_help','reconnect'))""")
        # Exact provider delivery evidence, without loading rendered family letters.
        # The redundant ID membership keeps unrelated provider events out of
        # the scan; the account/recipient/history bindings remain authoritative.
        deliveries = _read(conn, """SELECT h.user_id,h.sent_at,h.resend_message_id,
                   h.digest_state,e.occurred_at AS delivered_at
              FROM digest_history h JOIN users owner ON owner.id=h.user_id
              JOIN email_events e ON e.resend_message_id=h.resend_message_id
             WHERE h.resend_message_id IS NOT NULL AND e.event_type='email.delivered'
               AND e.resend_message_id IN (SELECT candidate.resend_message_id
                   FROM digest_history candidate WHERE candidate.resend_message_id IS NOT NULL)
               AND (e.user_id IS NULL OR e.user_id=h.user_id)
               AND (LOWER(TRIM(e.recipient_email))=LOWER(TRIM(owner.email))
                    OR (NULLIF(TRIM(e.recipient_email),'') IS NULL AND e.user_id=h.user_id))
               AND (e.digest_history_id IS NULL OR
                    CAST(e.digest_history_id AS TEXT)=CAST(h.id AS TEXT))""")
        prefs = _read(conn, """SELECT email, 'suppressed' AS kind FROM email_suppressions
            UNION ALL SELECT email, 'waitlisted' AS kind FROM waitlist WHERE source='provider_notify'""")
    from outreach_service import confirmed_ordinary_delivery, recent_delivered_reader
    deliveries = [row for row in deliveries if confirmed_ordinary_delivery(row)]
    by_user_delivery = {}
    for row in deliveries:
        uid = str(row['user_id'])
        prior = by_user_delivery.get(uid)
        if not prior or _stamp(row['sent_at']) > _stamp(prior['sent_at']):
            by_user_delivery[uid] = row
    deliveries = list(by_user_delivery.values())
    suppressed = {str(p['email']).strip().lower() for p in prefs if p['kind'] == 'suppressed'}
    for user in users:
        complimentary_service = complimentary.is_complimentary(user.get('email'))
        user['billing_entitled'] = bool(user['billing_entitled'] or complimentary_service)
        current_reader = recent_delivered_reader(
            user, by_user_delivery.get(str(user['id'])),
            suppressed=str(user.get('email') or '').strip().lower() in suppressed)
        user['service_eligible'] = bool(user['is_active'] and (user['billing_entitled'] or current_reader))
        user['service_basis'] = ('complimentary' if complimentary_service else
                                 'local_entitlement' if user['billing_entitled'] else
                                 'recent_delivered_briefing' if current_reader else 'no_current_service_evidence')
    return {'users': users, 'tokens': tokens, 'cycles': cycles, 'outreach': outreach,
            'sends': sends, 'events': events, 'deliveries': deliveries,
            'suppressed_emails': [p['email'] for p in prefs if p['kind'] == 'suppressed'],
            'waitlisted_emails': [p['email'] for p in prefs if p['kind'] == 'waitlisted']}


class _Snapshot:
    """Read methods required by the actual sender, operating on metadata only."""
    def __init__(self, source):
        self.users = {str(u['id']): u for u in source['users']}
        self.tokens = {str(t['user_id']): t for t in source.get('tokens', [])}
        self.cycles = _group(source.get('cycles', []))
        self.outreach = _group(source.get('outreach', []))
        self.sends = _group(source.get('sends', []))
        self.events = _group(source.get('events', []), 'resend_message_id')
        self.deliveries = _group(source.get('deliveries', []))
        self.suppressed = {str(e).strip().lower() for e in source.get('suppressed_emails', [])}
        self.waitlisted = {str(e).strip().lower() for e in source.get('waitlisted_emails', [])}

    def is_provider_notify_waitlisted(self, email):
        return str(email).strip().lower() in self.waitlisted

    def is_email_suppressed(self, email):
        return str(email).strip().lower() in self.suppressed

    def get_user_tokens(self, user_id):
        token = self.tokens.get(str(user_id), {})
        return {'refresh_token': bool(token.get('has_refresh_token'))}

    def has_continuing_service_for_outreach(self, user_id):
        return bool(self.users[str(user_id)].get('service_eligible'))

    def get_last_delivered_digest_snapshot(self, user_id):
        rows = self.deliveries.get(str(user_id), [])
        return max(rows, key=lambda r: str(r.get('sent_at') or ''), default=None)

    def get_gmail_renewal_cycle(self, user_id, expiry):
        return next((r for r in self.cycles[str(user_id)] if str(r['expiry_date']) == expiry), None)

    def get_gmail_renewal_outreach(self, user_id, expiry):
        return next((r for r in self.outreach[str(user_id)] if str(r['expiry_date']) == expiry), None)

    def get_lifecycle_send(self, user_id, campaign, step, episode):
        return next((s for s in self.sends[str(user_id)] if s.get('campaign') == campaign
                     and s.get('step') == step and str(s.get('episode_id')) == str(episode)), None)

    def find_gmail_renewal_send(self, user_id, step, expiry):
        exact = self.get_lifecycle_send(user_id, sender.CAMPAIGN, step, expiry)
        if exact:
            return exact
        threshold = _stamp(expiry) - timedelta(days=60)
        consent = _stamp(self.tokens.get(str(user_id), {}).get('gmail_consent_completed_at'))
        rows = [s for s in self.sends[str(user_id)] if s.get('campaign') == sender.CAMPAIGN
                and s.get('step') == step and _stamp(s.get('created_at'))
                and _stamp(s['created_at']) >= threshold
                and (not consent or _stamp(s['created_at']) >= consent)]
        return max(rows, key=lambda s: _stamp(s['created_at']), default=None)

    def get_latest_reconnect_send(self, user_id):
        return max((s for s in self.sends[str(user_id)] if s.get('campaign') == 'reconnect'
                    and s.get('send_status') in ('sent', 'claimed', 'unknown', 'suppressed')),
                   key=lambda s: str(s.get('created_at') or ''), default=None)

    def gmail_renewal_engagement(self, user_id, expiry, **kwargs):
        campaign = kwargs.get('campaign', sender.CAMPAIGN)
        episode = str(kwargs.get('episode_id') or expiry)
        sends = [s for s in self.sends[str(user_id)] if s.get('campaign') == campaign
                 and str(s.get('episode_id')) == episode]
        opened = any(e.get('event_type') == 'email.opened' for s in sends
                     for e in self.events.get(str(s.get('provider_message_id')), [])
                     if _event_matches_account(e, user_id, self.users[str(user_id)].get('email')))
        evidence = [self.get_gmail_renewal_cycle(user_id, expiry) or {},
                    self.get_gmail_renewal_outreach(user_id, expiry) or {}]
        return {'opened': opened, 'clicked': (None if campaign == sender.RECOVERY_CAMPAIGN else
                                              any(e.get('link_opened_at') for e in evidence))}

    def list_gmail_grant_metadata(self):
        return [dict(t, email=self.users.get(str(t['user_id']), {}).get('email'),
                     gmail_consent_completed_at=t.get('gmail_consent_completed_at'),
                     gmail_grant_expires_in_seconds=t.get('gmail_grant_expires_in_seconds'))
                for t in self.tokens.values() if t.get('gmail_grant_status') is not None]


def _plan(db, user, expiry, source, base_day, now, zone):
    if user.get('reauth_required_at'):
        state = sender._recovery_state(db, user, base_day, now)
        day = sender.next_business_day(max(base_day, state['due']))
        return {'campaign': sender.RECOVERY_CAMPAIGN, 'stage': state['stage'],
                'episode_id': state['episode_id'],
                'local_send_at': datetime.combine(day, time(10), zone).isoformat() if state['stage'] else None,
                'status': 'held' if state['hold_reason'] else 'conditional',
                'hold_reason': state['hold_reason'] or None,
                'note': 'Conditional on the same eligibility checks at send time.'}
    if not expiry:
        return {'campaign': sender.CAMPAIGN, 'stage': None, 'local_send_at': None,
                'status': 'held', 'hold_reason': 'deadline_unknown'}
    # The sender changes state only at these boundaries. Never scan every day
    # in an arbitrary horizon or run a database query for each forecast day.
    candidates = {sender.next_business_day(base_day)}
    candidates.update(sender.next_business_day(max(base_day, sender._send_day(expiry, stage)))
                      for stage in (1, 2, 3))
    for stage in (1, 2, 3):
        record = sender._renewal_send(db, user['id'], stage, expiry)
        at = _stamp((record or {}).get('created_at'))
        if at:
            day = at.astimezone(zone).date()
            candidates.update(sender.next_business_day(max(base_day, day + timedelta(days=gap)))
                              for gap in (1, 2, 14))
    for day in sorted(candidates):
        if day > now.astimezone(zone).date() + timedelta(days=366):
            continue
        stage, timing_hold = sender._stage_for_day(db, user, expiry, source, day)
        if stage:
            reason = timing_hold or sender._reason(db, user, expiry, stage, now)
            return {'campaign': sender.CAMPAIGN, 'stage': stage, 'episode_id': expiry.isoformat(),
                    'local_send_at': datetime.combine(day, time(10), zone).isoformat(),
                    'status': 'held' if reason else 'conditional', 'hold_reason': reason or None,
                    'note': 'Conditional on the same eligibility checks at send time.'}
    reason = sender._reason(db, user, expiry, 1, now)
    # A prior first-send receipt alone is not an outstanding hold.
    if reason == 'already_sent':
        reason = None
    _, timing_hold = sender._stage_for_day(db, user, expiry, source, max(candidates))
    reason = reason or timing_hold
    return {'campaign': sender.CAMPAIGN, 'stage': None, 'local_send_at': None,
            'episode_id': expiry.isoformat(), 'status': 'held' if reason else 'awaiting_next_cycle',
            'hold_reason': reason}


def _message_history(db, user_id, zone):
    messages = []
    for send in db.sends[str(user_id)]:
        if send.get('campaign') not in CAMPAIGNS:
            continue
        episode = str(send.get('episode_id') or '')
        legacy = send.get('campaign') == LEGACY_CAMPAIGN
        recovery = (send.get('campaign') == sender.RECOVERY_CAMPAIGN or
                    send.get('campaign') == HELP_CAMPAIGN and len(episode) > 10)
        episode_at = _stamp(episode) if recovery else None
        expiry = episode_at.astimezone(zone).date().isoformat() if episode_at else episode
        # Legacy reconnect episodes are not renewal dates. Their receipt and
        # provider events prove mail, never a matching renewal visit/callback.
        evidence = [] if legacy else [db.get_gmail_renewal_cycle(user_id, expiry) or {},
                                      db.get_gmail_renewal_outreach(user_id, expiry) or {}]
        events = [e for e in db.events.get(str(send.get('provider_message_id')), [])
                  if _event_matches_account(e, user_id, db.users[str(user_id)].get('email'))]
        event_counts = defaultdict(int)
        for event in events:
            event_counts[event.get('event_type') or 'unknown'] += 1
        delivery_events = [e for e in events if e.get('event_type') in (
            'email.sent', 'email.delivered', 'email.delivery_delayed', 'email.bounced',
            'email.complained', 'email.failed')]
        latest_event = max(delivery_events, key=lambda e: str(e.get('occurred_at') or ''), default={})
        failures = [e for e in delivery_events if e.get('event_type') in (
            'email.bounced', 'email.complained', 'email.failed')]
        counts = {kind: sum(e.get('event_type') == kind for e in events)
                  for kind in ('email.opened', 'email.clicked')}
        measured = any(counts.values())
        completed = [_text(e.get('consent_completed_at')) for e in evidence
                     if _stamp(e.get('consent_completed_at')) and
                     (not recovery or episode_at and _stamp(e['consent_completed_at']) >= episode_at)]
        # Recovery links carry a local date, not the exact disconnect instant.
        # Show raw cycle evidence separately, never assign that visit to an episode.
        visits = [_text(e.get('link_opened_at')) for e in evidence if e.get('link_opened_at')]
        messages.append({
            'campaign': send.get('campaign'), 'stage': send.get('step'), 'episode_id': episode,
            'sent_at': _text(send.get('created_at')), 'status': send.get('send_status'),
            'provider_message_id': send.get('provider_message_id'),
            'template_version': send.get('template_version'), 'trigger': send.get('trigger'),
            'provider_delivery': {
                'status': latest_event.get('event_type') or 'unmeasured',
                'delivered_at': max((_text(e.get('occurred_at')) for e in delivery_events
                                     if e.get('event_type') == 'email.delivered' and e.get('occurred_at')), default=None),
                'sent_at': max((_text(e.get('occurred_at')) for e in delivery_events
                                if e.get('event_type') == 'email.sent' and e.get('occurred_at')), default=None),
                'failure_event': failures[-1].get('event_type') if failures else None,
                'event_counts': dict(event_counts)},
            'engagement': {'measurement': 'reported_events' if measured else 'unmeasured',
                'reported_opens': counts['email.opened'] or None,
                'reported_all_link_clicks': counts['email.clicked'] or None,
                'note': 'Reported events may include security scanners. Missing events are unmeasured.'},
            'account_bound_button_visit_at': None if recovery else max(visits, default=None),
            'button_visit_scope': ('unattributed_legacy_episode' if legacy else
                                   'date_only_unattributed' if recovery and visits else 'cycle'),
            'bound_consent_completed_at': max(completed, default=None),
        })
    return sorted(messages, key=lambda m: (m['sent_at'] or '', m['campaign'], m['stage'] or ''), reverse=True)


def _unresolved_final_help(snapshot, user_id, now):
    """A corrected deadline never closes a completed reminder sequence.

    Only a later account-bound consent callback closes this logical help
    case. Neither a newer notice, an open, a visit, nor saved tokens do so.
    A callback after the final receipt also prevents an earlier completed
    cycle's receipt from creating a new help case.
    """
    completed = [_stamp(row.get('consent_completed_at')) for row in
                 snapshot.cycles[str(user_id)] + snapshot.outreach[str(user_id)]]
    completed.append(_stamp(snapshot.tokens.get(str(user_id), {}).get('gmail_consent_completed_at')))
    finals = [row for row in snapshot.sends[str(user_id)]
              if row.get('campaign') == sender.CAMPAIGN and row.get('step') == 'email_3'
              and row.get('send_status') == 'sent' and row.get('provider_message_id')
              and _stamp(row.get('created_at')) and _stamp(row['created_at']) <= now]
    for final in sorted(finals, key=lambda row: _stamp(row['created_at']), reverse=True):
        sent_at = _stamp(final['created_at'])
        if any(stamp and sent_at <= stamp <= now for stamp in completed):
            continue
        return {'priority': 'review', 'due_at': _text(final['created_at']),
                'reason': 'personal_help_needed'}
    return None


def build_customer_tracker(db, *, now=None, target_day=None, subscription_evidence=None):
    """Return JSON-safe, private account coverage and conditional next actions.

    target_day is a customer-local forecast date. Risk/help uses now, so a
    weekend or future preview never makes an unresolved disconnect disappear.
    Optional subscription evidence accepts aggregate counts only and is never
    auto-loaded from audit files, Stripe, or the network.
    """
    source = db if isinstance(db, dict) else load_customer_tracker_source(db)
    snapshot = _Snapshot(source)
    now = _stamp(now) or datetime.now(timezone.utc)
    if isinstance(target_day, str):
        target_day = date.fromisoformat(target_day)
    grants = grant_tracking_rows(snapshot)
    cycles = source.get('cycles', [])
    rows = []
    for user in source['users']:
        uid = str(user['id'])
        token = snapshot.tokens.get(uid, {})
        row = {'user_id': uid, 'customer_name': user.get('display_name') or '',
               'email': user.get('email') or '', 'timezone': user.get('timezone'),
               'service': {'eligible_for_outreach': bool(user.get('service_eligible')),
                           'billing_entitled_in_app': bool(user.get('billing_entitled', user.get('service_eligible'))),
                           'active': bool(user.get('is_active')), 'onboarding_complete': bool(user.get('onboarding_complete')),
                           'basis': user.get('service_basis') or 'local_app_state'},
               'eligibility_holds': [], 'deadline': {'date': None, 'source': None, 'confidence': 'unknown'},
               'grant': {key: _text(token.get(key)) for key in ('gmail_consent_completed_at', 'gmail_grant_status',
                          'gmail_grant_expires_in_seconds', 'updated_at')},
               'consent_history': [], 'messages': [],
               'help': {'priority': 'none', 'due_at': None, 'reason': None},
               'next_plan': {'status': 'held', 'stage': None, 'hold_reason': 'not_evaluated', 'local_send_at': None}}
        row['grant']['ongoing_access'] = 'unproven'
        disconnected = bool(user.get('reauth_required_at') or not token.get('has_refresh_token'))
        row['connection'] = {'state': 'reauth_required' if user.get('reauth_required_at') else
                             'no_saved_connection' if not token.get('has_refresh_token') else 'tokens_present_access_unknown',
                             'reauth_required_at': _text(user.get('reauth_required_at')),
                             'service_stopped_at': _text(user.get('digests_stopped_at')),
                             'access_verified': False,
                             'note': 'Stored tokens and consent callbacks do not prove Gmail works or ongoing access.'}
        last = snapshot.get_last_delivered_digest_snapshot(uid) or {}
        row['last_briefing_delivery'] = {'sent_at': _text(last.get('sent_at')),
                                        'provider_message_id': last.get('resend_message_id'),
                                        'evidence': 'email.delivered' if last else 'unmeasured'}
        for table, records in (('gmail_renewal_cycles', snapshot.cycles[uid]),
                               ('gmail_renewal_outreach', snapshot.outreach[uid])):
            row['consent_history'].extend({'table': table, 'expiry_date': _text(r.get('expiry_date')),
                'button_visit_at': _text(r.get('link_opened_at')),
                'completed_at': _text(r.get('consent_completed_at')),
                'notice_received_at': _text(r.get('notice_received_at'))} for r in records)
        holds = row['eligibility_holds']
        if not user.get('is_active') or not user.get('onboarding_complete') or not user.get('google_id') or str(user['google_id']).startswith('pending:'):
            holds.append('inactive_or_not_onboarded')
        if not user.get('service_eligible'):
            holds.append('service_not_active')
        # Access mail is a service notice (2026-11-01): only a suppressed
        # address holds it, never a marketing opt-out.
        if snapshot.is_email_suppressed(user.get('email')):
            holds.append('opted_out_or_suppressed')
        if disconnected:
            holds.append('gmail_disconnected_or_not_connected')
        billing = row['service']['billing_entitled_in_app']
        if disconnected and (billing or user.get('service_eligible')) and user.get('google_id') and not str(user['google_id']).startswith('pending:'):
            row['help'] = {'priority': 'urgent', 'due_at': _text(user.get('reauth_required_at')) or now.isoformat(),
                           'reason': 'Eligible customer needs Gmail connection help now.'}
        try:
            history_zone = ZoneInfo(user.get('timezone') or 'UTC')
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            history_zone = timezone.utc
        row['messages'] = _message_history(snapshot, uid, history_zone)
        try:
            if not user.get('timezone'):
                raise ValueError('missing_email_or_timezone')
            zone = ZoneInfo(user['timezone'])
            local = now.astimezone(zone)
            window_passed = local.hour > 10 or (local.hour == 10 and local.minute >= sender.SEND_MINUTE_LIMIT)
            current_base = sender.next_business_day(local.date() + timedelta(days=window_passed))
            base_day = sender.next_business_day(max(target_day, local.date())) if target_day else current_base
            expiry, deadline_source = sender._deadline_for(user, cycles, local.date(), grants)
            confidence = {'google_notice': 'authenticated_notice', 'google_grant': 'reported_by_google',
                          'signup_estimate': 'estimate', 'consent_estimate': 'estimate'}.get(deadline_source, 'unknown')
            row['deadline'] = {'date': expiry.isoformat() if expiry else None, 'source': deadline_source,
                               'confidence': confidence,
                               'note': 'An estimate is a check-in date. Passing it does not prove disconnection.'}
            current_plan = _plan(snapshot, user, expiry, deadline_source, current_base, now, zone)
            # The next action follows the next available local send window,
            # including the default view after today's window or on a weekend.
            forecast_expiry, forecast_source = sender._deadline_for(user, cycles, base_day, grants)
            row['next_plan'] = _plan(snapshot, user, forecast_expiry, forecast_source, base_day, now, zone)
            row['next_plan']['deadline'] = forecast_expiry.isoformat() if forecast_expiry else None
            row['next_plan']['deadline_source'] = forecast_source
            if (expiry and deadline_source == 'google_notice' and
                    local.date() <= expiry <= local.date() + timedelta(days=7)
                    and row['help']['priority'] == 'none'):
                row['help'] = {'priority': 'review', 'due_at': expiry.isoformat(),
                               'reason': 'Authenticated Google deadline is close; check the consent result.'}
            if expiry and expiry < local.date() and row['help']['priority'] == 'none':
                row['help'] = {'priority': 'review', 'due_at': expiry.isoformat(),
                               'reason': 'Past check-in/deadline requires review; disconnection is unconfirmed.'}
            reason = current_plan.get('hold_reason')
            if reason and reason not in holds:
                holds.append(reason)
            if reason in ('personal_help_needed', 'deadline_needs_review', 'send_needs_review') and row['help']['priority'] == 'none':
                row['help'] = {'priority': 'review', 'due_at': now.isoformat(), 'reason': reason}
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            reason = ('invalid_timezone' if isinstance(exc, ZoneInfoNotFoundError) else
                      str(exc) if str(exc) == 'missing_email_or_timezone' else f'evidence_error:{type(exc).__name__}')
            row['next_plan'].update(status='held', hold_reason=reason)
            holds.append(reason)
            row['help'] = row['help'] if row['help']['priority'] == 'urgent' else {
                'priority': 'review', 'due_at': now.isoformat(), 'reason': reason}
        persistent_help = _unresolved_final_help(snapshot, uid, now)
        if persistent_help and row['help']['priority'] != 'urgent':
            row['help'] = persistent_help
        # Reservation-only uncertainty can exist before a message ledger row.
        # It is an account hold, never an additional accepted/sent email.
        row['access_reservation'] = None
        shared = next((record for record in snapshot.sends[uid]
                       if record.get('campaign') == 'gmail_access_reservation'
                       and record.get('step') == 'delivery'
                       and record.get('episode_id') == 'account'), None)
        if shared and shared.get('send_status') in ('claimed', 'unknown'):
            try:
                evidence = json.loads(shared.get('reservation_evidence') or '{}')
                episode = evidence.get('episode_id') if isinstance(evidence, dict) else None
            except (ValueError, TypeError):
                episode = None
            row['access_reservation'] = {
                'status': shared['send_status'], 'created_at': _text(shared.get('created_at')),
                'episode_id': str(episode) if _stamp(episode) else None}
            hold = 'access_reservation_needs_review'
            if hold not in holds:
                holds.append(hold)
            row['next_plan'].update(status='held', hold_reason=hold)
            row['help'] = {'priority': 'urgent' if row['help']['priority'] == 'urgent' else 'review',
                           'due_at': _text(shared.get('created_at')) or now.isoformat(), 'reason': hold}
        rows.append(row)
    rows.sort(key=lambda r: ({'urgent': 0, 'review': 1, 'none': 2}[r['help']['priority']],
                              r['help']['due_at'] or '', r['email'], r['user_id']))
    audit = subscription_evidence if isinstance(subscription_evidence, dict) else {}
    count = audit.get('unmatched_paid_count')
    count = count if isinstance(count, int) and not isinstance(count, bool) and count >= 0 else None
    return {'generated_at': now.isoformat(), 'forecast_local_date': target_day.isoformat() if target_day else None,
            'rows': rows, 'coverage': {'account_count': len(rows), 'stripe_coverage': 'not_reconciled',
                'unmatched_paid_count': count, 'audit_checked_at': _text(audit.get('checked_at')),
                'note': 'All accounts in this app database are included. This does not prove coverage of every Stripe customer. '
                        'Paid subscriptions missing from the app need a separate private billing reconciliation.'},
            'evidence_note': 'Opens and all-link clicks are provider reports, not proof of a human action. '
                             'A button visit is not consent. Consent is not a successful Gmail read or proof of ongoing access.'}
