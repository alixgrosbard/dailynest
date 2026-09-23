"""Saved-item coverage and copy-back checks for Digest 2.0."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
import oneshot_store_repair

AS_OF = '2026-08-14'
CHILDREN = [{'name': 'Lucie'}, {'name': 'Jack'}]

def _clear_cutover_flags(monkeypatch):
    for name in (
            'ONESHOT_DIGEST_ENABLED', 'ONESHOT_FLEET_ENABLED',
            'ONESHOT_NEW_SIGNUPS_ENABLED', 'ONESHOT_CUTOVER_WAVES_ENABLED',
            'ONESHOT_DIGEST_ACCOUNTS', 'ONESHOT_CUTOVER_WAVE_SIZE',
            'CUTOVER_REPAIR_VISIBLE_COVERAGE', 'GRADER_HIDDEN_NOT_COVERED'):
        monkeypatch.delenv(name, raising=False)


def _score(pipeline, oneshot, children=None, flags=None, as_of=None):
    return oneshot_store_repair.score_cutover(
        pipeline, oneshot, children=children or CHILDREN,
        flags=flags, as_of=as_of or AS_OF)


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
    repaired, added = oneshot_store_repair.repair_cutover_misses(
        oneshot, pipeline, missed)
    assert added
    grade = _score(pipeline, repaired, children=[{'name': 'Benji'}])
    assert grade['verdict'] == 'pass'
    assert grade['missed'] == []


def test_copy_back_does_not_invent_catalog_noise():
    out = oneshot_store_repair.copy_back_store_misses(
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
    repaired, added = oneshot_store_repair.repair_cutover_misses(
        oneshot, pipeline, [{
            'kind': 'event',
            'title': 'Made-up soccer game',
            'child': 'Lucie',
            'date': '2026-09-02',
        }])
    assert added == []
    assert repaired.get('coming_up') in (None, [])


def test_copy_back_puts_saved_action_on_empty_letter():
    """Josh 2026-08-21: the send path, not just the overnight check."""
    empty = {'events': [], 'action_items': []}
    out = oneshot_store_repair.copy_back_store_misses(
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
    out = oneshot_store_repair.copy_back_store_misses(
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
    repaired, added = oneshot_store_repair.repair_cutover_misses(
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
    out = oneshot_store_repair.copy_back_store_misses(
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
    out = oneshot_store_repair.copy_back_store_misses(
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


def test_action_deadline_ignores_related_event_weekday_in_description():
    proof = oneshot_digest._SOURCE_QUOTE_PROOF
    proof_source = ('mail-1', 'School notice', 'School <school@example.com>',
                    'mailbox-1')
    parsed = {
        'events': [{
            'title': 'School homecoming',
            'date': '2026-09-26 11:30',
            'source_email_id': 'mail-1',
            'source_subject': 'School notice',
            'source_sender': 'School <school@example.com>',
            'source_mailbox_user_id': 'mailbox-1',
            '_source_binding_ref': 'source-1',
            '_source_quote_proof': proof,
            '_source_quote_proof_source': proof_source,
        }],
        'action_items': [{
            'task': 'RSVP for school homecoming',
            'deadline': '2026-09-22',  # Tuesday, the RSVP cutoff.
            'description': 'RSVP deadline for Saturday homecoming.',
            'related_event_title': 'School homecoming',
            'related_event_date': '2026-09-26',
            'source_email_id': 'mail-1',
            'source_subject': 'School notice',
            'source_sender': 'School <school@example.com>',
            'source_mailbox_user_id': 'mailbox-1',
            '_source_binding_ref': 'source-1',
            '_source_quote_proof': proof,
            '_source_quote_proof_source': proof_source,
            'source_evidence': {
                'date': 'Tuesday 9/22',
                'identity': 'RSVP by Tuesday 9/22',
            },
        }],
    }

    assert oneshot_digest.weekday_mismatch_findings(parsed) == []


def test_source_group_action_schema_preserves_related_event_fields():
    prompt = oneshot_digest.build_oneshot_prompt(
        {'id': 'u1', 'email': 'parent@example.com'}, [], [], '2026-09-15',
        one_brain_override=True,
        memory_snapshot={'manifest': {}, 'facts': []})

    grouped = prompt[prompt.index('"source_groups"'):]
    action_schema = grouped[grouped.index('"action_items"'):]
    assert '"related_event_title": "exact event title or' in action_schema
    assert '"related_event_date": "YYYY-MM-DD or null"' in action_schema


def test_action_deadline_still_rejects_true_weekday_contradiction():
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'Submit the form by Monday',
            'deadline': '2026-09-22',  # Tuesday.
            'description': 'Submit the form.',
        }],
    }

    findings = oneshot_digest.weekday_mismatch_findings(parsed)

    assert len(findings) == 1
    assert findings[0]['cls'] == 'weekday_mismatch'


def test_action_description_only_deadline_contradiction_is_still_rejected():
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'Submit the school form',
            'deadline': '2026-09-22',  # Tuesday.
            'description': 'Due Monday.',
        }],
    }

    assert len(oneshot_digest.weekday_mismatch_findings(parsed)) == 1


def test_unproven_evidence_cannot_hide_action_description_contradiction():
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'Submit the school form',
            'deadline': '2026-09-22',  # Tuesday.
            'description': 'Due Monday for the event.',
            'related_event_title': 'School event',
            'related_event_date': '2026-09-26',
            'source_evidence': {
                'date': 'Tuesday 9/22',
                'identity': 'RSVP by Tuesday 9/22',
            },
        }],
    }

    assert len(oneshot_digest.weekday_mismatch_findings(parsed)) == 1


def test_event_weekday_in_action_title_still_conflicts_with_deadline():
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'Submit Saturday event form',
            'deadline': '2026-09-22',  # Tuesday.
            'description': 'RSVP by the deadline.',
            'related_event_title': 'Saturday event',
            'related_event_date': '2026-09-26',
            '_source_quote_proof': oneshot_digest._SOURCE_QUOTE_PROOF,
            'source_evidence': {
                'date': 'Tuesday 9/22',
                'identity': 'Submit by Tuesday 9/22',
            },
        }],
    }

    assert len(oneshot_digest.weekday_mismatch_findings(parsed)) == 1


def test_proven_related_event_without_matching_bound_event_keeps_check():
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'RSVP for school homecoming',
            'deadline': '2026-09-22',
            'description': 'RSVP deadline for Saturday homecoming.',
            'related_event_title': 'School homecoming',
            'related_event_date': '2026-09-26',
            'source_email_id': 'mail-1',
            'source_subject': 'School notice',
            'source_sender': 'School <school@example.com>',
            'source_mailbox_user_id': 'mailbox-1',
            '_source_binding_ref': 'source-1',
            '_source_quote_proof': oneshot_digest._SOURCE_QUOTE_PROOF,
            '_source_quote_proof_source': (
                'mail-1', 'School notice', 'School <school@example.com>',
                'mailbox-1'),
            'source_evidence': {
                'date': 'Tuesday 9/22',
                'identity': 'RSVP by Tuesday 9/22',
            },
        }],
    }

    assert len(oneshot_digest.weekday_mismatch_findings(parsed)) == 1


def _bound_weekday_rows(mailbox='mailbox-1'):
    proof = oneshot_digest._SOURCE_QUOTE_PROOF
    proof_source = ('mail-1', 'School notice', 'School <school@example.com>',
                    mailbox)
    common = {
        'source_email_id': 'mail-1', 'source_subject': 'School notice',
        'source_sender': 'School <school@example.com>',
        'source_mailbox_user_id': mailbox, '_source_binding_ref': 'source-1',
        '_source_quote_proof': proof,
        '_source_quote_proof_source': proof_source,
    }
    event = {'title': 'School homecoming', 'date': '2026-09-26 11:30',
             **common}
    action = {
        'task': 'RSVP for school homecoming', 'deadline': '2026-09-22',
        'description': 'RSVP deadline for Saturday homecoming.',
        'related_event_title': 'School homecoming',
        'related_event_date': '2026-09-26',
        'source_evidence': {
            'date': 'Tuesday 9/22', 'identity': 'RSVP by Tuesday 9/22'},
        **common,
    }
    return event, action


def test_bound_event_from_different_mailbox_cannot_allow_exception():
    event, action = _bound_weekday_rows(mailbox='other-mailbox')
    action['source_mailbox_user_id'] = 'mailbox-1'
    action['_source_quote_proof_source'] = (
        'mail-1', 'School notice', 'School <school@example.com>',
        'mailbox-1')

    assert len(oneshot_digest.weekday_mismatch_findings({
        'events': [event], 'action_items': [action]}) ) == 1


def test_multiple_bound_related_events_cannot_allow_exception():
    event, action = _bound_weekday_rows()
    duplicate = dict(event)
    duplicate['_source_binding_ref'] = 'source-2'

    assert len(oneshot_digest.weekday_mismatch_findings({
        'events': [event, duplicate], 'action_items': [action]}) ) == 1


def test_ambiguous_deadline_evidence_keeps_related_event_check():
    proof = oneshot_digest._SOURCE_QUOTE_PROOF
    proof_source = ('mail-1', 'School notice', 'School <school@example.com>',
                    'mailbox-1')
    event = {
        'title': 'School homecoming', 'date': '2026-09-26',
        'source_email_id': 'mail-1', 'source_subject': 'School notice',
        'source_sender': 'School <school@example.com>',
        'source_mailbox_user_id': 'mailbox-1', '_source_binding_ref': 'source-1',
        '_source_quote_proof': proof, '_source_quote_proof_source': proof_source,
    }
    action = {
        'task': 'RSVP for school homecoming', 'deadline': '2026-09-22',
        'description': 'RSVP deadline for Saturday homecoming.',
        'related_event_title': 'School homecoming',
        'related_event_date': '2026-09-26',
        'source_email_id': 'mail-1', 'source_subject': 'School notice',
        'source_sender': 'School <school@example.com>',
        'source_mailbox_user_id': 'mailbox-1', '_source_binding_ref': 'source-1',
        '_source_quote_proof': proof, '_source_quote_proof_source': proof_source,
        'source_evidence': {
            'date': 'Tuesday or Wednesday 9/22',
            'identity': 'RSVP by Tuesday or Wednesday 9/22',
        },
    }

    assert len(oneshot_digest.weekday_mismatch_findings({
        'events': [event], 'action_items': [action]}) ) == 1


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
