"""School aliases must identify twins without erasing grade or campus scope."""

import pytest

import row_hygiene as rh


SCHOOL = 'Ethical Culture Fieldston School'


def event(title, **changes):
    row = {'title': title, 'date': '2026-09-17', 'time': '6:00 PM',
           'child': 'Alex'}
    row.update(changes)
    return row


def twins(a, b):
    return rh.are_duplicates(a, b, 'event', ['Alex', 'Sam'], [SCHOOL])


@pytest.mark.parametrize('left,right', [
    ('ECFS: 2nd–3rd Grade Open School Night',
     'Ethical Culture: 2nd–3rd Grade Open School Night'),
    ('Ethical Culture Fieldston School: Pre-K Transition, Whole Group',
     'ECFS Pre-K: whole-group morning'),
    ('The Brearley School: Fall family open house',
     'Brearley: Fall family open house'),
])
def test_verified_school_aliases_fold(left, right):
    assert twins(event(left), event(right))
    assert twins(event(right), event(left))


@pytest.mark.parametrize('change', [
    {'child': 'Sam'}, {'date': '2026-09-18'}, {'time': '7:00 PM'},
])
def test_aliases_do_not_override_child_date_or_time(change):
    assert not twins(event('ECFS: Family open school night'),
                     event('Ethical Culture: Family open school night', **change))


@pytest.mark.parametrize('left,right', [
    ('ECFS: Family open house', 'Brearley: Family open house'),
    ('ECFS North Campus: Family open house',
     'Ethical Culture South Campus: Family open house'),
    ('ECFS Pre-K: whole-group morning',
     'Ethical Culture Kindergarten: whole-group morning'),
    ('ECFS Band: parent orientation',
     'Ethical Culture Orchestra: parent orientation'),
    ('ECFS: Submit medical permission form',
     'Ethical Culture: Submit field trip permission form'),
    ('ECFS: Pre-K whole-group morning',
     'Ethical Culture: Kindergarten whole-group morning'),
    ('ECFS: 2nd Grade Open School Night',
     'Ethical Culture: 3rd Grade Open School Night'),
])
def test_different_facts_stay_separate(left, right):
    assert not twins(event(left), event(right))


def test_matching_prefix_does_not_erase_scope_on_only_one_side():
    assert not twins(event('ECFS Pre-K: whole-group morning'),
                     event('Ethical Culture: Kindergarten whole-group morning'))


def test_alias_suffix_is_kept_when_stripping_organization():
    assert rh.strip_org_prefix('ECFS Pre-K: whole-group morning') == 'pre-k whole-group morning'


def test_same_school_date_only_and_timed_homecoming_fold():
    assert twins(event('Ethical Culture: Homecoming family celebration', time=''),
                 event('ECFS: Homecoming family celebration'))


def test_same_school_rsvp_dated_and_undated_fold():
    a = {'task': 'ECFS: RSVP for family open house', 'child': 'Alex'}
    b = {'task': 'Ethical Culture: RSVP for family open house',
         'child': 'Alex', 'deadline': '2026-09-17'}
    assert rh.are_duplicates(a, b, 'action', ['Alex'], [SCHOOL])


def test_unknown_similar_school_names_are_not_aliases():
    assert rh._school_prefix('Oak School') == ('', '')
    assert not twins(event('Oak School: Family open house'),
                     event('Maple Academy: Family open house'))


def test_finalizer_folds_aliases_and_preserves_specific_scope():
    import oneshot_digest as od

    rows = [event('Ethical Culture Fieldston School: Pre-K Transition, Whole Group'),
            event('ECFS Pre-K: whole-group morning')]
    parsed = {'events': rows, 'action_items': []}
    od._one_brain_fold_paraphrase_twins(parsed, [{'name': 'Alex', 'school': SCHOOL}])
    assert len(parsed['events']) == 1
    assert 'Pre-K' in parsed['events'][0]['title']
    assert parsed['events'][0]['time'] == '6:00 PM'
    assert parsed['events'][0]['child'] == 'Alex'


