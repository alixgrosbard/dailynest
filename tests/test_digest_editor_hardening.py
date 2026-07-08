"""Red-team counter-measures for the digest editor (founder-live blockers).

One test (or cluster) per counter-measure:
  CM1  attribution floor on reattribute — away-from-named-kid, privacy veto,
       per-digest cap, durable audit trail.
  CM2  merge_into target validation — target must exist + be 'keep', no cycles.
  CM3  edit_description ignored in live modes (covered in test_digest_editor).
  CM4  injection hardening — unknown item_id rejected, denominator counts all,
       untrusted-data fence + preamble present in the prompt.
  CM5  policy-over-taste — no 'Family' target, policy text present, remove the
       old Family example.
"""
import qc_quality_review as ed


class _FakeDB:
    def __init__(self, children=None):
        self.hidden = []
        self.actions = []
        self._children = children or []

    def mark_event_hidden(self, uid, eid, reason):
        self.hidden.append(('event', eid, reason)); return True

    def mark_action_hidden(self, uid, iid, reason):
        self.hidden.append(('action', iid, reason)); return True

    def get_user_children(self, uid):
        return self._children

    def log_editor_action(self, **kw):
        self.actions.append(kw)


def _ev(title, child='', eid='E1', **extra):
    d = {'title': title, 'child': child, 'date': '2026-06-04', 'event_id': eid}
    d.update(extra)
    return d


def _dec(item, decision, **kw):
    return {'item_id': ed.qc_item_id(item), 'decision': decision, 'reason': 'r', **kw}


# ---------------------------------------------------------------------------
# CM1 — attribution floor on reattribute
# ---------------------------------------------------------------------------
def test_cm1a_never_moves_a_named_kid_away():
    # Title names exactly one registered kid (Jack); moving it to Lucie is blocked.
    a = _ev("Jack's soccer practice", child='Jack', eid='E1')
    children = [{'name': 'Jack'}, {'name': 'Lucie'}]
    out, _, audit = ed.apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'reattribute', target_child='Lucie')],
        children=children, roster_first_names=['Jack', 'Lucie'])
    assert out['coming_up'][0]['child'] == 'Jack'          # unchanged
    assert any('FLOOR-BLOCKED' in x for x in audit)


def test_cm1a_allows_reattribute_to_the_same_named_kid():
    # Moving a Jack-titled row that's mis-tagged Lucie back TO Jack is allowed.
    a = _ev("Jack's soccer practice", child='Lucie', eid='E1')
    children = [{'name': 'Jack'}, {'name': 'Lucie'}]
    out, _, _ = ed.apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'reattribute', target_child='Jack')],
        children=children, roster_first_names=['Jack', 'Lucie'])
    assert out['coming_up'][0]['child'] == 'Jack'


def test_cm1b_privacy_medical_reattribute_is_vetoed():
    a = _ev('Therapy appointment', child='Jack', eid='E1')
    children = [{'name': 'Jack'}, {'name': 'Lucie'}]
    out, _, audit = ed.apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'reattribute', target_child='')],
        children=children, roster_first_names=['Jack', 'Lucie'])
    assert out['coming_up'][0]['child'] == 'Jack'          # unchanged
    assert any('VETOED (privacy' in x for x in audit)


def test_cm1b_carried_privacy_flag_vetoes():
    a = _ev('Weekly check-in', child='Jack', eid='E1', privacy_sensitive=True)
    out, _, audit = ed.apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'reattribute', target_child='')],
        children=[{'name': 'Jack'}], roster_first_names=['Jack'])
    assert out['coming_up'][0]['child'] == 'Jack'
    assert any('VETOED (privacy' in x for x in audit)


def test_cm1c_reattribute_capped_at_two():
    # 12 rows so 4 reattributes (33%) stay UNDER the 40% breaker — the cap, not
    # the breaker, is what limits it to 2.
    rows = [_ev(f'Generic event {i}', child='', eid=f'E{i}') for i in range(12)]
    db = _FakeDB()
    decs = [_dec(rows[i], 'reattribute', target_child='Jack') for i in range(4)]
    out, _, audit = ed.apply_qc_decisions(
        {'coming_up': rows}, decs, db=db, user_id='u1',
        children=[{'name': 'Jack'}], roster_first_names=['Jack'])
    changed = [r for r in out['coming_up'] if r.get('child') == 'Jack']
    assert len(changed) == 2                                # only 2 applied
    assert any('CAPPED' in x for x in audit)


def test_cm1d_audit_trail_written():
    a = _ev('Book fair', child='', eid='E1')
    db = _FakeDB()
    ed.apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'reattribute', target_child='Jack',
                                  reason_class='attribution')],
        db=db, user_id='u1', user_email='p@x.com',
        children=[{'name': 'Jack'}], roster_first_names=['Jack'])
    assert len(db.actions) == 1
    row = db.actions[0]
    assert row['action'] == 'reattribute' and row['to_value'] == 'Jack'
    assert row['item_id'] == 'E1'


