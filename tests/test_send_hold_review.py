"""SEND_HOLD_FOR_REVIEW (founder, 2026-08-14, interim manual-review week):
a rendered digest parks in held_digests and sends on approval or timeout,
instead of the review racing the scheduler.

Pins:
  - flag OFF (default) = the hold branch never fires;
  - flag ON = the digest parks (create_held_digest called, send path never
    reached, pipeline treats the run as complete);
  - dry_run is exempt;
  - first digests park with the ':first' reason (shorter timeout);
  - the releaser sends only rows past their timeout, honors the shorter
    first-digest window, and never touches safety-gate holds;
  - first park of a wave emails the founder (doorbell);
  - a fresh unannounced hold gets a roster email; expired holds do not;
  - timeout send also emails "sent without a human look."
"""
import os
import sys
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_sender import DigestSender
import send_hold_review as shr


def _sender_with_db(first=False):
    s = DigestSender(None, "https://dailynest.io", mock.MagicMock(),
                     user_id="u-hold")
    s.db.get_user.return_value = {'email': 'hold@example.com'}
    s.db.create_held_digest.return_value = 77
    # _is_first_ever_digest reads digest history.
    s.db.get_user_digest_history.return_value = [] if first else [{'id': 1}]
    # Empty queue so notify_first_park does not iterate a MagicMock.
    s.db.list_held_digests.return_value = []
    return s


PARSED = {'summary': 'x', 'events': [
    {'title': 'Swim meet', 'date': '2026-08-20', 'child': 'Lucie'}],
    'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    'reminders': [], 'coming_up': []}


def test_flag_off_no_hold(monkeypatch):
    monkeypatch.delenv('SEND_HOLD_FOR_REVIEW_ENABLED', raising=False)
    s = _sender_with_db()
    with mock.patch.object(s, '_send_via_provider', create=True):
        try:
            s.generate_and_send(['hold@example.com'], PARSED, 3, dry_run=True)
        except Exception:
            pass
    s.db.create_held_digest.assert_not_called()


def test_flag_on_parks_and_completes(monkeypatch):
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    s = _sender_with_db()
    result = s.generate_and_send(['hold@example.com'], PARSED, 3)
    assert result is True
    assert s.db.create_held_digest.called
    args, kwargs = s.db.create_held_digest.call_args
    assert args[2].split('|', 1)[0] == 'manual_review_hold'   # reason kind
    import json
    meta = json.loads(args[2].split('|', 1)[1])                # meta payload
    assert meta['email_count'] == 3 and meta['items_count'] == 1
    assert 'hold@example.com' in (kwargs.get('recipients') or '')


def test_dry_run_exempt(monkeypatch):
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    s = _sender_with_db()
    s.generate_and_send(['hold@example.com'], PARSED, 3, dry_run=True)
    s.db.create_held_digest.assert_not_called()


def test_first_digest_reason_suffix(monkeypatch):
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    s = _sender_with_db(first=True)
    s.generate_and_send(['hold@example.com'], PARSED, 3)
    args, _ = s.db.create_held_digest.call_args
    assert args[2].split('|', 1)[0] == 'manual_review_hold:first'


# ---- releaser -----------------------------------------------------------------

def _hold_row(hid, reason, age_minutes):
    return {'id': hid, 'reasons': reason, 'status': 'held',
            'user_email': 'hold@example.com', 'subject': 's',
            'html': '<p>x</p>', 'text_body': 'x', 'recipients': '[]',
            'created_at': (datetime.utcnow()
                           - timedelta(minutes=age_minutes)
                           ).strftime('%Y-%m-%d %H:%M:%S')}


def test_releaser_sends_expired_only(monkeypatch):
    import web_server as ws
    rows = [
        _hold_row(1, 'manual_review_hold', age_minutes=50),        # expired
        _hold_row(2, 'manual_review_hold', age_minutes=10),        # fresh
        _hold_row(3, 'manual_review_hold:first', age_minutes=12),  # expired (10m)
        _hold_row(4, 'first_digest_ai_review', age_minutes=999),   # gate hold: never
    ]
    for r in rows:
        r['user_id'] = f"u-{r['id']}"
    dbm = mock.MagicMock()
    dbm.list_held_digests.return_value = rows
    dbm.get_held_digest.side_effect = lambda hid: next(
        (r for r in rows if r['id'] == hid), None)
    sent = []
    alerts = []
    with mock.patch.object(ws, 'Database', return_value=dbm), \
         mock.patch.object(ws, '_send_held_digest_snapshot',
                           side_effect=lambda h, r: (sent.append(h['id'])
                                                     or (r, []))), \
         mock.patch('notifications.send_alert_email',
                    side_effect=lambda s, b: alerts.append(s)):
        ws._release_expired_review_holds()
    assert sent == [1, 3]
    released = [c.args for c in dbm.update_held_digest_status.call_args_list]
    assert (1, 'released') in released and (3, 'released') in released
    assert all(c.args[0] != 4 for c in
               dbm.update_held_digest_status.call_args_list)
    # Review fix: every released hold writes the digest_history row a
    # normal send writes.
    hist_users = [c.kwargs.get('user_id') for c in
                  dbm.log_digest.call_args_list]
    assert len(hist_users) == 2
    # Fresh hold 2 is the doorbell roster; expired 1+3 are the
    # unreviewed-timeout alert. Safety-gate hold 4 is in neither.
    assert any('waiting for review' in (s or '') for s in alerts)
    assert any('without a human look' in (s or '') for s in alerts)
    dbm.mark_hold_reminder_sent.assert_called_with(2)


def test_releaser_alerts_on_empty_hold(monkeypatch):
    import web_server as ws
    row = _hold_row(9, 'manual_review_hold', age_minutes=60)
    row['html'] = ''
    dbm = mock.MagicMock()
    dbm.list_held_digests.return_value = [row]
    dbm.get_held_digest.return_value = row
    alerts = []
    with mock.patch.object(ws, 'Database', return_value=dbm), \
         mock.patch.object(ws, '_send_held_digest_snapshot') as snap, \
         mock.patch.object(ws, '_alert_founder_empty_hold',
                           side_effect=lambda h: alerts.append(h['id'])), \
         mock.patch('notifications.send_alert_email'):
        ws._release_expired_review_holds()
    snap.assert_not_called()
    assert alerts == [9]
    assert (9, 'release_failed_empty') in [
        c.args for c in dbm.update_held_digest_status.call_args_list]
    dbm.log_digest.assert_not_called()


def test_releaser_defined_before_scheduler_start():
    """P0 regression pin (2026-08-14): _start_scheduler references
    _release_expired_review_holds by name at boot; when the function was
    defined below it, registration raised NameError and the exception
    killed every interval job registered after the drip processor."""
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), 'web_server.py')).read()
    assert (src.index('def _release_expired_review_holds')
            < src.index('def _start_scheduler'))
    assert 'IntervalTrigger(minutes=1)' in src
    assert "name='Send-hold review releaser'" in src


