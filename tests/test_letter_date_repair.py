"""Dates a letter prints that its own email contradicts (GitHub issue 655).

Synthetic emails only; the phrases are the public issue's. Each case is a
row the second read (PR 647) leaves alone without a model verdict.
"""
from datetime import date

import pytest

import letter_date_repair as ldr

D14 = date(2026, 10, 14)
D16 = date(2026, 10, 16)

RAFFLE = {
    'gmail_id': 'raffle1', 'date': 'Mon, 12 Oct 2026 08:00:00 -0400',
    'subject': 'Raffle',
    'body': ('Raffle Ticket Turn-In (Oct. 14\u201315): Please submit raffle '
             'tickets during morning carpool next Wednesday and Thursday.'),
}
BAKE = {
    'gmail_id': 'bake1', 'date': 'Mon, 12 Oct 2026 08:00:00 -0400',
    'subject': 'Bake Sale Forms (Due Oct. 15)', 'body': '',
}
PRACTICE = {
    'gmail_id': 'prac1', 'date': 'Mon, 12 Oct 2026 08:00:00 -0400',
    'subject': 'Practice dates',
    'body': 'October 18-19 First official practice dates for all 10U-14U teams.',
}
BOOT = {
    'gmail_id': 'boot1', 'date': 'Mon, 12 Oct 2026 08:00:00 -0400',
    'subject': 'Bootcamp',
    'body': 'October 24 Bootcamp for 13U-14U Elite teams.',
}


def _soccer_email(days=None):
    days = days or ('Oct 11, Oct 18, Oct 25, Nov 1, Nov 8, Nov 15, Nov 22, '
                    'Nov 29, Dec 6 and Dec 13')
    return {
        'gmail_id': 'soc1', 'date': 'Mon, 05 Oct 2026 08:00:00 -0400',
        'subject': 'Classes',
        'body': f'Soccer Superstars Sunday classes: {days}.',
    }


def _raffle(deadline, gid='raffle1', **kw):
    row = {'task': 'Submit raffle tickets during morning carpool',
           'deadline': deadline, 'gmail_id': gid}
    row.update(kw)
    return row


def _bake(deadline='2026-10-16', **kw):
    row = {'task': 'Submit bake sale forms', 'deadline': deadline,
           'gmail_id': 'bake1'}
    row.update(kw)
    return row


def _practice(**kw):
    row = {'title': 'First official practice', 'date': '2026-10-18',
           'description': 'Sunday teams start Oct 18; non-Sunday teams start '
                          'Oct 19 or 20.',
           'gmail_id': 'prac1'}
    row.update(kw)
    return row


def _soccer(**kw):
    row = {'title': 'Soccer Superstars: Sunday soccer', 'date': '2026-10-11',
           'description': 'Every Sunday through Nov 8.', 'gmail_id': 'soc1'}
    row.update(kw)
    return row


def _boot(**kw):
    row = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp',
           'date': '2026-11-03', 'gmail_id': 'boot1'}
    row.update(kw)
    return row


def _run(parsed, emails, day=D16, **kw):
    kw.setdefault('parent_fixed_ids', set())
    return ldr.repair_letter_dates(parsed, emails, day, **kw)


# ------------------------------------------------------------ to-dos

def test_raffle_dropped_when_its_window_has_closed():
    parsed = {'action_items': [_raffle('2026-10-16')], 'events': []}
    out = _run(parsed, [RAFFLE])
    assert parsed['action_items'] == []
    assert out['closed'] == 1


def test_closed_window_drops_even_when_the_stored_deadline_is_the_real_past_day():
    parsed = {'action_items': [_raffle('2026-10-15')], 'events': []}
    out = _run(parsed, [RAFFLE])
    assert parsed['action_items'] == []
    assert out['closed'] == 1


def test_raffle_kept_with_its_real_days_while_the_window_is_open():
    row = _raffle('2026-10-16')
    parsed = {'action_items': [row], 'events': []}
    out = _run(parsed, [RAFFLE], day=D14)
    assert parsed['action_items'] == [row]
    assert row['deadline'] == '2026-10-14'
    assert row['end_date'] == '2026-10-15'
    assert out['ranges'] == 1


def test_open_window_keeps_a_clock_on_the_deadline():
    row = _raffle('2026-10-16 08:15')
    _run({'action_items': [row]}, [RAFFLE], day=D14)
    assert row['deadline'] == '2026-10-14 08:15'


def test_a_camp_range_does_not_replace_the_stated_deadline():
    # The range is when camp happens. "by October 20" is the deadline.
    email = {
        'gmail_id': 'camp1', 'date': 'Mon, 12 Oct 2026 08:00:00 -0400',
        'subject': 'Fall camp',
        'body': 'Register for fall camp October 24\u201325 by October 20.',
    }
    row = {'task': 'Register for fall camp', 'deadline': '2026-10-20',
           'gmail_id': 'camp1'}
    out = _run({'action_items': [row]}, [email])
    assert row['deadline'] == '2026-10-20'
    assert 'end_date' not in row
    assert not any(out.values())


def test_bake_sale_moves_to_the_day_its_subject_says_and_stays():
    row = _bake()
    parsed = {'action_items': [row], 'events': []}
    out = _run(parsed, [BAKE])
    assert parsed['action_items'] == [row]
    assert row['deadline'] == '2026-10-15'
    assert 'end_date' not in row
    assert out['redated'] == 1 and out['closed'] == 0


def test_bake_sale_subject_still_wins_when_the_body_says_submit():
    # The due date is the subject. The body only repeats the ask, so the
    # writer's verb "submit" is in the email but not on the dated line.
    email = dict(BAKE, body='Please submit the bake sale forms.')
    row = _bake()
    _run({'action_items': [row]}, [email])
    assert row['deadline'] == '2026-10-15'


def test_a_different_subject_does_not_lend_its_deadline():
    email = dict(BAKE, subject='Picture Day (Due Oct. 15)',
                 body='Please submit the bake sale forms.')
    row = _bake()
    _run({'action_items': [row]}, [email])
    assert row['deadline'] == '2026-10-16'


