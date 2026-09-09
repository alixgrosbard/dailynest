import uuid


def _event(db, uid, event_id='e1', source='mail-1', group=None,
           child='Jack', date='2026-09-10', title='Karate'):
    return db.add_pending_event(
        event_id=event_id, user_id=uid, title=title, start_time=date,
        child_name=child, source_email_id=source, event_group_id=group)


def test_correction_is_atomic_and_reparse_cannot_overwrite_it(temp_db):
    uid = str(uuid.uuid4())
    temp_db.create_user(uid, 'parent@example.com')
    _event(temp_db, uid)

    decision = temp_db.save_parent_item_correction(
        uid, 'event', 'e1', new_child='Lucie', new_date='2026-09-12')
    assert decision and temp_db.get_pending_event('e1')['child_name'] == 'Lucie'

    assert _event(temp_db, uid, event_id='reparse', child='Jack',
                  date='2026-09-10') == 'e1'
    row = temp_db.get_pending_event('e1')
    assert (row['child_name'], row['start_time']) == ('Lucie', '2026-09-12')


def test_correction_undo_restores_previous_values_and_is_idempotent(temp_db):
    uid = str(uuid.uuid4())
    temp_db.create_user(uid, 'parent@example.com')
    _event(temp_db, uid)
    decision = temp_db.save_parent_item_correction(
        uid, 'event', 'e1', new_date='2026-09-12')

    assert temp_db.undo_parent_decision(uid, decision)
    assert temp_db.get_pending_event('e1')['start_time'] == '2026-09-10'
    assert not temp_db.undo_parent_decision(uid, decision)
    assert not temp_db.undo_parent_decision('different-user', decision)


def test_old_undo_cannot_overwrite_a_newer_correction(temp_db):
    uid = str(uuid.uuid4())
    temp_db.create_user(uid, 'parent@example.com')
    _event(temp_db, uid)
    first = temp_db.save_parent_item_correction(
        uid, 'event', 'e1', new_date='2026-09-11')
    second = temp_db.save_parent_item_correction(
        uid, 'event', 'e1', new_date='2026-09-12')
    assert not temp_db.undo_parent_decision(uid, first, 'event', 'e1')
    assert temp_db.get_pending_event('e1')['start_time'] == '2026-09-12'
    assert temp_db.undo_parent_decision(uid, second, 'event', 'e1')
    assert temp_db.get_pending_event('e1')['start_time'] == '2026-09-11'


def test_done_action_stays_done_when_same_source_is_reprocessed(temp_db):
    uid = str(uuid.uuid4())
    temp_db.create_user(uid, 'parent@example.com')
    temp_db.add_action_item('a1', 'Return form', uid, deadline='2026-09-10',
                            child_name='Jack', source_email_id='mail-1')
    temp_db.mark_action_done('a1')
    returned = temp_db.add_action_item(
        'new', 'Return form', uid, deadline='2026-09-10',
        child_name='Jack', source_email_id='mail-1')
    assert returned == 'a1'
    assert temp_db.get_action_item('a1')['done'] == 1


def test_occurrence_correction_does_not_change_sibling_or_next_week(temp_db):
    uid = str(uuid.uuid4())
    temp_db.create_user(uid, 'parent@example.com')
    _event(temp_db, uid, 'this-week', 'mail-1', 7, 'Jack', '2026-09-10')
    _event(temp_db, uid, 'next-week', 'mail-2', 7, 'Jack', '2026-09-17')
    _event(temp_db, uid, 'sibling', 'mail-3', 7, 'Lucie', '2026-09-10',
           'Lucie Karate')

    temp_db.save_parent_item_correction(
        uid, 'event', 'this-week', new_date='2026-09-11')
    assert temp_db.get_pending_event('next-week')['start_time'] == '2026-09-17'
    assert temp_db.get_pending_event('sibling')['start_time'] == '2026-09-10'
    assert temp_db.save_parent_item_correction(
        uid, 'event', 'next-week', new_date='2026-09-18', scope='series') is None


def test_action_stage1_never_merges_same_text_across_children(temp_db):
    uid = str(uuid.uuid4())
    temp_db.create_user(uid, 'parent@example.com')
    a = temp_db.add_action_item('a', 'Bring a water bottle', uid,
                                source_email_id='mail-1', child_name='Jack')
    b = temp_db.add_action_item('b', 'Bring a water bottle', uid,
                                source_email_id='mail-1', child_name='Lucie')
    assert a != b
    c = temp_db.add_action_item('c', 'Bring a water bottle', uid,
                                source_email_id='mail-1', child_name='Jack',
                                deadline='2026-09-17')
    assert c not in (a, b)


