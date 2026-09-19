from copy import deepcopy

import pytest


AMENDMENT = (
    'HHS Girls Varsity Soccer Youth Appreciation Night vs Bayside game '
    'has an amended kick off time of 5pm - not 7pm as originally scheduled. '
    'See everyone at 5pm at Harbor Stadium tomorrow (9/18). '
    'Activities start at 4:30pm.'
)

CROSS_EVENT_AMENDMENT = (
    'Springfield varsity football game remains at 6 PM. '
    'Riverdale varsity soccer game amended kickoff to 5pm - instead of 6pm. '
    'Tuesday September 22. Activities start at 4:30pm.'
)

ALIAS_AMENDMENT = (
    'Youth Soccer Families - due to weather tomorrows Harbor Girls Varsity '
    'Soccer Youth Appreciation Night vs Bayside game has an amended kick off '
    'time of 5pm - not 7pm as originally scheduled. Support HHS Girls Varsity '
    'Soccer Team vs Bayside Tigers at 5pm on 9/18. Activities start at 4:30pm.'
)

ALIAS_ORIGINAL = {
    'gmail_id': 'alias-original', 'source_mailbox_user_id': 'mailbox-1',
    'date': '2026-09-14 08:00:00',
    'subject': 'HHS Girls Soccer - Youth Appreciation Night - Friday September 18th',
    'body': ('Harbor Girls High School players are welcome.\n\n'
             'The Harbor Cardinals will host Bayside Tigers at 7pm at Harbor '
             'Stadium on Friday September 18th for their annual Youth '
             'Appreciation Night event.'),
}


def _alias_parsed():
    return {
        'events': [
            {'title': 'HHS Girls Soccer: Youth Appreciation Night',
             'date': '2026-09-18 19:00:00', 'time': '', 'child': 'Unknown',
             'gmail_id': 'alias-original', 'source_kind': 'memory',
             '_state_item_id': 'alias-game'},
            {'title': 'HHS Girls Varsity Soccer: Youth Appreciation Night vs Bayside',
             'date': '2026-09-18', 'time': '5 PM', 'child': 'Unknown',
             'description': ''},
        ], 'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
    }


def _alias_stored(*, unrelated=False):
    rows = [{
        'event_id': 'alias-game',
        'title': 'HHS Girls Soccer: Youth Appreciation Night',
        'start_time': '2026-09-18 19:00:00', 'child_name': 'Unknown',
        'source_email_id': 'alias-original', 'source_mailbox_user_id': 'mailbox-1',
        'created_at': '2026-09-14 08:00:00',
    }]
    if unrelated:
        rows.append({
            'event_id': 'unrelated-later-row', 'title': 'Harbor concert',
            'start_time': '2026-09-18 19:00:00', 'child_name': 'Unknown',
            'source_email_id': 'unrelated-original',
            'source_mailbox_user_id': 'mailbox-1', 'created_at': '2026-09-14 08:00:00',
        })
    return rows


def _alias_sources(original=ALIAS_ORIGINAL, *, truncated=False):
    current = {
        'gmail_id': 'alias-correction', 'source_mailbox_user_id': 'mailbox-1',
        'date': '2026-09-17 08:00:00', 'subject': 'Soccer update',
        'sender': 'athletics@example.test', 'body': ALIAS_AMENDMENT,
    }
    if truncated:
        current['body_truncated'] = 'true'
    return [current] + ([original] if original is not None else [])


def _parsed():
    return {
        'events': [
            {
                'title': 'HHS Girls Soccer: Youth Appreciation Night',
                'date': '2026-09-18 19:00:00',
                'time': '',
                'child': 'Unknown',
                'gmail_id': 'old-source',
                'source_kind': 'memory',
                '_state_item_id': 'soccer-night',
            },
            {
                'title': ('HHS Girls Varsity Soccer: Youth Appreciation '
                          'Night vs Bayside'),
                'date': '2026-09-18',
                'time': '5 PM',
                'child': 'Unknown',
                'description': '',
            },
            {
                'title': 'Youth activities',
                'date': '2026-09-18',
                'time': '4:30 PM',
                'child': 'Unknown',
                'description': 'Activities start at 4:30 PM.',
            },
        ],
        'action_items': [],
        'schedule_changes': [],
        'items_to_bring': [],
        'coming_up': [],
    }


