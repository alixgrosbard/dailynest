"""A stated start time survives its email leaving the window.

Alix, 2026-08-26, on the letter Resend delivered to her at 8:16am ET
(subject "Coming up: New York Empire Baseball Wed + 18 more"): "these
events should really have times. they are very clearly labeled in the
emails."

The two rows she screenshotted, verbatim from that letter's HTML:
  TUE, SEP 8  "Ethical Culture Fieldston School: Link Family Program
              picnic"          -- pill Lucie, no time
  WED, SEP 9  "Ethical Culture Fieldston School: Pre-K Orientation for
              Parents"         -- pill Lucie, no time

The Sep 9 row's source email is in her inbox, dated Aug 19, from
schooloffice-ethicalculture@ecfs.org: "We will have breakfast and
coffee available beginning at 9:00am on our roof. At 9:30am after a
brief introduction from members of our administrative team, we will
make our way to your child's classroom..." Nineteen rows in that
letter; not one carried a clock.

Aug 19 is seven days before that letter, and the daily 2.0 window is
two days (main.py passes days=2), so the writer never saw that email.
It saw the event only as a MEMORY line rebuilt from the stored row --
and that line was day-only, so the clock was never shown back to it.
"""
import os
import re
import sys
import tempfile
from datetime import datetime
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import stored_clock
import oneshot_digest
from database import Database
from digest_sender import DigestSender


# ---------------------------------------------------------------- fixtures

PICNIC_TITLE = 'Ethical Culture Fieldston School: Link Family Program picnic'
ORIENT_TITLE = 'Ethical Culture Fieldston School: Pre-K Orientation for Parents'

# The real ECFS wording, so a future reader can see what "clearly
# labeled in the emails" meant.
ORIENT_EMAIL = (
    'Dear Parents of Incoming Pre-K and K Students, We would like to invite '
    'you to an (in person) parent orientation on Wednesday, September 9th at '
    'our Manhattan campus located at 33 Central Park West. We will have '
    'breakfast and coffee available beginning at 9:00am on our roof. At '
    '9:30am after a brief introduction from members of our administrative '
    'team, we will make our way to your child\'s classroom.'
)


def _stored_orientation():
    """Her stored row, as pending_events holds it: the clock is here."""
    return {
        'title': ORIENT_TITLE,
        'start_time': '2026-09-09 09:00',
        'child_name': 'Lucie',
        'description': 'Orientation for Pre-K parents on Wednesday, '
                       'September 9th.',
        'source_email_id': '19f6bffa5e4cb7b1',
        'source_subject': 'EC Pre-K and K Parent Orientation RSVP',
    }


def _stored_picnic():
    return {
        'title': PICNIC_TITLE,
        'start_time': '2026-09-08 17:00',
        'child_name': 'Lucie',
        'description': 'ECFS Link Family / welcome picnic.',
        'source_email_id': '1a038ca99912eee9',
        'source_subject': 'Welcome to the Ethical Culture Link Family Program!',
    }


def _model_rows_as_shipped():
    """What the writer returned on 2026-08-26: dated, no time. This is
    the shape that produced her screenshot."""
    return {
        'summary': 'Lucie has her Pre-K orientation September 9.',
        'events': [
            {'title': PICNIC_TITLE, 'date': '2026-09-08', 'time': '',
             'child': 'Lucie', 'location': '',
             'description': 'ECFS Link Family / welcome picnic.'},
            {'title': ORIENT_TITLE, 'date': '2026-09-09', 'time': '',
             'child': 'Lucie', 'location': '',
             'description': 'Orientation for Pre-K parents on Wednesday, '
                            'September 9th.'},
        ],
        'action_items': [],
        'coming_up': [],
    }


class _FlagOn:
    def __enter__(self):
        self._prev = os.environ.get('STORED_CLOCK_RESTORE')
        os.environ['STORED_CLOCK_RESTORE'] = '1'
        return self

    def __exit__(self, *a):
        if self._prev is None:
            os.environ.pop('STORED_CLOCK_RESTORE', None)
        else:
            os.environ['STORED_CLOCK_RESTORE'] = self._prev
        return False


class _FlagOff:
    def __enter__(self):
        self._prev = os.environ.get('STORED_CLOCK_RESTORE')
        os.environ.pop('STORED_CLOCK_RESTORE', None)
        return self

    def __exit__(self, *a):
        if self._prev is not None:
            os.environ['STORED_CLOCK_RESTORE'] = self._prev
        return False


# ------------------------------------------------------------- the reader

