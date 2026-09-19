import digest_safety_gate as gate


def test_pause_marker_waits_for_durable_alert(monkeypatch, temp_db):
    monkeypatch.setattr(gate, '_send_founder_alert', lambda *a, **k: False)
    gate.record_pause_skip(temp_db, 'u1', 'parent@example.com')
    assert not temp_db.pause_alert_sent_today()

    monkeypatch.setattr(gate, '_send_founder_alert', lambda *a, **k: True)
    gate.record_pause_skip(temp_db, 'u1', 'parent@example.com')
    assert temp_db.pause_alert_sent_today()


def test_resolved_marker_waits_for_durable_alert(monkeypatch):
    class DB:
        def __init__(self):
            self.marked = 0

        def get_holds_needing_resolved_followup(self, within_minutes):
            return [{'id': 7, 'user_email': 'parent@example.com',
                     'released_at': '2026-09-18 14:00:00'}]

        def mark_hold_resolved_followup_sent(self, hold_id):
            self.marked += 1
            return True

    db = DB()
    monkeypatch.setattr(gate, '_send_founder_alert', lambda *a, **k: False)
    gate._process_resolved_followups(db)
    assert db.marked == 0
    monkeypatch.setattr(gate, '_send_founder_alert', lambda *a, **k: True)
    gate._process_resolved_followups(db)
    assert db.marked == 1