def _stored():
    return [{
        'event_id': 'soccer-night',
        'title': 'HHS Girls Soccer: Youth Appreciation Night',
        'start_time': '2026-09-18 19:00:00',
        'child_name': 'Unknown',
        'source_email_id': 'old-source',
        'source_mailbox_user_id': 'mailbox-1',
        'created_at': '2026-09-14 08:00:00',
    }]


def _emails():
    return [{
        'gmail_id': 'new-source',
        'source_mailbox_user_id': 'mailbox-1',
        'subject': 'Youth Appreciation Night update',
        'sender': 'athletics@example.test',
        'date': '2026-09-17 08:00:00',
        'body': AMENDMENT,
    }]


def test_preview_reconciles_unique_explicit_amendment_without_changing_activity():
    from oneshot_digest import reconcile_source_backed_schedule_amendments

    parsed = _parsed()
    original = deepcopy(parsed)
    result = reconcile_source_backed_schedule_amendments(
        parsed, _stored(), _emails(), '2026-09-17')

    game, activity = result['events']
    assert game['_state_item_id'] == 'soccer-night'
    assert game['date'] == '2026-09-18'
    assert game['time'] == '5:00 PM'
    assert game['gmail_id'] == 'new-source'
    assert game['source_mailbox_user_id'] == 'mailbox-1'
    assert game['description'] == 'Activities start at 4:30pm.'
    assert game['_context_event_titles'] == [
        'HHS Girls Soccer: Youth Appreciation Night']
    assert activity == original['events'][2]
    assert result['_source_backed_schedule_updates'][0]['item_id'] == 'soccer-night'


def test_live_accepts_self_contained_amendment_without_legacy_baseline(temp_db):
    from source_backed_amendments import SOURCE_BACKED_AMENDMENT_PROOF

    uid = temp_db.create_user('harbor@example.test', 'mailbox-1', 'Pat')
    temp_db.add_pending_event(
        'soccer-night', 'HHS Girls Soccer: Youth Appreciation Night',
        '2026-09-18 19:00:00', user_id=uid, child_name='Unknown',
        source_email_id='old-source', source_mailbox_user_id='mailbox-1')
    with temp_db._connection() as conn:
        conn.execute("UPDATE pending_events SET created_at='2026-09-14 08:00:00' "
                     "WHERE event_id='soccer-night'")
        conn.commit()
    update = {
        'kind': 'event', 'item_id': 'soccer-night', 'confirmed': True,
        'values': {'start_time': '2026-09-18 17:00:00'},
        'field_quotes': {'start_time': AMENDMENT}, 'evidence_quote': AMENDMENT,
        'source_email_ids': ['new-source'],
        '_source_backed_amendment': {
            'proof': SOURCE_BACKED_AMENDMENT_PROOF,
            'old_value': '2026-09-18 19:00:00',
            'new_value': '2026-09-18 17:00:00',
        },
    }
    result = temp_db.apply_briefing_state_updates(
        uid, [update], _emails(), schedule_only=True)

    assert result['accepted'][0]['item_id'] == 'soccer-night'
    assert temp_db.get_pending_event('soccer-night')['start_time'] == \
        '2026-09-18 17:00:00'
    assert temp_db.get_pending_event('soccer-night')['description'] == \
        'Activities start at 4:30pm.'


