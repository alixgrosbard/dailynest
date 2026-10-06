"""A short all-caps organisation is the initials of the LEADING words of a
longer one ("EC" is Ethical Culture ...).

Founder's real Oct 5 letter, Oct 8: "Ethical Culture Fieldston School:
Pre-K Open School Night" and "EC: Pre-K Open School Night" printed as two
rows, in the ordinary and the clean letter. Cause: org_prefixes_conflict
only knew the FULL initials of every word, three letters at least ("ECFS"),
so "EC" matched nothing and the two organisations were called different.

Initials are shared between schools ("EC" is also East Coast Academy), so
the rule (``row_hygiene.leading_initials_identity``) is: an explicit
conflict wins first, in any capitalisation and before any shortcut; then
positive identity is REQUIRED (same source, same sender domain, the short
row's own words naming the registered school, or the school's own sender
domain); "no conflict found" is never proof; unresolved means two rows.

Live letters carry ``source_sender`` on their rows, so the real founder
case has the school's domain; the pairs below that fold say which evidence
they carry.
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


def _school_pair(**short_kw):
    """The founder's pair with the evidence a live letter carries: both
    rows from the school's own mail (source_sender)."""
    return (_ev(ECFS, source_sender='office@ecfs.org'),
            _ev(EC, source_sender='news@ecfs.org', **short_kw))


def test_the_name_shape_alone_proves_nothing():
    # The shape is recognised, but a comparator only counts it when the
    # ROWS vouch for it (leading_ok), because EC is also East Coast Academy.
    assert rh._leading_initials_org(ECFS, EC)
    assert rh.org_prefixes_conflict(ECFS, EC, ORGS)
    assert not rh.org_prefixes_conflict(ECFS, EC, ORGS, leading_ok=True)


def test_ec_and_the_full_school_name_are_one_row():
    # same sender domain on both, and no other organisation named
    a, b = _school_pair()
    assert _dup(a, b)
    assert _dup(b, a)
    kept, _acts, folded = letter_standard.one_fact_one_row([a, b], [], KIDS, ORGS)
    assert len(kept) == 1 and len(folded) == 1


def test_a_family_who_never_registered_the_school_gets_no_proof_from_initials():
    a, b = _ev(ECFS), _ev(EC)
    assert not _dup(a, b, orgs=())
    assert not _dup(a, b, orgs=['Riverdale Country School'])


EAST_COAST_DETAIL = 'East Coast Academy invites parents to a meeting.'


def test_east_coast_academy_is_not_ethical_culture():
    # Astra's original repro (PR 612): same initials, different school.
    # Different source ids, no sender domains; the short row's detail names
    # the other school, so nothing vouches for the pair.
    a = _ev('Ethical Culture Fieldston School: Parent Meeting',
            description='Ethical Culture Fieldston School Parent Association.',
            gmail_id='g1')
    b = _ev('EC: Parent Meeting', description=EAST_COAST_DETAIL, gmail_id='g2')
    assert not _dup(a, b)
    assert not _dup(b, a)
    kept, _acts, folded = letter_standard.one_fact_one_row([a, b], [], KIDS, ORGS)
    assert len(kept) == 2 and not folded


def test_a_lowercase_other_school_is_still_a_conflict():
    # Astra's repro 1 (PR 612): the detail is typed in lowercase, so no
    # capitalised pattern sees it, and "no conflict found" used to be read
    # as proof for a registered school.
    a = _ev('Ethical Culture Fieldston School: Parent Meeting',
            description='Ethical Culture Fieldston School Parent Association.',
            gmail_id='g1', source_sender='office@ecfs.org')
    lower = 'east coast academy parent meeting'
    b = _ev('EC: Parent Meeting', description=lower, gmail_id='g2')
    assert not _dup(a, b)
    assert not _dup(b, a)
    # nor does the school's own sender domain, or one shared source, rescue it
    b_dom = _ev('EC: Parent Meeting', description=lower, gmail_id='g2',
                source_sender='news@ecfs.org')
    assert not _dup(a, b_dom)
    b_src = _ev('EC: Parent Meeting', description=lower, gmail_id='g1')
    assert not _dup(a, b_src)
    kept, _acts, folded = letter_standard.one_fact_one_row([a, b], [], KIDS, ORGS)
    assert len(kept) == 2 and not folded


