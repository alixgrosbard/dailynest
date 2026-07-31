"""AVAILABILITY_DATE_SEMANTICS — an availability/opening date is a window
START, never a deadline (docs/handoffs/AVAILABILITY_DATE_AS_DEADLINE_
2026-07-30.md).

THE CLASS (highest severity — false obligation asserted to a paying
customer): PUSD's "Annual Update available in your Infinite Campus Parent
Portal starting July 31st at 9:00 AM" (no deadline stated anywhere) was
stored with deadline=that date, and the customer was texted "Due tomorrow".
The word "starting" never reaches the stored row, so no downstream layer
can repair it. 28 open action items across 13 users match the shape.

One flag, two layers: prompt rule 2n (only populate `deadline` on stated
OBLIGATION) + the deterministic post-extraction backstop
(apply_availability_deadline_guard). Pinned here: the exact PUSD shape
(verbatim phrasing, date made dynamic so the fixture doesn't rot past the
parser's past-deadline filter), the both-dates shape, closes/last-day still
deadlines, fee-increase dates untouched (documented judgment call), and
OFF = byte-identical at parse_emails.
"""
import datetime
import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import claude_parser
from claude_parser import (
    ClaudeParser,
    _AVAILABILITY_DATE_RULE_2N,
    _deadline_is_availability_only,
    apply_availability_deadline_guard,
)

FLAG = 'AVAILABILITY_DATE_SEMANTICS'


def _ordinal(n):
    if n % 100 in (11, 12, 13):
        return f'{n}th'
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def _future(days):
    return datetime.date.today() + datetime.timedelta(days=days)


AVAIL_D = _future(30)
DUE_D = _future(45)
AVAIL_ISO = AVAIL_D.isoformat()
DUE_ISO = DUE_D.isoformat()
AVAIL_TXT = f'{AVAIL_D.strftime("%B")} {_ordinal(AVAIL_D.day)}'   # July 31st
DUE_TXT = f'{DUE_D.strftime("%B")} {_ordinal(DUE_D.day)}'
NOTE = f'Available starting {AVAIL_D.strftime("%B")} {AVAIL_D.day}'

# The PUSD shape, phrasing verbatim from the brief; date dynamic (see module
# docstring).
PUSD_EMAIL = {
    'id': 'g-pusd-1',
    'threadId': 't-pusd',
    'sender': 'PUSD <no-replies@piedmont.k12.ca.us>',
    'subject': ("Let's Get Ready for a Great School Year! "
                f'Complete Your Annual Update Starting {AVAIL_TXT}'),
    'body': ('Dear Families,\n\nThe PUSD Annual Update is available in your '
             f'Infinite Campus Parent Portal starting {AVAIL_TXT} at '
             '9:00 AM.\n\nThank you!'),
    'date': 'Wed, 29 Jul 2026 08:00:00 -0700',
}

PUSD_TASK = 'Complete the PUSD Annual Update in the Infinite Campus Parent Portal'


def _results(actions):
    return {'events': [], 'action_items': list(actions),
            'schedule_changes': [], 'items_to_bring': []}


def _action(deadline, task=PUSD_TASK, gid='g-pusd-1'):
    return {'task': task, 'deadline': deadline, 'urgency': 'high',
            'child': 'Family', 'gmail_id': gid}


# ------------------------- the pure comparator ----------------------------

def test_pusd_shape_is_availability_only():
    ok, note = _deadline_is_availability_only(
        AVAIL_ISO, PUSD_EMAIL['subject'] + '\n' + PUSD_EMAIL['body'])
    assert ok is True
    assert note == NOTE


def test_both_dates_keeps_the_due_date():
    text = (f'Registration opens {AVAIL_TXT}. '
            f'All forms are due {DUE_TXT}.')
    # The due date sits near "due" -> obligation -> never nulled.
    assert _deadline_is_availability_only(DUE_ISO, text) == (False, '')
    # The OPEN date in its OWN sentence is purely availability-framed: if
    # the model mis-stored IT as the deadline, nulling is correct (clause
    # scoping made this judgment precise — pre-fix this abstained only
    # because "due" bled across the sentence boundary).
    ok, note = _deadline_is_availability_only(AVAIL_ISO, text)
    assert ok is True and note == NOTE


# ------- cross-date proximity bleed (principal review, 2026-07-30) ---------
# Two REPRODUCED nulls of real deadlines: availability words admitted from a
# DIFFERENT date's clause, obligation stated without "by". Both must KEEP
# the deadline now — via (a) clause-clipped windows, (b) the second-date
# abstain, and the soft-obligation vocabulary.