def test_clock_hhmm_reads_a_stored_datetime():
    assert stored_clock.clock_hhmm('2026-09-09 09:00') == '09:00'
    assert stored_clock.clock_hhmm('2026-09-09T09:00:00') == '09:00'
    assert stored_clock.clock_hhmm('2026-09-08 17:00') == '17:00'
    assert stored_clock.clock_hhmm('9:30 AM') == '09:30'
    assert stored_clock.clock_hhmm('5:30 pm') == '17:30'


def test_clock_hhmm_finds_no_clock_where_there_is_none():
    """A bare day must not become midnight, and midnight must not
    become a printed '12 am' on a school-closed row."""
    assert stored_clock.clock_hhmm('2026-09-09') == ''
    assert stored_clock.clock_hhmm('') == ''
    assert stored_clock.clock_hhmm(None) == ''
    assert stored_clock.clock_hhmm('sometime after lunch') == ''
    assert stored_clock.clock_hhmm('2026-09-09 00:00') == ''
    assert stored_clock.clock_hhmm('12:00 AM') == ''


def test_spoken_label_is_what_a_parent_reads():
    assert stored_clock.spoken('09:00') == '9:00 AM'
    assert stored_clock.spoken('17:00') == '5:00 PM'
    assert stored_clock.spoken('') == ''


def test_all_day_row_lends_nothing():
    row = dict(_stored_orientation())
    row['all_day'] = True
    assert stored_clock.clock_for_row(row) == ''


# --------------------------------------------------- the memory-block line

def _remember_line(ev, flag_on):
    ctx = _FlagOn() if flag_on else _FlagOff()
    with ctx:
        clock = (stored_clock.remember_clock_suffix(ev)
                 if stored_clock.enabled() else '')
    date = (ev.get('start_time') or '')[:10]
    kid = (ev.get('child_name') or '').strip()
    return ' '.join(x for x in (date, clock, kid) if x)


def test_memory_line_carried_no_time_before_the_fix():
    """The proven cause. This is the line the writer saw on 2026-08-26."""
    assert _remember_line(_stored_orientation(), flag_on=False) == (
        '2026-09-09 Lucie')


def test_memory_line_now_carries_the_stored_clock():
    assert _remember_line(_stored_orientation(), flag_on=True) == (
        '2026-09-09 9:00 AM Lucie')
    assert _remember_line(_stored_picnic(), flag_on=True) == (
        '2026-09-08 5:00 PM Lucie')


def test_memory_line_stays_day_only_when_nothing_was_stored():
    ev = dict(_stored_orientation())
    ev['start_time'] = '2026-09-09'
    assert _remember_line(ev, flag_on=True) == '2026-09-09 Lucie'


def test_remember_block_header_explains_the_clock_only_when_on():
    db = MagicMock()
    db.get_week_ahead_events.return_value = [_stored_orientation()]
    db.get_open_action_items.return_value = []
    db.get_user_children.return_value = [{'name': 'Lucie', 'grade': 'Pre-K'}]
    with _FlagOff():
        off = oneshot_digest.build_remember_block(
            db, 'u1', 'alixgrosbard@gmail.com', '2026-08-26')
    with _FlagOn():
        on = oneshot_digest.build_remember_block(
            db, 'u1', 'alixgrosbard@gmail.com', '2026-08-26')
    assert 'Never invent one' not in off
    assert '9:00 AM' not in off
    assert 'Never invent one' in on
    assert '9:00 AM' in on


# ------------------------------------------------- the deterministic pass

def test_off_is_byte_identical_on_her_two_rows():
    parsed = _model_rows_as_shipped()
    before = repr(parsed)
    with _FlagOff():
        out = oneshot_digest.attach_clock_from_store(
            parsed, [_stored_orientation(), _stored_picnic()])
    assert repr(out) == before


def test_her_two_rows_with_the_store_she_actually_has():
    """The honest prod case. Her Aug 22 briefing printed the orientation as
    "Wednesday, September 9 · 9:00 AM", so that clock was saved. It printed
    the picnic as a bare "Tuesday, September 8" on both Aug 22 and Aug 23,
    so the picnic's 5:00-6:30pm was never captured and there is nothing to
    give back. One row gains its time; the other stays blank, which is the
    rule working, not the rule failing."""
    picnic_no_clock = dict(_stored_picnic())
    picnic_no_clock['start_time'] = '2026-09-08'
    parsed = _model_rows_as_shipped()
    with _FlagOn():
        out = oneshot_digest.attach_clock_from_store(
            parsed, [_stored_orientation(), picnic_no_clock])
    picnic, orient = out['events']
    assert orient['time'] == '9:00 AM'
    assert picnic['time'] == ''
    assert picnic['date'] == '2026-09-08'


