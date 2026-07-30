"""CLOSURE_DAY_MERGE_ABSTAIN (default OFF) — two no-school days are two facts.

THE DEFECT (reproduced at the render layer before anything was changed, with
CLOSURE_SCHEDULE_CHANGE_ROUTING=1 and two consecutive no-school days):

    rendered rows containing 'no school': 1
      | ... Coming Up  Wed, Sep 23  Family  No school No school ...
      date token 'Sep 23' in bytes: True
      date token 'Sep 24' in bytes: False

`digest_sender._v2_dedup_events`' closure branch correctly keeps BOTH days (that
protection shipped with CLOSURE_SCHEDULE_CHANGE_ROUTING). The FINAL
`consolidate_event_lists` call in `_generate_html_v2` then merged them anyway,
because `event_consolidation._same_event`'s NON-CAMP branch has no date gate at
all — deliberately, so a re-scanned invite with a drifted date still folds
("Dates may differ" is that branch's own comment).

THE RULE CHOSEN (narrowest that fixes the class): abstain from merging when
BOTH rows are closure-class (their titles say school is not in session) AND
both carry a real calendar day AND those days differ. Everything else — an
early dismissal beside a closure, a spirit day, a camp first-day, a drifted
birthday invite, a dateless prep row folding into its dated parent, two closure
rows on the SAME day — keeps behaving exactly as it does today.

REJECTED: a blunt date gate on the non-camp branch. That branch exists to fold
one thing announced across emails with drifting dates; gating it on the date
would un-fold rows that currently fold correctly (the Radar failure signature:
89-108 rows where 18 were right). The camp controls below pin that.

PRODUCT ANSWER for a three-day break: THREE rows, one per day. Each day is a
separate childcare decision, and it is what the parser's own rule 7c promises
("ONE ENTRY PER DATE"). Range-collapsing ("No school Sep 23-25") would need new
display machinery, and the existing series line ('Runs daily through ...') is
deliberately unreachable for Family closure rows — `_single_registered_kid`
returns '' for them precisely so consecutive whole-school notices can't chain
into a fake series (red-team 2026-07-28).
"""
import copy
import datetime
import os
import re
import uuid

import pytest
import pytz

import event_consolidation as ec
from digest_sender import DigestSender

NY = pytz.timezone('America/New_York')
NOW = NY.localize(datetime.datetime(2026, 9, 1, 7, 0))
REG = frozenset({'caroline', 'jack', 'lucie'})

_FLAGS = ('CLOSURE_DAY_MERGE_ABSTAIN', 'CLOSURE_SCHEDULE_CHANGE_ROUTING',
          'CAMP_SERIES_FOLD', 'CAMP_THEME_DAY_COLLAPSE',
          'CONSOLIDATION_OVERMERGE_GUARD', 'CAMP_PREP_FOLD')


@pytest.fixture(autouse=True)
def _clean_env():
    saved = {k: os.environ.get(k) for k in _FLAGS}
    for k in _FLAGS:
        os.environ.pop(k, None)
    yield
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def _abstain_on():
    os.environ['CLOSURE_DAY_MERGE_ABSTAIN'] = '1'


# ---------------------------------------------------------------------------
# render layer — the acceptance surface (rendered bytes, not parser dicts)
# ---------------------------------------------------------------------------

@pytest.fixture
def sender(temp_db):
    email = f'cda-{uuid.uuid4().hex[:8]}@example.com'
    uid = temp_db.create_user(email, uuid.uuid4().hex, 'Pat')
    temp_db.update_user(uid, timezone='America/New_York')
    temp_db.add_child(uid, 'Caroline', grade='2', school='Maple Elementary')

    def _mk():
        s = DigestSender(None, 'https://dailynest.io', temp_db, user_id=uid)
        s._v2_local_now_cache = NOW
        return s
    return _mk


def _stored(date_iso, change='No school'):
    """A schedule_change as main.py persisted it and re-loaded into coming_up."""
    return {'title': change, 'start_time': date_iso, 'child_name': 'Family',
            'memory_type': 'schedule_change', 'source_email_id': 'm-closures',
            'id': f'sc-{date_iso}', 'event_id': f'sc-{date_iso}'}