def test_rejected_projected_amendment_restores_parent_corrected_event_before_persist(
        temp_db, monkeypatch):
    """A rejected live repair must not leave the projected row as a sibling."""
    import oneshot_digest

    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', 'harbor@example.test')
    uid = temp_db.create_user('harbor@example.test', 'mailbox-1', 'Pat')
    temp_db.add_pending_event(
        'soccer-night', 'HHS Girls Soccer: Youth Appreciation Night',
        '2026-09-18 19:00:00', user_id=uid, child_name='Unknown',
        source_email_id='old-source', source_mailbox_user_id='mailbox-1')
    with temp_db._connection() as conn:
        conn.execute("UPDATE pending_events SET created_at='2026-09-14 08:00:00' "
                     "WHERE event_id='soccer-night'")
        conn.commit()

    projected = oneshot_digest.reconcile_source_backed_schedule_amendments(
        _parsed(), _stored(), _emails(), '2026-09-17')
    # The parent changes the occurrence after preview reconstruction but
    # before the attempted durable update.
    assert temp_db.save_parent_item_correction(
        uid, 'event', 'soccer-night', new_date='2026-09-19 19:00:00')
    out = oneshot_digest.apply_writer_state_updates(
        temp_db, uid, projected, _emails(), apply_updates=True)

    restored = out['events'][0]
    assert restored['title'] == 'HHS Girls Soccer: Youth Appreciation Night'
    assert restored['date'] == '2026-09-19 19:00:00'
    assert restored['time'] == '7:00 PM'
    assert restored['gmail_id'] == 'old-source'
    assert '_source_backed_amendment_proof' not in restored
    persisted = oneshot_digest.persist_one_brain_letter(
        temp_db, uid, out, 'https://example.test')
    assert [row['event_id'] for row in persisted['events']
            if row['title'] == 'HHS Girls Soccer: Youth Appreciation Night'] == \
        ['soccer-night']
    with temp_db._connection() as conn:
        assert conn.execute(
            'SELECT COUNT(*) FROM pending_events WHERE user_id=?', (uid,)
        ).fetchone()[0] == 2


def test_accepted_amendment_reuses_original_control_id_and_is_idempotent(
        temp_db, monkeypatch):
    import oneshot_digest

    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', 'harbor@example.test')
    uid = temp_db.create_user('harbor@example.test', 'mailbox-1', 'Pat')
    temp_db.add_pending_event(
        'soccer-night', 'HHS Girls Soccer: Youth Appreciation Night',
        '2026-09-18 19:00:00', user_id=uid, child_name='Unknown',
        source_email_id='old-source', source_mailbox_user_id='mailbox-1')
    with temp_db._connection() as conn:
        conn.execute("UPDATE pending_events SET created_at='2026-09-14 08:00:00' "
                     "WHERE event_id='soccer-night'")
        conn.commit()

    parsed = oneshot_digest.reconcile_source_backed_schedule_amendments(
        _parsed(), _stored(), _emails(), '2026-09-17')
    parsed = oneshot_digest.apply_writer_state_updates(
        temp_db, uid, parsed, _emails(), apply_updates=True)
    persisted = oneshot_digest.persist_one_brain_letter(
        temp_db, uid, parsed, 'https://example.test')
    games = [row for row in persisted['events'] if 'Soccer' in row['title']]
    assert [row['event_id'] for row in games] == ['soccer-night']
    stored = temp_db.get_pending_event('soccer-night')
    assert stored['start_time'] == '2026-09-18 17:00:00'
    assert stored['source_email_id'] == 'new-source'
    assert stored['description'] == 'Activities start at 4:30pm.'

    state = {row['item_id']: row for row in
             temp_db.get_briefing_remember_state(uid)}
    replay = oneshot_digest.reconcile_source_backed_schedule_amendments(
        _parsed(), [stored], _emails(), '2026-09-17',
        state_by_event_id=state)
    replay_games = [row for row in replay['events'] if 'Soccer' in row['title']]
    assert len(replay_games) == 1
    assert replay_games[0]['_state_item_id'] == 'soccer-night'
    assert replay_games[0]['gmail_id'] == 'new-source'

    stale_source = _emails()
    stale_source[0]['gmail_id'] = 'different-old-source'
    stale = oneshot_digest.reconcile_source_backed_schedule_amendments(
        _parsed(), [stored], stale_source, '2026-09-17',
        state_by_event_id=state)
    assert len([row for row in stale['events'] if 'Soccer' in row['title']]) == 2


def test_amendment_projection_rejects_canceled_target_and_invalid_new_range():
    from oneshot_digest import reconcile_source_backed_schedule_amendments

    canceled = reconcile_source_backed_schedule_amendments(
        _parsed(), _stored(), _emails(), '2026-09-17',
        state_by_event_id={'soccer-night': {'canceled': 1}})
    assert len(canceled['events']) == 3

    impossible = _stored()
    impossible[0]['end_time'] = '2026-09-18 16:00:00'
    invalid = reconcile_source_backed_schedule_amendments(
        _parsed(), impossible, _emails(), '2026-09-17')
    assert len(invalid['events']) == 3


