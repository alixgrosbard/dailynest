"""SURGICAL correction endpoint /admin/fix-meg-spotcheck (2026-07-11).

meg.murphy07's UNENROLLED ECFS Summer Family Packet
(source_email_id='19ecd246a9088e83') minted a run of camp-pageantry rows the
schedule investigation graded WRONG (it's not the camp her kids attend). The
endpoint HIDES every currently-visible row from that source recoverably (reason
'family_noise' so they stay footer-visible) and clears any FABRICATED specific-
kid pill to 'Unknown' before hiding. Scope is by SOURCE, not a hardcoded id list.

Untouched: the family's REAL "Camp Takajo Visiting Day" (a DIFFERENT source),
rows from other source emails, already-hidden packet rows, and other users' rows.
"""
import json
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

PACKET = '19ecd246a9088e83'          # the unenrolled ECFS packet
TAKAJO = '19e02c331aef4ee4'          # the REAL Camp Takajo source
MEG = 'meg.murphy07@gmail.com'

# Currently-visible packet rows (all 7 must be hidden).
PAJAMA = '87ecdf5e-1c0e-4cd8-acc5-a56eed230c59'
VISITING_PACKET = 'fd16abd4-92e3-436f-9088-5cfd065763e5'  # packet's OWN visiting day
FIELDSTON = '05cd3eee-0228-4854-93f1-3e70acb3c2fc'
MISMATCH_DRESS = '48339381-6484-4b78-8700-4b8e8bbc8439'
MISMATCH_TWIN = '043ff1d8-415d-419d-8fd4-cd2a05ef3d9f'
OLYMPICS_DRESS = '8789c97f-91af-49ad-88ac-4288caa0b035'
OLYMPICS_EDDIE = 'a1e092cc-d478-4299-a134-b8c21dcc1304'  # fabricated Eddie pill

VISIBLE_PACKET_IDS = {PAJAMA, VISITING_PACKET, FIELDSTON, MISMATCH_DRESS,
                      MISMATCH_TWIN, OLYMPICS_DRESS, OLYMPICS_EDDIE}

# Rows that MUST survive.
TAKAJO_VISITING = '397af1e3-2bba-4f76-a7e1-ff8f088f70c3'   # real visiting day
PACKET_ALREADY_HIDDEN = '8c76160c-7762-4c37-8cde-70d3a602ccf1'  # Week-5 lunch
OTHER_SOURCE_EVENT = 'ffffffff-0000-0000-0000-000000000001'