def test_bake_sale_not_moved_when_the_deadline_is_already_the_cued_day():
    row = _bake('2026-10-15')
    out = _run({'action_items': [row]}, [BAKE])
    assert row['deadline'] == '2026-10-15'
    assert not any(out.values())


def test_bake_sale_not_moved_when_the_email_cues_two_days():
    email = dict(BAKE, subject='Bake Sale Forms (Due Oct. 15)',
                 body='Bake sale forms are also due Oct. 13.')
    row = _bake()
    _run({'action_items': [row]}, [email])
    assert row['deadline'] == '2026-10-16'


def test_a_future_cued_deadline_is_not_pulled_back():
    email = dict(BAKE, subject='Bake Sale Forms (Due Oct. 20)')
    row = _bake()
    _run({'action_items': [row]}, [email])
    assert row['deadline'] == '2026-10-16'


# ------------------------------------------------------------ events

def test_practice_gains_its_last_day_and_loses_the_invented_one():
    row = _practice()
    out = _run({'events': [row], 'action_items': []}, [PRACTICE])
    assert row['date'] == '2026-10-18'
    assert row['end_date'] == '2026-10-19'
    assert '20' not in row['description']
    assert row['description'] == ('Sunday teams start Oct 18; non-Sunday '
                                  'teams start Oct 19.')
    assert row['title'] == 'First official practice'
    assert out['ranges'] >= 1
    assert 'or 20' not in PRACTICE['body']


def test_a_stated_tail_day_is_kept():
    email = dict(PRACTICE, body=PRACTICE['body'] + ' Oct 19 or 20 for the rest.')
    row = _practice()
    _run({'events': [row]}, [email])
    assert row['description'].endswith('Oct 19 or 20.')


def test_a_clock_after_a_date_is_not_mistaken_for_a_day_tail():
    row = _practice(description='Starts Oct 18, 5 pm.')
    _run({'events': [row]}, [PRACTICE])
    assert row['description'] == 'Starts Oct 18, 5 pm.'


def test_a_quantity_after_a_date_is_kept():
    row = _practice(description='Practice Oct 18, 2 water bottles required.')
    _run({'events': [row]}, [PRACTICE])
    assert row['description'] == 'Practice Oct 18, 2 water bottles required.'


def test_an_ordinal_grade_after_a_date_is_kept():
    row = _practice(description='Practice Oct 18, 1st grade only.')
    _run({'events': [row]}, [PRACTICE])
    assert row['description'] == 'Practice Oct 18, 1st grade only.'
    paired = _practice(description='Practice Oct 18, 1st and 2nd grade.')
    _run({'events': [paired]}, [PRACTICE])
    assert paired['description'] == 'Practice Oct 18, 1st and 2nd grade.'
    invented = _practice(
        description='Sunday teams start Oct 18; non-Sunday teams start Oct 19 or 20th.')
    _run({'events': [invented]}, [PRACTICE])
    assert '20' not in invented['description']
    assert 'Oct 19' in invented['description']


def test_a_grade_list_with_an_oxford_comma_is_kept_whole():
    text = 'Practice Oct 18, 1st, 2nd, and 3rd grade only.'
    row = _practice(description=text)
    _run({'events': [row]}, [PRACTICE])
    assert row['description'] == text
    counted = _practice(description='Practice Oct 18, 2, 3, and 4 water bottles.')
    _run({'events': [counted]}, [PRACTICE])
    assert counted['description'] == 'Practice Oct 18, 2, 3, and 4 water bottles.'


def test_any_words_after_a_date_are_kept():
    # "siblings" is not a special case. A word after the numbers means
    # the list is not a date, so none of it is deleted.
    text = 'Practice Oct 18, 1st, 2nd, and 3rd siblings only.'
    row = _practice(description=text)
    _run({'events': [row]}, [PRACTICE])
    assert row['description'] == text


def test_an_invented_day_before_a_time_is_removed():
    row = _practice(description='Practice Oct 19 or 20 at 5 pm')
    _run({'events': [row]}, [PRACTICE])
    assert row['description'] == 'Practice Oct 19 at 5 pm'
    listed = _practice(description='Also Oct 3, 10, and 17 at 5 pm.')
    _run({'events': [listed]}, [PRACTICE])
    assert listed['description'] == 'Also Oct 3 at 5 pm.'
    named = _practice(description='Practice Oct 19 or Oct 20 at 5 pm')
    _run({'events': [named]}, [PRACTICE])
    assert named['description'] == 'Practice Oct 19 at 5 pm'
    dashed = _practice(description='Practice Oct 18-20')
    _run({'events': [dashed]}, [PRACTICE])
    assert dashed['description'] == 'Practice Oct 18'
    kept = _practice(description='Practice Oct 18-19')
    _run({'events': [kept]}, [PRACTICE])
    assert kept['description'] == 'Practice Oct 18-19'


def test_a_number_that_counts_a_noun_is_kept():
    # The number is not a day when a noun comes next, whatever the noun is.
    for text in (
        'Practice Oct 18, 2 morning sessions available',
        'Practice Oct 18, 2 early sessions.',
        'Practice Oct 18, 3 kids only.',
        'Practice Oct 18, 4 siblings invited.',
    ):
        row = _practice(description=text)
        _run({'events': [row]}, [PRACTICE])
        assert row['description'] == text


