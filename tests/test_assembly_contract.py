"""ASSEMBLY CONTRACT — the digest's non-negotiable promises as CI rails (C1-C8).

Tonight's production bugs (2026-07-06) all broke a promise the email builder is
supposed to keep: a hidden item resurrected on its event day, a subject that led
with content the body had filtered out, a hero that said "Nothing on the radar"
above a populated list, a date amputated off the one sentence it was selected
for. Each was a pass-ordering / survivor-truth failure, not a copy bug.

This suite encodes those promises as checks against the REAL render path
(DigestSender + a stub-DB / fixture parsed_data, the way test_hide_authority.py
and test_subject_voice.py drive it), so the upcoming stage migration fails CI
here instead of reaching a parent. Contracts:

  C1 HIDE AUTHORITY   — a DB row hidden (hidden_at set, user_unhidden_at NULL)
                        appears in NO surface (body, subject, preheader, hero,
                        narrative). user_unhidden_at set -> MAY render.
  C2 RESURRECTION BAN — an item removed by an early pass (dismissed / hidden)
                        does not reappear via the today safety-net even when its
                        date == today.
  C3 SURFACE TRUTH    — the subject-lead / preheader / hero name only content
                        present in the final rendered body; "+ N more" == body
                        op-row count minus the lead.
  C4 NO SILENT DROPS  — a filter-removed item ends recoverable: its DB row keeps
                        hidden_at + hidden_reason (and shows in the Hidden-footer
                        query). Nothing vanishes traceless.
  C5 FACT PRESERVATION— a stored title/description ending in a date/time/$ keeps
                        the fact in the body, both FACT_PRESERVING_TRUNCATION
                        states (prod = on).
  C6 IDEMPOTENCE      — bucket-build + render twice on deep copies of one
                        parsed_data yields identical HTML.
  C7 HEADLINE COHERENCE — today+tomorrow empty with a future item never renders
                        "Nothing on the radar" / "All clear" (cohort, HERO_HORIZON
                        on); a subject "+ N more" matches the rendered op-row count.
  C8 RECOVERABILITY OF NEW HIDES — a row hidden DURING the render run always
                        carries a hidden_reason string, never a NULL reason with
                        hidden_at set.

Every test pins the env flags to PROD state (HIDE_AUTHORITY_ENABLED=1,
FACT_PRESERVING_TRUNCATION=1, SUBJECT_VOICE/HERO_HORIZON default-on for the
cohort) and freezes "now" via _v2_local_now_cache — deterministic, no reliance
on the wall clock.
"""
import copy
import html as _html
import re
import sqlite3
import uuid

import pytz
import pytest

from database import Database
from digest_sender import DigestSender


# --------------------------------------------------------------------------- #
#  Frozen clock + cohort constants
# --------------------------------------------------------------------------- #

# Monday 2026-07-06 07:00 ET — same anchor as test_subject_voice / hero_horizon,
# so weekday names ("Thursday") and today/tomorrow framing are stable.
_TZ = pytz.timezone('America/New_York')
NOW = _TZ.localize(__import__('datetime').datetime(2026, 7, 6, 7, 0))
TODAY = '2026-07-06'
TOMORROW = '2026-07-07'
THU = '2026-07-09'          # Favorite Team Day in the founder's hero case
FAR = '2026-07-20'          # beyond the 6-day countdown window

COHORT = 'alixgrosbard@gmail.com'      # SUBJECT_VOICE + HERO_HORIZON cohort
NONCOHORT = 'nobody@else.com'          # mechanical lever only

# The verified prod fact-string (joshgold row d0efca19): the 180-char cut once
# amputated the trailing date it was chosen for.
TADS = 'Pay the deposit before 11:00 a.m. Central on 7/14/2026'


