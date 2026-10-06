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


def test_the_name_shape_alone_proves_nothing():
    # The shape is recognised, but a comparator only counts it when the
    # ROWS vouch for it (leading_ok), because EC is also East Coast Academy.
    assert rh._leading_initials_org(ECFS, EC)
    assert rh.org_prefixes_conflict(ECFS, EC, ORGS)
    assert not rh.org_prefixes_conflict(ECFS, EC, ORGS, leading_ok=True)


def test_ec_and_the_full_school_name_are_one_row():
    # the family is registered at the school and the short row names no
    # other organisation
    assert _dup(_ev(ECFS), _ev(EC))
    assert _dup(_ev(EC), _ev(ECFS))
    kept, _acts, folded = letter_standard.one_fact_one_row(
        [_ev(ECFS), _ev(EC)], [], KIDS, ORGS)
    assert len(kept) == 1 and len(folded) == 1


def test_a_family_who_never_registered_the_school_gets_no_proof_from_initials():
    assert not _dup(_ev(ECFS), _ev(EC), orgs=())
    assert not _dup(_ev(ECFS), _ev(EC), orgs=['Riverdale Country School'])


EAST_COAST_DETAIL = 'East Coast Academy invites parents to a meeting.'


def test_east_coast_academy_is_not_ethical_culture():
    # Astra's repro (PR 612): same initials, different school. Different
    # source ids, no sender domains; the short row's detail names the other
    # school, so nothing vouches for the pair.
    a = _ev('Ethical Culture Fieldston School: Parent Meeting',
            description='Ethical Culture Fieldston School Parent Association.',
            gmail_id='g1')
    b = _ev('EC: Parent Meeting', description=EAST_COAST_DETAIL, gmail_id='g2')
    assert not _dup(a, b)
    assert not _dup(b, a)
    kept, _acts, folded = letter_standard.one_fact_one_row([a, b], [], KIDS, ORGS)
    assert len(kept) == 2 and not folded


def test_the_other_schools_name_in_the_title_or_place_also_blocks():
    a = _ev('Ethical Culture Fieldston School: Parent Meeting')
    assert not _dup(a, _ev('EC: Parent Meeting', location='East Coast Academy'))
    assert not _dup(a, _ev('EC: Parent Meeting at East Coast Academy'))


def test_the_registered_schools_own_name_in_the_detail_does_not_block():
    a = _ev('Ethical Culture Fieldston School: Parent Meeting')
    b = _ev('EC: Parent Meeting',
            description='All Ethical Culture Fieldston School families. '
                        'Open School Night follows.')
    assert _dup(a, b)


def test_the_same_source_email_vouches_for_the_initials():
    a = _ev('Ethical Culture Fieldston School: Parent Meeting', gmail_id='g1')
    b = _ev('EC: Parent Meeting', description=EAST_COAST_DETAIL, gmail_id='g1')
    assert _dup(a, b, orgs=())


def test_an_absent_domain_is_not_the_same_domain():
    a = _ev('Ethical Culture Fieldston School: Parent Meeting',
            source_sender='office@ecfs.org')
    b = _ev('EC: Parent Meeting', description=EAST_COAST_DETAIL)
    assert not _dup(a, b, orgs=())
    # both present and the same: the same sender
    b2 = _ev('EC: Parent Meeting', description=EAST_COAST_DETAIL,
             source_sender='news@ecfs.org')
    assert _dup(a, b2, orgs=())


def test_the_founders_real_case_still_folds():
    # "EC: Pre-K Open School Night" from the school's own mail, a family
    # registered at Ethical Culture Fieldston School.
    a = _ev(ECFS, gmail_id='g1', source_sender='office@ecfs.org')
    b = _ev(EC, gmail_id='g2', description='Pre-K families are invited.')
    assert _dup(a, b)
    kept, _acts, folded = letter_standard.one_fact_one_row([a, b], [], KIDS, ORGS)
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
class _Db:
    """The family is registered at the school."""

    def get_user_children(self, _uid):
        return [{'name': 'Lucie', 'school': 'Ethical Culture Fieldston School'}]

    def __getattr__(self, _name):
        return lambda *a, **k: None


def _sender(email):
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=_Db(), user_id='u1')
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