def test_an_invented_day_before_any_time_phrase_is_removed():
    # A clock after the extra day, however the time is worded.
    cases = {
        'Practice Oct 19 or 20 from 5 to 7 pm':
            'Practice Oct 19 from 5 to 7 pm',
        'Practice Oct 19 or 20 between 5 and 7 pm':
            'Practice Oct 19 between 5 and 7 pm',
        'Practice Oct 19 or 20 until 6 pm':
            'Practice Oct 19 until 6 pm',
        'Practice Oct 19 or 20 by noon':
            'Practice Oct 19 by noon',
        'Practice Oct 19 or 20 starting at 5 pm':
            'Practice Oct 19 starting at 5 pm',
        'Practice Oct 19 or 20, 5-7 pm':
            'Practice Oct 19, 5-7 pm',
        'Practice Oct 19 or 20, 5 to 7 pm':
            'Practice Oct 19, 5 to 7 pm',
        'Practice Oct 19 or 20, 5 and 7 pm':
            'Practice Oct 19, 5 and 7 pm',
        'Practice Oct 19 or 20 and 7 pm':
            'Practice Oct 19 and 7 pm',
        'Practice Oct 19 or 20 at 5 in the morning':
            'Practice Oct 19 at 5 in the morning',
    }
    for src, want in cases.items():
        row = _practice(description=src)
        _run({'events': [row]}, [PRACTICE])
        assert row['description'] == want, src
    stayed = 'Starts Oct 18, 5-7 pm.'
    clock = _practice(description=stayed)
    _run({'events': [clock]}, [PRACTICE])
    assert clock['description'] == stayed
    # "from" without a clock is not a time, so the day stays.
    kept = 'Practice Oct 19 or 20 from the gym.'
    row = _practice(description=kept)
    _run({'events': [row]}, [PRACTICE])
    assert row['description'] == kept


def test_a_quantity_with_a_preposition_is_kept():
    # "per" and "for" are not a time, so the number stays.
    for text in (
        'Practice Oct 18, 2 per family',
        'Practice Oct 18, 2 for $10',
        'Practice Oct 18, 2 per child.',
        'Practice Oct 18, 1 for each kid.',
        'Practice Oct 18, 3 at a time.',
    ):
        row = _practice(description=text)
        _run({'events': [row]}, [PRACTICE])
        assert row['description'] == text


def test_an_oxford_comma_day_list_is_still_removed():
    row = _practice(description='Also Oct 3, 10, and 17.')
    _run({'events': [row]}, [PRACTICE])
    assert '10' not in row['description']
    assert '17' not in row['description']
    assert 'Oct 3' in row['description']


def test_a_title_loses_an_unstated_day_tail_but_keeps_its_words():
    row = _practice(title='Practice Oct 19 or 20')
    _run({'events': [row]}, [PRACTICE])
    assert row['title'] == 'Practice Oct 19'


def test_soccer_through_date_follows_the_email():
    row = _soccer()
    out = _run({'events': [row]}, [_soccer_email()])
    assert row['description'] == 'Every Sunday through Dec 13.'
    assert row['_series_last'] == '2026-12-13'
    assert row['date'] == '2026-10-11'
    assert out['through'] == 1


def test_a_gap_in_the_weeks_stops_the_run():
    days = ('Oct 11, Oct 18, Oct 25, Nov 1, Nov 8, Nov 22, Nov 29, Dec 6 '
            'and Dec 13')
    row = _soccer()
    _run({'events': [row]}, [_soccer_email(days)])
    assert 'Dec 13' not in row['description']
    assert row['description'] == 'Every Sunday through Nov 8.'
    assert row.get('_series_last') == '2026-11-08'


def test_a_through_sentence_is_not_invented():
    row = _soccer(description='Private class.')
    _run({'events': [row]}, [_soccer_email()])
    assert row['description'] == 'Private class.'
    assert row['_series_last'] == '2026-12-13'


def test_a_single_day_bootcamp_does_not_move():
    # One row on Nov 3 is left alone. Moving a lone date is a different
    # bug, and the issue called a lone Nov 3 flag a likely false positive
    # when the letter already showed the source's Oct 24.
    row = _boot()
    out = _run({'events': [row]}, [BOOT])
    assert row['date'] == '2026-11-03'
    assert 'end_date' not in row
    assert not any(out.values())


def test_bootcamp_copy_on_nov_3_leaves_when_the_email_says_oct_24():
    # jkorver79, issue 655. The source says October 24. Nov 3 is a second
    # copy on a day that email never gave. The letter keeps October 24.
    right = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp',
             'date': '2026-10-24', 'gmail_id': 'boot1'}
    extra = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp',
             'date': '2026-11-03', 'gmail_id': 'boot1'}
    parsed = {'events': [right, extra], 'action_items': []}
    _run(parsed, [BOOT], day=D16)
    assert parsed['events'] == [right]
    assert right['date'] == '2026-10-24'
    assert '2026-11-03' not in str(parsed)


def test_a_correct_future_event_date_is_unchanged():
    row = {'title': 'First official practice', 'date': '2026-10-18',
           'end_date': '2026-10-19', 'description': 'Bring water.',
           'gmail_id': 'prac1'}
    before = dict(row)
    out = _run({'events': [row]}, [PRACTICE])
    assert row == before
    assert not any(out.values())


def test_two_occurrences_do_not_move_a_row_off_its_own_day():
    email = {'gmail_id': 'prac1', 'date': 'Mon, 12 Oct 2026 08:00:00 -0400',
             'subject': 'Practice',
             'body': ('First official practice is Oct 18. '
                      'First official practice is also Oct 25.')}
    row = _practice(description='')
    _run({'events': [row]}, [email])
    assert row['date'] == '2026-10-18'
    assert 'end_date' not in row


def test_idempotent_for_the_bake_sale_and_the_practice():
    bake, prac = _bake(), _practice()
    parsed = {'action_items': [bake], 'events': [prac]}
    _run(parsed, [BAKE, PRACTICE])
    snap = (dict(bake), dict(prac))
    out = _run(parsed, [BAKE, PRACTICE])
    assert (bake, prac) == snap
    assert not any(out.values())


# ------------------------------------------------------------ privacy

def test_a_row_only_reads_the_email_it_cites():
    other = {'gmail_id': 'other2', 'date': 'Mon, 12 Oct 2026 08:00:00 -0400',
             'subject': 'Library', 'body': 'Library books are due Nov 30.'}
    unrelated = _raffle('2026-10-16', gid='other2')
    unrelated['task'] = 'Return library books'
    parsed = {'action_items': [unrelated], 'events': []}
    _run(parsed, [RAFFLE, other])
    assert parsed['action_items'] == [unrelated]
    assert unrelated['deadline'] == '2026-10-16'