@pytest.mark.parametrize('case', [
    'ambiguous_sources', 'ambiguous_targets', 'wrong_mailbox',
    'wrong_school', 'named_child_conflict', 'older_source',
])
def test_amendment_projection_requires_one_current_source_owned_target(case):
    """Every source and target identity guard fails closed."""
    from oneshot_digest import reconcile_source_backed_schedule_amendments

    parsed, stored, emails = _parsed(), _stored(), _emails()
    if case == 'ambiguous_sources':
        second = deepcopy(emails[0])
        second['gmail_id'] = 'new-source-2'
        emails.append(second)
    elif case == 'ambiguous_targets':
        second = deepcopy(stored[0])
        second['event_id'] = 'other-soccer-night'
        stored.append(second)
    elif case == 'wrong_mailbox':
        emails[0]['source_mailbox_user_id'] = 'mailbox-2'
    elif case == 'wrong_school':
        emails[0]['body'] = AMENDMENT.replace('HHS', 'Riverside')
    elif case == 'named_child_conflict':
        parsed['events'][1]['child'] = 'Taylor'
    elif case == 'older_source':
        emails[0]['date'] = '2026-09-13 08:00:00'

    result = reconcile_source_backed_schedule_amendments(
        parsed, stored, emails, '2026-09-17')
    assert len(result['events']) == 3
    assert not result.get('_source_backed_schedule_updates')


def test_model_spoofed_control_marker_cannot_authorize_stored_event_id():
    from oneshot_digest import verified_stored_control_id

    forged = {
        '_stored_control_id': 'soccer-night',
        '_stored_control_proof': 'verified-stored-control',
        '_stored_control_snapshot': ('event', 'soccer-night', 'new-source',
                                     'unknown', '2026-09-18 17:00:00'),
        'source_email_id': 'new-source', 'child': 'Unknown',
        'date': '2026-09-18', 'time': '5:00 PM',
    }
    assert verified_stored_control_id(forged, 'event') is None


def test_pregraded_one_brain_entrypoint_projects_without_writes_then_reuses_id(
        temp_db, monkeypatch):
    """The pregraded path must not skip amendment reconciliation."""
    import oneshot_digest

    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', 'harbor@example.test')
    uid = temp_db.create_user('harbor@example.test', 'mailbox-1', 'Pat')
    temp_db.add_pending_event(
        'soccer-night', 'HHS Girls Soccer: Youth Appreciation Night',
        '2026-09-18 19:00:00', user_id=uid, child_name='Unknown',
        source_email_id='old-source', source_mailbox_user_id='mailbox-1')
    with temp_db._connection() as conn:
        conn.execute("UPDATE pending_events SET created_at='2026-09-14 08:00:00' "
                     "WHERE event_id='soccer-night'")
        conn.commit()

    preview = oneshot_digest.run_oneshot_digest(
        temp_db, uid, parsed=_parsed(), emails=_emails(), persist=False,
        check=False, as_of='2026-09-17')
    preview_games = [row for row in preview['events'] if 'Soccer' in row['title']]
    assert len(preview_games) == 1
    assert preview_games[0]['time'] == '5:00 PM'
    assert temp_db.get_pending_event('soccer-night')['start_time'] == \
        '2026-09-18 19:00:00'

    live = oneshot_digest.run_oneshot_digest(
        temp_db, uid, parsed=_parsed(), emails=_emails(), persist=True,
        check=False, as_of='2026-09-17')
    live_games = [row for row in live['events'] if 'Soccer' in row['title']]
    assert [row['event_id'] for row in live_games] == ['soccer-night']
    stored = temp_db.get_pending_event('soccer-night')
    assert stored['start_time'] == '2026-09-18 17:00:00'
    assert stored['source_email_id'] == 'new-source'