def test_repro_open_and_expected_back_same_sentence_keeps_deadline():
    # "open" belongs to the July-1 clause; "expected back" is a real
    # obligation stated without "by".
    text = (f'Forms open {AVAIL_TXT} and are expected back {DUE_TXT}.')
    assert _deadline_is_availability_only(DUE_ISO, text) == (False, '')


def test_repro_semicolon_open_bleed_keeps_deadline():
    text = (f'Sign-ups open now; we will need these returned {DUE_TXT}.')
    assert _deadline_is_availability_only(DUE_ISO, text) == (False, '')


def test_structural_b_second_date_in_window_abstains():
    # Vocabulary-free variant: "expected" alone is not obligation vocab, so
    # only guard (b) saves this — the OTHER date inside the window is the
    # bleed signature.
    text = f'Forms open {AVAIL_TXT} and are expected {DUE_TXT}.'
    assert _deadline_is_availability_only(DUE_ISO, text) == (False, '')
    # ...and the same guard keeps the OPEN date's twin conservative too.
    assert _deadline_is_availability_only(AVAIL_ISO, text) == (False, '')


def test_structural_a_clause_boundary_stops_the_bleed():
    # Vocabulary-free variant: no obligation word, no second date — only
    # guard (a) saves this. The date's own clause has no availability word;
    # "open" sits across the semicolon and must not vouch for it.
    text = f'Sign-ups open now; kindly get these to the office {DUE_TXT}.'
    assert _deadline_is_availability_only(DUE_ISO, text) == (False, '')


def test_closes_and_last_day_are_deadlines():
    for text in (f'Registration closes {DUE_TXT}.',
                 f'{DUE_TXT} is the last day to register.',
                 f'Sign-ups end {DUE_TXT}.',
                 f'Forms must be submitted no later than {DUE_TXT}.'):
        assert _deadline_is_availability_only(DUE_ISO, text) == (False, ''), text


def test_fee_increase_date_is_left_alone():
    # Documented judgment call: a price step-up is real money stakes and
    # carries neither frame word — the backstop never touches it.
    text = f'The price goes up after {DUE_TXT}.'
    assert _deadline_is_availability_only(DUE_ISO, text) == (False, '')


def test_date_not_in_source_is_left_alone():
    # A resolved relative phrase ("by Friday") has no literal date to frame.
    assert _deadline_is_availability_only(
        DUE_ISO, 'Please return the form by Friday.') == (False, '')


def test_unframed_date_is_left_alone():
    assert _deadline_is_availability_only(
        DUE_ISO, f'The book fair runs {DUE_TXT}.') == (False, '')


def test_garbage_inputs_are_calm():
    assert _deadline_is_availability_only(None, 'x') == (False, '')
    assert _deadline_is_availability_only('not-a-date', 'x') == (False, '')
    assert _deadline_is_availability_only(DUE_ISO, '') == (False, '')


# --------------------------- the backstop pass -----------------------------

def test_guard_nulls_and_carries_the_availability_note():
    res = _results([_action(AVAIL_ISO)])
    assert apply_availability_deadline_guard(res, [PUSD_EMAIL]) == 1
    it = res['action_items'][0]
    assert it['deadline'] is None
    assert it['_availability_demoted_from'] == AVAIL_ISO
    assert NOTE in it['description']
    # action_items has no persisted description column — the note must ALSO
    # reach the stored row via the task text.
    assert f'(available starting {AVAIL_D.strftime("%B")} {AVAIL_D.day})' \
        in it['task']


def test_guard_leaves_obligation_deadlines_alone():
    email = dict(PUSD_EMAIL, id='g-due-1',
                 body=f'All forms are due {DUE_TXT}.')
    res = _results([_action(DUE_ISO, gid='g-due-1')])
    assert apply_availability_deadline_guard(res, [email]) == 0
    assert res['action_items'][0]['deadline'] == DUE_ISO
    assert '_availability_demoted_from' not in res['action_items'][0]


def test_guard_without_source_email_is_a_noop():
    res = _results([_action(AVAIL_ISO, gid='g-unknown')])
    assert apply_availability_deadline_guard(res, [PUSD_EMAIL]) == 0
    assert res['action_items'][0]['deadline'] == AVAIL_ISO


def test_guard_skips_items_to_bring():
    res = _results([])
    res['items_to_bring'] = [{'item': 'Poster board',
                              'date_needed': AVAIL_ISO,
                              'gmail_id': 'g-pusd-1'}]
    assert apply_availability_deadline_guard(res, [PUSD_EMAIL]) == 0
    assert res['items_to_bring'][0]['date_needed'] == AVAIL_ISO


def test_guard_fail_open_on_malformed_rows():
    res = _results([None, 'junk', _action(AVAIL_ISO)])
    assert apply_availability_deadline_guard(res, [PUSD_EMAIL]) == 1


# ------------------------------ the prompt ---------------------------------

