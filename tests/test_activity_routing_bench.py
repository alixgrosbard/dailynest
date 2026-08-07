"""
Offline coverage for activity_routing_bench.py's judging logic, via the
injectable parser_factory seam (no ANTHROPIC_API_KEY). The bench itself is
proven against the real model server-side via /admin/activity-routing/bench;
this file only guards the comparison logic and the flag save/restore.
"""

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
    for c in bench.CASES:
        sender = c['email']['sender']
        assert '<' in sender and '@' in sender, c['name']
        display = sender.split('<')[0].strip()
        assert display, f"{c['name']} has no display name"
    tennis = next(c for c in bench.CASES
                  if c['name'] == 'tennis_club_adult_mix')
    assert 'ccsend.com' in tennis['email']['sender']
    assert 'Southlake Tennis Center' in tennis['email']['sender']
