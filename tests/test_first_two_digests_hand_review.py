"""FIRST_TWO_DIGESTS_HAND_REVIEW (founder, 2026-08-25: "I definitely want
every customer's first 2 Digests hand read. I thought that was coded in.").

The ONE narrow carve-back from the 2026-08-16 "cut holds from the process"
directive: a NEW customer's 1st and 2nd sent digests park in held_digests
for a human read; everyday letters for established customers stay
hold-free.

Pins:
  - flag OFF (default) = byte-identical: no hold, the send happens, and a
    dry-run render is the same bytes with the flag on or off;
  - flag ON = the 1st and 2nd sends park (reason
    first_digest_hand_review:1of2 / :2of2 with the manual_review_hold
    meta shape) and the 3rd sends normally;
  - counting is per user over digest_history (sent digests only), and a
    released hold's history row counts toward the two;
  - the founder doorbell fires immediately at park time with a signed
    preview link and the one-click signed send link, and is NOT silenced
    by AI_REVIEW_REPLACES_HOLD;
  - the carve-back parks even on the 2.0 live path with
    AI_REVIEW_REPLACES_HOLD on (the everyone-every-day skip does not
    apply to a first-two hold);
  - dry_run and read-only 2.0 shadows are exempt;
  - the release sweep AUTO-RELEASES a parked row after
    FIRST_REVIEW_HOLD_MAX_HOURS (default 4), writes the history row,
    logs it as auto-released, and emails the founder that nobody acted —
    while leaving fresh first-review rows, manual_review_hold timing, and
    safety-gate holds exactly alone;
  - the safety gate still runs FIRST, so a truly broken letter holds with
    its own reason before this block ever sees it (source-order pin);
  - the signed preview route shows the exact parked HTML and 404s on a
    bad token.
"""

import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from unittest import mock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_safety_gate as gate
import first_review as fr
from digest_sender import DigestSender


# ---------------------------------------------------------------- fixtures

@pytest.fixture
def tmp():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _clean_env_and_stash(monkeypatch):
    for var in ('FIRST_TWO_DIGESTS_HAND_REVIEW', 'FIRST_REVIEW_HOLD_MAX_HOURS',
                'SEND_HOLD_FOR_REVIEW_ENABLED', 'AI_REVIEW_REPLACES_HOLD',
                'AI_REVIEW_ALL_DIGESTS_ENABLED',
                'FIRST_DIGEST_AI_REVIEW_ENABLED',
                'FIRST_DIGEST_AI_AUTOFIX_ENABLED',
                'PRESEND_REVIEW_MODEL', 'DIGEST_GATE_STRICT',
                'ONESHOT_DIGEST_ENABLED', 'ONESHOT_QA_REPORT_ENABLED'):
        monkeypatch.delenv(var, raising=False)
    with gate._FIRST_DIGEST_AI_STASH_LOCK:
        gate._FIRST_DIGEST_AI_STASH.clear()
    yield
    with gate._FIRST_DIGEST_AI_STASH_LOCK:
        gate._FIRST_DIGEST_AI_STASH.clear()


@pytest.fixture
def sent_emails(monkeypatch):
    """Capture customer sends AND founder alerts (same idiom as
    test_ai_review_replaces_hold.py)."""
    sends, alerts = [], []

    def fake_send(*a, **k):
        sends.append({'args': a, 'kwargs': k})
        return True

    def fake_alert(subject, body, recipient=None):
        alerts.append({'subject': subject, 'body': body})

    import email_service
    import notifications
    monkeypatch.setattr(email_service, 'send_email', fake_send)
    monkeypatch.setattr(notifications, 'send_alert_email', fake_alert)
    return sends, alerts


def _sender_with_real_db(tmp, email='newparent@example.com', google_id='g-1'):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user(email, google_id, 'Test Parent')
    s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                     database=db, user_id=uid)
    return s, db, uid


