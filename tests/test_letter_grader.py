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