@pytest.fixture
def prod_flags(monkeypatch):
    """PROD env state. HIDE_AUTHORITY + FACT_PRESERVING on; SUBJECT_VOICE /
    HERO_HORIZON / SUBJECT_LEAD left unset = default-on for the cohort."""
    monkeypatch.setenv('HIDE_AUTHORITY_ENABLED', '1')
    monkeypatch.setenv('FACT_PRESERVING_TRUNCATION', '1')
    monkeypatch.delenv('SUBJECT_VOICE_ENABLED', raising=False)
    monkeypatch.delenv('HERO_HORIZON_ENABLED', raising=False)
    monkeypatch.delenv('SUBJECT_LEAD_ENABLED', raising=False)
    return monkeypatch


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'assembly.db'))


# --------------------------------------------------------------------------- #
#  Render-path drivers (mirror test_subject_voice's integration _sender/_subj)
# --------------------------------------------------------------------------- #

def _sender(database, email=NONCOHORT, uid='u1'):
    s = DigestSender(None, 'https://dailynest.io', database, user_id=uid)
    s._cached_user_email = email
    s._use_v2_layout = True
    s._v2_local_now_cache = NOW          # freeze "now" for the whole render
    s._v2_now_local = lambda: NOW
    return s


def _render(sender, parsed):
    """Real send order: HTML first (records survivors + caches the voice/hero
    decisions), then the subject. Returns (html, subject)."""
    n = len(parsed.get('events') or []) + len(parsed.get('action_items') or [])
    html = sender._generate_html_v2(copy.deepcopy(parsed), n)
    subject = sender._generate_subject_v2(copy.deepcopy(parsed))
    return html, subject


_PREHEADER_RE = re.compile(r'display:none[^>]*>(.*?)</div>', re.S)


def _preheader(html):
    m = _PREHEADER_RE.search(html)
    if not m:
        return ''
    return _html.unescape(m.group(1)).replace('\xa0', ' ').strip()


def _visible_text(html):
    """All rendered text EXCEPT the hidden preheader div — the parent-visible
    surface (body rows, hero, narrative, footer)."""
    body = _PREHEADER_RE.sub('', html)
    return _html.unescape(re.sub(r'<[^>]+>', ' ', body))


def _all_surfaces(html, subject):
    """Concatenate every surface a hidden item must be absent from: subject,
    preheader, and the visible body (hero + narrative + rows + footer)."""
    return f'{subject}\n{_preheader(html)}\n{_visible_text(html)}'


# --------------------------------------------------------------------------- #
#  Seed helpers (org-prefixed / Family / comma multi-kid shapes)
# --------------------------------------------------------------------------- #

def _seed_event(database, uid, title, when=TODAY + ' 09:00', child='Jack',
                hidden=None):
    eid = str(uuid.uuid4())
    database.add_pending_event(event_id=eid, title=title, start_time=when,
                               child_name=child, user_id=uid)
    if hidden:
        database.mark_event_hidden(uid, eid, hidden)
    return eid


def _seed_action(database, uid, task, deadline=TODAY, child='Family',
                 hidden=None):
    aid = str(uuid.uuid4())
    database.add_action_item(item_id=aid, task=task, user_id=uid,
                             deadline=deadline, child_name=child)
    if hidden:
        database.mark_action_hidden(uid, aid, hidden)
    return aid


def _row_hide_state(database, table, id_col, item_id):
    with database._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            f"SELECT hidden_at, hidden_reason, dismissed_at FROM {table} "
            f"WHERE {id_col}=?", (item_id,)).fetchone()
    return dict(r) if r else None


def _only_control(title=TODAY):
    """A minimal one-item parsed_data whose single visible event is 'Field Day'
    today — the render never goes fully empty, so hidden items can't hide behind
    an empty-state."""
    return {'events': [{'title': 'Field Day', 'date': TODAY + ' 09:00',
                        'child': 'Jack'}],
            'action_items': [], 'schedule_changes': [], 'items_to_bring': []}


# =========================================================================== #
#  C1 — HIDE AUTHORITY: a hidden DB row appears in NO surface.
# =========================================================================== #