def test_her_two_rows_get_their_times_back():
    """Both rows, if both clocks had been saved -- the mechanism, not a
    claim about what her store holds today (see the test above)."""
    parsed = _model_rows_as_shipped()
    with _FlagOn():
        out = oneshot_digest.attach_clock_from_store(
            parsed, [_stored_orientation(), _stored_picnic()])
    picnic, orient = out['events']
    assert picnic['time'] == '5:00 PM'
    assert picnic['date'] == '2026-09-08 17:00'
    assert orient['time'] == '9:00 AM'
    assert orient['date'] == '2026-09-09 09:00'


def test_never_invents_a_time_the_store_does_not_have():
    """The north star: blank beats wrong. A stored row with only a day
    lends nothing, and the row ships untimed."""
    stored = dict(_stored_orientation())
    stored['start_time'] = '2026-09-09'
    parsed = _model_rows_as_shipped()
    with _FlagOn():
        out = oneshot_digest.attach_clock_from_store(parsed, [stored])
    orient = out['events'][1]
    assert orient['time'] == ''
    assert orient['date'] == '2026-09-09'


def test_a_genuinely_untimed_row_stays_untimed():
    parsed = {'events': [{'title': 'School closed, Yom Kippur',
                          'date': '2026-09-21', 'time': '', 'child': 'Family'}],
              'action_items': []}
    stored = {'title': 'School closed, Yom Kippur',
              'start_time': '2026-09-21', 'child_name': 'Family'}
    with _FlagOn():
        out = oneshot_digest.attach_clock_from_store(parsed, [stored])
    assert out['events'][0]['time'] == ''
    assert out['events'][0]['date'] == '2026-09-21'


def test_all_day_row_is_left_alone():
    parsed = {'events': [{'title': ORIENT_TITLE, 'date': '2026-09-09',
                          'time': '', 'all_day': True, 'child': 'Lucie'}],
              'action_items': []}
    with _FlagOn():
        out = oneshot_digest.attach_clock_from_store(
            parsed, [_stored_orientation()])
    assert out['events'][0]['time'] == ''


def test_a_time_the_writer_did_state_is_never_overwritten():
    """The model read today's email; the store may be staler. Whoever
    actually read the email wins, and that is the model."""
    parsed = {'events': [{'title': ORIENT_TITLE, 'date': '2026-09-09',
                          'time': '9:30 AM', 'child': 'Lucie'}],
              'action_items': []}
    with _FlagOn():
        out = oneshot_digest.attach_clock_from_store(
            parsed, [_stored_orientation()])
    assert out['events'][0]['time'] == '9:30 AM'


def test_a_different_day_does_not_lend_its_clock():
    """Her Pre-K transition days are one row per day. A 10:30 clock on
    Sep 11 must not leak onto the Sep 18 row."""
    stored = {'title': 'Ethical Culture Fieldston School: Pre-K Transition',
              'start_time': '2026-09-11 10:30', 'child_name': 'Lucie'}
    parsed = {'events': [
        {'title': 'Ethical Culture Fieldston School: Pre-K Transition',
         'date': '2026-09-18', 'time': '', 'child': 'Lucie'}],
        'action_items': []}
    with _FlagOn():
        out = oneshot_digest.attach_clock_from_store(parsed, [stored])
    assert out['events'][0]['time'] == ''


def test_undated_row_is_not_given_a_clock():
    parsed = {'events': [{'title': ORIENT_TITLE, 'date': None, 'time': '',
                          'child': 'Lucie'}], 'action_items': []}
    with _FlagOn():
        out = oneshot_digest.attach_clock_from_store(
            parsed, [_stored_orientation()])
    assert out['events'][0]['time'] == ''


def test_coming_up_rows_are_covered_too():
    parsed = {'events': [], 'action_items': [],
              'coming_up': [{'title': PICNIC_TITLE, 'date': '2026-09-08',
                             'time': '', 'child': 'Lucie'}]}
    with _FlagOn():
        out = oneshot_digest.attach_clock_from_store(parsed, [_stored_picnic()])
    assert out['coming_up'][0]['time'] == '5:00 PM'


def test_store_seeder_keeps_the_clock_it_copies():
    """seed_coming_up_from_store built its rows with start_time sliced to
    ten characters, which threw the clock away at the source."""
    parsed = {'events': [], 'action_items': [], 'coming_up': []}
    children = [{'name': 'Lucie', 'grade': 'Pre-K'}]
    with _FlagOn():
        out = oneshot_digest.seed_coming_up_from_store(
            parsed, [_stored_picnic()], children=children, as_of='2026-08-26')
    rows = [r for r in out.get('coming_up') or []
            if PICNIC_TITLE.lower() in (r.get('title') or '').lower()]
    assert rows, 'picnic should seed from the store'
    assert rows[0]['time'] == '5:00 PM'
    assert rows[0]['start_time'] == '2026-09-08 17:00'


