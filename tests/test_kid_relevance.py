"""The inverted test: can this row be traced to one of THIS family's kids?

Anchor (Ashley Deitch, live letter 2026-08-26 08:17 ET): the subject line,
the Gmail preview line and the whole top of Today were two NYC Parks ADULT
volunteer stewardship shifts, on an account whose kids are Cody, Oliver and
Teddy. Every filter in the letter is a blocklist of grown-up phrases, and
nobody had ever typed "volunteer shift".

Two halves, and the SECOND is the one that matters. Demoting adult noise is
easy; the risk is a blunt version eating a real row. So the keep half here
carries every case the founder named as a must-keep, plus the fail-toward-
keeping guarantees (no roster, thin text, an error) as tests rather than
comments.

No mocks of the thing under test: the DB-touching helper gets a real SQLite
Database with real children / detected-camp / watched-sender rows, and the
letter assertions run against real rendered HTML and a real subject line.
"""
import copy
import os
import shutil
import sys
import tempfile
from datetime import datetime
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import kid_relevance                                      # noqa: E402
import oneshot_digest                                     # noqa: E402
from database import Database                             # noqa: E402
from digest_sender import DigestSender                    # noqa: E402


ASHLEY_KIDS = [
    {'name': 'Cody', 'school': 'Riverdale Country School', 'grade': 5},
    {'name': 'Oliver', 'school': 'Riverdale Country School', 'grade': 2},
    {'name': 'Teddy', 'grade': -1},
]


def _world(children=None, **kw):
    return kid_relevance.build_kid_world(
        ASHLEY_KIDS if children is None else children, **kw)


def _traced(title, world=None, **row):
    row = dict(row)
    row['title'] = title
    kind, reason = kid_relevance.trace(row, world or _world())
    return kind, reason


# ---------------------------------------------------------------------------
# Half one: rows that must come off the top
# ---------------------------------------------------------------------------

MUST_DEMOTE = [
    # The anchor. Neither phrase appears in any hand-typed adult list.
    'Volunteer shift: Forest Restoration Team at Van Cortlandt Park',
    'NYC Parks stewardship opportunity for adult volunteers this Saturday',
    # Hiring help is the parent's own errand, not childcare.
    'Interview the nanny candidate Tuesday at 4pm',
    'Check references for the au pair applicant',
    # Airline itineraries and grown-up professional events.
    'United: Newark to Bozeman flights',
    'Business Networking Luncheon at the Harvard Club',
    'Rent the Runway UPS Home Pickup',
    'Jeep inspection due before the end of the month',
    # Adult civic / electoral.
    'Submit candidate nomination paperwork for City Council before the '
    'extended deadline',
    'Vote in the primary election on Tuesday',
]


def test_rows_with_no_trace_to_a_kid_are_flagged():
    for title in MUST_DEMOTE:
        kind, reason = _traced(title)
        assert kind is None, f'{title!r} traced as {kind} ({reason})'


# ---------------------------------------------------------------------------
# Half two: the rows a blunt version breaks
# ---------------------------------------------------------------------------

MUST_KEEP = [
    # A faculty/staff-only day names no kid and no kid attends, but it
    # means NO SCHOOL, so it is childcare news. A previous worker refused
    # to hide these; this must not undo that.
    'Faculty Professional Day - No School',
    'Staff development day, school closed Friday',
    # School-wide dates trace via the school, with no kid named.
    'Riverdale: first day of school',
    'Picture Day for all students next Wednesday',
    'Back to School Night for parents',
    # A parent's own errand done FOR a kid.
    'Buy cleats before Saturday practice',
    'Set up the parent portal account',
    'Pay the overdue library fine',
    'Sign and return the permission slip',
    # A kid medical appointment.
    'Pediatrician well visit on Thursday',
    'Orthodontist consult next month',
    # School fundraising she may actually want. Surface it, do not hide it.
    'Annual Fund: help us reach our school goal this month',
    # A school platform talking to the family.
    'ParentSquare: bus route update for tomorrow morning',
    'CampMinder: health forms are open',
    'Remind: early dismissal Friday',
    # Parent-volunteer screening for the school IS kid work.
    'Complete the volunteer background check before chaperoning',
    # The civic filter's own warning: her kid's own school civics stays.
    'Mock election in social studies class',
    'Student council elections next week',
    'School board meeting on the new calendar',
    # Grade band with no kid named.
    'Dear Pre-K and Kindergarten Families: welcome picnic',
]


