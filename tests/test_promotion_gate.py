"""THE PROMOTION GATE — PROMOTION_RESPECTS_ABSTENTION (default OFF).

Three promotion enforcers in claude_parser promote a generic-attribution item
to a specific kid on a SINGLE keyword match, with no age or audience check,
unconditionally for every user. Bench-proven smoking gun (2026-08-08): the raw
model correctly returned Unknown for a "USTA 10 & Under tournament" on an
8th-grader, and the override promoted it to that kid anyway. A keyword beat
the model's own correct judgment.

Nothing in the pipeline could express the distinction the fix needs. The two
setdefault sites in claude_parser made "no child key" and "child: Unknown"
byte-identical dicts, and all three enforcers read '', None and 'Unknown'
through the same branch. `stamp_attribution_provenance` restores that one bit
in `_child_model_raw`; `attribution_rules.model_abstained` is the one shared
predicate all four consumers read.

`test_setdefault_sites` is the test that proves the blocking design question
is actually solved.
"""
import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import attribution_rules as AR                                    # noqa: E402
from claude_parser import (                                       # noqa: E402
    ClaudeParser,
    KID_BEARING_ITEM_KEYS,
    stamp_attribution_provenance,
)

FLAG = 'PROMOTION_RESPECTS_ABSTENTION'


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    AR.reset_promotion_gate_stats()
    yield
    AR.MODEL_ABSTENTION_POLICY = 'A'


@pytest.fixture
def gate_on(monkeypatch):
    monkeypatch.setenv(FLAG, '1')


@pytest.fixture
def policy_b():
    AR.MODEL_ABSTENTION_POLICY = 'B'
    yield
    AR.MODEL_ABSTENTION_POLICY = 'A'


# ============================ the marker ==================================

def test_stamp_records_the_models_verbatim_word():
    assert stamp_attribution_provenance(
        {'child': 'Lucie'})['_child_model_raw'] == 'Lucie'
    assert stamp_attribution_provenance(
        {'child': '  Unknown  '})['_child_model_raw'] == 'Unknown'
    assert stamp_attribution_provenance(
        {'child': None})['_child_model_raw'] == ''
    assert stamp_attribution_provenance({})['_child_model_raw'] == ''


def test_stamp_falls_back_to_child_name():
    assert stamp_attribution_provenance(
        {'child_name': 'Jack'})['_child_model_raw'] == 'Jack'


def test_stamp_is_idempotent():
    """A later pass that rewrites `child` must not be able to launder itself
    into looking like the model's own word."""
    it = {'child': 'Unknown'}
    stamp_attribution_provenance(it)
    it['child'] = 'Lucie'
    stamp_attribution_provenance(it)
    assert it['_child_model_raw'] == 'Unknown'


def test_stamp_never_raises_on_non_dict():
    assert stamp_attribution_provenance(None) is None
    assert stamp_attribution_provenance('nope') == 'nope'


def test_marker_is_underscore_prefixed_so_it_never_persists():
    it = stamp_attribution_provenance({'child': 'Unknown'})
    assert all(k.startswith('_') for k in it if k != 'child')


# ==================== the gate's truth table ==============================

def test_absent_marker_fails_open():
    """An UNTRACED producer (camp fallback, synthesis, theme-day,
    first-session, SMS) carries no marker. Treating those as abstentions
    would invent a new silent-hide population out of code paths nobody
    traced, so the gate fails open to today's behaviour."""
    assert AR.model_abstained({'child': 'Unknown'}) is False
    assert AR.model_abstained({}) is False


def test_blank_is_not_abstention():
    assert AR.model_abstained({'_child_model_raw': ''}) is False
    assert AR.model_abstained({'_child_model_raw': '   '}) is False


def test_unknown_is_abstention_any_case():
    for v in ('Unknown', 'unknown', 'UNKNOWN', '  Unknown '):
        assert AR.model_abstained({'_child_model_raw': v}) is True, v