def test_a_shared_source_does_not_beat_a_named_other_school():
    # Astra's repro 2 (PR 612): the capitalised East Coast Academy case,
    # both rows from ONE source email. The shortcut returned before any
    # conflict was looked for.
    a = _ev('Ethical Culture Fieldston School: Parent Meeting',
            description='Ethical Culture Fieldston School Parent Association.',
            gmail_id='g1')
    b = _ev('EC: Parent Meeting', description=EAST_COAST_DETAIL, gmail_id='g1')
    for orgs in (ORGS, ()):
        assert not _dup(a, b, orgs=orgs)
        assert not _dup(b, a, orgs=orgs)
    kept, _acts, folded = letter_standard.one_fact_one_row([a, b], [], KIDS, ORGS)
    assert len(kept) == 2 and not folded


def test_a_shared_sender_domain_does_not_beat_a_named_other_school():
    a = _ev('Ethical Culture Fieldston School: Parent Meeting',
            source_sender='office@ecfs.org')
    b = _ev('EC: Parent Meeting', description=EAST_COAST_DETAIL,
            source_sender='news@ecfs.org')
    assert not _dup(a, b)


def test_the_same_source_email_vouches_for_the_initials():
    # nothing in either row names another organisation
    a = _ev('Ethical Culture Fieldston School: Parent Meeting', gmail_id='g1')
    b = _ev('EC: Parent Meeting', description='All parents are invited.',
            gmail_id='g1')
    assert _dup(a, b, orgs=())
    assert _dup(a, b)


@pytest.mark.parametrize('where', ['description', 'location', 'source_subject',
                                   'title'])
def test_the_other_school_in_any_field_and_any_case_blocks(where):
    a = _ev('Ethical Culture Fieldston School: Parent Meeting',
            source_sender='office@ecfs.org')
    kw = {'source_sender': 'news@ecfs.org'}
    title = 'EC: Parent Meeting'
    if where == 'title':
        title = 'EC: Parent Meeting at east coast academy'
    else:
        kw[where] = 'EAST COAST ACADEMY'
    assert not _dup(a, _ev(title, **kw))


def test_the_long_rows_own_detail_naming_another_school_blocks_too():
    a = _ev('Ethical Culture Fieldston School: Parent Meeting',
            description='hosted by east coast academy',
            source_sender='office@ecfs.org')
    b = _ev('EC: Parent Meeting', source_sender='news@ecfs.org')
    assert not _dup(a, b)


def test_another_registered_school_of_the_family_blocks_in_any_case():
    orgs = ['Ethical Culture Fieldston School', 'Walnut Grove Elementary']
    a = _ev('Ethical Culture Fieldston School: Parent Meeting',
            source_sender='office@ecfs.org')
    b = _ev('EC: Parent Meeting', source_sender='news@ecfs.org',
            description='walnut grove elementary families')
    assert not _dup(a, b, orgs=orgs)
    b_ok = _ev('EC: Parent Meeting', source_sender='news@ecfs.org')
    assert _dup(a, b_ok, orgs=orgs)


def test_the_other_schools_name_in_the_title_or_place_also_blocks():
    a = _ev('Ethical Culture Fieldston School: Parent Meeting',
            source_sender='office@ecfs.org')
    assert not _dup(a, _ev('EC: Parent Meeting', location='East Coast Academy',
                           source_sender='news@ecfs.org'))
    assert not _dup(a, _ev('EC: Parent Meeting at East Coast Academy',
                           source_sender='news@ecfs.org'))


def test_the_registered_schools_own_name_in_the_detail_does_not_block():
    # and it is also the short row's own evidence, so it folds
    a = _ev('Ethical Culture Fieldston School: Parent Meeting')
    b = _ev('EC: Parent Meeting',
            description='All Ethical Culture Fieldston School families. '
                        'Open School Night follows.')
    assert _dup(a, b)


def test_an_absent_domain_is_not_the_same_domain():
    a = _ev('Ethical Culture Fieldston School: Parent Meeting',
            source_sender='office@ecfs.org')
    b = _ev('EC: Parent Meeting', description='All parents are invited.')
    assert not _dup(a, b, orgs=())
    # both present and the same: the same sender
    b2 = _ev('EC: Parent Meeting', description='All parents are invited.',
             source_sender='news@ecfs.org')
    assert _dup(a, b2, orgs=())


def test_no_conflict_found_is_never_proof():
    # A registered school, nothing named against it and nothing for it
    # either: unresolved, so two rows (this used to fold).
    a = _ev('Ethical Culture Fieldston School: Parent Meeting')
    b = _ev('EC: Parent Meeting', description='All parents are invited.')
    assert not _dup(a, b)
    assert not _dup(b, a)


