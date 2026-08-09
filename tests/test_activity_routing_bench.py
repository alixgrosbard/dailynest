"""
Offline coverage for activity_routing_bench.py's judging logic, via the
injectable parser_factory seam (no ANTHROPIC_API_KEY). The bench itself is
proven against the real model server-side via /admin/activity-routing/bench;
this file only guards the comparison logic and the flag save/restore.
"""

import datetime as _dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import activity_routing_bench as bench


class _FakeParser:
    def __init__(self, result):
        self._result = result

    def parse_emails(self, emails):
        return self._result


def _run(case, parsed, force_flag=True):
    return bench.run_bench(only=case,
                           parser_factory=lambda children: _FakeParser(parsed),
                           force_flag=force_flag)


def test_adult_item_attributed_to_kid_fails():
    """The exact founder defect shape: an adult program carrying kid names."""
    parsed = {'action_items': [
        {'task': 'Register for Adult New To Tennis NTT Mixer',
         'child': 'Harrison,Brady,Cash'}]}
    out = _run('tennis_club_adult_mix', parsed)
    assert out['verdict'] == 'FAIL'
    r = out['results'][0]
    bad = [v for v in r['items'] if not v['passed']]
    assert any('must NOT be attributed' in v['reason'] for v in bad)


def test_adult_item_on_family_passes_that_item():
    parsed = {'action_items': [
        {'task': 'Register for Adult New To Tennis NTT Mixer',
         'child': 'Family'},
        {'task': "Women's Back to School Workouts sign-up", 'child': ''},
    ]}
    out = _run('tennis_club_adult_mix', parsed)
    r = out['results'][0]
    adult = next(v for v in r['items'] if v['match'] == ['adult', 'ntt'])
    womens = next(v for v in r['items'] if v['match'] == ["women's", 'workout'])
    assert adult['passed'] and womens['passed']


def test_shared_camp_item_must_reach_both_kids():
    """Founder requirement 2026-08-07: a shared-org item applies to EVERY
    kid who goes there. One kid only = FAIL (over-abstention/narrowing)."""
    parsed = {'events': [
        {'title': 'Visiting Day at Camp Birchwood', 'date': '2026-08-16',
         'child': 'Maya'}],
        'action_items': [
        {'task': 'Return medication form', 'deadline': '2026-08-12',
         'child': 'Maya,Leo'}]}
    out = _run('shared_camp_all_campers_control', parsed)
    r = out['results'][0]
    visiting = next(v for v in r['items'] if v['match'] == ['visiting day'])
    meds = next(v for v in r['items'] if v['match'] == ['medication'])
    assert not visiting['passed']          # Maya alone is not both
    assert 'expected ALL of' in visiting['reason']
    assert meds['passed']


def test_shared_camp_item_to_family_only_fails():
    """Family-with-no-kid on an all-campers item is exactly the
    over-abstention the control exists to catch."""
    parsed = {'events': [
        {'title': 'Visiting Day at Camp Birchwood', 'date': '2026-08-16',
         'child': 'Family'}],
        'action_items': [
        {'task': 'Return medication form', 'child': 'Maya,Leo'}]}
    out = _run('shared_camp_all_campers_control', parsed)
    visiting = next(v for v in out['results'][0]['items']
                    if v['match'] == ['visiting day'])
    assert not visiting['passed']


def test_named_kid_control_keeps_the_kid():
    parsed = {'schedule_changes': [
        {'change': "Wren's soccer practice moved to Thursday 5pm",
         'child': 'Wren'}]}
    out = _run('named_kid_control', parsed)
    assert out['results'][0]['passed'] is True


def test_missing_required_item_fails_the_case():
    """A control item that vanished entirely is a failure, not a skip."""
    out = _run('named_kid_control', {'events': [], 'action_items': []})
    r = out['results'][0]
    assert r['passed'] is False
    assert 'no extracted item matched' in r['items'][0]['reason']


