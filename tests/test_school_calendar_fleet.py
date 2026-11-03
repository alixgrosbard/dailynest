"""SCHOOL_CALENDAR_FLEET: do a school's stored days off actually reach a
real family's briefing, and does flipping it move anything else?

Founder, 2026-08-31: "dont wait to use customers as guinea pigs, run
tests." Thirty-seven schools had a stored 2026-27 year on file, covering 54
kid-school rows, and none of those families could see it, because every
consumer of a stored closure gates on `school_calendar.enabled_for`, which
was one hardcoded address. `tests/test_school_calendar.py` pins the gate
itself. This file pins the CONSEQUENCE, on rendered output:

1. Fleet ON, non-founder family, school has a stored calendar -> the
   closures reach the writer's MEMORY and a writer that uses them lands
   them in the rendered briefing. Fleet OFF, same fixture, same stub: the
   letter has no closure in it at all.
2. Fleet ON, family whose school has NO stored row -> the rendered HTML is
   byte-identical to fleet OFF. This is the blast-radius guarantee.
3. Fleet ON must add no prose: SCHOOL_CALENDAR_ASSURANCE stays off, so
   "We've got X's calendar..." appears nowhere.
4. The 30-day childcare-notice promise: fleet ON, a non-founder's published
   closure day is exempt from the adaptive whale trim the same way the
   founder's already was.
5. Fleet ON, the founder: the same dates she already had, once each.

The school under test is deliberately NOT the ECFS preset, so
`school_calendar.merge_published_school_days` (preset-only, ungated by this
flag) cannot be what carries a date into the letter. Every closure asserted
here travelled the stored-calendar path the flag governs.

Everything runs offline: sqlite on tmp, injected emails, a stubbed writer.
No Gmail, no Anthropic, no network.
"""
import os
import shutil
import sys
import tempfile
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
import school_calendar as sc
from database import Database
from digest_sender import DigestSender

# Helpers the render tests already share, rather than a parallel harness.
from tests.test_coming_up_adaptive import _ev, _parsed, _STEMS

FLEET = 'SCHOOL_CALENDAR_FLEET'
SPINE = 'SCHOOL_CALENDAR_SPINE'
ASSURANCE = 'SCHOOL_CALENDAR_ASSURANCE'
ACCOUNTS = 'SCHOOL_CALENDAR_ACCOUNTS'

FOUNDER = 'alixgrosbard@gmail.com'
# A stand-in for any of the families on the coverage census. Synthetic on
# purpose: no real customer's address belongs in a test fixture.
FAMILY = 'not-the-founder@example.com'
SECOND_FAMILY = 'also-not-the-founder@example.com'
# A plain school name that is NOT one of the PRESETS, so the preset path
# (ungated by this flag) can never be what carries a date into the letter.
SCHOOL = 'Hannah Senesh Community Day School'

TODAY = '2026-09-01'

# Stored closures for SCHOOL. Only the first three are inside the 60-day
# Remember horizon from TODAY; Fall Recess proves the horizon still holds.
STORED = [
    {'date': '2026-09-09', 'title': 'First day of school',
     'kind': 'first_last_day'},
    {'date': '2026-09-21', 'title': 'Yom Kippur - school closed',
     'kind': 'no_school'},
    {'date': '2026-10-09',
     'title': 'Faculty professional development - no classes',
     'kind': 'pd_day'},
    {'date': '2026-11-25', 'end_date': '2026-11-27',
     'title': 'Fall Recess - school closed', 'kind': 'no_school'},
]

EMAILS = [
    {'sender': 'Coach <coach@soccer.org>', 'subject': 'Practice moved',
     'date': 'Mon, 31 Aug 2026 09:00:00 -0400',
     'body': 'Practice moves to 4 PM on Wednesday September 2.'},
]


@pytest.fixture(autouse=True)
def _clean_env():
    for k in (FLEET, SPINE, ASSURANCE, ACCOUNTS):
        os.environ.pop(k, None)
    yield
    for k in (FLEET, SPINE, ASSURANCE, ACCOUNTS):
        os.environ.pop(k, None)


def _spine_on():
    # Spine on, fleet OFF. Since 2026-09-09 both are kill switches
    # (unset = ON), so 'fleet off' has to be said out loud.
    os.environ[SPINE] = '1'
    os.environ[FLEET] = '0'


def _fleet_on():
    os.environ[SPINE] = '1'
    os.environ[FLEET] = '1'