class _FakeResp:
    stop_reason = 'end_turn'

    def __init__(self, payload=None):
        text = json.dumps(payload if payload is not None else {
            'events': [], 'action_items': [],
            'schedule_changes': [], 'items_to_bring': []})
        self.content = [types.SimpleNamespace(text=text)]


def _parser(monkeypatch, payload=None):
    captured = {}

    class _FakeMessages:
        def create(self, **kwargs):
            prompt = kwargs['messages'][0]['content']
            captured.setdefault('prompts', []).append(prompt)
            if payload is not None and 'EMAILS TO ANALYZE' in prompt:
                return _FakeResp(payload)
            return _FakeResp()

    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')
    p = ClaudeParser(user_name='Lauren', known_children=[{'name': 'Ella'}],
                     user_email='lauren@example.com',
                     timezone='America/Los_Angeles')
    p.client = types.SimpleNamespace(messages=_FakeMessages())
    return p, captured


def test_flag_off_prompt_has_no_rule_2n(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    p, cap = _parser(monkeypatch)
    p._parse_batch([dict(PUSD_EMAIL)])
    assert '2n. DEADLINE MEANS OBLIGATION' not in cap['prompts'][0]


def test_flag_on_is_exactly_the_off_prompt_plus_rule_2n(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    p, cap = _parser(monkeypatch)
    p._parse_batch([dict(PUSD_EMAIL)])
    off = cap['prompts'][0]
    monkeypatch.setenv(FLAG, '1')
    p2, cap2 = _parser(monkeypatch)
    p2._parse_batch([dict(PUSD_EMAIL)])
    on = cap2['prompts'][0]
    assert _AVAILABILITY_DATE_RULE_2N in on
    assert off != on
    assert on.replace(_AVAILABILITY_DATE_RULE_2N, '', 1) == off


def test_rule_2n_names_the_vocab_both_ways(monkeypatch):
    low = _AVAILABILITY_DATE_RULE_2N.lower()
    for phrase in ('available starting', 'registration opens',
                   'sign-ups open', 'goes live', 'no later than',
                   'last day to register', 'closes', 'deadline=null',
                   'never convert', 'opening date into a deadline'):
        assert phrase in low, f'rule 2n must name {phrase!r}'


def test_flag_reads_env_at_call_time(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    assert claude_parser._availability_date_semantics_enabled() is False
    monkeypatch.setenv(FLAG, 'garbage')
    assert claude_parser._availability_date_semantics_enabled() is False
    monkeypatch.setenv(FLAG, 'on')
    assert claude_parser._availability_date_semantics_enabled() is True


# --------------------- end to end at parse_emails --------------------------

MODEL_PAYLOAD = {
    'events': [], 'schedule_changes': [], 'items_to_bring': [],
    'entities': [], 'class_life': [], 'media_links': [],
    'notable_announcements': [], 'kid_profile_signals': [],
    'action_items': [{
        'task': PUSD_TASK, 'deadline': AVAIL_ISO, 'urgency': 'high',
        'child': 'Family', 'item_type': 'form', 'source_email_num': 1}],
}


def _parse_pusd(monkeypatch):
    p, _ = _parser(monkeypatch, payload=MODEL_PAYLOAD)
    return p.parse_emails([dict(PUSD_EMAIL)])


def test_entry_point_off_is_byte_identical(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    out = _parse_pusd(monkeypatch)
    acts = out['action_items']
    assert len(acts) == 1
    assert acts[0]['deadline'] == AVAIL_ISO      # today's defect, pinned
    assert acts[0]['task'] == PUSD_TASK


def test_entry_point_on_nulls_the_false_deadline(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    out = _parse_pusd(monkeypatch)
    acts = out['action_items']
    assert len(acts) == 1, 'the action must SURVIVE, undated'
    it = acts[0]
    assert it['deadline'] is None
    assert NOTE in (it.get('description') or '')
    assert 'available starting' in it['task'].lower()
    # The false deadline no longer drives urgency (recompute sees no date
    # and downgrades the unbacked 'high').
    assert it['urgency'] != 'high'


def test_entry_point_on_keeps_a_real_due_date(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    email = dict(PUSD_EMAIL, id='g-both-1',
                 body=(f'Registration opens {AVAIL_TXT}. '
                       f'All forms are due {DUE_TXT}.'))
    payload = dict(MODEL_PAYLOAD)
    payload['action_items'] = [{
        'task': 'Register for fall programs', 'deadline': DUE_ISO,
        'urgency': 'medium', 'child': 'Family', 'item_type': 'form',
        'source_email_num': 1}]
    p, _ = _parser(monkeypatch, payload=payload)
    out = p.parse_emails([dict(email)])
    assert out['action_items'][0]['deadline'] == DUE_ISO
