"""Class-audit event-count investigation (2026-07-30) — the deterministic half.

CONTEXT. Re-running the September class audit on the founder's same 67
captured emails, pre-fix (2026-07-29, all flags off) vs post-fix (2026-07-30,
13 flags on) moved the raw extraction counts: events 63->42, schedule_changes
6->17, actions 30->30. Eleven events correctly became schedule changes;
~10 items were unaccounted for. The audit counts RAW `_parse_batch` output
(`september_class_audit.run_class_audit` accumulates `parse_fn = _parse_batch`
results and reports `len(parsed['events'])`), and `_parse_batch_single` ends
`return json.loads(response_text)` with NO post-extraction pass attached.
So of the 13 flipped flags, only the ones that change the PROMPT can move
those numbers: CLOSURE_SCHEDULE_CHANGE_ROUTING (rule-7 tail swap + rule 7c),
SEASON_START_EXTRACTION (rule-4 swap), TITLE_COMPLETENESS_PROMPT (new block).
FIRST_SESSION_MARKING (pass 0f) and PROFILE_SIGNAL_KID_RESOLUTION_ENABLED
(the kid_profile_signals merge loop) run in `parse_emails`, outside the
audit's counting path — and neither has a code path that removes an event
(0f only retitles in place or appends; the merge loop touches only
`kid_profile_signals`).

WHAT THIS FILE GUARDS (a model's behavior cannot be unit-tested; its
INSTRUCTIONS can):

1. FLAG INDEPENDENCE at the prompt level. Each prompt flag's delta is exactly
   its documented block, and the three deltas compose without interaction —
   all-on equals all-off plus the three substitutions. A structural collision
   (one flag's block eating another's text, or corrupting the JSON schema
   example) would be a systematic-drop mechanism; this pins it out.

2. EXHAUSTIVENESS PARITY of the rule-7 worked-example tail. The one prompt
   edit that touched an explicit "extract ALL N items" instruction is the
   closure rewrite (_RULE_7_EXAMPLE_TAIL_DEFAULT -> _RULE_7_EXAMPLE_TAIL_
   CLOSURE). The rewrite must keep every exhaustiveness clause: the ALL-SIX
   demand, the you-have-failed clause, the do-not-skip-the-field-trip clause,
   and it must ROUTE closures rather than license dropping them. If a future
   edit weakens any of these, the six-bullet-newsletter recall class reopens
   silently — this is the regression net for that.

3. FIRST-SESSION pass can only grow the event list — an explicit
   never-drops property on the one post-extraction suspect that mints/marks.

The live half (does the MODEL return fewer non-closure events under the
closure prompt?) cannot run without ANTHROPIC_API_KEY and is provided as
scripts/flag_ab_extraction.py — run it where the key exists.
"""
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import (  # noqa: E402
    ClaudeParser,
    _CLOSURE_ROUTING_RULE_7C,
    _RULE_4_RECURRENCE_BASE,
    _RULE_7_EXAMPLE_TAIL_CLOSURE,
    _RULE_7_EXAMPLE_TAIL_DEFAULT,
    _SEASON_START_RULE_4A,
    _TITLE_COMPLETENESS_RULE,
    mark_first_sessions,
)

PROMPT_FLAGS = (
    'CLOSURE_SCHEDULE_CHANGE_ROUTING',
    'SEASON_START_EXTRACTION',
    'TITLE_COMPLETENESS_PROMPT',
)

_EMAIL = {
    'id': 'ab-1',
    'sender': 'Lower School Office <office@northsideschool.org>',
    'subject': 'Fall newsletter',
    'body': ('Reminders: Parent Association meeting Wednesday, October 7 at '
             '7 PM. No school Monday, October 12.'),
    'date': 'Wed, 30 Sep 2026 09:00:00 -0400',
}


class _FakeResp:
    stop_reason = 'end_turn'

    def __init__(self):
        self.content = [types.SimpleNamespace(
            text='{"events": [], "action_items": [], '
                 '"schedule_changes": [], "items_to_bring": []}')]