def test_a_row_citing_a_different_gmail_id_is_not_read_against_the_raffle():
    stray = _raffle('2026-10-16', gid='zzz9')
    parsed = {'action_items': [stray], 'events': []}
    _run(parsed, [RAFFLE])
    assert parsed['action_items'] == [stray]


def test_a_row_with_no_source_id_is_untouched():
    row = _raffle('2026-10-16')
    del row['gmail_id']
    parsed = {'action_items': [row], 'events': []}
    out = _run(parsed, [RAFFLE])
    assert parsed['action_items'] == [row]
    assert not any(out.values())


def test_a_parent_fixed_row_is_untouched():
    row = _raffle('2026-10-16')
    parsed = {'action_items': [row], 'events': []}
    out = _run(parsed, [RAFFLE], parent_fixed_ids={id(row)})
    assert parsed['action_items'] == [row]
    assert not any(out.values())


def test_a_curated_row_is_untouched():
    row = _raffle('2026-10-16', _curated=True)
    parsed = {'action_items': [row], 'events': []}
    _run(parsed, [RAFFLE])
    assert parsed['action_items'] == [row]


def test_a_school_calendar_row_is_untouched():
    row = _practice(source_sender='Published school calendar')
    _run({'events': [row]}, [PRACTICE])
    assert 'end_date' not in row


def test_a_hidden_row_is_untouched():
    row = _raffle('2026-10-16', _check_hidden='duplicate')
    parsed = {'action_items': [row]}
    _run(parsed, [RAFFLE])
    assert parsed['action_items'] == [row]


def test_originals_are_used_only_for_the_rows_own_id_and_mailbox():
    row = _raffle('2026-10-16', source_mailbox_user_id='u-a')
    parsed = {'action_items': [row], 'events': []}
    _run(parsed, [], originals={('u-b', 'raffle1'): RAFFLE})
    assert parsed['action_items'] == [row]
    _run(parsed, [], originals={('u-a', 'raffle1'): RAFFLE})
    assert parsed['action_items'] == []


def test_originals_keyed_by_a_bare_id_work_and_other_ids_do_not():
    row = _raffle('2026-10-16')
    parsed = {'action_items': [row]}
    _run(parsed, [], originals={'someone-else': RAFFLE})
    assert parsed['action_items'] == [row]
    _run(parsed, [], originals={'raffle1': RAFFLE})
    assert parsed['action_items'] == []


def test_two_originals_with_no_way_to_tell_the_mailbox_skip_the_row():
    row = _raffle('2026-10-16')
    parsed = {'action_items': [row]}
    twin = dict(RAFFLE)
    _run(parsed, [], originals={('u-a', 'raffle1'): RAFFLE,
                                ('u-b', 'raffle1'): twin})
    assert parsed['action_items'] == [row]


def test_the_in_window_email_wins_over_an_original():
    stale = dict(RAFFLE, body='Raffle Ticket Turn-In (Nov. 2-3): please submit '
                              'raffle tickets during morning carpool.')
    row = _raffle('2026-10-16')
    parsed = {'action_items': [row]}
    _run(parsed, [RAFFLE], originals={('u', 'raffle1'): stale})
    assert parsed['action_items'] == []


def test_letter_b_never_uses_letter_a_emails():
    a = {'action_items': [_raffle('2026-10-16')], 'events': []}
    b_row = _raffle('2026-10-16')
    b = {'action_items': [b_row], 'events': []}
    _run(a, [RAFFLE])
    assert a['action_items'] == []
    _run(b, [])
    assert b['action_items'] == [b_row]
    assert b_row['deadline'] == '2026-10-16'


def test_no_module_level_mutable_state():
    def snapshot():
        return {k: id(v) for k, v in vars(ldr).items()
                if isinstance(v, (dict, list, set, bytearray))
                and not k.startswith('__')}
    before = snapshot()
    assert before == {}
    _run({'action_items': [_raffle('2026-10-16')], 'events': [_practice()]},
         [RAFFLE, PRACTICE], originals={('u', 'x'): BOOT})
    _run({'action_items': [_bake()]}, [BAKE])
    assert snapshot() == before


# ------------------------------------------------------------ guards

def test_no_parent_protection_changes_nothing():
    row = _raffle('2026-10-16')
    parsed = {'action_items': [row], 'events': []}
    out = ldr.repair_letter_dates(parsed, [RAFFLE], D16, parent_fixed_ids=None)
    assert parsed['action_items'] == [row]
    assert out == {'closed': 0, 'redated': 0, 'ranges': 0, 'through': 0}


def test_an_empty_protection_set_still_runs():
    parsed = {'action_items': [_raffle('2026-10-16')], 'events': []}
    out = ldr.repair_letter_dates(parsed, [RAFFLE], D16, parent_fixed_ids=set())
    assert out['closed'] == 1


def test_an_unreadable_letter_day_changes_nothing():
    row = _raffle('2026-10-16')
    parsed = {'action_items': [row]}
    out = ldr.repair_letter_dates(parsed, [RAFFLE], '2026-10-16',
                                  parent_fixed_ids=set())
    assert parsed['action_items'] == [row]
    assert not any(out.values())


def test_one_bad_row_does_not_stop_the_others():
    bad = {'task': object(), 'deadline': '2026-10-16', 'gmail_id': 'raffle1'}
    good = _bake()
    parsed = {'action_items': [bad, 'junk', good], 'events': []}
    _run(parsed, [RAFFLE, BAKE])
    assert good['deadline'] == '2026-10-15'


# ------------------------------------------------------------ helpers