def test_real_kid_rows_always_trace():
    for title in MUST_KEEP:
        kind, reason = _traced(title)
        assert kind is not None, f'{title!r} lost its trace ({reason})'


def test_kid_name_traces():
    assert _traced("Sign Cody's field trip form")[0] == kid_relevance.TRACE_ROSTER
    assert _traced('Oliver has a dentist appointment')[0] == \
        kid_relevance.TRACE_ROSTER


def test_grade_on_file_traces():
    kind, reason = _traced('Celebration for 5th grade families in the gym')
    assert kind == kid_relevance.TRACE_ROSTER
    assert reason == 'grade on file'


def test_camp_the_family_actually_attends_traces():
    world = _world(detected_camps=[{'domain': 'campbirchwood.org',
                                    'camp_name': 'Camp Birchwood'}])
    kind, reason = kid_relevance.trace(
        {'title': 'Birchwood tipping envelopes are in the office'}, world)
    assert kind == kid_relevance.TRACE_ROSTER


def test_known_sender_traces_even_when_the_words_do_not():
    world = _world(watched_senders=[{'sender_pattern': 'greenfield-arts.com'}])
    kind, reason = kid_relevance.trace(
        {'title': 'Spring showcase tickets are live',
         'source_sender': 'Studio <info@greenfield-arts.com>'}, world)
    assert kind == kid_relevance.TRACE_ROSTER
    assert reason == 'known sender'


def test_school_domain_traces():
    kind, reason = kid_relevance.trace(
        {'title': 'Reminder about tomorrow morning',
         'source_sender': 'Office <office@riverdale.k12.ny.us>'}, _world())
    assert kind == kid_relevance.TRACE_ROSTER


def test_sender_resolves_off_the_prompt_email_number():
    emails = [{'sender': 'Nobody <a@example.com>'},
              {'sender': 'Office <office@fieldston.edu>'}]
    kind, _r = kid_relevance.trace(
        {'title': 'Reminder about tomorrow morning', 'source_email_num': 2},
        _world(), emails=emails)
    assert kind == kid_relevance.TRACE_ROSTER


def test_named_kid_pill_traces_but_family_pill_does_not():
    named = kid_relevance.trace(
        {'title': 'Volunteer shift at the Parks Department', 'child': 'Cody'},
        _world())
    assert named[0] == kid_relevance.TRACE_ROSTER
    # 'Family' is exactly what the 2.0 prompt assigns to a volunteer shift,
    # so it must prove nothing.
    family = kid_relevance.trace(
        {'title': 'Volunteer shift at the Parks Department',
         'child': 'Family'}, _world())
    assert family[0] is None


# ---------------------------------------------------------------------------
# Fail toward keeping
# ---------------------------------------------------------------------------

def test_no_children_on_file_keeps_everything():
    world = kid_relevance.build_kid_world([])
    assert world['roster_known'] is False
    kind, reason = kid_relevance.trace(
        {'title': 'Volunteer shift at the Parks Department'}, world)
    assert kind == kid_relevance.TRACE_UNCLEAR


def test_none_children_keeps_everything():
    world = kid_relevance.build_kid_world(None)
    kind, _r = kid_relevance.trace({'title': 'anything at all here'}, world)
    assert kind == kid_relevance.TRACE_UNCLEAR


def test_thin_text_keeps():
    kind, reason = _traced('Snack duty')
    assert kind == kid_relevance.TRACE_UNCLEAR
    assert reason == 'too little text to judge'


def test_junk_row_shape_keeps():
    assert kid_relevance.trace('not a dict', _world())[0] == \
        kid_relevance.TRACE_UNCLEAR
    assert kid_relevance.trace(None, _world())[0] == \
        kid_relevance.TRACE_UNCLEAR


def test_missing_world_keeps():
    assert kid_relevance.trace({'title': 'a real long title here'}, None)[0] \
        == kid_relevance.TRACE_UNCLEAR