def test_c1_hidden_today_event_absent_from_all_surfaces(prod_flags, db):
    _seed_event(db, 'u1', 'Field Day')                       # visible control
    _seed_event(db, 'u1', 'Kalahari Water Park Promo', hidden='family_noise')
    html, subject = _render(_sender(db, NONCOHORT), _only_control())
    surfaces = _all_surfaces(html, subject)
    assert 'Field Day' in _visible_text(html)                # control survives
    assert 'Kalahari' not in surfaces                        # hidden -> nowhere


def test_c1_hidden_today_action_absent_from_all_surfaces(prod_flags, db):
    # today-net re-injection path: the action lives ONLY in the DB (fresh parse
    # found nothing), hidden. It must not surface anywhere.
    _seed_action(db, 'u1', 'Pack lunch for the trip', child='Jack')
    _seed_action(db, 'u1', 'Shop the 40 percent off sale', hidden='marketing_sender')
    parsed = {'events': [], 'action_items': [
        {'task': 'Pack lunch for the trip', 'deadline': TODAY, 'child': 'Jack'}],
        'schedule_changes': [], 'items_to_bring': []}
    html, subject = _render(_sender(db, NONCOHORT), parsed)
    surfaces = _all_surfaces(html, subject)
    assert 'Pack lunch' in _visible_text(html)
    assert '40 percent' not in surfaces


def test_c1_user_unhidden_row_may_render(prod_flags, db):
    # A row the user explicitly recovered (Add button -> unhide_event, which
    # clears hidden_at and stamps user_unhidden_at) MAY render again. This is
    # the real recovery shape; hidden_at is NULL after unhide, so no downstream
    # hidden-detection guard drops it.
    eid = _seed_event(db, 'u1', 'User Re-Added Camp Picnic', hidden='family_noise')
    db.unhide_event('u1', eid)
    html, _ = _render(_sender(db, NONCOHORT), _only_control())
    assert 'User Re-Added Camp Picnic' in _visible_text(html)


# =========================================================================== #
#  C2 — RESURRECTION BAN: an early-pass removal never returns via the today net.
# =========================================================================== #

@pytest.mark.parametrize('kind,reason', [
    ('dismissed', None),
    ('hidden', 'family_noise'),
    ('hidden', 'judge_relevance'),
])
def test_c2_removed_today_event_not_resurrected(prod_flags, db, kind, reason):
    _seed_event(db, 'u1', 'Field Day')                        # control
    eid = _seed_event(db, 'u1', 'Removed Today Thing')
    if kind == 'dismissed':
        db.dismiss_event('u1', eid)
    else:
        db.mark_event_hidden('u1', eid, reason)
    # The removed item is absent from parsed_data (an early pass took it out);
    # only the DB still holds it. The today safety-net must not restore it.
    html, subject = _render(_sender(db, NONCOHORT), _only_control())
    surfaces = _all_surfaces(html, subject)
    assert 'Field Day' in _visible_text(html)
    assert 'Removed Today Thing' not in surfaces


# =========================================================================== #
#  C3 — SURFACE TRUTH: subject / preheader / hero name only rendered content.
# =========================================================================== #

def test_c3_mechanical_subject_lead_and_count_match_body(prod_flags, db, monkeypatch):
    # Voice killed -> the mechanical "Today: <lead> + N more" lever (the voice
    # went FLEET on 2026-07-06, so the mechanical path is exercised via the
    # kill switch rather than a non-cohort address).
    monkeypatch.setenv('SUBJECT_VOICE_ENABLED', 'off')
    parsed = {
        'events': [{'title': 'Field Day', 'date': TODAY + ' 09:00', 'child': 'Jack'},
                   {'title': 'Pizza Lunch', 'date': TODAY + ' 12:00', 'child': 'Lucie'}],
        'action_items': [{'task': 'Submit camp health forms', 'deadline': TODAY,
                          'child': 'Benji'}],
        'schedule_changes': [], 'items_to_bring': []}
    sender = _sender(db, NONCOHORT)
    html, subject = _render(sender, parsed)
    body = _visible_text(html)
    # The named lead is real body content.
    assert subject.startswith('Today: ')
    lead = subject.split('Today: ', 1)[1].split(' + ')[0].strip()
    assert lead in body
    # "+ N more" == rendered op-row count minus the lead itself.
    m = re.search(r'\+ (\d+) more', subject)
    assert m, f'expected a +N more count in {subject!r}'
    assert int(m.group(1)) + 1 == sender._v2_rendered_op_row_count


