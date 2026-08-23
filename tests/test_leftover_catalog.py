"""Leftover 1.0 catalog titles must drop; real kid homework must stay.

The 2.0 cutover grader, Coming Up seed, and conserve net all share
`_is_leftover_catalog_title` / `_conserve_is_catalog_noise`. A regex
that matches too loosely deletes a real form. A regex that matches too
narrowly parks a family on leftover Paperless / cancel-fee junk.
Grader fixtures cover two Caroline titles; this file pins the matcher
and the two store writers that call it.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


KEEP = (
    "Submit Lucie's field-trip form",
    'Sports physical due Friday',
    'Enroll Lyla for Summer 2027 at Camp Walden (half session)',
    'Reply to Erica with preferred start time for Friday 8/21 session',
    'Sign camp gratuity form',
    'Submit payment for the class trip',
    "Daniel's therapy sessions with Karinna",
)

DROP = (
    'View and reply to the message (and party invitation) '
    'sent by Caroline & Nino on Paperless Post',
    'Open Paperless Post message from Caroline & Nino',
    'Cancel or reschedule appointment at least 24 business hours in '
    'advance if needed — failure to do so results in a $50 fee',
    'Try a free camp tour this weekend',
    'Camp is filling up fast for the July session',
    "Set up Caroline's ENT Patient Portal login",
    'Download the Healow app to see results',
    '',
)

NOISE = (
    "View Millie's 14 new camp photos",
    'Optional: donate to the auction',
    'If interested, consider the fall fundraiser',
)


def test_real_homework_is_never_leftover():
    for title in KEEP:
        assert oneshot_digest._is_leftover_catalog_title(title) is False, title
        assert oneshot_digest._conserve_is_catalog_noise(title) is False, title


def test_known_junk_is_leftover():
    for title in DROP:
        assert oneshot_digest._is_leftover_catalog_title(title) is True, title


def test_photos_and_optional_asks_are_catalog_noise_not_homework():
    for title in NOISE:
        assert oneshot_digest._conserve_is_catalog_noise(title) is True, title


def test_patient_portal_without_login_words_is_kept():
    # The portal line is leftover only with set-up / login / appointment
    # wording. A real "portal is down Friday" note is homework.
    title = "Caroline's patient portal is down Friday"
    assert oneshot_digest._is_leftover_catalog_title(title) is False


def test_seed_coming_up_drops_leftover_even_when_it_names_a_kid():
    leftover = (
        'View and reply to the message (and party invitation) '
        'sent by Caroline & Nino on Paperless Post'
    )
    out = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': [], 'action_items': []},
        open_events=[{
            'title': leftover,
            'start_time': '2026-09-04',
            'child_name': 'Caroline',
        }],
        children=[{'name': 'Caroline'}],
        as_of='2026-08-21',
    )
    assert leftover not in [e['title'] for e in out['coming_up']]


def test_seed_coming_up_keeps_a_real_named_kid_date():
    title = "Lucie's gymnastics start"
    out = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': [], 'action_items': []},
        open_events=[{
            'title': title,
            'start_time': '2026-09-02',
            'child_name': 'Lucie',
        }],
        children=[{'name': 'Lucie'}, {'name': 'Jack'}],
        as_of='2026-08-21',
    )
    assert title in [e['title'] for e in out['coming_up']]


def test_conserve_skips_leftover_and_keeps_real_homework():
    leftover = 'Open Paperless Post message from Caroline & Nino'
    real = "Submit Lucie's field-trip form"
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': leftover, 'deadline': '2026-08-28',
             'child_name': 'Caroline'},
            {'task': real, 'deadline': '2026-08-28',
             'child_name': 'Lucie'},
        ],
        open_events=[],
        as_of='2026-08-21',
        children=[{'name': 'Caroline'}, {'name': 'Lucie'}],
    )
    tasks = [a['task'] for a in out['action_items']]
    assert leftover not in tasks
    assert real in tasks
