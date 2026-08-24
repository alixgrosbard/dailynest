"""Leftover 1.0 titles must drop; real kid homework must stay.

The 2.0 cutover, Coming Up seed, and conserve net share
`_is_leftover_catalog_title`. Too loose deletes a named-kid form.
Too narrow parks a family on Paperless / cancel-fee / spots-fill junk.

Conserve tests cover the writer. This file pins the matcher itself
and the one Coming Up rule the conserve suite does not: a named-kid
rec-soccer date still seeds; a spots-fill dump does not.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


LOLA = [{'name': 'Lola Phillips'}, {'name': 'Liliana Phillips'}]
LOLA_SOCCER = (
    'Register Lola Phillips for LNYSA Fall 2026 Recreational '
    'Soccer before late fees start (Aug 19)')
UFA_DUMP = (
    'Register for UFA Fall Recreational Soccer at '
    'unitedfa.org/rec-forsyth before spots fill')


def test_real_homework_is_never_leftover():
    for title in (
        "Submit Lucie's field-trip form",
        'Sports physical due Friday',
        'Update emergency contacts with Riverside Elementary',
        'Reply to Erica with preferred start time for Friday 8/21 session',
        'Submit back-to-school photos to the Walnut Acres yearbook',
    ):
        assert oneshot_digest._is_leftover_catalog_title(title) is False, title
        assert oneshot_digest._conserve_is_catalog_noise(title) is False, title


def test_known_junk_is_leftover_even_when_it_names_a_kid():
    kids = [{'name': 'Caroline'}]
    for title in (
        'View and reply to the message (and party invitation) '
        'sent by Caroline & Nino on Paperless Post',
        'Open Paperless Post message from Caroline & Nino',
        'Cancel or reschedule appointment at least 24 business hours in '
        'advance if needed — failure to do so results in a $50 fee',
        "Set up Caroline's ENT Patient Portal login",
        'Vote daily for Camp Bow Wow Alpharetta in 2026 Best of Georgia',
    ):
        assert oneshot_digest._is_leftover_catalog_title(
            title, children=kids) is True, title


def test_soft_leftover_keeps_named_kid_rec_soccer():
    assert oneshot_digest._is_leftover_catalog_title(
        LOLA_SOCCER, children=LOLA) is False
    assert oneshot_digest._is_leftover_catalog_title(
        UFA_DUMP, children=LOLA) is True
    # No roster → spots-fill / rec soccer still dumps.
    assert oneshot_digest._is_leftover_catalog_title(UFA_DUMP) is True


def test_photos_and_optional_asks_are_noise_not_homework():
    for title in (
        "View Millie's 14 new camp photos",
        'Optional: donate to the auction',
        'If interested, consider the fall fundraiser',
    ):
        assert oneshot_digest._conserve_is_catalog_noise(title) is True, title


def test_yearbook_submit_is_not_a_camp_album():
    title = 'Submit back-to-school photos to the Walnut Acres yearbook'
    assert oneshot_digest._conserve_is_catalog_noise(title) is False


def test_patient_portal_without_login_words_is_kept():
    title = "Caroline's patient portal is down Friday"
    assert oneshot_digest._is_leftover_catalog_title(title) is False


def test_empty_title_is_leftover():
    assert oneshot_digest._is_leftover_catalog_title('') is True
    assert oneshot_digest._is_leftover_catalog_title(None) is True


def test_seed_coming_up_keeps_named_rec_soccer_drops_spots_fill():
    out = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': [], 'action_items': []},
        open_events=[
            {'title': LOLA_SOCCER, 'start_time': '2026-09-04',
             'child_name': 'Lola'},
            {'title': UFA_DUMP, 'start_time': '2026-09-04',
             'child_name': 'Unknown'},
            {'title': 'View and reply to the message on Paperless Post',
             'start_time': '2026-09-04', 'child_name': 'Lola'},
        ],
        children=LOLA,
        as_of='2026-08-21',
    )
    titles = [e['title'] for e in out['coming_up']]
    assert LOLA_SOCCER in titles
    assert UFA_DUMP not in titles
    assert not any('paperless' in t.lower() for t in titles)
