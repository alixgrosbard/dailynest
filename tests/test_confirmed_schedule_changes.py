import os


def _source(gmail_id, stamp, body, evidence=None):
    row = {'gmail_id': gmail_id, 'date': stamp, 'body': body}
    if evidence is not None:
        row['_schedule_field_evidence'] = evidence
    return row


def test_schedule_gate_is_independent_and_star_is_explicit(monkeypatch):
    from briefing_upgrades import changes_enabled_for_email, enabled_for_email
    monkeypatch.delenv('BRIEFING_CHANGES_ENABLED', raising=False)
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', '*')
    assert not changes_enabled_for_email('family@example.com')
    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    assert changes_enabled_for_email('family@example.com')
    assert not enabled_for_email('family@example.com')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', 'Chosen@Example.com')
    assert changes_enabled_for_email('chosen@example.com')
    assert not changes_enabled_for_email('other@example.com')


def test_quote_validation_rejects_partial_clock_year_and_unknown_midnight():
    from briefing_state import _quote_supports_schedule_value as supports
    assert not supports('start_time', '2026-09-24 13:45:00',
                        'Club meets September 24 at 11:45 PM.')
    assert not supports('start_time', '2026-09-24 20:30:00',
                        'Club meets September 24, 2025 at 8:30 PM.')
    assert not supports('start_time', '2026-09-24 00:00:00',
                        'Club meets September 24 at 6 PM.')
    assert not supports('start_time', '2026-09-02 16:45:00',
                        'Club meets September 24 at 4 PM.')
    assert not supports('start_time', '2026-09-24 16:45:00',
                        'Club meets September 24 at 4 PM.')
    assert not supports('start_time', '2026-09-24 15:30:00',
                        'Coach was planning September 24 at 3:30 PM?')
    assert supports('end_time', '2026-09-24 20:30:00',
                    'Thu, Sep 24, 6-8:30 pm: Upper Learning Night')
    range_quote = 'Upper Learning is September 24 from 6 PM to 8 PM'
    assert supports('start_time', '2026-09-24 18:00:00', range_quote)
    assert supports('end_time', '2026-09-24 20:00:00', range_quote)
    assert not supports('end_time', '2026-09-24 18:00:00', range_quote)
    assert not supports('start_time', '2026-09-24 20:00:00', range_quote)
    assert not supports('end_time', '2026-09-24 18:00:00',
                        'Practice September 24 starts at 6 PM')
    assert not supports('start_time', '2026-09-24 20:00:00',
                        'Practice September 24 ends at 8 PM')
    assert not supports(
        'end_time', '2026-09-24 20:00:00',
        'Practice September 23 from 6 PM to 8 PM. '
        'Practice September 24 from 7 PM to 9 PM.')
    assert not supports(
        'end_time', '2026-09-24 20:00:00',
        'In 2025, Practice September 24 from 6 PM to 8 PM. '
        'In 2026, Practice September 24 from 7 PM to 9 PM.')


def test_confirmed_end_change_requires_old_and_new_source_proof(temp_db):
    uid = temp_db.create_user('schedule@example.com', 'google-schedule', 'Pat')
    old_quote = ('Thursday, September 24 6-8 p.m. River Campus Upper '
                 'Learning Back to School Night')
    temp_db.add_pending_event('night', 'Upper Learning Night',
                              '2026-09-24 18:00:00',
                              end_time='2026-09-24 20:00:00', user_id=uid,
                              source_email_id='old-mail')
    assert temp_db.register_briefing_item_source(
        uid, 'event', 'night', _source(
            'old-mail', '2026-09-04 12:00:00', old_quote,
            {'start_time': old_quote, 'end_time': old_quote}))
    new_quote = ('Thu, Sep 24, 6-8:30 pm: Upper Learning (3rd - 5th grade) '
                 'Back to School\r\n Night (River Campus)')
    result = temp_db.apply_briefing_state_updates(uid, [{
        'kind': 'event', 'item_id': 'night', 'confirmed': True,
        'values': {'end_time': '2026-09-24 20:30:00'},
        'field_quotes': {'end_time': new_quote.replace('\r\n', ' ')},
        'source_email_ids': ['new-mail'], 'evidence_quote':
            new_quote.replace('\r\n', ' '),
    }], [_source('new-mail', '2026-09-08 12:00:00', new_quote)],
        schedule_only=True)
    assert result['accepted'][0]['item_id'] == 'night'
    assert temp_db.get_pending_event('night')['end_time'] == \
        '2026-09-24 20:30:00'
    with temp_db._connection() as conn:
        stored = conn.execute(
            'SELECT old_value,new_value FROM briefing_schedule_changes').fetchone()
    assert stored[0] == '2026-09-24 20:00:00'
    assert stored[1] == '2026-09-24 20:30:00'


