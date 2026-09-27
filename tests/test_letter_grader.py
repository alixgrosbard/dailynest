"""The mechanical report card catches the defect classes actually seen in
shipped letters on 2026-08-25. Each test reproduces one real miss in the
real markup shapes `digest_sender` emits."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from letter_grader import grade_letter, parse_letter  # noqa: E402

FIXTURE = os.path.join(
    os.path.dirname(__file__), 'fixtures', 'oneshot_2026_08_14', 'alix_7am.html'
)


def _row(title, pill=None):
    pill_html = ''
    if pill:
        pill_html = (
            '<table role="presentation"><tr><td></td><td>'
            f'<span style="display:inline-block;background:#DCE7FB;color:#3565C7;'
            f'font-size:11px;border-radius:100px;padding:3px 11px;">{pill}</span>'
            '</td></tr></table>'
        )
    return (
        pill_html +
        '<div style="font-family:\'Fraunces\',Georgia,serif;font-size:18px;'
        f'line-height:1.3;color:#1a1a1f;font-weight:400;letter-spacing:0;">{title}</div>'
    )


def _letter(rows_html, preheader='Good evening, Alix', undated=(), eyebrows=('Tomorrow',)):
    undated_html = ''.join(
        '<div style="font-family:Nunito,sans-serif;font-size:14px;color:#2A2A33;'
        f'line-height:1.5;">{t}  <a href="#">See email</a></div>'
        for t in undated
    )
    eyebrow_html = ''.join(
        f'<!--dn-eyebrow--><div style="font-size:12px;">{e}</div>' for e in eyebrows
    )
    return (
        '<html><body>'
        f'<div style="display:none;overflow:hidden;">{preheader}</div>'
        f'{eyebrow_html}{rows_html}{undated_html}'
        '</body></html>'
    )


# --- parsing -----------------------------------------------------------

def test_parse_extracts_rows_pills_preheader():
    html = _letter(_row('MAP Math Test', 'Bodie'), preheader='MAP Math Test tomorrow')
    p = parse_letter(html)
    assert p['rows'][0]['title'] == 'MAP Math Test'
    assert p['rows'][0]['pills'] == ['Bodie']
    assert p['preheader'] == 'MAP Math Test tomorrow'


def test_real_fixture_parses_and_grades():
    with open(FIXTURE, encoding='utf-8') as f:
        html = f.read()
    result = grade_letter('Coming up: Reply to Shana Fri + 9 more', html)
    assert result['rows'] >= 5
    # The format-bar letter must not trip the honesty checks.
    assert not [
        f for f in result['findings']
        if f['check'] in ('subject_matches_body', 'preheader_matches_body')
    ]


# --- subject honesty (Meg: subject said today, body said tomorrow) -----

def test_subject_naming_ghost_item_fails():
    html = _letter(_row('Spirit Day on Friday', 'Ruby'))
    r = grade_letter('Today: Occupational therapy evaluation + 3 more', html)
    assert any(f['check'] == 'subject_matches_body' for f in r['findings'])


def test_subject_matching_body_passes():
    html = _letter(_row('MAP Math Test', 'Bodie'))
    r = grade_letter('Tomorrow: MAP Math Test + 10 more', html)
    assert not any(f['check'] == 'subject_matches_body' for f in r['findings'])


# --- preheader honesty (Heather: webinar in preheader, not in body) ----

def test_preheader_naming_ghost_item_fails():
    html = _letter(
        _row('Biochemistry Unit Test', 'Family'),
        preheader='Empowerly Webinar: Stand Out, Fall Projects &amp; Internships',
    )
    r = grade_letter('Tomorrow: Biochemistry Unit Test + 2 more', html)
    assert any(f['check'] == 'preheader_matches_body' for f in r['findings'])


def test_greeting_preheader_is_fine():
    html = _letter(_row('MAP Math Test', 'Bodie'), preheader='Good evening, Sarah')
    r = grade_letter('Tomorrow: MAP Math Test', html)
    assert not any(f['check'] == 'preheader_matches_body' for f in r['findings'])


# --- duplicates (Sarah: homework as both to-do and event) --------------

def test_same_item_as_todo_and_event_fails():
    html = _letter(
        _row('Ensure Bodie completes the Unit 1 Latitude and Longitude '
             'Practice assignment in World Cultures', 'Bodie')
        + _row('Unit 1 Latitude and Longitude Practice Due')
    )
    r = grade_letter('Tomorrow: MAP Math Test', html)
    assert any(f['check'] == 'duplicate_rows' for f in r['findings'])


def test_shared_school_year_is_not_a_duplicate():
    # Real false-positive shape from Samantha's Aug 25 letter: every fall
    # title carries "2026-2027", which must not make two programs twins.
    html = _letter(
        _row('Chess Max Academy 2026-2027 Fall/Winter Semester Begins')
        + _row('ECFS Fall 2026-2027 School Year Begins')
    )
    r = grade_letter('x', html)
    assert not any(f['check'] == 'duplicate_rows' for f in r['findings'])


def test_distinct_items_do_not_collide():
    html = _letter(
        _row('Register Brooks for GSGA Junior Tour tournaments', 'Brooks')
        + _row('Pay outstanding Heritage Library fines totaling $65', 'Anna Blair')
    )
    r = grade_letter('x', html)
    assert not any(f['check'] == 'duplicate_rows' for f in r['findings'])


# --- date contradiction (Heather: Spirit Night dated AND undated) ------

def test_dated_row_also_in_date_to_confirm_fails():
    html = _letter(
        _row("Spirit Night at Willy's Mexicana Grill", 'Family'),
        undated=["Spirit Night at Willy's Mexicana Grill"],
    )
    r = grade_letter('x', html)
    assert any(f['check'] == 'date_contradiction' for f in r['findings'])


# --- wrong kid (Becky: SAT / internship pilled on the four-year-old) ---

def test_row_naming_other_registered_kid_fails():
    html = _letter(_row("Register Charlie for the fall clinic", 'Millie'))
    r = grade_letter('x', html, roster=['Millie', 'Charlie'])
    assert any(f['check'] == 'wrong_kid_pill' for f in r['findings'])


def test_row_naming_its_own_kid_passes():
    html = _letter(_row("Register Charlie for the fall clinic", 'Charlie'))
    r = grade_letter('x', html, roster=['Millie', 'Charlie'])
    assert not any(f['check'] == 'wrong_kid_pill' for f in r['findings'])


def test_family_pill_never_flagged():
    html = _letter(_row("Order Charlie's school photos", 'Family'))
    r = grade_letter('x', html, roster=['Millie', 'Charlie'])
    assert not any(f['check'] == 'wrong_kid_pill' for f in r['findings'])


# --- truncation ---------------------------------------------------------

def test_title_ending_mid_thought_warns():
    html = _letter(_row('Register Brooks for the tournament and...', 'Brooks'))
    r = grade_letter('x', html)
    assert any(f['check'] == 'truncated_titles' for f in r['findings'])


def test_complete_title_does_not_warn():
    html = _letter(_row('Register Brooks for the tournament', 'Brooks'))
    r = grade_letter('x', html)
    assert not any(f['check'] == 'truncated_titles' for f in r['findings'])


# --- adult / sales leaking through (Heather, 2026-08-25) ---------------

def _detail(text):
    return ('<div style="font-family:Nunito,-apple-system,sans-serif;'
            f'font-size:13px;line-height:1.45;color:#6b6b73;">{text}</div>')


def _bullets(items):
    lis = ''.join(f'<li>{i}</li>' for i in items)
    return ('<ul style="font-family:Nunito,-apple-system,sans-serif;'
            f'font-size:13px;line-height:1.45;color:#6b6b73;">{lis}</ul>')


def test_college_consulting_webinar_in_preview_line_fails():
    html = _letter(
        _row('Biochemistry Unit Test', 'Family'),
        preheader='Empowerly Webinar: Stand Out, Fall Projects &amp; Internships',
    )
    r = grade_letter('Tomorrow: Biochemistry Unit Test', html)
    adult = [f for f in r['findings'] if f['check'] == 'adult_content']
    assert adult and 'preview line' in adult[0]['detail']


def test_grown_up_row_fails():
    html = _letter(_row('United: Newark to Bozeman flights'))
    r = grade_letter('x', html)
    assert any(f['check'] == 'adult_content' and f['severity'] == 'fail'
               for f in r['findings'])


def test_donation_ask_warns_not_fails():
    html = _letter(_row('Join Cambridge Athletic Association as a family '
                        'member to support Cambridge sports programs'))
    r = grade_letter('x', html)
    sales = [f for f in r['findings'] if f['check'] == 'sales_ask']
    assert sales and sales[0]['severity'] == 'warn'


def test_money_a_parent_really_owes_is_not_a_sales_ask():
    html = _letter(
        _row("Pay outstanding Heritage Library fines totaling $65.00")
        + _row('Pay outstanding balance to Elite U for camp transfer')
        + _row('Complete Presto Registration and required band forms')
    )
    r = grade_letter('x', html)
    assert not [f for f in r['findings']
                if f['check'] in ('sales_ask', 'adult_content')]


# --- context bullets: helpful and not repetitive -----------------------

def test_bullet_that_just_repeats_the_title_warns():
    html = _letter(_row('Spirit Night at Willy&#x27;s Mexicana Grill')
                   + _detail("Spirit Night at Willy's Mexicana Grill"))
    r = grade_letter('x', html)
    assert any(f['check'] == 'bullet_repeats_title' for f in r['findings'])


def test_two_bullets_saying_the_same_thing_warn():
    html = _letter(_row('Welcome Picnic') + _bullets([
        'Tuesday September 8, 5-6:30pm',
        'Picnic on Tuesday September 8 from 5 to 6:30pm',
    ]))
    r = grade_letter('x', html)
    assert any(f['check'] == 'bullets_repeat_each_other'
               for f in r['findings'])


def test_good_bullets_are_left_alone():
    html = _letter(_row('Welcome Picnic') + _bullets([
        'Tuesday September 8, 5-6:30pm',
        'Sheep Meadow',
        'Pre-K and Kindergarten families',
    ]))
    r = grade_letter('x', html)
    assert not [f for f in r['findings']
                if f['check'].startswith('bullet')]


def test_row_that_argues_with_itself_fails():
    # Venditti 2026-08-25: spelling test in the title, math test below.
    html = _letter(
        _row("Ms. Olvera&#x27;s Class, First Practice Spelling Test")
        + _detail('First math test for Ms. Olvera&#x27;s second grade class '
                  'on August 26.')
    )
    r = grade_letter('x', html)
    assert any(f['check'] == 'row_contradicts_itself' for f in r['findings'])


def test_same_subject_in_title_and_detail_is_fine():
    html = _letter(_row('Unit 1 Math Test')
                   + _detail('Math test covering integer operations.'))
    r = grade_letter('x', html)
    assert not any(f['check'] == 'row_contradicts_itself'
                   for f in r['findings'])


# --- duplicate precision: the 2026-08-26 false alarms ------------------
# The first real report card cried duplicate 14 times on one letter. With
# repairs switched on, those folds would have HIDDEN real school events
# and merged two kids' registrations. Each case below is from that card.

def test_two_events_at_the_same_school_are_not_twins():
    html = _letter(
        _row('Ethical Culture Fieldston School: Pre-K Orientation for Parents')
        + _row('Ethical Culture Fieldston School: First day of school')
    )
    r = grade_letter('x', html)
    assert not any(f['check'] == 'duplicate_rows' for f in r['findings'])


def test_a_long_shared_school_prefix_cannot_create_a_twin():
    html = _letter(
        _row('Ethical Culture Fieldston School: Pre-K Transition, Whole '
             'Group 8:45 am')
        + _row('Ethical Culture Fieldston School: Fall After School '
               'Programming Begins')
    )
    r = grade_letter('x', html)
    assert not any(f['check'] == 'duplicate_rows' for f in r['findings'])


def test_the_same_task_for_two_different_kids_is_two_rows():
    html = _letter(
        _row('Complete Imagine Swimming registration for Sam: log into '
             'the Parent Portal to access forms', 'Sam')
        + _row('Complete Imagine Swimming registration for Caroline: log '
               'into the Parent Portal to access forms', 'Caroline')
    )
    r = grade_letter('x', html, roster=['Sam', 'Caroline'])
    assert not any(f['check'] == 'duplicate_rows' for f in r['findings'])


def test_the_real_twins_still_get_caught():
    # Andrea's skating form, and an exact repeat from Allison's letter.
    html = _letter(
        _row('Submit Ees Pe skating permission form for Keza', 'Keza')
        + _row('Ees Pe Skating Permission Form deadline, Keza', 'Keza')
    )
    r = grade_letter('x', html, roster=['Keza'])
    assert any(f['check'] == 'duplicate_rows' for f in r['findings'])

    same = _letter(
        _row('Complete Awana 2026-2027 Attendee Info Form online')
        + _row('Complete Awana 2026-2027 Attendee Info Form online')
    )
    r2 = grade_letter('x', same)
    assert any(f['check'] == 'duplicate_rows' for f in r2['findings'])


def test_a_short_title_is_never_stripped_to_nothing():
    html = _letter(_row('Picture Day') + _row('Picture Day'))
    r = grade_letter('x', html)
    assert any(f['check'] == 'duplicate_rows' for f in r['findings'])


# --- rows carry their stored identity so a repair can act -------------

def test_rows_carry_kind_and_id_from_their_own_links():
    html = _letter(
        _row('Submit the form')
        + '<a href="https://dailynest.io/track?u=abc&kind=action&id='
          '4cd33ffe-1111-2222-3333-444455556666&aff=dismiss">Hide</a>'
    )
    p = parse_letter(html)
    assert p['rows'][0]['kind'] == 'action'
    assert p['rows'][0]['id'] == '4cd33ffe-1111-2222-3333-444455556666'


def test_two_different_camps_sharing_a_phrase_are_not_twins():
    html = _letter(
        _row('Endless Summer Camp: last day')
        + _row('Central Synagogue Summer Camp Session 13: last day')
    )
    r = grade_letter('x', html)
    assert not any(f['check'] == 'duplicate_rows' for f in r['findings'])


def test_only_a_certain_twin_is_marked_confident():
    # One title's words entirely inside the other: certain.
    sure = _letter(
        _row('Ensure Bodie completes the Unit 1 Latitude and Longitude '
             'Practice assignment in World Cultures')
        + _row('Unit 1 Latitude and Longitude Practice'))
    got = [f for f in grade_letter('x', sure)['findings']
           if f['check'] == 'duplicate_rows']
    assert got and got[0]['confident'] is True

    # Overlapping but each side carries its own facts: report only.
    loose = _letter(
        _row('Complete any rain-date make-ups')
        + _row('Complete any rain-date make-ups by Aug 28 deadline'))
    got2 = [f for f in grade_letter('x', loose)['findings']
            if f['check'] == 'duplicate_rows']
    assert got2 and got2[0]['confident'] is True  # subset: still certain

    partial = _letter(
        _row('Confirm USCF membership before chess camp')
        + _row('USCF membership deadline before chess camp signup week'))
    got3 = [f for f in grade_letter('x', partial)['findings']
            if f['check'] == 'duplicate_rows']
    assert got3 and got3[0]['confident'] is False


# --- what the harness could not see on 2026-08-26 ----------------------

def test_a_preheader_quoting_a_row_is_not_a_ghost():
    """The grey preview line usually repeats the top row word for word.
    Cutting the preheader's WORDS out of the body cut the real row too,
    so four of nine letters that morning were reported as promising
    something they showed."""
    html = _letter(_row('2nd week in Awana'),
                   preheader='2nd week in Awana')
    got = [f for f in grade_letter('Today: 2nd week in Awana', html)
           ['findings'] if f['check'] == 'preheader_matches_body']
    assert got == []


def test_a_preheader_naming_something_absent_still_fails():
    html = _letter(_row('2nd week in Awana'),
                   preheader='Second Day of School, walk-in still allowed')
    got = [f for f in grade_letter('x', html)['findings']
           if f['check'] == 'preheader_matches_body']
    assert len(got) == 1


def test_the_kid_pill_is_read_from_the_right_of_the_title():
    """Live 2.0 markup puts the pill in the cell to the RIGHT of the
    title, so reading only backwards attached the previous row's kid to
    this row — and the wrong-kid check never once fired on a real
    letter."""
    html = _letter(
        '<div style="font-family:\'Fraunces\',Georgia,serif;font-size:17px;'
        'line-height:1.35;color:#1a1a1f;">Skating form for Keza</div>'
        '<span style="display:inline-block;background:#DCE7FB;'
        'border-radius:100px;padding:3px 11px;">Zoe</span>')
    parsed = parse_letter(html)
    assert parsed['rows'][0]['pills'] == ['Zoe']
    got = [f for f in grade_letter('x', html, roster=['Keza', 'Zoe'])
           ['findings'] if f['check'] == 'wrong_kid_pill']
    assert len(got) == 1


def test_kid_separator_class_is_not_mistaken_for_a_kid_pill():
    html = _letter(
        '<div class="dn-row-title">Picture retake day</div>'
        '<span class="dn-kid-sep">|</span>')

    parsed = parse_letter(html)

    assert parsed['rows'][0]['pills'] == []


def test_a_row_naming_both_kids_and_pilled_one_is_not_a_mislabel():
    """'Basketball Camp (Charles) & Multi Sports Camp (Luca) ends'
    pilled Charles is a row about both, not a wrong kid. Blanking that
    pill would throw away something true."""
    html = _letter(
        '<div style="font-family:\'Fraunces\',Georgia,serif;font-size:17px;'
        'line-height:1.35;color:#1a1a1f;">Camp (Charles) and Camp (Luca) '
        'ends</div>'
        '<span style="display:inline-block;background:#DCE7FB;'
        'border-radius:100px;padding:3px 11px;">Charles</span>')
    got = [f for f in grade_letter('x', html, roster=['Charles', 'Luca'])
           ['findings'] if f['check'] == 'wrong_kid_pill']
    assert got == []


def test_one_saved_row_printed_twice_is_caught():
    """Allison Hamilton, 2026-08-26: '2nd week in Awana' and 'FBC Awana:
    Cubbies week 2' are one stored event rendered as two rows. The
    wording is too different for the duplicate check; the id is not a
    judgement call."""
    same = '11111111-1111-1111-1111-111111111111'
    html = _letter(
        _row('2nd week in Awana') + f'<a href="/event/{same}">x</a>'
        + _row('FBC Awana: Cubbies week 2') + f'<a href="/event/{same}">x</a>')
    got = [f for f in grade_letter('x', html)['findings']
           if f['check'] == 'repeat_row_id']
    assert len(got) == 1
    assert 'fold' not in got[0], (
        'both copies are one saved row: hiding it would take the real '
        'event with it')


def test_two_different_rows_are_not_a_repeat():
    html = _letter(
        _row('Picture day') + '<a href="/event/11111111-1111-1111-1111-'
                              '111111111111">x</a>'
        + _row('Spirit week') + '<a href="/event/22222222-2222-2222-2222-'
                                '222222222222">x</a>')
    got = [f for f in grade_letter('x', html)['findings']
           if f['check'] == 'repeat_row_id']
    assert got == []


def test_stylesheet_text_in_a_title_is_caught():
    """Allison Hamilton got a to-do that read 'border-radius:
    background- RSVP now'."""
    html = _letter(_row('border-radius: background- RSVP now'))
    got = [f for f in grade_letter('x', html)['findings']
           if f['check'] == 'broken_title']
    assert len(got) == 1 and got[0]['severity'] == 'fail'


