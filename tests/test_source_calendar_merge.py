"""Published school controls and exact email controls coexist after main integration."""
import pytest
import copy

from tests.test_database_dual import db, _make_user
from oneshot_digest import persist_one_brain_letter


def calendar(key='north'):
    return {'title': 'School closed', 'date': '2099-09-17', 'child': 'Jack',
            'source': 'school_calendar', '_school_calendar': True,
            '_school_calendar_key': key, '_school_calendar_children': ['Jack'],
            'source_subject': 'Published school calendar'}


def test_school_scope_and_email_control_keep_independent_parent_state(db, monkeypatch):
    monkeypatch.setenv('DIGEST_CONTROLS_V2', '1')
    uid = _make_user(db)
    rows = [calendar(), calendar('south')]
    first = persist_one_brain_letter(db, uid, {'events': copy.deepcopy(rows)}, 'https://example.com')
    north, south = (row['event_id'] for row in first['events'])
    assert north != south
    assert db.get_pending_event(north)['school_calendar_key'] == 'north'
    assert db.get_pending_event(south)['school_calendar_key'] == 'south'
    assert db.dismiss_event(uid, north)
    email = dict(title='School closed', date='2099-09-17', child='Jack',
                 gmail_id='native-source', source_subject='School email',
                 source_mailbox_user_id=uid)
    normal = db.persist_digest_control_row(uid, 'event', email, 'email-control')
    assert normal['event_id'] not in (north, south)
    assert normal['source_mailbox_user_id'] == uid
    assert not normal.get('school_calendar_key')
    assert not normal.get('dismissed_at')
    again = persist_one_brain_letter(db, uid, {'events': copy.deepcopy(rows)}, 'https://example.com')
    assert [row['event_id'] for row in again['events']] == [north, south]
    assert again['events'][0]['dismissed_at']
    assert not again['events'][1].get('dismissed_at')
    assert db.get_pending_event(north)['source_email_id'] in ('', None)


def test_school_unique_index_recovery_uses_day_and_school_not_email_clock(db):
    uid = _make_user(db)
    args = dict(user_id=uid, child_name='Jack',
                source_subject='Published school calendar',
                school_calendar_key='north', school_calendar_audience='["Jack"]')
    first = db.add_pending_event('unused-one', "Teacher's day", '2099-09-17 09:00', **args)
    # Distinct raw titles generate distinct proposed school UUIDs; the unique
    # expression strips apostrophes and must recover the existing durable ID.
    again = db.add_pending_event('unused-two', 'Teachers day', '2099-09-17 10:00', **args)
    assert first and again == first
    assert db.get_pending_event(first)['start_time'] == '2099-09-17 09:00'
    other = db.add_pending_event('unused-three', 'Teachers day', '2099-09-17 09:00',
                                 **dict(args, school_calendar_key='south'))
    assert other != first


def test_email_siblings_and_clocks_survive_separate_school_index(db):
    uid = _make_user(db)
    base = {'title': 'School closed', 'date': '2099-09-17', 'child': 'Jack',
            'time': '9:00 AM', 'gmail_id': 'native-source',
            'source_mailbox_user_id': uid}
    originals = [db.persist_digest_control_row(uid, 'event', row, str(i))
                 for i, row in enumerate([base, dict(base, child='Lucie'),
                                          dict(base, time='10:00 AM')])]
    assert len({row['event_id'] for row in originals}) == 3
    assert db.persist_digest_control_row(uid, 'event', base, 'repeat')['event_id'] == '0'


@pytest.mark.sqlite_only("tests the SQLite boot upgrade of the partial index (_initialized_dbs, db_path)")
def test_sqlite_upgrades_main_partial_index_without_losing_school_rows(temp_db):
    from database import Database, _pending_events_date_sql, _pending_events_title_sql
    uid = _make_user(temp_db)
    school = temp_db.add_pending_event(
        'school', 'School closed', '2099-09-17', user_id=uid, child_name='Jack',
        source_subject='Published school calendar', school_calendar_key='north')
    base = {'title': 'School closed', 'date': '2099-09-17', 'time': '9:00 AM',
            'child': 'Jack', 'gmail_id': 'native-source'}
    email = temp_db.persist_digest_control_row(uid, 'event', base, 'email')
    # Simulate deployed rows that have already received the unrelated
    # household backfill, so this assertion isolates the index migration.
    with temp_db._connection() as conn:
        conn.execute('UPDATE pending_events SET household_id=? WHERE user_id=?',
                     (temp_db.get_user(uid)['household_id'], uid))
    before = [temp_db.get_pending_event(key) for key in (school, email['event_id'])]
    with temp_db._connection() as conn:
        conn.execute('DROP INDEX idx_pending_events_dedup')
        conn.execute('CREATE UNIQUE INDEX idx_pending_events_dedup ON pending_events '
                     f"(user_id, {_pending_events_date_sql('start_time')}, "
                     f"{_pending_events_title_sql('title')}) WHERE school_calendar_key IS NULL")
    Database._initialized_dbs.discard(str(temp_db.db_path.resolve()))
    reloaded = Database(temp_db.db_path)
    after = [reloaded.get_pending_event(key) for key in (school, email['event_id'])]
    changes = [{k: (old.get(k), new.get(k)) for k in old if old.get(k) != new.get(k)}
               for old, new in zip(before, after)]
    assert not any(changes), changes
    later = reloaded.persist_digest_control_row(uid, 'event', dict(base, time='10:00 AM'), 'later')
    sibling = reloaded.persist_digest_control_row(uid, 'event', dict(base, child='Lucie'), 'sibling')
    assert {email['event_id'], later['event_id'], sibling['event_id']} == {'email', 'later', 'sibling'}