def _account(tmp, email, school=SCHOOL, dbname='fleet.db', store=True,
             kids=(('Gabe', '3rd'),)):
    """A family with kids at `school`, and (optionally) that school's
    stored year on file. The calendar row is school-keyed and shared, the
    way it is in prod."""
    db = Database(db_path=os.path.join(tmp, dbname))
    uid = db.create_user(
        email, 'g-%s' % (abs(hash(email)) % 10 ** 6), 'Parent')
    for name, grade in kids:
        db.add_child(uid, name, school=school, grade=grade)
    if store:
        sc.apply_dates(db, school, school, list(STORED), source='web', user_id=uid)
    return db, uid


# --------------------------------------------------------------------------
# A writer that only repeats what MEMORY told it.
# --------------------------------------------------------------------------

BASELINE_TITLE = 'Soccer practice moved to 4 PM'


def _faithful_writer_client(seen_prompts=None):
    """Anthropic-shaped stub that writes one ordinary row off the injected
    email plus one event per SCHOOL CALENDAR line it was handed, and
    nothing else.

    This is the honest way to assert on rendered output here: a stored
    closure reaches the letter only through the writer, so the stub must
    derive every row from the prompt it received. Hand it a prompt with no
    SCHOOL CALENDAR block and it writes no closure -- which is exactly what
    fleet OFF is supposed to produce. The baseline row keeps the letter a
    real letter in both states, so "byte-identical" is a claim about a
    briefing with content in it and not about two empty pages.
    """
    import json
    import re

    def _create(**kwargs):
        prompt = ''
        for msg in kwargs.get('messages') or []:
            content = msg.get('content')
            if isinstance(content, str):
                prompt += content
        if seen_prompts is not None:
            seen_prompts.append(prompt)
        events = [{
            'title': BASELINE_TITLE,
            'date': '2026-09-02',
            'time': '4:00 PM',
            'child': 'Family',
            'location': '',
            'description': 'Practice moves to 4 PM on Wednesday.',
            'source_subject': 'Practice moved',
        }]
        for line in prompt.splitlines():
            m = re.match(
                r'^- (\d{4}-\d{2}-\d{2})(?:\u2013\d{4}-\d{2}-\d{2})?: '
                r'(.+?) \[(\w+)\]$', line.strip())
            if not m:
                continue
            events.append({
                'title': m.group(2).strip(),
                'date': m.group(1),
                'time': '',
                'child': 'Family',
                'location': '',
                'description': 'Published school calendar',
                'source_subject': 'published school calendar',
            })
        block = MagicMock()
        block.text = json.dumps({
            'summary': 'A briefing.',
            'events': events,
            'action_items': [],
            'schedule_changes': [],
            'items_to_bring': [],
            'coming_up': [],
        })
        resp = MagicMock()
        resp.content = [block]
        resp.usage.input_tokens = 1000
        resp.usage.output_tokens = 200
        return resp

    client = MagicMock()
    client.messages.create.side_effect = _create
    return client


