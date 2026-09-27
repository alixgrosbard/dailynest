import pytest


@pytest.mark.parametrize('clock', ['2026-09-10 15:00', '2026-09-10T15:00:00'])
def test_parent_decision_matches_equivalent_clock_formats(temp_db, clock):
    uid = temp_db.create_user('clock@example.test', 'g-clock', 'Clock')
    temp_db.add_pending_event(event_id='pickup', user_id=uid, title='Pickup',
                              start_time='2026-09-10 15:00:00', child_name='Avery',
                              source_email_id='source')
    temp_db.save_parent_item_correction(
        uid, 'event', 'pickup', new_date='2026-09-10 14:00:00')
    fact = {'kind': 'event', 'title': 'Pickup', 'child': 'Avery',
            'date': clock, 'source_email_id': 'source'}
    result = temp_db.get_parent_decisions_for_facts(uid, [fact])
    assert len(result) == 1
    assert result[0]['values']['date'] == '2026-09-10 14:00:00'
    for changed in ({'date': '2026-09-10'}, {'date': '2026-09-10 16:00'},
                    {'child': 'Blake'}):
        assert temp_db.get_parent_decisions_for_facts(uid, [dict(fact, **changed)]) == []
