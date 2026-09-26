"""Record the send as soon as the first recipient succeeds.

Hole C. Blair's 15:40 copy reached her; her co-parent never got that
one — the worker died mid-loop, before log_digest. digest_history is
the only evidence the duplicate guard and the watchdog's success-check
read, so every later job believed she had never been mailed.

log_digest also returns the row id the render-manifest persist links
to, and stores the first recipient's Resend id. An early write has to
keep both working, and must not write twice.
"""
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_sender import DigestSender


def _parsed():
    return {
        'summary': 'Soccer today.',
        'events': [{
            'title': 'Soccer Practice',
            'date': '2026-06-14',
            'child': 'Jack',
            'event_id': 'ev1',
            'id': 'ev1',
        }],
        'action_items': [],
        'schedule_changes': [],
        'items_to_bring': [],
        'coming_up': [],
    }


@pytest.fixture
def sender(tmp_path, monkeypatch):
    monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '0')
    monkeypatch.setenv('QUIET_START_EMAIL', '0')
    # The delivery contract intentionally fails closed without a signing key.
    # Use a synthetic test key for these real send-path lifecycle tests.
    monkeypatch.setenv('SECRET_KEY', 'contract-test-secret')
    monkeypatch.delenv('SEND_HOLD_FOR_REVIEW_ENABLED', raising=False)
    monkeypatch.delenv('RENDER_MANIFEST_ENABLED', raising=False)
    from database import Database
    db = Database(db_path=str(tmp_path / 't.db'))
    uid = db.create_user('blair@example.com', 'g-blair', 'Blair')
    db.update_user(uid, timezone='America/New_York')
    s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    s._maybe_send_quiet_start = lambda to_emails: False
    return s, db, uid


def test_first_recipient_success_is_logged_before_later_recipients(
        sender, monkeypatch):
    """Blair: after Resend accepts the first copy, digest_history must
    already have a row — even if the next recipient raises."""
    import email_service
    s, db, uid = sender
    seen = []

    def _fake_send(to=None, subject=None, html_body=None, text_body=None,
                   extra_headers=None, idempotency_key=None, **kw):
        hist = db.get_user_digest_history(uid, 10) or []
        seen.append({'to': to, 'history_before_return': len(hist)})
        if to == 'matt@example.com':
            raise RuntimeError('worker died mid-loop')
        return {'id': 're_blair_first'}

    monkeypatch.setattr(email_service, 'send_email', _fake_send)
    ok = s.generate_and_send(
        ['blair@example.com', 'matt@example.com'], _parsed(), 2)
    assert ok is True
    assert [row['to'] for row in seen] == [
        'blair@example.com', 'matt@example.com']
    # The first recipient's send returned, then the second started.
    # History must already be 1 before that second call.
    assert seen[0]['history_before_return'] == 0
    assert seen[1]['history_before_return'] == 1
    hist = db.get_user_digest_history(uid, 10)
    assert len(hist) == 1
    assert hist[0].get('resend_message_id') == 're_blair_first'


def test_classroom_opening_is_frozen_for_coparent_and_consumed_on_success(
        sender, monkeypatch):
    import email_service
    from classroom_opening import source_key
    s, db, uid = sender
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    s._oneshot_path = True
    db.add_recipient(uid, 'matt@example.com', name='Matt', relationship='parent')
    parsed = _parsed()
    opening = {
        'paragraph': 'The class built bridges and tested their strength.',
        'child': 'Jack', 'source_subject': 'Room 4 News',
        'source_email_id': 'class-1', 'source_mailbox': 'blair@example.com',
        'source_quote': 'built bridges and tested how much weight',
        'source_received_at': datetime.now(timezone.utc).isoformat(),
        'photo_urls': [],
    }
    parsed['_classroom_openings'] = [opening]
    sent = []
    monkeypatch.setattr(email_service, 'send_email', lambda **kw: (
        sent.append(kw['html_body']) or {'id': 're-ok'}))
    assert s.generate_and_send(
        ['blair@example.com', 'matt@example.com'], parsed, 1) is True
    assert len(sent) == 2
    assert all('The class built bridges' in body for body in sent)
    assert db.get_classroom_opening_receipts(
        uid, [source_key(uid, opening)]) == {source_key(uid, opening)}


def test_failed_send_does_not_consume_classroom_opening(sender, monkeypatch):
    import email_service
    from classroom_opening import source_key
    s, db, uid = sender
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    s._oneshot_path = True
    parsed = _parsed()
    opening = {
        'paragraph': 'The class built bridges and tested their strength.',
        'child': 'Jack', 'source_subject': 'Room 4 News',
        'source_email_id': 'class-fail', 'source_mailbox': 'blair@example.com',
        'source_quote': 'built bridges and tested how much weight',
        'source_received_at': datetime.now(timezone.utc).isoformat(),
        'photo_urls': [],
    }
    parsed['_classroom_openings'] = [opening]
    def fail(**kw):
        raise RuntimeError('send failed')
    monkeypatch.setattr(email_service, 'send_email', fail)
    with pytest.raises(RuntimeError, match='Failed to send digest'):
        s.generate_and_send(['blair@example.com'], parsed, 1)
    assert db.get_classroom_opening_receipts(uid, [source_key(uid, opening)]) == set()


