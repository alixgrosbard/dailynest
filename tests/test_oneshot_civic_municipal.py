"""Belonging bug: a city water notice is not a Temple Sholom program.

Becky's 2.0 briefing titled a municipal water-discoloration notice
"Temple Sholom: Prepare for water discoloration" — rule 5's name-the-org
habit glued the forwarder onto a thing it does not own, and the check's
elections-only civic examples then read the prefixed row as a building
notice at preschool and kept it.

The fix is the class, not the string: 2.0's civic check class covers town
operations (water, trash, road closures), not just ballots, and the brief
puts an org on a title only when that org is RUNNING the thing. No water
regex, no new module, no render patch — brief + check only.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
from tests.test_oneshot_digest import CHILDREN, EMAILS, _mock_client


# ---- brief: rule 4 civic covers town operations, rule 12 owns the prefix ----

def _prompt():
    return oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Becky', 'email': 'beckykatzdavis@gmail.com'},
        CHILDREN, EMAILS, '2026-08-16')


def test_rule4_civic_names_town_operations_not_just_elections():
    prompt = _prompt()
    assert 'civic/municipal content' in prompt
    assert 'town water/trash/road closures' in prompt
    # the keep side of the golden: the kids' own school stays a kid hook
    assert "unless it names a kid or these kids'\n   own school" in prompt


def test_rule12_org_on_title_only_when_that_org_runs_the_thing():
    prompt = _prompt()
    assert 'An org goes on a title only when it RUNS it' in prompt
    assert ("a relayed town/utility notice or another school's row "
            'gets no prefix') in prompt
    assert 'never stamp one enrolled camp onto a different school' in prompt


# ---- check: civic class examples match the class name -----------------------

def test_rubric_civic_examples_are_town_operations_not_just_ballots():
    r = oneshot_digest._CHECK_RUBRIC
    assert 'town operations' in r
    assert 'water/utility notices' in r
    # the disguise that kept Becky's row: an org prefix is not ownership
    assert 'name it does not belong to' in r
    # the keep golden: an outage AT the kids' own school is a kid hook
    assert 'IS a kid hook' in r


def test_civic_action_is_still_hide_recoverable():
    assert oneshot_digest.CHECK_ACTIONS['civic'] == 'hide'
    assert oneshot_digest.CHECK_SEVERITY['hide'] == 'fixable'


def test_run_check_rubric_prompt_carries_town_operations(monkeypatch):
    monkeypatch.setenv('CHECK_RUBRIC_ENABLED', '1')
    reply = json.dumps({'flag': [
        {'kind': 'event', 'idx': 0,
         'title': 'Temple Sholom: Prepare for water discoloration',
         'cls': 'civic', 'reason': 'city water notice, no kid hook',
         'keep': None},
    ]})
    client = _mock_client(reply)
    parsed = {'summary': '', 'events': [
        {'title': 'Temple Sholom: Prepare for water discoloration',
         'child': 'Family', 'date': '2026-08-18'},
    ], 'action_items': []}
    flags = oneshot_digest.run_check(
        parsed, CHILDREN, '2026-08-16', client, 'model-x')
    sent = client.messages.create.call_args.kwargs['messages'][0]['content']
    assert 'town operations' in sent
    assert 'water/utility notices' in sent
    assert len(flags) == 1
    assert flags[0]['cls'] == 'civic'
    assert flags[0]['action'] == 'hide'
    assert flags[0]['severity'] == 'fixable'
    assert flags[0]['idx'] == 0


def test_run_check_off_legacy_prompt_untouched(monkeypatch):
    """CHECK_RUBRIC_ENABLED off keeps the pre-rubric prompt byte-for-byte:
    still 'civic/electoral', no town-operations examples."""
    monkeypatch.delenv('CHECK_RUBRIC_ENABLED', raising=False)
    client = _mock_client(json.dumps({'flag': []}))
    oneshot_digest.run_check(
        {'summary': '', 'events': [], 'action_items': []},
        CHILDREN, '2026-08-16', client, 'model-x')
    sent = client.messages.create.call_args.kwargs['messages'][0]['content']
    assert 'civic/electoral' in sent
    assert 'town operations' not in sent
    assert 'water/utility notices' not in sent


# ---- goldens: the class, not the string --------------------------------------

def test_civic_hide_takes_the_water_notice_and_keeps_tot_shabbat():
    """Town notice wearing the synagogue's name -> civic hide (recoverable).
    A real Temple Sholom kid thing in the same briefing keeps its name."""
    parsed = {'events': [
        {'title': 'Temple Sholom: Prepare for water discoloration',
         'child': 'Family', 'date': '2026-08-18'},
        {'title': 'Temple Sholom: Tot Shabbat', 'child': 'Lucie',
         'date': '2026-08-21'},
    ], 'action_items': []}
    flags = [{'title': 'Temple Sholom: Prepare for water discoloration',
              'reason': 'city water notice, no kid hook', 'cls': 'civic',
              'action': 'hide', 'severity': 'fixable', 'kind': 'event',
              'idx': 0}]
    applied = oneshot_digest.apply_check_actions(parsed, flags)
    assert applied == {'hide': 1}
    assert oneshot_digest._row_is_hidden(
        parsed['events'][0], 'event', flags) is True
    assert oneshot_digest._row_is_hidden(
        parsed['events'][1], 'event', flags) is False
    assert parsed['events'][1]['title'] == 'Temple Sholom: Tot Shabbat'


def test_civic_hide_resolves_by_row_index():
    """'Hide by row index' — two same-title rows, only the flagged one goes."""
    parsed = {'events': [
        {'title': 'Prepare for water discoloration', 'child': 'Family'},
        {'title': 'Prepare for water discoloration', 'child': 'Family'},
    ], 'action_items': []}
    flags = [{'title': 'Prepare for water discoloration', 'cls': 'civic',
              'action': 'hide', 'severity': 'fixable', 'kind': 'event',
              'idx': 1}]
    oneshot_digest.apply_check_actions(parsed, flags)
    assert oneshot_digest._row_is_hidden(
        parsed['events'][1], 'event', flags) is True
    assert oneshot_digest._row_is_hidden(
        parsed['events'][0], 'event', flags) is False


def test_no_water_patch_shipped():
    """The card's Do-not list: no discoloration special case, no water regex.
    The fix must live in the brief + check class, not a string matcher."""
    assert not hasattr(oneshot_digest, '_WATER_NOTICE_RE')
    import inspect
    src = inspect.getsource(oneshot_digest)
    assert 'discoloration' not in src