# ---- doorbell ----------------------------------------------------------------

def test_first_park_ping_only_when_alone():
    dbm = mock.MagicMock()
    dbm.list_held_digests.return_value = [
        {'id': 77, 'reasons': 'manual_review_hold', 'reminder_sent_at': None},
    ]
    sent = []
    with mock.patch('notifications.send_alert_email',
                    side_effect=lambda s, b: sent.append((s, b))):
        assert shr.notify_first_park(dbm, 'hold@example.com', 'Swim meet')
    assert len(sent) == 1
    assert 'hold@example.com' in sent[0][0]
    assert 'Swim meet' in sent[0][1]
    dbm.mark_hold_reminder_sent.assert_not_called()

    dbm.list_held_digests.return_value = [
        {'id': 77, 'reasons': 'manual_review_hold', 'reminder_sent_at': None},
        {'id': 78, 'reasons': 'manual_review_hold', 'reminder_sent_at': None},
    ]
    sent.clear()
    with mock.patch('notifications.send_alert_email',
                    side_effect=lambda s, b: sent.append((s, b))):
        assert shr.notify_first_park(dbm, 'hold@example.com', 'Swim meet') is False
    assert sent == []


def test_park_calls_first_park_ping(monkeypatch):
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    s = _sender_with_db()
    s.db.list_held_digests.return_value = [
        {'id': 77, 'reasons': 'manual_review_hold', 'reminder_sent_at': None},
    ]
    pings = []
    with mock.patch.object(shr, 'notify_first_park',
                           side_effect=lambda *a, **k: pings.append(a) or True):
        # The import inside generate_and_send rebinds the name from the
        # module; patch the module the call site imports.
        with mock.patch('send_hold_review.notify_first_park',
                        side_effect=lambda *a, **k: pings.append(a) or True):
            assert s.generate_and_send(['hold@example.com'], PARSED, 3) is True
    assert pings
    assert pings[0][1] == 'hold@example.com'