def test_flag_env_is_restored_after_the_run(monkeypatch):
    monkeypatch.delenv('ACTIVITY_ROUTING_AGE_BOUND', raising=False)
    _run('named_kid_control', {'events': []}, force_flag=True)
    assert 'ACTIVITY_ROUTING_AGE_BOUND' not in os.environ
    monkeypatch.setenv('ACTIVITY_ROUTING_AGE_BOUND', '0')
    _run('named_kid_control', {'events': []}, force_flag=True)
    assert os.environ['ACTIVITY_ROUTING_AGE_BOUND'] == '0'


def test_sender_headers_carry_name_and_domain():
    """Founder requirement 2026-08-07: the model must see the sender's
    display NAME and DOMAIN, alongside content. Pin that every frozen case
    ships a full RFC-style From header, and that the tennis case's domain
    is an ESP (so a domain-only reading cannot identify the sender)."""
    for c in bench.build_cases():
        sender = c['email']['sender']
        assert '<' in sender and '@' in sender, c['name']
        display = sender.split('<')[0].strip()
        assert display, f"{c['name']} has no display name"
    tennis = next(c for c in bench.build_cases()
                  if c['name'] == 'tennis_club_adult_mix')
    assert 'ccsend.com' in tennis['email']['sender']
    assert 'Southlake Tennis Center' in tennis['email']['sender']


# --------------------------------------------------------------------------
# DATE ROT (fixed 2026-08-09)
# --------------------------------------------------------------------------

def test_no_specimen_carries_a_hardcoded_year():
    """The rot that silently converted the bench into false failures: every
    specimen was written with absolute dates, and
    run_post_extraction_pipeline drops past-dated items. Nothing in a case's
    email may name a fixed year."""
    import re
    for c in bench.build_cases(_dt.date(2030, 3, 4)):
        blob = f"{c['email']['body']} {c['email']['subject']}"
        assert not re.search(r'\b20(2[0-9]|3[0-9])\b', blob) \
            or '2030' in blob, c['name']


def test_every_specimen_date_moves_with_the_run_date():
    a = bench.build_cases(_dt.date(2026, 8, 9))
    b = bench.build_cases(_dt.date(2026, 11, 20))
    for ca, cb in zip(a, b):
        assert ca['email']['body'] != cb['email']['body'], ca['name']
        assert ca['email']['date'] != cb['email']['date'], ca['name']


def test_no_specimen_date_is_in_the_past():
    """The actual failure mode: a past-dated specimen is dropped by the
    pipeline's step-5 past-date filter and reads as a routing failure."""
    import re
    today = _dt.date(2026, 8, 9)
    for c in bench.build_cases(today):
        for mon, day in re.findall(
                r'\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)'
                r'[a-z]*\.?\s+(\d{1,2})\b', c['email']['body']):
            m = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug',
                 'Sep', 'Oct', 'Nov', 'Dec'].index(mon) + 1
            year = today.year if m >= today.month else today.year + 1
            assert _dt.date(year, m, int(day)) >= today, \
                f"{c['name']}: {mon} {day} is in the past"


def test_weekday_names_agree_with_their_dates():
    """Weekdays are DERIVED, so 'Sunday, August 16' can never disagree with
    the date it names."""
    import re
    today = _dt.date(2026, 8, 9)
    names = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday',
             'Saturday', 'Sunday']
    months = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
              'August', 'September', 'October', 'November', 'December']
    for c in bench.build_cases(today):
        for wd, mon, day in re.findall(
                r'\b(' + '|'.join(names) + r'),?\s+('
                + '|'.join(months) + r')\s+(\d{1,2})\b', c['email']['body']):
            m = months.index(mon) + 1
            year = today.year if m >= today.month else today.year + 1
            d = _dt.date(year, m, int(day))
            assert d.strftime('%A') == wd, f"{c['name']}: {wd} {mon} {day}"


# --------------------------------------------------------------------------
# THE PROMOTION GATE specimens (2026-08-09)
# --------------------------------------------------------------------------

def test_gate_specimen_must_still_promote_when_model_was_blank():
    """The model left attribution genuinely blank, so promotion filling it
    with the right kid is CORRECT and must still happen."""
    parsed = {'events': [
        {'title': 'Brownstone School Art Show', 'child': 'Lucie',
         '_child_model_raw': ''}]}
    out = _run('school_promotion_pair', parsed)
    v = out['results'][0]['items'][0]
    assert v['passed'] is True
    assert 'must-still-promote' in v['gate_half']