def test_family_and_both_follow_the_policy_constant(policy_b):
    # Policy B: only 'unknown' counts.
    assert AR.model_abstained({'_child_model_raw': 'Family'}) is False
    assert AR.model_abstained({'_child_model_raw': 'Both'}) is False
    assert AR.model_abstained({'_child_model_raw': 'Unknown'}) is True


def test_family_and_both_are_abstention_under_policy_a():
    assert AR.MODEL_ABSTENTION_POLICY == 'A'
    assert AR.model_abstained({'_child_model_raw': 'Family'}) is True
    assert AR.model_abstained({'_child_model_raw': 'Both'}) is True


def test_a_real_name_is_never_an_abstention():
    assert AR.model_abstained({'_child_model_raw': 'Lucie'}) is False


def test_an_invented_name_is_never_an_abstention():
    """An invented, non-registered name is still a NAME. Correcting it is not
    overruling an abstention, and the repair arm must keep working or an
    invented kid renders as a pill."""
    assert AR.model_abstained({'_child_model_raw': 'Zephyr'}) is False


def test_quoted_reply_containment_is_an_abstention():
    """The containment deliberately blanks the attribution as a safety erase.
    Refilling it by keyword would undo that, so it gates even though the
    model's own word was a name."""
    assert AR.model_abstained(
        {'_child_model_raw': 'Lucie', '_kept_quote_contained': True}) is True


def test_gate_never_raises():
    assert AR.model_abstained(None) is False
    assert AR.model_abstained('nope') is False
    assert AR.model_abstained(42) is False


def test_flag_defaults_off():
    assert AR.promotion_respects_abstention_enabled() is False


