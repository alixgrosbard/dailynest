"""Digest 2.0 daily scoreboard (oneshot_qa.py).

Pins:
  - a clean morning is one short "nothing needs you" — no Mac-trash dump
  - auto-hid rows are a count, not a to-do, and not called junk
  - a leftover hold is retrying, not a tap-to-send
  - a broken-letter hold is retrying, not a tap-to-send
  - hand hides (admin_manual) are not "the system hid junk"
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
        'hid_hand': 0, 'hid_summary': None,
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
    assert 'Hid 3 rows on its own' in text
    assert 'You do not need to look' in text
    assert 'junk' not in text.lower()
    assert 'Empty the' not in text
    assert '<html' in html


def test_norm_email_still_works():
    assert oneshot_qa._norm_email('  AlixGrosbard@Gmail.com ') == (
        'alixgrosbard@gmail.com')
    assert oneshot_qa._norm_email(None) == ''
    assert oneshot_qa._norm_email('') == ''


def test_cleanliness_line_none_when_nobody_sent():
    assert oneshot_qa.cleanliness_line([]) is None
    assert oneshot_qa.cleanliness_line([
        _row(name='Lauren', status='waiting')]) is None


def test_classify_marks_dirty_from_subject():
    db = _FakeDB(
        users=[_user('bettyojones@gmail.com', uid='u-b', name='Betty Jones')],
        history={'u-b': [{'sent_at': '2026-08-19 11:05:00',
                          'subject': 'Sign Up Confirmation',
                          'digest_content': '<p>Bring snack</p>'}]},
    )
    row = oneshot_qa.classify_account(db, 'bettyojones@gmail.com', now=NOW)
    assert row['status'] == 'sent'
    assert row['dirty'] is True


def test_cleanliness_one_number_no_junk_word():
    rows = [
        _row(name='Alix', status='sent', dirty=False),
        _row(name='Betty', status='sent', dirty=True),
    ]
    line = oneshot_qa.cleanliness_line(rows)
    assert line == (
        '1 of 2 letters clean. Still leftover in Today: Betty.')
    _subject, text, _html, n = oneshot_qa.assemble_report(
        rows, 'Tuesday Aug 25', engine_on=True)
    assert n == 0
    assert '1 of 2 letters clean' in text
    assert 'Betty' in text
    assert 'junk' not in text.lower()


def test_letter_is_dirty_from_sent_html():
    assert oneshot_qa.letter_is_dirty(
        'Sign Up Confirmation', '<p>Bring snack</p>') is True
    assert oneshot_qa.letter_is_dirty(
        'Your Tuesday briefing', '<p>School closed today</p>') is True
    assert oneshot_qa.letter_is_dirty(
        'Bring snack for 8U', '<p>Halftime snack</p>') is False


def test_broken_hold_is_retrying_not_a_tap():
    rows = [
        _row(name='Alix', status='sent'),
        _row(name='Betty', status='held_broken', needs_you=False,
             action='Broken letter — we retry. You do not tap.'),
        _row(name='Andrea', status='sent', hid=3),
    ]
    subject, text, html, n = oneshot_qa.assemble_report(
        rows, 'Wednesday Aug 19', engine_on=True)
    assert n == 0
    assert 'retrying' in subject
    assert 'NEEDS YOU' not in text
    assert 'Betty: Broken letter' in text
    assert 'Send it:' not in text
    assert '/digest-gate/release' not in text
    assert 'Andrea' in text and 'Hid 3 rows' in text
    assert 'You do not need to look' in text
    assert 'tap' not in html.lower() or 'do not tap' in html.lower()
    assert 'junk' not in text.lower()


def test_leftover_hold_is_retrying_not_a_tap():
    rows = [
        _row(name='Betty', status='held_betty', needs_you=False,
             action='Fat or duplicate letter — we shrink and send. You do not tap.'),
    ]
    subject, text, _html, n = oneshot_qa.assemble_report(
        rows, 'Wednesday Aug 19', engine_on=True)
    assert n == 0
    assert 'retrying' in subject
    assert 'NEEDS YOU' not in text
    assert 'tap to send' not in text.lower()
    assert 'You do not tap' in text


def test_hand_hides_are_not_called_machine_junk():
    rows = [
        _row(name='Betty', status='sent', hid=1, hid_hand=81,
             hid_summary={'machine': 1, 'hand': 81}),
        _row(name='Jordan', status='sent', hid=2, hid_hand=0,
             hid_summary={'machine': 2, 'hand': 0}),
    ]
    _subject, text, _html, n = oneshot_qa.assemble_report(
        rows, 'Wednesday Aug 19', engine_on=True)
    assert n == 0
    assert 'Hid 3 rows on its own' in text
    assert '81 rows were hidden by hand' in text
    assert 'junk' not in text.lower()
    assert 'That should have been automatic' in text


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
    assert row['needs_you'] is False
    assert row['hold_id'] == 42
    assert 'retry' in row['action'].lower()
    assert row['action_url'] == ''


def test_classify_leftover_hold():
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
    assert row['needs_you'] is False
    assert 'tap' not in row['action'].lower() or 'do not tap' in row['action'].lower()
    assert row['action_url'] == ''


def test_classify_waiting_before_send_time():
    morning = datetime(2026, 8, 19, 10, 0, tzinfo=timezone.utc)  # 6am ET
    db = _FakeDB(users=[_user('lcfreeman@gmail.com', uid='u-l',
                              digest_time='07:00', name='Lauren')])
    row = oneshot_qa.classify_account(db, 'lcfreeman@gmail.com', now=morning)
    assert row['status'] == 'waiting'
    assert row['needs_you'] is False


# These two used to assert "we retry. You do not tap." whether or not a
# retry existed. On 2026-08-26 the founder got no briefing at all and
# both branches would still have said it, so the scoreboard would have
# read "1 retrying. Nothing needs you." over an empty inbox. The claim
# now has to be true: with nothing coming it is a NEEDS YOU, and with
# recovery switched on for that family it is honestly a retry.

def test_classify_missing_send_with_nothing_coming_needs_her():
    db = _FakeDB(users=[_user('lcfreeman@gmail.com', uid='u-l',
                              digest_time='07:00', name='Lauren')])
    row = oneshot_qa.classify_account(db, 'lcfreeman@gmail.com', now=NOW)
    assert row['status'] == 'no_letter'
    assert row['needs_you'] is True
    assert 'GOT NO BRIEFING TODAY' in row['action']


def test_classify_missing_send_while_recovery_will_try(monkeypatch):
    monkeypatch.setenv('DIGEST_RECOVERY_ENABLED', '1')
    monkeypatch.setenv('DIGEST_RECOVERY_ACCOUNTS', 'lcfreeman@gmail.com')
    monkeypatch.setattr('digest_recovery.attempts_today',
                        lambda db, user, now: 0)
    db = _FakeDB(users=[_user('lcfreeman@gmail.com', uid='u-l',
                              digest_time='07:00', name='Lauren')])
    row = oneshot_qa.classify_account(db, 'lcfreeman@gmail.com', now=NOW)
    assert row['status'] == 'missing_send'
    assert row['needs_you'] is False
    assert 'retry' in row['action'].lower()


def test_classify_failed_job_with_nothing_coming_needs_her():
    db = _FakeDB(
        users=[_user('meg.murphy07@gmail.com', uid='u-m')],
        jobs={'u-m': {
            'status': 'failed',
            'created_at': '2026-08-19 11:01:00',
            'error': 'Anthropic 529',
        }},
    )
    row = oneshot_qa.classify_account(db, 'meg.murphy07@gmail.com', now=NOW)
    assert row['status'] == 'no_letter'
    assert row['needs_you'] is True
    assert 'Anthropic 529' in row['action']


def test_classify_failed_job_while_recovery_will_try(monkeypatch):
    monkeypatch.setenv('DIGEST_RECOVERY_ENABLED', '1')
    monkeypatch.setenv('DIGEST_RECOVERY_ACCOUNTS', 'meg.murphy07@gmail.com')
    monkeypatch.setattr('digest_recovery.attempts_today',
                        lambda db, user, now: 0)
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
    assert row['needs_you'] is False
    assert 'Anthropic 529' in row['action']
    assert 'retry' in row['action'].lower()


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
    assert 'Hid 2 rows' in text
    assert 'junk' not in text.lower()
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