def test_date_only_old_baseline_cannot_claim_new_clock(temp_db):
    uid = temp_db.create_user('date@example.com', 'google-date', 'Pat')
    quote = 'River event is September 24 for all families'
    temp_db.add_pending_event('river', 'River event', '2026-09-24',
                              user_id=uid, source_email_id='old')
    temp_db.register_briefing_item_source(
        uid, 'event', 'river', _source('old', '2026-09-04 12:00:00', quote,
                                      {'start_time': quote}))
    newer = 'River event is September 24 at 6 PM for all families'
    result = temp_db.apply_briefing_state_updates(uid, [{
        'kind': 'event', 'item_id': 'river', 'confirmed': True,
        'values': {'start_time': '2026-09-24 18:00:00'},
        'field_quotes': {'start_time': newer},
        'source_email_ids': ['new'], 'evidence_quote': newer,
    }], [_source('new', '2026-09-08 12:00:00', newer)], schedule_only=True)
    assert not result['accepted']
    assert temp_db.get_pending_event('river')['start_time'] == '2026-09-24'


def test_confirmed_endpoint_cannot_make_end_precede_start(temp_db):
    uid = temp_db.create_user('range@example.com', 'google-range', 'Pat')
    old = 'Practice is September 24 from 6 PM to 8 PM'
    temp_db.add_pending_event('practice', 'Practice', '2026-09-24 18:00:00',
                              end_time='2026-09-24 20:00:00', user_id=uid,
                              source_email_id='old')
    temp_db.register_briefing_item_source(
        uid, 'event', 'practice', _source(
            'old', '2026-09-04 12:00:00', old,
            {'start_time': old, 'end_time': old}))
    impossible = 'Practice is September 24 from 6 PM to 5 PM'
    result = temp_db.apply_briefing_state_updates(uid, [{
        'kind': 'event', 'item_id': 'practice', 'confirmed': True,
        'values': {'end_time': '2026-09-24 17:00:00'},
        'field_quotes': {'end_time': impossible},
        'source_email_ids': ['new'], 'evidence_quote': impossible,
    }], [_source('new', '2026-09-08 12:00:00', impossible)],
        schedule_only=True)
    assert not result['accepted']
    assert result['skipped'][0]['reason'] == 'invalid_schedule_range'
    assert temp_db.get_pending_event('practice')['end_time'] == \
        '2026-09-24 20:00:00'


def test_date_only_move_cannot_retain_end_on_earlier_day(temp_db):
    uid = temp_db.create_user('dayrange@example.com', 'google-dayrange', 'Pat')
    old_start = 'Practice is September 24 for all students'
    old_end = 'Practice September 24 ends at 8 PM'
    temp_db.add_pending_event('practice', 'Practice', '2026-09-24',
                              end_time='2026-09-24 20:00:00', user_id=uid,
                              source_email_id='old')
    temp_db.register_briefing_item_source(
        uid, 'event', 'practice', _source(
            'old', '2026-09-04 12:00:00', old_start + '. ' + old_end,
            {'start_time': old_start, 'end_time': old_end}))
    moved = 'Practice is September 26 for all students'
    result = temp_db.apply_briefing_state_updates(uid, [{
        'kind': 'event', 'item_id': 'practice', 'confirmed': True,
        'values': {'start_time': '2026-09-26'},
        'field_quotes': {'start_time': moved},
        'source_email_ids': ['new'], 'evidence_quote': moved,
    }], [_source('new', '2026-09-08 12:00:00', moved)],
        schedule_only=True)
    assert not result['accepted']
    assert result['skipped'][0]['reason'] == 'invalid_schedule_range'


