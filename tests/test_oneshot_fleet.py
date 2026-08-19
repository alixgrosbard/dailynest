"""Digest 2.0 fleet cutover: grade, promote, park, fleet flag.

Offline. See oneshot_cutover.py and docs/DIGEST_THAT_WORKS_2026-08-14.md.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_cutover
import oneshot_digest


AS_OF = '2026-08-14'
CHILDREN = [{'name': 'Lucie'}, {'name': 'Jack'}]


@pytest.fixture(autouse=True)
def _clear_cutover_flags(monkeypatch):
    for name in (
            'ONESHOT_DIGEST_ENABLED', 'ONESHOT_FLEET_ENABLED',
            'ONESHOT_NEW_SIGNUPS_ENABLED', 'ONESHOT_CUTOVER_WAVES_ENABLED',
            'ONESHOT_DIGEST_ACCOUNTS', 'ONESHOT_CUTOVER_WAVE_SIZE'):
        monkeypatch.delenv(name, raising=False)


def _score(pipeline, oneshot, children=None, flags=None):
    return oneshot_cutover.score_cutover(
        pipeline, oneshot, children=children or CHILDREN,
        flags=flags, as_of=AS_OF)


# ---------------------------------------------------------------- grade

def test_miss_named_kid_event_fails():
    pipeline = {
        'events': [
            {'title': "Lucie's gymnastics start", 'date': '2026-09-02',
             'child': 'Lucie'},
            {'title': 'Picture day', 'date': '2026-08-21', 'child': 'Jack'},
        ],
        'action_items': [],
    }
    oneshot = {
        'events': [
            {'title': 'Picture day', 'date': '2026-08-21', 'child': 'Jack'},
        ],
        'action_items': [],
    }
    grade = _score(pipeline, oneshot)
    assert grade['verdict'] == 'fail'
    assert any('gymnastics' in m['title'].lower() for m in grade['missed'])


def test_photo_catalog_is_not_a_miss():
    pipeline = {
        'events': [],
        'action_items': [
            {'task': "View Millie's 14 new camp photos", 'child': 'Millie'},
            {'task': 'Submit Millie paperwork', 'deadline': '2026-08-18',
             'child': 'Millie'},
        ],
    }
    oneshot = {
        'events': [],
        'action_items': [
            {'task': 'Submit Millie paperwork', 'deadline': '2026-08-18',
             'child': 'Millie'},
        ],
    }
    grade = _score(pipeline, oneshot, children=[{'name': 'Millie'}])
    assert grade['verdict'] == 'pass'
    assert grade['missed'] == []


def test_family_only_miss_is_not_a_fail():
    pipeline = {
        'events': [
            {'title': 'All-school spirit day', 'date': '2026-09-01',
             'child': 'Family'},
        ],
        'action_items': [],
    }
    oneshot = {'events': [], 'action_items': []}
    grade = _score(pipeline, oneshot)
    assert grade['verdict'] == 'pass'


def test_wrong_kid_holds():
    pipeline = {'events': [], 'action_items': []}
    oneshot = {
        'events': [{'title': 'Soccer', 'date': '2026-09-10', 'child': 'Jack'}],
        'action_items': [],
    }
    grade = _score(
        pipeline, oneshot,
        flags=[{'cls': 'wrong_kid', 'action': 'relabel', 'title': 'Soccer'}])
    assert grade['verdict'] == 'hold'


def test_systemic_fails():
    grade = _score(
        {'events': [], 'action_items': []},
        {'events': [{'title': 'X', 'child': 'Jack'}], 'action_items': []},
        flags=[{'cls': 'systemic', 'action': 'report', 'title': 'X'}])
    assert grade['verdict'] == 'fail'


def test_brief_error_fails():
    grade = _score({'events': [], 'action_items': []}, {'error': 'spend cap'})
    assert grade['verdict'] == 'fail'
    assert 'spend cap' in grade['error']


def test_empty_oneshot_with_named_kid_store_fails():
    pipeline = {
        'events': [
            {'title': "Lucie's gymnastics start", 'date': '2026-09-02',
             'child': 'Lucie'},
        ],
        'action_items': [],
    }
    grade = _score(pipeline, {'events': [], 'action_items': []})
    assert grade['verdict'] == 'fail'


def test_quiet_inbox_passes():
    grade = _score({'events': [], 'action_items': []},
                   {'events': [], 'action_items': []})
    assert grade['verdict'] == 'pass'


def test_past_named_event_is_not_a_miss():
    pipeline = {
        'events': [
            {'title': "Jack's last camp day", 'date': '2026-08-01',
             'child': 'Jack'},
        ],
        'action_items': [],
    }
    grade = _score(pipeline, {'events': [], 'action_items': []})
    assert grade['verdict'] == 'pass'


def test_hide_pile_holds():
    flags = [
        {'cls': 'marketing', 'action': 'hide', 'title': f'Ad {i}'}
        for i in range(4)
    ]
    grade = _score(
        {'events': [], 'action_items': []},
        {'events': [{'title': 'Ad 0', 'child': 'Family'}], 'action_items': []},
        flags=flags)
    assert grade['verdict'] == 'hold'


# ---------------------------------------------------------------- gates

def test_flags_default_off():
    assert oneshot_cutover.oneshot_fleet_enabled() is False
    assert oneshot_cutover.oneshot_new_signups_enabled() is False
    assert oneshot_cutover.oneshot_cutover_waves_enabled() is False
    assert oneshot_digest.user_on_live_path('stranger@example.com') is False


def test_allowlist_still_works(monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    assert oneshot_digest.user_on_live_path('alixgrosbard@gmail.com') is True
    assert oneshot_digest.user_on_live_path('stranger@example.com') is False


def test_park_beats_allowlist(monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    user = {
        'id': 'u1',
        'email': 'alixgrosbard@gmail.com',
        'oneshot_blocked_at': '2026-08-19 12:00:00',
    }
    assert oneshot_digest.user_on_live_path(
        'alixgrosbard@gmail.com', user=user) is False


def test_promote_without_allowlist(monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    user = {
        'id': 'u2',
        'email': 'newfamily@example.com',
        'oneshot_live_at': '2026-08-19 12:00:00',
    }
    assert oneshot_digest.user_on_live_path(
        'newfamily@example.com', user=user) is True
    assert oneshot_digest.user_on_live_path(
        'other@example.com',
        user={'id': 'u3', 'email': 'other@example.com'}) is False


def test_park_beats_fleet(monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    monkeypatch.setenv('ONESHOT_FLEET_ENABLED', '1')
    parked = {
        'id': 'u4',
        'email': 'parked@example.com',
        'oneshot_blocked_at': '2026-08-19 12:00:00',
    }
    live = {'id': 'u5', 'email': 'anyone@example.com'}
    assert oneshot_digest.user_on_live_path(
        'parked@example.com', user=parked) is False
    assert oneshot_digest.user_on_live_path(
        'anyone@example.com', user=live) is True
    # No account row — fleet does not invent a customer.
    assert oneshot_digest.user_on_live_path(
        'ghost@example.com', user=None, db=None) is False


def test_master_off_beats_fleet_and_promote(monkeypatch):
    monkeypatch.setenv('ONESHOT_FLEET_ENABLED', '1')
    user = {
        'id': 'u6',
        'email': 'alixgrosbard@gmail.com',
        'oneshot_live_at': '2026-08-19 12:00:00',
    }
    assert oneshot_digest.user_on_live_path(
        'alixgrosbard@gmail.com', user=user) is False


def test_new_signup_never_sent(monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    monkeypatch.setenv('ONESHOT_NEW_SIGNUPS_ENABLED', '1')

    class _DB:
        def get_user_digest_history(self, user_id, limit=1):
            return []

    user = {'id': 'u7', 'email': 'brandnew@example.com'}
    assert oneshot_digest.user_on_live_path(
        'brandnew@example.com', user=user, db=_DB()) is True

    class _Old:
        def get_user_digest_history(self, user_id, limit=1):
            return [{'sent_at': '2026-08-01 07:00:00'}]

    assert oneshot_digest.user_on_live_path(
        'brandnew@example.com', user=user, db=_Old()) is False


# ---------------------------------------------------------------- wave / db

def test_promote_and_park_round_trip(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    uid = temp_db.create_user('pat@example.com', 'g-pat', 'Pat')
    user = temp_db.get_user(uid)
    assert oneshot_digest.user_on_live_path(
        'pat@example.com', user=user, db=temp_db) is False
    oneshot_cutover.promote_user(temp_db, user, spawn_scan=False)
    user = temp_db.get_user(uid)
    assert user['oneshot_live_at']
    assert oneshot_digest.user_on_live_path(
        'pat@example.com', user=user, db=temp_db) is True
    oneshot_cutover.park_user(temp_db, user, reason='wrong kid on Charlie')
    user = temp_db.get_user(uid)
    assert user['oneshot_blocked_at']
    assert not user['oneshot_live_at']
    assert oneshot_digest.user_on_live_path(
        'pat@example.com', user=user, db=temp_db) is False
    oneshot_cutover.unpark_user(temp_db, user)
    user = temp_db.get_user(uid)
    assert not user['oneshot_blocked_at']
    assert oneshot_digest.user_on_live_path(
        'pat@example.com', user=user, db=temp_db) is False


def test_record_grade_and_wave_promotes_passes(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    monkeypatch.setenv('ONESHOT_CUTOVER_WAVE_SIZE', '2')
    a = temp_db.create_user('a@example.com', 'g-a', 'Ann')
    b = temp_db.create_user('b@example.com', 'g-b', 'Bea')
    temp_db.create_user('c@example.com', 'g-c', 'Cara')

    def fake_grade(user):
        email = user['email']
        verdict = 'pass' if email.startswith('a@') else 'hold'
        grade = {
            'verdict': verdict,
            'email': email,
            'user_id': user['id'],
            'reasons': ['ok'] if verdict == 'pass' else ['look'],
            'missed': [],
            'pipeline_events': 0,
            'oneshot_events': 1,
            'check_classes': {},
        }
        temp_db.record_oneshot_grade(user['id'], email, verdict, grade)
        return grade

    planned = oneshot_cutover.plan_wave(temp_db, limit=2)
    assert len(planned) == 2
    summary = oneshot_cutover.execute_wave(
        temp_db, limit=2, promote_passes=True, grade_fn=fake_grade,
        spawn_scan=False)
    assert summary['n'] == 2
    assert summary['passed'] == 1
    assert summary['held'] == 1
    assert summary['promoted'] == 1
    assert temp_db.get_user(a)['oneshot_live_at']
    assert not temp_db.get_user(b)['oneshot_live_at']
    assert temp_db.get_user(b)['oneshot_grade'] == 'hold'


def test_wave_skips_already_live_allowlist(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    temp_db.create_user('alixgrosbard@gmail.com', 'g-alix', 'Alix')
    temp_db.create_user('wait@example.com', 'g-w', 'Wait')
    planned = oneshot_cutover.plan_wave(temp_db, limit=10)
    emails = [p['email'] for p in planned]
    assert 'alixgrosbard@gmail.com' not in emails
    assert 'wait@example.com' in emails


def test_board_counts(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    uid = temp_db.create_user('ready@example.com', 'g-r', 'Ready')
    temp_db.record_oneshot_grade(uid, 'ready@example.com', 'pass', {
        'verdict': 'pass', 'missed': [], 'pipeline_events': 0,
        'oneshot_events': 0, 'check_classes': {},
    })
    rows = oneshot_cutover.board_rows(temp_db)
    counts = oneshot_cutover.board_counts(rows)
    assert counts['ready'] >= 1
    assert counts['live'] >= 0


def test_live_emails_includes_promoted(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    uid = temp_db.create_user('moved@example.com', 'g-m', 'Moved')
    user = temp_db.get_user(uid)
    oneshot_cutover.promote_user(temp_db, user, spawn_scan=False)
    emails = oneshot_cutover.live_emails(temp_db)
    assert 'moved@example.com' in emails
    assert 'alixgrosbard@gmail.com' in emails


def test_waves_processor_noops_when_flag_off():
    assert oneshot_cutover.process_cutover_waves() == {'skipped': 'engine_off'}


def test_admin_cutover_route_registered():
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), 'web_server.py')).read()
    assert "@app.route('/admin/oneshot-cutover')" in src
    assert 'oneshot_cutover_wave' in src
    main_src = open(os.path.join(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))), 'main.py')).read()
    assert 'user_on_live_path(user_email, user=user, db=db)' in main_src