def test_c3_preheader_leads_from_body_survivor(prod_flags, db):
    # The hidden action must never headline the preheader; the surviving action
    # (or event) must.
    _seed_action(db, 'u1', 'Shop the 40 percent off sale', hidden='marketing_sender')
    parsed = {'events': [], 'action_items': [
        {'task': 'Submit camp health forms', 'deadline': TODAY, 'child': 'Benji'}],
        'schedule_changes': [], 'items_to_bring': []}
    html, _ = _render(_sender(db, NONCOHORT), parsed)
    pre = _preheader(html)
    assert '40 percent' not in pre
    assert 'camp health forms' in pre.lower()


def test_c3_voice_subject_names_body_content(prod_flags, db):
    # Cohort -> assistant-voice sentence. Whatever it names must be in the body.
    parsed = {'events': [{'title': 'First day of camp', 'date': TODAY + ' 09:00',
                          'child': 'Sadie'}],
              'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    html, subject = _render(_sender(db, COHORT), parsed)
    assert subject == "Sadie's first day of camp is today"
    assert 'camp' in _visible_text(html).lower()


# =========================================================================== #
#  C4 — NO SILENT DROPS: a filter-removed item stays recoverable.
# =========================================================================== #

def test_c4_render_sanity_removal_is_recoverable(prod_flags, db):
    # A whole-title calendar-boilerplate action fails render sanity and is
    # routed to the recoverable Hidden mechanism, not silently dropped.
    aid = _seed_action(db, 'u1', 'Add the June 12 event to your calendar')
    parsed = {'events': [], 'action_items': [
        {'task': 'Add the June 12 event to your calendar', 'deadline': TODAY,
         'child': 'Family', '_action_id': aid}],
        'schedule_changes': [], 'items_to_bring': []}
    _render(_sender(db, NONCOHORT), parsed)
    # Branch A: the DB row carries hidden_at + a hidden_reason (recoverable).
    state = _row_hide_state(db, 'action_items', 'item_id', aid)
    assert state['hidden_at'] is not None
    assert state['hidden_reason'] == 'render_sanity'
    assert state['dismissed_at'] is None            # hidden, not deleted
    # Branch B: it also surfaces in the Hidden-footer query.
    footer = db.get_hidden_items_for_user_since('u1', '2000-01-01')
    assert any(a.get('task') == 'Add the June 12 event to your calendar'
               for a in footer['actions'])


# =========================================================================== #
#  C5 — FACT PRESERVATION: a trailing date/time/$ survives into the body.
# =========================================================================== #

@pytest.mark.parametrize('fact_flag', ['0', '1'])   # prod = '1'
def test_c5_trailing_fact_preserved_both_flag_states(prod_flags, db, fact_flag):
    prod_flags.setenv('FACT_PRESERVING_TRUNCATION', fact_flag)
    _seed_event(db, 'u1', TADS, child='Jack')
    parsed = {'events': [{'title': TADS, 'date': TODAY + ' 09:00', 'child': 'Jack'}],
              'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    html, _ = _render(_sender(db, NONCOHORT), parsed)
    body = _visible_text(html)
    # The fact is intact somewhere in the body (in the row, or a day header).
    assert '7/14/2026' in body
    assert '11:00' in body
    assert 'on…' not in body and 'on...' not in body      # never amputated


# =========================================================================== #
#  C6 — IDEMPOTENCE: two renders of one parsed_data are byte-identical.
# =========================================================================== #

def test_c6_render_is_idempotent_cohort():
    # db=None isolates the render from any DB side-effect, so a second render on
    # a deep copy must be byte-for-byte identical (catches order-dependent /
    # stateful passes — the double-dedup tell).
    import os
    os.environ['HIDE_AUTHORITY_ENABLED'] = '1'
    os.environ['FACT_PRESERVING_TRUNCATION'] = '1'
    os.environ.pop('SUBJECT_VOICE_ENABLED', None)
    os.environ.pop('HERO_HORIZON_ENABLED', None)
    parsed = {
        'events': [{'title': 'Field Day', 'date': TODAY + ' 09:00', 'child': 'Jack'},
                   {'title': 'Camp Walden Picnic', 'date': FAR, 'child': 'Lucie'}],
        'action_items': [{'task': 'Submit camp health forms', 'deadline': TODAY,
                          'child': 'Benji'}],
        'schedule_changes': [], 'items_to_bring': []}
    a = _sender(None, COHORT)._generate_html_v2(copy.deepcopy(parsed), 3)
    b = _sender(None, COHORT)._generate_html_v2(copy.deepcopy(parsed), 3)
    assert a == b


# =========================================================================== #
#  C7 — HEADLINE COHERENCE: never contradict a populated body.
# =========================================================================== #

def test_c7_empty_today_future_item_no_all_clear(prod_flags, db):
    # Cohort, HERO_HORIZON on. today+tomorrow empty, a Thursday item exists ->
    # the hero counts down; it must never say "Nothing on the radar" / "All
    # clear" above the populated This Week list.
    parsed = {'events': [{'title': 'Favorite Team Day', 'date': THU,
                          'child': 'Jack,Lucie'}],
              'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    sender = _sender(db, COHORT)
    html, _ = _render(sender, parsed)
    body = _visible_text(html)
    assert 'Nothing on the radar' not in body
    assert 'All clear' not in body
    assert 'Nothing until' in body                  # the coherent countdown copy


def test_c7_subject_count_never_exceeds_rendered_rows(prod_flags, db):
    # Any "+ N more" in the subject must equal the rendered op-row count minus
    # the lead — never an over-claim from raw pre-fold buckets.
    parsed = {
        'events': [{'title': 'Field Day', 'date': TODAY + ' 09:00', 'child': 'Jack'},
                   {'title': 'Pizza Lunch', 'date': TODAY + ' 12:00', 'child': 'Lucie'},
                   {'title': 'Assembly', 'date': TODAY + ' 14:00', 'child': 'Benji'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    sender = _sender(db, NONCOHORT)
    _, subject = _render(sender, parsed)
    m = re.search(r'\+ (\d+) more', subject)
    if m:
        assert int(m.group(1)) + 1 == sender._v2_rendered_op_row_count


# =========================================================================== #
#  C8 — RECOVERABILITY OF NEW HIDES: a born-hide never has a NULL reason.
# =========================================================================== #

def test_c8_hide_during_render_always_carries_a_reason(prod_flags, db):
    # Any row the render run itself hides (render-sanity born-hide class) must
    # have BOTH hidden_at and a non-NULL hidden_reason — never a half-hide.
    aid = _seed_action(db, 'u1', 'Add the June 12 event to your calendar')
    eid = _seed_event(db, 'u1', 'Add the June 12 event to your calendar',
                      child='Family')
    parsed = {
        'events': [{'title': 'Add the June 12 event to your calendar',
                    'date': TODAY + ' 09:00', 'child': 'Family', '_event_id': eid}],
        'action_items': [{'task': 'Add the June 12 event to your calendar',
                          'deadline': TODAY, 'child': 'Family', '_action_id': aid}],
        'schedule_changes': [], 'items_to_bring': []}
    _render(_sender(db, NONCOHORT), parsed)
    for table, col, iid in (('action_items', 'item_id', aid),
                            ('pending_events', 'event_id', eid)):
        state = _row_hide_state(db, table, col, iid)
        if state['hidden_at'] is not None:
            assert state['hidden_reason'], (
                f'{table} row {iid} hidden with a NULL reason (half-hide)')
