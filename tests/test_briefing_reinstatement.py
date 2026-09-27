def test_only_newer_explicit_reinstatement_clears_cancellation(temp_db):
    uid = temp_db.create_user('parent@example.test', 'g-parent', 'Parent')
    temp_db.add_pending_event(event_id='practice', user_id=uid, title='Practice',
                              start_time='2026-09-10 15:00:00',
                              child_name='Avery', source_email_id='invite')
    temp_db.register_briefing_item_source(uid, 'event', 'practice', {
        'gmail_id': 'invite', 'date': '2026-09-08 12:00:00'})

    def update(source_id, hour, quote, **values):
        source = {'gmail_id': source_id, 'date': f'2026-09-09 {hour}:00:00',
                  'body': quote}
        return temp_db.apply_briefing_state_updates(uid, [{
            'kind': 'event', 'item_id': 'practice',
            'source_email_ids': [source_id], 'evidence_quote': quote,
            **values,
        }], [source])

    assert update('canceled', '13', 'Practice is canceled tomorrow',
                  status='canceled')['accepted']
    assert not update('old-active', '12', 'Practice is back on tomorrow',
                      status='active')['accepted']
    # A date correction alone cannot silently reinstate a canceled event.
    assert update('date', '14', 'The date is September 11',
                  values={'start_time': '2026-09-11 15:00:00'})['accepted']
    assert temp_db.get_briefing_remember_state(uid)[0]['canceled'] is True

    assert update('reinstated', '15', 'Practice is back on tomorrow',
                  status='active')['accepted']
    assert temp_db.get_briefing_remember_state(uid)[0]['canceled'] is False
    events, _ = temp_db.annotate_sms_candidates(
        uid, [temp_db.get_pending_event('practice')], [])
    assert events[0]['_briefing_canceled'] is False
