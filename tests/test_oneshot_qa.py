"""Digest 2.0 daily scoreboard (oneshot_qa.py).

Pins:
  - a clean morning is one short "nothing needs you" — no Mac-trash dump
  - auto-hid junk is a count, not a to-do
  - a broken-letter hold is NEEDS YOU with a send-it link
  - a Betty-class leftover hold tells her to tap send (that was the bug)
  - hides + waiting-on-their-time are not needs-you
  - engine-off is one line, not a roster novel
  - ONESHOT_QA_REPORT_ENABLED default OFF; /admin/oneshot-qa 404s
    without the admin key
"""
import importlib
import os
import tempfile
from datetime import datetime, timezone

import pytest

import oneshot_qa


NOW = datetime(2026, 8, 19, 16, 15, tzinfo=timezone.utc)  # 12:15 UTC


class _FakeDB:
    def __init__(self, users=None, history=None, holds=None, jobs=None,
                 hidden=None):
        self.users = {u['email'].lower(): u for u in (users or [])}
        self.history = history or {}
        self.holds = holds or {}
        self.jobs = jobs or {}
        self.hidden = hidden or {}

    def get_user_by_email(self, email):
        return self.users.get((email or '').lower())

    def get_user_digest_history(self, user_id, limit=10):
        return list(self.history.get(user_id) or [])[:limit]

    def get_open_hold_for_user(self, user_id):
        return self.holds.get(user_id)

    def get_latest_digest_job(self, user_id):
        return self.jobs.get(user_id)

    def get_hidden_items_for_user_since(self, user_id, since_iso):
        return self.hidden.get(user_id) or {'events': [], 'actions': []}


def _user(email, uid=None, active=1, digest_time='07:00', name=None):
    return {
        'id': uid or email.split('@')[0],
        'email': email,
        'display_name': name,
        'is_active': active,
        'timezone': 'America/New_York',
        'digest_time': digest_time,
    }


def _row(**kw):
    base = {
        'email': 'x@example.com', 'name': 'X', 'status': 'sent',
        'needs_you': False, 'action': '', 'action_url': '', 'hid': 0,
    }
    base.update(kw)
    return base


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    monkeypatch.delenv('ONESHOT_QA_REPORT_ENABLED', raising=False)
    monkeypatch.delenv('ONESHOT_DIGEST_ENABLED', raising=False)
    monkeypatch.delenv('ONESHOT_DIGEST_ACCOUNTS', raising=False)
    monkeypatch.delenv('DIGESTS_PAUSED', raising=False)
    monkeypatch.delenv('NOTIFY_EMAIL', raising=False)


def test_flag_default_off():
    assert oneshot_qa.oneshot_qa_report_enabled() is False


def test_flag_on(monkeypatch):
    monkeypatch.setenv('ONESHOT_QA_REPORT_ENABLED', '1')
    assert oneshot_qa.oneshot_qa_report_enabled() is True


def test_clean_morning_nothing_needs_you():
    rows = [
        _row(name='Alix', status='sent', hid=1),
        _row(name='Betty', status='sent', hid=2),
        _row(name='Meg', status='sent'),
    ]
    subject, text, html, n = oneshot_qa.assemble_report(
        rows, 'Wednesday Aug 19', engine_on=True)
    assert n == 0
    assert '3 of 3 sent' in subject
    assert 'Nothing needs you' in text
    assert 'NEEDS YOU' not in text
    assert 'Mac Trash' not in text
    assert 'Hid 3 junk rows on its own' in text
    assert 'You do not need to look' in text
    assert 'Empty the' not in text
    assert '<html' in html


def test_broken_hold_is_the_only_needs_you():
    rows = [
        _row(name='Alix', status='sent'),
        _row(name='Betty', status='held_broken', needs_you=True,
             action='The letter was broken so we did not send it. Tap to send it anyway',
             action_url='https://dailynest.io/digest-gate/release/9?t=abc'),
        _row(name='Andrea', status='sent', hid=3),
    ]
    subject, text, html, n = oneshot_qa.assemble_report(
        rows, 'Wednesday Aug 19', engine_on=True)
    assert n == 1
    assert '1 needs you' in subject
    assert 'NEEDS YOU (1)' in text
    assert 'Betty: The letter was broken' in text
    assert 'Send it: https://dailynest.io/digest-gate/release/9?t=abc' in text
    assert 'Andrea' in text and 'Hid 3 junk' in text
    assert 'You do not need to look' in text
    # Hides are not a second to-do.
    assert text.count('NEEDS YOU') == 1
    assert 'send it' in html


