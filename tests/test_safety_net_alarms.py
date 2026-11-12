"""The two silent-failure alarms: a letter that bounced, and an inbox that
went quiet. Nothing here sends mail: the founder sender is replaced."""
from datetime import datetime, timedelta, timezone

import pytest

import safety_net_alarms as sna

NOW = datetime(2026, 11, 10, 15, 0, tzinfo=timezone.utc)   # 10:00 am ET


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv('SAFETY_NET_ALARMS', '1')
    monkeypatch.setenv('NOTIFY_EMAIL', 'founder@example.com')


@pytest.fixture
def sent(monkeypatch):
    calls = []

    def fake(subject, body, **kwargs):
        calls.append({'subject': subject, 'body': body, **kwargs})
    monkeypatch.setattr('notifications.send_alert_email', fake)
    return calls


def _payload(subject='DailyNest: Your daily briefing', **bounce):
    data = {'subject': subject}
    if bounce:
        data['bounce'] = bounce
    return {'type': 'email.bounced', 'data': data}


# ---- bounce alarm ---------------------------------------------------------

def test_kill_switch_off_sends_nothing(temp_db, sent, monkeypatch):
    monkeypatch.setenv('SAFETY_NET_ALARMS', '0')
    r = sna.note_delivery_event(temp_db, 'email.bounced', 'mom@example.com', 'm1', _payload(), now=NOW)
    assert r['status'] == 'disabled' and not sent


def test_bounced_letter_emails_founder_once_with_reason(temp_db, sent):
    payload = _payload(message='Mailbox full', type='Transient')
    r = sna.note_delivery_event(temp_db, 'email.bounced', 'Mom@Example.com', 'm1', payload, now=NOW)
    assert r['status'] == 'sent'
    assert len(sent) == 1
    mail = sent[0]
    assert mail['subject'] == '[DailyNest] A letter did not arrive: mom@example.com'
    assert 'mom@example.com' in mail['body']
    assert '10:00 am ET' in mail['body']
    assert 'Mailbox full / Transient' in mail['body']
    assert 'SAFETY_NET_ALARMS=0' in mail['body']
    assert mail['kind'] == 'incident'
    again = sna.note_delivery_event(temp_db, 'email.bounced', 'mom@example.com', 'm2',
                                    payload, now=NOW + timedelta(hours=1))
    assert again['status'] == 'already_sent' and len(sent) == 1


def test_missing_reason_is_said_plainly(temp_db, sent):
    sna.note_delivery_event(temp_db, 'email.failed', 'mom@example.com', 'm1', _payload(), now=NOW)
    assert 'Reason given: none given' in sent[0]['body']


def test_founder_and_internal_mail_are_skipped(temp_db, sent):
    r1 = sna.note_delivery_event(temp_db, 'email.bounced', 'founder@example.com', 'm1', _payload(), now=NOW)
    r2 = sna.note_delivery_event(temp_db, 'email.bounced', 'mom@example.com', 'm2',
                                 _payload(subject='[Test: simple letter] hi'), now=NOW)
    r3 = sna.note_delivery_event(temp_db, 'email.bounced', 'mom@example.com', 'm3',
                                 _payload(subject='Welcome to DailyNest'), now=NOW)
    r4 = sna.note_delivery_event(temp_db, 'email.bounced', 'mom@example.com', 'm4', {}, now=NOW)
    assert [r['status'] for r in (r1, r2, r3, r4)] == ['skipped'] * 4
    assert not sent


def test_delivered_event_is_ignored(temp_db, sent):
    r = sna.note_delivery_event(temp_db, 'email.delivered', 'mom@example.com', 'm1', _payload(), now=NOW)
    assert r['status'] == 'ignored' and not sent


def test_week_ahead_and_reconnect_subjects_count_as_letters(temp_db, sent):
    for i, subject in enumerate(['The week ahead', 'Reconnect Gmail to keep your DailyNest briefing · Nov 1']):
        sna.note_delivery_event(temp_db, 'email.suppressed', f'p{i}@example.com', f'm{i}',
                                _payload(subject=subject), now=NOW)
    assert len(sent) == 2


def test_day_count_from_earlier_failure_events(temp_db, sent):
    for n, days_ago in enumerate((1, 2)):
        stamp = (NOW - timedelta(days=days_ago)).strftime('%Y-%m-%d %H:%M:%S')
        temp_db.record_email_event(resend_event_id=f'e{n}', event_type='email.bounced',
                                   recipient_email='mom@example.com',
                                   resend_message_id=f'old{n}', occurred_at=stamp)
    sna.note_delivery_event(temp_db, 'email.bounced', 'mom@example.com', 'new', _payload(), now=NOW)
    assert 'day 3 of the last 7' in sent[0]['body']


