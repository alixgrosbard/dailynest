"""A short all-caps organisation is the initials of the LEADING words of a
longer one ("EC" is Ethical Culture ...).

Founder's real Oct 5 letter, Oct 8: "Ethical Culture Fieldston School:
Pre-K Open School Night" and "EC: Pre-K Open School Night" printed as two
rows, in the ordinary and the clean letter. Cause: org_prefixes_conflict
only knew the FULL initials of every word, three letters at least ("ECFS"),
so "EC" matched nothing and the two organisations were called different.
"""
from datetime import datetime

import pytest

import letter_standard
import row_hygiene as rh
from digest_sender import DigestSender

ECFS = 'Ethical Culture Fieldston School: Pre-K Open School Night'
EC = 'EC: Pre-K Open School Night'
EASTCHESTER = 'Eastchester Middle: Pre-K Open School Night'
EARLY = 'Early Childhood: Pre-K Open School Night'
KIDS = ['Lucie']
ORGS = ['Ethical Culture Fieldston School']


def _ev(title, day='2026-10-08', time='', **kw):
    row = {'title': title, 'date': day, 'time': time, 'child': 'Lucie'}
    row.update(kw)
    return row


def _dup(a, b, orgs=ORGS):
    return rh.are_duplicates(a, b, 'event', KIDS, orgs)


def test_the_cause_was_the_prefix_comparison():
    assert not rh.org_prefixes_conflict(ECFS, EC)
    assert not rh.org_prefixes_conflict(EC, ECFS, ORGS)


def test_ec_and_the_full_school_name_are_one_row():
    assert _dup(_ev(ECFS), _ev(EC))
    assert _dup(_ev(EC), _ev(ECFS))
    assert _dup(_ev(ECFS), _ev(EC), orgs=())
    kept, _acts, folded = letter_standard.one_fact_one_row(
        [_ev(ECFS), _ev(EC)], [], KIDS, ORGS)
    assert len(kept) == 1 and len(folded) == 1


def test_the_same_clock_on_both_still_folds():
    assert _dup(_ev(ECFS, time='6:00 PM'), _ev(EC, time='6:00 PM'))


@pytest.mark.parametrize('a,b', [
    # Initials of "Eastchester Middle" are EM, not EC.
    (EC, EASTCHESTER),
    # Two long names never match each other on initials.
    (EARLY, ECFS),
    # A lowercase "ec" is a word, not initials.
    ('ec: Pre-K Open School Night', ECFS),
    # Initials that are not the LEADING words' initials.
    ('FS: Pre-K Open School Night', ECFS),
    ('CF: Pre-K Open School Night', ECFS),
])
def test_other_organisations_stay_two_rows(a, b):
    assert not _dup(_ev(a), _ev(b))


def test_ec_is_early_childhood_when_that_is_what_the_long_name_says():
    # Exactly the initials of its leading words: the same name, so the
    # words and the day decide (they agree here).
    assert _dup(_ev(EC), _ev(EARLY))


def test_different_days_stay_two():
    assert not _dup(_ev(ECFS, '2026-10-08'), _ev(EC, '2026-10-09'))


def test_different_clock_times_stay_two():
    assert not _dup(_ev(ECFS, time='6:00 PM'), _ev(EC, time='7:30 PM'))


def test_the_rest_of_the_title_must_still_say_the_same_thing():
    assert not _dup(_ev(ECFS),
                    _ev('EC: Kindergarten Parent Coffee'))
    assert not _dup(_ev(ECFS),
                    _ev('EC: Pre-K Picture Day'))


def test_a_status_word_on_one_side_keeps_two():
    assert not _dup(_ev(ECFS), _ev('EC: Pre-K Open School Night canceled'))


def test_two_different_named_kids_stay_two():
    assert not _dup(_ev(ECFS, child='Lucie'), _ev(EC, child='Jack'))


def test_initials_alone_need_the_senders_to_agree():
    a = _ev(ECFS, source_sender='office@ecfs.org')
    b = _ev(EC, source_sender='news@someotherschool.org')
    assert not _dup(a, b)
    c = _ev(EC, source_sender='news@ecfs.org')
    assert _dup(a, c)


def test_a_numbered_school_is_never_initials():
    # The new rule needs an all-letters short prefix: "PS 321" is not one.
    assert not rh._leading_initials_org('PS 321: Picture Day',
                                        'Public School Nine: Picture Day')
    assert rh.org_prefixes_conflict('PS 267: Picture Day',
                                    'PS 321: Picture Day')


# --------------------------------------------------- the letter, both shapes
def _sender(email):
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 10, 5, 7, 0)
    sender._evening_letter_active_cache = False
    sender._cached_user_email = email
    return sender


@pytest.mark.parametrize('email', ['alixgrosbard@gmail.com',
                                   'parent@example.com'])
def test_the_letter_prints_the_night_once_clean_and_ordinary(email):
    data = {'_one_brain_two_layer': True,
            'events': [_ev(ECFS, event_id='e1'), _ev(EC, event_id='e2')],
            'action_items': []}
    sections = _sender(email)._one_brain_chronological_sections(data)
    printed = [i['title'] for _h, rows in sections for _k, i in rows]
    assert len(printed) == 1, printed
    assert 'Pre-K Open School Night' in printed[0]