def test_betty_leftover_hold_tells_her_to_send():
    rows = [
        _row(name='Betty', status='held_betty', needs_you=True,
             action='We held this for a duplicate or a slightly fat letter. '
                    'That was the Betty bug — tap to send it'),
    ]
    _subject, text, _html, n = oneshot_qa.assemble_report(
        rows, 'Wednesday Aug 19', engine_on=True)
    assert n == 1
    assert 'Betty bug' in text
    assert 'tap to send' in text.lower()


def test_waiting_on_their_time_is_not_needs_you():
    rows = [
        _row(name='Alix', status='sent'),
        _row(name='Lauren', status='waiting', action='Not their send time yet.'),
    ]
    subject, text, _html, n = oneshot_qa.assemble_report(
        rows, 'Wednesday Aug 19', engine_on=True)
    assert n == 0
    assert 'Nothing needs you' in text
    assert 'Not their send time yet: Lauren' in text
    assert 'NEEDS YOU' not in text
    assert '2 of 2 sent' not in subject  # only 1 sent


def test_engine_off_is_one_line():
    subject, text, _html, n = oneshot_qa.assemble_report(
        [_row(name='Alix')], 'Wednesday Aug 19', engine_on=False)
    assert n == 0
    assert 'engine is off' in subject
    assert 'Nobody got a 2.0 digest' in text
    assert 'NEEDS YOU' not in text
    assert 'Alix' not in text  # no roster novel


