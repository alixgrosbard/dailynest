"""Real-store regressions for safe, persistent Digest buttons."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest

from database import Database
from oneshot_digest import (_SOURCE_QUOTE_PROOF, persist_one_brain_letter)


@pytest.fixture
def account(temp_db, monkeypatch):
    monkeypatch.setattr('briefing_upgrades.enabled_for_user', lambda *_: False)
    uid = temp_db.create_user('controls@example.com', 'controls-google')
    return temp_db, uid


def persist(db, uid, kind='event', **overrides):
    row = {'child': 'Jack', 'gmail_id': '1a23456789abcdef',
           'source_subject': 'Source newsletter'}
    if kind == 'event':
        row.update(title='Soccer practice', date='2026-09-17', time='4:00 PM')
        key = 'events'
    else:
        row.update(task='Return medical permission form', deadline='2026-09-17')
        key = 'action_items'
    row.update(overrides)
    out = persist_one_brain_letter(db, uid, {key: [row]}, 'https://dailynest.io')
    return out[key][0]


def test_fuzzy_event_survivor_is_never_mutated_or_bound(account):
    db, uid = account
    db.add_pending_event('old', 'Soccer practice team', '2026-09-17 16:00',
                         user_id=uid, child_name='Jack', source_email_id='old-mail')
    before = db.get_pending_event('old')
    row = persist(db, uid)
    assert row['event_id'] != 'old'
    assert db.get_pending_event('old') == before
    stored = db.get_pending_event(row['event_id'])
    assert stored['title'] == 'Soccer practice'
    assert stored['source_email_id'] == row['gmail_id']
    assert persist(db, uid)['event_id'] == row['event_id']


def test_fuzzy_action_survivor_is_never_mutated_or_bound(account):
    db, uid = account
    db.add_action_item('old', 'Return medical permission form for camp', uid,
                       deadline='2026-09-17', child_name='Jack')
    before = db.get_action_item('old')
    row = persist(db, uid, 'action')
    assert row['_action_id'] != 'old'
    assert db.get_action_item('old') == before
    assert persist(db, uid, 'action')['_action_id'] == row['_action_id']


@pytest.mark.parametrize('kind', ['event', 'action'])
def test_exact_existing_control_carries_stored_source_into_rendered_row(account, kind):
    db, uid = account
    source_id = '1a23456789abcdef'
    source_subject = 'Synthetic source notice'
    if kind == 'event':
        existing = db.add_pending_event(
            'stored-source-event', 'Pickup meeting', '2026-09-17 16:00',
            user_id=uid, child_name='Jack', source_email_id=source_id,
            source_subject=source_subject)
        row = {'title': 'Pickup meeting', 'date': '2026-09-17',
               'time': '4:00 PM', 'child': 'Jack', 'gmail_id': '',
               'source_email_id': '', 'source_subject': ''}
        key, id_key = 'events', 'event_id'
    else:
        existing = db.add_action_item(
            'stored-source-action', 'Complete the pickup form', uid,
            deadline='2026-09-17', child_name='Jack',
            source_email_id=source_id, source_subject=source_subject)
        row = {'task': 'Complete the pickup form', 'deadline': '2026-09-17',
               'child': 'Jack', 'gmail_id': '', 'source_email_id': '',
               'source_subject': ''}
        key, id_key = 'action_items', '_action_id'

    out = persist_one_brain_letter(db, uid, {key: [row]}, 'https://dailynest.io')
    rendered = out[key][0]
    assert rendered[id_key] == existing
    assert rendered['gmail_id'] == source_id
    assert rendered['source_email_id'] == source_id
    assert rendered['source_subject'] == source_subject


def test_exact_existing_blank_source_is_authoritative_over_stale_writer_source(account):
    db, uid = account
    existing = db.add_pending_event(
        'blank-source-event', 'Pickup meeting', '2026-09-17 16:00',
        user_id=uid, child_name='Jack')
    out = persist_one_brain_letter(db, uid, {'events': [{
        'title': 'Pickup meeting', 'date': '2026-09-17', 'time': '4:00 PM',
        'child': 'Jack', 'gmail_id': '1a23456789abcdef',
        'source_email_id': '1a23456789abcdef', 'source_subject': 'Stale',
        'source_sender': 'Stale <stale@example.org>',
        'source_mailbox_user_id': 'stale-mailbox',
    }]}, 'https://dailynest.io')
    rendered = out['events'][0]
    assert rendered['event_id'] == existing
    assert rendered['gmail_id'] == ''
    assert rendered['source_email_id'] == ''
    assert rendered['source_subject'] == ''
    assert rendered['source_sender'] == ''
    assert rendered['source_mailbox_user_id'] == ''


def test_exact_control_does_not_erase_proven_source_fields_when_store_is_blank(
        account, monkeypatch):
    """A proven writer row remains intact when a legacy store omits fields.

    Exact control persistence is authoritative for durable parent state, but
    older action rows and legacy event rows may not carry every source field.
    A blank field from that store must not erase a source identity already
    proven by the current message binding.
    """
    db, uid = account
    source = {
        'gmail_id': '1a23456789abcdef',
        'subject': 'Synthetic source notice',
        'sender': 'School <school@example.org>',
        'mailbox': 'mailbox-controls',
    }
    existing = db.add_pending_event(
        'proven-source-event', 'Pickup meeting', '2026-09-17 16:00',
        user_id=uid, child_name='Jack', source_email_id=source['gmail_id'])
    original_store = db.persist_digest_control_row

    def legacy_store(user_id, kind, row, proposed_id):
        stored = original_store(user_id, kind, row, proposed_id)
        stored = dict(stored)
        stored.update(source_subject='', source_sender='',
                      source_mailbox_user_id='')
        return stored

    monkeypatch.setattr(db, 'persist_digest_control_row', legacy_store)
    row = {
        'title': 'Pickup meeting', 'date': '2026-09-17', 'time': '4:00 PM',
        'child': 'Jack', 'gmail_id': source['gmail_id'],
        'source_email_id': source['gmail_id'],
        'source_subject': source['subject'],
        'source_sender': source['sender'],
        'source_mailbox_user_id': source['mailbox'],
        '_source_binding_ref': 'osrc_synthetic',
        '_source_quote_proof': _SOURCE_QUOTE_PROOF,
        '_source_quote_proof_source': (
            source['gmail_id'], source['subject'], source['sender'],
            source['mailbox']),
    }

    rendered = persist_one_brain_letter(
        db, uid, {'events': [row]}, 'https://dailynest.io')['events'][0]

    assert rendered['event_id'] == existing
    assert {field: rendered[field] for field in (
        'source_subject', 'source_sender', 'source_mailbox_user_id')} == {
            'source_subject': source['subject'],
            'source_sender': source['sender'],
            'source_mailbox_user_id': source['mailbox'],
        }


def test_exact_control_does_not_erase_proven_source_id_when_store_is_blank(
        account, monkeypatch):
    db, uid = account
    source = {
        'gmail_id': '1a23456789abcdef',
        'subject': 'Synthetic source notice',
        'sender': 'School <school@example.org>',
        'mailbox': 'mailbox-controls',
    }
    existing = db.add_pending_event(
        'proven-source-id-event', 'Pickup meeting', '2026-09-17 16:00',
        user_id=uid, child_name='Jack', source_email_id=source['gmail_id'])
    original_store = db.persist_digest_control_row

    def legacy_store(user_id, kind, row, proposed_id):
        stored = dict(original_store(user_id, kind, row, proposed_id))
        stored['source_email_id'] = ''
        return stored

    monkeypatch.setattr(db, 'persist_digest_control_row', legacy_store)
    rendered = persist_one_brain_letter(db, uid, {'events': [{
        'title': 'Pickup meeting', 'date': '2026-09-17', 'time': '4:00 PM',
        'child': 'Jack', 'gmail_id': source['gmail_id'],
        'source_email_id': source['gmail_id'],
        'source_subject': source['subject'],
        'source_sender': source['sender'],
        'source_mailbox_user_id': source['mailbox'],
        '_source_binding_ref': 'osrc_synthetic',
        '_source_quote_proof': _SOURCE_QUOTE_PROOF,
        '_source_quote_proof_source': (
            source['gmail_id'], source['subject'], source['sender'],
            source['mailbox']),
    }]}, 'https://dailynest.io')['events'][0]

    assert rendered['event_id'] == existing
    assert rendered['gmail_id'] == source['gmail_id']
    assert rendered['source_email_id'] == source['gmail_id']


def test_exact_control_carries_nonblank_authoritative_stored_source_fields(
        account, monkeypatch):
    db, uid = account
    existing = db.add_pending_event(
        'stored-authority-event', 'Pickup meeting', '2026-09-17 16:00',
        user_id=uid, child_name='Jack', source_email_id='stored-source')
    original_store = db.persist_digest_control_row
    authoritative = {
        'source_subject': 'Authoritative stored notice',
        'source_sender': 'Stored School <stored@example.org>',
        'source_mailbox_user_id': 'stored-mailbox',
    }

    def authoritative_store(user_id, kind, row, proposed_id):
        stored = dict(original_store(user_id, kind, row, proposed_id))
        stored.update(authoritative)
        return stored

    monkeypatch.setattr(db, 'persist_digest_control_row', authoritative_store)
    rendered = persist_one_brain_letter(db, uid, {'events': [{
        'title': 'Pickup meeting', 'date': '2026-09-17', 'time': '4:00 PM',
        'child': 'Jack', 'gmail_id': 'stored-source',
        'source_email_id': 'stored-source',
        'source_subject': 'Writer notice',
        'source_sender': 'Writer School <writer@example.org>',
        'source_mailbox_user_id': 'writer-mailbox',
    }]}, 'https://dailynest.io')['events'][0]

    assert rendered['event_id'] == existing
    assert {field: rendered[field] for field in authoritative} == authoritative


def test_recovered_source_persists_and_mints_item_email_url(account):
    from digest_sender import DigestSender
    db, uid = account
    existing = db.add_pending_event(
        'blank-source-event', 'School pictures', '2026-09-18',
        user_id=uid, child_name='Jack')
    row = {
        'title': 'School pictures', 'date': '2026-09-18', 'time': '',
        'child': 'Jack', 'gmail_id': '1a23456789abcdef',
        'source_email_id': '1a23456789abcdef',
        'source_subject': 'Synthetic school notice',
        'source_sender': 'School <school@example.org>',
        'source_mailbox_user_id': '',
        '_source_binding_ref': 'osrc_synthetic',
        '_source_quote_proof': _SOURCE_QUOTE_PROOF,
        '_source_quote_proof_source': (
            '1a23456789abcdef', 'Synthetic school notice',
            'School <school@example.org>', ''),
    }
    out = persist_one_brain_letter(db, uid, {'events': [row]},
                                   'https://dailynest.io')
    rendered = out['events'][0]
    assert rendered['event_id'] == existing
    assert rendered['source_email_id'] == '1a23456789abcdef'
    assert db.get_pending_event(existing)['source_email_id'] == '1a23456789abcdef'
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    assert '/email/1a23456789abcdef' in sender._v2_source_url(
        rendered['gmail_id'], item=rendered)


@pytest.mark.parametrize('kind', ['event', 'action'])
def test_hide_survives_next_persistence_and_render(account, kind):
    from digest_sender import DigestSender
    db, uid = account
    row = persist(db, uid, kind)
    row_id = row.get('event_id') or row['_action_id']
    dismiss = db.dismiss_event if kind == 'event' else db.dismiss_action_item
    assert dismiss(uid, row_id)
    repeated = persist(db, uid, kind)
    assert repeated['dismissed_at']
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id=None)
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = 'controls@example.com'
    sender._v2_local_now_cache = datetime(2026, 9, 16, 7)
    data = {'_one_brain_two_layer': True,
            ('events' if kind == 'event' else 'action_items'): [repeated]}
    html = sender._generate_html_v2(data, 1)
    assert repeated.get('title', repeated.get('task')) not in html


def test_same_source_siblings_times_and_recurring_dates_are_distinct(account):
    db, uid = account
    rows = [persist(db, uid), persist(db, uid, child='Lucie'),
            persist(db, uid, time='5:00 PM'),
            persist(db, uid, date='2026-09-24')]
    assert len({r['event_id'] for r in rows}) == 4
    assert [db.get_pending_event(r['event_id'])['start_time'] for r in rows] == [
        '2026-09-17 16:00', '2026-09-17 16:00', '2026-09-17 17:00', '2026-09-24 16:00']
    Database._initialized_dbs.discard(str(db.db_path.resolve()))
    again = Database(db.db_path)
    assert all(again.get_pending_event(r['event_id']) for r in rows)


@pytest.mark.parametrize('kind', ['event', 'action'])
def test_controls_never_cross_users(account, kind):
    db, uid = account
    other = db.create_user('other-controls@example.com', 'other-controls')
    first, second = persist(db, uid, kind), persist(db, other, kind)
    id_key = 'event_id' if kind == 'event' else '_action_id'
    assert first[id_key] != second[id_key]
    dismiss = db.dismiss_event if kind == 'event' else db.dismiss_action_item
    assert not dismiss(other, first[id_key])
    assert dismiss(uid, first[id_key])
    assert not persist(db, other, kind).get('dismissed_at')


def test_registered_alias_and_same_child_prefix_reuse_exact_row(account):
    db, uid = account
    db.add_child(uid, 'Jack', nicknames=['Jackson'])
    db.add_pending_event('existing', 'Soccer practice', '2026-09-17 16:00',
                         user_id=uid, child_name='Jack')
    row = persist(db, uid, title='Jack: Soccer practice', child='Jackson')
    assert row['event_id'] == 'existing'
    assert row['child'] == 'Jackson'
    assert row['title'] == 'Jack: Soccer practice'


def test_parent_correction_controls_existing_occurrence(account):
    db, uid = account
    first = persist(db, uid)
    db.save_parent_item_correction(uid, 'event', first['event_id'],
                                   new_child='Lucie', new_date='2026-09-18 16:00')
    again = persist(db, uid)
    assert again['event_id'] == first['event_id']
    assert again['child'] == 'Lucie'
    assert again['date'] == '2026-09-18 16:00'


def test_legacy_date_only_parent_correction_survives_new_writer_clock(account):
    db, uid = account
    db.add_pending_event('legacy', 'Soccer practice', '2026-09-17', user_id=uid,
                         child_name='Jack', source_email_id='1a23456789abcdef')
    db.save_parent_item_correction(uid, 'event', 'legacy', new_child='Lucie',
                                   new_date='2026-09-18')
    row = persist(db, uid)
    assert row['event_id'] == 'legacy'
    assert row['child'] == 'Lucie'
    assert row['date'] == '2026-09-18'


def test_legacy_date_only_correction_does_not_target_two_different_times(account):
    db, uid = account
    db.add_pending_event('legacy', 'Soccer practice', '2026-09-17', user_id=uid,
                         child_name='Jack', source_email_id='1a23456789abcdef')
    db.save_parent_item_correction(uid, 'event', 'legacy', new_child='Lucie')
    parsed = {'events': [{'title': 'Soccer practice', 'date': '2026-09-17',
                          'child': 'Jack', 'gmail_id': '1a23456789abcdef', 'time': time}
                         for time in ('4:00 PM', '5:00 PM')]}
    rows = persist_one_brain_letter(db, uid, parsed, '')['events']
    assert all(r['child'] == 'Jack' for r in rows)
    assert all(r['event_id'] != 'legacy' for r in rows)


def test_legacy_correction_abstains_when_two_stored_decisions_match(account):
    db, uid = account
    original = {'title': 'Soccer practice', 'date': '2026-09-17',
                'child': 'Jack', 'gmail_id': '1a23456789abcdef'}
    for item_id, corrected_day in [('first', '2026-09-18'), ('second', '2026-09-19')]:
        db.persist_digest_control_row(uid, 'event', original, item_id)
        db.save_parent_item_correction(uid, 'event', item_id,
                                       new_child='Lucie', new_date=corrected_day)
    row = persist(db, uid)
    assert row['event_id'] not in ('first', 'second')
    assert row['child'] == 'Jack'
    assert row['date'] == '2026-09-17'


def test_legacy_hide_survives_clock_upgrade_only_for_same_source(account):
    db, uid = account
    db.add_pending_event('legacy', 'Soccer practice', '2026-09-17', user_id=uid,
                         child_name='Jack', source_email_id='1a23456789abcdef')
    assert db.dismiss_event(uid, 'legacy')
    row = persist(db, uid)
    assert row['event_id'] == 'legacy'
    assert row['dismissed_at']
    assert db.get_pending_event('legacy')['start_time'] == '2026-09-17 16:00'
    # A different timed occurrence cannot inherit the now-known occurrence.
    other = persist(db, uid, time='5:00 PM')
    assert other['event_id'] != 'legacy'
    assert not other['dismissed_at']


def test_legacy_done_action_survives_clock_upgrade(account):
    db, uid = account
    db.add_action_item('legacy', 'Return medical permission form', uid,
                       deadline='2026-09-17', child_name='Jack',
                       source_email_id='1a23456789abcdef')
    db.mark_action_done('legacy')
    row = persist(db, uid, 'action', deadline='2026-09-17 17:00')
    assert row['_action_id'] == 'legacy'
    assert row['done'] == 1


def test_legacy_hide_not_inherited_from_different_source(account):
    db, uid = account
    db.add_pending_event('legacy', 'Soccer practice', '2026-09-17', user_id=uid,
                         child_name='Jack', source_email_id='different-source')
    db.dismiss_event(uid, 'legacy')
    row = persist(db, uid)
    assert row['event_id'] != 'legacy'
    assert not row['dismissed_at']


def test_legacy_hide_not_inherited_when_stored_day_is_ambiguous(account):
    db, uid = account
    db.add_pending_event('legacy', 'Soccer practice', '2026-09-17', user_id=uid,
                         child_name='Jack', source_email_id='1a23456789abcdef')
    db.dismiss_event(uid, 'legacy')
    # Insert an already known separate occurrence without the legacy bridge.
    db.persist_digest_control_row(uid, 'event', {
        'title': 'Soccer practice', 'date': '2026-09-17', 'time': '3:00 PM',
        'child': 'Jack', 'gmail_id': '1a23456789abcdef'}, 'another')
    row = persist(db, uid)
    assert row['event_id'] not in ('legacy', 'another')
    assert not row['dismissed_at']


def test_series_stop_and_undo_cover_new_exact_occurrence(account):
    db, uid = account
    series = {'source_series_key': 'https://soccer.example/series/123',
              'series_key_evidence': 'Enrollment URL in source'}
    first = persist(db, uid, **series)
    decision = db.save_parent_series_stop(uid, 'event', first['event_id'])
    future = persist(db, uid, date='2026-09-24', **series)
    assert future['dismissed_at']
    assert db.undo_parent_series_stop(uid, decision, 'event', first['event_id'])
    assert not persist(db, uid, date='2026-09-24', **series)['dismissed_at']


def test_concurrent_persistence_is_idempotent(account):
    db, uid = account
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(lambda _: persist(db, uid), range(8)))
    assert len({row['event_id'] for row in rows}) == 1


def test_old_index_migrates_without_changing_existing_row(account):
    db, uid = account
    first = persist(db, uid)
    before = db.get_pending_event(first['event_id'])
    with db._connection() as conn:
        conn.execute('DROP INDEX idx_pending_events_dedup')
        conn.execute('CREATE UNIQUE INDEX idx_pending_events_dedup ON pending_events '
                     '(user_id, substr(start_time,1,10), lower(title))')
    Database._initialized_dbs.discard(str(db.db_path.resolve()))
    migrated = Database(db.db_path)
    after = migrated.get_pending_event(first['event_id'])
    # The existing startup migration backfills household_id for every row.
    assert {k: v for k, v in after.items() if k != 'household_id'} == {
        k: v for k, v in before.items() if k != 'household_id'}
    second = persist(migrated, uid, child='Lucie')
    assert second['event_id'] != first['event_id']
    Database._initialized_dbs.discard(str(db.db_path.resolve()))
    again = Database(db.db_path)
    assert again.get_pending_event(second['event_id'])


@pytest.mark.parametrize('kind', ['event', 'action'])
def test_quote_proven_source_correction_persists_for_next_digest(account, kind):
    from oneshot_digest import attach_source_from_emails, attach_source_from_store
    db, uid = account
    identity = ({'title': 'Riverside soccer practice'} if kind == 'event' else
                {'task': 'Return Riverside medical permission form'})
    first = persist(db, uid, kind, source_sender='wrong@example.com', **identity)
    item_id = first.get('event_id') or first['_action_id']
    getter = db.get_pending_event if kind == 'event' else db.get_action_item
    dismiss = db.dismiss_event if kind == 'event' else db.dismiss_action_item
    assert dismiss(uid, item_id)
    if kind == 'action':
        db.mark_action_done(item_id)
    before = getter(item_id)
    quote = 'Riverside soccer practice families must return the signed medical permission form by Thursday.'
    source = {'gmail_id': '2a23456789abcdef', 'subject': 'Correct source message',
              'sender': 'coach@example.com', 'body': quote}
    key = 'events' if kind == 'event' else 'action_items'
    current = {key: [dict(first, source_quote=quote)]}
    attach_source_from_store(current,
        open_events=[before] if kind == 'event' else [],
        open_actions=[before] if kind == 'action' else [], require_exact=True)
    assert current[key][0]['source_email_id'] == before['source_email_id']
    attach_source_from_emails(current, [source], require_subject_proof=True)
    result = persist_one_brain_letter(db, uid, current, 'https://dailynest.io')[key][0]
    assert (result.get('event_id') or result['_action_id']) == item_id
    after = getter(item_id)
    expected_changes = {'source_email_id': source['gmail_id'],
                        'source_subject': source['subject']}
    if kind == 'event':
        expected_changes['source_sender'] = source['sender']
    assert after == dict(before, **expected_changes)

    # A subsequent letter that only has the durable row must carry the fix.
    next_row = {k: first[k] for k in ('title', 'task', 'date', 'deadline', 'time', 'child')
                if k in first}
    next_letter = {key: [next_row]}
    attach_source_from_store(next_letter,
        open_events=[after] if kind == 'event' else [],
        open_actions=[after] if kind == 'action' else [], require_exact=True)
    assert next_row['gmail_id'] == source['gmail_id']
    assert next_row['source_subject'] == source['subject']


@pytest.mark.parametrize('kind', ['event', 'action'])
def test_unproven_writer_source_cannot_overwrite_exact_stored_row(account, kind):
    db, uid = account
    first = persist(db, uid, kind)
    item_id = first.get('event_id') or first['_action_id']
    getter = db.get_pending_event if kind == 'event' else db.get_action_item
    before = getter(item_id)
    changed = persist(db, uid, kind, gmail_id='2a23456789abcdef',
                      source_subject='Unsupported new source', _source_quote_proof=True)
    assert (changed.get('event_id') or changed['_action_id']) == item_id
    assert getter(item_id) == before


def test_gyfl_start_starts_wording_reuses_one_durable_fact_and_parent_hide(account):
    db, uid = account
    first = persist(db, uid, title='GYFL Flag Football: season start')
    assert db.dismiss_event(uid, first['event_id'])
    before = db.get_pending_event(first['event_id'])
    second = persist(db, uid, title='GYFL Flag Football season starts')
    assert second['event_id'] == first['event_id']
    assert second['dismissed_at']
    assert second['title'] == 'GYFL Flag Football season starts'
    assert db.get_pending_event(first['event_id']) == before


@pytest.mark.parametrize('difference', [
    {'child': 'Lucie'}, {'time': '5:00 PM'}, {'date': '2026-09-24'},
    {'gmail_id': '2a23456789abcdef'},
])
def test_similar_wording_cannot_merge_different_source_child_or_occurrence(account, difference):
    db, uid = account
    first = persist(db, uid, title='GYFL Flag Football: season start')
    second = persist(db, uid, title='GYFL Flag Football season starts', **difference)
    assert second['event_id'] != first['event_id']


def test_similar_wording_cannot_cross_users(account):
    db, uid = account
    other = db.create_user('other-wording@example.com', 'other-wording')
    first = persist(db, uid, title='GYFL Flag Football: season start')
    second = persist(db, other, title='GYFL Flag Football season starts')
    assert first['event_id'] != second['event_id']


@pytest.mark.parametrize('second_title', [
    'GYFL Flag Football season ends',
    'GYFL Flag Football registration starts',
    'GYFL Flag Football season does not start',
    'GYFL Flag Football Grade 2 season starts',
])
def test_two_real_facts_from_one_email_and_day_do_not_collapse(account, second_title):
    db, uid = account
    first = persist(db, uid, title='GYFL Flag Football: season start')
    second = persist(db, uid, title=second_title)
    assert second['event_id'] != first['event_id']


def test_trusted_stored_id_preserves_paraphrased_fact_without_rewriting_store(account):
    from oneshot_digest import attach_source_from_store
    db, uid = account
    first = persist(db, uid, title='GYFL Flag Football: season start')
    db.dismiss_event(uid, first['event_id'])
    before = db.get_pending_event(first['event_id'])
    current = {'events': [dict(first, title='Opening day for GYFL flag football',
                               _state_item_id=first['event_id'])]}
    attach_source_from_store(current, open_events=[before], require_exact=True)
    result = persist_one_brain_letter(db, uid, current, '')['events'][0]
    assert result['event_id'] == first['event_id']
    assert result['dismissed_at']
    assert result['title'] == 'Opening day for GYFL flag football'
    assert db.get_pending_event(first['event_id']) == before


def test_unvalidated_state_id_cannot_merge_a_different_title(account):
    db, uid = account
    first = persist(db, uid, title='GYFL Flag Football: season start')
    second = persist(db, uid, title='GYFL Flag Football registration starts',
                     _state_item_id=first['event_id'], _state_id_accepted=True,
                     _stored_control_proof=True)
    assert second['event_id'] != first['event_id']


def test_paraphrase_matching_abstains_with_multiple_equivalent_stored_candidates(account):
    db, uid = account
    first = persist(db, uid, title='GYFL Flag Football: season start')
    with db._connection() as conn:
        conn.execute("""INSERT INTO pending_events
            (event_id,user_id,title,start_time,child_name,source_email_id)
            VALUES (?,?,?,?,?,?)""", ('duplicate-old', uid,
                'GYFL Flag Football season starts', '2026-09-17 16:00',
                'Jack', '1a23456789abcdef'))
    result = persist(db, uid, title='GYFL Flag Football, season start')
    assert result['event_id'] not in (first['event_id'], 'duplicate-old')


@pytest.mark.parametrize('case', [
    'verified', 'different-source', 'accepted-state', 'gate-off',
    'missing-evidence', 'quote-not-in-source', 'tentative',
])
def test_same_source_end_correction_requires_proof_and_preserves_parent_state(
        account, monkeypatch, case):
    db, uid = account
    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '0' if case == 'gate-off' else '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', 'controls@example.com')
    db.add_pending_event('end-correction', 'Soccer practice', '2026-09-17 16:00',
                         end_time='2026-09-17 18:00:00', user_id=uid,
                         child_name='Jack', source_email_id='1a23456789abcdef')
    assert db.dismiss_event(uid, 'end-correction')
    before = db.get_pending_event('end-correction')
    quote = 'Soccer practice is September 17 from 4 PM to 6:30 PM'
    if case == 'tentative':
        quote = 'Tentative: ' + quote
    update = {'end_time': '2026-09-17 18:30:00', 'source_quote': quote,
              'schedule_field_evidence': {'end_time': quote}}
    if case == 'different-source':
        update['gmail_id'] = '2a23456789abcdef'
    elif case == 'accepted-state':
        update['_state_id_accepted'] = True
    elif case == 'missing-evidence':
        update['schedule_field_evidence'] = {}
    elif case == 'quote-not-in-source':
        update['source_quote'] = 'Soccer practice details will follow later.'
    result = persist(db, uid, **update)
    assert result['event_id'] == 'end-correction'
    assert result['dismissed_at'] == before['dismissed_at']
    expected = dict(before)
    if case == 'verified':
        expected['end_time'] = '2026-09-17 18:30:00'
    assert db.get_pending_event('end-correction') == expected
    with db._connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM briefing_schedule_changes').fetchone()[0] == 0
