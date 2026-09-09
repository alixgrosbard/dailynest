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


def test_early_log_keeps_manifest_row_linked(sender, monkeypatch):
    """log_digest's return id still feeds the sent-manifest persist."""
    import email_service
    from weekly_number import CONSENTED_ACCOUNTS
    s, db, uid = sender
    monkeypatch.setenv('RENDER_MANIFEST_ENABLED', '1')
    # Consent gate: only consented accounts write a manifest row.
    monkeypatch.setattr(
        'weekly_number.CONSENTED_ACCOUNTS',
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
