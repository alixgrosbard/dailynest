"""B-17: tests for /admin/digest-audit endpoint."""
import json
import os
import sys
import tempfile
import uuid
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-only'
    monkeypatch.setenv('ADMIN_KEY', key)
    return key


@pytest.fixture
def db_path(monkeypatch):
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


@pytest.fixture
def seeded_db(db_path):
    """User with mixed attribution + active items spanning multiple kids."""
    from database import Database
    db = Database(db_path)
    uid = 'test-uid-1'
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO users (id, email, google_id, timezone)
               VALUES (?, ?, ?, ?)""",
            (uid, 'alixgrosbard@gmail.com', 'fake-id', 'America/New_York'),
        )
        conn.commit()

    future = (datetime.now() + timedelta(days=5)).strftime('%Y-%m-%d')

    # Jack: 2 events
    for title in ('Closing Assembly', 'Field Day'):
        db.add_pending_event(
            event_id=str(uuid.uuid4()), title=title,
            start_time=future, end_time=None, description='',
            all_day=True, child_name='Jack',
            source_email_id='gid1', source_subject='ECFS',
            source_sender='news@ecfs.org', user_id=uid,
            memory_type='durable', activity_type='school', priority=False,
        )
    # Lucie: 1 event
    db.add_pending_event(
        event_id=str(uuid.uuid4()), title='Pre-K Picnic',
        start_time=future, end_time=None, description='',
        all_day=True, child_name='Lucie',
        source_email_id='gid2', source_subject='Pre-K',
        source_sender='news@brownstone.org', user_id=uid,
        memory_type='durable', activity_type='school', priority=False,
    )
    # Family: 3 actions
    for task in ('Submit form A', 'RSVP to thing', 'Bring snack'):
        db.add_action_item(
            item_id=str(uuid.uuid4()), task=task, user_id=uid,
            deadline=future, urgency='medium', child_name='Family',
            source_email_id=f'gid-{task[:5]}', source_subject='X',
            item_type='action', activity_type='school', priority=False,
        )
    return db_path, uid


@pytest.fixture
def client(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def test_endpoint_404_without_key(client):
    r = client.get('/admin/digest-audit?user=alixgrosbard@gmail.com')
    assert r.status_code == 404


def test_endpoint_400_missing_user(client, admin_key):
    r = client.get(f'/admin/digest-audit?key={admin_key}')
    assert r.status_code == 400


def test_endpoint_404_unknown_user(client, admin_key):
    r = client.get(f'/admin/digest-audit?key={admin_key}&user=nobody@example.com')
    assert r.status_code == 404


def test_returns_kid_distribution(client, admin_key):
    r = client.get(
        f'/admin/digest-audit?key={admin_key}'
        f'&user=alixgrosbard@gmail.com'
    )
    assert r.status_code == 200
    body = json.loads(r.data)
    dist = body['summary']['kid_distribution']
    assert dist.get('Jack') == 2
    assert dist.get('Lucie') == 1
    assert dist.get('Family') == 3


def test_returns_totals(client, admin_key):
    r = client.get(
        f'/admin/digest-audit?key={admin_key}'
        f'&user=alixgrosbard@gmail.com'
    )
    body = json.loads(r.data)
    totals = body['summary']['totals']
    assert totals['events'] == 3
    assert totals['actions'] == 3
    assert totals['schedule_changes'] == 0
    assert body['summary']['total_active_items'] == 6


def test_returns_items_grouped_by_kid(client, admin_key):
    r = client.get(
        f'/admin/digest-audit?key={admin_key}'
        f'&user=alixgrosbard@gmail.com'
    )
    body = json.loads(r.data)
    jack_items = body['items_by_kid'].get('Jack', [])
    assert len(jack_items) == 2
    titles = {it['title'] for it in jack_items}
    assert titles == {'Closing Assembly', 'Field Day'}
    # Sender visible per item
    for it in jack_items:
        assert it['source_sender'] == 'news@ecfs.org'
        assert it['kind'] == 'event'


def test_distribution_sorted_descending(client, admin_key):
    r = client.get(
        f'/admin/digest-audit?key={admin_key}'
        f'&user=alixgrosbard@gmail.com'
    )
    body = json.loads(r.data)
    counts = list(body['summary']['kid_distribution'].values())
    assert counts == sorted(counts, reverse=True)