def test_the_short_rows_own_words_naming_the_school_are_proof():
    a = _ev('Ethical Culture Fieldston School: Pre-K Open School Night')
    for words in ('Ethical Culture Fieldston families, Pre-K.',
                  'ethical culture fieldston school pre-k night',
                  'Sent by ECFS admissions.',
                  # the shared alias registry's short form, as in the
                  # founder's Oct 5 letter
                  'Open School Night for Pre-K at Ethical Culture.'):
        assert _dup(a, _ev(EC, description=words)), words
    assert _dup(a, _ev(EC, location='Ethical Culture Fieldston School, '
                                    '33 Central Park West'))
    assert _dup(a, _ev(EC, source_subject='Ethical Culture Fieldston: '
                                          'Pre-K Open School Night'))
    # the LONG row's own words do not vouch for the SHORT row
    a_named = _ev(ECFS, description='Ethical Culture Fieldston School Pre-K.')
    assert not _dup(a_named, _ev(EC))


def test_the_short_rows_sender_being_the_schools_own_domain_is_proof():
    # the published school preset lists ecfs.org; the other row has no
    # sender at all
    a = _ev(ECFS)
    assert _dup(a, _ev(EC, source_sender='Admissions <admissions@ecfs.org>'))
    assert _dup(a, _ev(EC, source_sender='news@mail.ecfs.org'))
    assert not _dup(a, _ev(EC, source_sender='news@eastcoastacademy.org'))
    # a family who never registered the school gets no domain proof
    assert not _dup(a, _ev(EC, source_sender='news@ecfs.org'), orgs=())


def test_the_founders_real_case_still_folds_with_the_senders_domain():
    # Live letters carry source_sender: "EC: Pre-K Open School Night" and
    # the full-name row both from ecfs.org, a family registered at Ethical
    # Culture Fieldston School, same date, same kid.
    a = _ev(ECFS, gmail_id='g1', source_sender='office@ecfs.org')
    b = _ev(EC, gmail_id='g2', source_sender='Lower School <news@ecfs.org>',
            description='Pre-K families are invited.')
    assert _dup(a, b)
    kept, _acts, folded = letter_standard.one_fact_one_row([a, b], [], KIDS, ORGS)
    assert len(kept) == 1 and len(folded) == 1


def test_the_founders_real_case_still_folds_with_the_name_in_the_detail():
    a = _ev(ECFS, gmail_id='g1')
    b = _ev(EC, gmail_id='g2',
            description='Ethical Culture Fieldston Pre-K families are invited.')
    assert _dup(a, b)
    kept, _acts, folded = letter_standard.one_fact_one_row([a, b], [], KIDS, ORGS)
    assert len(kept) == 1 and len(folded) == 1


def test_the_founders_real_letter_rows_fold():
    # The two rows as the Oct 5 letter printed them: the long row's detail
    # runs on ("no outside food or toys") and its place is the school; the
    # EC row says "Ethical Culture" in its own words. No sender is needed.
    a = _ev(ECFS, time='6:00 PM', location='Ethical Culture Fieldston School',
            description='Pre-K Open School Night from 6-8pm; childcare spots '
                        'need written confirmation from Missy\u2019s office; '
                        'no outside food or toys.')
    b = _ev(EC, description='Open School Night for Pre-K at Ethical Culture.')
    assert _dup(a, b)
    assert _dup(b, a)


def test_a_clause_never_runs_into_the_next_field():
    # "toys" at the end of one field must not read as the first word of the
    # school named in the next one.
    a = _ev(ECFS, location='Ethical Culture Fieldston School',
            description='no outside food or toys.')
    b = _ev(EC, description='Open School Night for Pre-K at Ethical Culture.')
    assert _dup(a, b)


def test_the_founders_pair_with_no_positive_evidence_stays_two():
    # Same date, same kid, registered school, nothing else: the row does
    # not say which "EC" it is, so both print.
    a = _ev(ECFS, gmail_id='g1')
    b = _ev(EC, gmail_id='g2', description='Pre-K families are invited.')
    assert not _dup(a, b)
    assert not _dup(b, a)
    kept, _acts, folded = letter_standard.one_fact_one_row([a, b], [], KIDS, ORGS)
    assert len(kept) == 2 and not folded


