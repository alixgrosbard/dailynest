"""A co-parent's copy of a RELEASED pre-built letter carries the
co-parent's own unsubscribe footer, not the account holder's.

web_server._send_held_digest_snapshot mailed hold['html'] verbatim to
every recipient, so a co-parent on a freeze-released (or review-released)
letter got the holder's footer: a dead /unsubscribe link and the holder's
Cancel link. digest_sender's normal per-recipient send loop already
solves this (apply_recipient_unsubscribe_footer +
strip_holder_cancel_footer, RECIPIENT_UNSUBSCRIBE_ENABLED); the release
path now reuses those helpers. The holder's bytes never change.
"""
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database

BASE = 'https://dailynest.io'
HOLDER_FOOTER = (f'<a href="{BASE}/unsubscribe" '
                 'style="color:#8a8a94;text-decoration:none;">Unsubscribe</a>')


def _cancel_footer():
    # The exact bytes the renderer emits, so the strip helper matches.
    from digest_sender import cancel_anytime_footer_html
    return cancel_anytime_footer_html(BASE)


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / 'held.db')
    monkeypatch.setenv('DATABASE_PATH', path)
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.delenv('RECIPIENT_UNSUBSCRIBE_ENABLED', raising=False)
    return Database(db_path=path)


def _unsub_hrefs(html):
    return re.findall(r'<a href="([^"]+)"[^>]*>Unsubscribe[^<]*</a>', html)


def test_each_recipient_of_a_released_snapshot_gets_their_own_footer(db, monkeypatch):
    import web_server
    holder = 'holder@example.com'
    coparent = 'partner@example.com'
    uid = db.create_user(holder, 'g-holder', 'Holder Parent')
    db.add_recipient(uid, coparent, name='Partner')
    html = ('<html><body><p>Your letter</p><div>'
            + HOLDER_FOOTER + _cancel_footer() + '</div></body></html>')
    hold_id = db.create_held_digest(
        uid, holder, 'first_letter_freeze|' + json.dumps({
            'account_ownership': {'recipient': uid, 'rows': 0, 'owners': []},
        }), html,
        subject='Test', text_body='Your letter',
        recipients=json.dumps([holder, coparent]))
    hold = db.get_held_digest(hold_id)

    sends = []

    def _fake_send(to, subject, html_body, text_body=None, extra_headers=None,
                   **kw):
        sends.append({'to': to, 'html': html_body, 'text': text_body,
                      'headers': extra_headers or {}})

    import email_service
    monkeypatch.setattr(email_service, 'send_email', _fake_send)

    sent, errors = web_server._send_held_digest_snapshot(hold, [holder, coparent])
    assert errors == []
    assert sent == [holder, coparent]
    by_to = {s['to']: s for s in sends}

    holder_links = _unsub_hrefs(by_to[holder]['html'])
    partner_links = _unsub_hrefs(by_to[coparent]['html'])
    # The holder's own copy carries THEIR signed link (2026-10-07: every
    # customer email carries a working unsubscribe link), and nothing else
    # about their bytes moves.
    import email_service
    holder_url = email_service.signed_unsubscribe_url(uid, BASE)
    assert holder_links == [holder_url], holder_links
    assert by_to[holder]['html'] == html.replace(f'{BASE}/unsubscribe"',
                                                 f'{holder_url}"')
    assert len(partner_links) == 1
    assert partner_links[0] != holder_links[0]
    assert '/unsubscribe/recipient?r=' in partner_links[0]
    # The co-parent never gets the holder's Cancel link.
    assert 'Cancel anytime' not in by_to[coparent]['html']
    assert 'Cancel anytime' in by_to[holder]['html']
    # And their List-Unsubscribe header points at their own link.
    assert by_to[coparent]['headers'].get('List-Unsubscribe') == (
        f'<{partner_links[0]}>')
    assert by_to[holder]['headers'] == {
        'List-Unsubscribe': f'<{holder_url}&a=digest>',
        'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
    }
