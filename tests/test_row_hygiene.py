"""Row hygiene for 2.0 letters — five defects graded off letters DELIVERED
2026-09-01 23:01 UTC (Resend HTML).

1. A to-do dated 2026-08-05 rendered as open on Sep 1.
2. Dana Lever: the same My Gym RSVP twice. Grace Ormond: two Pier 40
   registration rows.
3. Fragment titles: "their own invitation status, or modify your RSVP",
   "Setup steps", "birthday party".
4. "Send a book to Jasper's Epic inbox to celebrate his reading progress"
   rendered as "Send a book to Epic inbox to celebrate his reading progress".
5. "Ethical Culture Fieldston School: ECFS: Kindergarten Transition Day
   (8:30 Am–11:30 Am, No Lunch)".

Every removal is recoverable (Hidden page, a named reason). Betty's three
health forms (three different kids, one title) stay three. Kill switch
ROW_HYGIENE_ENABLED, unset = ON; OFF is byte-identical (pinned below).
"""
import os
import re
import sys
from datetime import datetime

import pytest
import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import row_hygiene  # noqa: E402
from digest_sender import DigestSender  # noqa: E402

FLAG = 'ROW_HYGIENE_ENABLED'
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')

TODAY = '2026-09-01'
JASPER = "Send a book to Jasper's Epic inbox to celebrate his reading progress"
ECFS_DOUBLE = ("Ethical Culture Fieldston School: ECFS: Kindergarten "
               "Transition Day (8:30 Am–11:30 Am, No Lunch)")
ECFS_CLEAN = ("Ethical Culture Fieldston School: Kindergarten "
              "Transition Day (8:30 am–11:30 am, No Lunch)")
MYGYM = 'My Gym City Point <citypoint@mygym.com>'
DANA_A = "RSVP for the My Gym Open House (free, but required to attend)"
DANA_B = "RSVP for Jasper at My Gym City Point Back to School Open House"


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.setenv(FLAG, '0')


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)


# ---------------------------------------------------------------------------
# Renderer harness
# ---------------------------------------------------------------------------

class FakeDB:
    def __init__(self, children=None):
        self.marks = []
        self._c = children if children is not None else [
            {'name': 'Jasper', 'school': 'Ethical Culture Fieldston School'},
            {'name': 'Emmie', 'school': 'Ethical Culture Fieldston School'},
        ]

    def get_user(self, uid):
        return {'timezone': 'America/New_York', 'email': 'dana@example.com'}

    def get_user_children(self, uid):
        return self._c

    def mark_action_hidden(self, uid, item_id, reason):
        self.marks.append(('action', item_id, reason))
        return True

    def mark_event_hidden(self, uid, event_id, reason):
        self.marks.append(('event', event_id, reason))
        return True


def _sender(oneshot=True, children=None):
    s = DigestSender(None, 'https://dailynest.io', FakeDB(children), user_id='u1')
    s._oneshot_path = bool(oneshot)
    s._v2_local_now_cache = pytz.timezone('America/New_York').localize(
        datetime(2026, 9, 1, 7, 0))
    return s


def _bucket_titles(s, parsed):
    sc, actions, this_week, coming_up = s._v2_bucket_items(parsed)
    return ([a.get('task') for a in actions],
            [e.get('title') for e in (sc + this_week + coming_up)])


def _tonight_rows():
    return {
        'action_items': [
            {'task': "Upload Emmie's eye examination form",
             'deadline': '2026-08-05', 'child': 'Emmie', '_action_id': 'a-stale'},
            # Delivered with no kid pill on the first row and Jasper on the
            # second — which is exactly why the older same-kid dedup let
            # both through.
            {'task': DANA_A, 'child': '',
             'source_sender': MYGYM, 'gmail_id': 'm1', '_action_id': 'a-dana-a'},
            {'task': DANA_B, 'child': 'Jasper', 'deadline': '2026-09-06',
             'source_sender': MYGYM, 'gmail_id': 'm2', '_action_id': 'a-dana-b'},
            {'task': 'Setup steps', 'child': '', '_action_id': 'a-setup'},
            {'task': 'Sign the field trip permission slip', 'child': 'Jasper',
             'deadline': '2026-09-04', '_action_id': 'a-real'},
        ],
        'events': [
            {'title': 'birthday party', 'date': '2026-09-05', 'child': 'Jasper',
             'event_id': 'e-bday'},
            {'title': 'their own invitation status, or modify your RSVP',
             'date': '2026-09-05', 'child': '', 'event_id': 'e-frag'},
            {'title': 'Soccer practice', 'date': '2026-09-03', 'child': 'Jasper',
             'event_id': 'e-soccer'},
        ],
    }