def test_wrong_source_cannot_seed_old_schedule_proof(temp_db):
    uid = temp_db.create_user('proof@example.com', 'google-proof', 'Pat')
    quote = 'River event is September 24 at 6 PM'
    temp_db.add_pending_event('river', 'River event', '2026-09-24 18:00:00',
                              user_id=uid, source_email_id='original')
    assert not temp_db.register_briefing_item_source(
        uid, 'event', 'river', _source('unrelated', '2026-09-04 12:00:00',
                                      quote, {'start_time': quote}))


def test_real_one_brain_renderer_shows_accepted_end_change(temp_db, monkeypatch):
    from datetime import datetime
    from briefing_changes import build_snapshot, extract_snapshot
    from digest_sender import DigestSender
    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', 'render@example.com')
    uid = temp_db.create_user('render@example.com', 'google-render', 'Pat')
    old = 'Upper Learning is September 24 from 6 PM to 8 PM'
    temp_db.add_pending_event('night', 'Upper Learning Night',
                              '2026-09-24 18:00:00',
                              end_time='2026-09-24 20:00:00', user_id=uid,
                              source_email_id='old')
    temp_db.register_briefing_item_source(
        uid, 'event', 'night', _source('old', '2026-09-04 12:00:00', old,
                                      {'start_time': old, 'end_time': old}))
    new = 'Upper Learning is September 24 from 6 PM to 8:30 PM'
    accepted = temp_db.apply_briefing_state_updates(uid, [{
        'kind': 'event', 'item_id': 'night', 'confirmed': True,
        'values': {'end_time': '2026-09-24 20:30:00'},
        'field_quotes': {'end_time': new}, 'source_email_ids': ['new'],
        'evidence_quote': new,
    }], [_source('new', '2026-09-08 12:00:00', new)], schedule_only=True)
    assert accepted['accepted']
    old_item = {'event_id': 'night', 'title': 'Upper Learning Night',
                'date': '2026-09-24 18:00:00',
                'end_date': '2026-09-24 20:00:00', 'gmail_id': 'old'}
    sender = DigestSender(None, 'https://dailynest.io', temp_db, user_id=uid)
    monkeypatch.setattr('digest_sender.signed_email_url',
                        lambda base, _uid, gmail: f'{base}/email/{gmail}')
    sender._v2_local_now_cache = datetime.fromisoformat(
        '2026-09-09T07:00:00-04:00')
    sender._briefing_changes_baseline = build_snapshot(
        [('event', old_item)], '2026-09-08T07:00:00-04:00')
    parsed = {'_one_brain_two_layer': True, 'action_items': [], 'events': [{
        'event_id': 'night', 'title': 'Upper Learning Night',
        'date': '2026-09-24 18:00:00',
        'end_date': '2026-09-24 20:30:00', 'gmail_id': 'new'}]}
    html = sender._generate_html_v2_one_brain(parsed, 1)
    html, _ = sender._briefing_changes_finalize(html)
    assert 'What changed since yesterday' in html
    assert 'End time is now 8:30 PM. It was 8:00 PM.' in html
    assert '6:00 PM to 8:30 PM' in html
    assert 'dn-briefing-change:' in html
    assert 'https://dailynest.io/email/new' in html
    assert 'https://dailynest.io/email/old' not in html.split(
        'data-dn-briefing-changes="1"', 1)[1].split(
            '<!--dn-briefing-changes-end-->', 1)[0]
    assert extract_snapshot(html)['items'][0]['values']['end time'] == '8:30 PM'
    history_id = temp_db.log_digest(1, 1, html, user_id=uid,
                                    resend_message_id='re-delivered')
    with temp_db._connection() as conn:
        conn.execute('''INSERT INTO email_events
            (resend_event_id,resend_message_id,event_type,digest_history_id,user_id)
            VALUES (?,?,?,?,?)''', ('evt-delivered', 're-delivered',
                                    'email.delivered', str(history_id), uid))
        conn.commit()
    html2 = sender._generate_html_v2_one_brain(parsed, 1)
    html2, _ = sender._briefing_changes_finalize(html2)
    assert 'What changed since yesterday' not in html2
    assert 'dn-briefing-change:' not in html2
    assert 'Upper Learning Night' in html2