def _parsed(s):
    near = (s._v2_now_local() + timedelta(days=2)).strftime('%Y-%m-%d')
    return {
        'summary': 'A quiet week ahead.',
        'events': [
            {'title': 'Soccer Practice', 'date': near, 'child': 'Emma'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
    }


def _held_rows(db):
    return [r for r in (db.list_held_digests(status='held', limit=50) or [])
            if fr.is_first_review_hold(r.get('reasons'))]


# ---------------------------------------------------------- flag readers

def test_flag_default_off():
    assert fr.enabled() is False


@pytest.mark.parametrize('v', ['1', 'true', 'yes', 'on'])
def test_flag_truthy(monkeypatch, v):
    monkeypatch.setenv('FIRST_TWO_DIGESTS_HAND_REVIEW', v)
    assert fr.enabled() is True


def test_max_hold_hours_default_and_override(monkeypatch):
    assert fr.max_hold_hours() == 4.0
    monkeypatch.setenv('FIRST_REVIEW_HOLD_MAX_HOURS', '2')
    assert fr.max_hold_hours() == 2.0
    monkeypatch.setenv('FIRST_REVIEW_HOLD_MAX_HOURS', 'garbage')
    assert fr.max_hold_hours() == 4.0
    monkeypatch.setenv('FIRST_REVIEW_HOLD_MAX_HOURS', '-1')
    assert fr.max_hold_hours() == 4.0


def test_reason_round_trip():
    r1 = fr.hold_reason(1, '{"email_count": 3}')
    assert r1.split('|', 1)[0] == 'first_digest_hand_review:1of2'
    assert fr.is_first_review_hold(r1)
    assert fr.ordinal_from_reason(r1) == 1
    assert fr.ordinal_from_reason(fr.hold_reason(2, '')) == 2
    assert not fr.is_first_review_hold('manual_review_hold')
    assert not fr.is_first_review_hold(None)


def test_ordinal_counting_fail_open():
    """A DB hiccup must send the letter, never park it."""
    db = mock.MagicMock()
    db.get_user_digest_history.side_effect = RuntimeError('boom')
    assert fr.sent_digest_ordinal(db, 'u1') is None
    assert fr.sent_digest_ordinal(None, 'u1') is None
    db2 = mock.MagicMock()
    db2.get_user_digest_history.return_value = []
    assert fr.sent_digest_ordinal(db2, 'u1') == 1
    db2.get_user_digest_history.return_value = [{'id': 1}]
    assert fr.sent_digest_ordinal(db2, 'u1') == 2
    db2.get_user_digest_history.return_value = [{'id': 1}, {'id': 2}]
    assert fr.sent_digest_ordinal(db2, 'u1') is None


# --------------------------------------------------- OFF = byte-identical

def test_flag_off_no_hold_and_sends(tmp, sent_emails):
    sends, _alerts = sent_emails
    s, db, uid = _sender_with_real_db(tmp)
    result = s.generate_and_send(['newparent@example.com'], _parsed(s), 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []


def test_off_render_bytes_identical(tmp, monkeypatch, sent_emails):
    """The flag decides whether to send, never what renders: a dry-run
    render is the same bytes with the flag off and on."""
    s, db, uid = _sender_with_real_db(tmp)
    parsed = _parsed(s)
    monkeypatch.delenv('FIRST_TWO_DIGESTS_HAND_REVIEW', raising=False)
    off = s.generate_and_send(['newparent@example.com'], parsed,
                              3, dry_run=True)
    s2 = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                      database=db, user_id=uid)
    monkeypatch.setenv('FIRST_TWO_DIGESTS_HAND_REVIEW', '1')
    on = s2.generate_and_send(['newparent@example.com'], parsed,
                              3, dry_run=True)
    assert off['html'] == on['html']
    assert off['subject'] == on['subject']
    # dry_run is exempt even when this WOULD be the first digest.
    assert db.list_held_digests(status='held', limit=10) == []


# --------------------------------------------------------- ON = park 1+2

def test_on_holds_first_send_with_doorbell(tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    monkeypatch.setenv('FIRST_TWO_DIGESTS_HAND_REVIEW', '1')
    s, db, uid = _sender_with_real_db(tmp)
    result = s.generate_and_send(['newparent@example.com'], _parsed(s), 3)
    assert result is True
    assert sends == []                       # customer got nothing yet
    held = _held_rows(db)
    assert len(held) == 1
    reason = held[0]['reasons']
    assert reason.split('|', 1)[0] == 'first_digest_hand_review:1of2'
    meta = json.loads(reason.split('|', 1)[1])
    assert meta['email_count'] == 3 and meta['items_count'] == 1
    full = db.get_held_digest(held[0]['id'])
    assert (full.get('html') or '').strip()
    assert 'newparent@example.com' in (full.get('recipients') or '')
    # Doorbell: who, 1-of-2, preview + one-click send links, the valve.
    assert len(alerts) == 1
    assert 'digest 1 of 2' in alerts[0]['subject']
    assert 'newparent@example.com' in alerts[0]['subject']
    body = alerts[0]['body']
    assert f"/digest-gate/preview/{held[0]['id']}?t=" in body
    assert f"/digest-gate/release/{held[0]['id']}?t=" in body
    assert '4 hours' in body


def test_on_holds_second_but_not_third(tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    monkeypatch.setenv('FIRST_TWO_DIGESTS_HAND_REVIEW', '1')
    s, db, uid = _sender_with_real_db(tmp)
    # One digest already landed -> this send is her 2nd.
    db.log_digest(5, 2, '<p>d1</p>', user_id=uid)
    assert s.generate_and_send(['newparent@example.com'],
                               _parsed(s), 3) is True
    held = _held_rows(db)
    assert len(held) == 1
    assert held[0]['reasons'].split('|', 1)[0] == \
        'first_digest_hand_review:2of2'
    assert 'digest 2 of 2' in alerts[0]['subject']
    assert sends == []
    # Two digests landed -> the 3rd sends normally, no new hold.
    db.log_digest(5, 2, '<p>d2</p>', user_id=uid)
    s3 = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                      database=db, user_id=uid)
    assert s3.generate_and_send(['newparent@example.com'],
                                _parsed(s3), 3) is True
    assert len(sends) == 1
    assert len(_held_rows(db)) == 1          # still just the 2of2 park


def test_established_customer_unaffected(tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    monkeypatch.setenv('FIRST_TWO_DIGESTS_HAND_REVIEW', '1')
    s, db, uid = _sender_with_real_db(tmp, email='oldtimer@example.com')
    for i in range(5):
        db.log_digest(4, 1, f'<p>d{i}</p>', user_id=uid)
    assert s.generate_and_send(['oldtimer@example.com'],
                               _parsed(s), 3) is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []
    assert alerts == []


def test_released_first_hold_counts_toward_two(tmp, monkeypatch,
                                               sent_emails):
    """Releasing digest 1's hold writes its history row (via the meta
    payload), so the next send parks as 2 of 2 — never a third 1 of 2."""
    import web_server as ws
    monkeypatch.setenv('FIRST_TWO_DIGESTS_HAND_REVIEW', '1')
    s, db, uid = _sender_with_real_db(tmp)
    s.generate_and_send(['newparent@example.com'], _parsed(s), 3)
    hold = db.get_held_digest(_held_rows(db)[0]['id'])
    ws._write_history_for_released_hold(db, hold)
    db.update_held_digest_status(hold['id'], 'released')
    assert len(db.get_user_digest_history(uid, limit=5)) == 1
    s2 = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                      database=db, user_id=uid)
    s2.generate_and_send(['newparent@example.com'], _parsed(s2), 3)
    held = _held_rows(db)
    assert len(held) == 1
    assert held[0]['reasons'].split('|', 1)[0] == \
        'first_digest_hand_review:2of2'


def test_shadow_read_only_exempt(tmp, monkeypatch, sent_emails):
    """A founder-only 2.0 shadow copy is not the customer's letter."""
    sends, _alerts = sent_emails
    monkeypatch.setenv('FIRST_TWO_DIGESTS_HAND_REVIEW', '1')
    s, db, uid = _sender_with_real_db(tmp)
    s._oneshot_path = True
    s._oneshot_read_only = True
    assert s.generate_and_send(['alixgrosbard@gmail.com'],
                               _parsed(s), 3) is True
    assert db.list_held_digests(status='held', limit=10) == []
    assert len(sends) == 1


def test_parks_even_with_ai_review_replaces_hold_on_2_0(
        tmp, monkeypatch, sent_emails):
    """The carve-back beats both everyone-every-day skips: a 2.0 live-path
    FIRST digest parks even with AI_REVIEW_REPLACES_HOLD on."""
    sends, alerts = sent_emails
    monkeypatch.setenv('FIRST_TWO_DIGESTS_HAND_REVIEW', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    s, db, uid = _sender_with_real_db(tmp)
    s._oneshot_path = True
    parsed = _parsed(s)
    parsed['_check_verdict'] = 'clean'
    assert s.generate_and_send(['newparent@example.com'], parsed, 3) is True
    assert sends == []
    held = _held_rows(db)
    assert len(held) == 1
    # The doorbell is NOT silenced by AI_REVIEW_REPLACES_HOLD.
    assert any('digest 1 of 2' in a['subject'] for a in alerts)


def test_non_first_send_hold_semantics_unchanged(tmp, monkeypatch,
                                                 sent_emails):
    """AI_REVIEW_REPLACES_HOLD semantics for NON-first digests do not
    move: an established 2.0 customer sends with no park, no doorbell."""
    sends, alerts = sent_emails
    monkeypatch.setenv('FIRST_TWO_DIGESTS_HAND_REVIEW', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    s, db, uid = _sender_with_real_db(tmp, email='oldtimer@example.com')
    db.log_digest(4, 1, '<p>d1</p>', user_id=uid)
    db.log_digest(4, 1, '<p>d2</p>', user_id=uid)
    s._oneshot_path = True
    assert s.generate_and_send(['oldtimer@example.com'],
                               _parsed(s), 3) is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []
    assert alerts == []


def test_clean_gate_pass_never_discards_a_hand_review_park(
        tmp, monkeypatch, sent_emails):
    """The gate's clean-pass supersede (a fresh good render released_auto's
    any open hold) must NOT eat a hand-review park: that is a finished
    letter waiting for a human, and released_auto never sends it. A later
    send while digest 1 is still parked leaves the park alone."""
    sends, _alerts = sent_emails
    monkeypatch.setenv('FIRST_TWO_DIGESTS_HAND_REVIEW', '1')
    s, db, uid = _sender_with_real_db(tmp)
    s.generate_and_send(['newparent@example.com'], _parsed(s), 3)
    first_hold = _held_rows(db)[0]['id']
    # A second run fires while digest 1 is still parked (catch-up /
    # test-send race). The gate's clean pass runs on it.
    s2 = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                      database=db, user_id=uid)
    s2.generate_and_send(['newparent@example.com'], _parsed(s2), 3)
    assert db.get_held_digest(first_hold)['status'] == 'held'
    assert sends == []


def test_gate_runs_before_first_review_park():
    """Source-order pin: safety gate (truly broken letter) first, then the
    first-two park, then the SEND_HOLD waiting room. A broken letter must
    hold with its own reason before this block ever sees it."""
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), 'digest_sender.py')).read()
    gate_idx = src.index("[safety-gate] digest HELD")
    fr_idx = src.index("FIRST TWO DIGESTS HAND REVIEW")
    sh_idx = src.index("SEND_HOLD_FOR_REVIEW_ENABLED, default OFF")
    assert gate_idx < fr_idx < sh_idx


def test_flag_registered_in_admin_flags():
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), 'web_server.py')).read()
    assert "('FIRST_TWO_DIGESTS_HAND_REVIEW', 'bool', None)" in src