@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-meg'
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
    from database import Database
    db = Database(db_path)
    uid = 'uid-meg'
    other = 'uid-other'
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (uid, MEG, 'g-meg', 'America/New_York'))
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (other, 'someone.else@x.com', 'g-other', 'America/New_York'))
        conn.commit()

    def _ev(eid, title, child, start, source, user=uid, hidden_at=None):
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO pending_events (event_id, user_id, title, "
                "start_time, child_name, source_email_id, hidden_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (eid, user, title, start, child, source, hidden_at))
            conn.commit()

    # 7 currently-visible packet rows (all Family except the fabricated Eddie).
    _ev(PAJAMA, 'Dress camper in pajamas for Pajama Day', 'Family',
        '2026-07-10', PACKET)
    _ev(VISITING_PACKET, 'Family Visiting Day (campers visit classrooms)',
        'Family', '2026-07-17', PACKET)
    _ev(FIELDSTON, 'Dress camper in camp T-shirt or Fieldston colors for '
        'Family Visiting Day (July 17)', 'Family', '2026-07-17', PACKET)
    _ev(MISMATCH_DRESS, 'Dress camper in mismatched/wild outfit for Mismatch '
        'Day (July 24)', 'Family', '2026-07-24', PACKET)
    _ev(MISMATCH_TWIN, 'Special Event: Mismatch/Crazy Outfit Day', 'Family',
        '2026-07-24', PACKET)
    _ev(OLYMPICS_DRESS, 'Dress camper head-to-toe in their Olympics team color '
        'for Olympics Day', 'Family', '2026-07-31', PACKET)
    _ev(OLYMPICS_EDDIE, 'Summer at ECFS - Olympics Day (Special Event)', 'Eddie',
        '2026-07-31', PACKET)

    # Already-hidden packet row — left as-is.
    _ev(PACKET_ALREADY_HIDDEN, 'Week 5 Lunch: Hot Dogs & Tots', 'Family',
        '2026-07-22', PACKET, hidden_at='2026-06-30 11:04:53')

    # REAL Camp Takajo Visiting Day — DIFFERENT source, MUST survive.
    _ev(TAKAJO_VISITING, 'Camp Takajo Visiting Day', 'Family', '2026-07-25',
        TAKAJO)
    # Another Takajo row — MUST survive.
    _ev('takajo-rookie', 'Rookie Day (Camp Takajo & Tripp Lake Camp)', 'Family',
        '2026-08-13', TAKAJO)

    # Different arbitrary source — untouched.
    _ev(OTHER_SOURCE_EVENT, 'Some other event', 'Family', '2026-07-10',
        'some-other-source')
    # Different user, same packet source — untouched.
    _ev('other-user-pajama', 'Dress camper in pajamas', 'Family', '2026-07-10',
        PACKET, user='uid-other')
    return db_path, uid


@pytest.fixture
def client(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _row(db_path, event_id):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            "SELECT child_name, hidden_at, hidden_reason, dismissed_at "
            "FROM pending_events WHERE event_id=?", (event_id,)).fetchone()
    if not r:
        return None
    # Postgres hands back datetimes where SQLite stored text.
    return {k: (str(v) if hasattr(v, 'isoformat') else v)
            for k, v in dict(r).items()}


# ----- auth -----

def test_404_without_key(client):
    assert client.get('/admin/fix-meg-spotcheck').status_code == 404


def test_404_wrong_key(client):
    assert client.get('/admin/fix-meg-spotcheck?key=wrong').status_code == 404


# ----- dry run -----

def test_dry_lists_all_visible_packet_rows(client, admin_key):
    r = client.get(f'/admin/fix-meg-spotcheck?key={admin_key}')
    assert r.status_code == 200
    body = json.loads(r.data)
    assert body['dry_run'] is True
    assert body['hide_reason'] == 'family_noise'
    assert body['visible_count'] == 7
    would = {s['event_id'] for s in body['steps']
             if s['status'] in ('would_hide', 'would_clear_child_then_hide')}
    assert would == VISIBLE_PACKET_IDS
    # The packet's OWN Visiting Day row IS in scope (graded wrong).
    assert VISITING_PACKET in would
    # The Eddie row is flagged to clear child first.
    eddie = next(s for s in body['steps'] if s['event_id'] == OLYMPICS_EDDIE)
    assert eddie['status'] == 'would_clear_child_then_hide'
    assert eddie['child_before'] == 'Eddie'


def test_dry_mutates_nothing(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    client.get(f'/admin/fix-meg-spotcheck?key={admin_key}')
    for eid in VISIBLE_PACKET_IDS:
        assert _row(db_path, eid)['hidden_at'] is None, eid
    assert _row(db_path, OLYMPICS_EDDIE)['child_name'] == 'Eddie'


# ----- execute -----

def test_execute_hides_all_visible_packet_rows(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    client.get(f'/admin/fix-meg-spotcheck?key={admin_key}&execute=1')
    for eid in VISIBLE_PACKET_IDS:
        row = _row(db_path, eid)
        assert row['hidden_at'] is not None, eid
        assert row['hidden_reason'] == 'family_noise', eid
        assert row['dismissed_at'] is None, eid


def test_execute_clears_fabricated_eddie_before_hiding(client, admin_key,
                                                       seeded_db):
    db_path, _ = seeded_db
    client.get(f'/admin/fix-meg-spotcheck?key={admin_key}&execute=1')
    eddie = _row(db_path, OLYMPICS_EDDIE)
    assert eddie['child_name'] == 'Unknown'
    assert eddie['hidden_at'] is not None
    # Family-tagged rows keep their Family tag (not a fabricated pill).
    assert _row(db_path, PAJAMA)['child_name'] == 'Family'


def test_execute_footer_visible(client, admin_key, seeded_db):
    db_path, uid = seeded_db
    client.get(f'/admin/fix-meg-spotcheck?key={admin_key}&execute=1')
    from database import Database
    db = Database(db_path)
    hidden = db.get_hidden_items_for_user_since(uid, '2000-01-01')
    hidden_ids = {e.get('event_id') for e in hidden['events']}
    assert VISIBLE_PACKET_IDS <= hidden_ids


def test_execute_takajo_visiting_rows_survive(client, admin_key, seeded_db):
    """The family's REAL Camp Takajo Visiting Day (different source) MUST NOT be
    hidden — only the ECFS packet source is in scope."""
    db_path, _ = seeded_db
    client.get(f'/admin/fix-meg-spotcheck?key={admin_key}&execute=1')
    vd = _row(db_path, TAKAJO_VISITING)
    assert vd['hidden_at'] is None
    assert vd['child_name'] == 'Family'
    rookie = _row(db_path, 'takajo-rookie')
    assert rookie['hidden_at'] is None


def test_execute_leaves_other_rows_untouched(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    client.get(f'/admin/fix-meg-spotcheck?key={admin_key}&execute=1')
    # Already-hidden packet row keeps its original hidden_at (not re-touched).
    prior = _row(db_path, PACKET_ALREADY_HIDDEN)
    assert prior['hidden_at'] == '2026-06-30 11:04:53'
    # Different source — untouched.
    assert _row(db_path, OTHER_SOURCE_EVENT)['hidden_at'] is None
    # Different user's look-alike packet row — untouched.
    assert _row(db_path, 'other-user-pajama')['hidden_at'] is None


def test_execute_is_idempotent(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    client.get(f'/admin/fix-meg-spotcheck?key={admin_key}&execute=1')
    r = client.get(f'/admin/fix-meg-spotcheck?key={admin_key}&execute=1')
    body = json.loads(r.data)
    # Second run: every packet row is already hidden, so nothing is visible.
    assert body['visible_count'] == 0
    assert body['actioned_count'] == 0