# ---------------------------------------------------------------------------
# FIX 1 — stale to-dos
# ---------------------------------------------------------------------------

class TestStaleTodo:

    def test_aug_5_todo_on_sep_1_is_stale(self):
        from row_hygiene import is_stale_todo
        row = {'task': "Upload Emmie's eye examination form",
               'deadline': '2026-08-05'}
        assert is_stale_todo(row, TODAY) is True

    def test_three_day_grace(self):
        from row_hygiene import is_stale_todo
        assert is_stale_todo({'task': 'x', 'deadline': '2026-08-29'}, TODAY) is False
        assert is_stale_todo({'task': 'x', 'deadline': '2026-08-28'}, TODAY) is True

    def test_undated_and_future_never_stale(self):
        from row_hygiene import is_stale_todo
        assert is_stale_todo({'task': 'x'}, TODAY) is False
        assert is_stale_todo({'task': 'x', 'deadline': '2026-09-09'}, TODAY) is False

    def test_curated_row_exempt(self):
        from row_hygiene import is_stale_todo
        row = {'task': 'Bring the signed form', 'deadline': '2026-08-01',
               'source_sender': 'admin manual add'}
        assert is_stale_todo(row, TODAY) is False

    def test_renderer_hides_stale_todo_recoverably(self, flag_on):
        s = _sender()
        actions, _ = _bucket_titles(s, _tonight_rows())
        assert "Upload Emmie's eye examination form" not in actions
        assert ('action', 'a-stale', 'stale_todo') in s.db.marks

    def test_renderer_keeps_curated_stale_row(self, flag_on):
        s = _sender()
        parsed = {'action_items': [
            {'task': 'Bring the signed form', 'deadline': '2026-08-01',
             'source_sender': 'admin manual add', '_action_id': 'a-cur'}],
            'events': []}
        actions, _ = _bucket_titles(s, parsed)
        assert actions == ['Bring the signed form']
        assert s.db.marks == []


# ---------------------------------------------------------------------------
# FIX 2 — the same row twice
# ---------------------------------------------------------------------------

