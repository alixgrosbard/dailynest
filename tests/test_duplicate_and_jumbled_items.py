"""Two repair-queue classes from the 2026-07-28 spot-check, fixed at the layer
that CHOSE the rendered bytes (R7) and pinned on the render path (R2).

CLASS A — the same event on two adjacent days.
  Evidence: beckykatzdavis, "the Aug 19 and Aug 20 entries are both labeled as
  the SMNS 2s Playground Playdate for Millie".
  Diagnosis (measured, not inferred — a 9-configuration render matrix): every
  event/event and action/action adjacent-day twin ALREADY collapses today. The
  single surviving shape is an EVENT plus its restatement ACTION one day apart,
  refused by _v2_dedup_action_event_same_email's `a_date != e_date -> keep both`
  line. Fix: that line tolerates a 1-day drift for an EXACT core restatement
  only. Flag CROSS_BIN_RESTATEMENT_DRIFT (default OFF).

CLASS B — two unrelated notices jumbled into one item.
  Evidence: allisonrothbart, "the Aug 13 camp item appears to have two
  completely different dress-up day instructions (Jammin...) jumbled together".
  Diagnosis: two camp notices sharing the prep frame ("Plan and pack X for
  camper for <day> (<theme> dress-up day)") clear the word-overlap bar in
  _v2_dedup_actions (which DROPS one — a real notice lost) and in
  _v2_attach_rsvp_actions_to_events (which nests one under the other — the
  jumble), because the discriminator (the day each title NAMES) is ignored.
  Fix: both predicates abstain when the two titles name DIFFERENT days. Flag
  DISTINCT_DAY_MERGE_ABSTAIN (default OFF).

THE REGRESSION THAT MATTERS MOST is pinned below: a genuine two-day pair — two
distinct consecutive-day events, and consecutive no-school closures — must still
render BOTH days. Neither fix can touch that: Class A only ever drops an ACTION,
and Class B only ever ABSTAINS from a merge.
"""
import os
import re
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_lint as dl
from digest_sender import (DigestSender, titles_name_different_days,
                           _named_days, _dates_within_days)

CLOCK = datetime(2026, 7, 29, 7, 0, 0)      # a Wednesday
SCHOOL = 'office@smns.org'
CAMP = 'office@hamptoncountryday.com'
PLAYDATE = 'SMNS 2s Playground Playdate'
JAM = ("Plan and pack pajamas for camper for Friday July 10th "
       "(Jammin' in our Jammies dress-up day)")
HERO = ("Plan and pack a superhero costume for camper for Thursday July 9th "
        "(Super Hero dress-up day)")
FLAGS = ('CROSS_BIN_RESTATEMENT_DRIFT', 'DISTINCT_DAY_MERGE_ABSTAIN')


# ---------------------------------------------------------------------------
# render harness (same seam as tests/test_render_contract.py)
# ---------------------------------------------------------------------------
class _FullStubDB:
    def __getattr__(self, name):
        if name.startswith('get_'):
            return lambda *a, **k: []
        return lambda *a, **k: None


def _sender():
    s = DigestSender(None, 'https://dailynest.io', _FullStubDB(), user_id='u-test')
    s._render_variant = 'new'
    s._v2_local_now_cache = CLOCK
    s._v2_now_local = lambda: CLOCK
    return s


def _ev(title, date, child='Millie', src='m1', sender=SCHOOL, i=0, **kw):
    row = {'title': title, 'date': date, 'child': child, 'description': '',
           'source_email_id': src, 'gmail_id': src, 'source_sender': sender,
           'source_subject': 'news', 'id': 'e%s' % i}
    row.update(kw)
    return row


def _ac(task, deadline, child='Millie', src='m1', sender=SCHOOL, i=0, **kw):
    row = {'task': task, 'title': task, 'deadline': deadline, 'child': child,
           'source_email_id': src, 'gmail_id': src, 'source_sender': sender,
           'source_subject': 'news', 'id': 'a%s' % i, 'item_type': 'task',
           'urgency': 'normal'}
    row.update(kw)
    return row