def test_the_same_clock_on_both_still_folds():
    a, b = _school_pair(time='6:00 PM')
    a['time'] = '6:00 PM'
    assert _dup(a, b)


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
    assert not _dup(_ev(a, source_sender='news@ecfs.org'),
                    _ev(b, source_sender='news@ecfs.org'))


def test_ec_is_early_childhood_when_that_is_what_the_long_name_says():
    # Exactly the initials of its leading words, from one sender: the same
    # name, so the words and the day decide (they agree here).
    assert _dup(_ev(EC, source_sender='news@early.org'),
                _ev(EARLY, source_sender='office@early.org'))


def test_different_days_stay_two():
    a, b = _school_pair()
    a['date'] = '2026-10-08'
    b['date'] = '2026-10-09'
    assert not _dup(a, b)


def test_different_clock_times_stay_two():
    a, b = _school_pair(time='7:30 PM')
    a['time'] = '6:00 PM'
    assert not _dup(a, b)


def test_the_rest_of_the_title_must_still_say_the_same_thing():
    a = _ev(ECFS, source_sender='office@ecfs.org')
    assert not _dup(a, _ev('EC: Kindergarten Parent Coffee',
                           source_sender='news@ecfs.org'))
    assert not _dup(a, _ev('EC: Pre-K Picture Day', source_sender='news@ecfs.org'))


def test_a_status_word_on_one_side_keeps_two():
    a = _ev(ECFS, source_sender='office@ecfs.org')
    assert not _dup(a, _ev('EC: Pre-K Open School Night canceled',
                           source_sender='news@ecfs.org'))


def test_two_different_named_kids_stay_two():
    a, b = _school_pair()
    a['child'], b['child'] = 'Lucie', 'Jack'
    assert not _dup(a, b)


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


# ------------------------------------- every caller asks the same function
def test_every_caller_goes_through_the_one_identity_function(monkeypatch):
    """are_duplicates, the one-word evidence test, the cancel pair, the
    undated-twin matcher and orgs_conflict_for_rows all call
    ``leading_initials_identity`` by name: patch it to refuse and none of
    them may count an initials match; patch it to vouch and each one does."""
    calls = []

    def fake(answer):
        def _fn(*a, **k):
            calls.append(a[2:4])
            return answer
        return _fn

    a = _ev(ECFS, source_sender='office@ecfs.org')
    b = _ev(EC, source_sender='news@ecfs.org')
    und = _ev('EC Pre-K Open School Night', day='')
    und['date'] = ''
    dated = _ev(ECFS,
                source_sender='office@ecfs.org')

    monkeypatch.setattr(rh, 'leading_initials_identity', fake(False))
    assert not _dup(a, b)
    assert rh.orgs_conflict_for_rows(a, b, ECFS, EC, ORGS)
    assert not rh._same_org_proven(ECFS, EC, ORGS, leading_ok=False)
    assert not rh.undated_twin_of_dated(und, dated, 'event', KIDS, ORGS)
    assert calls, 'the gate was never asked'
    assert any(t[0].startswith('EC:') for t in calls), calls

    calls.clear()
    monkeypatch.setattr(rh, 'leading_initials_identity', fake(True))
    assert _dup(a, b)
    assert not rh.orgs_conflict_for_rows(a, b, ECFS, EC, ORGS)
    assert rh.undated_twin_of_dated(und, dated, 'event', KIDS, ORGS)
    assert len(calls) >= 3


def test_the_real_gate_is_the_only_definition():
    import inspect
    src = inspect.getsource(rh)
    assert src.count('def leading_initials_identity') == 1
    # no caller keeps a private copy of the "registered school and no
    # conflict" shortcut
    assert 'def _registered_school_prefix' not in src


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
    a, b = _school_pair(event_id='e2')
    a['event_id'] = 'e1'
    data = {'_one_brain_two_layer': True, 'events': [a, b], 'action_items': []}
    sections = _sender(email)._one_brain_chronological_sections(data)
    printed = [i['title'] for _h, rows in sections for _k, i in rows]
    assert len(printed) == 1, printed
    assert 'Pre-K Open School Night' in printed[0]


def test_the_letter_prints_both_when_the_pair_has_no_evidence():
    a, b = _ev(ECFS, event_id='e1'), _ev(EC, event_id='e2')
    data = {'_one_brain_two_layer': True, 'events': [a, b], 'action_items': []}
    sections = _sender('parent@example.com')._one_brain_chronological_sections(data)
    printed = [i['title'] for _h, rows in sections for _k, i in rows]
    assert len(printed) == 2, printed