class TestDuplicateFold:

    def test_dana_my_gym_rows_fold_to_the_specific_one(self):
        from row_hygiene import fold_duplicates
        a = {'task': DANA_A, 'child': 'Jasper', 'source_sender': MYGYM, 'gmail_id': 'm1'}
        b = {'task': DANA_B, 'child': 'Jasper', 'source_sender': MYGYM, 'gmail_id': 'm2'}
        kept, folded = fold_duplicates([a, b], 'action', ['Jasper'], ['My Gym City Point'])
        assert [k['task'] for k in kept] == [DANA_B]
        assert [(t['task'], sv['task']) for t, sv in folded] == [(DANA_A, DANA_B)]

    def test_grace_pier_40_registration_rows_fold(self):
        from row_hygiene import are_duplicates
        a = {'task': 'Register for Pier 40 baseball camp', 'child': 'Leo',
             'source_sender': 'Pier 40 Baseball <info@pier40baseball.org>'}
        b = {'task': 'Complete Pier 40 Baseball Camp registration form', 'child': '',
             'source_sender': 'Pier 40 Baseball <hello@pier40baseball.org>'}
        assert are_duplicates(a, b, 'action', ['Leo'], []) is True

    def test_bettys_three_health_forms_stay_three(self):
        from row_hygiene import fold_duplicates
        rows = [{'task': 'Complete Breck health form', 'child': k,
                 'source_sender': 'Breck School <nurse@breckschool.org>',
                 'gmail_id': 'same'} for k in ('Ava', 'Ben', 'Cy')]
        kept, folded = fold_duplicates(rows, 'action', ['Ava', 'Ben', 'Cy'], [])
        assert len(kept) == 3 and folded == []

    def test_two_dates_are_two_occurrences(self):
        from row_hygiene import are_duplicates
        a = {'title': 'Game 1 vs Yonkers Force', 'child': 'Max', 'date': '2026-10-24',
             'source_sender': 'League <x@league.org>'}
        b = {'title': 'Game 6 vs Yonkers Force', 'child': 'Max', 'date': '2026-11-14',
             'source_sender': 'League <x@league.org>'}
        assert are_duplicates(a, b, 'event', ['Max'], []) is False

    def test_different_senders_never_fold(self):
        from row_hygiene import are_duplicates
        a = {'task': 'RSVP for the open house', 'child': '', 'source_sender': 'a@gymone.com'}
        b = {'task': 'RSVP for the open house', 'child': '', 'source_sender': 'b@gymtwo.com'}
        assert are_duplicates(a, b, 'action', [], []) is False

    def test_shared_gmail_domain_is_not_same_sender(self):
        from row_hygiene import are_duplicates, sender_domain
        assert sender_domain('Mom <mom@gmail.com>') == ''
        a = {'task': 'RSVP for the open house', 'child': '', 'source_sender': 'a@gmail.com'}
        b = {'task': 'RSVP for the open house', 'child': '', 'source_sender': 'b@gmail.com'}
        assert are_duplicates(a, b, 'action', [], []) is False

    def test_renderer_folds_twin_recoverably_and_keeps_survivor(self, flag_on):
        s = _sender()
        actions, _ = _bucket_titles(s, _tonight_rows())
        assert DANA_B in actions
        assert DANA_A not in actions
        assert ('action', 'a-dana-a', 'duplicate_fold') in s.db.marks
        assert ('action', 'a-dana-b', 'duplicate_fold') not in s.db.marks

    def test_renderer_never_drops_the_last_copy(self, flag_on):
        s = _sender(children=[{'name': n} for n in ('Ava', 'Ben', 'Cy')])
        parsed = {'action_items': [
            {'task': 'Complete Breck health form', 'child': k, 'deadline': '2026-09-05',
             'source_sender': 'Breck School <nurse@breckschool.org>',
             'gmail_id': 'm-%s' % k, '_action_id': 'a-%s' % k}
            for k in ('Ava', 'Ben', 'Cy')], 'events': []}
        actions, _ = _bucket_titles(s, parsed)
        assert len(actions) == 3
        assert s.db.marks == []


# ---------------------------------------------------------------------------
# FIX 3 — fragment titles
# ---------------------------------------------------------------------------

class TestFragmentTitle:

    @pytest.mark.parametrize('title', [
        'their own invitation status, or modify your RSVP',
        'birthday party',
        'Pay tuition,',
        'Bring a water bottle or',
    ])
    def test_fragments(self, title):
        from row_hygiene import is_fragment_title
        assert is_fragment_title(title, ['Jasper'], ['Ethical Culture Fieldston School'])

    @pytest.mark.parametrize('title', [
        'Soccer practice', 'Picture Day', 'Sign permission slip',
        'Setup steps', 'Family funday',
        'In-person orientation', 'Playdate', 'Labor Day', 'No school',
        'Week 2', "Ava's birthday",
        'RSVP for the open house by Friday',
    ])
    def test_not_fragments(self, title):
        from row_hygiene import is_fragment_title
        assert not is_fragment_title(title, [], [])

    def test_registered_kid_or_school_is_never_a_fragment(self):
        from row_hygiene import is_fragment_title
        assert not is_fragment_title("Jasper's birthday party", ['Jasper'], [])
        assert not is_fragment_title('or Jasper', ['Jasper'], [])
        assert not is_fragment_title(
            'ECFS transition', [], ['Ethical Culture Fieldston School'])
        assert not is_fragment_title(
            'to Fieldston', [], ['Ethical Culture Fieldston School'])

    def test_renderer_hides_fragments_recoverably(self, flag_on):
        s = _sender()
        actions, events = _bucket_titles(s, _tonight_rows())
        assert 'Setup steps' in actions  # capitalised stub stays (north star)
        assert 'birthday party' not in events
        assert 'their own invitation status, or modify your RSVP' not in events
        assert 'Soccer practice' in events
        assert 'Sign the field trip permission slip' in actions
        assert ('event', 'e-bday', 'fragment_title') in s.db.marks
        assert ('event', 'e-frag', 'fragment_title') in s.db.marks


