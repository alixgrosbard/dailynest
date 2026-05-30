"""Phase 1: the action/bring persist helper threads thread_id + event_group_id
into the DB call. (The inline event/schedule_change sites are covered by the
DB round-trip tests + engineering review; this pins the one helper that is
unit-isolable.)"""
import main


def test_persist_action_items_passes_thread_and_group():
    captured = []

    class _CaptureDB:
        def add_action_item(self, **kw):
            captured.append(kw)
            return f"id-{kw.get('task')}"

        def is_action_done(self, _aid):
            return False

        def is_action_dismissed(self, _aid):
            return False

    parsed = {
        "action_items": [
            {"task": "Submit form", "thread_id": "th-1", "event_group_id": 2}
        ],
        "items_to_bring": [
            {"item": "pajamas", "thread_id": "th-2", "event_group_id": 5}
        ],
    }
    main._persist_and_filter_action_items(
        _CaptureDB(), parsed, "u1", "https://dailynest.io"
    )
    by_task = {c.get("task"): c for c in captured}
    assert by_task["Submit form"]["thread_id"] == "th-1"
    assert by_task["Submit form"]["event_group_id"] == 2
    assert by_task["pajamas"]["thread_id"] == "th-2"
    assert by_task["pajamas"]["event_group_id"] == 5