# ------------------------------------------------------- the rendered row

def _render(parsed):
    tmp = tempfile.mkdtemp()
    db = Database(db_path=os.path.join(tmp, 'stored_clock.db'))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-clock', 'Alix')
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._use_v2_layout = True
    s._oneshot_read_only = True
    s._render_variant = 'new'
    s._force_layout_refresh = True
    s._force_static_digest_body = True
    try:
        from zoneinfo import ZoneInfo
        s._v2_local_now_cache = datetime(2026, 8, 26, 7, 0,
                                         tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        s._v2_local_now_cache = datetime(2026, 8, 26, 7, 0)
    return s._generate_html_v2(parsed, {'email': 'alixgrosbard@gmail.com',
                                        'display_name': 'Alix'})


_PREHEADER_SPAN = re.compile(r'<div style="display:none.*?</div>', re.S)


def _row_block(html, title):
    """The rendered markup for one row, title through the end of its
    title cell — where the renderer puts the grey time.

    Skip the hidden inbox-preview span. BODY_TRUTH_SURFACES puts the
    first row's title there, so an unfiltered find() would measure the
    preview instead of the row.
    """
    body = _PREHEADER_SPAN.sub('', html or '')
    i = body.find(title)
    assert i > 0, f'{title!r} should be in the letter'
    return body[i:i + 400]


def test_her_letter_showed_no_time_and_now_shows_one():
    """End-to-end on her two real rows: the same renderer, the same
    titles, with and without the stored clock."""
    with _FlagOff():
        shipped = _render(_model_rows_as_shipped())
    # What she actually got: dated rows, no clock anywhere.
    assert not re.search(r'\d\s*(?:am|pm)',
                         _row_block(shipped, ORIENT_TITLE), re.I)
    assert not re.search(r'\d\s*(?:am|pm)',
                         _row_block(shipped, PICNIC_TITLE), re.I)

    parsed = _model_rows_as_shipped()
    with _FlagOn():
        oneshot_digest.attach_clock_from_store(
            parsed, [_stored_orientation(), _stored_picnic()])
        fixed = _render(parsed)
    assert re.search(r'9\s*am', _row_block(fixed, ORIENT_TITLE), re.I), (
        'the 9:00am orientation should now read 9 am')
    assert re.search(r'5\s*pm', _row_block(fixed, PICNIC_TITLE), re.I), (
        'the 5pm picnic should now read 5 pm')


def test_the_source_email_really_did_state_the_time():
    """Guards the premise. If ECFS ever stops stating a time, this test
    is the thing that says so, instead of the fix quietly restoring a
    clock nobody can point at in an email."""
    assert '9:00am' in ORIENT_EMAIL
    assert '9:30am' in ORIENT_EMAIL
    assert stored_clock.clock_hhmm('9:00am') == '09:00'


# ---------------------------------------------- the prompt does not move
#
# The obvious other suspect was that the writer is never told to carry a
# stated clock. Benched on her real 2026-08-11 window (58 emails, the
# real picnic body, gpt-4o at temp 0) it already returns 5:00 PM without
# being asked, 6 runs of 6 — and a rule insisting on it dropped the
# picnic row entirely in 2 of 3 runs. So this fix is store-side only,
# and this test is what stops a later session "helpfully" adding the
# rule back without re-running that bench.

def _prompt():
    return oneshot_digest.build_oneshot_prompt(
        {'email': 'alixgrosbard@gmail.com', 'first_name': 'Alix'},
        [{'name': 'Lucie', 'grade': 'Pre-K'}],
        [{'subject': 'Incoming Family Welcome Picnic - September 8th!',
          'sender': 'ecwelcomecommittee@gmail.com',
          'body': 'a casual back-to-school meet-up on Tuesday, September '
                  '8th from 5:00\u20136:30pm at Sheeps Meadow.',
          'gmail_id': '19ff1a20190e76ea'}],
        '2026-08-26')


def test_the_flag_does_not_touch_the_writer_prompt():
    with _FlagOff():
        off = _prompt()
    with _FlagOn():
        on = _prompt()
    assert off == on, (
        'STORED_CLOCK_RESTORE is store-side. A prompt rule telling the '
        'writer to state times was benched on her real inbox and made '
        'the picnic row disappear; do not add one back without redoing '
        'that bench.')
    # The field was never missing, which is why asking harder did not help.
    assert '"time": "e.g. 3:30 PM or \'\'"' in off