# ----------------------------------------------------------- the sweep

def _hold_row(hid, reason, age_minutes):
    return {'id': hid, 'user_id': f'u-{hid}', 'reasons': reason,
            'status': 'held', 'user_email': f'u{hid}@example.com',
            'subject': 's', 'html': '<p>x</p>', 'text_body': 'x',
            'recipients': '[]',
            'created_at': (datetime.utcnow()
                           - timedelta(minutes=age_minutes)
                           ).strftime('%Y-%m-%d %H:%M:%S')}


def _run_sweep(rows, monkeypatch=None):
    import web_server as ws
    dbm = mock.MagicMock()
    dbm.list_held_digests.return_value = rows
    dbm.get_held_digest.side_effect = lambda hid: next(
        (r for r in rows if r['id'] == hid), None)
    sent, alerts = [], []
    inner = getattr(getattr(ws.app, '_scheduler', None), 'scheduler', None)
    try:
        if inner is not None:
            inner.pause()
        with mock.patch.object(ws, 'Database', return_value=dbm), \
             mock.patch.object(ws, '_send_held_digest_snapshot',
                               side_effect=lambda h, r: (sent.append(h['id'])
                                                         or (r, []))), \
             mock.patch('notifications.send_alert_email',
                        side_effect=lambda s, b, recipient=None:
                            alerts.append((s, b))):
            ws._release_expired_review_holds()
    finally:
        if inner is not None:
            inner.resume()
    return dbm, sent, alerts