def _build_prompt(monkeypatch, on_flags=()):
    for f in PROMPT_FLAGS:
        monkeypatch.delenv(f, raising=False)
    for f in on_flags:
        monkeypatch.setenv(f, '1')
    captured = {}

    class _FakeMessages:
        def create(self, **kwargs):
            captured['prompt'] = kwargs['messages'][0]['content']
            return _FakeResp()

    parser = ClaudeParser(
        user_name='Dana',
        known_children=[{'name': 'Mia', 'school': 'Northside', 'grade': '2nd'}],
        timezone='America/New_York',
    )
    parser.client = types.SimpleNamespace(messages=_FakeMessages())
    # Pin the replay clock like the class audit does, so TODAY'S DATE is
    # identical across the prompts we diff.
    parser.as_of_date = '2026-09-30'
    parser._parse_batch([dict(_EMAIL)])
    return captured['prompt']


# ---------------------------------------------------------------------------
# 1. Flag independence: each delta is exactly its block; deltas compose.
# ---------------------------------------------------------------------------

def test_baseline_carries_each_replaceable_constant_exactly_once(monkeypatch):
    p0 = _build_prompt(monkeypatch)
    assert p0.count(_RULE_7_EXAMPLE_TAIL_DEFAULT) == 1
    assert p0.count(_RULE_4_RECURRENCE_BASE) == 1
    assert _TITLE_COMPLETENESS_RULE not in p0
    assert _CLOSURE_ROUTING_RULE_7C not in p0


def test_closure_flag_delta_is_exactly_the_tail_swap_plus_7c(monkeypatch):
    p0 = _build_prompt(monkeypatch)
    p_on = _build_prompt(monkeypatch, ('CLOSURE_SCHEDULE_CHANGE_ROUTING',))
    expected = p0.replace(
        _RULE_7_EXAMPLE_TAIL_DEFAULT,
        _RULE_7_EXAMPLE_TAIL_CLOSURE + _CLOSURE_ROUTING_RULE_7C)
    assert p_on == expected


def test_season_flag_delta_is_exactly_the_rule_4_swap(monkeypatch):
    p0 = _build_prompt(monkeypatch)
    p_on = _build_prompt(monkeypatch, ('SEASON_START_EXTRACTION',))
    assert p_on == p0.replace(_RULE_4_RECURRENCE_BASE, _SEASON_START_RULE_4A)


def test_title_flag_delta_is_exactly_the_completeness_block(monkeypatch):
    p0 = _build_prompt(monkeypatch)
    p_on = _build_prompt(monkeypatch, ('TITLE_COMPLETENESS_PROMPT',))
    assert p_on.count(_TITLE_COMPLETENESS_RULE) == 1
    assert p_on.replace(_TITLE_COMPLETENESS_RULE, '') == p0


def test_all_three_flags_compose_with_no_interaction(monkeypatch):
    """all-on == all-off + the three documented substitutions. If any block
    collided with another (the systematic-drop mechanism this file exists to
    rule out at the assembly layer), this equality breaks."""
    p0 = _build_prompt(monkeypatch)
    p_all = _build_prompt(monkeypatch, PROMPT_FLAGS)
    expected = (p0
                .replace(_RULE_7_EXAMPLE_TAIL_DEFAULT,
                         _RULE_7_EXAMPLE_TAIL_CLOSURE + _CLOSURE_ROUTING_RULE_7C)
                .replace(_RULE_4_RECURRENCE_BASE, _SEASON_START_RULE_4A))
    assert p_all.count(_TITLE_COMPLETENESS_RULE) == 1
    assert p_all.replace(_TITLE_COMPLETENESS_RULE, '') == expected


