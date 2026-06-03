"""Findings #3/#16: open to-dos must persist across days. _merge_durable_open_actions
merges db.get_open_action_items() rows into this run's parsed actions, deduped
by task text, mapping the DB 'child_name' column to the render's 'child' field.
"""
from main import _merge_durable_open_actions


def test_merge_adds_prior_open_todo_and_maps_child():
    parsed = [{'task': "RSVP to Mia's party", 'child': 'Family', 'deadline': None}]
    durable = [
        {'task': "RSVP to Mia's party", 'child_name': 'Family', 'deadline': None, 'item_id': 'x1'},
        {'task': "Sign the field trip form", 'child_name': 'Jack', 'deadline': '2026-06-05', 'item_id': 'x2'},
    ]
    merged = _merge_durable_open_actions(parsed, durable)
    tasks = [a['task'] for a in merged]
    assert tasks.count("RSVP to Mia's party") == 1          # not duplicated
    assert "Sign the field trip form" in tasks
    sign = next(a for a in merged if a['task'] == "Sign the field trip form")
    assert sign['child'] == 'Jack'                          # child_name -> child
    assert sign['_durable_open'] is True


def test_merge_dedups_case_and_whitespace_insensitively():
    parsed = [{'task': "Return  the  Permission Slip", 'deadline': None}]
    durable = [{'task': "return the permission slip", 'child_name': 'Family', 'deadline': '2026-06-05'}]
    merged = _merge_durable_open_actions(parsed, durable)
    assert len(merged) == 1


def test_merge_handles_empty():
    assert _merge_durable_open_actions([], []) == []
    assert len(_merge_durable_open_actions([{'task': 'A'}], [])) == 1
    assert len(_merge_durable_open_actions([], [{'task': 'B', 'child_name': 'Family'}])) == 1