def test_sweep_auto_releases_expired_first_review_only():
    rows = [
        _hold_row(1, fr.hold_reason(1, '{"email_count": 2}'),
                  age_minutes=5 * 60),                       # expired (4h)
        _hold_row(2, fr.hold_reason(2, ''), age_minutes=3 * 60),  # fresh
        _hold_row(3, 'manual_review_hold', age_minutes=50),  # old path: expired
        _hold_row(4, 'first_digest_ai_review', age_minutes=999),  # gate: never
    ]
    dbm, sent, alerts = _run_sweep(rows)
    assert sent == [1, 3]
    released = [c.args for c in dbm.update_held_digest_status.call_args_list]
    assert (1, 'released') in released and (3, 'released') in released
    assert all(c.args[0] not in (2, 4) for c in
               dbm.update_held_digest_status.call_args_list)
    # Every released hold writes its history row.
    assert len(dbm.log_digest.call_args_list) == 2
    # The auto-release founder email says nobody acted, names the hold.
    auto = [a for a in alerts if 'auto-released' in a[0]]
    assert len(auto) == 1
    assert 'u1@example.com' in auto[0][1]
    assert 'digest 1 of 2' in auto[0][1]
    assert 'AUTO-RELEASED' in auto[0][1]
    # The old manual path keeps its own alert, without hold 1 in it.
    manual = [a for a in alerts if 'without a human release' in a[0]]
    assert len(manual) == 1
    assert 'u3@example.com' in manual[0][1]
    assert 'u1@example.com' not in manual[0][1]