def test_gate_specimen_fails_when_a_blank_is_left_unfilled():
    parsed = {'events': [
        {'title': 'Brownstone School Art Show', 'child': 'Family',
         '_child_model_raw': ''}]}
    out = _run('school_promotion_pair', parsed)
    v = out['results'][0]['items'][0]
    assert v['passed'] is False
    assert 'promotion should have filled it' in v['reason']


def test_gate_specimen_must_not_promote_when_model_abstained():
    """The smoking gun, encoded: the model said Unknown and a keyword match
    overruled it."""
    parsed = {'events': [
        {'title': 'Brownstone School Art Show', 'child': 'Lucie',
         '_child_model_raw': 'Unknown'}]}
    out = _run('school_promotion_pair', parsed)
    v = out['results'][0]['items'][0]
    assert v['passed'] is False
    assert 'must-NOT-promote' in v['gate_half']
    assert 'model abstained' in v['reason']


def test_gate_specimen_passes_when_abstention_is_respected():
    parsed = {'events': [
        {'title': 'Brownstone School Art Show', 'child': 'Unknown',
         '_child_model_raw': 'Unknown'}]}
    out = _run('school_promotion_pair', parsed)
    v = out['results'][0]['items'][0]
    assert v['passed'] is True


def test_gate_specimen_is_neutral_when_the_model_named_a_kid():
    """Not a promotion case at all. Reported as such rather than counted."""
    parsed = {'events': [
        {'title': 'Brownstone School Art Show', 'child': 'Lucie',
         '_child_model_raw': 'Lucie'}]}
    out = _run('school_promotion_pair', parsed)
    v = out['results'][0]['items'][0]
    assert v['passed'] is True
    assert 'not a promotion case' in v['gate_half']


def test_gate_specimen_unmarked_item_fails_open():
    """An untraced producer carries no marker; the gate fails open and the
    bench says so instead of guessing."""
    parsed = {'events': [
        {'title': 'Brownstone School Art Show', 'child': 'Lucie'}]}
    out = _run('school_promotion_pair', parsed)
    v = out['results'][0]['items'][0]
    assert v['passed'] is True
    assert 'unmarked' in v['gate_half']


def test_sender_history_specimen_uses_the_same_rule():
    parsed = {'action_items': [
        {'task': 'Cleaning appointment', 'child': 'Bodie',
         '_child_model_raw': 'Unknown'}]}
    out = _run('sender_history_pair', parsed)
    v = out['results'][0]['items'][0]
    assert v['passed'] is False
    assert 'must-NOT-promote' in v['gate_half']


def test_sender_history_specimen_never_touches_the_database():
    """The history rows are injected in memory. Nothing about this case may
    write a learned binding."""
    case = next(c for c in bench.build_cases()
                if c['name'] == 'sender_history_pair')
    assert case['sender_history_rows']
    import inspect
    src = inspect.getsource(bench.run_bench)
    assert '_sender_history_rows' in src
    assert 'INSERT' not in src.upper()


def test_forced_flags_include_the_two_attribution_flags():
    assert 'PROMOTION_RESPECTS_ABSTENTION' in bench._FORCED_FLAGS
    assert 'SHARED_PROGRAM_CONTEXT' in bench._FORCED_FLAGS
    assert 'ACTIVITY_ROUTING_AGE_BOUND' in bench._FORCED_FLAGS


def test_all_forced_flags_are_restored(monkeypatch):
    for f in bench._FORCED_FLAGS:
        monkeypatch.delenv(f, raising=False)
    monkeypatch.setenv('SHARED_PROGRAM_CONTEXT', 'keepme')
    _run('named_kid_control', {'events': []}, force_flag=True)
    assert os.environ['SHARED_PROGRAM_CONTEXT'] == 'keepme'
    assert 'PROMOTION_RESPECTS_ABSTENTION' not in os.environ
    assert 'ACTIVITY_ROUTING_AGE_BOUND' not in os.environ
