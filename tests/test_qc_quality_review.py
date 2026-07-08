"""Safety + correctness of the digest editor's deterministic layer.

The AI call itself can't run in tests (needs a key), and it's fail-open. What
MUST be bulletproof is the deterministic layer: parse the model's response
robustly, and apply decisions WITHOUT ever silently deleting a real item, ever
authoring novel text, or letting a runaway response gut the digest.
"""
from qc_quality_review import (
    parse_decisions, parse_editor_response, apply_qc_decisions, qc_item_id,
    qc_user_allowed,
)


class _FakeDB:
    def __init__(self, recovered=None):
        self.hidden = []
        self._recovered = set(recovered or [])   # ids the user already un-hid

    def mark_event_hidden(self, uid, eid, reason):
        if eid in self._recovered:
            return False
        self.hidden.append(('event', eid, reason))
        return True

    def mark_action_hidden(self, uid, iid, reason):
        if iid in self._recovered:
            return False
        self.hidden.append(('action', iid, reason))
        return True


def _ev(title, child='Family', date='2026-06-04', eid=None):
    d = {'title': title, 'child': child, 'date': date}
    if eid:
        d['event_id'] = eid
    return d


def _dec(item, decision, **kw):
    return {'item_id': qc_item_id(item), 'decision': decision, 'reason': 'r',
            'grounding': 'g', **kw}


# ---- parse_decisions (legacy rows-array) ----
def test_parse_plain_array():
    txt = '[{"item_id":"abc","decision":"keep","reason":"r","grounding":"g"}]'
    assert parse_decisions(txt) == [{"item_id": "abc", "decision": "keep", "reason": "r", "grounding": "g"}]


def test_parse_json_fence():
    txt = '```json\n[{"item_id":"x","decision":"hide"}]\n```'
    assert parse_decisions(txt)[0]['decision'] == 'hide'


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


# ---- parse_editor_response (rows + surfaces object) ----
def test_parse_editor_object():
    txt = ('{"rows":[{"item_id":"x","decision":"hide","reason_class":"quality"}],'
           '"surfaces":{"subject":"rewrite_fallback","preheader":"replace"}}')
    rows, surfaces = parse_editor_response(txt)
    assert rows[0]['decision'] == 'hide'
    assert surfaces == {'subject': 'rewrite_fallback', 'preheader': 'replace'}


def test_parse_editor_drops_unknown_surface_verdict():
    txt = '{"rows":[],"surfaces":{"subject":"make it pretty","opener":"ok"}}'
    rows, surfaces = parse_editor_response(txt)
    assert rows == [] and surfaces == {'opener': 'ok'}


def test_parse_editor_bare_array_is_rows_only():
    txt = '[{"item_id":"x","decision":"keep"}]'
    rows, surfaces = parse_editor_response(txt)
    assert len(rows) == 1 and surfaces == {}


# ---- qc_item_id ----
def test_item_id_stable_and_distinct():
    a = _ev('Coffee with the Principals', 'Family', '2026-06-04')
    assert qc_item_id(a) == qc_item_id(dict(a))
    assert qc_item_id(a) != qc_item_id(_ev('Shabbat Dinner', 'Family', '2026-06-04'))


# ---- apply: keep / no-op ----
def test_empty_decisions_noop():
    secs = {'coming_up': [_ev('A'), _ev('B')]}
    out, hidden, _ = apply_qc_decisions(secs, [])
    assert out == secs and hidden == []


def test_keep_stays():
    a = _ev('A')
    out, hidden, _ = apply_qc_decisions({'coming_up': [a]}, [_dec(a, 'keep')])
    assert out['coming_up'] == [a] and hidden == []


def test_unknown_id_leaves_item_untouched():
    a = _ev('A')
    out, hidden, _ = apply_qc_decisions({'coming_up': [a]},
                                        [{'item_id': 'nope', 'decision': 'hide'}])
    assert out['coming_up'] == [a] and hidden == []


# ---- apply: reattribute (roster-only; 'Family' maps to BLANK per policy) ----
def test_reattribute_family_maps_to_blank():
    # Founder policy: there is no Family fallback — 'family' becomes blank.
    a = _ev('Coffee with the Principals', 'Charlie', eid='E1')
    out, hidden, _ = apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'reattribute', target_child='Family')],
        roster_first_names=['Charlie'])
    assert len(out['coming_up']) == 1
    assert out['coming_up'][0]['child'] == ''      # blank, never a Family pill
    assert hidden == []


def test_reattribute_to_roster_name():
    a = _ev('Recital', 'Family', eid='E1')
    out, _, _ = apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'reattribute', target_child='Lucie')],
        roster_first_names=['Lucie', 'Jack'])
    assert out['coming_up'][0]['child'] == 'Lucie'


def test_reattribute_non_roster_target_rejected():
    a = _ev('Recital', 'Family', eid='E1')
    out, _, audit = apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'reattribute', target_child='Beyonce')],
        roster_first_names=['Lucie', 'Jack'])
    assert out['coming_up'][0]['child'] == 'Family'   # unchanged
    assert any('REJECTED' in a for a in audit)


def test_reattribute_blank_clears_child():
    a = _ev('All-School Field Day', 'Jack', eid='E1')
    out, _, _ = apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'reattribute', target_child='')],
        roster_first_names=['Jack'])
    assert out['coming_up'][0]['child'] == ''


# ---- apply: hide (DB-recoverable) ----
def test_hide_removes_and_footers_via_db():
    a = _ev('Faculty meeting', 'Family', eid='E1')
    db = _FakeDB()
    out, hidden, _ = apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'hide', reason_class='adult_content')],
        db=db, user_id='u1')
    assert out['coming_up'] == []
    assert len(hidden) == 1 and hidden[0]['_filter_reason'] == 'editor:adult_content'
    assert db.hidden == [('event', 'E1', 'editor:adult_content')]


def test_hide_without_db_keeps_item():
    a = _ev('Faculty meeting', 'Family', eid='E1')
    out, hidden, _ = apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'hide', reason_class='quality')])
    assert out['coming_up'] == [a] and hidden == []   # no DB -> can't hide -> keep


def test_hide_of_user_recovered_row_keeps_it():
    a = _ev('Faculty meeting', 'Family', eid='E1')
    db = _FakeDB(recovered={'E1'})
    out, hidden, _ = apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'hide', reason_class='quality')],
        db=db, user_id='u1')
    assert out['coming_up'] == [a] and hidden == []


# ---- apply: circuit breaker (hide + reattr + merge combined) ----
def test_circuit_breaker_discards_runaway_response():
    items = [_ev(f'Event {i}', eid=f'E{i}') for i in range(10)]
    db = _FakeDB()
    # 6 of 10 (60% > 40%) mutated -> breaker discards ALL decisions.
    decs = ([_dec(items[i], 'hide', reason_class='quality') for i in range(4)]
            + [_dec(items[4], 'reattribute', target_child='Family'),
               _dec(items[5], 'merge_into')])
    out, hidden, audit = apply_qc_decisions({'coming_up': items}, decs, db=db,
                                            user_id='u1', roster_first_names=[])
    assert len(out['coming_up']) == 10 and hidden == []
    assert db.hidden == []
    assert any('CIRCUIT BREAKER' in a for a in audit)


# ---- founder frozenset (retired QC allowlist shim) ----
def test_founder_gate():
    assert qc_user_allowed('alixgrosbard@gmail.com')
    assert qc_user_allowed('ALIXGROSBARD@gmail.com')
    assert not qc_user_allowed('random@gmail.com')
    assert not qc_user_allowed('')
