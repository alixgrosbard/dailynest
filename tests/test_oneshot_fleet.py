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


def _mark_sent(db, uid):
    db.log_digest(1, 1, '<p>prior</p>', user_id=uid)


def _score(pipeline, oneshot, children=None, flags=None, as_of=None):
    return oneshot_cutover.score_cutover(
        pipeline, oneshot, children=children or CHILDREN,
        flags=flags, as_of=as_of or AS_OF)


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
    assert grade['winner'] == '1.0_significantly_better'


def test_conserved_ledger_covers_a_stripped_preview_miss():
    """Josh 2026-08-21: persist=False dropped the copied to-do from the
    lists, but the conserve ledger still had it. That is not a miss."""
    pipeline = {
        'events': [],
        'action_items': [{
            'task': "Reply to Erica with preferred start time for Friday "
                    "8/21 session",
            'deadline': '2026-08-21',
            'child': 'Benji',
        }],
    }
    oneshot = {
        'events': [],
        'action_items': [],
        '_conserved': [{
            'kind': 'action',
            'title': "Reply to Erica with preferred start time for Friday "
                     "8/21 session",
        }],
    }
    grade = _score(pipeline, oneshot, children=[{'name': 'Benji'}],
                   flags=[{'action': 'hide', 'title': 'Reply to Erica'}])
    assert grade['verdict'] == 'pass'
    assert grade['missed'] == []


def test_repair_copies_saved_miss_and_passes():
    """Josh 2026-08-21: don't leave him on 1.0. Copy the saved to-do
    back in and check again."""
    pipeline = {
        'events': [],
        'action_items': [{
            'task': "Reply to Erica with preferred start time for Friday "
                    "8/21 session",
            'deadline': '2026-08-21',
            'child': 'Benji',
        }],
    }
    oneshot = {'events': [], 'action_items': []}
    missed = [{
        'kind': 'action',
        'title': "Reply to Erica with preferred start time for Friday "
                 "8/21 session",
        'child': 'Benji',
        'date': '2026-08-21',
    }]
    first = _score(pipeline, oneshot, children=[{'name': 'Benji'}])
    assert first['verdict'] == 'fail'
    repaired, added = oneshot_cutover.repair_cutover_misses(
        oneshot, pipeline, missed)
    assert added
    grade = _score(pipeline, repaired, children=[{'name': 'Benji'}])
    assert grade['verdict'] == 'pass'
    assert grade['missed'] == []


def test_copy_back_does_not_invent_catalog_noise():
    out = oneshot_cutover.copy_back_store_misses(
        {'events': [], 'action_items': []},
        open_events=[],
        open_actions=[{
            'task': "View Millie's 14 new camp photos",
            'child_name': 'Millie',
        }],
        children=[{'name': 'Millie'}],
        as_of='2026-08-21',
    )
    assert not out.get('_repaired')
    assert not (out.get('action_items') or [])


def test_repair_does_not_invent_a_line_that_is_not_saved():
    pipeline = {'events': [], 'action_items': []}
    oneshot = {'events': [], 'action_items': []}
    repaired, added = oneshot_cutover.repair_cutover_misses(
        oneshot, pipeline, [{
            'kind': 'event',
            'title': 'Made-up soccer game',
            'child': 'Lucie',
            'date': '2026-09-02',
        }])
    assert added == []
    assert repaired.get('coming_up') in (None, [])