# ---------------------------------------------------------------------------
# FIX 4 — the possessive strip must not leave a pronoun dangling
# ---------------------------------------------------------------------------

class TestDanglingPronoun:

    def test_predicate(self):
        from row_hygiene import possessive_strip_dangles
        assert possessive_strip_dangles(JASPER, 'Jasper') is True
        assert possessive_strip_dangles(
            "RSVP for Jasper's After School Practice", 'Jasper') is False

    def test_renderer_keeps_jasper(self, flag_on):
        s = _sender()
        assert s._v2_strip_kid_prefix(JASPER, 'Jasper') == JASPER

    def test_renderer_still_strips_when_nothing_dangles(self, flag_on):
        s = _sender()
        out = s._v2_strip_kid_prefix("RSVP for Jasper's After School Practice", 'Jasper')
        assert out == 'RSVP for After School Practice'

    def test_off_reproduces_the_dangling_sentence(self, flag_off):
        s = _sender()
        assert s._v2_strip_kid_prefix(JASPER, 'Jasper') == \
            'Send a book to Epic inbox to celebrate his reading progress'


# ---------------------------------------------------------------------------
# FIX 5 — school name twice, AM/PM case
# ---------------------------------------------------------------------------

class TestSchoolNameTwice:

    def test_exact_delivered_string(self):
        from row_hygiene import clean_title
        assert clean_title(ECFS_DOUBLE) == ECFS_CLEAN

    def test_same_org_twice_collapses(self):
        from row_hygiene import clean_title
        assert clean_title('Camp Wildwood: Camp Wildwood: order duffel bag') == \
            'Camp Wildwood: order duffel bag'

    def test_two_different_prefixes_untouched(self):
        from row_hygiene import clean_title
        assert clean_title('Camp Wildwood: Week 2: swim day') == \
            'Camp Wildwood: Week 2: swim day'

    def test_meridiem_only_after_a_digit(self):
        from row_hygiene import fix_meridiem_case
        assert fix_meridiem_case('Pickup 3 Pm') == 'Pickup 3 pm'
        assert fix_meridiem_case('Pickup 3 PM') == 'Pickup 3 PM'
        assert fix_meridiem_case('I am bringing snacks') == 'I am bringing snacks'

    def test_renderer_title_site_collapses(self, flag_on):
        s = _sender()
        assert s._v2_row_hygiene_title(ECFS_DOUBLE) == ECFS_CLEAN

    def test_sanitize_keeps_am_pm_lowercase_after_deshout(self, flag_on):
        out = DigestSender._v2_sanitize_title(
            'Kindergarten Transition Day (8:30 AM–11:30 AM, NO LUNCH)')
        assert '8:30 am–11:30 am' in out
        assert 'Am' not in out

    def test_bucket_pass_expands_initialism_so_prefixer_cannot_double(self, flag_on):
        s = _sender()
        parsed = {'action_items': [], 'events': [
            {'title': 'ECFS: Kindergarten Transition Day (8:30 Am–11:30 Am, No Lunch)',
             'date': '2026-09-03', 'child': 'Jasper', 'event_id': 'e-ecfs',
             'source_sender': 'Ethical Culture Fieldston School <communications@ecfs.org>'}]}
        _, events = _bucket_titles(s, parsed)
        assert events == [ECFS_CLEAN]
        assert s.db.marks == []

    def test_event_row_renders_school_once(self, flag_on):
        s = _sender()
        html = s._v2_render_event_row({
            'title': ECFS_DOUBLE, 'date': '2026-09-03', 'child': 'Jasper',
            'event_id': 'e-ecfs',
            'source_sender': 'Ethical Culture Fieldston School <communications@ecfs.org>'})
        text = re.sub(r'<[^>]+>', ' ', html)
        assert text.count('Ethical Culture Fieldston School') == 1
        assert 'ECFS:' not in text
        assert '8:30 am' in text and '11:30 am' in text

    def test_off_reproduces_am_mangling(self, flag_off):
        out = DigestSender._v2_sanitize_title(
            'Kindergarten Transition Day (8:30 AM–11:30 AM, NO LUNCH)')
        assert '8:30 Am–11:30 Am' in out
        s = _sender()
        assert s._v2_row_hygiene_title(ECFS_DOUBLE) == ECFS_DOUBLE