def test_an_ordinary_title_is_not_called_broken():
    html = _letter(_row('Return media center books')
                   + _row('Pick up the leotard from the ADA office'))
    got = [f for f in grade_letter('x', html)['findings']
           if f['check'] == 'broken_title']
    assert got == []


# --- markup leaking into a row title (2026-08-27 held 7am letters) ---
# Two of seven families shipped a to-do whose TITLE was HTML/CSS. No
# content filter can rescue that; it is the writer reading style and
# image attributes as content. Narrow needles: every one only ever
# appears in markup, never in a sentence a school sends.

def _markup_rows(*titles):
    return {'rows': [{'title': t} for t in titles]}


def test_flags_the_two_real_markup_leaks():
    import letter_grader as lg
    russo = ('jpg" alt="DRESSES For Every Rsvp" width="134" '
             'style="display:block; height:auto')
    allison = 'border-radius: background- RSVP now'
    out = lg.check_markup_in_title(_markup_rows(russo, allison))
    assert len(out) == 2
    assert all(f['severity'] == 'fail' for f in out)
    assert all(f['check'] == 'markup_in_title' for f in out)


def test_real_titles_that_merely_sound_like_markup_are_clean():
    """A background CHECK is not `background-`; $200 is not 200px."""
    import letter_grader as lg
    assert lg.check_markup_in_title(_markup_rows(
        'Complete chaperone background check',
        'Pay $200 volunteer DIBS requirement',
        "Submit Oliver's health form",
        'Picture day — wear uniform',
        'Register for the UFA Arsenal spring-break trip',
    )) == []