def test_parent_decision_context_requires_proven_identity(temp_db):
    uid = str(uuid.uuid4())
    temp_db.create_user(uid, 'parent@example.com')
    _event(temp_db, uid)
    temp_db.save_parent_item_correction(uid, 'event', 'e1', new_child='Lucie')

    assert temp_db.get_parent_decisions_for_facts(uid, [
        {'kind': 'event', 'gmail_id': 'mail-1', 'title': 'Karate',
         'child': 'Jack', 'date': '2026-09-10'}
    ])[0]['values']['child_name'] == 'Lucie'
    assert temp_db.get_parent_decisions_for_facts(uid, [
        {'kind': 'event', 'gmail_id': 'different', 'title': 'Karate',
         'child': 'Jack', 'date': '2026-09-10'}
    ]) == []
    assert temp_db.get_parent_decisions_for_facts(uid, [
        {'kind': 'event', 'gmail_id': 'mail-1', 'title': 'Karate',
         'child': 'Lucie', 'date': '2026-09-17'}
    ]) == []


def test_one_brain_uses_saved_values_and_keeps_stable_id(temp_db):
    import oneshot_digest
    uid = str(uuid.uuid4())
    temp_db.create_user(uid, 'parent@example.com')
    _event(temp_db, uid)
    temp_db.save_parent_item_correction(
        uid, 'event', 'e1', new_child='Lucie', new_date='2026-09-12 16:00:00')
    parsed = {'events': [{'title': 'Karate', 'date': '2026-09-10',
                          'child': 'Jack', 'gmail_id': 'mail-1'}],
              'action_items': []}

    out = oneshot_digest.persist_one_brain_letter(
        temp_db, uid, parsed, 'https://dailynest.io')
    assert out['events'][0]['event_id'] == 'e1'
    assert out['events'][0]['date'] == '2026-09-12 16:00:00'
    assert out['events'][0]['child'] == 'Lucie'


def test_source_proven_series_stop_is_kid_scoped_and_undoable(temp_db):
    uid = str(uuid.uuid4())
    temp_db.create_user(uid, 'parent@example.com')
    key = 'https://karate.example/enrollments/series/abc123'
    for event_id, child, day in [('jack-1','Jack','2026-09-10'),
                                  ('jack-2','Jack','2026-09-17'),
                                  ('lucie-1','Lucie','2026-09-10')]:
        temp_db.add_pending_event(
            event_id, ('Lucie Karate' if child == 'Lucie' else 'Karate'), day,
            user_id=uid, child_name=child,
            source_email_id=event_id, source_series_key=key,
            series_key_evidence='Enrollment URL in source')
    temp_db.add_action_item(
        'gear', 'Bring belt', uid, child_name='Jack', source_email_id='gear-mail',
        source_series_key=key, series_key_evidence='Enrollment URL in source')

    decision = temp_db.save_parent_series_stop(uid, 'event', 'jack-1')
    assert decision
    assert temp_db.get_pending_event('jack-2')['dismissed_at']
    assert temp_db.get_action_item('gear')['dismissed_at']
    assert temp_db.get_pending_event('lucie-1')['dismissed_at'] is None
    temp_db.add_pending_event(
        'jack-3', 'Karate', '2026-09-24', user_id=uid, child_name='Jack',
        source_email_id='future', source_series_key=key,
        series_key_evidence='Enrollment URL in source')
    assert temp_db.get_pending_event('jack-3')['dismissed_at']
    assert temp_db.undo_parent_series_stop(uid, decision)
    assert temp_db.get_pending_event('jack-2')['dismissed_at'] is None


def test_series_stop_rejects_unproven_key(temp_db):
    uid = str(uuid.uuid4())
    temp_db.create_user(uid, 'parent@example.com')
    temp_db.add_pending_event('e1', 'Karate', '2026-09-10', user_id=uid,
                              child_name='Jack', source_series_key='U8')
    assert temp_db.save_parent_series_stop(uid, 'event', 'e1') is None


def test_undo_route_is_post_only_and_rejects_invalid_link(client):
    path = '/fix-item/event/e1/undo/decision-1?u=user-1&t=bad'
    assert client.get(path).status_code == 405
    assert client.post(path).status_code == 404