def test_flag_reads_at_call_time(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    assert AR.promotion_respects_abstention_enabled() is True
    monkeypatch.setenv(FLAG, '0')
    assert AR.promotion_respects_abstention_enabled() is False


# ============ THE test: the two setdefault sites are distinguishable =======

def test_setdefault_sites():
    """THE BLOCKING DESIGN QUESTION, answered.

    A model dict with NO `child` key and a model dict with `"child": "Unknown"`
    must produce DIFFERENT `_child_model_raw` after passing through the two
    setdefault paths (the newsletter/second-pass stamping and
    `_completeness_pass._stamp`). Before this change the two were byte-identical
    dicts by the time any enforcer ran, and there was nowhere in the data model
    that carried the difference.
    """
    silent = {'title': 'Art Show'}                     # model said nothing
    abstained = {'title': 'Art Show', 'child': 'Unknown'}   # model abstained

    for it in (silent, abstained):
        # exactly what both setdefault sites do, in order
        stamp_attribution_provenance(it)
        it.setdefault('child', 'Unknown')

    # The `child` values ARE identical — that is the erasure, still there.
    assert silent['child'] == abstained['child'] == 'Unknown'
    # The provenance is NOT.
    assert silent['_child_model_raw'] == ''
    assert abstained['_child_model_raw'] == 'Unknown'
    assert silent['_child_model_raw'] != abstained['_child_model_raw']

    # And the gate reads them differently: the silent one is promotable,
    # the abstained one is not.
    assert AR.model_abstained(silent) is False
    assert AR.model_abstained(abstained) is True


def test_setdefault_sites_are_actually_preceded_by_the_stamp():
    """Source-level tripwire. The stamp is only correct if it runs BEFORE the
    setdefault; a refactor that reorders them would silently restore the
    erasure with every test above still green."""
    import inspect
    import claude_parser
    src = inspect.getsource(claude_parser)
    lines = [ln.strip() for ln in src.splitlines()]
    setdefault_idx = [i for i, ln in enumerate(lines)
                      if ln.endswith(".setdefault('child', 'Unknown')")]
    assert len(setdefault_idx) == 2, setdefault_idx
    for i in setdefault_idx:
        window = lines[max(0, i - 8):i]
        assert any('stamp_attribution_provenance(' in ln for ln in window), \
            f"no stamp call in the 8 lines above setdefault at index {i}"


def test_stitch_loop_stamps_before_quote_containment():
    """Source-level tripwire for site C: the stamp must be the first thing in
    the batch stitch loop body, ahead of _contain_kept_quote_attribution, or
    the safety erase would be recorded as the model's own word."""
    import inspect
    src = inspect.getsource(ClaudeParser.parse_emails)
    lines = src.splitlines()
    stamp_i = next(i for i, ln in enumerate(lines)
                   if 'stamp_attribution_provenance(item)' in ln)
    contain_i = next(i for i, ln in enumerate(lines)
                     if '_contain_kept_quote_attribution(' in ln)
    assert stamp_i < contain_i


def test_only_the_four_kid_bearing_keys_are_stamped():
    assert KID_BEARING_ITEM_KEYS == (
        'events', 'action_items', 'schedule_changes', 'items_to_bring')


# ================== the four consumers, end to end ========================

ECFS = 'Ethical Culture Fieldston School'
KIDS = [{'name': 'Luca', 'school': ECFS, 'activities': ['tennis']},
        {'name': 'Charles', 'school': 'Brownstone School',
         'activities': ['ballet']}]


def _parser(kids=None):
    return ClaudeParser(user_name='T', known_children=kids or KIDS)


def _school_item(**over):
    it = {'title': 'Fieldston Art Show', 'child': 'Family',
          'source_sender': 'news@ecfs.org', 'source_subject': 'Art Show',
          'source_subject_full': 'Art Show', 'description': ''}
    it.update(over)
    return it


def test_school_promotion_still_fires_when_model_was_silent(gate_on):
    """MUST-STILL-PROMOTE. The model emitted no attribution at all, which is
    exactly the genuinely-blank case promotion is allowed to fill."""
    it = _school_item(child='')
    stamp_attribution_provenance(it)          # marker == '' (silent)
    it['child'] = 'Family'                    # a later default, not the model
    out = _parser()._enforce_school_promotion([it])
    assert out[0]['child'] == 'Luca'
    assert out[0]['_routing_source'] == 'school_promotion'


def test_school_promotion_withheld_when_model_abstained(gate_on):
    """MUST-NOT-PROMOTE. Same item, but the model said Unknown."""
    it = _school_item(child='Unknown')
    stamp_attribution_provenance(it)
    out = _parser()._enforce_school_promotion([it])
    assert out[0]['child'] == 'Unknown'
    assert out[0].get('_routing_source') is None
    assert out[0]['_promotion_withheld'] == 'school_promotion'


def test_school_promotion_unchanged_with_flag_off():
    it = _school_item(child='Unknown')
    stamp_attribution_provenance(it)
    out = _parser()._enforce_school_promotion([it])
    assert out[0]['child'] == 'Luca'
    assert '_promotion_withheld' not in out[0]


def test_activity_routing_withheld_when_model_abstained(gate_on):
    it = {'title': 'USTA 10 & Under tennis tournament', 'child': 'Unknown',
          'description': ''}
    stamp_attribution_provenance(it)
    out = _parser()._enforce_activity_routing([it])
    assert out[0]['child'] == 'Unknown'
    assert out[0]['_promotion_withheld'] == 'activity'


def test_activity_routing_still_repairs_an_invented_name(gate_on):
    """The named requirement: the invented-name repair arm is UNAFFECTED,
    because model_abstained returns False for a name. 'Zephyr' is not a
    registered kid, so the item still gets routed by activity."""
    it = {'title': 'Ballet recital', 'child': 'Zephyr', 'description': ''}
    stamp_attribution_provenance(it)
    out = _parser()._enforce_activity_routing([it])
    assert out[0]['child'] == 'Charles'
    assert out[0]['_routing_source'] == 'activity'


def test_title_name_routing_is_never_gated(gate_on):
    """Explicitly NOT gated. A title that literally contains a registered
    kid's first name is the child's own name, not a keyword match on a
    provider — the highest-confidence signal in the file."""
    import inspect
    src = inspect.getsource(ClaudeParser._enforce_title_name_routing)
    assert 'promotion_withheld' not in src


def test_shared_camp_fanout_withheld_when_model_abstained(gate_on):
    kids = [{'name': 'Maya', 'camp': 'Camp Birchwood'},
            {'name': 'Leo', 'camp': 'Camp Birchwood'}]
    it = {'title': 'Birchwood visiting day', 'child_name': 'Unknown',
          'source_subject': 'Camp Birchwood visiting day', 'description': ''}
    stamp_attribution_provenance(it)
    changed = AR.apply_shared_camp_fanout({'events': [it]}, kids)
    assert changed == 0
    assert it['child_name'] == 'Unknown'
    assert it['_promotion_withheld'] == 'shared_camp_fanout'


def test_shared_camp_fanout_still_fires_when_model_was_silent(gate_on):
    kids = [{'name': 'Maya', 'camp': 'Camp Birchwood'},
            {'name': 'Leo', 'camp': 'Camp Birchwood'}]
    it = {'title': 'Birchwood visiting day', 'child_name': '',
          'source_subject': 'Camp Birchwood visiting day', 'description': ''}
    stamp_attribution_provenance(it)          # marker == '' (silent)
    changed = AR.apply_shared_camp_fanout({'events': [it]}, kids)
    assert changed == 1
    assert it['child_name'] == 'Maya,Leo'


# ==================== the OFF-state shadow measurement ====================

def test_shadow_counts_in_the_off_state():
    """With the flag OFF the gate still EVALUATES, so the would-withhold count
    is available to decide Policy A vs B on data rather than on argument."""
    AR.reset_promotion_gate_stats()
    it = _school_item(child='Unknown')
    stamp_attribution_provenance(it)
    _parser()._enforce_school_promotion([it])
    snap = AR.promotion_gate_stats_snapshot()
    assert snap['would_withhold'] == 1
    assert snap['by_source']['school_promotion'] == 1
    assert snap['by_model_value']['unknown'] == 1
    assert snap['enforcing'] is False
    # ...and the promotion still happened, so the denominator is honest.
    assert snap['promoted_total'] == 1
    assert it['child'] == 'Luca'


def test_shadow_by_model_value_counts_items_not_hits():
    """An item can reach three enforcers; triple-counting it would distort
    the policy distribution. by_source counts hits, by_model_value counts
    distinct items."""
    AR.reset_promotion_gate_stats()
    it = _school_item(child='Unknown')
    stamp_attribution_provenance(it)
    p = _parser()
    p._enforce_school_promotion([it])
    AR.promotion_withheld(it, 'activity')
    snap = AR.promotion_gate_stats_snapshot()
    assert snap['would_withhold'] == 2
    assert snap['by_source']['school_promotion'] == 1
    assert snap['by_source']['activity'] == 1
    assert sum(snap['by_model_value'].values()) == 1


def test_shadow_line_renders():
    AR.reset_promotion_gate_stats()
    AR.promotion_withheld({'_child_model_raw': 'Unknown'}, 'activity')
    line = AR.promotion_gate_shadow_line()
    assert line.startswith('[promotion-gate]')
    assert 'would_withhold=1' in line
    assert 'policy=A' in line


def test_gate_call_fails_open_on_a_broken_item():
    class _Hostile(dict):
        def get(self, *a, **k):
            raise RuntimeError('boom')

    assert AR.promotion_withheld(_Hostile(), 'activity') is False


def test_stats_are_thread_local():
    import threading
    AR.reset_promotion_gate_stats()
    AR.promotion_withheld({'_child_model_raw': 'Unknown'}, 'activity')
    seen = {}

    def _other():
        seen['n'] = AR.promotion_gate_stats_snapshot()['would_withhold']

    t = threading.Thread(target=_other)
    t.start()
    t.join()
    assert seen['n'] == 0
    assert AR.promotion_gate_stats_snapshot()['would_withhold'] == 1


def test_marker_does_not_change_the_item_the_enforcers_see():
    """Sanity: the marker is additive. Stripping underscore keys returns the
    dict the pre-change code would have produced."""
    before = {'title': 'Art Show', 'child': 'Family'}
    after = copy.deepcopy(before)
    stamp_attribution_provenance(after)
    assert {k: v for k, v in after.items() if not k.startswith('_')} == before
