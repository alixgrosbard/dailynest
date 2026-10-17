"""Oct 7 2026 letters: detail lines described our own sources ("stored times
conflict", "listed options", "another note says", "notices list"). One rule
in the writer's rulebook (12a) says never to, and says what to write when
two times disagree. The rule sits in the stable rulebook half so
WRITER_PROMPT_CACHE_PREFIX keeps a family-free, date-free prefix.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import oneshot_digest as od

PARENT = {'display_name': 'Sam Rivera', 'email': 'sam.rivera@example.com'}
KIDS = [{'name': 'Avery', 'grade': 2, 'school': 'Maple Street Elementary'}]
EMAILS = [{'gmail_id': 'em-1', 'sender': 'Maple <o@maple.example.org>',
           'subject': 'Curriculum Night', 'date': 'Mon, 08 Sep 2025 09:12:00 -0400',
           'body': 'Thursday at 6:30pm.'}]

RULE = 'Never describe our sources, notes, listings, storage or conflicts'
ESCAPE = 'Write the single phrase "time to confirm" and nothing else'


def _flat(text):
    return ' '.join(text.split())


def _build(one_brain, cache_prefix):
    return od.build_oneshot_prompt(
        PARENT, KIDS, EMAILS, '2025-09-15', remember_block='',
        extra_rules='', one_brain_override=one_brain,
        cache_prefix_override=cache_prefix)


@pytest.mark.parametrize('one_brain', [True, False])
def test_rule_in_unsplit_prompt(one_brain):
    p = _build(one_brain, False)
    assert RULE in _flat(p)
    assert ESCAPE in _flat(p)


@pytest.mark.parametrize('one_brain', [True, False])
def test_rule_is_in_the_stable_rulebook_not_the_briefing(one_brain):
    p = _build(one_brain, True)
    stable, briefing = p.split(od.PROMPT_SPLIT_MARKER, 1)
    assert RULE in _flat(stable)
    assert RULE not in _flat(briefing)
    for private in ('Sam', 'Avery', 'Maple Street', '2025-09-15'):
        assert private not in stable


def test_conflicting_times_no_longer_asks_for_uncertainty_talk():
    p = _build(True, False)
    assert 'Conflicting times without clear supersession follow rule 12a' in p
    assert 'must state the uncertainty' not in p


def test_a_missing_time_is_not_a_conflict_and_a_zone_stays():
    p = _flat(_build(True, False))
    assert 'A missing time is not a disagreement' in p
    assert 'Only two different stated start times count' in p
    assert 'including a named time zone' in p
    assert 'only when two different start times are stated' in p
    stable, briefing = _build(True, True).split(od.PROMPT_SPLIT_MARKER, 1)
    assert 'A missing time is not a disagreement' in _flat(stable)
    assert 'named time zone' in _flat(stable)
    assert 'A missing time is not a disagreement' not in _flat(briefing)