def test_doorbell_roster_fresh_only_and_stamps():
    fresh = _hold_row(2, 'manual_review_hold', age_minutes=5)
    fresh['user_id'] = 'u-2'
    fresh['text_body'] = 'Pick up Devon at Lincoln Center'
    expired = _hold_row(1, 'manual_review_hold', age_minutes=50)
    expired['user_id'] = 'u-1'
    announced = _hold_row(3, 'manual_review_hold', age_minutes=8)
    announced['user_id'] = 'u-3'
    announced['reminder_sent_at'] = '2026-08-15 11:10:00'
    dbm = mock.MagicMock()
    dbm.list_held_digests.return_value = [expired, fresh, announced]
    dbm.get_held_digest.side_effect = lambda hid: next(
        (r for r in (expired, fresh, announced) if r['id'] == hid), None)
    sent = []
    with mock.patch('notifications.send_alert_email',
                    side_effect=lambda s, b: sent.append((s, b))), \
         mock.patch('digest_safety_gate.signed_release_url',
                    return_value='https://dailynest.io/digest-gate/release/2?t=abc'):
        assert shr.notify_roster(dbm) == 1
    assert len(sent) == 1
    assert 'waiting for review' in sent[0][0]
    assert 'hold@example.com' in sent[0][1]
    assert 'RELEASE:' in sent[0][1]
    assert 'Lincoln Center' in sent[0][1]
    dbm.mark_hold_reminder_sent.assert_called_once_with(2)


def test_timeout_unreviewed_copy():
    body = shr.timeout_unreviewed_body([
        {'id': 1, 'user_email': 'a@x.com', 'subject': 'Today: Camp'},
    ])
    assert 'without a human' in shr.timeout_unreviewed_subject(1)
    assert 'a@x.com' in body
    assert 'hold 1' in body


def test_list_held_digests_selects_subject():
    """Admin queue showed subject=None on 2026-08-15 because the light
    listing omitted the column. Both backends must select it."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in ('database.py', 'database_pg.py'):
        src = open(os.path.join(root, name)).read()
        assert 'def list_held_digests' in src
        idx = src.index('def list_held_digests')
        chunk = src[idx:idx + 900]
        assert 'subject' in chunk


# ---- escalation ladder (system first, founder last) -------------------------

def test_machine_owns_it_before_the_founder_hears():
    """Founder 2026-08-15: a parked digest pings the SYSTEM; she is the
    last resort. A fresh hold with a machine path left sends no email."""
    row = _hold_row(5, 'manual_review_hold', age_minutes=2)
    row['user_id'] = 'u-5'
    row['check_verdict'] = 'fixable'
    dbm = mock.MagicMock()
    sent = []
    with mock.patch('notifications.send_alert_email',
                    side_effect=lambda s, b: sent.append(s)):
        counts = shr.escalate(dbm, [row])
    assert sent == []
    assert counts['machine'] == 1 and counts['founder'] == 0
    # The system was told, even though nobody was emailed.
    assert dbm.log_quality_event.called
    assert dbm.log_quality_event.call_args.kwargs['kind'] == 'held'


def test_founder_rings_only_when_machine_is_out_of_moves():
    """severe = no machine path. Past half the window -> one email."""
    early = _hold_row(6, 'manual_review_hold', age_minutes=5)
    early.update({'user_id': 'u-6', 'check_verdict': 'severe'})
    late = _hold_row(7, 'manual_review_hold', age_minutes=30)
    late.update({'user_id': 'u-7', 'check_verdict': 'severe'})
    assert shr.should_escalate_to_founder(early) is False   # 5m of 45m
    assert shr.should_escalate_to_founder(late) is True     # past 22.5m
    dbm = mock.MagicMock()
    sent = []
    with mock.patch('notifications.send_alert_email',
                    side_effect=lambda s, b: sent.append(s)):
        counts = shr.escalate(dbm, [early, late])
    assert counts['founder'] == 1
    assert len(sent) == 1
    dbm.mark_hold_reminder_sent.assert_called_once_with(7)


def test_already_announced_never_rings_twice():
    row = _hold_row(8, 'manual_review_hold', age_minutes=40)
    row.update({'user_id': 'u-8', 'check_verdict': 'severe',
                'reminder_sent_at': '2026-08-15 11:00:00'})
    assert shr.should_escalate_to_founder(row) is False


def test_timeout_subject_does_not_claim_nobody_looked():
    """We stamp 'announced', not 'read'. Someone may have looked and
    chosen not to release, so the subject must say RELEASE."""
    subj = shr.timeout_unreviewed_subject(2)
    assert 'without a human release' in subj
    assert 'look' not in subj
