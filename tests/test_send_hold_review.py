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
    first-digest window, and never touches safety-gate holds.
"""
import os
import sys
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_sender import DigestSender


def _sender_with_db(first=False):
    s = DigestSender(None, "https://dailynest.io", mock.MagicMock(),
                     user_id="u-hold")
    s.db.get_user.return_value = {'email': 'hold@example.com'}
    s.db.create_held_digest.return_value = 77
    # _is_first_ever_digest reads digest history.
    s.db.get_user_digest_history.return_value = [] if first else [{'id': 1}]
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
    dbm = mock.MagicMock()
    dbm.list_held_digests.return_value = rows
    dbm.get_held_digest.side_effect = lambda hid: next(
        (r for r in rows if r['id'] == hid), None)
    sent = []
    with mock.patch.object(ws, 'Database', return_value=dbm), \
         mock.patch.object(ws, '_send_held_digest_snapshot',
                           side_effect=lambda h, r: (sent.append(h['id'])
                                                     or (r, []))):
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
                           side_effect=lambda h: alerts.append(h['id'])):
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