def test_json_schema_example_survives_every_flag_combination(monkeypatch):
    """The output-contract text must be intact under all 8 combinations —
    a block landing inside the schema example would garble every extraction,
    which IS a systematic count drop."""
    import itertools
    for r in range(len(PROMPT_FLAGS) + 1):
        for combo in itertools.combinations(PROMPT_FLAGS, r):
            p = _build_prompt(monkeypatch, combo)
            assert '"events": [' in p, combo
            assert '"schedule_changes": [' in p, combo
            assert 'Return ONLY the JSON object' in p, combo


# ---------------------------------------------------------------------------
# 2. Exhaustiveness parity of the rule-7 worked-example tail.
# ---------------------------------------------------------------------------

def test_both_tails_demand_all_six():
    assert 'ALL SIX' in _RULE_7_EXAMPLE_TAIL_DEFAULT
    assert 'ALL SIX' in _RULE_7_EXAMPLE_TAIL_CLOSURE


def test_both_tails_keep_the_failure_clause():
    for tail in (_RULE_7_EXAMPLE_TAIL_DEFAULT, _RULE_7_EXAMPLE_TAIL_CLOSURE):
        assert 'you have failed this rule' in tail
        assert 'If you only return 2 or 3' in tail


def test_both_tails_keep_do_not_skip_the_field_trip():
    for tail in (_RULE_7_EXAMPLE_TAIL_DEFAULT, _RULE_7_EXAMPLE_TAIL_CLOSURE):
        assert 'Do not skip the field trip' in tail


def test_closure_tail_routes_the_closure_instead_of_licensing_a_drop():
    assert 'Never drop a' in _RULE_7_EXAMPLE_TAIL_CLOSURE
    assert 'route it to schedule_changes' in _RULE_7_EXAMPLE_TAIL_CLOSURE
    # And it still tells the model the non-closure bullets are EVENTS.
    assert 'FIVE of them are events' in _RULE_7_EXAMPLE_TAIL_CLOSURE


def test_the_six_bullet_worked_example_itself_is_not_gated(monkeypatch):
    """The Reminders list (the exhaustiveness anchor) must be in the prompt
    under BOTH flag states — only the tail below it swaps."""
    for combo in ((), ('CLOSURE_SCHEDULE_CHANGE_ROUTING',)):
        p = _build_prompt(monkeypatch, combo)
        assert 'Memorial Day, School Closed' in p
        assert 'Trip to the Central Park Zoo' in p


def test_rule_7c_never_asks_for_silent_omission():
    """7c moves closures between surfaces and suppresses the DUPLICATE event
    row; it must never instruct plain omission of a dated item."""
    assert 'DO NOT ALSO EMIT AN EVENT' in _CLOSURE_ROUTING_RULE_7C
    assert 'ONE ENTRY PER DATE' in _CLOSURE_ROUTING_RULE_7C
    # The non-closure keep-list stays present so ordinary dated items are
    # explicitly kept as events.
    assert 'these stay ORDINARY EVENTS' in _CLOSURE_ROUTING_RULE_7C


# ---------------------------------------------------------------------------
# 3. The first-session pass can only grow the event list.
# ---------------------------------------------------------------------------

def test_first_session_pass_never_reduces_event_count(monkeypatch):
    monkeypatch.setenv('FIRST_SESSION_MARKING', '1')
    emails = [{
        'id': 'g1',
        'sender': 'Northside Ballet <info@northsideballet.com>',
        'subject': 'Fall session',
        'body': 'Our first ballet class is Monday, October 5 at 4 PM.',
        'date': 'Mon, 28 Sep 2026 09:00:00 -0400',
    }]
    events = [
        {'title': 'Ballet class', 'date': '2026-10-05',
         'gmail_id': 'g1', 'child': 'Mia'},
        {'title': 'Unrelated bake sale', 'date': '2026-10-09',
         'gmail_id': 'g-other', 'child': 'Family'},
    ]
    originals = [id(e) for e in events]
    all_results = {'events': events}
    mark_first_sessions(all_results, emails)
    after = all_results['events']
    # Never fewer events, and every pre-existing event object survives.
    assert len(after) >= 2
    surviving = {id(e) for e in after}
    for oid in originals:
        assert oid in surviving
