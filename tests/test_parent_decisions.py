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


def test_occurrence_correction_does_not_change_sibling_or_next_week(temp_db, monkeypatch):
    monkeypatch.setattr('briefing_upgrades.enabled_for_user',lambda db,uid: True)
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


def test_action_stage1_never_merges_same_text_across_children(temp_db, monkeypatch):
    monkeypatch.setattr('briefing_upgrades.enabled_for_user',lambda db,uid: True)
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


def test_nonpilot_keeps_legacy_same_source_action_dedup(temp_db, monkeypatch):
    monkeypatch.setattr('briefing_upgrades.enabled_for_user',lambda db,uid: False)
    uid=str(uuid.uuid4()); temp_db.create_user(uid,'p@example.com')
    a=temp_db.add_action_item('a','Return form',uid,source_email_id='mail',
                              child_name='Jack',deadline='2026-09-10')
    b=temp_db.add_action_item('b','Return form',uid,source_email_id='mail',
                              child_name='Lucie',deadline='2026-09-17')
    assert b==a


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


def test_source_proven_series_stop_is_kid_scoped_and_undoable(temp_db, monkeypatch):
    monkeypatch.setattr('briefing_upgrades.enabled_for_user',lambda db,uid: True)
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
    assert temp_db.undo_parent_series_stop(uid, decision, 'event', 'jack-1')
    assert temp_db.get_pending_event('jack-2')['dismissed_at'] is None


def test_series_stop_rejects_unproven_key(temp_db):
    uid = str(uuid.uuid4())
    temp_db.create_user(uid, 'parent@example.com')
    temp_db.add_pending_event('e1', 'Karate', '2026-09-10', user_id=uid,
                              child_name='Jack', source_series_key='U8',
                              series_key_evidence='The source says U8')
    assert temp_db.save_parent_series_stop(uid, 'event', 'e1') is None


def test_undo_route_is_post_only_and_rejects_invalid_link(client):
    path = '/fix-item/event/e1/undo/decision-1?u=user-1&t=bad'
    assert client.get(path).status_code == 405
    assert client.post(path).status_code == 404


def test_new_stopped_writer_row_is_not_rendered(temp_db):
    import oneshot_digest
    uid = str(uuid.uuid4()); temp_db.create_user(uid, 'p@example.com')
    key = 'https://karate.example/series/abc'
    temp_db.add_pending_event('old','Karate','2026-09-10',user_id=uid,
        child_name='Jack',source_email_id='old-mail',source_series_key=key,
        series_key_evidence='source URL')
    temp_db.save_parent_series_stop(uid,'event','old')
    parsed={'events':[{'title':'Karate','date':'2026-09-17','child':'Jack',
        'gmail_id':'new-mail','source_series_key':key,
        'series_key_evidence':'source URL'}],'action_items':[]}
    out=oneshot_digest.persist_one_brain_letter(temp_db,uid,parsed,'https://dailynest.io')
    assert out['events'][0]['dismissed_at']


def test_series_undo_restores_future_target_but_not_newer_stop(temp_db):
    uid = str(uuid.uuid4()); temp_db.create_user(uid, 'p@example.com')
    key='https://karate.example/series/abc'
    temp_db.add_pending_event('old','Karate','2026-09-10',user_id=uid,
        child_name='Jack',source_series_key=key,series_key_evidence='source URL')
    first=temp_db.save_parent_series_stop(uid,'event','old')
    temp_db.add_pending_event('future','Karate','2026-09-17',user_id=uid,
        child_name='Jack',source_series_key=key,series_key_evidence='source URL')
    second=temp_db.save_parent_series_stop(uid,'event','future')
    assert not temp_db.undo_parent_series_stop(uid,first,'event','old')
    assert not temp_db.undo_parent_series_stop(uid,second,'event','old')
    assert temp_db.get_pending_event('future')['dismissed_at']
    assert temp_db.undo_parent_series_stop(uid,second,'event','future')


def test_series_undo_does_not_clear_later_manual_dismissal(temp_db):
    uid=str(uuid.uuid4()); temp_db.create_user(uid,'p@example.com')
    key='https://karate.example/series/abc'
    temp_db.add_pending_event('e1','Karate','2026-09-10',user_id=uid,
        child_name='Jack',source_series_key=key,series_key_evidence='source URL')
    decision=temp_db.save_parent_series_stop(uid,'event','e1')
    temp_db.dismiss_event(uid,'e1')
    with temp_db._connection() as conn:
        conn.execute("""INSERT INTO dismiss_signals
            (user_id,item_kind,item_id) VALUES (?,?,?)""",(uid,'event','e1'))
        conn.commit()
    assert temp_db.undo_parent_series_stop(uid,decision,'event','e1')
    assert temp_db.get_pending_event('e1')['dismissed_at'] is not None


def test_series_kid_correction_applies_to_future_occurrences_only(temp_db):
    uid = str(uuid.uuid4()); temp_db.create_user(uid, 'p@example.com')
    key='https://karate.example/series/abc'
    temp_db.add_pending_event('jack','Karate','2026-09-10',user_id=uid,
        child_name='Jack',source_series_key=key,series_key_evidence='source URL')
    decision=temp_db.save_parent_item_correction(
        uid,'event','jack',new_child='James',scope='series')
    assert decision and temp_db.get_pending_event('jack')['child_name']=='James'
    temp_db.add_pending_event('future','Karate','2026-09-17',user_id=uid,
        child_name='Jack',source_series_key=key,series_key_evidence='source URL')
    assert temp_db.get_pending_event('future')['child_name']=='James'
    assert temp_db.undo_parent_series_stop(uid,decision,'event','jack')
    assert temp_db.get_pending_event('jack')['child_name']=='Jack'
    assert temp_db.get_pending_event('future')['child_name']=='Jack'
    assert temp_db.save_parent_item_correction(
        uid,'event','jack',new_date='2026-09-11',scope='series') is None


