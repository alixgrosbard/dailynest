"""ONE RULE FOR EVERY KID TAG IN A DIGEST 2.0 LETTER.

Founder 2026-09-21, reading Meg Vlasto's Sunday letter delivered
2026-09-20 (Resend HTML): "why would school closed just be Eddie? We set
it so it is blank when unsure. She has 3 kids at the same school."

The rule, one pass over every row after every fold, whatever wrote the
pill -- the writer, a store-carried row, the published-calendar
injection, a checker relabel, or a fold survivor that inherited its
twin's name:

  * ONE kid's name only when THIS ROW'S own evidence names that kid: the
    name itself, a parent-typed nickname, a grade or division that fits
    exactly one registered kid, a parent-typed programme only one kid is
    signed up for, a school only one registered kid attends, or a
    published calendar that says who it is for.
  * Family, or all the kids' names, when the words say the whole
    household -- and a whole-school day at a school two registered kids
    attend is NEVER one kid.
  * Otherwise BLANK. Blank is the default and the safest; the one-brain
    renderer prints no pill at all for it.

Every row below with a wrong pill is a row that SHIPPED in that letter.
Every must-keep row is one that shipped correctly and has to survive.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od

# Meg's roster as the product knows it: three kids, one school.
MEG_KIDS = [
    {'name': 'Eddie', 'school': 'Ethical Culture Fieldston School',
     'current_grade': '7', 'class_identifier': '7E'},
    {'name': 'Louie', 'school': 'Ethical Culture Fieldston School',
     'current_grade': '1', 'class_identifier': '1T',
     'activities': 'Westside MMA, CPSC Soccer'},
    {'name': 'Charlie', 'school': 'Ethical Culture Fieldston School',
     'current_grade': '4'},
]


def _ev(title, kid, date='2026-09-21', **extra):
    row = {'title': title, 'date': date, 'child': kid, 'description': '',
           'source_email_id': 'g%s' % abs(hash(title)) }
    row.update(extra)
    return row


def _todo(task, kid, deadline='2026-09-21', **extra):
    row = {'task': task, 'deadline': deadline, 'child': kid,
           'description': '', 'source_email_id': 't%s' % abs(hash(task))}
    row.update(extra)
    return row


def _pills(parsed, key='events'):
    return [r.get('child') for r in parsed[key]]


def _run(events=None, actions=None, kids=None, today='2026-09-20'):
    parsed = {'events': list(events or []),
              'action_items': list(actions or [])}
    od.finalize_one_brain_letter(parsed, kids or MEG_KIDS, today)
    return parsed


# --- the anchor ------------------------------------------------------------

def test_yom_kippur_school_closed_is_never_one_kid():
    """The row Alix wrote in about. Three kids at that school, so a
    whole-school closure is the family's day, not Eddie's."""
    parsed = _run([_ev('Yom Kippur - school closed', 'Eddie',
                       location='Fieldston Middle',
                       description='Published school calendar')])
    assert _pills(parsed) == ['Family']


def test_indigenous_peoples_day_closure_is_never_one_kid():
    parsed = _run([_ev("Indigenous Peoples' Day - school closed", 'Eddie',
                       date='2026-10-12', location='Fieldston Middle')])
    assert _pills(parsed) == ['Family']


def test_a_published_calendar_audience_of_two_or_more_wins_the_fold():
    """The paraphrase fold picked the writer's row as survivor, so its
    Eddie pill rode out on top of a three-kid audience."""
    published = _ev('ECFS: Yom Kippur (school closed)', 'Family',
                    location='Ethical Culture Fieldston School',
                    school_calendar_key='ecfs',
                    _school_calendar=True, _school_calendar_kind='no_school',
                    _school_calendar_children=['Eddie', 'Louie', 'Charlie'],
                    source_email_id='cal1')
    writer = _ev('ECFS: Yom Kippur (school closed)', 'Eddie',
                 location='Ethical Culture Fieldston School',
                 source_email_id='cal1')
    parsed = _run([published, writer])
    assert len(parsed['events']) == 1
    assert parsed['events'][0]['child'] == 'Family'


def test_a_closure_at_a_school_only_some_siblings_attend_names_those_kids():
    kids = [{'name': 'Eddie', 'school': 'Fieldston Middle'},
            {'name': 'Louie', 'school': 'Fieldston Middle'},
            {'name': 'Charlie', 'school': 'Stephen Wise Free School'}]
    parsed = _run([_ev('Yom Kippur - school closed', 'Eddie',
                       location='Fieldston Middle')], kids=kids)
    assert _pills(parsed) == ['Eddie,Louie']


# --- must keep: the row's own evidence names the kid -----------------------

def test_a_row_that_names_the_kid_keeps_the_pill():
    parsed = _run([
        _ev("Send Eddie in athletic shoes for Green Chimneys", 'Eddie',
            date='2026-09-28'),
        _ev('Fieldston Middle: 7th Grade Green Chimneys trip', 'Eddie',
            date='2026-09-28',
            description="each 7th grader attends one of the two days and "
                        "Eddie's assigned day is not specified"),
        _ev("Send Charlie's evaluation report to Mica McGriggs", 'Charlie'),
    ])
    assert _pills(parsed) == ['Eddie', 'Eddie', 'Charlie']


def test_a_grade_that_fits_exactly_one_kid_keeps_the_pill():
    parsed = _run([
        _ev('Watch for 1st grade Open School Night childcare RSVP', 'Louie',
            date='2026-09-25'),
        _ev('Ethical Culture: 1st Grade Open School Night', 'Louie',
            date='2026-10-01'),
    ])
    assert _pills(parsed) == ['Louie', 'Louie']


def test_a_parent_typed_programme_only_one_kid_does_keeps_the_pill():
    """Her own activity mail names the programme, not the child."""
    parsed = _run([
        _ev('Westside MMA: Little Champs BBT try-out', 'Louie',
            date='2026-09-22',
            description='Try-out with Ms. Sherise for the invitation-only '
                        'advanced Little Champs program.'),
        _ev('CPSC Soccer: vs. 4v4 Festival', 'Louie', date='2026-10-03'),
    ])
    assert _pills(parsed) == ['Louie', 'Louie']


def test_a_class_code_only_one_kid_is_in_keeps_the_pill():
    parsed = _run(actions=[
        _todo('Fill out 1T permanent dismissal plan if not already done',
              'Louie'),
        _todo('Send in a 1T family photo to hang on the wall', 'Louie'),
    ])
    assert _pills(parsed, 'action_items') == ['Louie', 'Louie']


def test_the_sender_subject_is_the_rows_own_evidence():
    parsed = _run([
        _ev('Leadership tryout', 'Charlie', date='2026-09-23',
            source_subject="Charlie's Westside MMA Leadership invitation"),
    ])
    assert _pills(parsed) == ['Charlie']


def test_a_school_only_one_registered_kid_attends_keeps_the_pill():
    kids = [{'name': 'Ana', 'school': 'PS 41'}, {'name': 'Ben', 'school': 'PS 41'},
            {'name': 'Cal', 'school': 'Riverside Day School'}]
    parsed = _run([_ev('No school - Rosh Hashanah', 'Cal', date='2026-09-23',
                       location='Riverside Day School')], kids=kids)
    assert _pills(parsed) == ['Cal']


def test_a_published_calendar_for_one_kid_keeps_that_kid():
    kids = [{'name': 'Ana', 'school': 'PS 41'},
            {'name': 'Cal', 'school': 'Riverside Day School'}]
    parsed = _run([_ev('Riverside: Staff development day', 'Cal',
                       date='2026-09-23',
                       school_calendar_key='riverside-day-school',
                       _school_calendar=True,
                       _school_calendar_children=['Cal'])], kids=kids)
    assert _pills(parsed) == ['Cal']


# --- must blank: a name nothing on the row proves ---------------------------

def test_an_unevidenced_name_goes_blank():
    """Every one of these shipped with a pill the row could not prove."""
    parsed = _run([
        _ev('SWFS: Yom Kippur Children and Parents Torah Service', 'Charlie',
            description='Family services followed by kid activities.'),
        _ev("SWFS: Harvey's Sunday Hebrew class", 'Charlie',
            date='2026-09-27'),
        _ev("Ethan's 7th birthday party", 'Louie', date='2026-10-04'),
    ])
    assert _pills(parsed) == ['Unknown', 'Unknown', 'Unknown']


def test_an_unevidenced_todo_goes_blank_too():
    parsed = _run(actions=[
        _todo('Watch for Open School Night class schedule email', 'Eddie',
              deadline='2026-09-22'),
        _todo('Bring a device with headphones for Wednesday Hebrew', 'Eddie',
              deadline='2026-09-23'),
        _todo("RSVP to Ethan's 7th birthday party", 'Louie',
              deadline='2026-10-04'),
    ])
    assert _pills(parsed, 'action_items') == ['Unknown'] * 3


def test_family_stays_only_when_the_words_say_the_whole_household():
    parsed = _run([
        _ev('SWFS: Family Kol Nidre', 'Family', date='2026-09-20',
            description='Charlie helps lead Barchu and Eddie the Shema; '
                        'bring prayer books.'),
        _ev('Hebrew class', 'Family', date='2026-09-23'),
    ])
    assert _pills(parsed) == ['Family', 'Unknown']


def test_a_store_carried_row_gets_the_same_rule():
    """Yesterday's pill is not evidence. The row's own words are."""
    parsed = _run([
        _ev('Read the Fieldston Middle football parent letter', 'Eddie',
            date=None, _from_store=True),
    ])
    assert _pills(parsed) == ['Unknown']


# --- never touched ----------------------------------------------------------

def test_a_hand_checked_row_is_never_retagged():
    parsed = _run([_ev('Yom Kippur - school closed', 'Eddie',
                       location='Fieldston Middle',
                       source_sender='admin manual add')])
    assert _pills(parsed) == ['Eddie']


def test_a_parents_own_retag_is_never_overwritten():
    parsed = _run([_ev("Ethan's 7th birthday party", 'Louie',
                       date='2026-10-04', kid_write_source='user')])
    assert _pills(parsed) == ['Louie']


def test_a_grade_scoped_closure_is_not_school_wide():
    """"Kindergarten closed Friday" is one division's day, and the grade
    is exactly how the writer should read the kid."""
    kids = [{'name': 'Ana', 'school': 'PS 41', 'current_grade': 'K'},
            {'name': 'Ben', 'school': 'PS 41', 'current_grade': '4'}]
    parsed = _run([_ev('Kindergarten closed Friday for screening', 'Ana',
                       date='2026-09-25')], kids=kids)
    assert _pills(parsed) == ['Ana']


def test_a_blank_row_is_left_blank_and_never_filled():
    parsed = _run([
        _ev('ECFS Homecoming 2026', '', date='2026-09-26'),
        _ev("Aiden's 10th birthday party", 'Unknown', date='2026-09-27'),
    ])
    assert _pills(parsed) == ['Unknown', 'Unknown']


# --- the rule is idempotent, so it can run at both seams ------------------

def test_running_the_audit_twice_changes_nothing_the_second_time():
    """It runs again after the finalizer, for the rows the empty-letter
    store fill and the opening letters' second read add."""
    parsed = {'events': [_ev("Ethan's 7th birthday party", 'Louie',
                             date='2026-10-04'),
                         _ev("Send Charlie's evaluation report", 'Charlie')],
              'action_items': []}
    od.finalize_one_brain_letter(parsed, MEG_KIDS, '2026-09-20')
    first = _pills(parsed)
    od._one_brain_audit_kid_pills(parsed, MEG_KIDS)
    assert _pills(parsed) == first == ['Unknown', 'Charlie']