def test_state_store_error_restores_or_drops_projected_amendment(temp_db, monkeypatch):
    import oneshot_digest

    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', 'harbor@example.test')
    uid = temp_db.create_user('harbor@example.test', 'mailbox-1', 'Pat')
    temp_db.add_pending_event(
        'soccer-night', 'HHS Girls Soccer: Youth Appreciation Night',
        '2026-09-18 19:00:00', user_id=uid, child_name='Unknown',
        source_email_id='old-source', source_mailbox_user_id='mailbox-1')
    with temp_db._connection() as conn:
        conn.execute("UPDATE pending_events SET created_at='2026-09-14 08:00:00' "
                     "WHERE event_id='soccer-night'")
        conn.commit()
    projected = oneshot_digest.reconcile_source_backed_schedule_amendments(
        _parsed(), _stored(), _emails(), '2026-09-17')

    def fail_state_write(*_args, **_kwargs):
        raise RuntimeError('temporary state store failure')

    monkeypatch.setattr(temp_db, 'apply_briefing_state_updates', fail_state_write)
    restored = oneshot_digest.apply_writer_state_updates(
        temp_db, uid, projected, _emails(), apply_updates=True)
    games = [row for row in restored['events'] if 'Soccer' in row['title']]
    assert len(games) == 1
    assert games[0]['time'] == '7:00 PM'
    assert games[0]['gmail_id'] == 'old-source'

    # If the canonical target disappears during the same failure window, the
    # projected correction is omitted rather than recreating that target.
    projected = oneshot_digest.reconcile_source_backed_schedule_amendments(
        _parsed(), _stored(), _emails(), '2026-09-17')
    with temp_db._connection() as conn:
        conn.execute("DELETE FROM pending_events WHERE event_id='soccer-night'")
        conn.commit()
    dropped = oneshot_digest.apply_writer_state_updates(
        temp_db, uid, projected, _emails(), apply_updates=True)
    assert not [row for row in dropped['events'] if 'Soccer' in row['title']]


@pytest.mark.parametrize('source_body', [
    CROSS_EVENT_AMENDMENT,
    ('Springfield varsity football game remains at 6 PM / Riverdale varsity '
     'soccer game amended kickoff to 5 PM - instead of 6 PM on September 22.'),
    ('Unlike Springfield varsity football game Riverdale varsity soccer game '
     'amended kickoff to 5 PM - instead of 6 PM on September 22.'),
    ('Springfield varsity football game (Riverdale varsity soccer game) '
     'amended kickoff to 5 PM - instead of 6 PM on September 22.'),
    ('Springfield varsity football game: Riverdale varsity soccer game '
     'amended kickoff to 5 PM - instead of 6 PM on September 22.'),
    ('Pregame dinner for Springfield varsity football game amended start to '
     '5 PM - instead of 6 PM on September 22.'),
    ('Transport for Springfield varsity football game amended start to 5 PM '
     '- instead of 6 PM on September 22.'),
    ('Check-in for Springfield varsity football game amended start to 5 PM '
     '- instead of 6 PM on September 22.'),
])
def test_other_event_amendment_cannot_project_or_write_target_schedule(
        temp_db, source_body):
    """Whole-email token overlap cannot retime a different same-day event."""
    from oneshot_digest import reconcile_source_backed_schedule_amendments
    from source_backed_amendments import SOURCE_BACKED_AMENDMENT_PROOF

    parsed = {
        'events': [
            {'title': 'Springfield varsity football game',
             'date': '2026-09-22 18:00:00', 'time': '', 'child': 'Unknown',
             '_state_item_id': 'football'},
            {'title': 'Springfield varsity football game',
             'date': '2026-09-22', 'time': '5 PM', 'child': 'Unknown'},
        ], 'action_items': [],
    }
    stored = [{
        'event_id': 'football', 'title': 'Springfield varsity football game',
        'start_time': '2026-09-22 18:00:00', 'child_name': 'Unknown',
        'source_email_id': 'old-source', 'source_mailbox_user_id': 'mailbox-1',
        'created_at': '2026-09-18 08:00:00',
    }]
    sources = [{
        'gmail_id': 'new-source', 'source_mailbox_user_id': 'mailbox-1',
        'subject': 'Schedule update', 'sender': 'athletics@example.test',
        'date': '2026-09-21 08:00:00', 'body': source_body,
    }]
    projected = reconcile_source_backed_schedule_amendments(
        parsed, stored, sources, '2026-09-21')
    assert len(projected['events']) == 2
    assert not projected.get('_source_backed_schedule_updates')
    assert not projected['events'][1].get('description')

    uid = temp_db.create_user('springfield@example.test', 'mailbox-1', 'Pat')
    temp_db.add_pending_event(
        'football', 'Springfield varsity football game',
        '2026-09-22 18:00:00', user_id=uid, child_name='Unknown',
        source_email_id='old-source', source_mailbox_user_id='mailbox-1')
    with temp_db._connection() as conn:
        conn.execute("UPDATE pending_events SET created_at='2026-09-18 08:00:00' "
                     "WHERE event_id='football'")
        conn.commit()
    forged_current_process_update = {
        'kind': 'event', 'item_id': 'football', 'confirmed': True,
        'values': {'start_time': '2026-09-22 17:00:00'},
        'field_quotes': {'start_time': source_body},
        'evidence_quote': source_body,
        'source_email_ids': ['new-source'],
        '_source_backed_amendment': {
            'proof': SOURCE_BACKED_AMENDMENT_PROOF,
            'old_value': '2026-09-22 18:00:00',
            'new_value': '2026-09-22 17:00:00',
        },
    }
    result = temp_db.apply_briefing_state_updates(
        uid, [forged_current_process_update], sources, schedule_only=True)
    assert not result['accepted']
    assert result['skipped'][0]['reason'] == 'unproven_self_contained_amendment'
    assert temp_db.get_pending_event('football')['start_time'] == \
        '2026-09-22 18:00:00'