def _closure_parsed(days, change='No school'):
    iso = [f'2026-09-{d}' for d in days]
    return {'summary': '', 'events': [], 'action_items': [], 'items_to_bring': [],
            'schedule_changes': [{'change': change, 'date': d, 'type': 'closure',
                                  'child': 'Family'} for d in iso],
            'coming_up': [_stored(d, change) for d in iso]}


def _rows_with(html, needle):
    """The rendered <tr> rows whose visible text mentions `needle`."""
    out = []
    for r in re.findall(r'<tr[^>]*>.*?</tr>', html, re.S | re.I):
        if needle.lower() in r.lower():
            out.append(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', r)).strip())
    return out


def test_flag_off_still_collapses_two_no_school_days(sender):
    """PIN THE DEFECT so the flag boundary is real: with the abstain flag OFF the
    rendered bytes are what ships today — ONE row, Sep 24 nowhere in the digest."""
    os.environ['CLOSURE_SCHEDULE_CHANGE_ROUTING'] = '1'
    html = sender()._generate_html_v2(_closure_parsed((23, 24)), email_count=3)
    assert len(_rows_with(html, 'no school')) == 1
    assert 'Sep 23' in html
    assert 'Sep 24' not in html


def test_two_consecutive_no_school_days_render_as_two_rows(sender):
    """THE FIX, at the render layer. Two days off = two rows = two days of
    childcare planned."""
    os.environ['CLOSURE_SCHEDULE_CHANGE_ROUTING'] = '1'
    _abstain_on()
    html = sender()._generate_html_v2(_closure_parsed((23, 24)), email_count=3)
    rows = _rows_with(html, 'no school')
    assert len(rows) == 2, rows
    assert 'Sep 23' in html and 'Sep 24' in html


def test_three_day_break_renders_three_rows(sender):
    """One row per day — see the module docstring for why a range is not the
    answer here."""
    os.environ['CLOSURE_SCHEDULE_CHANGE_ROUTING'] = '1'
    _abstain_on()
    html = sender()._generate_html_v2(_closure_parsed((23, 24, 25)), email_count=4)
    assert len(_rows_with(html, 'no school')) == 3
    for tok in ('Sep 23', 'Sep 24', 'Sep 25'):
        assert tok in html, tok


def test_two_day_conference_pair_renders_as_two_rows(sender):
    """The back-to-school shape that motivated this: a Thu+Fri conference pair.
    Different closure vocabulary, same requirement."""
    os.environ['CLOSURE_SCHEDULE_CHANGE_ROUTING'] = '1'
    _abstain_on()
    html = sender()._generate_html_v2(
        _closure_parsed((24, 25), change='No school: conference day'),
        email_count=3)
    assert len(_rows_with(html, 'conference day')) == 2
    assert 'Sep 24' in html and 'Sep 25' in html


def test_closure_plus_early_dismissal_on_adjacent_days_both_render(sender):
    """An early dismissal is NOT closure-class (rule 7c leaves half-days alone),
    so the abstain needs BOTH sides closure-shaped and never fires here. Identical
    with the flag on and off: the closure row and the early-dismissal row both
    render, neither swallows the other."""
    os.environ['CLOSURE_SCHEDULE_CHANGE_ROUTING'] = '1'
    parsed = {
        'summary': '', 'events': [], 'action_items': [], 'items_to_bring': [],
        'schedule_changes': [
            {'change': 'No school', 'date': '2026-09-23', 'type': 'closure',
             'child': 'Family'},
            {'change': 'Early dismissal at 12:00pm for all grades',
             'date': '2026-09-24', 'type': 'early_dismissal', 'child': 'Family'}],
        'coming_up': [_stored('2026-09-23'),
                      _stored('2026-09-24',
                              'Early dismissal at 12:00pm for all grades')]}
    seen = []
    for flag in (None, '1'):
        if flag:
            _abstain_on()
        else:
            os.environ.pop('CLOSURE_DAY_MERGE_ABSTAIN', None)
        html = sender()._generate_html_v2(copy.deepcopy(parsed), email_count=3)
        seen.append((len(_rows_with(html, 'no school')),
                     len(_rows_with(html, 'early dismissal')),
                     'Sep 23' in html, 'Sep 24' in html))
    assert seen[0] == seen[1] == (1, 1, True, True), seen


def test_early_dismissal_and_closure_on_the_SAME_day_are_unchanged(sender):
    """Same day = the abstain cannot fire (it needs the days to DIFFER). Both
    notices still reach the parent, flag on or off."""
    os.environ['CLOSURE_SCHEDULE_CHANGE_ROUTING'] = '1'
    parsed = {
        'summary': '', 'events': [], 'action_items': [], 'items_to_bring': [],
        'schedule_changes': [
            {'change': 'No school for grades K-2', 'date': '2026-09-23',
             'type': 'closure', 'child': 'Family'},
            {'change': 'Early dismissal at 12:00pm for grades 3-5',
             'date': '2026-09-23', 'type': 'early_dismissal', 'child': 'Family'}],
        'coming_up': [_stored('2026-09-23', 'No school for grades K-2'),
                      _stored('2026-09-23',
                              'Early dismissal at 12:00pm for grades 3-5')]}
    seen = []
    for flag in (None, '1'):
        if flag:
            _abstain_on()
        else:
            os.environ.pop('CLOSURE_DAY_MERGE_ABSTAIN', None)
        html = sender()._generate_html_v2(copy.deepcopy(parsed), email_count=3)
        seen.append((len(_rows_with(html, 'no school')),
                     len(_rows_with(html, 'early dismissal'))))
    assert seen[0] == seen[1], seen


# ---------------------------------------------------------------------------
# THE REGRESSION THAT MATTERS MOST — camp folding must be untouched
# ---------------------------------------------------------------------------

def _camp(title, date, child='Caroline', eid=None,
          sender_addr='Ramapo Camp <office@ramapocamp.com>'):
    return {'title': title, 'start_time': f'{date} 00:00', 'child_name': child,
            'source_sender': sender_addr, 'source_email_id': f'em-{date}',
            'source_subject': f'{title} update', 'activity_type': 'camp',
            'id': eid or f'ev-{date}', 'description': ''}


def _swim_week():
    return [_camp("Caroline's Swim Class", f'2026-07-{d}') for d in (28, 29, 30, 31)]


def test_camp_series_across_emails_with_drifting_dates_still_folds():
    """PIN HARD. One camp activity arriving in four separate daily emails, four
    different dates, folds to ONE group — with the closure abstain ON."""
    os.environ['CAMP_SERIES_FOLD'] = '1'
    _abstain_on()
    assert len(ec.group_events(_swim_week(), REG)) == 1


def test_camp_series_fold_identical_with_the_abstain_on_and_off():
    """Byte-for-byte the same survivor, flag on or off: same date, same visible
    dates line. The abstain must be invisible to this path."""
    os.environ['CAMP_SERIES_FOLD'] = '1'
    out = []
    for on in (False, True):
        if on:
            _abstain_on()
        else:
            os.environ.pop('CLOSURE_DAY_MERGE_ABSTAIN', None)
        groups = ec.group_events(_swim_week(), REG)
        s = ec.select_survivor(groups[0], allow_series=True, reg_lowers=REG,
                               today_iso='2026-06-01')
        out.append((len(groups), s['start_time'][:10], s['_folded_lines'][0]))
    assert out[0] == out[1] == (1, '2026-07-28', 'Runs daily through Fri Jul 31')


def test_camp_theme_day_drift_across_adjacent_days_still_folds():
    """The 1-day drift collapse (one whole-camp theme day whose per-kid relative
    dates drifted) is unaffected."""
    os.environ['CAMP_THEME_DAY_COLLAPSE'] = '1'
    _abstain_on()
    rows = [_camp('Water Day (Week 3)', '2026-07-15', child='Lucie', eid='a'),
            _camp('Water Day (Week 3)', '2026-07-16', child='Jack', eid='b')]
    assert len(ec.group_events(rows, REG)) == 1


def test_non_camp_drifted_invite_still_folds():
    """The non-camp branch's whole reason to exist: one birthday invite re-scanned
    with a drifted date is still ONE event with the abstain on."""
    _abstain_on()
    rows = [{'title': "Russell's Birthday Party", 'start_time': '2026-06-04 15:00',
             'child_name': 'Jack', 'source_sender': 'Mom <mom@example.com>',
             'source_email_id': 'e1', 'id': 'r1'},
            {'title': "Russell's Birthday Party", 'start_time': '2026-06-07 15:00',
             'child_name': 'Jack', 'source_sender': 'Mom <mom@example.com>',
             'source_email_id': 'e2', 'id': 'r2'}]
    assert len(ec.group_events(rows, REG)) == 1


def test_camp_closed_is_not_school_closure_vocabulary():
    """"Camp Closed" is deliberately NOT in the closure vocabulary (which is
    school-specific), so the abstain cannot reach the camp branch through it.
    Documents the blast radius rather than asserting a behaviour change."""
    from digest_sender import _is_closure_text
    assert not _is_closure_text('Camp Closed')
    assert not _is_closure_text('Early dismissal at 12:00pm')
    assert not _is_closure_text('Spirit Day')
    assert not _is_closure_text('Picture Day')
    assert _is_closure_text('No school')
    assert _is_closure_text('No school: professional development day')
    assert _is_closure_text('School closed for conference day')


# ---------------------------------------------------------------------------
# the predicate itself
# ---------------------------------------------------------------------------

def _sc(date, change='No school'):
    return {'title': change, 'start_time': f'{date} 00:00', 'child_name': 'Family',
            'source_sender': 'Maple <office@maple.org>',
            'source_email_id': 'm-closures', 'id': f'sc-{date}'}


def test_same_event_off_merges_two_closure_days():
    assert ec._same_event(_sc('2026-09-23'), _sc('2026-09-24')) is True


def test_same_event_on_refuses_two_closure_days():
    _abstain_on()
    assert ec._same_event(_sc('2026-09-23'), _sc('2026-09-24')) is False


def test_same_day_closure_twins_still_merge_with_the_flag_on():
    """The same-day twin dedup (the model's event copy of a schedule_change) is
    the behaviour we want to KEEP. The abstain requires the days to differ."""
    _abstain_on()
    assert ec._same_event(_sc('2026-09-23'), _sc('2026-09-23', 'No School')) is True


def test_a_dateless_side_never_triggers_the_abstain():
    """'' != a real date must not read as 'different days' — a dateless
    prep/logistics row still folds into its dated parent."""
    _abstain_on()
    a = _sc('2026-09-23')
    b = dict(_sc('2026-09-24'))
    b['start_time'] = ''
    b['date'] = ''
    assert ec._same_event(a, b) is True


def test_one_closure_one_non_closure_on_different_days_is_unchanged():
    _abstain_on()
    other = {'title': 'No school', 'start_time': '2026-09-23 00:00',
             'child_name': 'Family', 'source_sender': 'Maple <office@maple.org>',
             'source_email_id': 'm1', 'id': 'x1'}
    spirit = {'title': 'Spirit Day', 'start_time': '2026-09-24 00:00',
              'child_name': 'Family', 'source_sender': 'Maple <office@maple.org>',
              'source_email_id': 'm2', 'id': 'x2'}
    assert ec._same_event(other, spirit) is False   # disjoint tokens, as today


def test_flag_reads_env_at_call_time():
    os.environ.pop('CLOSURE_DAY_MERGE_ABSTAIN', None)
    assert ec._closure_day_merge_abstain_enabled() is False
    for val in ('1', 'true', 'YES', 'On'):
        os.environ['CLOSURE_DAY_MERGE_ABSTAIN'] = val
        assert ec._closure_day_merge_abstain_enabled() is True
    os.environ['CLOSURE_DAY_MERGE_ABSTAIN'] = '0'
    assert ec._closure_day_merge_abstain_enabled() is False


def test_is_closure_row_fails_open_on_garbage():
    """Fail-open: an unreadable row is 'not closure-class', which means the merge
    rules behave exactly as they do today. Never raises into the pipeline."""
    _abstain_on()

    class _Bad(dict):
        def get(self, *a, **k):
            raise RuntimeError('boom')

    assert ec._is_closure_row(_Bad()) is False


def test_the_abstain_is_independent_of_closure_schedule_change_routing():
    """R6: two switches, two rollbacks. The abstain does not read the routing
    flag, and the routing flag does not activate the abstain."""
    os.environ['CLOSURE_SCHEDULE_CHANGE_ROUTING'] = '1'
    os.environ.pop('CLOSURE_DAY_MERGE_ABSTAIN', None)
    assert ec._closure_day_merge_abstain_enabled() is False
    assert ec._same_event(_sc('2026-09-23'), _sc('2026-09-24')) is True
    os.environ.pop('CLOSURE_SCHEDULE_CHANGE_ROUTING', None)
    _abstain_on()
    assert ec._same_event(_sc('2026-09-23'), _sc('2026-09-24')) is False