def test_markup_check_is_wired_into_grade_letter():
    """A check nobody calls is a check nobody has."""
    import letter_grader as lg
    src = lg.grade_letter.__doc__ or ''
    assert 'mechanical' in src
    import inspect
    assert 'check_markup_in_title' in inspect.getsource(lg.grade_letter)


# --- a letter that was never built must not grade as clean ---
# 2026-08-27: the held-letter run saved a 200-byte artifact reading
# "Preview failed: Expecting value: line 1 column 1" for emily.silnicki,
# and grade_letter returned fails=0 warns=0 — a perfect scorecard for a
# letter that does not exist. Same shape as the [check-evidence] counter
# that only logged on a cap and the check outage that returned an empty
# flag list: absence reading as success.

FAILED_BUILD = (
    '<!-- subject: [2.0 preview failed - x] -->\n'
    '<pre>Preview failed: Expecting value: line 1 column 1 (char 0)</pre>'
)


def test_a_failed_build_is_a_fail_not_a_clean_letter():
    import letter_grader as lg
    g = lg.grade_letter('', FAILED_BUILD)
    assert g['fails'] == 1
    assert g['findings'][0]['check'] == 'letter_not_built'
    assert 'not a clean result' in g['findings'][0]['detail']


def test_an_empty_body_is_also_not_clean():
    import letter_grader as lg
    g = lg.grade_letter('', '<html><body></body></html>')
    assert g['fails'] == 1
    assert g['findings'][0]['check'] == 'letter_not_built'


def test_a_real_letter_still_grades_normally():
    """The guard must not swallow real grading."""
    import letter_grader as lg
    body = (_row('Picture day') + '<a href="#">x</a>'
            + _row('Spirit week') + '<a href="#">y</a>')
    g = lg.grade_letter('', body)
    assert g['rows'] == 2
    assert not any(f['check'] == 'letter_not_built' for f in g['findings'])