def test_bound_alias_context_survives_multi_row_projection_and_durable_replay(
        temp_db, monkeypatch):
    """The selected target keeps its own bound context, not the last row's."""
    import oneshot_digest

    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', 'alias@example.test')
    projected = oneshot_digest.reconcile_source_backed_schedule_amendments(
        _alias_parsed(), _alias_stored(unrelated=True), _alias_sources(),
        '2026-09-17')
    assert len(projected['events']) == 1
    projected_row = projected['events'][0]
    assert projected_row['_state_item_id'] == 'alias-game'
    assert 'Activities start at 4:30pm.' in projected_row['description']
    assert projected['_state_updates'][0]['_source_backed_amendment'][
        'amendment_identity_origin']['source_email_id'] == 'alias-original'

    uid = temp_db.create_user('alias@example.test', 'mailbox-1', 'Pat')
    temp_db.add_pending_event(
        'alias-game', 'HHS Girls Soccer: Youth Appreciation Night',
        '2026-09-18 19:00:00', user_id=uid, child_name='Unknown',
        source_email_id='alias-original', source_mailbox_user_id='mailbox-1')
    with temp_db._connection() as conn:
        conn.execute("UPDATE pending_events SET created_at='2026-09-14 08:00:00' "
                     "WHERE event_id='alias-game'")
        conn.commit()
    accepted = oneshot_digest.apply_writer_state_updates(
        temp_db, uid, projected, _alias_sources(), apply_updates=True)
    assert accepted['_state_update_result']['accepted'][0]['item_id'] == 'alias-game'
    stored = temp_db.get_pending_event('alias-game')
    assert stored['start_time'] == '2026-09-18 17:00:00'
    assert 'Activities start at 4:30pm.' in stored['description']
    state = {row['item_id']: row for row in temp_db.get_briefing_remember_state(uid)}
    assert state['alias-game']['amendment_identity_origin'][
        'source_email_id'] == 'alias-original'

    replay = oneshot_digest.reconcile_source_backed_schedule_amendments(
        _alias_parsed(), [stored], _alias_sources(), '2026-09-17',
        state_by_event_id=state)
    assert len(replay['events']) == 1
    assert replay['events'][0]['_state_item_id'] == 'alias-game'