def test_window_has_closed():
    assert ldr.window_has_closed(
        {'task': 'x', 'deadline': '2026-10-14', 'end_date': '2026-10-15'}, D16)
    assert not ldr.window_has_closed(
        {'task': 'x', 'deadline': '2026-10-15'}, D16)
    assert not ldr.window_has_closed(
        {'task': 'x', 'deadline': '2026-10-15', 'end_date': '2026-10-16'}, D16)
    assert not ldr.window_has_closed(
        {'task': 'x', 'end_date': '2026-10-15', '_curated': True}, D16)
    assert not ldr.window_has_closed('nope', D16)
    assert not ldr.window_has_closed({'end_date': '2026-10-15'}, 'bad')
    assert not ldr.window_has_closed({'end_date': 'soon'}, D16)


def test_action_range_suffix():
    assert ldr.action_range_suffix(
        {'deadline': '2026-10-14', 'end_date': '2026-10-15'}) == ' to Oct 15'
    assert ldr.action_range_suffix({'deadline': '2026-10-14'}) == ''
    assert ldr.action_range_suffix(
        {'deadline': '2026-10-15', 'end_date': '2026-10-15'}) == ''
    assert ldr.action_range_suffix(None) == ''


# ------------------------------------------------------------ the render

def _sender():
    from digest_sender import DigestSender
    return DigestSender(gmail_client=None, base_url='https://dailynest.io',
                        database=None, user_id='u1')


@pytest.fixture
def _enforce(monkeypatch):
    monkeypatch.delenv('LETTER_STANDARD_ENFORCE', raising=False)
    import letter_standard
    assert letter_standard.enforce_enabled()


def test_conform_drops_a_closed_window_and_keeps_a_single_past_deadline(_enforce):
    closed = {'task': 'Submit raffle tickets', 'deadline': '2026-10-14',
              'end_date': '2026-10-15'}
    recent = {'task': 'Submit bake sale forms', 'deadline': '2026-10-15'}
    event = {'title': 'Fall concert', 'date': '2026-10-20'}
    projected = {'events': [event], 'action_items': [closed, recent]}
    out = _sender()._one_brain_conform_to_standard(projected, date(2026, 10, 16))
    assert closed not in out['action_items']
    assert recent in out['action_items']
    assert event in out['events']


def test_row_label_carries_the_range_for_a_to_do(_enforce):
    item = {'task': 'Submit raffle tickets', 'deadline': '2026-10-14',
            'end_date': '2026-10-15'}
    html = _sender()._v2_one_brain_row(item, 'action', todo=True)
    assert 'Wed, Oct 14 to Oct 15' in html


# --------------------------------------- choosing one date (issue 655)

D18 = date(2026, 10, 18)
_LINK = 'https://school.example.com/courses/9/assignments/555001'


def test_a_past_rsvp_is_not_shown_on_the_party_day():
    # The party is the letter's day. The RSVP deadline is already past.
    # The to-do leaves. The party stays on its own day.
    email = {
        'gmail_id': 'inv1', 'date': 'Thu, 01 Oct 2026 08:00:00 -0400',
        'subject': 'Birthday',
        'body': ('Join us for the birthday celebration Sun. Oct. 18, '
                 '11:00am. RSVP requested before Oct 11.'),
    }
    todo = {'task': 'RSVP to the birthday celebration',
            'deadline': '2026-10-18', 'gmail_id': 'inv1'}
    party = {'title': 'Birthday celebration', 'date': '2026-10-18',
             'gmail_id': 'inv1'}
    parsed = {'action_items': [todo], 'events': [party]}
    _run(parsed, [email], day=D18)
    assert parsed['action_items'] == []
    assert parsed['events'] == [party]
    assert party['date'] == '2026-10-18'


def test_a_later_notice_replaces_the_old_due_date():
    # Same assignment link. The later email's day is already past, so
    # the old Oct 30 to-do is not kept.
    old = {
        'gmail_id': 'c1', 'date': 'Tue, 01 Sep 2026 09:00:00 -0400',
        'subject': 'Unit 2 Test on Linear Equations',
        'body': ('Unit 2 Test on Linear Equations is due Oct 30. ' + _LINK),
    }
    newer = {
        'gmail_id': 'c2', 'date': 'Fri, 18 Sep 2026 09:00:00 -0400',
        'subject': 'Assignment Due Date Changed',
        'body': ('Assignment Due Date Changed: Unit 2 Test on Linear '
                 'Equations due: Sep 29. ' + _LINK),
    }
    row = {'task': 'Complete Unit 2 Test on Linear Equations',
           'deadline': '2026-10-30', 'gmail_id': 'c1'}
    parsed = {'action_items': [row], 'events': []}
    _run(parsed, [old, newer], day=D18)
    assert parsed['action_items'] == []
    assert '2026-10-30' not in str(parsed)


def test_two_emails_that_disagree_print_one_row():
    # Same name and two close days are not one occurrence. Both rows stay
    # until an email shows it is talking about the other day.
    school = {
        'gmail_id': 's1', 'date': 'Mon, 05 Oct 2026 08:00:00 -0400',
        'subject': 'Carnival',
        'body': ('Carnival Pancake Breakfast on October 21st. '
                 'Permission slips due Oct 21.'),
    }
    teacher = {
        'gmail_id': 't1', 'date': 'Wed, 14 Oct 2026 08:00:00 -0400',
        'subject': 'Note',
        'body': ('The Carnival Pancake Breakfast is October 22. '
                 'The release form is due October 22.'),
    }
    first = {'title': 'Carnival Pancake Breakfast', 'date': '2026-10-21',
             'description': '', 'gmail_id': 's1'}
    second = {'title': 'Carnival Pancake Breakfast', 'date': '2026-10-22',
              'description': '', 'gmail_id': 't1'}
    parsed = {'events': [first, second], 'action_items': []}
    _run(parsed, [school, teacher], day=D18)
    assert parsed['events'] == [first, second]
    assert first['date'] == '2026-10-21'
    assert second['date'] == '2026-10-22'

    told = dict(teacher, body=(
        'The Carnival Pancake Breakfast is October 22, not October 21.'))
    again = {'title': 'Carnival Pancake Breakfast', 'date': '2026-10-21',
             'description': '', 'gmail_id': 's1'}
    later = {'title': 'Carnival Pancake Breakfast', 'date': '2026-10-22',
             'description': '', 'gmail_id': 't1'}
    parsed = {'events': [again, later], 'action_items': []}
    _run(parsed, [school, told], day=D18)
    assert parsed['events'] == [later]
    assert later['date'] == '2026-10-22'
    assert later['gmail_id'] == 't1'
    assert 'Dates differ' in later['description']