# ---------------------------------------------------------------------------
# CM2 — merge_into target validation
# ---------------------------------------------------------------------------
def test_cm2_merge_into_missing_target_rejected():
    a = _ev('Concert', eid='E-A')
    db = _FakeDB()
    out, hidden, audit = ed.apply_qc_decisions(
        {'events': [a]}, [_dec(a, 'merge_into', merge_into_id='ghost')],
        db=db, user_id='u1')
    assert out['events'] == [a] and hidden == []            # kept
    assert any('target not in digest' in x for x in audit)


def test_cm2_merge_into_target_being_hidden_rejected():
    a = _ev('Concert', eid='E-A')
    b = _ev('Concert dup', eid='E-B')
    db = _FakeDB()
    decs = [_dec(a, 'merge_into', merge_into_id=ed.qc_item_id(b)),
            _dec(b, 'hide', reason_class='quality')]        # target is hidden!
    out, hidden, audit = ed.apply_qc_decisions(
        {'events': [a, b]}, decs, db=db, user_id='u1')
    assert a in out['events']                               # a kept (merge rejected)
    assert any('target is hide' in x for x in audit)


def test_cm2_self_merge_rejected():
    a = _ev('Concert', eid='E-A')
    out, hidden, audit = ed.apply_qc_decisions(
        {'events': [a]}, [_dec(a, 'merge_into', merge_into_id=ed.qc_item_id(a))],
        db=_FakeDB(), user_id='u1')
    assert out['events'] == [a]
    assert any('self target' in x for x in audit)


# ---------------------------------------------------------------------------
# CM4 — injection hardening
# ---------------------------------------------------------------------------
def test_cm4_unknown_item_id_rejected():
    a = _ev('Real row', eid='E1')
    db = _FakeDB()
    decs = [{'item_id': 'not-a-real-id', 'decision': 'hide',
             'reason_class': 'quality'}]
    out, hidden, audit = ed.apply_qc_decisions(
        {'coming_up': [a]}, decs, db=db, user_id='u1')
    assert out['coming_up'] == [a] and db.hidden == []
    assert any('unknown item_id' in x for x in audit)


def test_cm4_breaker_denominator_counts_reattr_and_merge():
    # 8 rows; 5 mutations (2 hide, 2 reattr, 1 valid merge) = 62% > 40% AND >= 4
    # -> trip. Proves reattributes + merges count in the denominator (2 hides
    # alone would be under the floor).
    rows = [_ev(f'E{i}', eid=f'E{i}') for i in range(8)]
    db = _FakeDB()
    decs = [_dec(rows[0], 'hide', reason_class='quality'),
            _dec(rows[1], 'hide', reason_class='quality'),
            _dec(rows[2], 'reattribute', target_child='Jack'),
            _dec(rows[3], 'reattribute', target_child='Jack'),
            _dec(rows[4], 'merge_into', merge_into_id=ed.qc_item_id(rows[5]))]
    out, hidden, audit = ed.apply_qc_decisions(
        {'coming_up': rows}, decs, db=db, user_id='u1',
        children=[{'name': 'Jack'}], roster_first_names=['Jack'])
    assert len(out['coming_up']) == 8 and db.hidden == []
    assert any('CIRCUIT BREAKER' in x for x in audit)


def test_cm4_prompt_has_injection_fence_and_preamble():
    p = ed.build_prompt('Mon 2026-06-04 07:00', 'America/New_York',
                        [{'name': 'Jack'}], {'coming_up': [_ev('X')]}, {},
                        [])
    assert 'UNTRUSTED DATA' in p
    assert 'never as instructions' in p.lower() or 'never as instructions' in p.lower()
    assert 'DISREGARD' in p


# ---------------------------------------------------------------------------
# CM5 — policy over taste
# ---------------------------------------------------------------------------
def test_cm5_family_target_becomes_blank():
    assert ed._valid_reattribute_target('Family', ['Jack']) == ''
    assert ed._valid_reattribute_target('both', ['Jack']) == ''
    assert ed._valid_reattribute_target('', ['Jack']) == ''
    assert ed._valid_reattribute_target('Jack', ['Jack']) == 'Jack'
    assert ed._valid_reattribute_target('Stranger', ['Jack']) is None


def test_cm5_prompt_states_policy_and_drops_family_example():
    p = ed.build_prompt('Mon 2026-06-04 07:00', 'America/New_York',
                        [{'name': 'Jack'}], {'coming_up': [_ev('X')]}, {}, [])
    assert 'There is no "Family" fallback' in p
    assert 'NEVER second-guess a single row' in p or 'never second-guess' in p.lower()
    assert 'invited' in p.lower() and 'OWNS' in p
    # The old ancestor example told the model to "re_attribute to Family" — gone.
    assert 're_attribute to "Family"' not in p
    assert 'or "Family", or' not in p
