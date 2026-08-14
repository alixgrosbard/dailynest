"""retro_cleanup — retroactive hide of the 2026-08-12 spend-cap outage junk.

Pins the house rules: dry-run by default (writes nothing, reports correctly);
execute hides exactly the junk, recoverably, with the reason split
('retro_junk' regex vs 'retro_unproven' floor+window); dismissed and
already-hidden rows are never touched; an old user's pre-outage rows are
never touched; rescan deletes only the windowed processed_emails rows; and
the junk regexes match every incident title while a battery of REAL kid
titles stays clean.
"""
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import retro_cleanup


# Clock-independent window: the "outage" starts 2 days before the test runs.
NOW = datetime.utcnow()
SINCE = (NOW - timedelta(days=2)).strftime('%Y-%m-%dT%H:%M:%S')

IN_WINDOW = (NOW - timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
PRE_OUTAGE = (NOW - timedelta(days=5)).strftime('%Y-%m-%d %H:%M:%S')
RECENT_USER_CREATED = (NOW - timedelta(weeks=2)).strftime('%Y-%m-%d %H:%M:%S')
OLD_USER_CREATED = (NOW - timedelta(weeks=10)).strftime('%Y-%m-%d %H:%M:%S')

UID_RECENT = 'uid-recent'
UID_OLD = 'uid-old'


@pytest.fixture
def db_path():
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


@pytest.fixture
def db(db_path):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO users (id, email, google_id, created_at) VALUES (?,?,?,?)",
            (UID_RECENT, 'recent@x.com', 'g-recent', RECENT_USER_CREATED))
        cur.execute(
            "INSERT INTO users (id, email, google_id, created_at) VALUES (?,?,?,?)",
            (UID_OLD, 'old@x.com', 'g-old', OLD_USER_CREATED))

        def ev(eid, uid, title, created, **kw):
            cur.execute(
                """INSERT INTO pending_events
                   (event_id, user_id, title, start_time, created_at,
                    dismissed_at, hidden_at, hidden_reason)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (eid, uid, title, '2099-01-01 00:00:00', created,
                 kw.get('dismissed_at'), kw.get('hidden_at'),
                 kw.get('hidden_reason')))

        def act(aid, uid, task, created, **kw):
            cur.execute(
                """INSERT INTO action_items
                   (item_id, user_id, task, created_at,
                    dismissed_at, hidden_at, hidden_reason)
                   VALUES (?,?,?,?,?,?,?)""",
                (aid, uid, task, created,
                 kw.get('dismissed_at'), kw.get('hidden_at'),
                 kw.get('hidden_reason')))

        # --- recent user (cohort a: whole account in scope) ---
        # Junk BEFORE the outage: still hidden (regex path, cohort a).
        ev('e-r-junk-pre', UID_RECENT, 'Your U-Haul Quote', PRE_OUTAGE)
        # Real kid items, in and out of the window: always kept.
        act('a-r-real-win', UID_RECENT,
            'Pay Camp Wildwood remaining balance', IN_WINDOW)
        ev('e-r-real-pre', UID_RECENT, 'First day of track', PRE_OUTAGE)

        # --- old user (cohort b: only outage-window rows in scope) ---
        # Junk IN the window: hidden.
        ev('e-o-junk-win', UID_OLD,
           'Jason, your daily digest has arrived', IN_WINDOW)
        # Junk BEFORE the window: NOT selected, never touched.
        ev('e-o-junk-pre', UID_OLD,
           'Anthropic slips an invisible signature into Claude', PRE_OUTAGE)
        # Real kid item in the window: kept.
        act('a-o-real-win', UID_OLD, 'Emmie has Tie-dye Day today', IN_WINDOW)
        # Dismissed junk in the window: never touched (user's choice wins).
        act('a-o-dismissed', UID_OLD, 'Flash sale ends tonight', IN_WINDOW,
            dismissed_at='2026-08-13 00:00:00')
        # Already-hidden junk in the window: excluded, reason preserved.
        ev('e-o-hidden', UID_OLD, '50% off sitewide', IN_WINDOW,
           hidden_at='2026-08-13 00:00:00', hidden_reason='marketing_sender')
        # Single-Fwd forwarded newsletter: KEPT by regex judgment (junk only
        # via the unproven+window path, which is off without the floor).
        ev('e-o-fwd', UID_OLD,
           'Fwd: Troop 216 Cary Newsletter for Rob Morrow', IN_WINDOW)

        # processed_emails: one in-window + one pre-window per user.
        for uid, email_id, processed in (
            (UID_RECENT, 'pe-r-win', IN_WINDOW),
            (UID_RECENT, 'pe-r-pre', PRE_OUTAGE),
            (UID_OLD, 'pe-o-win', IN_WINDOW),
            (UID_OLD, 'pe-o-pre', PRE_OUTAGE),
        ):
            cur.execute(
                """INSERT INTO processed_emails
                   (email_id, user_id, subject, sender, processed_at)
                   VALUES (?,?,?,?,?)""",
                (email_id, uid, 's', 'sender@x.com', processed))
        conn.commit()
    return db


def _row(db, table, idcol, idval):
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            f"SELECT * FROM {table} WHERE {idcol} = ?", (idval,)).fetchone()
    return dict(r) if r else None


def _processed_ids(db):
    with db._connection() as conn:
        return {r[0] for r in conn.execute(
            "SELECT email_id FROM processed_emails").fetchall()}


# ----- dry run -----

def test_dry_run_hides_nothing_but_reports(db):
    report = retro_cleanup.run(db, execute=False, weeks=4, since_iso=SINCE)
    assert report['dry_run'] is True
    # Exactly the two regex-junk rows in scope.
    assert report['would_hide'] == {'retro_junk': 2, 'retro_unproven': 0, 'retro_adult': 0}
    assert report['hidden'] == {'retro_junk': 0, 'retro_unproven': 0, 'retro_adult': 0}
    assert report['per_user'] == {'recent@x.com': 1, 'old@x.com': 1}
    assert sorted(report['sample_titles']) == sorted([
        'Your U-Haul Quote', 'Jason, your daily digest has arrived'])
    # In scope: 3 recent-user rows + 3 selectable old-user windowed rows
    # (dismissed / hidden windowed rows are excluded by selection).
    assert report['examined'] == 6
    # Nothing moved.
    for table, idcol, idval in (
        ('pending_events', 'event_id', 'e-r-junk-pre'),
        ('pending_events', 'event_id', 'e-o-junk-win'),
    ):
        assert _row(db, table, idcol, idval)['hidden_at'] is None
    assert len(_processed_ids(db)) == 4


def test_dry_run_with_rescan_flag_deletes_nothing(db):
    report = retro_cleanup.run(db, execute=False, weeks=4, since_iso=SINCE,
                               rescan=True)
    assert report['rescan']['deleted_processed_emails'] == 0
    assert len(_processed_ids(db)) == 4


# ----- execute -----

def test_execute_hides_exactly_the_junk(db):
    report = retro_cleanup.run(db, execute=True, weeks=4, since_iso=SINCE)
    assert report['dry_run'] is False
    assert report['hidden'] == {'retro_junk': 2, 'retro_unproven': 0, 'retro_adult': 0}
    assert report['refused'] == 0

    # The two junk rows are recoverably hidden with the right reason.
    r1 = _row(db, 'pending_events', 'event_id', 'e-r-junk-pre')
    assert r1['hidden_at'] is not None and r1['hidden_reason'] == 'retro_junk'
    r2 = _row(db, 'pending_events', 'event_id', 'e-o-junk-win')
    assert r2['hidden_at'] is not None and r2['hidden_reason'] == 'retro_junk'

    # Old user's PRE-outage junk: untouched (out of scope for cohort b).
    r3 = _row(db, 'pending_events', 'event_id', 'e-o-junk-pre')
    assert r3['hidden_at'] is None

    # Dismissed row: untouched.
    r4 = _row(db, 'action_items', 'item_id', 'a-o-dismissed')
    assert r4['hidden_at'] is None

    # Already-hidden row: reason preserved (never re-stamped).
    r5 = _row(db, 'pending_events', 'event_id', 'e-o-hidden')
    assert r5['hidden_reason'] == 'marketing_sender'

    # Real kid items + the single-Fwd newsletter: all kept.
    for table, idcol, idval in (
        ('action_items', 'item_id', 'a-r-real-win'),
        ('pending_events', 'event_id', 'e-r-real-pre'),
        ('action_items', 'item_id', 'a-o-real-win'),
        ('pending_events', 'event_id', 'e-o-fwd'),
    ):
        assert _row(db, table, idcol, idval)['hidden_at'] is None

    # rescan not requested: dedupe rows intact.
    assert len(_processed_ids(db)) == 4


def test_execute_is_idempotent_on_second_run(db):
    retro_cleanup.run(db, execute=True, weeks=4, since_iso=SINCE)
    first = _row(db, 'pending_events', 'event_id', 'e-o-junk-win')
    report2 = retro_cleanup.run(db, execute=True, weeks=4, since_iso=SINCE)
    # Second pass selects nothing new (hidden rows are excluded), so a
    # double boot-task restart is harmless.
    assert report2['would_hide'] == {'retro_junk': 0, 'retro_unproven': 0, 'retro_adult': 0}
    second = _row(db, 'pending_events', 'event_id', 'e-o-junk-win')
    assert second['hidden_at'] == first['hidden_at']


# ----- rescan -----

def test_rescan_deletes_only_windowed_processed_emails(db):
    report = retro_cleanup.run(db, execute=True, weeks=4, since_iso=SINCE,
                               rescan=True)
    assert report['rescan']['deleted_processed_emails'] == 2
    remaining = _processed_ids(db)
    assert remaining == {'pe-r-pre', 'pe-o-pre'}


def test_rescan_scoped_to_one_user(db):
    report = retro_cleanup.run(db, execute=True, weeks=4, since_iso=SINCE,
                               rescan=True, only_user_id=UID_OLD)
    assert report['rescan']['deleted_processed_emails'] == 1
    assert _processed_ids(db) == {'pe-r-win', 'pe-r-pre', 'pe-o-pre'}


# ----- provenance floor (unproven + window path) -----

class _StubFloor:
    """Everything is unproven — worst case for the floor path."""
    @staticmethod
    def build_vocab(db, user_id):
        return {'kids': []}

    @staticmethod
    def is_proven(row, vocab):
        return False


def test_floor_hides_unproven_only_in_window(db, monkeypatch):
    monkeypatch.setattr(retro_cleanup, '_provenance_floor', _StubFloor)
    report = retro_cleanup.run(db, execute=True, weeks=4, since_iso=SINCE)
    # Regex junk unchanged; the three real/fwd IN-WINDOW rows now go via
    # the floor. The recent user's PRE-outage real row must stay kept —
    # the floor alone never hides pre-outage rows.
    assert report['hidden']['retro_junk'] == 2
    assert report['hidden']['retro_unproven'] == 3
    kept = _row(db, 'pending_events', 'event_id', 'e-r-real-pre')
    assert kept['hidden_at'] is None
    hid = _row(db, 'action_items', 'item_id', 'a-o-real-win')
    assert hid['hidden_reason'] == 'retro_unproven'


def test_floor_absent_means_regex_only(monkeypatch):
    # provenance_floor may not exist in a given worktree/deploy; the guard
    # import leaves it None and the unproven path is off entirely.
    monkeypatch.setattr(retro_cleanup, '_provenance_floor', None)
    row = {'title': 'Some unprovable thing', '_in_outage_window': True}
    assert retro_cleanup.judge(row, {'kids': []}) == ('keep', None)


def test_real_floor_integration(db):
    # The REAL provenance_floor module (landed 2026-08-14): a registered
    # kid's name proves an item; an unconnected forwarded newsletter in the
    # outage window is unproven -> 'retro_unproven'. Requires a non-empty
    # vocabulary — so seed a child for the old user.
    if retro_cleanup._provenance_floor is None:
        pytest.skip('provenance_floor not present in this worktree')
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO children (id, user_id, name, school) VALUES (?,?,?,?)",
            ('c-1', UID_OLD, 'Emmie', 'Wildwood'))
        conn.commit()
    report = retro_cleanup.run(db, execute=True, weeks=4, since_iso=SINCE,
                               only_user_id=UID_OLD)
    assert report['floor_available'] is True
    assert report['hidden'] == {'retro_junk': 1, 'retro_unproven': 1, 'retro_adult': 0}
    # Kid-named item proven and kept; the unconnected Fwd: newsletter hidden
    # via the unproven+window path (never by regex).
    assert _row(db, 'action_items', 'item_id', 'a-o-real-win')['hidden_at'] is None
    assert _row(db, 'pending_events', 'event_id', 'e-o-fwd')['hidden_reason'] == 'retro_unproven'
    # Pre-outage row still untouched: the floor alone never reaches it.
    assert _row(db, 'pending_events', 'event_id', 'e-o-junk-pre')['hidden_at'] is None


def test_empty_vocab_disables_floor(db):
    # A profile-less account (no kids / camps / watched senders) must never
    # be floor-hidden: _build_vocab returns None and the floor stays off.
    if retro_cleanup._provenance_floor is None:
        pytest.skip('provenance_floor not present in this worktree')
    assert retro_cleanup._build_vocab(db, UID_OLD) is None
    report = retro_cleanup.run(db, execute=False, weeks=4, since_iso=SINCE)
    assert report['would_hide']['retro_unproven'] == 0


def test_floor_failure_fails_open(db, monkeypatch):
    class _BrokenFloor:
        @staticmethod
        def build_vocab(db, user_id):
            return {'kids': []}

        @staticmethod
        def is_proven(row, vocab):
            raise RuntimeError('boom')

    monkeypatch.setattr(retro_cleanup, '_provenance_floor', _BrokenFloor)
    row = {'title': 'Emmie has Tie-dye Day today', '_in_outage_window': True}
    assert retro_cleanup.judge(row, {'kids': []}) == ('keep', None)


# ----- user scoping -----

def test_only_user_id_scopes_selection(db):
    report = retro_cleanup.run(db, execute=False, weeks=4, since_iso=SINCE,
                               only_user_id=UID_OLD)
    assert report['per_user'] == {'old@x.com': 1}
    assert report['would_hide']['retro_junk'] == 1


# ----- admin endpoint -----

@pytest.fixture
def client(db, db_path, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('DATABASE_PATH', db_path)
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def test_route_404_without_key(client):
    assert client.get('/admin/retro-cleanup').status_code == 404


def test_route_404_wrong_key(client):
    assert client.get('/admin/retro-cleanup?key=wrong').status_code == 404


def test_route_dry_run_default(client, db):
    r = client.get(
        f'/admin/retro-cleanup?key=test-admin-key-only&since={SINCE}')
    assert r.status_code == 200
    body = r.get_json()
    assert body['dry_run'] is True
    assert body['would_hide']['retro_junk'] == 2
    assert _row(db, 'pending_events', 'event_id', 'e-o-junk-win')['hidden_at'] is None


def test_route_execute_scoped_to_one_user(client, db):
    r = client.get(
        f'/admin/retro-cleanup?key=test-admin-key-only&since={SINCE}'
        '&user=old@x.com&execute=1')
    assert r.status_code == 200
    body = r.get_json()
    assert body['hidden']['retro_junk'] == 1
    assert _row(db, 'pending_events', 'event_id', 'e-o-junk-win')['hidden_reason'] == 'retro_junk'
    # The other user's junk untouched (scoped).
    assert _row(db, 'pending_events', 'event_id', 'e-r-junk-pre')['hidden_at'] is None


def test_route_bad_since_400(client):
    r = client.get('/admin/retro-cleanup?key=test-admin-key-only&since=nonsense')
    assert r.status_code == 400


def test_route_unknown_user_404(client):
    r = client.get('/admin/retro-cleanup?key=test-admin-key-only&user=nobody@x.com')
    assert r.status_code == 404


# ----- junk regex battery -----

INCIDENT_TITLES = [
    'Your U-Haul Quote',
    'Jason, your daily digest has arrived',
    'Anthropic slips an invisible signature into Claude',
    "Every S.F. worker's salary",
    'Fwd: Fwd: soccer schedule',
    'Flash Sale ends at midnight',
    '30% off everything this weekend',
    'Free shipping on orders over $50',
    'Click unsubscribe to stop these emails',
]

REAL_KID_TITLES = [
    'Emmie has Tie-dye Day today',
    'First day of track',
    '5th Grade Football Practice',
    'Pay Camp Wildwood remaining balance',
    # Forwarded newsletters can be real: junk only via unproven+window,
    # never by regex.
    'Fwd: Troop 216 Cary Newsletter for Rob Morrow',
    'Spring Concert at the auditorium',
    'Sign the field trip permission slip',
    'Picture day is Thursday',
    'Swim lesson moved to 4pm',
    'RSVP for the class party',
    'Bring sunscreen and a hat for field day',
    'Parent-teacher conferences open for signup',
]


@pytest.mark.parametrize('title', INCIDENT_TITLES)
def test_incident_titles_match_junk_regex(title):
    assert any(rx.search(title) for rx in retro_cleanup.JUNK_TITLE_RES), title


@pytest.mark.parametrize('title', REAL_KID_TITLES)
def test_real_kid_titles_never_match(title):
    assert not any(rx.search(title) for rx in retro_cleanup.JUNK_TITLE_RES), title
