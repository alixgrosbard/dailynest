"""Audit #28/#29 on the digest editor (promoted from the QC quality-check):
- #29: two genuinely different same-day same-title items collided on one id, so
  one decision dropped BOTH. The id now includes the source email.
- #28: a removal (hide/merge) wasn't footered, so a WRONG drop vanished with no
  recovery. All editor removals now land in the recoverable footer.

The editor now hides via mark_*_hidden (DB-recoverable), so these use a fake DB.
"""
from qc_quality_review import qc_item_id, apply_qc_decisions


class _FakeDB:
    """Records mark_*_hidden calls; always succeeds (no user-recovered veto)."""
    def __init__(self):
        self.hidden = []

    def mark_event_hidden(self, uid, eid, reason):
        self.hidden.append(('event', eid, reason))
        return True

    def mark_action_hidden(self, uid, iid, reason):
        self.hidden.append(('action', iid, reason))
        return True


def test_distinct_same_title_items_get_distinct_ids():
    a = {'title': 'Pizza Lunch', 'date': '2026-06-10', 'child': 'Jack', 'source_email_id': 'A'}
    b = {'title': 'Pizza Lunch', 'date': '2026-06-10', 'child': 'Jack', 'source_email_id': 'B'}
    assert qc_item_id(a) != qc_item_id(b)


def test_one_decision_does_not_drop_the_collision_twin():
    a = {'title': 'Pizza Lunch', 'date': '2026-06-10', 'child': 'Jack',
         'source_email_id': 'A', 'event_id': 'E-A'}
    b = {'title': 'Pizza Lunch', 'date': '2026-06-10', 'child': 'Jack',
         'source_email_id': 'B', 'event_id': 'E-B'}
    sections = {'events': [a, b]}
    decisions = [{'item_id': qc_item_id(a), 'decision': 'hide',
                  'reason_class': 'quality', 'reason': 'x'}]
    db = _FakeDB()
    new_sec, hidden, audit = apply_qc_decisions(sections, decisions, db=db,
                                                user_id='u1')
    assert len(new_sec['events']) == 1          # only 'a' hidden, twin 'b' survives
    assert new_sec['events'][0]['event_id'] == 'E-B'
    assert len(hidden) == 1


def test_merge_drop_is_recoverable_in_footer():
    # The duplicate A merges into the surviving B (a kept row) — CM2 requires a
    # valid, kept target id.
    a = {'title': 'Spring Concert', 'date': '2026-06-10', 'child': 'Family',
         'source_email_id': 'A', 'event_id': 'E-A'}
    b = {'title': 'Spring Concert', 'date': '2026-06-10', 'child': 'Family',
         'source_email_id': 'B', 'event_id': 'E-B'}
    sections = {'events': [a, b]}
    decisions = [{'item_id': qc_item_id(a), 'decision': 'merge_into',
                  'merge_into_id': qc_item_id(b), 'reason': 'dup'}]
    db = _FakeDB()
    new_sec, hidden, audit = apply_qc_decisions(sections, decisions, db=db,
                                                user_id='u1')
    assert new_sec['events'] == [b]              # survivor stays
    assert len(hidden) == 1                      # footered, not silently deleted
    assert hidden[0]['_filter_reason'] == 'editor:duplicate'
    assert db.hidden == [('event', 'E-A', 'editor:duplicate')]