def test_notice_reservation_is_atomic_and_same_owner_retry_keeps_bytes(temp_db):
    from briefing_changes import reserve_change_notices
    html = ('<div data-dn-briefing-changes="1">Heading'
            '<!--dn-briefing-change:c1--><div>Changed</div></div>'
            '<!--dn-briefing-changes-end--><p>Normal event</p>'
            '<div data-dn-approved-schedule-note="1">Manual note</div>')
    text = 'What changed since yesterday\n  Event: Time changed.\n\nNormal event\n'
    first = reserve_change_notices(temp_db, 'u1', 'hold:1', html, text)
    retry = reserve_change_notices(temp_db, 'u1', 'hold:1', html, text)
    race = reserve_change_notices(temp_db, 'u1', 'direct:2', html, text)
    assert first[:2] == retry[:2] == (html, text)
    assert 'dn-briefing-changes' not in race[0]
    assert 'What changed' not in race[1]
    assert 'Normal event' in race[0] and 'Manual note' in race[0]


def test_notice_reservation_keeps_fresh_row_when_one_row_is_owned(temp_db):
    from briefing_changes import render_changes_html, render_changes_text
    from briefing_changes import reserve_change_notices
    current = {'rendered_at': '2026-09-09T07:00:00-04:00', 'items': [
        {'identity': 'event:e1', 'values': {}},
        {'identity': 'event:e2', 'values': {}},
    ]}
    changes = [
        {'change_id': 'c1', 'identity': 'event:e1', 'title': 'First',
         'changes': [{'field': 'time', 'current': '7 PM', 'old': '6 PM'}]},
        {'change_id': 'c2', 'identity': 'event:e2', 'title': 'Second',
         'changes': [{'field': 'time', 'current': '9 PM', 'old': '8 PM'}]},
    ]
    html = render_changes_html(changes, current, 'https://dailynest.io')
    text = render_changes_text(changes, current)
    single = render_changes_html(changes[:1], current, 'https://dailynest.io')
    reserve_change_notices(temp_db, 'u1', 'hold:1', single,
                           render_changes_text(changes[:1], current))
    filtered_html, filtered_text, claimed = reserve_change_notices(
        temp_db, 'u1', 'hold:2', html, text)
    assert claimed == ['c2']
    assert 'dn-briefing-change:c1' not in filtered_html
    assert 'dn-briefing-change:c2' in filtered_html
    assert 'First' not in filtered_text and 'Second' in filtered_text


