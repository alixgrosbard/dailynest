"""Audit #28/#29 on the QC quality-check (live for the 3-account allowlist):
- #29: two genuinely different same-day same-title items collided on one id, so
  one decision dropped BOTH. The id now includes the source email.
- #28: a merge_into drop wasn't footered, so a WRONG merge vanished with no
  recovery. All QC removals now land in the recoverable footer.
"""
from qc_quality_review import qc_item_id, apply_qc_decisions


def test_distinct_same_title_items_get_distinct_ids():
    a = {'title': 'Pizza Lunch', 'date': '2026-06-10', 'child': 'Jack', 'source_email_id': 'A'}
    b = {'title': 'Pizza Lunch', 'date': '2026-06-10', 'child': 'Jack', 'source_email_id': 'B'}
    assert qc_item_id(a) != qc_item_id(b)


def test_one_decision_does_not_drop_the_collision_twin():
    a = {'title': 'Pizza Lunch', 'date': '2026-06-10', 'child': 'Jack', 'source_email_id': 'A'}
    b = {'title': 'Pizza Lunch', 'date': '2026-06-10', 'child': 'Jack', 'source_email_id': 'B'}
    sections = {'events': [a, b]}
    decisions = [{'item_id': qc_item_id(a), 'decision': 'drop_vague', 'reason': 'x'}]
    new_sec, hidden, audit = apply_qc_decisions(sections, decisions)
    assert len(new_sec['events']) == 1          # only 'a' dropped, twin 'b' survives
    assert len(hidden) == 1


def test_merge_drop_is_recoverable_in_footer():
    a = {'title': 'Spring Concert', 'date': '2026-06-10', 'child': 'Family', 'source_email_id': 'A'}
    sections = {'events': [a]}
    decisions = [{'item_id': qc_item_id(a), 'decision': 'merge_into', 'reason': 'dup'}]
    new_sec, hidden, audit = apply_qc_decisions(sections, decisions)
    assert new_sec['events'] == []
    assert len(hidden) == 1                      # footered, not silently deleted
    assert hidden[0]['_filter_reason'] == 'qc_merge_into'