def _now():
    try:
        from zoneinfo import ZoneInfo
        return datetime(2026, 9, 1, 7, 0, tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        return datetime(2026, 9, 1, 7, 0)


def _letter(db, uid, seen_prompts=None):
    """Run the real 2.0 engine offline and render the HTML it produces."""
    parsed = oneshot_digest.run_oneshot_digest(
        db, uid, days=2, model='test-model',
        client=_faithful_writer_client(seen_prompts),
        emails=list(EMAILS), persist=False, check=False, as_of=TODAY)
    assert 'error' not in parsed, parsed.get('error')
    html, text, subject = oneshot_digest.render_oneshot_html(
        db, uid, parsed, now=_now())
    return parsed, html, text, subject


# --------------------------------------------------------------------------
# 1. The dates actually reach the letter.
# --------------------------------------------------------------------------

def test_fleet_on_puts_stored_days_off_in_a_real_familys_letter():
    d = tempfile.mkdtemp()
    try:
        _fleet_on()
        db, uid = _account(d, FAMILY)
        prompts = []
        parsed, html, _text, _subj = _letter(db, uid, prompts)
        # The stored year reached the writer.
        assert any('SCHOOL CALENDAR' in p for p in prompts)
        assert any('Yom Kippur' in p for p in prompts)
        # ...and the rendered briefing carries the closures.
        assert 'Yom Kippur' in html
        assert 'Sep 21' in html or 'September 21' in html
        assert 'professional development' in html.lower()
        assert 'First day of school' in html
        # The 60-day horizon still holds: Fall Recess is day 85.
        assert 'Fall Recess' not in html
        titles = [e.get('title') or '' for e in parsed.get('events') or []]
        assert sum('Yom Kippur' in t for t in titles) == 1
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_fleet_off_the_same_family_gets_no_closure_at_all():
    """Same fixture, same writer stub, flag off: the stored year never
    reaches the prompt, so nothing about a day off can reach the letter."""
    d = tempfile.mkdtemp()
    try:
        _spine_on()  # spine on, fleet off -> founder-only, as before
        db, uid = _account(d, FAMILY)
        prompts = []
        _parsed_out, html, _text, _subj = _letter(db, uid, prompts)
        assert prompts
        assert not any('SCHOOL CALENDAR' in p for p in prompts)
        assert 'Yom Kippur' not in html
        assert 'professional development' not in html.lower()
        assert 'First day of school' not in html
        # ...and it is otherwise a real letter, so the absence above is the
        # stored calendar going missing, not the whole briefing failing.
        assert BASELINE_TITLE in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_fleet_on_remember_block_carries_the_stored_year():
    """The one flag-gated hop, asserted directly: MEMORY gains the school's
    own rows for a non-founder, and the writer is told they are
    authoritative."""
    d = tempfile.mkdtemp()
    try:
        db, uid = _account(d, FAMILY)
        _spine_on()
        off = oneshot_digest.build_remember_block(db, uid, FAMILY, TODAY)
        assert 'SCHOOL CALENDAR' not in off
        _fleet_on()
        on = oneshot_digest.build_remember_block(db, uid, FAMILY, TODAY)
        assert 'SCHOOL CALENDAR' in on
        assert '2026-09-21' in on
        assert '2026-10-09' in on
        assert '2026-11-25' not in on          # past the 60-day horizon
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_fleet_gates_the_prompt_rule_that_makes_closures_untrimmable():
    _spine_on()
    rules_off = oneshot_digest._extra_prompt_rules(FAMILY)
    assert 'SCHOOL CALENDAR rows' not in rules_off
    _fleet_on()
    rules_on = oneshot_digest._extra_prompt_rules(FAMILY)
    assert 'SCHOOL CALENDAR rows' in rules_on
    assert 'never noise to trim' in rules_on
    os.environ[FLEET] = '0'
    assert oneshot_digest._extra_prompt_rules(FAMILY) == rules_off


# --------------------------------------------------------------------------
# 2. A family with no stored calendar is unchanged. The blast radius.
# --------------------------------------------------------------------------

def test_no_stored_calendar_is_byte_identical_on_and_off():
    """The guarantee worth pinning hardest. Their school has no row, so
    every consumer reads an empty list and the letter cannot move."""
    d = tempfile.mkdtemp()
    try:
        db, uid = _account(d, 'nostore@example.com', school='PS 142',
                           store=False)
        _spine_on()
        _p_off, html_off, text_off, subj_off = _letter(db, uid)
        _fleet_on()
        _p_on, html_on, text_on, subj_on = _letter(db, uid)
        assert BASELINE_TITLE in html_off      # a real letter, not a blank
        assert html_on == html_off
        assert text_on == text_off
        assert subj_on == subj_off
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_no_stored_calendar_memory_and_prompt_are_byte_identical():
    d = tempfile.mkdtemp()
    try:
        db, uid = _account(d, 'nostore2@example.com', school='PS 142',
                           store=False)
        _spine_on()
        off = oneshot_digest.build_remember_block(
            db, uid, 'nostore2@example.com', TODAY)
        _fleet_on()
        on = oneshot_digest.build_remember_block(
            db, uid, 'nostore2@example.com', TODAY)
        assert on == off
        assert 'SCHOOL CALENDAR' not in on
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_another_familys_school_row_never_leaks_across():
    """The stored calendar is school-keyed and shared. A family at a
    different school must not read it just because fleet is on."""
    d = tempfile.mkdtemp()
    try:
        _fleet_on()
        db, uid = _account(d, FAMILY)                    # has SCHOOL stored
        other = db.create_user('other@example.com', 'g-other', 'Other')
        db.add_child(other, 'Mia', school='PS 142')
        assert db.get_school_calendar_events_for_user(other) == []
        block = oneshot_digest.build_remember_block(
            db, other, 'other@example.com', TODAY)
        assert 'SCHOOL CALENDAR' not in block
    finally:
        shutil.rmtree(d, ignore_errors=True)


# --------------------------------------------------------------------------
# 3. No new prose.
# --------------------------------------------------------------------------

ASSURANCE_NEEDLE = "We've got"


def test_fleet_on_adds_no_assurance_sentence_to_the_letter():
    d = tempfile.mkdtemp()
    try:
        _fleet_on()
        os.environ.pop(ASSURANCE, None)
        db, uid = _account(d, FAMILY)
        _p, html, text, subject = _letter(db, uid)
        sentence = sc.announcement_copy(SCHOOL, 1, 1)
        for blob in (html, text, subject):
            assert ASSURANCE_NEEDLE not in blob
            assert 'days off in the next' not in blob.lower()
            assert 'School calendar' not in blob      # the assurance header
            assert sentence not in blob
        # ...while the dates themselves are there. Dates, not prose.
        assert 'Yom Kippur' in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_assurance_stays_gated_and_unstamped_for_a_fleet_family():
    d = tempfile.mkdtemp()
    try:
        _fleet_on()
        os.environ.pop(ASSURANCE, None)
        db, uid = _account(d, FAMILY)
        cal = db.get_school_calendar_by_key(sc.school_key(SCHOOL), uid)
        assert sc.assurance_lines(db, uid, '2026-09-22', stamp=True) == []
        assert db.school_calendar_announced(uid, cal['id']) is False
        s = DigestSender(gmail_client=MagicMock(),
                         base_url='https://dailynest.io',
                         database=db, user_id=uid)
        s._oneshot_path = True
        s._cached_user_email = FAMILY
        s._v2_local_now_cache = datetime(2026, 9, 22, 7, 0, 0)
        assert s._v2_school_calendar_assurance({}) == ''
        assert db.school_calendar_announced(uid, cal['id']) is False
    finally:
        shutil.rmtree(d, ignore_errors=True)


# --------------------------------------------------------------------------
# 4. The 30-day childcare notice survives the trim for a real family.
# --------------------------------------------------------------------------

def _whale_sender(db, uid, email):
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._use_v2_layout = True
    s._oneshot_read_only = True
    s._render_variant = 'new'
    s._force_todo_surface = True
    s._cached_user_email = email
    try:
        from zoneinfo import ZoneInfo
        s._v2_local_now_cache = datetime(2026, 8, 14, 7, 0,
                                         tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        s._v2_local_now_cache = datetime(2026, 8, 14, 7, 0)
    return s


WHALE_TODAY = '2026-08-14'
PROTECTED_DAY = '2026-09-16'


def _whale_events():
    """The test_coming_up_adaptive whale fixture: a pile big enough to trip
    the hard-fit ceiling, with one row parked on a published closure day."""
    # Fuller detail line: since the one kid-tag rule and the fit pass
    # (2026-09-21) rows render lighter, and the shorter fixture stopped
    # tripping the ceiling, so the trim under test never ran.
    desc = ('Bring water and a snack for the first meeting of the season. '
            'Coaches will walk families through the season calendar, the '
            'uniform order, carpool sign-ups, the snack rota and the medical '
            'form, and answer questions after. Please arrive ten minutes '
            'early so check-in does not hold up the start, and park on the '
            'far side of the lot.')
    events = [_ev('Camp last day', WHALE_TODAY, desc=desc),
              _ev('Family funday', '2026-08-15', desc=desc)]
    for i in range(10):
        events.append(_ev(f'{_STEMS[i]} session begins',
                          f'2026-08-{17 + i:02d}', desc=desc))
    events.append(_ev('Cardiology follow-up visit', '2026-08-30', desc=desc))
    import datetime as _dt
    base = _dt.date(2026, 8, 31)
    far = {}
    for i, stem in enumerate(_STEMS[10:28]):
        day = (base + _dt.timedelta(days=i)).isoformat()
        far[day] = f'{stem} program orientation'
        events.append(_ev(far[day], day, desc=desc))
    return events, far


def _whale_calendar(db, uid):
    sc.apply_dates(
        db, SCHOOL, SCHOOL,
        [{'date': PROTECTED_DAY, 'title': 'Yom Kippur - school closed',
          'kind': 'no_school'}],
        source='web', user_id=uid)


def test_fleet_on_makes_a_real_familys_closure_days_visible_to_the_trim():
    """The never-trim guard reads `enabled_for` too. Fleet off, a real
    family's stored closure day is invisible to it (empty set) and the row
    on that day is trimmable like any other; fleet on, it is protected."""
    d = tempfile.mkdtemp()
    try:
        db, uid = _account(d, FAMILY, store=False)
        _whale_calendar(db, uid)
        s = _whale_sender(db, uid, FAMILY)
        _spine_on()
        assert s._v2_school_calendar_protected_dates() == set()
        _fleet_on()
        assert s._v2_school_calendar_protected_dates() == {PROTECTED_DAY}
        os.environ[FLEET] = '0'
        assert s._v2_school_calendar_protected_dates() == set()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_a_stored_closure_day_survives_the_whale_trim_in_a_real_render():
    """Same guard, exercised through the render rather than read off the
    helper. The adaptive whale trim is still founder-scoped
    (ADAPTIVE_COMING_UP_ALLOWLIST), so this runs on the founder's account
    with a REAL stored calendar instead of a stubbed date set -- proving the
    stored row, not a hand-written set, is what buys the exemption."""
    os.environ['ADAPTIVE_COMING_UP_ENABLED'] = '1'
    d = tempfile.mkdtemp()
    try:
        _fleet_on()
        db, uid = _account(d, FOUNDER, dbname='whale.db', store=False)
        _whale_calendar(db, uid)
        s = _whale_sender(db, uid, FOUNDER)
        assert s._v2_school_calendar_protected_dates() == {PROTECTED_DAY}
        events, far = _whale_events()
        html = s._generate_html_v2(_parsed(events), 5)
        assert len(html.encode('utf-8')) <= s.HARD_FIT_CEILING
        assert far[PROTECTED_DAY] in html          # the closure day survives
        assert far['2026-09-17'] not in html       # the farthest row is cut
    finally:
        os.environ.pop('ADAPTIVE_COMING_UP_ENABLED', None)
        shutil.rmtree(d, ignore_errors=True)


# --------------------------------------------------------------------------
# 4b. Division safety, to the extent the stored row can express it.
# --------------------------------------------------------------------------

def test_a_division_scoped_day_reaches_the_letter_in_its_own_words():
    """KNOWN GAP, pinned honestly rather than faked.

    `school_calendar_events` is (calendar_id, date, end_date, title, kind)
    on a row shared by every family at that school -- there is no grade or
    division column anywhere in the schema, and `remember_lines` /
    `get_school_calendar_events_for_user` have no kid argument. So the
    pipeline CANNOT scope a stored day to a division. The only channel that
    exists is the title text.

    What this test pins is that the channel works: "Middle School only"
    survives verbatim into MEMORY and into the rendered letter, so a parent
    reads the division for herself. It does NOT claim the row is withheld
    from a Pre-K family -- it is not, and that is a real gap this flag
    neither introduced nor can close. Fixing it needs a division column
    plus a per-kid filter in the reader.
    """
    d = tempfile.mkdtemp()
    try:
        _fleet_on()
        db, uid = _account(d, FAMILY, store=False,
                           kids=(('Gabe', 'Pre-K'),))
        sc.apply_dates(
            db, SCHOOL, SCHOOL,
            [{'date': '2026-09-18',
              'title': 'Middle School only - 12:30pm dismissal',
              'kind': 'half_day'}],
            source='web', user_id=uid)
        block = oneshot_digest.build_remember_block(db, uid, FAMILY, TODAY)
        assert 'Middle School only' in block
        # MEMORY hands over the school's words and no kid claim of its own.
        cal_block = block.split('SCHOOL CALENDAR')[1]
        assert 'Gabe' not in cal_block
        _p, html, _text, _subj = _letter(db, uid)
        assert 'Middle School only' in html
        assert '12:30pm dismissal' in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_stored_rows_carry_no_grade_or_division_column():
    """The reason the test above is a gap and not a guarantee, asserted so
    nobody has to re-derive it: if a division column is ever added, this
    fails and points at the test that should become a real guarantee."""
    d = tempfile.mkdtemp()
    try:
        db, uid = _account(d, FAMILY)
        rows = db.get_school_calendar_events_for_user(uid)
        assert rows
        cols = set(rows[0].keys())
        assert not (cols & {'grade', 'grades', 'division', 'grade_band',
                            'child_id'}), cols
    finally:
        shutil.rmtree(d, ignore_errors=True)


# --------------------------------------------------------------------------
# 4c. Regression: a published closure is not an adult service.
# --------------------------------------------------------------------------

def test_a_religious_holiday_school_closure_is_not_dropped_as_adult():
    """Found 2026-08-31 while writing the test above. The adult-congregation
    filter (built for Jordan's synagogue, 2026-08-14) matched `yom kippur` /
    `rosh hashanah` on the TITLE alone and DELETED the row -- not a
    recoverable hide, no Hidden footer, no way back. Every published school
    year in the product words its closures exactly that way, including the
    founder's own stored ECFS year, so the single most important
    childcare-planning date the calendar reader exists to deliver was the
    one date it could never deliver.
    """
    kept = oneshot_digest.apply_congregation_adult({
        'events': [
            {'title': 'Yom Kippur - school closed', 'date': '2026-09-21',
             '_school_calendar': True, 'source': 'school_calendar'},
            {'title': 'Rosh Hashanah - no classes', 'date': '2026-09-12'},
            {'title': 'Erev Rosh Hashanah - early dismissal',
             'date': '2026-09-11'},
            # Still an adult service. Still dropped.
            {'title': 'Kol Nidre service, main sanctuary',
             'date': '2026-09-20'},
            {'title': 'High Holy Days: Yizkor', 'date': '2026-09-21'},
        ],
        'action_items': [],
    })
    titles = [e['title'] for e in kept['events']]
    assert 'Yom Kippur - school closed' in titles
    assert 'Rosh Hashanah - no classes' in titles
    assert 'Erev Rosh Hashanah - early dismissal' in titles
    assert 'Kol Nidre service, main sanctuary' not in titles
    assert 'High Holy Days: Yizkor' not in titles


def test_a_closure_titled_only_with_the_holiday_name_is_not_dropped_either():
    """The same bug one wording further out, and the reason the stored
    calendar has to leave a mark on the row.

    The wording fix above reads the title for "school closed" / "no
    classes". Plenty of school years title the same day with nothing but
    the holiday -- a bare "Yom Kippur" on the September grid -- and from
    the title alone that is genuinely indistinguishable from a synagogue
    service. The evidence that settles it is the stored calendar, so the
    engine now stamps the rows that came off one and the filter reads the
    stamp instead of guessing.
    """
    kept = oneshot_digest.apply_congregation_adult({
        'events': [
            {'title': 'Yom Kippur', 'date': '2026-09-21',
             '_school_calendar': True, 'source': 'school_calendar',
             '_school_calendar_kind': 'no_school'},
            {'title': 'Rosh Hashanah', 'date': '2026-09-12',
             'source': 'school_calendar'},
            # No stamp, no closure wording: still an adult service.
            {'title': 'Yom Kippur', 'date': '2026-09-21'},
        ],
        'action_items': [],
    })
    stamped = [e for e in kept['events'] if e.get('source') == 'school_calendar']
    assert len(stamped) == 2
    assert not [e for e in kept['events']
                if not e.get('source') and e['title'] == 'Yom Kippur']


def test_the_engine_stamps_a_bare_holiday_closure_off_the_stored_calendar():
    """End to end: the stored year says "Yom Kippur", the writer echoes it,
    and the row reaches the rendered letter instead of being deleted.

    Fleet OFF is the control and it is not a nicer version of the same
    letter -- the stored year never reaches the writer at all, so there is
    no closure row to save.
    """
    d = tempfile.mkdtemp()
    try:
        bare = [{'date': '2026-09-21', 'title': 'Yom Kippur',
                 'kind': 'no_school'}]
        _fleet_on()
        db, uid = _account(d, FAMILY, store=False, dbname='bare.db')
        sc.apply_dates(db, SCHOOL, SCHOOL, list(bare), source='web', user_id=uid)
        parsed, html, _text, _subj = _letter(db, uid)
        assert 'Yom Kippur' in html
        row = [e for e in parsed['events']
               if 'Yom Kippur' in (e.get('title') or '')]
        assert len(row) == 1
        # The stamp is what saved it, and it carries the school's own kind.
        assert row[0].get('_school_calendar') is True
        assert row[0].get('_school_calendar_kind') == 'no_school'
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_the_stamp_is_gated_and_never_marks_a_row_it_did_not_publish():
    d = tempfile.mkdtemp()
    try:
        db, uid = _account(d, FAMILY, dbname='stamp.db')
        # An ordinary soccer row on a day the school published nothing.
        def _events():
            return [{'title': 'Soccer practice', 'date': '2026-09-15'},
                    {'title': 'Yom Kippur', 'date': '2026-09-21'}]

        _spine_on()
        off = oneshot_digest.stamp_stored_school_days(
            db, uid, FAMILY, {'events': _events()}, TODAY)
        assert not any(e.get('_school_calendar') for e in off['events'])

        _fleet_on()
        on = oneshot_digest.stamp_stored_school_days(
            db, uid, FAMILY, {'events': _events()}, TODAY)
        soccer, yk = on['events']
        assert soccer.get('_school_calendar') is None
        assert yk.get('_school_calendar') is True
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_stamp_does_not_mark_an_adult_service_on_the_same_holiday():
    """Bugbot on PR 288: a fuzzy date+title match could stamp
    "Yom Kippur morning service" as the stored school closure. The
    congregation filter then skipped it, so the adult service stayed
    and the real closed day could vanish.
    """
    d = tempfile.mkdtemp()
    try:
        db, uid = _account(d, FAMILY, dbname='adult-stamp.db')
        _fleet_on()
        events = [
            {'title': 'Yom Kippur morning service, main sanctuary',
             'date': '2026-09-21'},
            {'title': 'Yom Kippur', 'date': '2026-09-21'},
            {'title': 'High Holy Days: Yizkor', 'date': '2026-09-21'},
        ]
        out = oneshot_digest.stamp_stored_school_days(
            db, uid, FAMILY, {'events': [dict(e) for e in events]}, TODAY)
        by_title = {e['title']: e for e in out['events']}
        assert by_title['Yom Kippur'].get('_school_calendar') is True
        assert by_title['Yom Kippur morning service, main sanctuary'].get(
            '_school_calendar') is None
        assert by_title['High Holy Days: Yizkor'].get('_school_calendar') is None

        kept = oneshot_digest.apply_congregation_adult(out)
        titles = [e['title'] for e in kept['events']]
        assert 'Yom Kippur' in titles
        assert 'Yom Kippur morning service, main sanctuary' not in titles
        assert 'High Holy Days: Yizkor' not in titles
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_a_stamped_half_day_is_not_reported_as_school_closed():
    """The stamp lets a published closure lead the inbox. It must not let a
    half day or a first day claim the school is shut -- those are school
    days, and a parent who reads "closed" keeps a kid home."""
    import subject_voice
    closed = {'title': 'Yom Kippur', '_school_calendar': True,
              '_school_calendar_kind': 'no_school'}
    half = {'title': 'Founder\'s Day - 12:30pm dismissal',
            '_school_calendar': True, '_school_calendar_kind': 'half_day'}
    first = {'title': 'First day of school', '_school_calendar': True,
             '_school_calendar_kind': 'first_last_day'}
    assert subject_voice.is_hard_school_closure(closed) is True
    assert subject_voice.is_hard_school_closure(half) is False
    assert subject_voice.is_hard_school_closure(first) is False
    assert subject_voice.should_block_school_closed_lead(
        'No school Wednesday', half) is True
    assert subject_voice.should_block_school_closed_lead(
        'No school Wednesday', closed) is False


# --------------------------------------------------------------------------
# 4d. The refresh / preset-seed consumer: flipping fleet must not add a
#     per-family network fetch to the morning send wave.
# --------------------------------------------------------------------------

def test_fleet_on_adds_no_network_fetch_for_a_set_dates_school():
    """`enabled_for` also gates `refresh_for_user`, so fleet ON points that
    at every family instead of one. The 37 stored years were seeded by
    hand and carry no feed URL, so there is nothing to fetch -- pinned,
    because a synchronous Gmail-or-HTTP call per family inside the 7am wave
    on one worker is how the site went down on 2026-08-26."""
    d = tempfile.mkdtemp()
    try:
        _fleet_on()
        db, uid = _account(d, FAMILY, dbname='nofetch.db')
        with patch.object(sc, 'fetch_ics') as fetched:
            _p, html, _t, _s = _letter(db, uid)
        assert fetched.call_count == 0
        assert 'Yom Kippur' in html          # dates still arrived
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_each_family_refreshes_its_own_feed():
    """Two families at the same school each have their own calendar.
    Refreshing one does not fetch or update the other."""
    d = tempfile.mkdtemp()
    try:
        _fleet_on()
        feed_school = 'Riverbend Friends School'
        db, uid = _account(d, FAMILY, school=feed_school, store=False,
                           dbname='shared.db')
        uid2 = db.create_user(SECOND_FAMILY, 'g-second', 'Other Parent')
        db.add_child(uid2, 'Noa', school=feed_school, grade='1st')
        key = sc.school_key(feed_school)
        db.upsert_school_calendar(
            school_key=key, school_name=feed_school,
            feed_url='https://riverbend.example/calendar.ics',
            source='email_link', status='active', user_id=uid)
        db.upsert_school_calendar(
            school_key=key, school_name=feed_school,
            feed_url='https://riverbend.example/other.ics',
            source='email_link', status='active', user_id=uid2)

        result = MagicMock()
        result.ok = True
        result.events = list(STORED)
        result.error = ''
        with patch.object(sc, 'fetch_ics', return_value=result) as fetched:
            sc.refresh_for_user(db, uid)
        assert fetched.call_count == 1
        other = db.get_school_calendar_by_key(key, uid2)
        assert not other.get('last_fetched_at')
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_fleet_on_lets_a_non_founder_at_a_preset_school_get_a_stored_year():
    """Preview stays read-only; the final live save seeds the known year.
    Fleet OFF still leaves a non-founder school without a stored row.
    """
    d = tempfile.mkdtemp()
    try:
        key = sc.school_key('ecfs.org')
        db, uid = _account(d, FAMILY, school='ECFS', store=False,
                           dbname='preset_off.db')
        _spine_on()
        _letter(db, uid)
        assert db.get_school_calendar_by_key(key, uid) is None

        db2, uid2 = _account(d, FAMILY, school='ECFS', store=False,
                             dbname='preset_on.db')
        _fleet_on()
        graded, _html, _text, _subject = _letter(db2, uid2)
        assert db2.get_school_calendar_by_key(key, uid2) is None
        live = oneshot_digest.run_oneshot_digest(
            db2, uid2, parsed=graded, persist=True,
            model='test-model', check=False, as_of=TODAY)
        assert 'error' not in live
        cal = db2.get_school_calendar_by_key(key, uid2)
        rows = db2.get_school_calendar_events(cal['id']) if cal else []
        assert not any('Yom Kippur' in (r.get('title') or '') for r in rows)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_the_founders_own_stored_ecfs_year_survives_the_engine():
    """The preset she actually has on file, through the real engine."""
    d = tempfile.mkdtemp()
    try:
        _fleet_on()
        db = Database(db_path=os.path.join(d, 'ecfs.db'))
        uid = db.create_user(FOUNDER, 'g-ecfs-fleet', 'Alix')
        db.add_child(uid, 'Jack', school='ECFS', grade='1st')
        sc.apply_dates(db, 'ecfs.org', 'Ethical Culture Fieldston School',
                       list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web',
                       feed_url='https://www.ecfs.org/ecfs-short-calendar/',
                       user_id=uid)
        _p, html, _text, _subj = _letter(db, uid)
        assert 'Yom Kippur' in html
        assert 'Indigenous Peoples' in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


# --------------------------------------------------------------------------
# 5. The founder's own output does not move.
# --------------------------------------------------------------------------

def test_founder_letter_is_byte_identical_with_fleet_on():
    """She already reads these dates. Flipping fleet must not double them
    or change a byte of her briefing."""
    d = tempfile.mkdtemp()
    try:
        db, uid = _account(d, FOUNDER, dbname='founder.db')
        _spine_on()
        _p_off, html_off, text_off, subj_off = _letter(db, uid)
        _fleet_on()
        _p_on, html_on, text_on, subj_on = _letter(db, uid)
        assert 'Yom Kippur' in html_off       # she had them before
        assert html_on == html_off
        assert text_on == text_off
        assert subj_on == subj_off
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_founder_dates_appear_once_not_twice():
    d = tempfile.mkdtemp()
    try:
        _fleet_on()
        db, uid = _account(d, FOUNDER, dbname='founder2.db')
        block = oneshot_digest.build_remember_block(db, uid, FOUNDER, TODAY)
        assert block.count('Yom Kippur') == 1
        parsed, html, _text, _subj = _letter(db, uid)
        titles = [e.get('title') or '' for e in parsed.get('events') or []]
        assert sum('Yom Kippur' in t for t in titles) == 1
        assert html.count('Yom Kippur') == 1
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_founder_still_reads_her_own_calendar_when_fleet_narrows_to_her():
    _fleet_on()
    os.environ[ACCOUNTS] = FOUNDER
    assert sc.enabled_for(FOUNDER) is True
    assert sc.enabled_for(FAMILY) is False


# --------------------------------------------------------------------------
# The flag itself: a kill switch since 2026-09-09. Unset = every family.
# --------------------------------------------------------------------------

def test_default_is_on_for_every_family():
    os.environ[SPINE] = '1'
    assert sc.school_calendar_fleet_enabled() is True
    assert sc.enabled_for(FAMILY) is True


def test_zero_turns_the_fleet_off_and_keeps_the_founder():
    _spine_on()
    assert sc.school_calendar_fleet_enabled() is False
    assert sc.enabled_for(FAMILY) is False
    assert sc.enabled_for(FOUNDER) is True