def test_send_failure_is_reported_not_raised(temp_db, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('resend down')
    monkeypatch.setattr('notifications.send_alert_email', boom)
    r = sna.note_delivery_event(temp_db, 'email.bounced', 'mom@example.com', 'm1', _payload(), now=NOW)
    assert r['status'] == 'send_failed'


# ---- quiet inbox ----------------------------------------------------------

def _user(db, email, **cols):
    uid = db.create_user(email, f'g-{email}')
    for col, val in cols.items():
        with db._connection() as conn:
            conn.execute(f'UPDATE users SET {col} = ? WHERE id = ?', (val, uid))
    return uid


def _letter(db, uid, hours_ago, count):
    stamp = (NOW - timedelta(hours=hours_ago)).strftime('%Y-%m-%d %H:%M:%S')
    with db._connection() as conn:
        conn.execute('INSERT INTO digest_history (user_id, sent_at, email_count) VALUES (?,?,?)',
                     (uid, stamp, count))


def _history(db, uid, newest=(0, 0, 0), baseline=(12, 9, 14, 8, 10, 11), newest_hours_ago=4):
    """Newest letters first: `newest` counts a day apart, then older ones."""
    h = newest_hours_ago
    for c in newest:
        _letter(db, uid, h, c)
        h += 24
    for c in baseline:
        _letter(db, uid, h, c)
        h += 24


def test_quiet_inbox_detected(temp_db):
    uid = _user(temp_db, 'quiet@example.com')
    _history(temp_db, uid)
    found = sna.quiet_inboxes(temp_db, NOW)
    assert len(found) == 1
    q = found[0]
    assert q['email'] == 'quiet@example.com' and q['zero_letters'] == 3 and q['usual'] == 10
    assert q['since'] == (NOW - timedelta(hours=52)).date().isoformat()


@pytest.mark.parametrize('kwargs', [
    dict(newest=(0, 0, 3)),                       # only two zeros
    dict(newest=(0, None, 0)),                    # unknown is not zero
    dict(baseline=(2, 3, 1, 4, 2, 1)),            # usually quiet anyway
    dict(baseline=(12, 9, 14)),                   # too little history
    dict(newest_hours_ago=60),                    # newest letter too old
])
def test_not_quiet_cases(temp_db, kwargs):
    uid = _user(temp_db, 'ok@example.com')
    _history(temp_db, uid, **kwargs)
    assert sna.quiet_inboxes(temp_db, NOW) == []


def test_zeros_on_one_day_only_is_not_quiet(temp_db):
    uid = _user(temp_db, 'oneday@example.com')
    for h in (1, 2, 3):
        _letter(temp_db, uid, h, 0)
    for i, c in enumerate((12, 9, 14, 8, 10, 11)):
        _letter(temp_db, uid, 30 + 24 * i, c)
    assert sna.quiet_inboxes(temp_db, NOW) == []


@pytest.mark.parametrize('col,val', [('reauth_required_at', '2026-11-01 10:00:00'),
                                     ('digests_stopped_at', '2026-11-01 10:00:00'),
                                     ('is_active', 0)])
def test_cut_off_users_are_excluded(temp_db, col, val):
    uid = _user(temp_db, 'cut@example.com', **{col: val})
    _history(temp_db, uid)
    assert sna.quiet_inboxes(temp_db, NOW) == []


def test_tick_sends_once_per_episode(temp_db, sent):
    uid = _user(temp_db, 'quiet@example.com')
    _history(temp_db, uid)
    first = sna.run_quiet_inbox_tick(temp_db, NOW)
    assert first == {'status': 'complete', 'quiet': 1, 'sent': 1}
    assert sent[0]['subject'] == '[DailyNest] A connected inbox has gone quiet: quiet@example.com'
    assert 'last 3 letters read 0 emails' in sent[0]['body']
    assert 'usually has about 10' in sent[0]['body']
    second = sna.run_quiet_inbox_tick(temp_db, NOW + timedelta(hours=1))
    assert second['sent'] == 0 and len(sent) == 1


def test_tick_disabled(temp_db, sent, monkeypatch):
    monkeypatch.setenv('SAFETY_NET_ALARMS', 'off')
    assert sna.run_quiet_inbox_tick(temp_db, NOW) == {'status': 'disabled'}


def test_report_lines_labels(temp_db):
    uid = _user(temp_db, 'quiet.mom@example.com')
    _history(temp_db, uid, newest_hours_ago=4)
    r = sna.report_lines(temp_db, None)
    # report_lines reads the real clock, so only the shape is pinned here.
    assert r['status'] == 'complete' and isinstance(r['quiet_inboxes'], list)


# Review addition (2026-11-10).

def test_bounce_emails_stop_at_the_daily_cap(temp_db, monkeypatch):
    """A provider outage that bounces every letter must not send seventy
    emails. Past the cap it is a log line; the morning note lists them all."""
    import notifications
    import safety_net_alarms as sna
    monkeypatch.setenv('SAFETY_NET_ALARMS', '1')
    sent = []
    monkeypatch.setattr(notifications, 'send_alert_email',
                        lambda subject, body, **kw: sent.append(subject))
    results = []
    for n in range(sna.MAX_BOUNCE_EMAILS_PER_DAY + 3):
        results.append(sna.note_delivery_event(
            temp_db, 'email.bounced', f'parent{n}@example.com', f'm{n}',
            {'data': {'subject': 'DailyNest: Picture day · Nov 12'}}))
    assert len(sent) == sna.MAX_BOUNCE_EMAILS_PER_DAY
    assert [r['status'] for r in results[-3:]] == ['capped'] * 3