# ---------------------------------------------------------------------------
# Scope, kill switch, log line, registry
# ---------------------------------------------------------------------------

class TestScopeAndSwitch:

    def test_off_is_byte_identical_and_writes_nothing(self, flag_off):
        s = _sender()
        actions, events = _bucket_titles(s, _tonight_rows())
        s_ref = _sender()
        s_ref._v2_apply_row_hygiene = lambda parsed: None
        assert (actions, events) == _bucket_titles(s_ref, _tonight_rows())
        assert "Upload Emmie's eye examination form" in actions
        assert DANA_A in actions and DANA_B in actions
        assert 'Setup steps' in actions and 'birthday party' in events
        assert s.db.marks == []

    def test_one_point_zero_render_is_untouched(self, flag_on):
        s = _sender(oneshot=False)
        actions, events = _bucket_titles(s, _tonight_rows())
        assert "Upload Emmie's eye examination form" in actions
        assert DANA_A in actions and 'birthday party' in events
        assert s.db.marks == []

    def test_shadow_render_removes_but_never_writes(self, flag_on):
        s = _sender()
        s._oneshot_read_only = True
        actions, events = _bucket_titles(s, _tonight_rows())
        assert 'birthday party' not in events
        assert s.db.marks == []
        assert any(x.get('title') == 'birthday party' for x in s._qc_hidden)

    def test_runs_once_per_parsed_dict(self, flag_on):
        s = _sender()
        parsed = _tonight_rows()
        s._v2_bucket_items(parsed)
        n = len(s.db.marks)
        s._v2_bucket_items(parsed)
        assert len(s.db.marks) == n

    def test_log_line_format(self, flag_on, capsys):
        s = _sender()
        s._v2_bucket_items(_tonight_rows())
        out = capsys.readouterr().out
        m = re.search(r'^\[row-hygiene\] hidden=(\d+) folded=(\d+) fixed=(\d+)$',
                      out, re.M)
        assert m, out
        assert (m.group(1), m.group(2), m.group(3)) == ('3', '1', '0')

    def test_flag_is_registered_as_a_kill_switch(self):
        src = open(os.path.join(ROOT, 'web_server.py'), errors='ignore').read()
        m = re.search(r'_KNOWN_FLAGS = \((.*?)\n\)\n', src, re.S)
        assert m and "('ROW_HYGIENE_ENABLED', 'killsw', None)" in m.group(1)


# ---------------------------------------------------------------------------
# FIX 6 — Becky's parked letter, read before it sent (2026-09-02)
# ---------------------------------------------------------------------------

MILLIE_TIP = ("Tip Millie's camp staff via the Grazzee app (search bunk "
              "'Ducks B-MD', AM bus 'LIME', PM bus 'GOLD', swim instructor "
              "'Nada Ali' under 'Aquatics')")
OLIVER_TIP = ("Tip Oliver's camp staff via the Grazzee app (search 'LIME' "
              "for bus, 'Aquatics' for swim instructor Eleanor Grogan, "
              "bunk 'Rangers I')")


def test_a_paragraph_title_is_cut_at_its_first_clean_boundary():
    assert (row_hygiene.shorten_runaway_title(MILLIE_TIP)
            == "Tip Millie's camp staff via the Grazzee app")
    long_sentence = ("Submit the signed field trip permission slip to the "
                     "front office. Bring $12 in an envelope marked with "
                     "the class name.")
    assert row_hygiene.shorten_runaway_title(long_sentence) == (
        "Submit the signed field trip permission slip to the front office")