@pytest.mark.parametrize('case', [
    'leading_geographic_word_loss',
    'word_order_change',
    'ambiguous_short_prefix',
    'short_prefix_without_full_bridge',
])
def test_bound_alias_opponent_mismatch_cannot_project_or_write(
        temp_db, case):
    """The projector and durable validator must enforce the same opponent."""
    import oneshot_digest
    from source_backed_amendments import SOURCE_BACKED_AMENDMENT_PROOF

    original = deepcopy(ALIAS_ORIGINAL)
    current_body = ALIAS_AMENDMENT
    parsed = _alias_parsed()
    if case == 'leading_geographic_word_loss':
        original['body'] = original['body'].replace(
            'Bayside Tigers', 'South Bayside Tigers')
    elif case == 'word_order_change':
        original['body'] = original['body'].replace(
            'Bayside Tigers', 'North Bayside')
        current_body = current_body.replace(
            'vs Bayside game', 'vs Bayside North game').replace(
            'vs Bayside Tigers at', 'vs North Bayside at')
        parsed['events'][1]['title'] = (
            'HHS Girls Varsity Soccer: Youth Appreciation Night vs Bayside North')
    elif case == 'ambiguous_short_prefix':
        original['body'] = original['body'].replace(
            'Bayside Tigers', 'Ridgefield Tigers')
        current_body = current_body.replace('Bayside', 'Ridgefield')
        current_body += (
            ' HHS Girls Varsity Soccer Team vs Ridgefield Rams at 5pm on 9/18.')
        parsed['events'][1]['title'] = (
            'HHS Girls Varsity Soccer: Youth Appreciation Night vs Ridgefield')
    else:
        original['body'] = original['body'].replace(
            'Bayside Tigers', 'Ridgefield Tigers')
        current_body = current_body.replace(
            'Bayside Tigers', 'Ridgefield').replace('Bayside', 'Ridgefield')
        parsed['events'][1]['title'] = (
            'HHS Girls Varsity Soccer: Youth Appreciation Night vs Ridgefield')

    sources = _alias_sources(original)
    sources[0]['body'] = current_body
    projected = oneshot_digest.reconcile_source_backed_schedule_amendments(
        parsed, _alias_stored(), sources, '2026-09-17')
    assert len(projected['events']) == 2
    assert not projected.get('_source_backed_schedule_updates')

    uid = temp_db.create_user(
        f'alias-{case}@example.test', 'mailbox-1', 'Pat')
    temp_db.add_pending_event(
        'alias-game', 'HHS Girls Soccer: Youth Appreciation Night',
        '2026-09-18 19:00:00', user_id=uid, child_name='Unknown',
        source_email_id='alias-original', source_mailbox_user_id='mailbox-1')
    with temp_db._connection() as conn:
        conn.execute("UPDATE pending_events SET created_at='2026-09-14 08:00:00' "
                     "WHERE event_id='alias-game'")
        conn.commit()
    forged = {
        'kind': 'event', 'item_id': 'alias-game', 'confirmed': True,
        'values': {'start_time': '2026-09-18 17:00:00'},
        'field_quotes': {'start_time': current_body},
        'evidence_quote': current_body,
        'source_email_ids': ['alias-correction'],
        '_source_backed_amendment': {
            'proof': SOURCE_BACKED_AMENDMENT_PROOF,
            'old_value': '2026-09-18 19:00:00',
            'new_value': '2026-09-18 17:00:00',
        },
    }
    result = temp_db.apply_briefing_state_updates(
        uid, [forged], sources, schedule_only=True)
    assert not result['accepted']
    assert temp_db.get_pending_event('alias-game')['start_time'] == \
        '2026-09-18 19:00:00'


@pytest.mark.parametrize('original', [
    None,
    {**ALIAS_ORIGINAL, 'body': ALIAS_ORIGINAL['body'].replace('Harbor', 'Riverside')},
])
def test_alias_context_missing_or_wrong_original_cannot_project_or_write(
        temp_db, original):
    """Neither a process-local marker nor the model may stand in for origin mail."""
    from oneshot_digest import reconcile_source_backed_schedule_amendments
    from source_backed_amendments import SOURCE_BACKED_AMENDMENT_PROOF

    sources = _alias_sources(original)
    projected = reconcile_source_backed_schedule_amendments(
        _alias_parsed(), _alias_stored(), sources, '2026-09-17')
    assert len(projected['events']) == 2
    assert not projected.get('_source_backed_schedule_updates')

    uid = temp_db.create_user('alias-guard@example.test', 'mailbox-1', 'Pat')
    temp_db.add_pending_event(
        'alias-game', 'HHS Girls Soccer: Youth Appreciation Night',
        '2026-09-18 19:00:00', user_id=uid, child_name='Unknown',
        source_email_id='alias-original', source_mailbox_user_id='mailbox-1')
    with temp_db._connection() as conn:
        conn.execute("UPDATE pending_events SET created_at='2026-09-14 08:00:00' "
                     "WHERE event_id='alias-game'")
        conn.commit()
    forged = {
        'kind': 'event', 'item_id': 'alias-game', 'confirmed': True,
        'values': {'start_time': '2026-09-18 17:00:00'},
        'field_quotes': {'start_time': ALIAS_AMENDMENT},
        'evidence_quote': ALIAS_AMENDMENT,
        'source_email_ids': ['alias-correction'],
        '_source_backed_amendment': {
            'proof': SOURCE_BACKED_AMENDMENT_PROOF,
            'old_value': '2026-09-18 19:00:00',
            'new_value': '2026-09-18 17:00:00',
        },
    }
    result = temp_db.apply_briefing_state_updates(
        uid, [forged], sources, schedule_only=True)
    assert not result['accepted']
    assert temp_db.get_pending_event('alias-game')['start_time'] == \
        '2026-09-18 19:00:00'


