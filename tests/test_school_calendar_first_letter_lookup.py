"""Offline first-letter calendar integration and school-scoped row retention."""
import copy

import pytest

import oneshot_digest as od
import school_calendar as sc
from database import Database

TODAY = '2026-09-09'
SCHOOL = 'North Academy'
URL = 'https://north.example/calendar'
DATES = [{'date': '2026-09-21', 'title': 'Professional development - no school',
          'kind': 'pd_day'}]


@pytest.fixture
def family(tmp_path, monkeypatch):
    for flag in ('SCHOOL_CALENDAR_SPINE', 'SCHOOL_CALENDAR_FLEET',
                 'SCHOOL_CALENDAR_LOOKUP'):
        monkeypatch.setenv(flag, '1')
    monkeypatch.delenv('SCHOOL_CALENDAR_ACCOUNTS', raising=False)
    db = Database(db_path=str(tmp_path / 'first-letter.db'))
    uid = db.create_user('calendar-parent@example.com', 'calendar-parent', 'Parent')
    db.add_child(uid, 'Sam', school=SCHOOL)
    return db, uid


@pytest.fixture
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('First-letter test attempted external network/model access')
    monkeypatch.setattr(od, '_oneshot_client', forbidden)
    monkeypatch.setattr(od, '_fetch_window_emails', forbidden)
    monkeypatch.setattr(sc, '_default_http_get', forbidden)
    monkeypatch.setattr(sc, 'default_extract_call', forbidden)
    monkeypatch.setattr(sc, '_run_discovery_process', forbidden)


def graded():
    return {'events': [{'title': 'Bring the reading folder', 'date': '2026-09-10',
                        'child': 'Sam'}], 'action_items': [], '_check_flags': []}


def install_lookup(monkeypatch):
    calls = []
    def discover(db, uid, email, children, as_of=None):
        calls.append((uid, as_of))
        sc.apply_dates(db, SCHOOL, SCHOOL, DATES, source='web', feed_url=URL, user_id=uid)
        return {'looked': 1, 'stored': 1, 'budget_hit': False}
    monkeypatch.setattr(sc, 'ensure_calendars_for_user', discover)
    return calls


@pytest.mark.parametrize('one_brain', [False, True])
def test_supplied_first_letter_receives_new_calendar_and_source_before_persist(
        family, monkeypatch, offline, one_brain):
    db, uid = family
    monkeypatch.setattr(od, '_one_brain_enabled_for_run', lambda *a, **k: one_brain)
    calls = install_lookup(monkeypatch)
    original = graded()
    before = copy.deepcopy(original)
    result = od.run_oneshot_digest(db, uid, parsed=original, persist=True,
                                   model='offline', check=False, as_of=TODAY)
    assert 'error' not in result
    rows = [e for e in result['events'] if e.get('date') == '2026-09-21']
    assert len(rows) == 1
    assert rows[0]['child'] == 'Sam'
    assert rows[0]['source_url'] == URL
    assert rows[0]['_school_calendar'] is True
    assert any(e['title'] == DATES[0]['title'] for e in
               db.get_week_ahead_events(uid, as_of=TODAY, horizon_days=30))
    assert calls == [(uid, TODAY)]
    assert original == before


@pytest.mark.parametrize('supplied', [False, True])
@pytest.mark.parametrize('persist,strict_shadow', [(False, False), (False, True),
                                                  (True, True)])
def test_preview_never_refreshes_seeds_or_discovers_calendars(
        family, monkeypatch, offline, supplied, persist, strict_shadow):
    db, uid = family
    monkeypatch.setattr(od, '_one_brain_enabled_for_run', lambda *a, **k: False)
    touched = []
    def calendar_write(*a, **k):
        touched.append('calendar write')
    for operation in ('refresh_for_user', 'seed_presets_for_user',
                      'ensure_calendars_for_user'):
        monkeypatch.setattr(sc, operation, calendar_write)
    result = od.run_oneshot_digest(
        db, uid, parsed=graded() if supplied else None, emails=[],
        persist=persist, strict_shadow=strict_shadow, model='offline',
        check=False, as_of=TODAY)
    assert 'error' not in result
    assert touched == []
    assert db.list_school_calendars() == []


def calendar_row(school, url, title=DATES[0]['title']):
    return {'title': title, 'date': '2026-09-21', 'child': 'Family',
            'location': school, 'source_subject': 'published school calendar',
            'source': 'school_calendar', '_school_calendar': True,
            '_school_calendar_key': school.lower().replace(' ', '-'),
            'source_url': url}


@pytest.mark.parametrize('second_title', [DATES[0]['title'],
                                         'Professional development day - no school'])