def test_grade_user_repairs_a_store_miss(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    uid = temp_db.create_user('joshgold@gmail.com', 'g-j', 'Josh Gold')
    temp_db.add_child(uid, 'Benji')
    user = temp_db.get_user(uid)
    pipeline = {
        'events': [],
        'action_items': [{
            'task': "Reply to Erica with preferred start time for Friday "
                    "8/21 session",
            'deadline': '2026-08-21',
            'child': 'Benji',
        }],
    }
    empty = {'events': [], 'action_items': []}
    grade = oneshot_cutover.grade_user(
        temp_db, user, persist_grade=False, as_of='2026-08-21',
        oneshot_result=empty, pipeline_parsed=pipeline)
    assert grade['verdict'] == 'pass'
    assert grade.get('repaired')


def test_copy_back_puts_saved_action_on_empty_letter():
    """Josh 2026-08-21: the send path, not just the overnight check."""
    empty = {'events': [], 'action_items': []}
    out = oneshot_cutover.copy_back_store_misses(
        empty,
        open_events=[],
        open_actions=[{
            'task': "Reply to Erica with preferred start time for Friday "
                    "8/21 session",
            'deadline': '2026-08-21',
            'child_name': 'Benji',
        }],
        children=[{'name': 'Benji'}],
        as_of='2026-08-21',
    )
    tasks = [a.get('task') for a in (out.get('action_items') or [])]
    assert any('Erica' in (t or '') for t in tasks)
    assert out.get('_repaired')


def test_copy_back_puts_saved_event_on_coming_up():
    empty = {'events': [], 'action_items': [], 'coming_up': []}
    out = oneshot_cutover.copy_back_store_misses(
        empty,
        open_events=[{
            'title': 'Little Stars Season End',
            'start_time': '2026-08-28',
            'child_name': 'Sam',
        }],
        open_actions=[],
        children=[{'name': 'Sam'}],
        as_of='2026-08-21',
    )
    titles = [e.get('title') for e in (out.get('coming_up') or [])]
    assert 'Little Stars Season End' in titles
    assert out.get('_repaired')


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


def test_paperless_open_invite_is_not_a_miss():
    pipeline = {
        'events': [],
        'action_items': [
            {'task': 'View and reply to the message (and party invitation) '
                     'sent by Caroline & Nino on Paperless Post',
             'child': 'Caroline'},
            {'task': 'Open Paperless Post message from Caroline & Nino',
             'child': 'Caroline'},
            {'task': 'Cancel or reschedule appointment at least 24 business '
                     'hours in advance if needed — failure to do so results '
                     'in a $50 fee',
             'child': 'Caroline'},
            {'task': "Set up Caroline's ENT and Allergy Associates Patient "
                     'Portal account',
             'child': 'Caroline'},
        ],
    }
    grade = _score(pipeline, {'events': [], 'action_items': []},
                   children=[{'name': 'Caroline'}])
    assert grade['verdict'] == 'pass'
    assert grade['missed'] == []


def test_undated_leftover_todos_are_not_a_miss():
    pipeline = {
        'events': [],
        'action_items': [
            {'task': "Share Benji's back-to-school schedule with Erica",
             'child': 'Benji'},
            {'task': "Once Benji's back-to-school schedule is known, "
                     'coordinate a recurring therapy timeslot with Erica',
             'child': 'Benji'},
        ],
    }
    grade = _score(pipeline, {'events': [], 'action_items': []},
                   children=[{'name': 'Benji'}])
    assert grade['verdict'] == 'pass'
    assert grade['missed'] == []


def test_undated_named_homework_is_a_miss():
    """Allison Hamilton 2026-08-23: her 1.0 On your list was six
    undated homework rows. Dropping them is a fail, not leftover."""
    kids = [{'name': 'Carter'}, {'name': 'Quinn'}]
    pipeline = {
        'events': [],
        'action_items': [
            {'task': 'Complete Awana 2026-2027 Attendee Info Form online',
             'child': 'Carter'},
            {'task': 'Complete Awana 2026-2027 Attendee Info Form online',
             'child': 'Quinn'},
            {'task': 'Add funds to MySchoolBucks cafeteria account',
             'child': 'Quinn'},
            {'task': 'Pre-order school portraits online for free delivery '
                     'to Whitlow Elementary',
             'child': 'Quinn'},
            {'task': 'Pick up SC hot pink leotard from ADA office',
             'child': 'Quinn'},
            {'task': 'Respond to Whitlow PTO volunteer interest inquiry',
             'child': 'Quinn'},
            {'task': 'Vote daily for Camp Bow Wow Alpharetta in 2026 '
                     'Best of Georgia',
             'child': 'Carter'},
        ],
    }
    empty = _score(pipeline, {'events': [], 'action_items': []},
                   children=kids)
    assert empty['verdict'] == 'fail'
    titles = [m['title'].lower() for m in empty['missed']]
    kids_missed = {(m['title'], m.get('child')) for m in empty['missed']}
    assert sum('awana' in t for t in titles) == 2
    assert ('Complete Awana 2026-2027 Attendee Info Form online',
            'Carter') in kids_missed
    assert ('Complete Awana 2026-2027 Attendee Info Form online',
            'Quinn') in kids_missed
    assert any('myschoolbucks' in t or 'cafeteria' in t for t in titles)
    assert any('portrait' in t for t in titles)
    assert any('leotard' in t for t in titles)
    assert any('pto' in t for t in titles)
    assert not any('bow wow' in t or 'best of georgia' in t for t in titles)

    one_awana = _score(
        pipeline,
        {'events': [], 'action_items': [
            {'task': 'Complete Awana 2026-2027 Attendee Info Form online',
             'child': 'Carter'},
        ]},
        children=kids)
    assert one_awana['verdict'] == 'fail'
    leftover_kids = {m.get('child') for m in one_awana['missed']
                     if 'awana' in (m['title'] or '').lower()}
    assert leftover_kids == {'Quinn'}


def test_yearbook_and_school_sports_are_misses_voly_is_not():
    """Eloise yearbook photos are still-true homework. Amy's VOLY
    volunteer dump and a post-camp extra week are leftover."""
    pipeline = {
        'events': [],
        'action_items': [
            {'task': 'Submit back-to-school photos to the Walnut Acres '
                     'yearbook',
             'child': 'Eloise'},
            {'task': 'Register with VOLY for annual Hill Elementary '
                     'volunteer registration',
             'child': 'Ayden'},
            {'task': 'Register for Amazing Athletes Post-Camp Week at Mohawk',
             'child': 'Ari'},
        ],
    }
    grade = _score(pipeline, {'events': [], 'action_items': []},
                   children=[{'name': 'Eloise'}, {'name': 'Ayden'},
                             {'name': 'Ari'}])
    assert grade['verdict'] == 'fail'
    titles = [m['title'].lower() for m in grade['missed']]
    assert any('yearbook' in t for t in titles)
    assert not any('voly' in t for t in titles)
    assert not any('post-camp' in t for t in titles)


def test_named_rec_soccer_is_a_miss_spots_fill_and_vote_are_not():
    """Lola's named rec-soccer signup is still-true homework. Allison
    leftover UFA spots-fill dump and a Camp Bow Wow vote are not."""
    pipeline = {
        'events': [],
        'action_items': [
            {'task': 'Register Lola Phillips for LNYSA Fall 2026 '
                     'Recreational Soccer before late fees start (Aug 19)',
             'deadline': '2026-08-19', 'child': 'Lola'},
            {'task': 'Register for UFA Fall Recreational Soccer at '
                     'unitedfa.org/rec-forsyth before spots fill',
             'child': 'Unknown'},
            {'task': 'Vote daily for Camp Bow Wow Alpharetta in 2026 '
                     'Best of Georgia',
             'child': 'Carter'},
        ],
    }
    grade = _score(pipeline, {'events': [], 'action_items': []},
                   children=[{'name': 'Lola Phillips'},
                             {'name': 'Liliana Phillips'},
                             {'name': 'Carter'}],
                   as_of='2026-08-23')
    assert grade['verdict'] == 'fail'
    titles = [m['title'].lower() for m in grade['missed']]
    assert any('lola' in t and 'soccer' in t for t in titles)
    assert not any('spots fill' in t or 'unitedfa' in t for t in titles)
    assert not any('bow wow' in t or 'best of georgia' in t for t in titles)


def test_repair_puts_back_the_other_kids_same_form():
    kids = [{'name': 'Carter'}, {'name': 'Quinn'}]
    pipeline = {
        'events': [],
        'action_items': [
            {'task': 'Complete Awana 2026-2027 Attendee Info Form online',
             'child': 'Carter'},
            {'task': 'Complete Awana 2026-2027 Attendee Info Form online',
             'child': 'Quinn'},
        ],
    }
    oneshot = {
        'events': [],
        'action_items': [
            {'task': 'Complete Awana 2026-2027 Attendee Info Form online',
             'child': 'Carter'},
        ],
    }
    grade = _score(pipeline, oneshot, children=kids)
    repaired, added = oneshot_cutover.repair_cutover_misses(
        oneshot, pipeline, grade['missed'], children=kids)
    kids_on_letter = {
        (a.get('child') or '')
        for a in repaired['action_items']
        if 'awana' in (a.get('task') or '').lower()
    }
    assert kids_on_letter == {'Carter', 'Quinn'}
    again = _score(pipeline, repaired, children=kids)
    assert not any('awana' in (m['title'] or '').lower()
                   for m in again['missed'])


def test_dated_named_kid_action_still_fails():
    pipeline = {
        'events': [],
        'action_items': [
            {'task': 'Reply to Erica confirming Friday 8/21',
             'deadline': '2026-08-21', 'child': 'Benji'},
        ],
    }
    grade = _score(pipeline, {'events': [], 'action_items': []},
                   children=[{'name': 'Benji'}])
    assert grade['verdict'] == 'fail'
    assert any('erica' in (m['title'] or '').lower() for m in grade['missed'])


def test_recently_late_named_form_is_a_miss():
    pipeline = {
        'events': [],
        'action_items': [
            {'task': 'Print, sign, and return the RUSD Family Handbook '
                     'Acknowledgement Form',
             'deadline': '2026-08-20', 'child': 'Charles'},
        ],
    }
    grade = _score(pipeline, {'events': [], 'action_items': []},
                   children=[{'name': 'Charles'}], as_of='2026-08-23')
    assert grade['verdict'] == 'fail'
    assert any('handbook' in (m['title'] or '').lower()
               for m in grade['missed'])


def test_coming_up_covers_a_stored_named_kid_event():
    pipeline = {
        'events': [
            {'title': 'Medical Forms Due to The Brownstone School',
             'date': '2026-08-31', 'child': 'Daniel'},
        ],
        'action_items': [],
    }
    oneshot = {
        'events': [],
        'coming_up': [
            {'title': 'Medical Forms Due to The Brownstone School',
             'start_time': '2026-08-31', 'child_name': 'Daniel'},
        ],
        'action_items': [],
    }
    grade = _score(pipeline, oneshot, children=[{'name': 'Daniel'}])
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


def test_grace_period_family_pill_is_not_a_miss():
    """A kid named Grace must not make 'grace period' a failed check."""
    pipeline = {
        'events': [
            {'title': 'Payment grace period ends September 4',
             'date': '2026-09-04', 'child': 'Family'},
        ],
        'action_items': [],
    }
    grade = _score(pipeline, {'events': [], 'action_items': []},
                   children=[{'name': 'Grace'}, {'name': 'Will'}])
    assert grade['verdict'] == 'pass'
    assert grade['missed'] == []


def test_family_pill_that_names_a_kid_is_still_a_miss():
    """Neha: Enroll Lyla on Family is a real kid line."""
    pipeline = {
        'events': [
            {'title': 'Enroll Lyla for Summer 2027 at Camp Walden',
             'date': '2026-09-01', 'child': 'Family'},
        ],
        'action_items': [],
    }
    grade = _score(pipeline, {'events': [], 'action_items': []},
                   children=[{'name': 'Lyla'}, {'name': 'Bodie'}])
    assert grade['verdict'] == 'fail'
    assert any('lyla' in (m['title'] or '').lower() for m in grade['missed'])


def test_grace_possessive_family_pill_is_a_miss():
    pipeline = {
        'events': [
            {'title': "Grace's dental checkup", 'date': '2026-08-24',
             'child': 'Family'},
        ],
        'action_items': [],
    }
    grade = _score(pipeline, {'events': [], 'action_items': []},
                   children=[{'name': 'Grace'}])
    assert grade['verdict'] == 'fail'


def test_copy_back_does_not_invent_grace_period():
    out = oneshot_cutover.copy_back_store_misses(
        {'events': [], 'action_items': [], 'coming_up': []},
        open_events=[{
            'title': 'Payment grace period ends September 4',
            'start_time': '2026-09-04',
            'child_name': 'Family',
        }],
        open_actions=[],
        children=[{'name': 'Grace'}, {'name': 'Will'}],
        as_of='2026-08-21',
    )
    assert not out.get('_repaired')
    assert not (out.get('coming_up') or [])


def test_copy_back_family_pill_when_title_names_kid():
    out = oneshot_cutover.copy_back_store_misses(
        {'events': [], 'action_items': [], 'coming_up': []},
        open_events=[{
            'title': 'Enroll Lyla for Summer 2027 at Camp Walden',
            'start_time': '2026-09-01',
            'child_name': 'Family',
        }],
        open_actions=[],
        children=[{'name': 'Lyla'}, {'name': 'Bodie'}],
        as_of='2026-08-21',
    )
    titles = [e.get('title') for e in (out.get('coming_up') or [])]
    assert any('Lyla' in (t or '') for t in titles)
    assert out.get('_repaired')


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


def test_empty_preview_with_conserved_ledger_is_not_empty_fail():
    """If the preview stripped every row but the store-floor copied them
    in, do not fail the family as an empty briefing."""
    pipeline = {
        'events': [
            {'title': "Lucie's gymnastics start", 'date': '2026-09-02',
             'child': 'Lucie'},
        ],
        'action_items': [],
    }
    oneshot = {
        'events': [],
        'action_items': [],
        '_conserved': [{
            'kind': 'event',
            'title': "Lucie's gymnastics start",
        }],
    }
    grade = _score(pipeline, oneshot)
    assert grade['verdict'] == 'pass'
    assert grade['missed'] == []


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

def test_flags_default_off_except_kill_switches():
    assert oneshot_cutover.oneshot_fleet_enabled() is False
    assert oneshot_cutover.oneshot_new_signups_enabled() is True
    assert oneshot_cutover.oneshot_cutover_waves_enabled() is True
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


def test_new_signup_is_not_automatically_live(monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')

    class _DB:
        def get_last_digest_sent_at(self, user_id):
            return None

        def get_user_digest_history(self, user_id, limit=1):
            return []

    user = {'id': 'u7', 'email': 'brandnew@example.com'}
    assert oneshot_digest.user_on_live_path(
        'brandnew@example.com', user=user, db=_DB()) is False
    assert oneshot_cutover.should_dual_trial_new_user(user, db=_DB()) is True

    monkeypatch.setenv('ONESHOT_NEW_SIGNUPS_ENABLED', '0')
    assert oneshot_cutover.should_dual_trial_new_user(user, db=_DB()) is False


def test_waves_kill_switch(monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    assert oneshot_cutover.oneshot_cutover_waves_enabled() is True
    monkeypatch.setenv('ONESHOT_CUTOVER_WAVES_ENABLED', '0')
    assert oneshot_cutover.oneshot_cutover_waves_enabled() is False
    assert oneshot_cutover.process_cutover_waves() == {'skipped': 'waves_off'}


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
    _mark_sent(temp_db, a)
    _mark_sent(temp_db, b)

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
    wait = temp_db.create_user('wait@example.com', 'g-w', 'Wait')
    _mark_sent(temp_db, wait)
    planned = oneshot_cutover.plan_wave(temp_db, limit=10)
    emails = [p['email'] for p in planned]
    assert 'alixgrosbard@gmail.com' not in emails
    assert 'wait@example.com' in emails


def test_local_digest_hour_defaults_and_parses():
    assert oneshot_cutover.local_digest_hour({}) == 7
    assert oneshot_cutover.local_digest_hour({'digest_time': '07:00'}) == 7
    assert oneshot_cutover.local_digest_hour(
        {'digest_time': '07:00,19:00'}) == 7
    assert oneshot_cutover.local_digest_hour({'digest_time': '19:00'}) == 19
    assert oneshot_cutover.local_digest_hour({'digest_time': 'nope'}) == 7
    assert oneshot_cutover.parse_digest_hour('7') == 7
    assert oneshot_cutover.parse_digest_hour('19') == 19
    assert oneshot_cutover.parse_digest_hour('') is None
    assert oneshot_cutover.parse_digest_hour('99') is None
    assert oneshot_cutover.parse_digest_hour('am') is None


def test_plan_wave_hour_7_skips_evening_families(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    morning = temp_db.create_user('seven@example.com', 'g-7', 'Seven')
    evening = temp_db.create_user('sevenpm@example.com', 'g-19', 'Eve')
    _mark_sent(temp_db, morning)
    _mark_sent(temp_db, evening)
    temp_db.update_user(evening, digest_time='19:00')
    seven = [p['email'] for p in oneshot_cutover.plan_wave(
        temp_db, limit=10, hour=7)]
    assert 'seven@example.com' in seven
    assert 'sevenpm@example.com' not in seven
    both = [p['email'] for p in oneshot_cutover.plan_wave(
        temp_db, limit=10)]
    assert 'seven@example.com' in both
    assert 'sevenpm@example.com' in both
    assert oneshot_cutover.pending_count(temp_db, hour=7) == 1
    assert oneshot_cutover.pending_count(temp_db) == 2


def test_board_counts(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    uid = temp_db.create_user('ready@example.com', 'g-r', 'Ready')
    _mark_sent(temp_db, uid)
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
    assert 'oneshot_cutover_wave_am' in src
    assert 'oneshot_cutover_wave_2026_08_21_retry' in src
    main_src = open(os.path.join(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))), 'main.py')).read()
    assert 'user_on_live_path(user_email, user=user, db=db)' in main_src
    assert 'should_dual_trial_new_user' in main_src
    assert 'run_new_user_dual_trial' in main_src
    assert 'graded=_dual.get(\'oneshot_result\')' in main_src
    assert 'clamp_admin_wave_limit' in src
    assert 'retry_fails' in src
    assert 'hour=7' in src
    assert 'remaining_7am' in src


def test_named_extra_makes_2_0_better():
    pipeline = {
        'events': [
            {'title': 'Picture day', 'date': '2026-08-21', 'child': 'Jack'},
        ],
        'action_items': [],
    }
    oneshot = {
        'events': [
            {'title': 'Picture day', 'date': '2026-08-21', 'child': 'Jack'},
            {'title': "Lucie's gymnastics start", 'date': '2026-09-02',
             'child': 'Lucie'},
        ],
        'action_items': [],
    }
    grade = _score(pipeline, oneshot)
    assert grade['verdict'] == 'pass'
    assert grade['winner'] == '2.0_better'


def test_quiet_inbox_is_a_tie():
    grade = _score({'events': [], 'action_items': []},
                   {'events': [], 'action_items': []})
    assert grade['verdict'] == 'pass'
    assert grade['winner'] == 'tie'


def test_junk_explosion_holds_not_a_fake_1_0_win():
    flags = [
        {'cls': 'marketing', 'action': 'hide', 'title': f'Ad {i}'}
        for i in range(8)
    ]
    grade = _score(
        {'events': [], 'action_items': []},
        {'events': [{'title': 'Ad 0', 'child': 'Family'}], 'action_items': []},
        flags=flags)
    assert grade['verdict'] == 'hold'
    assert grade['winner'] == '1.0_better'


def test_daily_quota_hits_september_pace(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    ids = []
    for i in range(14):
        uid = temp_db.create_user(f'p{i}@example.com', f'g-{i}', f'P{i}')
        _mark_sent(temp_db, uid)
        ids.append(uid)
    today = oneshot_cutover.date(2026, 8, 19)
    assert oneshot_cutover.days_until_deadline(today) == 14
    assert oneshot_cutover.daily_quota(temp_db, today=today) == 1
    today_late = oneshot_cutover.date(2026, 9, 2)
    assert oneshot_cutover.days_until_deadline(today_late) == 0
    assert oneshot_cutover.daily_quota(temp_db, today=today_late) == min(
        14, oneshot_cutover.MAX_DAILY_QUOTA)


def test_wave_skips_never_sent(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    temp_db.create_user('new@example.com', 'g-new', 'New')
    old = temp_db.create_user('old@example.com', 'g-old', 'Old')
    _mark_sent(temp_db, old)
    planned = oneshot_cutover.plan_wave(temp_db, limit=10)
    emails = [p['email'] for p in planned]
    assert 'new@example.com' not in emails
    assert 'old@example.com' in emails


def test_halt_on_high_fail_rate():
    summary = {
        'n': 5, 'failed': 3, 'pipeline_significantly_better': 3,
        'passed': 2, 'held': 0, 'promoted': 2,
        'results': [
            {'reasons': ['2.0 did not finish: spend cap'], 'error': 'spend cap'},
            {'reasons': ['2.0 did not finish: spend cap'], 'error': 'spend cap'},
            {'reasons': ['2.0 did not finish: spend cap'], 'error': 'spend cap'},
            {'reasons': ['Safe to move.'], 'error': None},
            {'reasons': ['Safe to move.'], 'error': None},
        ],
    }
    halt, why = oneshot_cutover.should_halt_wave(summary)
    assert halt is True
    assert 'stopped' in why.lower() or 'look' in why.lower()
    assert 'grader_v%d' % oneshot_cutover.GRADER_VERSION in why
    small = {
        'n': 2, 'failed': 2, 'pipeline_significantly_better': 2,
        'results': [
            {'reasons': ['2.0 did not finish: spend cap'], 'error': 'spend cap'},
            {'reasons': ['2.0 did not finish: spend cap'], 'error': 'spend cap'},
        ],
    }
    halt, _ = oneshot_cutover.should_halt_wave(small)
    assert halt is False


def test_leftover_todo_fails_do_not_halt_the_fleet():
    summary = {
        'n': 5, 'failed': 5, 'pipeline_significantly_better': 5,
        'results': [
            {'reasons': ['2.0 dropped 10 real kid items the old briefing had.'],
             'missed': [{'title': 'Open Paperless Post'}], 'error': None},
        ] * 5,
    }
    halt, _ = oneshot_cutover.should_halt_wave(summary)
    assert halt is False


def test_process_halts_and_stays_halted(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    users = []
    for i in range(3):
        uid = temp_db.create_user(f'f{i}@example.com', f'g-f{i}', f'F{i}')
        _mark_sent(temp_db, uid)
        users.append(uid)

    def fail_grade(user):
        return {
            'verdict': 'fail',
            'email': user['email'],
            'user_id': user['id'],
            'winner': '1.0_significantly_better',
            'reasons': ['2.0 did not finish: spend cap'],
            'missed': [],
            'error': 'spend cap',
        }

    summary = oneshot_cutover.process_cutover_waves(
        db=temp_db, today=oneshot_cutover.date(2026, 9, 1),
        notify=False, spawn_scan=False, grade_fn=fail_grade)
    assert summary.get('halted') is True
    assert summary.get('n') >= 3
    assert oneshot_cutover.cutover_halted(temp_db) is True
    again = oneshot_cutover.process_cutover_waves(
        db=temp_db, today=oneshot_cutover.date(2026, 9, 1),
        notify=False, spawn_scan=False, grade_fn=fail_grade)
    assert again.get('skipped') == 'halted'
    temp_db.clear_oneshot_cutover_halt()
    assert oneshot_cutover.cutover_halted(temp_db) is False


def test_stale_halt_from_old_grader_clears(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    uid = temp_db.create_user('ann@example.com', 'g-ann', 'Ann')
    _mark_sent(temp_db, uid)
    temp_db.set_oneshot_cutover_halt(
        'Too many families failed the check today (5 of 5). '
        'I stopped moving people so we can look.')
    assert oneshot_cutover.cutover_halted(temp_db) is False
    def pass_grade(user):
        return {
            'verdict': 'pass',
            'email': user['email'],
            'user_id': user['id'],
            'winner': 'tie',
            'reasons': ['Safe to move. Same kid items on both briefings.'],
            'missed': [],
            'grader_version': oneshot_cutover.GRADER_VERSION,
        }
    summary = oneshot_cutover.process_cutover_waves(
        db=temp_db, today=oneshot_cutover.date(2026, 8, 21),
        notify=False, spawn_scan=False, grade_fn=pass_grade)
    assert summary.get('skipped') != 'halted'
    assert summary.get('promoted') >= 1


def test_daily_email_is_plain_language():
    summary = {
        'n': 2, 'promoted': 1, 'passed': 1, 'held': 1, 'failed': 0,
        'oneshot_better': 1, 'tied': 0, 'pipeline_better': 1,
        'pipeline_significantly_better': 0, 'quota': 2, 'remaining': 40,
        'days_left': 14, 'halted': False,
        'results': [
            {
                'email': 'ann@example.com', 'name': 'Ann',
                'promoted': True, 'verdict': 'pass', 'winner': '2.0_better',
                'reasons': ['Safe to move. 2.0 kept every kid item and dropped junk.'],
                'missed': [],
            },
            {
                'email': 'bea@example.com', 'name': 'Bea',
                'promoted': False, 'verdict': 'hold', 'winner': '1.0_better',
                'reasons': ['A kid name looked wrong.'],
                'missed': [],
            },
        ],
    }
    subject, body = oneshot_cutover.compose_daily_report(
        summary, today=oneshot_cutover.date(2026, 8, 19))
    assert 'Ann' in body and 'ann@example.com' in body
    assert 'Bea' in body
    assert 'moved' in subject.lower()
    assert 'Is 2.0 actually better' in body
    assert 'one look at the inbox' in body
    assert 'September 2' in body
    assert 'I did not stop' in body


def test_new_user_dual_picks_2_0_unless_1_0_is_clearly_better(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    uid = temp_db.create_user('brand@example.com', 'g-brand', 'Brand')
    user = temp_db.get_user(uid)
    children = [{'name': 'Lucie'}, {'name': 'Jack'}]
    v2 = {
        'events': [
            {'title': 'Picture day', 'date': '2026-08-21', 'child': 'Jack'},
        ],
        'action_items': [],
    }
    v1 = {
        'events': [
            {'title': 'Picture day', 'date': '2026-08-21', 'child': 'Jack'},
        ],
        'action_items': [],
    }
    decision = oneshot_cutover.run_new_user_dual_trial(
        temp_db, user, emails=[], children=children,
        oneshot_result=v2, pipeline_parsed=v1,
        persist_grade=True, notify=False, spawn_scan=False,
        as_of=AS_OF)
    assert decision['use_oneshot'] is True
    assert temp_db.get_user(uid)['oneshot_live_at']

    uid2 = temp_db.create_user('keep1@example.com', 'g-k1', 'Keep')
    user2 = temp_db.get_user(uid2)
    miss_v1 = {
        'events': [
            {'title': "Lucie's gymnastics start", 'date': '2026-09-02',
             'child': 'Lucie'},
        ],
        'action_items': [],
    }
    miss_v2 = {'events': [], 'action_items': []}
    decision2 = oneshot_cutover.run_new_user_dual_trial(
        temp_db, user2, emails=[], children=children,
        oneshot_result=miss_v2, pipeline_parsed=miss_v1,
        persist_grade=True, notify=False, spawn_scan=False,
        as_of=AS_OF)
    assert decision2['use_oneshot'] is False
    assert not temp_db.get_user(uid2).get('oneshot_live_at')
    assert oneshot_cutover.decide_new_user_engine(
        {'winner': '1.0_better'}) is True
    note_subj, note_body = oneshot_cutover.compose_new_user_note(
        decision, user)
    assert 'Brand' in note_subj
    assert 'new briefing' in note_body.lower() or '2.0' in note_body


def test_unavailable_store_is_not_a_pass():
    pipeline = {
        'events': [], 'action_items': [],
        '_unavailable': 'events: db locked',
    }
    oneshot = {
        'events': [
            {'title': 'Picture day', 'date': '2026-08-21', 'child': 'Jack'},
        ],
        'action_items': [],
    }
    grade = _score(pipeline, oneshot)
    assert grade['verdict'] == 'hold'
    assert grade['winner'] == 'inconclusive'
    assert grade['oneshot_better'] is False


def test_pipeline_crash_is_not_a_2_0_win():
    grade = _score(
        {'events': [], 'action_items': [], 'error': 'ClaudeParser boom'},
        {'events': [{'title': 'Picture day', 'child': 'Jack'}],
         'action_items': []})
    assert grade['winner'] == 'inconclusive'
    assert grade['verdict'] == 'hold'
    # New families still start on 2.0 if the old parse never finished.
    assert oneshot_cutover.decide_new_user_engine(grade) is True


def test_recent_hold_does_not_eat_tomorrows_slot(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    a = temp_db.create_user('stuck@example.com', 'g-s', 'Stuck')
    b = temp_db.create_user('next@example.com', 'g-n', 'Next')
    _mark_sent(temp_db, a)
    _mark_sent(temp_db, b)
    temp_db.record_oneshot_grade(a, 'stuck@example.com', 'hold', {
        'verdict': 'hold', 'winner': '1.0_better', 'missed': [],
        'grader_version': oneshot_cutover.GRADER_VERSION,
    })
    with temp_db._connection() as conn:
        conn.execute(
            "UPDATE users SET oneshot_graded_at = '2026-08-19 12:00:00' "
            "WHERE id = ?",
            (a,),
        )
        conn.commit()
    today = oneshot_cutover.date(2026, 8, 19)
    emails = [p['email'] for p in oneshot_cutover.plan_wave(
        temp_db, limit=10, today=today)]
    assert 'stuck@example.com' not in emails
    assert 'next@example.com' in emails
    later = oneshot_cutover.date(2026, 8, 21)
    emails2 = [p['email'] for p in oneshot_cutover.plan_wave(
        temp_db, limit=10, today=later)]
    assert 'stuck@example.com' in emails2


def test_paused_family_is_not_in_todays_wave(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    paused = temp_db.create_user('away@example.com', 'g-away', 'Away')
    nxt = temp_db.create_user('next@example.com', 'g-next', 'Next')
    _mark_sent(temp_db, paused)
    _mark_sent(temp_db, nxt)
    temp_db.set_pause_until(paused, '2026-08-25')
    emails = [p['email'] for p in oneshot_cutover.plan_wave(
        temp_db, limit=10, today=oneshot_cutover.date(2026, 8, 19))]
    assert 'away@example.com' not in emails
    assert 'next@example.com' in emails


def test_admin_wave_limit_is_capped():
    assert oneshot_cutover.clamp_admin_wave_limit('999') == oneshot_cutover.MAX_DAILY_QUOTA
    assert oneshot_cutover.clamp_admin_wave_limit('0') == 1
    assert oneshot_cutover.clamp_admin_wave_limit('nope') == oneshot_cutover.wave_size()
    assert oneshot_cutover.clamp_admin_wave_limit(None) == oneshot_cutover.wave_size()


def test_wave_pace_is_faster_for_everyone_on_2_0(monkeypatch):
    monkeypatch.delenv('ONESHOT_CUTOVER_WAVE_SIZE', raising=False)
    assert oneshot_cutover.DEFAULT_WAVE_SIZE == 16
    assert oneshot_cutover.MAX_DAILY_QUOTA == 24
    assert oneshot_cutover.DEFAULT_WAVE_SIZE <= oneshot_cutover.MAX_DAILY_QUOTA
    assert oneshot_cutover.wave_size() == 16


def test_wave_crash_still_emails(temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    uid = temp_db.create_user('ann@example.com', 'g-ann', 'Ann')
    _mark_sent(temp_db, uid)

    def boom(*_a, **_k):
        raise RuntimeError('grader exploded')

    captured = {}

    def capture(summary, **_kw):
        captured['summary'] = summary

    monkeypatch.setattr(oneshot_cutover, 'execute_wave', boom)
    monkeypatch.setattr(oneshot_cutover, '_notify_wave', capture)
    out = oneshot_cutover.process_cutover_waves(
        db=temp_db, today=oneshot_cutover.date(2026, 8, 19), notify=True)
    assert out['skipped'] == 'crashed'
    assert captured['summary']['skipped'] == 'crashed'
    subject, body = oneshot_cutover.compose_daily_report(
        out, today=oneshot_cutover.date(2026, 8, 19))
    assert 'crashed' in subject.lower()
    assert 'grader exploded' in body


def test_daily_email_calls_out_inconclusive():
    summary = {
        'n': 1, 'promoted': 0, 'passed': 0, 'held': 1, 'failed': 0,
        'oneshot_better': 0, 'tied': 0, 'pipeline_better': 0,
        'pipeline_significantly_better': 0, 'inconclusive': 1,
        'quota': 1, 'remaining': 40, 'days_left': 14, 'halted': False,
        'results': [{
            'email': 'ann@example.com', 'name': 'Ann', 'promoted': False,
            'verdict': 'hold', 'winner': 'inconclusive',
            'reasons': ['I could not finish the old briefing to compare.'],
            'missed': [],
        }],
    }
    _subject, body = oneshot_cutover.compose_daily_report(
        summary, today=oneshot_cutover.date(2026, 8, 19))
    assert 'could not compare' in body.lower()
    assert '2.0 won 0' in body


def test_recovery_wave_retries_miss_fails_not_the_next_new_family(
        temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    failed = temp_db.create_user('joshgold@gmail.com', 'g-j', 'Josh Gold')
    waiting = temp_db.create_user('next@example.com', 'g-n', 'Next')
    _mark_sent(temp_db, failed)
    _mark_sent(temp_db, waiting)
    temp_db.record_oneshot_grade(failed, 'joshgold@gmail.com', 'fail', {
        'verdict': 'fail',
        'winner': '1.0_significantly_better',
        'missed': [{
            'kind': 'action',
            'title': 'Reply to Erica with preferred start time',
            'child': 'Benji',
            'date': '2026-08-21',
        }],
        'grader_version': oneshot_cutover.GRADER_VERSION,
    })
    today = oneshot_cutover.date(2026, 8, 21)
    daily = [p['email'] for p in oneshot_cutover.plan_wave(
        temp_db, limit=10, today=today)]
    recovery = [p['email'] for p in oneshot_cutover.plan_recovery_wave(
        temp_db, limit=10, today=today)]
    assert 'joshgold@gmail.com' not in daily
    assert 'next@example.com' in daily
    assert 'joshgold@gmail.com' in recovery
    assert 'next@example.com' not in recovery


def test_process_cutover_retries_miss_fails_and_moves_them(
        temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    failed = temp_db.create_user('allison@example.com', 'g-a', 'Allison')
    waiting = temp_db.create_user('next@example.com', 'g-n', 'Next')
    _mark_sent(temp_db, failed)
    _mark_sent(temp_db, waiting)
    temp_db.record_oneshot_grade(failed, 'allison@example.com', 'fail', {
        'verdict': 'fail',
        'winner': '1.0_significantly_better',
        'missed': [{
            'kind': 'event',
            'title': "Daniel's therapy sessions with Karinna",
            'child': 'Daniel',
            'date': '2026-09-03',
        }],
        'grader_version': oneshot_cutover.GRADER_VERSION,
    })

    def pass_grade(user):
        return {
            'verdict': 'pass',
            'email': user['email'],
            'user_id': user['id'],
            'winner': '2.0_better',
            'reasons': ['Safe to move. 2.0 kept every kid item and dropped junk.'],
            'missed': [],
            'error': None,
        }

    summary = oneshot_cutover.process_cutover_waves(
        db=temp_db, today=oneshot_cutover.date(2026, 8, 21),
        notify=False, spawn_scan=False, grade_fn=pass_grade)
    assert summary.get('promoted') >= 2
    emails = [r['email'] for r in summary.get('results') or []]
    assert 'allison@example.com' in emails
    assert 'next@example.com' in emails
    assert temp_db.get_user(failed).get('oneshot_live_at')
    assert temp_db.get_user(waiting).get('oneshot_live_at')


def test_recovery_skips_engine_crash_without_missed_items(
        temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    uid = temp_db.create_user('crash@example.com', 'g-c', 'Crash')
    _mark_sent(temp_db, uid)
    temp_db.record_oneshot_grade(uid, 'crash@example.com', 'fail', {
        'verdict': 'fail',
        'winner': '1.0_significantly_better',
        'missed': [],
        'error': 'TypeError: temperature',
        'reasons': ['2.0 did not finish: TypeError'],
        'grader_version': oneshot_cutover.GRADER_VERSION,
    })
    recovery = oneshot_cutover.plan_recovery_wave(
        temp_db, today=oneshot_cutover.date(2026, 8, 21))
    assert recovery == []


def test_checker_hides_are_a_tie_not_a_2_0_win():
    flags = [
        {'cls': 'marketing', 'action': 'hide', 'title': 'Ad 1'},
        {'cls': 'newsletter_prose', 'action': 'hide', 'title': 'Recap'},
    ]
    grade = _score(
        {'events': [
            {'title': 'Picture day', 'date': '2026-08-21', 'child': 'Jack'},
        ], 'action_items': []},
        {'events': [
            {'title': 'Picture day', 'date': '2026-08-21', 'child': 'Jack'},
        ], 'action_items': []},
        flags=flags)
    assert grade['verdict'] == 'pass'
    assert grade['winner'] == 'tie'
    assert grade['hide_n'] == 2
    assert 'hid 2 junk' in ' '.join(grade['reasons'])
    assert grade['oneshot_better'] is False


def test_extras_still_win_even_with_hides():
    flags = [{'cls': 'marketing', 'action': 'hide', 'title': 'Ad 1'}]
    grade = _score(
        {'events': [
            {'title': 'Picture day', 'date': '2026-08-21', 'child': 'Jack'},
        ], 'action_items': []},
        {'events': [
            {'title': 'Picture day', 'date': '2026-08-21', 'child': 'Jack'},
            {'title': "Lucie's gymnastics start", 'date': '2026-09-02',
             'child': 'Lucie'},
        ], 'action_items': []},
        flags=flags)
    assert grade['verdict'] == 'pass'
    assert grade['winner'] == '2.0_better'


def test_weekday_mismatch_findings_do_not_inflate_hide_n():
    flags = [{
        'cls': 'weekday_mismatch', 'action': 'undate', 'severity': 'fixable',
        'title': 'Soccer',
    }]
    grade = _score(
        {'events': [], 'action_items': []},
        {'events': [], 'action_items': []},
        flags=flags)
    assert grade['verdict'] == 'pass'
    assert grade['winner'] == 'tie'
    assert grade['hide_n'] == 0
    assert grade['check_classes'].get('weekday_mismatch') == 1


def test_covered_twin_is_not_a_miss():
    """Julie's camp-end loop: 1.0 stored (start) and (end); 2.0 wrote
    one camp row. Greedy compare leftover the (end) twin as a miss;
    repair refused because 2.0 already covered it."""
    pipeline = {
        'events': [
            {'title': "Explorer Camp: Astronaut's Space Mission (start)",
             'date': '2026-08-18', 'child': 'Julie'},
            {'title': "Explorer Camp: Astronaut's Space Mission (end)",
             'date': '2026-08-22', 'child': 'Julie'},
        ],
        'action_items': [],
    }
    oneshot = {
        'events': [
            {'title': "Explorer Camp: Astronaut's Space Mission",
             'date': '2026-08-22', 'child': 'Julie'},
        ],
        'action_items': [],
    }
    children = [{'name': 'Julie'}]
    grade = _score(pipeline, oneshot, children=children)
    assert grade['verdict'] == 'pass'
    assert grade['missed'] == []


def test_distinct_second_item_is_still_a_miss():
    pipeline = {
        'events': [
            {'title': 'Soccer practice Tuesday',
             'date': '2026-08-18', 'child': 'Jack'},
            {'title': 'Soccer game Saturday',
             'date': '2026-08-22', 'child': 'Jack'},
        ],
        'action_items': [],
    }
    oneshot = {
        'events': [
            {'title': 'Soccer practice Tuesday',
             'date': '2026-08-18', 'child': 'Jack'},
        ],
        'action_items': [],
    }
    grade = _score(pipeline, oneshot)
    assert grade['verdict'] == 'fail'
    assert any('game' in (m.get('title') or '').lower()
               for m in grade['missed'])


def test_sticky_miss_skips_recovery_and_lands_on_the_letter(
        temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    uid = temp_db.create_user('julie@example.com', 'g-j', 'Julie')
    _mark_sent(temp_db, uid)
    miss = [{
        'kind': 'event',
        'title': "Explorer Camp: Astronaut's Space Mission (end)",
        'child': 'Julie',
        'date': '2026-08-22',
    }]
    payload = {
        'verdict': 'fail',
        'winner': '1.0_significantly_better',
        'missed': miss,
        'grader_version': oneshot_cutover.GRADER_VERSION,
    }
    temp_db.record_oneshot_grade(uid, 'julie@example.com', 'fail', payload)
    temp_db.record_oneshot_grade(uid, 'julie@example.com', 'fail', payload)
    sticky = []
    recovery = oneshot_cutover.plan_recovery_wave(
        temp_db, today=oneshot_cutover.date(2026, 8, 22), sticky_out=sticky)
    assert recovery == []
    assert len(sticky) == 1
    assert sticky[0]['email'] == 'julie@example.com'
    subject, body = oneshot_cutover.compose_daily_report(
        {'n': 0, 'promoted': 0, 'passed': 0, 'held': 0, 'failed': 0,
         'oneshot_better': 0, 'tied': 0, 'pipeline_better': 0,
         'pipeline_significantly_better': 0, 'quota': 0, 'remaining': 1,
         'days_left': 11, 'halted': False, 'results': [],
         'sticky_misses': sticky},
        today=oneshot_cutover.date(2026, 8, 22))
    assert 'needs your call' in body
    assert 'Julie' in body
    assert 'Explorer Camp' in body


def test_execute_wave_skips_already_live_and_dedupes_planned(
        temp_db, monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    a = temp_db.create_user('grace@example.com', 'g-g', 'Grace')
    _mark_sent(temp_db, a)
    temp_db.set_oneshot_live(a)
    planned = [
        {'email': 'grace@example.com', 'name': 'Grace', 'user_id': a},
        {'email': 'grace@example.com', 'name': 'Grace', 'user_id': a},
    ]
    graded = []

    def grade_fn(user):
        graded.append(user.get('email'))
        return {
            'verdict': 'pass', 'email': user['email'], 'user_id': user['id'],
            'winner': 'tie', 'reasons': ['Safe to move.'], 'missed': [],
        }

    summary = oneshot_cutover.execute_wave(
        temp_db, planned=planned, promote_passes=True,
        grade_fn=grade_fn, notify=False, spawn_scan=False)
    assert graded == []
    assert summary['n'] == 0
    assert summary['promoted'] == 0


def test_daily_email_says_hides_are_not_a_win():
    summary = {
        'n': 1, 'promoted': 1, 'passed': 1, 'held': 0, 'failed': 0,
        'oneshot_better': 0, 'tied': 1, 'pipeline_better': 0,
        'pipeline_significantly_better': 0, 'quota': 1, 'remaining': 30,
        'days_left': 11, 'halted': False,
        'results': [{
            'email': 'ann@example.com', 'name': 'Ann',
            'promoted': True, 'verdict': 'pass', 'winner': 'tie',
            'reasons': [
                'Safe to move. 2.0 kept every kid item; its own checker '
                'hid 2 junk rows it wrote before send.'],
            'missed': [],
        }],
    }
    _subject, body = oneshot_cutover.compose_daily_report(
        summary, today=oneshot_cutover.date(2026, 8, 22))
    assert 'Hides 2.0 itself wrote are not a win' in body
    assert 'tied 1' in body