def test_a_short_title_and_an_unbreakable_one_are_left_alone():
    short = 'Submit the signed permission slip'
    assert row_hygiene.shorten_runaway_title(short) == short
    unbreakable = ('Tip camp staff and then also do a great many other '
                   'things without any punctuation at all in this very '
                   'long sentence indeed yes')
    assert row_hygiene.shorten_runaway_title(unbreakable) == unbreakable


def test_two_siblings_rows_keep_their_names_when_stripping_would_collide():
    rows = [
        {'task': MILLIE_TIP, 'child': 'Millie', 'deadline': '2026-09-05'},
        {'task': OLIVER_TIP, 'child': 'Oliver', 'deadline': '2026-09-05'},
    ]
    res = row_hygiene.apply(rows, [], '2026-09-02',
                            kid_names=['Millie', 'Oliver'])
    tasks = [a['task'] for a in res.actions]
    assert tasks == ["Tip Millie's camp staff via the Grazzee app",
                     "Tip Oliver's camp staff via the Grazzee app"]
    assert len(res.keep_kid_titles) == 2
    for t in tasks:
        assert row_hygiene._norm(t) in res.keep_kid_titles


def test_an_ordinary_row_does_not_protect_its_kid_name():
    rows = [
        {'task': "Sign Millie's permission slip", 'child': 'Millie',
         'deadline': '2026-09-05'},
        {'task': "Sign Oliver's field trip form", 'child': 'Oliver',
         'deadline': '2026-09-05'},
    ]
    res = row_hygiene.apply(rows, [], '2026-09-02',
                            kid_names=['Millie', 'Oliver'])
    assert res.keep_kid_titles == frozenset()


def test_same_kid_twice_is_not_a_disambiguation_case():
    """Two rows for ONE kid never protect the name — the pill says who."""
    rows = [
        {'task': MILLIE_TIP, 'child': 'Millie', 'deadline': '2026-09-05'},
        {'task': MILLIE_TIP.replace('Ducks B-MD', 'Rangers I'),
         'child': 'Millie', 'deadline': '2026-09-05'},
    ]
    res = row_hygiene.apply(rows, [], '2026-09-02', kid_names=['Millie'])
    assert res.keep_kid_titles == frozenset()


def test_renderer_keeps_the_protected_kid_name_and_strips_the_ordinary_one():
    """The whole point of the cross-row pass: the strip that makes two
    sibling rows identical is the one that must not happen."""
    s = _sender(children=[{'name': 'Millie'}, {'name': 'Oliver'}])
    parsed = {'action_items': [
        {'task': MILLIE_TIP, 'child': 'Millie', 'deadline': '2026-09-05',
         'action_id': 'a1'},
        {'task': OLIVER_TIP, 'child': 'Oliver', 'deadline': '2026-09-05',
         'action_id': 'a2'},
        {'task': "Sign Millie's permission slip", 'child': 'Millie',
         'deadline': '2026-09-05', 'action_id': 'a3'},
    ], 'events': [], 'schedule_changes': [], 'items_to_bring': []}
    s._v2_apply_row_hygiene(parsed)
    kept = [s._v2_strip_kid_prefix(a['task'], a['child'])
            for a in parsed['action_items']]
    assert "Tip Millie's camp staff via the Grazzee app" in kept
    assert "Tip Oliver's camp staff via the Grazzee app" in kept
    assert 'Sign permission slip' in kept
    assert len(set(kept)) == 3


def test_off_leaves_the_paragraph_title_and_the_strip_alone(monkeypatch):
    monkeypatch.setenv(FLAG, '0')
    s = _sender(children=[{'name': 'Millie'}, {'name': 'Oliver'}])
    parsed = {'action_items': [
        {'task': MILLIE_TIP, 'child': 'Millie', 'deadline': '2026-09-05',
         'action_id': 'a1'},
    ], 'events': [], 'schedule_changes': [], 'items_to_bring': []}
    s._v2_apply_row_hygiene(parsed)
    assert parsed['action_items'][0]['task'] == MILLIE_TIP
    assert s._v2_strip_kid_prefix(MILLIE_TIP, 'Millie').startswith(
        'Tip camp staff')