def test_finalizer_retains_both_schools_closures_and_links(second_title):
    children = [{'name': n, 'school': s} for n, s in
                [('A', SCHOOL), ('B', SCHOOL), ('C', 'South Academy'),
                 ('D', 'South Academy')]]
    result = od.finalize_one_brain_letter({'events': [
        calendar_row(SCHOOL, URL),
        calendar_row('South Academy', 'https://south.example/calendar', second_title),
    ]}, children, today_iso=TODAY)
    assert {e['source_url'] for e in result['events']} == {
        URL, 'https://south.example/calendar'}


def test_finalizer_still_folds_same_school_calendar_paraphrases():
    result = od.finalize_one_brain_letter({'events': [
        calendar_row(SCHOOL, URL),
        calendar_row(SCHOOL, URL, 'Professional development day - no school'),
    ]}, [], today_iso=TODAY)
    assert len(result['events']) == 1
    assert result['events'][0]['source_url'] == URL


def test_normal_live_build_discovers_once_and_keeps_the_source(family, monkeypatch, offline):
    db, uid = family
    monkeypatch.setattr(od, '_one_brain_enabled_for_run', lambda *a, **k: True)
    calls = install_lookup(monkeypatch)
    result = od.run_oneshot_digest(db, uid, emails=[], persist=True,
                                   model='offline', check=False, as_of=TODAY)
    assert 'error' not in result
    assert calls == [(uid, TODAY)]
    assert [e['source_url'] for e in result['events']] == [URL]


@pytest.mark.parametrize('flag', ['SCHOOL_CALENDAR_SPINE', 'SCHOOL_CALENDAR_LOOKUP'])
def test_supplied_live_build_respects_calendar_kill_switch(family, monkeypatch, offline, flag):
    db, uid = family
    monkeypatch.setenv(flag, '0')
    monkeypatch.setattr(od, '_one_brain_enabled_for_run', lambda *a, **k: True)
    result = od.run_oneshot_digest(db, uid, parsed=graded(), persist=True,
                                   model='offline', check=False, as_of=TODAY)
    assert 'error' not in result
    assert db.list_school_calendars() == []
    assert not any(e.get('_school_calendar') for e in result['events'])


def test_supplied_live_letter_does_not_copy_a_shared_school_year(
        family, monkeypatch, offline):
    db, uid = family
    monkeypatch.setattr(od, '_one_brain_enabled_for_run', lambda *a, **k: True)
    db.add_child(uid, 'Avery', school='ECFS')
    sc.apply_dates(db, SCHOOL, SCHOOL, DATES, source='web', feed_url=URL, user_id=uid)
    seen = []

    def worker(payload, seconds):
        seen.append(payload.get('school') or '')
        return {'outcome': 'nothing', 'stored': False}

    monkeypatch.setattr(sc, '_run_discovery_process', worker)
    result = od.run_oneshot_digest(db, uid, parsed=graded(), persist=True,
                                   model='offline', check=False, as_of=TODAY)
    assert 'error' not in result
    assert any('ECFS' in school or 'Fieldston' in school for school in seen)
    assert not any(e.get('child') == 'Avery' and e.get('_school_calendar')
                   for e in result['events'])
    # A failed lookup leaves an empty marker under the school's own key.
    # That marker is not the shared year: no preset date is stored on it.
    shared = {row['title'] for row in sc.ECFS_SHORT_CALENDAR_2026_27}
    for cal in db.list_school_calendars(uid):
        key = cal.get('school_key') or ''
        if 'fieldston' not in key:
            continue
        titles = {e.get('title') for e in
                  db.get_school_calendar_events(cal['id'])}
        assert not titles & shared


def test_calendar_source_is_not_replaced_by_other_schools_matching_email(family):
    from digest_sender import DigestSender
    db, uid = family
    row = calendar_row(SCHOOL, URL)
    row['child'] = 'Sam'
    parsed = od.attach_source_from_store({'events': [row]}, open_events=[{
        'title': DATES[0]['title'], 'start_time': '2026-09-21',
        'child_name': 'Bob', 'source_email_id': 'bob-south-id',
        'source_subject': 'South Academy newsletter',
    }], require_exact=True)
    row = od._gate_source_links(parsed, [])['events'][0]
    sender = DigestSender(gmail_client=None, database=db, user_id=uid,
                          base_url='https://dailynest.example')
    assert sender._v2_source_url(row.get('gmail_id', ''),
                                  row['source_subject'], item=row) == ''