def test_a_blanked_pill_still_finds_its_own_stored_twin():
    """The pill is a claim; store identity is a different question. A
    blanked pill must not cost the row its real See email link."""
    row = _ev('Pizza in the Park', 'Alex', date='2026-09-18')
    parsed = {'events': [row], 'action_items': []}
    od.finalize_one_brain_letter(parsed, [{'name': 'Alex'}], '2026-09-18')
    assert parsed['events'][0]['child'] == 'Unknown'
    od.attach_source_from_store(parsed, open_events=[{
        'event_id': 'stored-1', 'title': 'Pizza in the Park',
        'start_time': '2026-09-18', 'child_name': 'Alex',
        'source_email_id': 'original', 'source_subject': 'Family calendar'}])
    assert parsed['events'][0].get('source_email_id') == 'original'


# --- the same rule at the pixels ------------------------------------------

def _renderer(kids):
    import digest_sender as ds
    s = ds.DigestSender.__new__(ds.DigestSender)
    s._is_oneshot_render = lambda: True
    s._is_refresh = lambda: False
    s._is_new_variant = lambda: False
    s._render_children = lambda: kids
    s._general_school_children = lambda: []
    s._v2_log_pill_decision = lambda *a, **k: None
    return s


def _printed(s, row):
    import re
    pill, _ = s._v2_resolve_pill(dict(row), row.get('title') or row.get('task'))
    html = s._v2_kid_pill(pill) if pill else ''
    return [t for t in re.sub(r'<[^>]+>', '|', html).split('|') if t.strip()]


