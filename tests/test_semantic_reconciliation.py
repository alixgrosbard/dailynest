"""Tier B semantic reconciliation (2026-06-06).

The AI proposes groupings (ids only); deterministic invariant guardrails filter
them; we apply nest (link to-dos under an event) then merge (collapse duplicate
events) reusing event_consolidation.apply_groups. The LLM is injected so tests
stub it — they never hit the live model. Fail-open: any error leaves parsed_data
untouched.
"""
from semantic_reconciliation import reconcile_semantically


# ---- builders -------------------------------------------------------------

def _ev(title, date, child='Family', event_id=None, desc=''):
    d = {'title': title, 'child': child, 'child_name': child, 'date': date,
         'start_time': date, 'description': desc, 'activity_type': ''}
    if event_id:
        d['event_id'] = event_id
    return d


def _todo(task, deadline='', child='Family', item_id=None):
    d = {'task': task, 'deadline': deadline, 'child_name': child}
    if item_id:
        d['item_id'] = item_id
    return d


def _stub(nest_specs=(), merge_specs=()):
    """Build an llm_call that resolves title-substrings -> ids from the compact
    input, so tests don't depend on id-assignment order."""
    def _call(compact):
        items = compact['items']

        def idf(substr):
            for it in items:
                if substr.lower() in (it.get('title') or '').lower():
                    return it['id']
            raise KeyError(substr)
        nest = [{'parent': idf(p), 'children': [idf(c) for c in ch],
                 'confidence': conf, 'reason': ''} for (p, ch, conf) in nest_specs]
        merge = [{'events': [idf(x) for x in evs], 'confidence': conf,
                  'reason': ''} for (evs, conf) in merge_specs]
        return {'nest': nest, 'merge': merge}
    return _call


# ---- nest -----------------------------------------------------------------

def test_nest_three_todos_incl_undated_under_party_in_coming_up():
    party = _ev('Basketball Birthday Party', '2026-06-14 14:00', child='Benny', event_id='E1')
    pd = {'events': [], 'coming_up': [party], 'action_items': []}
    todos = [
        _todo('Order cupcakes for delivery Friday', '2026-06-13', 'Benny', 'A1'),
        _todo('Order food and drinks', '', 'Benny', 'A2'),          # undated
        _todo('Pay venue balance $1,400', '2026-06-10', 'Benny', 'A3'),
    ]
    llm = _stub(nest_specs=[('Basketball', ['cupcakes', 'food and drinks', 'venue balance'], 0.95)])
    res = reconcile_semantically(pd, todos, llm)
    attached = party.get('_attached_actions') or []
    assert {a['task'] for a in attached} == {t['task'] for t in todos}
    assert party['_attached_actions'][0].get('related_event_id') == 'E1'
    assert res['applied']['nested'] == 3


def test_nest_same_kid_guardrail_blocks_cross_child():
    party = _ev('Benny Party', '2026-06-14', child='Benny', event_id='E1')
    pd = {'events': [party], 'coming_up': [], 'action_items': []}
    todos = [_todo('Buy gift for Samantha', '2026-06-13', 'Samantha', 'A1')]
    llm = _stub(nest_specs=[('Benny Party', ['gift for Samantha'], 0.99)])
    res = reconcile_semantically(pd, todos, llm)
    assert not (party.get('_attached_actions'))   # cross-kid never attaches
    assert res['applied']['nested'] == 0


def test_nest_confidence_floor():
    party = _ev('Benny Party', '2026-06-14', child='Benny', event_id='E1')
    pd = {'events': [party], 'coming_up': [], 'action_items': []}
    todos = [_todo('Order cake', '2026-06-13', 'Benny', 'A1')]
    llm = _stub(nest_specs=[('Benny Party', ['cake'], 0.50)])
    res = reconcile_semantically(pd, todos, llm)
    assert res['applied']['nested'] == 0