def test_an_exception_inside_the_trace_keeps(monkeypatch):
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError('boom')
    kind, reason = kid_relevance.trace(Boom(), _world())
    assert kind == kid_relevance.TRACE_UNCLEAR
    assert reason == 'error'


# ---------------------------------------------------------------------------
# The pass: off is byte-identical, on takes the row off the top
# ---------------------------------------------------------------------------

def _ashley_parsed():
    """Ashley's shape: the adult shifts arrive FIRST, so they own the
    subject, the preview line and the lead of Today."""
    return {
        'summary': 'Two volunteer shifts and a school form.',
        'events': [
            {'title': 'Volunteer shift: Forest Restoration Team at Van '
                      'Cortlandt Park',
             'date': '2026-08-26', 'time': '9:00 AM', 'child': 'Family',
             'description': 'Bring work gloves.',
             'source_subject': 'Your upcoming stewardship shift',
             'gmail_id': 'msg-parks-1'},
            {'title': 'Volunteer shift: Marsh Cleanup at Pelham Bay',
             'date': '2026-08-26', 'time': '1:00 PM', 'child': 'Family',
             'description': 'Meet at the boathouse.',
             'source_subject': 'Your upcoming stewardship shift',
             'gmail_id': 'msg-parks-2'},
            {'title': 'Riverdale: first day of school',
             'date': '2026-08-26', 'time': '8:10 AM', 'child': 'Family',
             'description': 'Drop-off at the lower school gate.',
             'source_subject': 'Welcome back',
             'gmail_id': 'msg-school-1'},
        ],
        'action_items': [
            {'task': 'Interview the nanny candidate Tuesday at 4pm',
             'deadline': None, 'child': 'Family', 'parent_actionable': 1,
             'source_subject': 'Candidate availability',
             'gmail_id': 'msg-nanny'},
            {'task': "Sign Cody's field trip permission slip",
             'deadline': '2026-08-27', 'child': 'Cody',
             'parent_actionable': 1, 'source_subject': 'Field trip',
             'gmail_id': 'msg-slip'},
        ],
        'schedule_changes': [],
        'items_to_bring': [],
        'coming_up': [],
    }


def test_flag_off_is_byte_identical(monkeypatch, capsys):
    monkeypatch.delenv('KID_RELEVANCE_ENABLED', raising=False)
    parsed = _ashley_parsed()
    before = copy.deepcopy(parsed)
    moved = oneshot_digest.apply_kid_relevance(parsed, ASHLEY_KIDS)
    assert moved == 0
    assert parsed == before
    # Off still MEASURES — that number is the go/no-go.
    out = capsys.readouterr().out
    assert '[kid-relevance] SHADOW' in out
    assert 'would_demote=3' in out


def test_flag_on_moves_untraced_rows_to_the_end(monkeypatch):
    monkeypatch.setenv('KID_RELEVANCE_ENABLED', '1')
    parsed = _ashley_parsed()
    moved = oneshot_digest.apply_kid_relevance(parsed, ASHLEY_KIDS)
    assert moved == 3
    titles = [e['title'] for e in parsed['events']]
    assert titles[0] == 'Riverdale: first day of school'
    assert titles[1].startswith('Volunteer shift')
    tasks = [a['task'] for a in parsed['action_items']]
    assert tasks[0].startswith("Sign Cody's")
    assert tasks[1].startswith('Interview the nanny')
    # Nothing was removed and nothing was hidden.
    assert len(parsed['events']) == 3
    assert len(parsed['action_items']) == 2
    for row in parsed['events'] + parsed['action_items']:
        assert not row.get('_check_hidden')
    stamped = [r for r in parsed['events'] + parsed['action_items']
               if r.get(kid_relevance.STAMP_KEY)]
    assert len(stamped) == 3


def test_flag_on_never_demotes_the_families_own_saved_rows(monkeypatch):
    monkeypatch.setenv('KID_RELEVANCE_ENABLED', '1')
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Volunteer shift at the Parks Department',
             '_from_store': True, 'child': 'Family'},
            {'task': 'Volunteer shift at the Parks Department',
             'child': 'Family'},
        ],
    }
    moved = oneshot_digest.apply_kid_relevance(parsed, ASHLEY_KIDS)
    assert moved == 1
    assert parsed['action_items'][0].get('_from_store') is True
    assert not parsed['action_items'][0].get(kid_relevance.STAMP_KEY)