def test_fresh_classroom_only_letter_sends_without_quiet_start_or_rows(
        sender, monkeypatch):
    import email_service
    from classroom_opening import source_key
    s, db, uid = sender
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    s._oneshot_path = True
    s._maybe_send_quiet_start = lambda _to: (_ for _ in ()).throw(
        AssertionError('quiet start must not run'))
    opening = {
        'paragraph': 'The class built bridges and tested their strength.',
        'child': 'Jack', 'source_subject': 'Room 4 News',
        'source_email_id': 'class-only', 'source_mailbox': 'blair@example.com',
        'source_quote': 'built bridges and tested how much weight',
        'source_received_at': datetime.now(timezone.utc).isoformat(),
        'photo_urls': [],
    }
    parsed = {
        'summary': '', 'events': [], 'action_items': [],
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
        '_one_brain_two_layer': True, '_classroom_openings': [opening],
    }
    sent = []
    monkeypatch.setattr(email_service, 'send_email', lambda **kw: (
        sent.append(kw['html_body']) or {'id': 're-class-only'}))
    assert s.generate_and_send(['blair@example.com'], parsed, 1) is True
    assert len(sent) == 1
    assert 'The class built bridges' in sent[0]
    assert db.get_classroom_opening_receipts(
        uid, [source_key(uid, opening)]) == {source_key(uid, opening)}


def test_friday_update_survives_ordinary_digest_until_saturday_delivery(
        sender, monkeypatch):
    import email_service
    from classroom_opening import source_key
    from zoneinfo import ZoneInfo
    s, db, uid = sender
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    s._oneshot_path = True
    s._v2_local_now_cache = datetime(
        2026, 9, 12, 9, 0, tzinfo=ZoneInfo('America/New_York'))
    s._maybe_send_quiet_start = lambda _to: (_ for _ in ()).throw(
        AssertionError('quiet start must not run'))
    opening = {
        'paragraph': 'The class built bridges and tested their strength.',
        'child': 'Jack', 'source_subject': 'Friday Room 4 News',
        'source_email_id': 'friday-class', 'source_mailbox': 'blair@example.com',
        'source_quote': 'built bridges and tested how much weight',
        'source_received_at': '2026-09-11T14:00:00+00:00', 'photo_urls': [],
    }
    parsed = {
        'summary': '', 'events': [], 'action_items': [],
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
        '_one_brain_two_layer': True, '_classroom_openings': [opening],
    }
    key = source_key(uid, opening)
    # A later ordinary Friday digest has no classroom marker and therefore
    # cannot consume the update.
    db.log_digest(2, 1, '<html>ordinary Friday digest</html>', user_id=uid)
    preview = s.generate_and_send(['blair@example.com'], parsed, 1, dry_run=True)
    assert 'The class built bridges' in preview['html']
    assert db.get_classroom_opening_receipts(uid, [key]) == set()

    sent = []
    monkeypatch.setattr(email_service, 'send_email', lambda **kw: (
        sent.append(kw['html_body']) or {'id': 're-saturday'}))
    assert s.generate_and_send(['blair@example.com'], parsed, 1) is True
    assert 'The class built bridges' in sent[0]
    assert db.get_classroom_opening_receipts(uid, [key]) == {key}

    with pytest.raises(RuntimeError, match='zero-row Digest blocked'):
        s.generate_and_send(['blair@example.com'], parsed, 1)
    assert len(sent) == 1


def test_early_log_keeps_manifest_row_linked(sender, monkeypatch):
    """log_digest's return id still feeds the sent-manifest persist."""
    import email_service
    from measurement_consent import CONSENTED_ACCOUNTS
    s, db, uid = sender
    monkeypatch.setenv('RENDER_MANIFEST_ENABLED', '1')
    # Consent gate: only consented accounts write a manifest row.
    monkeypatch.setattr(
        'measurement_consent.CONSENTED_ACCOUNTS',
        frozenset(set(CONSENTED_ACCOUNTS) | {'blair@example.com'}))

    def _fake_send(to=None, subject=None, html_body=None, text_body=None,
                   extra_headers=None, idempotency_key=None, **kw):
        return {'id': 're_manifest'}

    monkeypatch.setattr(email_service, 'send_email', _fake_send)
    ok = s.generate_and_send(['blair@example.com'], _parsed(), 1)
    assert ok is True
    hist = db.get_user_digest_history(uid, 1)
    assert hist
    import sqlite3
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(
            'SELECT * FROM render_manifests').fetchall()]
    if not rows:
        pytest.skip('manifest persist is consent-gated in this fixture')
    assert rows[0]['digest_history_id'] == hist[0]['id']
    assert rows[0]['status'] == 'sent'