def test_email_row_stamped_as_calendar_keeps_its_real_source():
    row = {'title': DATES[0]['title'], 'date': '2026-09-21', 'child': 'Sam',
           '_school_calendar': True, '_school_calendar_key': 'north-academy',
           'gmail_id': 'real-message-id'}
    result = od.attach_source_from_store({'events': [row]}, open_events=[{
        'title': DATES[0]['title'], 'date': '2026-09-21',
        'source_email_id': 'real-message-id', 'source_subject': 'North newsletter',
    }], require_exact=True)
    assert result['events'][0]['gmail_id'] == 'real-message-id'
    assert result['events'][0]['source_subject'] == 'North newsletter'


@pytest.mark.parametrize('proof', [False, True])
def test_calendar_source_ignores_matching_subject_in_gathered_email(proof):
    row = calendar_row(SCHOOL, URL)
    result = od.attach_source_from_emails({'events': [row]}, [{
        'subject': row['source_subject'], 'gmail_id': 'calendar-email',
        'sender': 'other@example.com', 'body': 'An unrelated school update',
    }], require_subject_proof=proof)
    assert not result['events'][0].get('gmail_id')
    assert result['events'][0]['source_url'] == URL


@pytest.mark.parametrize('one_brain', [False, True])
def test_school_calendar_controls_keep_distinct_durable_school_identity(
        family, one_brain):
    db, uid = family
    db.add_child(uid, 'Alex', school=SCHOOL)
    db.add_child(uid, 'Bob', school='South Academy')
    db.add_child(uid, 'Bea', school='South Academy')
    persist = od.persist_one_brain_letter if one_brain else od.persist_parsed
    rows = [calendar_row(SCHOOL, URL),
            calendar_row('South Academy', 'https://south.example/calendar')]
    first = persist(db, uid, {'events': copy.deepcopy(rows)}, 'https://dailynest.example')
    ids = {row['_school_calendar_key']: row['event_id'] for row in first['events']}
    assert len(set(ids.values())) == 2
    for key, event_id in ids.items():
        stored = db.get_pending_event(event_id)
        assert stored['school_calendar_key'] == key
        assert stored['child_name'] == 'Family'
        assert stored['source_subject'] == 'published school calendar'
    # A later send may carry stale state IDs from an earlier merge. The
    # calendar's durable school identity, not that ID, owns the affordance.
    for row in rows:
        row['event_id'] = ids['north-academy']
        row['_state_item_id'] = ids['north-academy']
        row['_state_id_accepted'] = True
    second = persist(db, uid, {'events': copy.deepcopy(rows)}, 'https://dailynest.example')
    assert {row['_school_calendar_key']: row['event_id']
            for row in second['events']} == ids
    assert db.dismiss_event(uid, ids['north-academy'])
    third = persist(db, uid, {'events': copy.deepcopy(rows)}, 'https://dailynest.example')
    south = next(row for row in third['events']
                 if row['_school_calendar_key'] == 'south-academy')
    assert south['event_id'] == ids['south-academy']
    assert not south.get('dismissed_at')
    assert not db.get_pending_event(ids['south-academy'])['dismissed_at']
    # Reinitializing the store is idempotent and retains both scoped rows.
    # (SQLite boot migration; on Postgres the schema belongs to Alembic.)
    if hasattr(db, 'db_path'):
        Database(db_path=db.db_path)
    assert all(db.get_pending_event(event_id) for event_id in ids.values())


def test_same_school_family_rows_keep_distinct_recorded_audiences(family):
    db, uid = family
    rows = [calendar_row(SCHOOL, URL), calendar_row(SCHOOL, URL)]
    rows[0]['_school_calendar_children'] = ['Sam', 'Alex']
    rows[1]['_school_calendar_children'] = ['Bob', 'Bea']
    children = [{'name': name, 'school': SCHOOL} for name in ('Sam', 'Alex', 'Bob', 'Bea')]
    finalized = od.finalize_one_brain_letter({'events': rows}, children, today_iso=TODAY)
    assert len(finalized['events']) == 2
    saved = od.persist_one_brain_letter(db, uid, finalized, 'https://dailynest.example')
    assert len({row['event_id'] for row in saved['events']}) == 2