def test_sweep_honors_hours_override(monkeypatch):
    monkeypatch.setenv('FIRST_REVIEW_HOLD_MAX_HOURS', '1')
    rows = [_hold_row(1, fr.hold_reason(1, ''), age_minutes=90)]
    _dbm, sent, _alerts = _run_sweep(rows)
    assert sent == [1]


def test_sweep_auto_release_alert_rings_despite_ai_reviewer(monkeypatch):
    """AI_REVIEW_REPLACES_HOLD silences the manual-hold doorbells, not
    this one — the founder asked for exactly these two reads."""
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    rows = [_hold_row(1, fr.hold_reason(2, ''), age_minutes=5 * 60)]
    _dbm, sent, alerts = _run_sweep(rows)
    assert sent == [1]
    assert any('auto-released' in a[0] for a in alerts)


def test_sweep_empty_first_review_hold_alerts_not_sends():
    """The silent-drop edge applies to first-review rows too."""
    import web_server as ws
    row = _hold_row(9, fr.hold_reason(1, ''), age_minutes=5 * 60)
    row['html'] = ''
    dbm = mock.MagicMock()
    dbm.list_held_digests.return_value = [row]
    dbm.get_held_digest.return_value = row
    empties = []
    with mock.patch.object(ws, 'Database', return_value=dbm), \
         mock.patch.object(ws, '_send_held_digest_snapshot') as snap, \
         mock.patch.object(ws, '_alert_founder_empty_hold',
                           side_effect=lambda h: empties.append(h['id'])), \
         mock.patch('notifications.send_alert_email'):
        ws._release_expired_review_holds()
    snap.assert_not_called()
    assert empties == [9]
    assert (9, 'release_failed_empty') in [
        c.args for c in dbm.update_held_digest_status.call_args_list]