def test_flag_on_with_no_roster_moves_nothing(monkeypatch):
    monkeypatch.setenv('KID_RELEVANCE_ENABLED', '1')
    parsed = _ashley_parsed()
    before = copy.deepcopy(parsed)
    assert oneshot_digest.apply_kid_relevance(parsed, []) == 0
    assert parsed == before


# ---------------------------------------------------------------------------
# The letter itself: real render, real subject
# ---------------------------------------------------------------------------

def _pinned_now():
    try:
        from zoneinfo import ZoneInfo
        return datetime(2026, 8, 26, 8, 17, tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        return datetime(2026, 8, 26, 8, 17)


def _real_sender(tmp):
    """A real SQLite Database with real children rows, then the real v2
    renderer. No fake cursor, no stubbed render."""
    db = Database(db_path=os.path.join(tmp, 'kid_relevance.db'))
    uid = db.create_user('ashley.deitch@example.com', 'g-kidrel', 'Ashley')
    for kid in ASHLEY_KIDS:
        db.add_child(uid, kid['name'], school=kid.get('school'),
                     grade=kid.get('grade'))
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._use_v2_layout = True
    s._oneshot_read_only = True
    s._render_variant = 'new'
    s._force_layout_refresh = True
    s._force_todo_surface = True
    s._force_static_digest_body = True
    s._v2_skip_survey_card = True
    s._v2_local_now_cache = _pinned_now()
    return s, db, uid


def _render(parsed, tmp):
    s, db, uid = _real_sender(tmp)
    html = s._generate_html_v2(parsed, 47)
    subject = s._generate_subject(parsed)
    return html, subject, db, uid


def test_letter_off_leads_with_the_adult_shift(monkeypatch):
    """Reproduce the defect against real HTML before fixing it."""
    monkeypatch.delenv('KID_RELEVANCE_ENABLED', raising=False)
    tmp = tempfile.mkdtemp()
    try:
        parsed = _ashley_parsed()
        oneshot_digest.apply_kid_relevance(parsed, ASHLEY_KIDS)
        html, subject, _db, _uid = _render(parsed, tmp)
        assert 'Volunteer shift' in html
        first_shift = html.find('Volunteer shift')
        first_school = html.find('first day of school')
        assert first_shift != -1 and first_school != -1
        assert first_shift < first_school, (
            'the adult shift should still lead with the flag off')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_letter_on_puts_school_first_and_keeps_the_shift_in_the_body(
        monkeypatch):
    monkeypatch.setenv('KID_RELEVANCE_ENABLED', '1')
    tmp = tempfile.mkdtemp()
    try:
        parsed = _ashley_parsed()
        oneshot_digest.apply_kid_relevance(parsed, ASHLEY_KIDS)
        html, subject, _db, _uid = _render(parsed, tmp)
        first_shift = html.find('Volunteer shift')
        first_school = html.find('first day of school')
        assert first_school != -1
        # DEMOTED, NOT DELETED: both shifts are still rows in the letter.
        assert first_shift != -1
        assert html.count('Volunteer shift') >= 2
        assert first_school < first_shift
        # The nanny to-do also survives, below the real homework.
        assert 'Interview the nanny candidate' in html
        assert html.find("Sign Cody's") < html.find('Interview the nanny')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_subject_and_preview_line_never_name_an_untraced_row(monkeypatch):
    """The row can be the ONLY thing that day and still not own the inbox.

    Reordering alone cannot fix this case, which is why the stamp exists.
    """
    monkeypatch.setenv('KID_RELEVANCE_ENABLED', '1')
    tmp = tempfile.mkdtemp()
    try:
        parsed = {
            'summary': 'One volunteer shift today.',
            'events': [
                {'title': 'Volunteer shift: Forest Restoration Team at Van '
                          'Cortlandt Park',
                 'date': '2026-08-26', 'time': '9:00 AM', 'child': 'Family',
                 'description': 'Bring work gloves.',
                 'source_subject': 'Your upcoming stewardship shift',
                 'gmail_id': 'msg-parks-1'},
            ],
            'action_items': [], 'schedule_changes': [],
            'items_to_bring': [], 'coming_up': [],
        }
        oneshot_digest.apply_kid_relevance(parsed, ASHLEY_KIDS)
        html, subject, _db, _uid = _render(parsed, tmp)
        assert 'volunteer' not in (subject or '').lower()
        assert 'restoration' not in (subject or '').lower()
        # Still in the letter, just not in the inbox line.
        assert 'Volunteer shift' in html
        # And the hidden preheader div does not name it either.
        import letter_grader
        pre = letter_grader.parse_letter(html)['preheader']
        assert 'volunteer' not in pre.lower()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_one_thing_today_skips_an_untraced_row():
    import digest_worth
    rows = [
        {'task': 'Volunteer shift: Forest Restoration Team at Van Cortlandt '
                 'Park', 'deadline': '2026-08-26', 'parent_actionable': 1,
         kid_relevance.STAMP_KEY: kid_relevance.STAMP_NO_TRACE},
        {'task': "Sign Cody's field trip permission slip",
         'deadline': '2026-08-26', 'parent_actionable': 1},
    ]
    pick = digest_worth.pick_one_thing(actions=rows, this_week=[],
                                      today_iso='2026-08-26')
    assert pick and 'Volunteer' not in pick['title']
    assert 'Cody' in pick['title']


# ---------------------------------------------------------------------------
# The report card stops inheriting the needle list's blind spot
# ---------------------------------------------------------------------------

def test_report_card_flags_the_untraceable_row_on_real_html(monkeypatch):
    import letter_grader
    monkeypatch.delenv('KID_RELEVANCE_ENABLED', raising=False)
    tmp = tempfile.mkdtemp()
    try:
        parsed = _ashley_parsed()
        html, subject, db, uid = _render(parsed, tmp)
        # The old adult check has never seen "volunteer shift".
        plain = letter_grader.grade_letter(subject or '', html,
                                          roster=['Cody', 'Oliver', 'Teddy'])
        assert not [f for f in plain['findings']
                    if f['check'] == 'untraceable_row']
        world = kid_relevance.build_kid_world(
            db.get_user_children(uid) or [], [], [])
        graded = letter_grader.grade_letter(
            subject or '', html, roster=['Cody', 'Oliver', 'Teddy'],
            kid_world=world)
        untraceable = [f for f in graded['findings']
                       if f['check'] == 'untraceable_row']
        assert untraceable, 'the positive check found nothing on Ashley\'s letter'
        assert any('Volunteer shift' in f['detail'] for f in untraceable)
        assert not any('first day of school' in f['detail']
                       for f in untraceable)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# The DB-touching helper, against a real Database
# ---------------------------------------------------------------------------

def test_kid_world_built_from_a_real_database():
    import dress_rehearsal
    tmp = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(tmp, 'kid_world.db'))
        uid = db.create_user('real@example.com', 'g-real', 'Real')
        db.add_child(uid, 'Cody', school='Riverdale Country School', grade=5)
        db.add_child(uid, 'Teddy', grade=-1)
        db.upsert_detected_camp(uid, 'campbirchwood.org',
                                camp_name='Camp Birchwood')
        db.add_watched_sender(uid, 'greenfield-arts.com', label='Studio')

        world = dress_rehearsal._kid_world(db, uid)
        assert world and world['roster_known'] is True
        assert 'cody' in world['kid_names'] and 'teddy' in world['kid_names']
        assert 'riverdale' in world['vocab_tokens']
        assert 'birchwood' in world['vocab_tokens']
        assert 'campbirchwood.org' in world['sender_domains']
        assert 'greenfield-arts.com' in world['sender_domains']
        assert 'pre-k' in world['grade_phrases']

        # And it decides Ashley's morning correctly off real rows.
        assert kid_relevance.trace(
            {'title': 'Volunteer shift: Forest Restoration Team at Van '
                      'Cortlandt Park'}, world)[0] is None
        assert kid_relevance.trace(
            {'title': 'Riverdale: first day of school'}, world)[0] == \
            kid_relevance.TRACE_ROSTER
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
