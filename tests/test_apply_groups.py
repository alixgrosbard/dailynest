"""event_consolidation refactor (2026-06-06, Tier B prep).

`apply_groups(parsed_data, groups, list_keys)` is the splice half of
consolidate_event_lists, factored out so BOTH the deterministic grouper and the
Tier B semantic pass feed one apply step. select_survivor gains three unions so a
SECOND merge over already-merged survivors (or over a parent that has nested
to-dos) doesn't lose data:
  - _folded / _folded_lines from members that are themselves prior survivors
  - _attached_actions from all members (a nested to-do follows its parent into the merge)
"""
from event_consolidation import apply_groups, select_survivor, group_events


def _e(title, date='2026-06-29', child='Family', desc=''):
    return {'title': title, 'child': child, 'child_name': child,
            'start_time': date, 'date': date, 'description': desc,
            'activity_type': '', 'created_at': '2026-06-04 00:00:00'}


def test_apply_groups_splices_a_group_spanning_two_lists():
    a = _e('Camp Day', date='2026-06-29')   # in events
    b = _e('Camp Day', date='2026-06-29')   # in coming_up — same event
    c = _e('Picnic', date='2026-07-04')     # singleton in coming_up
    pd = {'events': [a], 'coming_up': [b, c]}
    removed = apply_groups(pd, [[a, b], [c]])
    assert removed == 1
    assert len(pd['events']) == 1            # anchor slot now holds the survivor
    assert len(pd['coming_up']) == 1         # b removed, c kept
    assert pd['coming_up'][0]['title'] == 'Picnic'


def test_apply_groups_singleton_groups_are_noop():
    a = _e('A'); b = _e('B')
    pd = {'events': [a, b], 'coming_up': []}
    removed = apply_groups(pd, [[a], [b]])
    assert removed == 0
    assert len(pd['events']) == 2


def test_survivor_unions_attached_actions_from_all_members():
    a = _e('Birthday Party', desc='base')
    a['_attached_actions'] = [{'task': 'order cupcakes'}]
    b = _e('Birthday Party')
    b['_attached_actions'] = [{'task': 'order food'}]
    surv = select_survivor([a, b])
    tasks = {x['task'] for x in surv.get('_attached_actions') or []}
    assert tasks == {'order cupcakes', 'order food'}


def test_survivor_preserves_prior_folded_lines():
    # `prior` was itself a survivor of an earlier merge: it carries _folded_lines.
    prior = _e('Ramapo Camp')
    prior['_folded'] = [_e('Camp bus 13')]
    prior['_folded_lines'] = ['Bus 13: pick-up 8:00 AM']
    other = _e('Ramapo Camp', desc='a much longer richer base description here')
    surv = select_survivor([prior, other])
    assert any('Bus 13' in ln for ln in (surv.get('_folded_lines') or []))
    # the prior survivor's folded member is not lost
    assert any((r.get('title') or '') == 'Camp bus 13' for r in (surv.get('_folded') or []))
