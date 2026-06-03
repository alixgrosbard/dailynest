"""Safety + correctness of the AI quality-check applier and parser.

The AI call itself can't run in tests (needs Opus + a key), and it's fail-open.
What MUST be bulletproof is the deterministic layer: parse the model's JSON
robustly, and apply decisions WITHOUT ever silently deleting a real item or
letting a runaway response gut the digest.
"""
from qc_quality_review import (
    parse_decisions, apply_qc_decisions, qc_item_id, qc_user_allowed,
)


def _ev(title, child='Family', date='2026-06-04'):
    return {'title': title, 'child': child, 'date': date}


def _dec(item, decision, **kw):
    return {'item_id': qc_item_id(item), 'decision': decision, 'reason': 'r',
            'grounding': 'g', **kw}


# ---- parse_decisions ----
def test_parse_plain_array():
    txt = '[{"item_id":"abc","decision":"keep","reason":"r","grounding":"g"}]'
    assert parse_decisions(txt) == [{"item_id": "abc", "decision": "keep", "reason": "r", "grounding": "g"}]


def test_parse_json_fence():
    txt = '```json\n[{"item_id":"x","decision":"drop_vague"}]\n```'
    assert parse_decisions(txt)[0]['decision'] == 'drop_vague'


def test_parse_prose_then_array():
    txt = 'Here are my decisions:\n[{"item_id":"x","decision":"keep"}]\nDone.'
    assert len(parse_decisions(txt)) == 1


def test_parse_garbage_is_empty():
    assert parse_decisions('not json at all') == []
    assert parse_decisions('') == []


def test_parse_drops_invalid_decisions():
    txt = '[{"item_id":"x","decision":"nuke"},{"item_id":"y","decision":"keep"}]'
    out = parse_decisions(txt)
    assert len(out) == 1 and out[0]['item_id'] == 'y'


# ---- qc_item_id ----
def test_item_id_stable_and_distinct():
    a = _ev('Coffee with the Principals', 'Family', '2026-06-04')
    assert qc_item_id(a) == qc_item_id(dict(a))
    assert qc_item_id(a) != qc_item_id(_ev('Shabbat Dinner', 'Family', '2026-06-04'))


# ---- apply_qc_decisions ----
def test_empty_decisions_noop():
    secs = {'coming_up': [_ev('A'), _ev('B')]}
    out, hidden, _ = apply_qc_decisions(secs, [])
    assert out == secs and hidden == []


def test_keep_stays():
    a = _ev('A')
    out, hidden, _ = apply_qc_decisions({'coming_up': [a]}, [_dec(a, 'keep')])
    assert out['coming_up'] == [a] and hidden == []


def test_re_attribute_changes_child_keeps_item():
    a = _ev('Coffee with the Principals', 'Charlie')
    out, hidden, _ = apply_qc_decisions({'coming_up': [a]}, [_dec(a, 're_attribute', target_child='Family')])
    assert len(out['coming_up']) == 1
    assert out['coming_up'][0]['child'] == 'Family'
    assert hidden == []


def test_drop_vague_moves_to_hidden_not_deleted():
    a = _ev('First week')
    out, hidden, _ = apply_qc_decisions({'coming_up': [a]}, [_dec(a, 'drop_vague')])
    assert out['coming_up'] == []
    assert len(hidden) == 1 and hidden[0]['_filter_reason'] == 'qc_drop_vague'


def test_demote_moves_to_hidden():
    a = _ev('Maybe a thing')
    out, hidden, _ = apply_qc_decisions({'coming_up': [a]}, [_dec(a, 'demote_to_hidden')])
    assert out['coming_up'] == [] and len(hidden) == 1


def test_merge_drop_is_footer_recoverable():
    # CHANGED (audit #28): a merged item is now routed to the recoverable
    # footer, not silently dropped — a WRONG merge of two distinct items must
    # never vanish with no way back.
    a, b = _ev('Shabbat Dinner', 'Family'), _ev('All-School Shabbat Dinner', 'Charlie')
    out, hidden, _ = apply_qc_decisions({'coming_up': [a, b]}, [_dec(a, 'merge_into', merge_into_index=1)])
    assert out['coming_up'] == [b]      # the survivor stays
    assert len(hidden) == 1 and hidden[0]['_filter_reason'] == 'qc_merge_into'


def test_unknown_id_leaves_item_untouched():
    a = _ev('A')
    out, hidden, _ = apply_qc_decisions({'coming_up': [a]}, [{'item_id': 'nope', 'decision': 'drop_vague'}])
    assert out['coming_up'] == [a] and hidden == []


def test_circuit_breaker_discards_runaway_response():
    items = [_ev(f'Event {i}') for i in range(10)]
    # 6 of 10 (60% > 40%) marked drop -> circuit breaker discards ALL decisions.
    decs = [_dec(items[i], 'drop_vague') for i in range(6)]
    out, hidden, audit = apply_qc_decisions({'coming_up': items}, decs)
    assert len(out['coming_up']) == 10 and hidden == []
    assert any('CIRCUIT BREAKER' in a for a in audit)


def test_allowlist_gate():
    assert qc_user_allowed('meg.murphy07@gmail.com')
    assert qc_user_allowed('SAMANTHASRAPPAPORT@gmail.com')
    assert not qc_user_allowed('random@gmail.com')
    assert not qc_user_allowed('')