def _render(events=(), actions=()):
    """Returns (html, [visible row texts]) through the production seam."""
    pd = {'events': [dict(e) for e in events],
          'action_items': [dict(a) for a in actions],
          'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
          'summary': ''}
    html = _sender()._generate_html_v2(pd, 25)
    rows = [re.sub(r'\s+', ' ', dl._visible_text(m.group(1))).strip()
            for m in dl._ROW_BLOCK_RE.finditer(html)]
    return html, rows


def _flags(monkeypatch, on):
    for f in FLAGS:
        monkeypatch.delenv(f, raising=False)
        if on:
            monkeypatch.setenv(f, '1')


# ---------------------------------------------------------------------------
# the shared helper: which day does a title NAME?
# ---------------------------------------------------------------------------
class TestNamedDays:
    def test_the_two_dressup_notices_name_different_days(self):
        assert titles_name_different_days(JAM, HERO) is True

    def test_symmetric(self):
        assert titles_name_different_days(HERO, JAM) is True

    @pytest.mark.parametrize('a,b', [
        # An AGE is not a day (this is the founder's known-good RSVP fold).
        ("Charlie's 4th Birthday", "RSVP for Charlie's 4th Birthday Party"),
        # A session number is not a day (already guarded by the digit rule).
        ('Camp Week 3 packing list', 'Camp Week 4 packing list'),
        # One side names no day at all -> never abstain.
        ('Pajama Day Friday July 10th', 'Pajama Day'),
        # Same day written two ways.
        ('Field Day Friday July 10th', 'Field day on 7/10'),
        ('Water day Friday the 10th', 'Water day July 10th'),
        # Same weekday, different themes: not this rule's business.
        ('Wacky Wednesday', 'Water Wednesday'),
        # No days anywhere.
        ('Spring Concert', 'Spring Concert reminder'),
        (None, None),
        ('', 'Field Day'),
    ])
    def test_does_not_claim_a_conflict(self, a, b):
        assert titles_name_different_days(a, b) is False

    @pytest.mark.parametrize('a,b', [
        ('Bake sale Monday', 'Bake sale Tuesday'),
        ('Trip July 10th', 'Trip August 10th'),
        ('Trip 7/10', 'Trip 7/11'),
        ('Picture day Tue the 5th', 'Picture day Tue the 6th'),
    ])
    def test_claims_a_conflict(self, a, b):
        assert titles_name_different_days(a, b) is True

    def test_word_containing_a_weekday_prefix_is_not_a_weekday(self):
        # 'sunshine' / 'satellite' / 'monster' must not read as days.
        assert _named_days('Sunshine satellite monster march')[0] == set()

    def test_month_abbreviations_and_ordinals(self):
        assert _named_days('Trip Sept. 3rd')[1] == {(9, 3)}
        assert _named_days('Trip 3 September')[1] == {(9, 3)}

    def test_impossible_day_numbers_are_dropped(self):
        assert _named_days('Camp fee $40 due July 99')[1] == set()

    def test_a_half_day_is_not_january_second(self):
        assert _named_days('Early dismissal 1/2 day')[1] == set()
        assert titles_name_different_days('Early dismissal 1/2 day',
                                          'Field trip July 10th') is False

    def test_fail_safe_on_garbage(self):
        assert titles_name_different_days(object(), object()) is False

    def test_dates_within_days_helper(self):
        assert _dates_within_days('2026-08-19', '2026-08-20', 1) is True
        assert _dates_within_days('2026-08-19', '2026-08-21', 1) is False
        assert _dates_within_days('', '2026-08-21', 1) is False
        assert _dates_within_days('not-a-date', '2026-08-21', 1) is False