@pytest.mark.parametrize('reverse', [False, True])
def test_alias_merge_preserves_complete_hours_sources_and_unique_details(reverse):
    import oneshot_digest as od

    full = event('ECFS: 2nd–3rd Grade Open School Night',
                 time='6:00 PM to 8:00 PM', end_time='2026-09-17T20:00:00',
                 description='Early dismissal at noon.',
                 source_subject='Open school night invitation',
                 source_email_id='source-full')
    short = event('Ethical Culture: 2nd–3rd Grade Open School Night',
                  description='Childcare is available for families who RSVP in advance.',
                  source_subject='Open school night reminder',
                  source_email_id='source-short')
    rows = [full, short]
    if reverse:
        rows.reverse()
    parsed = {'events': rows, 'action_items': []}
    children = [{'name': 'Alex', 'school': SCHOOL}]
    od._one_brain_fold_paraphrase_twins(parsed, children)
    assert len(parsed['events']) == 1
    survivor = parsed['events'][0]
    assert survivor['time'] == '6:00 PM to 8:00 PM'
    assert survivor['end_time'] == '2026-09-17T20:00:00'
    assert survivor['source_subject'] == 'Open school night reminder'
    assert survivor['source_email_id'] == 'source-short'
    assert 'Early dismissal at noon.' in survivor['description']
    assert 'Childcare is available for families who RSVP in advance.' in survivor['description']
    description = survivor['description']
    od._one_brain_merge_twin(survivor, full)
    od._one_brain_fold_paraphrase_twins(parsed, children)
    assert survivor['description'] == description


def test_alias_description_containment_keeps_fuller_text_once():
    import oneshot_digest as od

    a = event('ECFS: Open School Night', description='Childcare available.')
    b = event('Ethical Culture: Open School Night',
              description='Childcare available. RSVP by Friday.')
    od._one_brain_merge_twin(a, b)
    assert a['description'] == 'Childcare available. RSVP by Friday.'


@pytest.mark.parametrize('survivor_time,survivor_end,twin_time,twin_end', [
    ('6:00 PM', '2026-09-17T19:00:00', '6:00 PM to 8:00 PM', '2026-09-17T20:00:00'),
    ('6:00 PM to 7:00 PM', '', '6:00 PM to 8:00 PM', '2026-09-17T20:00:00'),
    ('6:00 PM', '', '7:00 PM to 8:00 PM', '2026-09-17T20:00:00'),
])
def test_merge_does_not_overwrite_conflicting_known_hours(
        survivor_time, survivor_end, twin_time, twin_end):
    import oneshot_digest as od

    survivor = event('Ethical Culture: Open School Night', time=survivor_time,
                     end_time=survivor_end)
    twin = event('ECFS: Open School Night', time=twin_time, end_time=twin_end)
    od._one_brain_merge_twin(survivor, twin)
    assert survivor['time'] == survivor_time
    assert survivor['end_time'] == survivor_end


def test_ordinary_twin_keeps_both_details_when_they_differ():
    import oneshot_digest as od

    survivor = event('Family open house', description='Short original detail.')
    twin = event('Family open house',
                 description='The existing longer description wins.')
    od._one_brain_merge_twin(survivor, twin)
    assert 'Short original detail.' in survivor['description']
    assert 'The existing longer description wins.' in survivor['description']


def test_packer_begin_and_start_fold_and_keep_both_details():
    """Same email, begin/start wording: one row, both detail lines."""
    import oneshot_digest as od

    begin = event(
        'Packer+: Enrichment Courses begin',
        description='The program begins this week.',
        source_email_id='packer-mail', gmail_id='packer-mail', time='')
    start = event(
        'Packer+: Enrichment Courses start',
        description='The first session starts Monday.',
        source_email_id='packer-mail', gmail_id='packer-mail', time='')
    parsed = {'events': [begin, start], 'action_items': []}
    od._one_brain_fold_paraphrase_twins(parsed, [{'name': 'Alex'}])
    assert len(parsed['events']) == 1
    description = parsed['events'][0]['description']
    assert 'The program begins this week.' in description
    assert 'The first session starts Monday.' in description
    assert description.count('The program begins this week.') == 1
    assert description.count('The first session starts Monday.') == 1
    from digest_sender import DigestSender
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    html = sender._v2_one_brain_row(parsed['events'][0], 'event')
    assert 'The program begins this week.' in html
    assert 'The first session starts Monday.' in html


def test_dance_workshop_opening_and_first_day_different_places_stay_two():
    """Same email, different places: still two rows. Do not fold them."""
    import oneshot_digest as od

    opening = event(
        'Dance Workshop: opening day', date='2026-09-15', time='',
        location='Dance Workshop', description='Welcome families back.',
        source_email_id='dance-mail', gmail_id='dance-mail')
    first = event(
        'Dance Workshop: first day', date='2026-09-15', time='',
        location='30 East 60th Street',
        description='Drop-off is at 30 East 60th Street.',
        source_email_id='dance-mail', gmail_id='dance-mail')
    parsed = {'events': [opening, first], 'action_items': []}
    od.finalize_one_brain_letter(parsed, [{'name': 'Alex'}], '2026-09-14')
    assert len(parsed['events']) == 2