def test_renderer_refuses_an_unproved_pill_whatever_path_it_came_by():
    """The pipeline never saw this row (a re-injection net, say). The
    printed pill still obeys the rule."""
    s = _renderer(MEG_KIDS)
    assert _printed(s, _ev("Ethan's 7th birthday party", 'Louie',
                           date='2026-10-04')) == []
    assert _printed(s, _ev('SWFS: Yom Kippur Children and Parents Torah '
                           'Service', 'Charlie')) == []


def test_renderer_keeps_a_proved_pill_and_prints_the_family():
    s = _renderer(MEG_KIDS)
    assert _printed(s, _ev("Send Charlie's evaluation report", 'Charlie')) == ['Charlie']
    assert _printed(s, _ev('Ethical Culture: 1st Grade Open School Night',
                           'Louie', date='2026-10-01')) == ['Louie']
    assert _printed(s, _ev('Yom Kippur - school closed', 'Eddie',
                           location='Fieldston Middle')) == ['Family']
    kol = _ev('SWFS: Family Kol Nidre', 'Family',
              description='Charlie helps lead Barchu and Eddie the Shema')
    assert _printed(s, kol) == ['Family']


def test_renderer_prints_two_chips_for_two_siblings_at_the_closed_school():
    kids = [{'name': 'Eddie', 'school': 'Fieldston Middle'},
            {'name': 'Louie', 'school': 'Fieldston Middle'},
            {'name': 'Charlie', 'school': 'Stephen Wise Free School'}]
    s = _renderer(kids)
    chips = _printed(s, _ev('Yom Kippur - school closed', 'Eddie',
                            location='Fieldston Middle'))
    assert [c for c in chips if c.strip() not in ('·',)] == ['Eddie', 'Louie']


def test_renderer_never_fills_a_blank():
    s = _renderer(MEG_KIDS)
    assert _printed(s, _ev('ECFS Homecoming 2026', '', date='2026-09-26')) == []


def test_homecoming_is_the_whole_school_not_the_kid_whose_class_note_mentioned_it():
    """Meg, delivered 2026-09-22: "ECFS Homecoming" tagged Charlie because
    the detail said "from the 4S weekly announcements" and 4S is his class
    code. Homecoming is everyone's day."""
    parsed = _run([_ev('ECFS Homecoming', 'Charlie', date='2026-09-26',
                       location='Ethical Culture Fieldston School',
                       description='RSVP from the 4S weekly announcements.')])
    assert _pills(parsed) == ['Family']