# ---------------------------------------------------------------------------
# CLASS A — one event mis-dated onto two adjacent days
# ---------------------------------------------------------------------------
class TestClassASameEventTwoDays:
    EVENTS = (_ev(PLAYDATE, '2026-08-19', i=1),)
    ACTIONS = (_ac(PLAYDATE, '2026-08-20', i=2),)

    def test_flag_off_reproduces_the_defect(self, monkeypatch):
        """The gate: with the flag unset the two rows still ship, exactly as
        they did in the customer's digest."""
        _flags(monkeypatch, False)
        _, rows = _render(self.EVENTS, self.ACTIONS)
        assert len(rows) == 2
        assert sum(PLAYDATE in r for r in rows) == 2

    def test_flag_on_collapses_to_one_row_on_the_events_date(self, monkeypatch):
        _flags(monkeypatch, True)
        html, rows = _render(self.EVENTS, self.ACTIONS)
        assert len(rows) == 1
        assert PLAYDATE in rows[0]
        # The surviving row keeps the EVENT's date (Aug 19, the earlier of the
        # two); the Aug 20 twin is gone from the body entirely.
        assert 'Wed, Aug 19' in rows[0]
        assert 'Aug 20' not in dl._visible_text(html)

    def test_a_genuine_chore_on_the_next_day_is_never_eaten(self, monkeypatch):
        """The abstention that makes this safe: an action carrying a word of its
        own ('RSVP') is not an exact restatement, so both rows ship. This is the
        failure mode of the blunter INSTRUCTION_CROSS_DEDUP flag."""
        _flags(monkeypatch, True)
        _, rows = _render(self.EVENTS,
                          (_ac('RSVP for the ' + PLAYDATE, '2026-08-20', i=2),))
        assert len(rows) == 2
        assert any('RSVP' in r for r in rows)

    def test_a_two_day_drift_is_still_two_rows(self, monkeypatch):
        _flags(monkeypatch, True)
        _, rows = _render(self.EVENTS, (_ac(PLAYDATE, '2026-08-21', i=2),))
        assert len(rows) == 2

    def test_a_different_source_email_is_still_two_rows(self, monkeypatch):
        """The same-email gate is untouched: two emails can be two real things."""
        _flags(monkeypatch, True)
        _, rows = _render(self.EVENTS,
                          (_ac(PLAYDATE, '2026-08-20', src='m2', i=2),))
        assert len(rows) == 2

    def test_two_named_kids_are_still_two_rows(self, monkeypatch):
        _flags(monkeypatch, True)
        _, rows = _render((_ev(PLAYDATE, '2026-08-19', child='Millie', i=1),),
                          (_ac(PLAYDATE, '2026-08-20', child='Ruby', i=2),))
        assert len(rows) == 2


# ---------------------------------------------------------------------------
# THE REGRESSION THAT MATTERS MOST — genuine multi-day things keep every day
# ---------------------------------------------------------------------------
class TestGenuineTwoDayThingsKeepBothDays:
    def test_two_distinct_consecutive_day_events_both_render(self, monkeypatch):
        _flags(monkeypatch, True)
        _, rows = _render((_ev('Field Day', '2026-08-19', i=1),
                           _ev('Fall Assembly', '2026-08-20', i=2)))
        assert len(rows) == 2
        assert any('Field Day' in r for r in rows)
        assert any('Fall Assembly' in r for r in rows)

    def test_consecutive_closures_survive_the_near_date_dedup(self, monkeypatch):
        """Consecutive no-school days are DISTINCT days off. The protection
        lives in _v2_dedup_events under CLOSURE_SCHEDULE_CHANGE_ROUTING
        (digest_sender.py, the closure branch); neither fix here may weaken it.
        Asserted at that layer so a far-future horizon cap can't mask it."""
        _flags(monkeypatch, True)
        monkeypatch.setenv('CLOSURE_SCHEDULE_CHANGE_ROUTING', '1')
        out = _sender()._v2_dedup_events([
            _ev('No school', '2026-09-23', child='Family', i=1),
            _ev('No school', '2026-09-24', child='Family', i=2),
        ])
        assert len(out) == 2, 'a two-day closure collapsed into one day'
        assert {(e.get('date') or '') for e in out} == {'2026-09-23',
                                                       '2026-09-24'}

    def test_an_event_and_its_prep_chore_on_the_day_before_both_ship(
            self, monkeypatch):
        """Real shape: 'Pajama Day' on Friday + 'Pack pajamas' the day before.
        The chore adds words, so it is not a restatement and must survive."""
        _flags(monkeypatch, True)
        _, rows = _render((_ev('Pajama Day', '2026-08-20', i=1),),
                          (_ac('Pack pajamas for Pajama Day', '2026-08-19', i=2),))
        assert len(rows) == 2