def test_newer_series_correction_owns_original_child_alias(temp_db):
    uid=str(uuid.uuid4()); temp_db.create_user(uid,'p@example.com')
    key='https://karate.example/series/chain'
    temp_db.add_pending_event('first','Karate','2026-09-10',user_id=uid,
        child_name='Jack',source_series_key=key,series_key_evidence='source URL')
    first=temp_db.save_parent_item_correction(uid,'event','first',new_child='James',scope='series')
    second=temp_db.save_parent_item_correction(uid,'event','first',new_child='Jamie',scope='series')
    temp_db.add_pending_event('future','Karate','2026-09-17',user_id=uid,
        child_name='Jack',source_series_key=key,series_key_evidence='source URL')
    assert temp_db.get_pending_event('future')['child_name']=='Jamie'
    assert not temp_db.undo_parent_series_stop(uid,first,'event','first')
    assert temp_db.undo_parent_series_stop(uid,second,'event','first')


def test_valid_signed_fix_route_saves_and_offers_post_undo(client, monkeypatch):
    import hashlib, hmac, os
    from database import Database
    db=Database(); uid=db.create_user('p@example.com','google-route')
    monkeypatch.setenv('BRIEFING_UPGRADES_ENABLED','1')
    monkeypatch.setenv('BRIEFING_UPGRADES_ALLOWLIST','p@example.com')
    from briefing_upgrades import enabled_for_user
    assert enabled_for_user(db,uid)
    db.add_pending_event('route-event','Karate','2026-09-10',user_id=uid,
                         child_name='Jack',source_email_id='mail')
    payload=f'fix:{uid}:event:route-event'.encode()
    token=hmac.new(os.environ.get('SECRET_KEY','dev-secret-key-change-in-prod').encode(),
                   payload,hashlib.sha256).hexdigest()[:32]
    response=client.post(
        f'/fix-item/event/route-event/apply?u={uid}&t={token}',
        data={'new_child':'Family','new_date':'2026-09-10','new_time':''})
    assert response.status_code==200
    assert b'Undo this change' in response.data
    assert Database().get_pending_event('route-event')['child_name']=='Family'


def test_signed_series_undo_is_bound_to_original_item(client, monkeypatch):
    import hashlib,hmac,os
    from database import Database
    db=Database(); uid=db.create_user('p2@example.com','google-series-route')
    monkeypatch.setenv('BRIEFING_UPGRADES_ENABLED','1')
    monkeypatch.setenv('BRIEFING_UPGRADES_ALLOWLIST','p2@example.com')
    from briefing_upgrades import enabled_for_user
    assert enabled_for_user(db,uid)
    key='https://karate.example/series/route'
    for item in ('one','other'):
        db.add_pending_event(item,item.title(),'2026-09-10',user_id=uid,
            child_name='Jack',source_series_key=key+item,
            series_key_evidence='source URL')
    def token(item):
        return hmac.new(os.environ.get('SECRET_KEY','dev-secret-key-change-in-prod').encode(),
            f'fix:{uid}:event:{item}'.encode(),hashlib.sha256).hexdigest()[:32]
    response=client.post(f'/fix-item/event/one/stop-series?u={uid}&t={token("one")}')
    assert response.status_code==200
    with Database()._connection() as conn:
        decision=conn.execute("SELECT decision_id FROM parent_item_decisions WHERE item_id='one'").fetchone()[0]
    wrong=client.post(f'/fix-item/event/other/undo-series/{decision}?u={uid}&t={token("other")}')
    assert wrong.status_code==404
    right=client.post(f'/fix-item/event/one/undo-series/{decision}?u={uid}&t={token("one")}')
    assert right.status_code==302


def test_nonpilot_fix_keeps_legacy_update_without_new_authority(client, monkeypatch):
    import hashlib,hmac,os
    from database import Database
    monkeypatch.delenv('BRIEFING_UPGRADES_ENABLED',raising=False)
    db=Database(); uid=db.create_user('legacy@example.com','google-legacy')
    db.add_pending_event('legacy-event','Karate','2026-09-10',user_id=uid,
                         child_name='Jack',source_email_id='mail')
    token=hmac.new(os.environ.get('SECRET_KEY','dev-secret-key-change-in-prod').encode(),
        f'fix:{uid}:event:legacy-event'.encode(),hashlib.sha256).hexdigest()[:32]
    response=client.post(f'/fix-item/event/legacy-event/apply?u={uid}&t={token}',
                         data={'new_child':'Family','new_date':'2026-09-10'})
    assert response.status_code==200 and b'Undo this change' not in response.data
    with Database()._connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM parent_item_decisions").fetchone()[0]==0


def test_postgres_parent_decision_api_matches_sqlite_signatures():
    import inspect
    from database import Database
    from database_pg import PostgresDatabase
    for name in ('save_parent_item_correction','undo_parent_decision',
                 'save_parent_series_stop','undo_parent_series_stop',
                 'get_parent_decisions_for_facts'):
        assert list(inspect.signature(getattr(Database,name)).parameters) == list(
            inspect.signature(getattr(PostgresDatabase,name)).parameters)
