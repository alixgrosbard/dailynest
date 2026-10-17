"""Repeats that shipped on 2026-10-04 (delivered Resend HTML) because the
comparator could not tell two names of one school apart. Every positive
case is a pair that really shipped; every negative is its nearest
must-stay-two neighbour."""
import row_hygiene as rh


def _ev(title, date, child='', time='', src=None, desc=''):
    row = {'title': title, 'date': date, 'child': child, 'time': time,
           'description': desc}
    if src:
        row['source_email_id'] = src
    return row


def _orgs(*schools, kid='Perrin'):
    return rh.org_names_from_children([{'name': kid, 'school': s} for s in schools])


# --- "EC" is Ethical Culture (Alix, Neha) ---------------------------------

def test_ec_initials_fold_with_the_named_school():
    orgs = _orgs('Ethical Culture Fieldston School', kid='Avery')
    a = _ev('Ethical Culture: Photo Day', '2026-10-27', src='e1')
    b = _ev('EC Photo Day', '2026-10-27', src='e2',
            desc='Stomping Ground takes individual and class photos.')
    assert rh.are_duplicates(a, b, 'event', ['Avery'], orgs)
    full = _ev('Ethical Culture Fieldston School: Photo Day', '2026-10-27', src='e3')
    assert rh.are_duplicates(full, b, 'event', ['Avery'], orgs)


def test_ec_short_form_is_scoped_to_the_registered_school():
    assert rh._registered_short_forms(_orgs('Ethical Culture Fieldston School')).get('ec')
    assert 'ec' not in rh._registered_short_forms(_orgs('Riverside Elementary'))
    row = _ev('EC Photo Day', '2026-10-27')
    assert rh._leading_school(row, 'event', _orgs('Riverside Elementary')) == ''


def test_ec_photo_day_on_two_days_stays_two():
    orgs = _orgs('Ethical Culture Fieldston School', kid='Avery')
    a = _ev('Ethical Culture: Photo Day', '2026-10-27', src='e1')
    b = _ev('EC Photo Day', '2026-12-08', src='e2')
    assert not rh.are_duplicates(a, b, 'event', ['Avery'], orgs)


def test_two_colonless_titles_still_need_the_clock():
    # Unchanged: tests/test_same_fact_paraphrase.py pins this.
    orgs = ['Ethical Culture Fieldston School']
    a = _ev('ECFS Homecoming 2026', '2026-09-26', time='11:30 AM')
    assert not rh.are_duplicates(a, _ev('ECFS Homecoming', '2026-09-26'),
                                 'event', [], orgs)


# --- "WGES" is Walnut Grove Elementary School (Meg Roth) -------------------

KIDS = ['Bennett', 'Vesper', 'Perrin']


def test_wges_initials_with_implied_school_fold():
    a = _ev('WGES: Field Day', '2026-10-09', 'Bennett,Vesper,Perrin', '9:45 AM', 'e1')
    b = _ev('Walnut Grove Elementary: Field Day', '2026-10-09',
            'Bennett,Vesper,Perrin', src='e2')
    assert rh.are_duplicates(a, b, 'event', KIDS, [])          # no roster needed
    a = _ev('WGES: Early Release', '2026-10-28', time='1:58 PM', src='e3')
    b = _ev('Walnut Grove Elementary: Early release day (K-5)', '2026-10-28')
    assert rh.are_duplicates(a, b, 'event', KIDS, [])


def test_kindergarten_trip_folds_when_the_school_is_registered():
    a = _ev('Walnut Grove Kindergarten: Gentry Farm field trip', '2026-10-07',
            'Perrin', src='e1')
    b = _ev('WGES: Kindergarten Field Trip', '2026-10-07', 'Perrin', src='e2')
    assert rh.are_duplicates(a, b, 'event', KIDS, _orgs('Walnut Grove Elementary'))


def test_a_grade_scope_still_has_to_match():
    a = _ev('Walnut Grove Kindergarten: field trip', '2026-10-07', src='e1')
    b = _ev('WGES: 2nd Grade Field Trip', '2026-10-07', src='e2')
    assert not rh.are_duplicates(a, b, 'event', KIDS, _orgs('Walnut Grove Elementary'))


def test_initials_never_cross_two_schools():
    a = _ev('WGES: Field Day', '2026-10-09', time='9:45 AM', src='e1')
    b = _ev('Grassland Middle School: Field Day', '2026-10-09', time='9:45 AM', src='e2')
    assert not rh.are_duplicates(a, b, 'event', KIDS, [])
    # A school-level word is required for the implied "School".
    assert not rh.org_prefixes_conflict('WGES: Day', 'Walnut Grove Elementary: Day') is True
    assert rh.org_prefixes_conflict('WGCS: Day', 'Walnut Grove Camp: Day')


def test_a_shared_base_name_belongs_to_no_school():
    orgs = _orgs('Lincoln Park Elementary', 'Lincoln Park Middle')
    school, _ = rh._school_prefix('lincoln park soccer', orgs)
    assert school == ''


def test_generic_base_name_is_not_an_alias():
    orgs = _orgs('East Side Elementary School (PS 267)')
    school, _ = rh._school_prefix('east side soccer', orgs)
    assert school == ''