# ---------------------------------------------------------------------------
# CLASS B — two notices jumbled into one item
# ---------------------------------------------------------------------------
class TestClassBTwoNoticesOneItem:
    def test_flag_off_loses_one_of_the_two_todo_notices(self, monkeypatch):
        """The defect as shipped: _v2_dedup_actions dropped the Super Hero
        notice outright. Recorded here so the gate is provable."""
        _flags(monkeypatch, False)
        _, rows = _render((), (_ac(JAM, '2026-08-13', sender=CAMP, i=1,
                                  activity_type='camp'),
                               _ac(HERO, '2026-08-13', sender=CAMP, i=2,
                                   activity_type='camp')))
        assert len(rows) == 1
        assert 'Super Hero' not in rows[0]

    def test_flag_on_keeps_both_todo_notices_separate(self, monkeypatch):
        _flags(monkeypatch, True)
        _, rows = _render((), (_ac(JAM, '2026-08-13', sender=CAMP, i=1,
                                  activity_type='camp'),
                               _ac(HERO, '2026-08-13', sender=CAMP, i=2,
                                   activity_type='camp')))
        assert len(rows) == 2
        assert any('Jammies' in r for r in rows)
        assert any('Super Hero' in r for r in rows)
        # and neither row carries BOTH instructions
        for r in rows:
            assert not ('Jammies' in r and 'Super Hero' in r)

    def test_flag_off_jumbles_the_event_and_the_other_notice(self, monkeypatch):
        _flags(monkeypatch, False)
        _, rows = _render((_ev(JAM, '2026-08-13', sender=CAMP, i=1,
                               activity_type='camp'),),
                          (_ac(HERO, '2026-08-13', sender=CAMP, i=2,
                               activity_type='camp'),))
        assert len(rows) == 1
        assert 'Jammies' in rows[0] and 'Super Hero' in rows[0]

    def test_flag_on_splits_the_jumbled_item(self, monkeypatch):
        _flags(monkeypatch, True)
        _, rows = _render((_ev(JAM, '2026-08-13', sender=CAMP, i=1,
                               activity_type='camp'),),
                          (_ac(HERO, '2026-08-13', sender=CAMP, i=2,
                               activity_type='camp'),))
        assert len(rows) == 2
        for r in rows:
            assert not ('Jammies' in r and 'Super Hero' in r)

    def test_the_known_good_rsvp_fold_still_folds(self, monkeypatch):
        """Founder's own anchor for this machinery: the birthday event and its
        RSVP chore SHOULD render as one row. '4th' is an age, not a day."""
        _flags(monkeypatch, True)
        _, rows = _render((_ev("Charlie's 4th Birthday", '2026-08-13', i=1),),
                          (_ac("RSVP for Charlie's 4th Birthday Party",
                               '2026-08-13', i=2),))
        assert len(rows) == 1
        assert 'RSVP' in rows[0]

    def test_a_real_duplicate_of_one_notice_still_collapses(self, monkeypatch):
        """The abstention is day-conflict-only: two copies of the SAME notice
        (same day named) still dedup, so the fix can't reintroduce duplicates."""
        _flags(monkeypatch, True)
        _, rows = _render((), (_ac(JAM, '2026-08-13', sender=CAMP, i=1),
                               _ac(JAM, '2026-08-13', sender=CAMP, i=2)))
        assert len(rows) == 1


# ---------------------------------------------------------------------------
# flag hygiene
# ---------------------------------------------------------------------------
class TestFlagsAreDefaultOff:
    @pytest.mark.parametrize('name', FLAGS)
    def test_unset_reads_off(self, monkeypatch, name):
        import digest_sender as ds
        fn = {'CROSS_BIN_RESTATEMENT_DRIFT': ds._cross_bin_restatement_drift_enabled,
              'DISTINCT_DAY_MERGE_ABSTAIN': ds._distinct_day_merge_abstain_enabled}[name]
        monkeypatch.delenv(name, raising=False)
        assert fn() is False
        monkeypatch.setenv(name, '0')
        assert fn() is False
        monkeypatch.setenv(name, 'on')
        assert fn() is True

    @pytest.mark.parametrize('name', FLAGS)
    def test_registered_in_the_admin_flags_registry(self, name):
        """R10: a flag absent from /admin/flags has unreadable prod state."""
        path = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), 'web_server.py')
        with open(path) as fh:
            src = fh.read()
        assert "('%s', 'bool', None)" % name in src