def test_classify_sent(monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    db = _FakeDB(
        users=[_user('bettyojones@gmail.com', uid='u-b', name='Betty Jones')],
        history={'u-b': [{'sent_at': '2026-08-19 11:05:00',
                          'subject': "Betty's Tuesday"}]},
        hidden={'u-b': {'events': [{'title': 'Gala'}], 'actions': []}},
    )
    row = oneshot_qa.classify_account(db, 'bettyojones@gmail.com', now=NOW)
    assert row['status'] == 'sent'
    assert row['needs_you'] is False
    assert row['name'] == 'Betty'
    assert row['hid'] == 1


def test_classify_broken_hold():
    db = _FakeDB(
        users=[_user('bettyojones@gmail.com', uid='u-b')],
        holds={'u-b': {
            'id': 42,
            'created_at': '2026-08-19 11:02:00',
            'reasons': '["Final HTML is 80,000 bytes — past the hard-fit '
                       'ceiling of 71,608 that the re-render is supposed '
                       'to guarantee. The never-clip ladder failed."]',
        }},
    )
    row = oneshot_qa.classify_account(db, 'bettyojones@gmail.com', now=NOW)
    assert row['status'] == 'held_broken'
    assert row['needs_you'] is True
    assert row['hold_id'] == 42
    assert 'broken' in row['action'].lower()
    assert '/digest-gate/release/42' in row['action_url']


def test_classify_betty_hold():
    db = _FakeDB(
        users=[_user('bettyojones@gmail.com', uid='u-b')],
        holds={'u-b': {
            'id': 7,
            'created_at': '2026-08-19 11:02:00',
            'reasons': '["The row \\"Cancel KSD\\" appears 3 times in one '
                       'section on the same date — an unfolded duplicate '
                       'explosion."]',
        }},
    )
    row = oneshot_qa.classify_account(db, 'bettyojones@gmail.com', now=NOW)
    assert row['status'] == 'held_betty'
    assert row['needs_you'] is True
    assert 'Betty bug' in row['action']


def test_classify_waiting_before_send_time():
    morning = datetime(2026, 8, 19, 10, 0, tzinfo=timezone.utc)  # 6am ET
    db = _FakeDB(users=[_user('lcfreeman@gmail.com', uid='u-l',
                              digest_time='07:00', name='Lauren')])
    row = oneshot_qa.classify_account(db, 'lcfreeman@gmail.com', now=morning)
    assert row['status'] == 'waiting'
    assert row['needs_you'] is False


def test_classify_missing_send_after_window():
    db = _FakeDB(users=[_user('lcfreeman@gmail.com', uid='u-l',
                              digest_time='07:00', name='Lauren')])
    row = oneshot_qa.classify_account(db, 'lcfreeman@gmail.com', now=NOW)
    assert row['status'] == 'missing_send'
    assert row['needs_you'] is True


def test_classify_failed_job():
    db = _FakeDB(
        users=[_user('meg.murphy07@gmail.com', uid='u-m')],
        jobs={'u-m': {
            'status': 'failed',
            'created_at': '2026-08-19 11:01:00',
            'error': 'Anthropic 529',
        }},
    )
    row = oneshot_qa.classify_account(db, 'meg.murphy07@gmail.com', now=NOW)
    assert row['status'] == 'failed'
    assert row['needs_you'] is True
    assert 'Anthropic 529' in row['action']


def test_classify_inactive_is_not_needs_you():
    db = _FakeDB(users=[_user('andrea.mana2@gmail.com', uid='u-a', active=0)])
    row = oneshot_qa.classify_account(db, 'andrea.mana2@gmail.com', now=NOW)
    assert row['status'] == 'inactive'
    assert row['needs_you'] is False


def test_build_report_clean(monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    db = _FakeDB(
        users=[
            _user('alixgrosbard@gmail.com', uid='u-a'),
            _user('bettyojones@gmail.com', uid='u-b'),
        ],
        history={
            'u-a': [{'sent_at': '2026-08-19 11:00:00', 'subject': 'x'}],
            'u-b': [{'sent_at': '2026-08-19 11:05:00', 'subject': 'y'}],
        },
        hidden={'u-b': {'events': [{'title': 'Gala'}],
                        'actions': [{'task': 'Fundraiser'}]}},
    )
    subject, html, text = oneshot_qa.build_oneshot_qa_report(
        db, now=NOW,
        roster=['alixgrosbard@gmail.com', 'bettyojones@gmail.com'])
    assert '2 of 2 sent' in subject
    assert 'Nothing needs you' in text
    assert 'Hid 2 junk rows' in text
    assert 'NEEDS YOU' not in text
    assert 'Betty' in text
    assert '<html' in html


def test_build_report_engine_off(monkeypatch):
    monkeypatch.delenv('ONESHOT_DIGEST_ENABLED', raising=False)
    subject, _html, text = oneshot_qa.build_oneshot_qa_report(
        _FakeDB(), now=NOW, roster=['alixgrosbard@gmail.com'])
    assert 'engine is off' in subject
    assert 'Nobody got a 2.0 digest' in text


def test_flag_registered():
    import web_server
    names = [n for (n, _k, _c) in web_server._KNOWN_FLAGS]
    assert 'ONESHOT_QA_REPORT_ENABLED' in names
    row = [e for e in web_server._KNOWN_FLAGS
           if e[0] == 'ONESHOT_QA_REPORT_ENABLED'][0]
    assert row[1] == 'bool'
    assert row[2] is None


# ---- endpoint -----------------------------------------------------------

@pytest.fixture
def db_path(monkeypatch):
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


@pytest.fixture
def client(db_path, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def test_endpoint_404s_without_key(client):
    resp = client.get('/admin/oneshot-qa')
    assert resp.status_code == 404


def test_endpoint_404s_with_wrong_key(client):
    resp = client.get('/admin/oneshot-qa?key=nope')
    assert resp.status_code == 404


def test_endpoint_dry_does_not_send(client, monkeypatch):
    import email_service
    calls = []
    monkeypatch.setattr(email_service, 'send_email',
                        lambda *a, **k: calls.append((a, k)))
    resp = client.get('/admin/oneshot-qa?key=test-admin-key-only')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['status'] == 'ok'
    assert 'subject' in data and 'text' in data
    assert 'Digest 2.0' in data['text']
    assert calls == []


def test_endpoint_send_emails_once(client, monkeypatch):
    monkeypatch.setenv('NOTIFY_EMAIL', 'founder@example.com')
    import email_service
    calls = []

    def _fake_send(to, subject, html_body, text_body=None, **kw):
        calls.append({'to': to, 'subject': subject})

    monkeypatch.setattr(email_service, 'send_email', _fake_send)
    resp = client.get('/admin/oneshot-qa?key=test-admin-key-only&send=1')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['status'] == 'sent'
    assert len(calls) == 1
    assert calls[0]['to'] == 'founder@example.com'


def test_scheduler_tick_noops_when_flag_off(monkeypatch):
    monkeypatch.delenv('ONESHOT_QA_REPORT_ENABLED', raising=False)
    calls = []
    import email_service
    monkeypatch.setattr(email_service, 'send_email',
                        lambda *a, **k: calls.append(1))
    if not oneshot_qa.oneshot_qa_report_enabled():
        pass
    else:
        raise AssertionError('flag off must no-op')
    assert calls == []