def test_one_account_cannot_change_another_accounts_date():
    # Not the three wordings above. A later email on this item's own
    # link moves the date, and only for the account whose mail is in
    # this call. The next call, another account, keeps its own day.
    letter = date(2026, 4, 18)
    first = {
        'gmail_id': 'a1', 'date': 'Wed, 01 Apr 2026 08:00:00 -0400',
        'subject': 'Studio recital',
        'body': ('The studio recital is April 18 at 11am. Return the '
                 'studio form by April 2. '
                 'https://studio.example.com/items/884422'),
    }
    later = {
        'gmail_id': 'a2', 'date': 'Fri, 10 Apr 2026 08:00:00 -0400',
        'subject': 'Studio form',
        'body': ('The studio form is now due March 20. '
                 'https://studio.example.com/items/884422'),
    }
    row = {'task': 'Return the studio form', 'deadline': '2026-04-18',
           'gmail_id': 'a1'}
    parsed = {'action_items': [row], 'events': [
        {'title': 'Studio recital', 'date': '2026-04-18', 'gmail_id': 'a1'}]}
    _run(parsed, [first, later], day=letter)
    assert parsed['action_items'] == []
    assert parsed['events'][0]['date'] == '2026-04-18'

    other = {'task': 'Return the studio form', 'deadline': '2026-04-18',
             'gmail_id': 'b1'}
    other_email = {
        'gmail_id': 'b1', 'date': 'Wed, 01 Apr 2026 08:00:00 -0400',
        'subject': 'Studio recital',
        'body': ('Return the studio form by April 18. '
                 'https://other.example.com/items/111222'),
    }
    parsed_b = {'action_items': [other], 'events': []}
    _run(parsed_b, [other_email], day=date(2026, 4, 10))
    assert parsed_b['action_items'] == [other]
    assert other['deadline'] == '2026-04-18'


def test_two_kids_with_the_same_event_name_stay_two_rows():
    school = {
        'gmail_id': 'j1', 'date': 'Mon, 05 Oct 2026 08:00:00 -0400',
        'subject': 'Recital', 'body': 'Piano recital on October 21.',
    }
    other = {
        'gmail_id': 'j2', 'date': 'Tue, 06 Oct 2026 08:00:00 -0400',
        'subject': 'Recital', 'body': 'Piano recital on October 22.',
    }
    jack = {'title': 'Piano recital', 'date': '2026-10-21', 'child': 'Jack',
            'gmail_id': 'j1'}
    lucie = {'title': 'Piano recital', 'date': '2026-10-22', 'child': 'Lucie',
             'gmail_id': 'j2'}
    parsed = {'events': [jack, lucie], 'action_items': []}
    _run(parsed, [school, other], day=D18)
    assert parsed['events'] == [jack, lucie]


def test_rows_stay_apart_when_the_emails_do_not_name_a_day():
    # Same name is not enough. Each email has to state one day for it.
    a_email = {
        'gmail_id': 'p1', 'date': 'Mon, 05 Oct 2026 08:00:00 -0400',
        'subject': 'Hello', 'body': 'See you soon.',
    }
    b_email = {
        'gmail_id': 'p2', 'date': 'Tue, 06 Oct 2026 08:00:00 -0400',
        'subject': 'Hello', 'body': 'See you tomorrow.',
    }
    a = {'title': 'Picture day', 'date': '2026-10-21', 'gmail_id': 'p1'}
    b = {'title': 'Picture day', 'date': '2026-10-22', 'gmail_id': 'p2'}
    parsed = {'events': [a, b], 'action_items': []}
    _run(parsed, [a_email, b_email], day=D18)
    assert parsed['events'] == [a, b]


def test_two_shows_in_one_email_stay_two_rows():
    email = {
        'gmail_id': 'shows', 'date': 'Mon, 05 Oct 2026 08:00:00 -0400',
        'subject': 'Show',
        'body': 'The fall show is October 21. The fall show is also October 28.',
    }
    a = {'title': 'Fall show', 'date': '2026-10-21', 'gmail_id': 'shows'}
    b = {'title': 'Fall show', 'date': '2026-10-28', 'gmail_id': 'shows'}
    parsed = {'events': [a, b], 'action_items': []}
    _run(parsed, [email], day=D18)
    assert parsed['events'] == [a, b]


def test_a_later_notice_moves_a_due_date_that_is_still_coming():
    # The new day is sooner, and it has not passed yet. The to-do takes
    # that day. It does not stay on the old one.
    old = {
        'gmail_id': 'm1', 'date': 'Tue, 01 Sep 2026 09:00:00 -0400',
        'subject': 'Unit 2 Test on Linear Equations',
        'body': ('Unit 2 Test on Linear Equations is due Oct 30. ' + _LINK),
    }
    newer = {
        'gmail_id': 'm2', 'date': 'Fri, 16 Oct 2026 09:00:00 -0400',
        'subject': 'Assignment Due Date Changed',
        'body': ('Assignment Due Date Changed: Unit 2 Test on Linear '
                 'Equations due: Oct 22. ' + _LINK),
    }
    row = {'task': 'Complete Unit 2 Test on Linear Equations',
           'deadline': '2026-10-30', 'gmail_id': 'm1'}
    parsed = {'action_items': [row], 'events': []}
    _run(parsed, [old, newer], day=D18)
    assert parsed['action_items'] == [row]
    assert row['deadline'] == '2026-10-22'
    assert row['gmail_id'] == 'm2'
    assert row['_earlier_source_id'] == 'm1'
    assert 'Oct 22' in newer['body']