@pytest.mark.parametrize('one_brain', [False, True])
def test_failed_calendar_write_cannot_reuse_inherited_or_fallback_id(
        family, monkeypatch, one_brain):
    from digest_sender import DigestSender
    db, uid = family
    unrelated_id = db.add_pending_event('other-school-row', DATES[0]['title'],
                                        '2026-09-21', user_id=uid,
                                        source_subject='Other school newsletter')
    row = calendar_row(SCHOOL, URL)
    row.update({'id': unrelated_id, 'event_id': unrelated_id,
                '_event_id': unrelated_id, '_state_item_id': unrelated_id,
                '_state_id_accepted': True})
    def failed_write(**kwargs):
        raise RuntimeError('database unavailable')
    monkeypatch.setattr(db, 'add_pending_event', failed_write)
    persist = od.persist_one_brain_letter if one_brain else od.persist_parsed
    saved = persist(db, uid, {'events': [row]}, 'https://dailynest.example')
    assert len(saved['events']) == 1
    event = saved['events'][0]
    assert not any(event.get(key) for key in ('id', 'event_id', '_event_id', '_state_item_id'))
    sender = DigestSender(gmail_client=None, database=db, user_id=uid,
                          base_url='https://dailynest.example')
    html = sender._v2_render_event_row(event)
    assert unrelated_id not in html
    assert URL not in html
    assert 'See calendar' not in html
    assert '/email/' not in html


def test_scope_migration_preserves_old_rows_and_dedup_behavior(family):
    import db_backend
    if db_backend.is_postgres():
        pytest.skip('rebuilds an old SQLite schema in place; the Postgres '
                    'side of this migration is tests/test_migration_chain_repair.py')
    db, uid = family
    old = db.add_pending_event('ordinary-event', DATES[0]['title'], '2026-09-21',
                                description='Existing newsletter text', user_id=uid,
                                source_subject='North newsletter')
    # Simulate upgrading the former schema and its original unique index.
    with db._connection() as conn:
        conn.execute('DROP INDEX idx_pending_events_dedup')
        conn.execute('DROP INDEX idx_pending_events_school_calendar')
        conn.execute('ALTER TABLE pending_events DROP COLUMN school_calendar_key')
        conn.execute('ALTER TABLE pending_events DROP COLUMN school_calendar_audience')
        conn.execute('CREATE UNIQUE INDEX idx_pending_events_dedup ON pending_events(user_id, start_time, title)')
        conn.commit()
    db._init_db()
    db = Database(db_path=db.db_path)
    rows = [calendar_row(SCHOOL, URL),
            calendar_row('South Academy', 'https://south.example/calendar')]
    saved = od.persist_one_brain_letter(db, uid, {'events': rows}, 'https://dailynest.example')
    assert len({row['event_id'] for row in saved['events']} | {old}) == 3
    assert db.get_pending_event(old)['description'] == 'Existing newsletter text'
    assert db.add_pending_event('duplicate', DATES[0]['title'], '2026-09-21',
                                user_id=uid, source_subject='North newsletter') == old
    assert len(db.get_week_ahead_events(uid, as_of=TODAY)) == 3


def test_reloaded_calendar_scope_cannot_borrow_a_newsletter_source(family):
    db, uid = family
    saved = od.persist_one_brain_letter(
        db, uid, {'events': [calendar_row(SCHOOL, URL)]}, 'https://dailynest.example')
    reloaded = db.get_pending_event(saved['events'][0]['event_id'])
    result = od.attach_source_from_store({'events': [reloaded]}, open_events=[{
        'title': DATES[0]['title'], 'start_time': '2026-09-21',
        'source_email_id': 'wrong-school-email', 'source_subject': 'South newsletter',
    }], require_exact=True)
    assert not result['events'][0].get('gmail_id')


@pytest.mark.parametrize('recover_again', [False, True])
def test_two_school_readback_keeps_exactly_two_scoped_rows(family, recover_again):
    db, uid = family
    db.add_child(uid, 'Alex', school=SCHOOL)
    db.add_child(uid, 'Bob', school='South Academy')
    db.add_child(uid, 'Bea', school='South Academy')
    children = db.get_user_children(uid)
    for school, url in [(SCHOOL, URL), ('South Academy', 'https://south.example/calendar')]:
        sc.apply_dates(db, school, school, DATES, source='web', feed_url=url, user_id=uid)
    first = sc.merge_stored_school_days(db, uid, {'events': []}, children, TODAY)
    first = od.persist_one_brain_letter(db, uid, first, 'https://dailynest.example')
    ids = {row['_school_calendar_key']: row['event_id'] for row in first['events']}
    stored = db.get_week_ahead_events(uid, as_of=TODAY)
    reloaded = {'events': [dict(row, date=row['start_time'], child=row['child_name'])
                           for row in stored]}
    if recover_again:
        reloaded = sc.merge_stored_school_days(db, uid, reloaded, children, TODAY)
    result = od.finalize_one_brain_letter(reloaded, children, today_iso=TODAY)
    assert len(result['events']) == 2
    assert {row['school_calendar_key']: row['event_id'] for row in result['events']} == ids
    if recover_again:
        assert {row['source_url'] for row in result['events']} == {
            URL, 'https://south.example/calendar'}