def test_nest_date_proximity_drops_far_dated_keeps_undated():
    party = _ev('Benny Party', '2026-06-14', child='Benny', event_id='E1')
    pd = {'events': [party], 'coming_up': [], 'action_items': []}
    todos = [
        _todo('Order cake', '2026-09-30', 'Benny', 'A1'),   # ~3.5 months out -> drop
        _todo('Order plates', '', 'Benny', 'A2'),           # undated -> keep
    ]
    llm = _stub(nest_specs=[('Benny Party', ['cake', 'plates'], 0.95)])
    res = reconcile_semantically(pd, todos, llm)
    tasks = {a['task'] for a in (party.get('_attached_actions') or [])}
    assert tasks == {'Order plates'}


def test_nest_move_not_duplicate_removes_standalone_copy():
    party = _ev('Benny Party', '2026-06-14', child='Benny', event_id='E1')
    standalone = _todo('Order cake', '2026-06-13', 'Benny', 'A1')
    pd = {'events': [party], 'coming_up': [], 'action_items': [standalone]}
    todos = [_todo('Order cake', '2026-06-13', 'Benny', 'A1')]
    llm = _stub(nest_specs=[('Benny Party', ['cake'], 0.95)])
    reconcile_semantically(pd, todos, llm)
    # standalone copy removed; only the nested one remains
    assert pd['action_items'] == []
    assert len(party.get('_attached_actions') or []) == 1


# ---- merge ----------------------------------------------------------------

def test_merge_orthodontist_timed_twins_collapse():
    vague = _ev('Appointment at Upper East Side office', '2026-06-06', child='Samantha', event_id='E1')
    good = _ev('Dr. Goldman retainer', '2026-06-06 13:00', child='Samantha', event_id='E2',
               desc='Retainer tightening with Dr. Goldman.')
    pd = {'events': [vague], 'coming_up': [good], 'action_items': []}
    llm = _stub(merge_specs=[(['Appointment at Upper', 'Dr. Goldman'], 0.92)])
    res = reconcile_semantically(pd, todos=[], llm_call=llm)
    survivors = (pd['events'] + pd['coming_up'])
    assert len(survivors) == 1
    assert 'Goldman' in survivors[0]['title']
    assert '13:00' in (survivors[0].get('start_time') or '')
    assert res['applied']['merged'] == 1


def test_merge_distinct_times_blocked():
    a = _ev('Field Day', '2026-06-12 09:00', child='Benny', event_id='E1')
    b = _ev('PTA Meeting', '2026-06-12 19:00', child='Benny', event_id='E2')
    pd = {'events': [a, b], 'coming_up': [], 'action_items': []}
    llm = _stub(merge_specs=[(['Field Day', 'PTA Meeting'], 0.95)])
    res = reconcile_semantically(pd, todos=[], llm_call=llm)
    assert len(pd['events']) == 2
    assert res['applied']['merged'] == 0


def test_hallucinated_id_group_dropped():
    party = _ev('Benny Party', '2026-06-14', child='Benny', event_id='E1')
    pd = {'events': [party], 'coming_up': [], 'action_items': []}
    # llm returns a nest referencing a non-existent id
    def llm(compact):
        return {'nest': [{'parent': 'e_999', 'children': ['a_999'], 'confidence': 0.99}], 'merge': []}
    res = reconcile_semantically(pd, todos=[], llm_call=llm)
    assert res['applied']['nested'] == 0


def test_fail_open_on_llm_error():
    party = _ev('Benny Party', '2026-06-14', child='Benny', event_id='E1')
    pd = {'events': [party], 'coming_up': [], 'action_items': []}
    def boom(compact):
        raise RuntimeError('model down')
    res = reconcile_semantically(pd, todos=[_todo('x', '', 'Benny', 'A1')], llm_call=boom)
    assert pd['events'] == [party]            # untouched
    assert not party.get('_attached_actions')
    assert res.get('error')


def test_preview_apply_false_does_not_mutate():
    party = _ev('Benny Party', '2026-06-14', child='Benny', event_id='E1')
    pd = {'events': [party], 'coming_up': [], 'action_items': []}
    todos = [_todo('Order cake', '2026-06-13', 'Benny', 'A1')]
    llm = _stub(nest_specs=[('Benny Party', ['cake'], 0.95)])
    res = reconcile_semantically(pd, todos, llm, apply=False)
    assert not party.get('_attached_actions')      # no mutation in preview
    # but the decision is reported for inspection
    assert res['applied']['nested'] == 1