def test_valid_original_cannot_authorize_a_different_current_school_subject(temp_db):
    """The current amendment must name the school proved by the original."""
    from oneshot_digest import reconcile_source_backed_schedule_amendments
    from source_backed_amendments import SOURCE_BACKED_AMENDMENT_PROOF

    sources = _alias_sources()
    sources[0]['body'] = ALIAS_AMENDMENT.replace(
        'Harbor Girls Varsity Soccer', 'Riverdale Girls Varsity Soccer')
    projected = reconcile_source_backed_schedule_amendments(
        _alias_parsed(), _alias_stored(), sources, '2026-09-17')
    assert len(projected['events']) == 2
    assert not projected.get('_source_backed_schedule_updates')

    uid = temp_db.create_user('alias-current@example.test', 'mailbox-1', 'Pat')
    temp_db.add_pending_event(
        'alias-game', 'HHS Girls Soccer: Youth Appreciation Night',
        '2026-09-18 19:00:00', user_id=uid, child_name='Unknown',
        source_email_id='alias-original', source_mailbox_user_id='mailbox-1')
    with temp_db._connection() as conn:
        conn.execute("UPDATE pending_events SET created_at='2026-09-14 08:00:00' "
                     "WHERE event_id='alias-game'")
        conn.commit()
    forged = {
        'kind': 'event', 'item_id': 'alias-game', 'confirmed': True,
        'values': {'start_time': '2026-09-18 17:00:00'},
        'field_quotes': {'start_time': sources[0]['body']},
        'evidence_quote': sources[0]['body'],
        'source_email_ids': ['alias-correction'],
        '_source_backed_amendment': {
            'proof': SOURCE_BACKED_AMENDMENT_PROOF,
            'old_value': '2026-09-18 19:00:00',
            'new_value': '2026-09-18 17:00:00',
        },
    }
    result = temp_db.apply_briefing_state_updates(
        uid, [forged], sources, schedule_only=True)
    assert not result['accepted']
    assert temp_db.get_pending_event('alias-game')['start_time'] == \
        '2026-09-18 19:00:00'


def test_truncated_current_amendment_cannot_project_or_write_alias_target(temp_db):
    from oneshot_digest import reconcile_source_backed_schedule_amendments
    from source_backed_amendments import SOURCE_BACKED_AMENDMENT_PROOF

    sources = _alias_sources(truncated=True)
    projected = reconcile_source_backed_schedule_amendments(
        _alias_parsed(), _alias_stored(), sources, '2026-09-17')
    assert len(projected['events']) == 2
    assert not projected.get('_source_backed_schedule_updates')

    uid = temp_db.create_user('alias-truncated@example.test', 'mailbox-1', 'Pat')
    temp_db.add_pending_event(
        'alias-game', 'HHS Girls Soccer: Youth Appreciation Night',
        '2026-09-18 19:00:00', user_id=uid, child_name='Unknown',
        source_email_id='alias-original', source_mailbox_user_id='mailbox-1')
    with temp_db._connection() as conn:
        conn.execute("UPDATE pending_events SET created_at='2026-09-14 08:00:00' "
                     "WHERE event_id='alias-game'")
        conn.commit()
    forged = {
        'kind': 'event', 'item_id': 'alias-game', 'confirmed': True,
        'values': {'start_time': '2026-09-18 17:00:00'},
        'field_quotes': {'start_time': ALIAS_AMENDMENT},
        'evidence_quote': ALIAS_AMENDMENT,
        'source_email_ids': ['alias-correction'],
        '_source_backed_amendment': {
            'proof': SOURCE_BACKED_AMENDMENT_PROOF,
            'old_value': '2026-09-18 19:00:00',
            'new_value': '2026-09-18 17:00:00',
        },
    }
    result = temp_db.apply_briefing_state_updates(
        uid, [forged], sources, schedule_only=True)
    assert not result['accepted']
