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
  - timeout send also emails "sent without a human release";
  - AI_REVIEW_REPLACES_HOLD ON = those three founder emails stay silent
    (the AI is the reviewer; staggered parks were one ding per account).
"""
import json
import os
import sys
import threading
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_sender import DigestSender
from database import Database
import send_hold_review as shr
import pytest
from tests.neutral_db import session as neutral_session


@pytest.fixture(autouse=True)
def _clean_doorbell_flag(monkeypatch):
    monkeypatch.delenv('AI_REVIEW_REPLACES_HOLD', raising=False)


def _advance_reason(uid, extra=None):
    """A parked snapshot the product would store after the ownership check."""
    meta = {
        'account_ownership': {'recipient': uid, 'rows': 0, 'owners': []},
    }
    if extra:
        meta.update(extra)
    return 'advance_snapshot|' + json.dumps(meta)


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
    # Importing web_server starts the 1-min send-hold interval job. Pause
    # it so a tick during this patch cannot append extra ids (same leak
    # class as test_first_digest_needs_onboarding on main).
    inner = getattr(getattr(ws.app, '_scheduler', None), 'scheduler', None)
    try:
        if inner is not None:
            inner.pause()
        with mock.patch.object(ws, 'Database', return_value=dbm), \
             mock.patch.object(ws, '_send_held_digest_snapshot',
                               side_effect=lambda h, r, **kwargs: (
                                   ([], []) if kwargs.get('preflight_only')
                                   or h.get('_source_preflight_only') else
                                   (sent.append(h['id']) or (r, [])))), \
             mock.patch('notifications.send_alert_email',
                        side_effect=lambda s, b: alerts.append(s)):
            ws._release_expired_review_holds()
    finally:
        if inner is not None:
            inner.resume()
    assert sent == [1, 3]
    transitions = [
        c.args for c in dbm.transition_held_digest_status.call_args_list]
    assert (1, 'held', 'releasing') in transitions
    assert (1, 'releasing', 'released') in transitions
    assert (3, 'held', 'releasing') in transitions
    assert (3, 'releasing', 'released') in transitions
    assert all(c.args[0] != 4 for c in
               dbm.transition_held_digest_status.call_args_list)
    # Review fix: every released hold writes the digest_history row a
    # normal send writes.
    hist_users = [c.kwargs.get('user_id') for c in
                  dbm.log_held_digest_once.call_args_list]
    assert len(hist_users) == 2
    # Fresh hold 2 is the doorbell roster; expired 1+3 are the
    # unreviewed-timeout alert. Safety-gate hold 4 is in neither.
    assert any('waiting for review' in (s or '') for s in alerts)
    assert any('without a human release' in (s or '') for s in alerts)
    dbm.mark_hold_reminder_sent.assert_called_with(2)


def test_releaser_alerts_on_empty_hold(monkeypatch):
    import web_server as ws
    row = _hold_row(9, 'manual_review_hold', age_minutes=60)
    row['html'] = ''
    dbm = mock.MagicMock()
    dbm.list_held_digests.side_effect = lambda status=None, limit=50: (
        [row] if status == 'held' else [])
    dbm.get_held_digest.return_value = row
    alerts = []
    with mock.patch.object(ws, 'Database', return_value=dbm), \
        mock.patch.object(ws, '_send_held_digest_snapshot') as snap, \
         mock.patch.object(ws, '_alert_founder_empty_hold',
                           side_effect=lambda h, **kwargs: alerts.append(h['id'])), \
         mock.patch('notifications.send_alert_email'):
        ws._release_expired_review_holds()
    snap.assert_not_called()
    assert alerts == [9]
    assert (9, 'held', 'release_failed_empty') in [
        c.args for c in dbm.transition_held_digest_status.call_args_list]
    dbm.log_digest.assert_not_called()


def _terminal_sqlite_hold(tmp_path, created_at,
                          email='hold@example.com'):
    db = Database(db_path=str(tmp_path / 'terminal-proof.db'))
    uid = db.create_user(email, 'g-terminal', 'Terminal')
    hold_id = db.create_held_digest(
        uid, email, 'manual_review_hold', '<p>held</p>',
        recipients=json.dumps([email]), status='release_failed_empty')
    with neutral_session(db) as conn:
        conn.execute(
            'UPDATE held_digests SET created_at = ? WHERE id = ?',
            (created_at, hold_id))
    return db, uid, hold_id


def _insert_later_history(db, uid, sent_at, *, message_id=None,
                          digest_state=None):
    with neutral_session(db) as conn:
        row = conn.execute(
            """INSERT INTO digest_history
               (user_id, sent_at, digest_content, digest_state,
                resend_message_id)
               VALUES (?, ?, ?, ?, ?)
               RETURNING id""",
            (uid, sent_at, '<p>later</p>', digest_state, message_id),
        )
        return row.fetchone()[0]


def test_terminal_hold_keeps_alert_for_later_shadow_or_no_send_history(
        tmp_path):
    import web_server as ws
    db, uid, hold_id = _terminal_sqlite_hold(
        tmp_path, '2026-09-18T12:00:00-04:00')
    _insert_later_history(
        db, uid, '2026-09-18T13:00:00-04:00',
        digest_state='shadow')
    hold = db.get_held_digest(hold_id)
    assert ws._terminal_hold_needs_alert(
        db, hold, now='2026-09-18T14:00:00-04:00') is True
    assert db.get_held_digest(hold_id)['status'] == 'release_failed_empty'


def test_terminal_hold_keeps_alert_for_wrong_recipient_delivery(tmp_path):
    import web_server as ws
    db, uid, hold_id = _terminal_sqlite_hold(
        tmp_path, '2026-09-18T12:00:00-04:00')
    _insert_later_history(
        db, uid, '2026-09-18T13:00:00-04:00', message_id='re-wrong')
    db.record_email_event(
        'evt-wrong', 'email.delivered',
        recipient_email='other@example.com', resend_message_id='re-wrong',
        occurred_at='2026-09-18T13:01:00-04:00')
    hold = db.get_held_digest(hold_id)
    assert ws._terminal_hold_needs_alert(
        db, hold, now='2026-09-18T14:00:00-04:00') is True
    assert db.get_held_digest(hold_id)['status'] == 'release_failed_empty'


def test_terminal_hold_is_superseded_only_by_exact_delivered_receipt(
        tmp_path):
    import web_server as ws
    db, uid, hold_id = _terminal_sqlite_hold(
        tmp_path, '2026-09-18T12:00:00-04:00')
    history_id = _insert_later_history(
        db, uid, '2026-09-18T13:00:00-04:00', message_id='re-exact')
    db.record_email_event(
        'evt-exact', 'email.delivered',
        recipient_email='hold@example.com', resend_message_id='re-exact',
        occurred_at='2026-09-18T13:01:00-04:00')
    hold = db.get_held_digest(hold_id)
    assert history_id
    assert ws._terminal_hold_needs_alert(
        db, hold, now='2026-09-18T14:00:00-04:00') is False
    assert db.get_held_digest(hold_id)['status'] == 'release_failed_empty'


@pytest.mark.sqlite_only("stores offset-aware ISO text (-04:00 / +00:00) in timestamp columns; a SQLite TEXT column keeps the offset, a Postgres timestamp drops it")
def test_terminal_hold_compares_delivery_offsets_in_utc(tmp_path):
    import web_server as ws
    db, uid, hold_id = _terminal_sqlite_hold(
        tmp_path, '2026-09-18T12:00:00-04:00')
    _insert_later_history(
        db, uid, '2026-09-18T16:00:00+00:00', message_id='re-offset')
    db.record_email_event(
        'evt-offset', 'email.delivered',
        recipient_email='hold@example.com', resend_message_id='re-offset',
        occurred_at='2026-09-18T16:00:00+00:00')
    hold = db.get_held_digest(hold_id)
    # 16:00 UTC is exactly 12:00 ET, so it is not a later delivery.
    assert ws._terminal_hold_needs_alert(
        db, hold, now='2026-09-18T17:00:00+00:00') is True
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE email_events SET occurred_at = ? "
            "WHERE resend_event_id = 'evt-offset'",
            ('2026-09-18T16:30:00+00:00',))
    assert ws._terminal_hold_needs_alert(
        db, hold, now='2026-09-18T17:00:00+00:00') is False
    assert db.get_held_digest(hold_id)['status'] == 'release_failed_empty'


def test_current_terminal_hold_retries_founder_enqueue_without_customer_send():
    import web_server as ws
    row = _hold_row(22, 'manual_review_hold', age_minutes=30)
    row['status'] = 'release_failed_empty'
    dbm = mock.MagicMock()
    dbm.list_held_digests.side_effect = lambda status=None, limit=50: (
        [row] if status == 'release_failed_empty' else [])
    dbm.get_user_digest_history.return_value = []
    alerts = []
    with mock.patch.object(ws, 'Database', return_value=dbm), \
         mock.patch.object(ws, '_send_held_digest_snapshot') as snap, \
         mock.patch.object(ws, '_alert_founder_empty_hold',
                           side_effect=lambda hold, **kwargs: alerts.append(hold['id'])), \
        mock.patch('notifications.send_alert_email'):
        ws._release_expired_review_holds()
        ws._release_expired_review_holds()
    assert alerts == [22, 22]
    snap.assert_not_called()
    dbm.transition_held_digest_status.assert_not_called()
    dbm.log_digest.assert_not_called()


def test_two_releasers_can_only_claim_and_send_one_snapshot(
        monkeypatch, tmp_path):
    import web_server as ws

    db = Database(db_path=str(tmp_path / 'release-race.db'))
    uid = db.create_user('hold@example.com', 'g-hold', 'Hold Parent')
    hold_id = db.create_held_digest(
        uid, 'hold@example.com', 'manual_review_hold', '<p>exact</p>',
        subject='Exact', recipients='["hold@example.com"]')
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE held_digests SET created_at = datetime('now','-2 hours') "
            "WHERE id = ?", (hold_id,))

    entered = threading.Event()
    finish = threading.Event()
    sends = []

    def slow_send(hold, recipients, **kwargs):
        if kwargs.get('preflight_only') or hold.get('_source_preflight_only'):
            return [], []
        sends.append((hold['id'], tuple(recipients)))
        entered.set()
        assert finish.wait(timeout=5)
        return list(recipients), []

    monkeypatch.setattr(ws, 'Database', lambda: db)
    monkeypatch.setattr(shr, 'notify_roster', lambda _db: 0)
    monkeypatch.setattr(shr, 'notify_timeout_unreviewed', lambda _rows: None)
    monkeypatch.setattr(ws, '_send_held_digest_snapshot', slow_send)

    first = threading.Thread(target=ws._release_expired_review_holds)
    second = threading.Thread(target=ws._release_expired_review_holds)
    first.start()
    assert entered.wait(timeout=5)
    second.start()
    second.join(timeout=5)
    finish.set()
    first.join(timeout=5)

    assert sends == [(hold_id, ('hold@example.com',))]
    assert db.get_held_digest(hold_id)['status'] == 'released'


def test_held_snapshot_send_uses_stable_provider_idempotency(monkeypatch):
    import email_service
    import web_server as ws

    seen = []

    def provider(**kwargs):
        seen.append(kwargs.get('idempotency_key'))
        if len(seen) == 2:
            raise email_service.ResendDuplicateBlockedError('already sent')
        return {'id': 'resend-1'}

    monkeypatch.setattr(email_service, 'send_email', provider)
    hold = {
        'id': 42, 'subject': 'Exact', 'html': '<p>exact</p>',
        'text_body': 'exact',
    }

    first = ws._send_held_digest_snapshot(hold, ['parent@example.com'])
    retry = ws._send_held_digest_snapshot(hold, ['parent@example.com'])

    assert first == (['parent@example.com'], [])
    assert retry == (['parent@example.com'], [])
    assert seen[0] == seen[1]
    assert seen[0].startswith('held-digest/42/')


def test_held_snapshot_recipients_always_start_with_household_address():
    import web_server as ws

    recipients = ws._held_digest_recipients({
        'user_email': 'Primary@Example.com',
        'recipients': '["secondary@example.com","PRIMARY@example.com"]',
    })

    assert recipients == ['Primary@Example.com', 'secondary@example.com']
    assert ws._held_digest_recipients({
        'user_email': 'Primary@Example.com',
        'recipients': '"not-a-recipient-list"',
    }) == ['Primary@Example.com']


def test_two_held_releases_send_machine_change_notice_only_once(
        monkeypatch, tmp_path):
    import email_service
    import web_server as ws
    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', 'one@example.com')
    db = Database(db_path=str(tmp_path / 'notice-race.db'))
    uid = db.create_user('one@example.com', 'g-notice', 'One')
    html = ('<div data-dn-briefing-changes="1">Heading'
            '<!--dn-briefing-change:c1--><div>Changed</div></div>'
            '<!--dn-briefing-changes-end--><p>Normal event</p>'
            '<div data-dn-approved-schedule-note="1">Manual note</div>')
    first = db.create_held_digest(uid, 'one@example.com', _advance_reason(uid),
                                  html, subject='First')
    second = db.create_held_digest(uid, 'one@example.com', _advance_reason(uid),
                                   html, subject='Second')
    sent_html = []
    monkeypatch.setattr(email_service, 'send_email', lambda **kw:
                        (sent_html.append(kw['html_body']) or
                         {'id': f're-{len(sent_html)}'}))
    ws._claim_and_release_held_digest(
        db, db.get_held_digest(first), ['one@example.com'])
    ws._claim_and_release_held_digest(
        db, db.get_held_digest(second), ['one@example.com'])
    assert 'dn-briefing-change:c1' in sent_html[0]
    assert 'dn-briefing-change:c1' not in sent_html[1]
    assert all('Normal event' in body and 'Manual note' in body
               for body in sent_html)


def test_partial_recipient_retry_never_resends_the_successful_parent(
        monkeypatch, tmp_path):
    import email_service
    import web_server as ws

    db = Database(db_path=str(tmp_path / 'partial.db'))
    uid = db.create_user('one@example.com', 'g-one', 'One')
    hold_id = db.create_held_digest(
        uid, 'one@example.com', _advance_reason(uid), '<p>exact</p>',
        subject='Exact', recipients='["one@example.com","two@example.com"]')
    calls = []
    secondary_attempts = {'count': 0}

    def provider(**kwargs):
        recipient = kwargs['to']
        calls.append(recipient)
        if recipient == 'two@example.com':
            secondary_attempts['count'] += 1
            if secondary_attempts['count'] == 1:
                raise RuntimeError('temporary')
        return {'id': 'sent'}

    monkeypatch.setattr(email_service, 'send_email', provider)
    first = ws._claim_and_release_held_digest(
        db, db.get_held_digest(hold_id),
        ['one@example.com', 'two@example.com'])

    assert first['primary_delivered'] is True
    assert first['released'] is False
    assert db.get_held_digest(hold_id)['status'] == 'released_partial'
    with neutral_session(db) as conn:
        assert conn.execute(
            'SELECT COUNT(*) FROM digest_history WHERE user_id = ?',
            (uid,)).fetchone()[0] == 1

    # The production releaser waits between attempts. Backdate only the
    # failed recipient so this direct retry exercises the same durable state.
    state = json.loads(db.get_held_digest(hold_id)['delivery_state'])
    state['recipients']['two@example.com']['attempted_at'] = (
        datetime.utcnow() - timedelta(minutes=10)).isoformat()
    db.update_held_digest_delivery_state(hold_id, state)
    second = ws._claim_and_release_held_digest(
        db, db.get_held_digest(hold_id),
        ['one@example.com', 'two@example.com'])

    assert second['released'] is True
    assert db.get_held_digest(hold_id)['status'] == 'released'
    assert calls == ['one@example.com', 'two@example.com', 'two@example.com']
    with neutral_session(db) as conn:
        assert conn.execute(
            'SELECT COUNT(*) FROM digest_history WHERE user_id = ?',
            (uid,)).fetchone()[0] == 1


def test_released_snapshot_history_is_idempotent_across_crash_retry(tmp_path):
    import web_server as ws

    db = Database(db_path=str(tmp_path / 'history-once.db'))
    uid = db.create_user('one@example.com', 'g-one', 'One')
    hold_id = db.create_held_digest(
        uid, 'one@example.com',
        _advance_reason(uid, {'email_count': 4, 'items_count': 3}),
        '<p>exact</p>', subject='Exact')
    hold = db.get_held_digest(hold_id)

    assert ws._write_history_for_released_hold(db, hold) is True
    assert ws._write_history_for_released_hold(db, hold) is True

    with neutral_session(db) as conn:
        assert conn.execute(
            'SELECT COUNT(*) FROM digest_history WHERE user_id = ?',
            (uid,)).fetchone()[0] == 1


def test_frozen_send_records_exact_provider_proof_for_delivered_baseline(
        monkeypatch, tmp_path):
    import email_service
    import web_server as ws
    from briefing_changes import (build_snapshot, embed_snapshot,
                                   load_last_delivered_snapshot)

    db = Database(db_path=str(tmp_path / 'frozen-proof.db'))
    uid = db.create_user('one@example.com', 'g-one', 'One')
    snapshot = build_snapshot([('event', {
        'event_id': 'e1', 'title': 'Practice', 'date': '2026-09-10',
    })], '2026-09-09T01:00:00-04:00')
    frozen = embed_snapshot('<p>exact frozen bytes</p>', snapshot)
    hold_id = db.create_held_digest(
        uid, 'one@example.com', _advance_reason(uid), frozen,
        subject='Exact')
    monkeypatch.setattr(
        email_service, 'send_email', lambda **_k: {'id': 're-frozen-1'})

    result = ws._claim_and_release_held_digest(
        db, db.get_held_digest(hold_id), ['one@example.com'])

    assert result['primary_delivered'] is True
    saved = json.loads(db.get_held_digest(hold_id)['delivery_state'])
    primary = saved['recipients']['one@example.com']
    assert primary['provider_message_id'] == 're-frozen-1'
    with neutral_session(db) as conn:
        history = conn.execute(
            'SELECT id, resend_message_id, sent_at FROM digest_history '
            'WHERE user_id = ?', (uid,)).fetchone()
    assert history[1] == 're-frozen-1'
    assert datetime.fromisoformat(str(history[2])).replace(
        tzinfo=timezone.utc) == datetime.fromisoformat(primary['sent_at'])
    db.record_email_event(
        'evt-frozen-1', 'email.delivered',
        resend_message_id='re-frozen-1', occurred_at=primary['sent_at'])
    assert load_last_delivered_snapshot(db, uid)['items'][0]['identity'] == \
        'event:e1'


def test_recovery_history_uses_saved_primary_receipt(tmp_path):
    import web_server as ws

    db = Database(db_path=str(tmp_path / 'frozen-recovery.db'))
    uid = db.create_user('one@example.com', 'g-one', 'One')
    hold_id = db.create_held_digest(
        uid, 'one@example.com', _advance_reason(uid), '<p>exact</p>')
    sent_at = '2026-09-09T05:14:15+00:00'
    state = {
        'primary': 'one@example.com',
        'recipients': {'one@example.com': {
            'status': 'sent', 'provider_message_id': 're-recovered',
            'sent_at': sent_at,
        }},
    }

    assert ws._write_history_for_released_hold(
        db, db.get_held_digest(hold_id), delivery_state=state) is True
    with neutral_session(db) as conn:
        history = conn.execute(
            'SELECT resend_message_id, sent_at FROM digest_history '
            'WHERE user_id = ?', (uid,)).fetchone()
    assert history[0] == 're-recovered'
    assert datetime.fromisoformat(str(history[1])).replace(
        tzinfo=timezone.utc) == datetime.fromisoformat(sent_at)


def test_duplicate_block_without_provider_id_never_fabricates_proof(
        monkeypatch, tmp_path):
    import email_service
    import web_server as ws

    db = Database(db_path=str(tmp_path / 'frozen-unknown.db'))
    uid = db.create_user('one@example.com', 'g-one', 'One')
    hold_id = db.create_held_digest(
        uid, 'one@example.com', _advance_reason(uid), '<p>exact</p>')

    def duplicate(**_kwargs):
        raise email_service.ResendDuplicateBlockedError('already accepted')

    monkeypatch.setattr(email_service, 'send_email', duplicate)
    result = ws._claim_and_release_held_digest(
        db, db.get_held_digest(hold_id), ['one@example.com'])

    assert result['primary_delivered'] is True
    state = json.loads(db.get_held_digest(hold_id)['delivery_state'])
    assert 'provider_message_id' not in state['recipients']['one@example.com']
    with neutral_session(db) as conn:
        assert conn.execute(
            'SELECT resend_message_id FROM digest_history WHERE user_id = ?',
            (uid,)).fetchone()[0] is None


def test_later_ordinary_delivery_beats_same_day_frozen_baseline(tmp_path):
    from briefing_changes import (build_snapshot, embed_snapshot,
                                   load_last_delivered_snapshot)

    db = Database(db_path=str(tmp_path / 'mixed-history-order.db'))
    uid = db.create_user('one@example.com', 'g-one', 'One')
    hold_id = db.create_held_digest(
        uid, 'one@example.com', _advance_reason(uid), '<p>frozen</p>')
    morning = build_snapshot([('event', {
        'event_id': 'morning', 'title': 'Morning', 'date': '2026-09-10',
    })], '2026-09-09T07:00:00-04:00')
    db.log_held_digest_once(
        hold_id, uid, 1, 1, embed_snapshot('frozen', morning),
        resend_message_id='re-morning',
        sent_at='2026-09-09T11:00:00+00:00')
    later = build_snapshot([('event', {
        'event_id': 'later', 'title': 'Later', 'date': '2026-09-11',
    })], '2026-09-09T15:00:00+00:00')
    with neutral_session(db) as conn:
        cursor = conn.execute(
            """INSERT INTO digest_history
               (user_id, sent_at, digest_content, resend_message_id)
               VALUES (?, ?, ?, ?)
               RETURNING id""",
            (uid, '2026-09-09 15:00:00', embed_snapshot('later', later),
             're-later'))
        later_id = cursor.fetchone()[0]
    db.record_email_event('evt-morning', 'email.delivered',
                          resend_message_id='re-morning')
    db.record_email_event('evt-later', 'email.delivered',
                          resend_message_id='re-later')

    with neutral_session(db) as conn:
        frozen_stamp = conn.execute(
            'SELECT sent_at FROM digest_history WHERE resend_message_id = ?',
            ('re-morning',)).fetchone()[0]
    # SQLite keeps the 6-digit fraction the writer normalised to; Postgres
    # returns the timestamp without a zero fraction.
    assert str(frozen_stamp).startswith('2026-09-09 11:00:00')
    assert later_id
    assert load_last_delivered_snapshot(db, uid)['items'][0]['identity'] == \
        'event:later'


def test_old_failed_recipient_is_not_retried_after_idempotency_safety_window(
        monkeypatch, tmp_path):
    import email_service
    import web_server as ws

    db = Database(db_path=str(tmp_path / 'old-failed.db'))
    uid = db.create_user('one@example.com', 'g-one', 'One')
    hold_id = db.create_held_digest(
        uid, 'one@example.com', _advance_reason(uid), '<p>exact</p>',
        recipients='["one@example.com","two@example.com"]')
    assert db.transition_held_digest_status(
        hold_id, 'held', 'released_partial')
    old = (datetime.now(timezone.utc) - timedelta(hours=13)).isoformat()
    state = {
        'version': 1, 'primary': 'one@example.com',
        'order': ['one@example.com', 'two@example.com'],
        'history_written': True,
        'recipients': {
            'one@example.com': {
                'address': 'one@example.com', 'status': 'sent',
                'attempts': 1, 'sent_at': old,
                'idempotency_key': 'held-digest/1/one',
            },
            'two@example.com': {
                'address': 'two@example.com', 'status': 'failed',
                'attempts': 1, 'attempted_at': old,
                'error': 'provider timeout',
                'idempotency_key': 'held-digest/1/two',
            },
        },
    }
    db.update_held_digest_delivery_state(hold_id, state)
    monkeypatch.setattr(
        email_service, 'send_email',
        lambda **_k: (_ for _ in ()).throw(
            AssertionError('unsafe old recipient was retried')))
    monkeypatch.setattr(ws, '_alert_held_delivery_failure',
                        lambda *_a, **_kwargs: True)

    result = ws._claim_and_release_held_digest(
        db, db.get_held_digest(hold_id),
        ['one@example.com', 'two@example.com'])

    assert result['released'] is False
    assert db.get_held_digest(hold_id)['status'] == 'released_with_failures'
    saved = json.loads(db.get_held_digest(hold_id)['delivery_state'])
    assert saved['recipients']['two@example.com']['status'] == 'uncertain'


def test_terminal_secondary_never_stops_a_retryable_primary(
        monkeypatch, tmp_path):
    import email_service
    import web_server as ws

    db = Database(db_path=str(tmp_path / 'primary-still-retries.db'))
    uid = db.create_user('one@example.com', 'g-one', 'One')
    hold_id = db.create_held_digest(
        uid, 'one@example.com', _advance_reason(uid), '<p>exact</p>',
        recipients='["one@example.com","two@example.com"]')
    state = {
        'version': 1, 'primary': 'one@example.com',
        'order': ['one@example.com', 'two@example.com'],
        'history_written': False,
        'recipients': {
            'one@example.com': {
                'address': 'one@example.com', 'status': 'pending',
                'attempts': 0, 'idempotency_key': 'held-digest/1/one',
            },
            'two@example.com': {
                'address': 'two@example.com', 'status': 'abandoned',
                'attempts': 5, 'idempotency_key': 'held-digest/1/two',
            },
        },
    }
    db.update_held_digest_delivery_state(hold_id, state)
    monkeypatch.setattr(
        email_service, 'send_email',
        lambda **_k: (_ for _ in ()).throw(RuntimeError('temporary')))

    result = ws._claim_and_release_held_digest(
        db, db.get_held_digest(hold_id),
        ['one@example.com', 'two@example.com'])

    assert result['primary_delivered'] is False
    assert db.get_held_digest(hold_id)['status'] == 'held'


def test_stale_partial_claim_recovers_to_partial_not_held(tmp_path):
    db = Database(db_path=str(tmp_path / 'partial-recovery.db'))
    uid = db.create_user('one@example.com', 'g-one', 'One')
    hold_id = db.create_held_digest(
        uid, 'one@example.com', _advance_reason(uid), '<p>exact</p>')
    assert db.transition_held_digest_status(
        hold_id, 'held', 'released_partial')
    assert db.transition_held_digest_status(
        hold_id, 'released_partial', 'releasing_partial')
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE held_digests SET release_claimed_at = "
            "datetime('now','-45 minutes') WHERE id = ?", (hold_id,))

    assert db.requeue_stale_held_digest_releases(minutes=40) == 1
    assert db.get_held_digest(hold_id)['status'] == 'released_partial'


def test_crash_after_primary_send_retries_only_the_pending_coparent(
        monkeypatch, tmp_path):
    import digest_recovery
    import email_service
    import web_server as ws

    db = Database(db_path=str(tmp_path / 'primary-crash.db'))
    uid = db.create_user('one@example.com', 'g-one', 'One')
    hold_id = db.create_held_digest(
        uid, 'one@example.com', _advance_reason(uid), '<p>exact</p>',
        subject='Exact',
        recipients='["one@example.com","two@example.com"]')
    state = {
        'version': 1,
        'primary': 'one@example.com',
        'order': ['one@example.com', 'two@example.com'],
        'history_written': False,
        'recipients': {
            'one@example.com': {
                'address': 'one@example.com', 'status': 'sent',
                'attempts': 1,
            },
            'two@example.com': {
                'address': 'two@example.com', 'status': 'pending',
                'attempts': 0,
            },
        },
    }
    db.update_held_digest_delivery_state(hold_id, state)
    assert db.transition_held_digest_status(
        hold_id, 'held', 'releasing') is True
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE held_digests SET release_claimed_at = "
            "datetime('now','-45 minutes') WHERE id = ?", (hold_id,))

    sent = []
    monkeypatch.setattr(ws, 'Database', lambda: db)
    monkeypatch.setattr(shr, 'notify_roster', lambda _db: 0)
    monkeypatch.setattr(shr, 'notify_timeout_unreviewed', lambda _rows: None)
    monkeypatch.setattr(
        digest_recovery, 'has_letter_today',
        lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError('partial release reached same-day supersede')))
    monkeypatch.setattr(
        email_service, 'send_email',
        lambda **kwargs: sent.append(kwargs['to']) or {'id': 'sent'})

    ws._release_expired_review_holds()

    assert sent == ['two@example.com']
    assert db.get_held_digest(hold_id)['status'] == 'released'
    with neutral_session(db) as conn:
        assert conn.execute(
            'SELECT COUNT(*) FROM digest_history WHERE user_id = ?',
            (uid,)).fetchone()[0] == 1


def test_crash_after_coparent_send_retries_only_the_primary(
        monkeypatch, tmp_path):
    import digest_recovery
    import email_service
    import web_server as ws

    db = Database(db_path=str(tmp_path / 'coparent-crash.db'))
    uid = db.create_user('one@example.com', 'g-one', 'One')
    release_at = (
        datetime.now(timezone.utc) - timedelta(minutes=45)).isoformat()
    reason = _advance_reason(uid, {'release_at': release_at})
    hold_id = db.create_held_digest(
        uid, 'one@example.com', reason,
        '<table data-dn-one-brain-row="1"><tr><td>Practice</td></tr></table>',
        subject='Exact',
        recipients='["one@example.com","two@example.com"]')
    old = (datetime.now(timezone.utc) - timedelta(minutes=45)).isoformat()
    state = {
        'version': 1,
        'primary': 'one@example.com',
        'order': ['one@example.com', 'two@example.com'],
        'history_written': False,
        'recipients': {
            'one@example.com': {
                'address': 'one@example.com', 'status': 'failed',
                'attempts': 1, 'attempted_at': old,
            },
            'two@example.com': {
                'address': 'two@example.com', 'status': 'sent',
                'attempts': 1, 'sent_at': old,
            },
        },
    }
    db.update_held_digest_delivery_state(hold_id, state)
    assert db.transition_held_digest_status(
        hold_id, 'held', 'releasing') is True
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE held_digests SET release_claimed_at = "
            "datetime('now','-45 minutes') WHERE id = ?", (hold_id,))

    sent = []
    monkeypatch.setattr(ws, 'Database', lambda: db)
    monkeypatch.setattr(shr, 'notify_roster', lambda _db: 0)
    monkeypatch.setattr(shr, 'notify_timeout_unreviewed', lambda _rows: None)
    monkeypatch.setattr(digest_recovery, 'has_letter_today',
                        lambda *_a, **_k: False)
    monkeypatch.setattr(
        email_service, 'send_email',
        lambda **kwargs: sent.append(kwargs['to']) or {'id': 'sent'})

    ws._release_expired_review_holds()

    assert sent == ['one@example.com']
    assert db.get_held_digest(hold_id)['status'] == 'released'
    with neutral_session(db) as conn:
        assert conn.execute(
            'SELECT COUNT(*) FROM digest_history WHERE user_id = ?',
            (uid,)).fetchone()[0] == 1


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


def test_doorbell_silent_when_ai_replaces_hold(monkeypatch):
    """AI is the reviewer — no 'Briefing held for review' email."""
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    dbm = mock.MagicMock()
    dbm.list_held_digests.return_value = [
        {'id': 77, 'reasons': 'manual_review_hold', 'reminder_sent_at': None},
    ]
    sent = []
    with mock.patch('notifications.send_alert_email',
                    side_effect=lambda s, b: sent.append((s, b))):
        assert shr.notify_first_park(dbm, 'jen@example.com', 'Camp') is False
        assert shr.notify_roster(dbm) == 0
        shr.notify_timeout_unreviewed([
            {'id': 77, 'user_email': 'jen@example.com', 'subject': 'Camp'},
        ])
    assert sent == []
    dbm.mark_hold_reminder_sent.assert_not_called()


def test_doorbell_still_rings_when_ai_replaces_hold_off():
    assert shr.doorbell_enabled() is True