def test_a_shared_footer_link_does_not_drop_a_real_to_do():
    # The same Instagram address sits on both emails. It is not this
    # item, so the older "were due" line cannot remove the Oct 30 to-do.
    first = {
        'gmail_id': 'bf1', 'date': 'Mon, 05 Oct 2026 08:00:00 -0400',
        'subject': 'Book fair',
        'body': ('Book fair purchase forms are due Oct 30. '
                 'https://instagram.com/lincolnelementaryschool'),
    }
    later = {
        'gmail_id': 'bf2', 'date': 'Thu, 15 Oct 2026 08:00:00 -0400',
        'subject': 'Newsletter',
        'body': ('Book fair forms were due Oct 9. '
                 'https://instagram.com/lincolnelementaryschool'),
    }
    row = {'task': 'Book fair purchase forms', 'deadline': '2026-10-30',
           'gmail_id': 'bf1'}
    parsed = {'action_items': [row], 'events': []}
    _run(parsed, [first, later], day=D18)
    assert parsed['action_items'] == [row]
    assert row['deadline'] == '2026-10-30'


def test_a_course_link_does_not_merge_a_different_assignment():
    # Both emails name the course. The later sentence names a different
    # assignment, so the Lab Report to-do stays on its own day.
    course = 'https://school.example.com/courses/48213'
    first = {
        'gmail_id': 'lab1', 'date': 'Mon, 05 Oct 2026 08:00:00 -0400',
        'subject': 'Lab Report',
        'body': 'Submit Lab Report is due Oct 30. ' + course,
    }
    later = {
        'gmail_id': 'lab2', 'date': 'Thu, 15 Oct 2026 08:00:00 -0400',
        'subject': 'Lab Report Reflection',
        'body': 'Lab Report Reflection due Oct 9. ' + course,
    }
    row = {'task': 'Submit Lab Report', 'deadline': '2026-10-30',
           'gmail_id': 'lab1'}
    parsed = {'action_items': [row], 'events': []}
    _run(parsed, [first, later], day=D18)
    assert parsed['action_items'] == [row]
    assert row['deadline'] == '2026-10-30'


def test_weekly_events_a_week_apart_stay_two_rows():
    first = {
        'gmail_id': 'pz1', 'date': 'Mon, 05 Oct 2026 08:00:00 -0400',
        'subject': 'Pizza', 'body': 'Pizza Friday is October 23.',
    }
    second = {
        'gmail_id': 'pz2', 'date': 'Mon, 12 Oct 2026 08:00:00 -0400',
        'subject': 'Pizza', 'body': 'Pizza Friday is October 30.',
    }
    a = {'title': 'Pizza Friday', 'date': '2026-10-23', 'gmail_id': 'pz1'}
    b = {'title': 'Pizza Friday', 'date': '2026-10-30', 'gmail_id': 'pz2'}
    parsed = {'events': [a, b], 'action_items': []}
    _run(parsed, [first, second], day=D18)
    assert parsed['events'] == [a, b]


def test_a_third_row_stops_two_emails_from_becoming_one():
    # A protected calendar row counts. Two emailed copies are not a pair
    # once a third row with the same name is already in the letter.
    school = {
        'gmail_id': 'ed1', 'date': 'Mon, 05 Oct 2026 08:00:00 -0400',
        'subject': 'Dismissal', 'body': 'Early dismissal on October 21.',
    }
    teacher = {
        'gmail_id': 'ed2', 'date': 'Tue, 06 Oct 2026 08:00:00 -0400',
        'subject': 'Dismissal', 'body': 'Early dismissal on October 23.',
    }
    a = {'title': 'Early dismissal', 'date': '2026-10-21', 'gmail_id': 'ed1'}
    b = {'title': 'Early dismissal', 'date': '2026-10-23', 'gmail_id': 'ed2'}
    cal = {'title': 'Early dismissal', 'date': '2026-10-28',
           '_school_calendar': True}
    parsed = {'events': [a, b, cal], 'action_items': []}
    _run(parsed, [school, teacher], day=D18)
    assert parsed['events'] == [a, b, cal]


def test_a_blank_or_earlier_deadline_is_not_dropped():
    email = {
        'gmail_id': 'lib1', 'date': 'Mon, 01 Sep 2026 08:00:00 -0400',
        'subject': 'Library', 'body': 'Bring the library book by Oct 5.',
    }
    blank = {'task': 'Bring the library book', 'gmail_id': 'lib1'}
    parsed = {'action_items': [blank], 'events': []}
    _run(parsed, [email], day=D18)
    assert parsed['action_items'] == [blank]

    early = {'task': 'Bring the library book', 'deadline': '2026-10-02',
             'gmail_id': 'lib1'}
    parsed = {'action_items': [early], 'events': []}
    _run(parsed, [email], day=D18)
    assert parsed['action_items'] == [early]
    assert early['deadline'] == '2026-10-02'


def test_two_close_practices_stay_two_rows():
    # Same child, same name, two days apart. Each email states only its
    # own day, so neither row is removed.
    monday = {
        'gmail_id': 'sp1', 'date': 'Mon, 05 Oct 2026 08:00:00 -0400',
        'subject': 'Practice', 'body': 'Soccer practice on October 19.',
    }
    wednesday = {
        'gmail_id': 'sp2', 'date': 'Wed, 07 Oct 2026 08:00:00 -0400',
        'subject': 'Practice', 'body': 'Soccer practice on October 21.',
    }
    a = {'title': 'Soccer practice', 'date': '2026-10-19', 'child': 'Jack',
         'gmail_id': 'sp1'}
    b = {'title': 'Soccer practice', 'date': '2026-10-21', 'child': 'Jack',
         'gmail_id': 'sp2'}
    parsed = {'events': [a, b], 'action_items': []}
    _run(parsed, [monday, wednesday], day=D18)
    assert parsed['events'] == [a, b]