def test_dismissed_hold_stays_dismissed():
    """Interplay sanity: a row somebody already resolved (any non-'held'
    status) is never re-sent by the sweep."""
    rows = [_hold_row(1, fr.hold_reason(1, ''), age_minutes=9 * 60)]
    rows[0]['status'] = 'dismissed'
    import web_server as ws
    dbm = mock.MagicMock()
    dbm.list_held_digests.return_value = rows
    dbm.get_held_digest.return_value = rows[0]
    with mock.patch.object(ws, 'Database', return_value=dbm), \
         mock.patch.object(ws, '_send_held_digest_snapshot') as snap, \
         mock.patch('notifications.send_alert_email'):
        ws._release_expired_review_holds()
    snap.assert_not_called()


# -------------------------------------------------------- preview route

def test_signed_preview_route(tmp, monkeypatch, sent_emails):
    import web_server as ws
    monkeypatch.setenv('FIRST_TWO_DIGESTS_HAND_REVIEW', '1')
    s, db, uid = _sender_with_real_db(tmp)
    s.generate_and_send(['newparent@example.com'], _parsed(s), 3)
    hold = db.get_held_digest(_held_rows(db)[0]['id'])
    url = gate.signed_preview_url('https://dailynest.io',
                                  hold['id'], hold['user_id'])
    token = url.rsplit('?t=', 1)[1]
    client = ws.app.test_client()
    with mock.patch.object(ws, 'Database', return_value=db):
        ok = client.get(f"/digest-gate/preview/{hold['id']}?t={token}")
        assert ok.status_code == 200
        assert b'Soccer Practice' in ok.data
        bad = client.get(f"/digest-gate/preview/{hold['id']}?t=wrong")
        assert bad.status_code == 404
    # Preview never mutates: the hold is still parked.
    assert db.get_held_digest(hold['id'])['status'] == 'held'


def test_admin_send_hold_lists_hand_review_rows(monkeypatch):
    import web_server as ws
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    rows = [
        _hold_row(1, fr.hold_reason(2, '{"email_count": 1}'), age_minutes=5),
        _hold_row(2, 'manual_review_hold', age_minutes=5),
        _hold_row(3, 'first_digest_ai_review', age_minutes=5),  # gate: hidden
    ]
    dbm = mock.MagicMock()
    dbm.list_held_digests.return_value = rows
    client = ws.app.test_client()
    with mock.patch.object(ws, 'Database', return_value=dbm):
        resp = client.get('/admin/send-hold?key=k-test')
    data = resp.get_json()
    assert data['count'] == 2
    by_id = {h['hold_id']: h for h in data['held']}
    assert by_id[1]['hand_review'] is True
    assert by_id[1]['digest_ordinal'] == 2
    assert 'hand_review' not in by_id[2]
    assert 3 not in by_id