def test_later_stale_writer_row_uses_accepted_canonical_occurrence(
        temp_db, monkeypatch):
    import oneshot_digest
    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', 'later@example.com')
    uid = temp_db.create_user('later@example.com', 'google-later', 'Pat')
    old = 'Practice is September 24 at 6 PM'
    temp_db.add_pending_event('practice', 'Practice',
                              '2026-09-24 18:00:00', user_id=uid,
                              source_email_id='old')
    temp_db.register_briefing_item_source(
        uid, 'event', 'practice', _source(
            'old', '2026-09-04 12:00:00', old, {'start_time': old}))
    new = 'Practice is September 24 at 7 PM'
    temp_db.apply_briefing_state_updates(uid, [{
        'kind': 'event', 'item_id': 'practice', 'confirmed': True,
        'values': {'start_time': '2026-09-24 19:00:00'},
        'field_quotes': {'start_time': new}, 'source_email_ids': ['new'],
        'evidence_quote': new,
    }], [_source('new', '2026-09-08 12:00:00', new)], schedule_only=True)
    parsed = {'events': [{'_state_item_id': 'practice', 'title': 'Practice',
                          'date': '2026-09-24 18:00:00', 'time': '6 PM',
                          'gmail_id': 'old'}], 'action_items': []}
    parsed = oneshot_digest.apply_writer_state_updates(
        temp_db, uid, parsed, [], apply_updates=False)
    assert parsed['events'][0]['date'] == '2026-09-24 19:00:00'
    parsed = oneshot_digest.persist_one_brain_letter(
        temp_db, uid, parsed, 'https://dailynest.io')
    assert parsed['events'][0]['event_id'] == 'practice'
    assert temp_db.get_pending_event('practice')['start_time'] == \
        '2026-09-24 19:00:00'


def test_model_normalizer_preserves_end_and_old_field_evidence():
    from oneshot_digest import _normalize_parsed
    quote = 'Practice is September 24 from 6 PM to 8 PM'
    parsed = _normalize_parsed({'events': [{
        'title': 'Practice', 'date': '2026-09-24', 'time': '6 PM',
        'end_time': '2026-09-24 20:00:00',
        'schedule_field_evidence': {'start_time': quote, 'end_time': quote},
    }]}, [], one_brain=True)
    event = parsed['events'][0]
    assert event['date'] == '2026-09-24 18:00'
    assert event['end_time'] == '2026-09-24 20:00:00'
    assert event['schedule_field_evidence']['end_time'] == quote


def test_verified_same_source_end_correction_persists_without_change_record(
        temp_db, monkeypatch):
    import oneshot_digest
    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', 'parse@example.com')
    uid = temp_db.create_user('parse@example.com', 'google-parse', 'Pat')
    temp_db.add_pending_event('practice', 'Practice', '2026-09-24 18:00:00',
                              end_time='2026-09-24 20:00:00', user_id=uid,
                              source_email_id='old')
    quote = 'Practice is September 24 from 6 PM to 8:30 PM'
    parsed = {'events': [{'_state_item_id': 'practice', 'title': 'Practice',
                          'date': '2026-09-24 18:00:00', 'time': '6 PM',
                          'end_time': '2026-09-24 20:30:00',
                          'gmail_id': 'old', 'source_quote': quote,
                          'schedule_field_evidence': {'end_time': quote},
                          'child': ''}], 'action_items': []}
    parsed = oneshot_digest.persist_one_brain_letter(
        temp_db, uid, parsed, 'https://dailynest.io')
    assert parsed['events'][0]['end_time'] == '2026-09-24 20:30:00'
    assert temp_db.get_pending_event('practice')['end_time'] == \
        '2026-09-24 20:30:00'
    with temp_db._connection() as conn:
        assert conn.execute(
            'SELECT COUNT(*) FROM briefing_schedule_changes').fetchone()[0] == 0


def test_both_gates_render_single_brace_schedule_schema(monkeypatch):
    from oneshot_digest import build_oneshot_prompt
    for name in ('BRIEFING_UPGRADES_ENABLED', 'BRIEFING_CHANGES_ENABLED'):
        monkeypatch.setenv(name, '1')
    for name in ('BRIEFING_UPGRADES_ALLOWLIST', 'BRIEFING_CHANGES_ALLOWLIST'):
        monkeypatch.setenv(name, 'both@example.com')
    prompt = build_oneshot_prompt(
        {'email': 'both@example.com', 'display_name': 'Pat'}, [], [],
        '2026-09-09', one_brain_override=True)
    assert '"values": {"start_time":' in prompt
    assert '"values": {{"start_time":' not in prompt
    assert '"end_time": "full ISO date/time or null"' in prompt