def test_two_emails_disagree_on_one_to_do_with_no_shared_link():
    # Monday and Thursday submissions of the same name are two to-dos.
    # A differently named to-do stays too. They become one only when a
    # later email is about the earlier day.
    school = {
        'gmail_id': 'ps1', 'date': 'Mon, 05 Oct 2026 08:00:00 -0400',
        'subject': 'Carnival',
        'body': 'Permission slips are due October 21.',
    }
    teacher = {
        'gmail_id': 'ps2', 'date': 'Wed, 14 Oct 2026 08:00:00 -0400',
        'subject': 'Note',
        'body': 'Permission slips are due October 22.',
    }
    first = {'task': 'Permission slips', 'deadline': '2026-10-21',
             'description': '', 'gmail_id': 'ps1'}
    second = {'task': 'Permission slips', 'deadline': '2026-10-22',
              'description': '', 'gmail_id': 'ps2'}
    other = {'task': 'Return the release form', 'deadline': '2026-10-22',
             'description': '', 'gmail_id': 'ps2'}
    parsed = {'action_items': [first, second, other], 'events': []}
    _run(parsed, [school, teacher], day=D18)
    assert parsed['action_items'] == [first, second, other]
    assert first['deadline'] == '2026-10-21'
    assert second['deadline'] == '2026-10-22'

    told = dict(teacher, body=(
        'Permission slips due October 21 are now due October 22.'))
    early = {'task': 'Permission slips', 'deadline': '2026-10-21',
             'description': '', 'gmail_id': 'ps1'}
    late = {'task': 'Permission slips', 'deadline': '2026-10-22',
            'description': '', 'gmail_id': 'ps2'}
    parsed = {'action_items': [early, late], 'events': []}
    _run(parsed, [school, told], day=D18)
    assert parsed['action_items'] == [late]
    assert late['deadline'] == '2026-10-22'
    assert late['gmail_id'] == 'ps2'
    assert 'October 22' in told['body']

    monday = {
        'gmail_id': 'rl1', 'date': 'Mon, 05 Oct 2026 08:00:00 -0400',
        'subject': 'Reading', 'body': 'Reading log is due October 19.',
    }
    thursday = {
        'gmail_id': 'rl2', 'date': 'Wed, 07 Oct 2026 08:00:00 -0400',
        'subject': 'Reading', 'body': 'Reading log is due October 22.',
    }
    a = {'task': 'Reading log', 'deadline': '2026-10-19', 'gmail_id': 'rl1'}
    b = {'task': 'Reading log', 'deadline': '2026-10-22', 'gmail_id': 'rl2'}
    parsed = {'action_items': [a, b], 'events': []}
    _run(parsed, [monday, thursday], day=D18)
    assert parsed['action_items'] == [a, b]


def test_a_same_day_correction_is_not_applied_backward():
    # 9 a.m. says Oct 22. 3 p.m. says Oct 30. The row cites the 3 p.m.
    # email, so it stays on Oct 30. The other way around, the 3 p.m.
    # email wins and the row cites it. Two clocks we cannot order stay.
    link = _LINK
    morning = {
        'gmail_id': 'am', 'date': 'Fri, 16 Oct 2026 09:00:00 -0400',
        'subject': 'Unit 2 Test on Linear Equations',
        'body': ('Unit 2 Test on Linear Equations is due Oct 22. ' + link),
    }
    afternoon = {
        'gmail_id': 'pm', 'date': 'Fri, 16 Oct 2026 15:00:00 -0400',
        'subject': 'Assignment Due Date Changed',
        'body': ('Assignment Due Date Changed: Unit 2 Test on Linear '
                 'Equations due: Oct 30. ' + link),
    }
    cited_late = {'task': 'Complete Unit 2 Test on Linear Equations',
                  'deadline': '2026-10-30', 'gmail_id': 'pm'}
    parsed = {'action_items': [cited_late], 'events': []}
    _run(parsed, [morning, afternoon], day=D18)
    assert cited_late['deadline'] == '2026-10-30'
    assert cited_late['gmail_id'] == 'pm'

    cited_early = {'task': 'Complete Unit 2 Test on Linear Equations',
                   'deadline': '2026-10-22', 'gmail_id': 'am'}
    parsed = {'action_items': [cited_early], 'events': []}
    _run(parsed, [morning, afternoon], day=D18)
    assert cited_early['deadline'] == '2026-10-30'
    assert cited_early['gmail_id'] == 'pm'
    assert cited_early['_earlier_source_id'] == 'am'
    assert 'Oct 30' in afternoon['body']

    noon = dict(morning, date='Fri, 16 Oct 2026 12:00:00 -0400', gmail_id='n1')
    also = dict(afternoon, date='Fri, 16 Oct 2026 12:00:00 -0400',
                gmail_id='n2')
    tied = {'task': 'Complete Unit 2 Test on Linear Equations',
            'deadline': '2026-10-22', 'gmail_id': 'n1'}
    parsed = {'action_items': [tied], 'events': []}
    _run(parsed, [noon, also], day=D18)
    assert tied['deadline'] == '2026-10-22'
    assert tied['gmail_id'] == 'n1'


def test_october_18_19_never_adds_october_20():
    # Original issue 655. The email says October 18-19. The row must say
    # that range and must never mention October 20.
    row = _practice()
    _run({'events': [row], 'action_items': []}, [PRACTICE])
    assert row['date'] == '2026-10-18'
    assert row['end_date'] == '2026-10-19'
    blob = row['title'] + ' ' + row['description']
    assert 'Oct 18' in blob and 'Oct 19' in blob
    assert '20' not in blob


def test_a_class_list_through_mid_december_keeps_its_last_day():
    # Original issue 655. Class dates listed through mid-December keep
    # the last listed day. They are not cut back to November.
    row = _soccer()
    _run({'events': [row]}, [_soccer_email()])
    assert row['description'] == 'Every Sunday through Dec 13.'
    assert row['_series_last'] == '2026-12-13'
    assert 'Nov 8' not in row['description']
