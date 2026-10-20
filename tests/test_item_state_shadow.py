"""Item state shadow runner: read-only, invented data only."""

import sqlite3
from contextlib import contextmanager
from datetime import datetime

import item_state_shadow as shadow

U = 'u-family'


def _track(kind, item_id):
    return (f'<a href="https://dailynest.io/track?kind={kind}&id={item_id}'
            f'&aff=dismiss">x</a>')


def _letter(events=(), actions=()):
    return ('<html>' + ''.join(_track('event', e) for e in events)
            + ''.join(_track('action', a) for a in actions) + '</html>')


class FakeDb:
    def __init__(self):
        self.path = ':memory:'
        self._conn = sqlite3.connect(':memory:')
        self._conn.executescript("""
            CREATE TABLE pending_events (event_id TEXT PRIMARY KEY,
              user_id TEXT, title TEXT, description TEXT, start_time TEXT,
              end_time TEXT, all_day INTEGER DEFAULT 0, child_name TEXT,
              source_email_id TEXT, source_subject TEXT, created_at TEXT,
              dismissed_at TEXT, hidden_at TEXT, household_id TEXT);
            CREATE TABLE action_items (item_id TEXT PRIMARY KEY,
              user_id TEXT, task TEXT, deadline TEXT, child_name TEXT,
              source_email_id TEXT, source_subject TEXT, created_at TEXT,
              done INTEGER DEFAULT 0, done_at TEXT, dismissed_at TEXT,
              hidden_at TEXT, household_id TEXT);
            CREATE TABLE parent_item_decisions (decision_id TEXT,
              user_id TEXT, item_kind TEXT, item_id TEXT,
              scope TEXT DEFAULT 'occurrence', source_email_id TEXT,
              decision_action TEXT, title_normalized TEXT, old_child TEXT,
              new_child TEXT, old_date TEXT, new_date TEXT, created_at TEXT,
              undone_at TEXT);
        """)
        self.history = []
        self.writes = 0

    @contextmanager
    def _connection(self):
        yield self._conn

    def ev(self, eid, title, start, created, **kw):
        cols = dict(event_id=eid, user_id=kw.pop('user_id', U), title=title,
                    start_time=start, created_at=created, **kw)
        self._insert('pending_events', cols)

    def ac(self, aid, task, deadline, created, **kw):
        cols = dict(item_id=aid, user_id=kw.pop('user_id', U), task=task,
                    deadline=deadline, created_at=created, **kw)
        self._insert('action_items', cols)

    def _insert(self, table, cols):
        keys = ','.join(cols)
        qs = ','.join('?' for _ in cols)
        self._conn.execute(f'INSERT INTO {table} ({keys}) VALUES ({qs})',
                           tuple(cols.values()))

    def letter(self, sent_at, events=(), actions=()):
        self.history.append({'sent_at': sent_at,
                             'digest_content': _letter(events, actions)})

    def get_user_digest_history(self, user_id, limit=10):
        return sorted(self.history, key=lambda r: r['sent_at'],
                      reverse=True)[:limit]

    def _one(self, table, key, value):
        cur = self._conn.execute(f'SELECT * FROM {table} WHERE {key} = ?',
                                 (value,))
        row = cur.fetchone()
        return dict(zip([d[0] for d in cur.description], row)) if row else None

    def get_pending_event(self, eid):
        return self._one('pending_events', 'event_id', eid)

    def get_action_item(self, aid):
        return self._one('action_items', 'item_id', aid)

    def get_user_children(self, uid):
        return [{'name': 'Mira'}, {'name': 'Theo'}]


NOW = datetime(2026, 10, 12, 12, 0)


def test_vanished_open_and_held_open():
    db = FakeDb()
    db.ev('e1', 'Harvest Fair', '2026-11-07', '2026-10-01 09:00:00',
          source_email_id='m1')
    db.ev('e2', 'Book fair', '2026-10-20', '2026-10-01 09:00:00',
          source_email_id='m2')
    db.letter('2026-10-10 11:00:00', events=['e1', 'e2'])
    db.letter('2026-10-11 11:00:00', events=['e1'])
    r = shadow.run(db, U, days=7, now=NOW)
    (night,) = r['nights']
    assert {e['title'] for e in night['held_open']} == {'Harvest Fair',
                                                         'Book fair'}
    assert [e['title'] for e in night['vanished_open']] == ['Book fair']
    assert night['returned_wrong'] == []


def test_a_done_task_that_returns_is_flagged():
    db = FakeDb()
    db.ac('a1', 'Return the field trip form', '2026-10-20',
          '2026-10-01 09:00:00', done=1, done_at='2026-10-10 20:00:00',
          source_email_id='m1')
    db.letter('2026-10-10 11:00:00', actions=['a1'])
    db.letter('2026-10-11 11:00:00', actions=['a1'])
    (night,) = shadow.run(db, U, days=7, now=NOW)['nights']
    assert night['returned_wrong'][0]['why'] == 'closed:parent_done'
    assert night['closed_since'][0]['why'] == 'parent_done'
    assert night['vanished_open'] == []


def test_parent_actions_after_the_letter_are_not_applied_early():
    db = FakeDb()
    db.ac('a1', 'Return the field trip form', '2026-10-20',
          '2026-10-01 09:00:00', done=1, done_at='2026-10-11 20:00:00',
          source_email_id='m1')
    db.letter('2026-10-10 11:00:00', actions=['a1'])
    db.letter('2026-10-11 11:00:00', actions=['a1'])
    (night,) = shadow.run(db, U, days=7, now=NOW)['nights']
    assert night['returned_wrong'] == []


def test_an_old_version_and_a_second_row_for_one_item_are_flagged():
    db = FakeDb()
    db.ev('e1', 'Book fair', '2026-10-14', '2026-10-01 09:00:00',
          source_email_id='m1')
    db.ev('e2', 'Book fair moved to Oct 21', '2026-10-21',
          '2026-10-08 09:00:00', source_email_id='m2')
    db.ev('e3', 'Reminder: Book fair', '2026-10-21', '2026-10-09 09:00:00',
          source_email_id='m3')
    db.letter('2026-10-10 11:00:00', events=['e2'])
    db.letter('2026-10-11 11:00:00', events=['e1', 'e2', 'e3'])
    (night,) = shadow.run(db, U, days=7, now=NOW)['nights']
    whys = sorted(e['why'] for e in night['returned_wrong'])
    assert whys == ['old_version:2026-10-14', 'repeat']


def test_another_familys_row_is_never_read():
    db = FakeDb()
    db.ev('e9', 'Someone else', '2026-10-20', '2026-10-01 09:00:00',
          user_id='other')
    db.letter('2026-10-10 11:00:00', events=['e9'])
    db.letter('2026-10-11 11:00:00', events=['e9'])
    r = shadow.run(db, U, days=7, now=NOW)
    assert r['stored_rows'] == {'events': 0, 'actions': 0}
    assert r['nights'][0]['not_in_records'] == 1


def test_runner_writes_nothing():
    db = FakeDb()
    db.ev('e1', 'Harvest Fair', '2026-11-07', '2026-10-01 09:00:00')
    db.letter('2026-10-10 11:00:00', events=['e1'])
    db.letter('2026-10-11 11:00:00', events=['e1'])
    changes = db._conn.total_changes
    shadow.run(db, U, days=7, now=NOW)
    assert db._conn.total_changes == changes


def test_no_send_path_imports_the_shadow_modules():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    for name in ('main.py', 'digest_sender.py', 'oneshot_digest.py',
                 'scheduler.py', 'email_service.py', 'carry_forward.py',
                 'item_identity.py', 'digest_control_rows.py'):
        text = (root / name).read_text()
        assert 'import item_state' not in text, name
        assert 'from item_state' not in text, name


def test_a_fix_it_date_correction_wins_and_an_undone_one_does_not():
    db = FakeDb()
    db.ev('e1', 'Book fair', '2026-10-14', '2026-10-01 09:00:00')
    db.ev('e2', 'Book fair moved to Oct 21', '2026-10-21',
          '2026-10-08 09:00:00')
    db._conn.execute(
        "INSERT INTO parent_item_decisions (decision_id, user_id, item_kind, "
        "item_id, decision_action, new_date, created_at) VALUES ('d1', ?, "
        "'event', 'e1', 'correct', '2026-10-15', '2026-10-02 09:00:00')",
        (U,))
    state = shadow.build_as_of(
        U, shadow._rows(db, 'pending_events', U, '1970'), [], '9999',
        decisions=shadow.parent_decisions(db, U))
    (rec,) = state.records.values()
    assert rec.day() == '2026-10-15'
    db._conn.execute("UPDATE parent_item_decisions SET undone_at = "
                     "'2026-10-03 09:00:00'")
    state = shadow.build_as_of(
        U, shadow._rows(db, 'pending_events', U, '1970'), [], '9999',
        decisions=shadow.parent_decisions(db, U))
    (rec,) = state.records.values()
    assert rec.day() == '2026-10-21'


def test_a_series_wide_fix_is_reported_not_silently_narrowed():
    db = FakeDb()
    db.ev('e1', 'Swim lesson', '2026-10-06', '2026-10-01 09:00:00')
    db._conn.execute(
        "INSERT INTO parent_item_decisions (decision_id, user_id, item_kind, "
        "item_id, scope, decision_action, title_normalized, new_child, "
        "created_at) VALUES ('d1', ?, 'event', 'e1', 'series', 'correct', "
        "'swim lesson', 'Mira', '2026-10-02 09:00:00')", (U,))
    state = shadow.build_as_of(
        U, shadow._rows(db, 'pending_events', U, '1970'), [], '9999',
        decisions=shadow.parent_decisions(db, U))
    assert state.unresolved[-1]['why'] == 'series_decision_applied_to_one_row'


def _decision(db, **cols):
    cols.setdefault('decision_id', 'd1')
    cols.setdefault('user_id', U)
    cols.setdefault('decision_action', 'correct')
    keys = ','.join(cols)
    db._conn.execute(f"INSERT INTO parent_item_decisions ({keys}) VALUES "
                     f"({','.join('?' for _ in cols)})", tuple(cols.values()))


def test_a_kid_only_fix_never_freezes_the_date():
    """Fix It saves both fields; the untouched date is a copy of the old
    one and must not block a later stated move (Astra review, PR 687)."""
    db = FakeDb()
    db.ev('e1', 'Picture day', '2026-10-10', '2026-10-01 09:00:00')
    db.ev('e2', 'Picture day moved to Oct 17', '2026-10-17',
          '2026-10-05 09:00:00')
    _decision(db, item_kind='event', item_id='e1', old_child='',
              new_child='Mira', old_date='2026-10-10',
              new_date='2026-10-10', created_at='2026-10-02 09:00:00')
    state = shadow.build_as_of(
        U, shadow._rows(db, 'pending_events', U, '1970'), [], '9999',
        decisions=shadow.parent_decisions(db, U))
    (rec,) = state.records.values()
    assert rec.day() == '2026-10-17'
    assert rec.kid == 'Mira'


def test_a_fix_that_blanks_the_kid_is_kept():
    db = FakeDb()
    db.ev('e1', 'Picture day', '2026-10-10', '2026-10-01 09:00:00',
          child_name='Theo')
    _decision(db, item_kind='event', item_id='e1', old_child='Theo',
              new_child=None, old_date='2026-10-10', new_date='2026-10-10',
              created_at='2026-10-02 09:00:00')
    state = shadow.build_as_of(
        U, shadow._rows(db, 'pending_events', U, '1970'), [], '9999',
        decisions=shadow.parent_decisions(db, U))
    (rec,) = state.records.values()
    assert rec.kid == '' and rec.parent_corrected.get('kid') == ''


def test_a_later_fix_it_edit_is_not_read_into_an_earlier_letter():
    db = FakeDb()
    db.ev('e1', 'Picture day', '2026-10-20', '2026-10-01 09:00:00',
          child_name='Mira')                        # Mira only after Oct 12
    _decision(db, item_kind='event', item_id='e1', old_child='Theo',
              new_child='Mira', old_date='2026-10-19', new_date='2026-10-20',
              created_at='2026-10-12 09:00:00')
    db.letter('2026-10-10 11:00:00', events=['e1'])
    db.letter('2026-10-11 11:00:00', events=['e1'])
    (night,) = shadow.run(db, U, days=7, now=NOW)['nights']
    (held,) = night['held_open']
    assert (held['kid'], held['day']) == ('Theo', '2026-10-19')


def test_a_done_with_no_time_is_unknown_for_a_past_night():
    db = FakeDb()
    db.ac('a1', 'Return the field trip form', '2026-10-20',
          '2026-10-01 09:00:00', done=1)
    db.letter('2026-10-10 11:00:00', actions=['a1'])
    db.letter('2026-10-11 11:00:00', actions=['a1'])
    (night,) = shadow.run(db, U, days=7, now=NOW)['nights']
    assert night['returned_wrong'] == []
    assert night['unknown_parent_actions'] == 1


def test_letter_times_compare_as_times():
    assert shadow._at_or_before('2026-10-10T11:00:00Z', '2026-10-10 11:30:00')
    assert not shadow._at_or_before('2026-10-10 12:00:00',
                                    '2026-10-10T11:30:00+00:00')
    assert not shadow._at_or_before('', '2026-10-10')


def test_one_build_across_an_hour_boundary_is_one_build():
    events = [{'event_id': 'e1', 'created_at': '2026-10-01 09:59:59'},
              {'event_id': 'e2', 'created_at': '2026-10-01 10:00:01'},
              {'event_id': 'e3', 'created_at': '2026-10-01 10:30:00'}]
    b = shadow.build_batches(events, [])
    assert b['event:e1'] == b['event:e2'] != b['event:e3']


def test_a_newsletter_pair_saved_across_the_hour_stays_two():
    db = FakeDb()
    db.ev('e1', 'Book fair', '2026-10-24', '2026-10-01 09:59:59',
          source_email_id='news')
    db.ev('e2', 'Book fair volunteer shift', '2026-10-24',
          '2026-10-01 10:00:01', source_email_id='news')
    state = shadow.build_as_of(
        U, shadow._rows(db, 'pending_events', U, '1970'), [], '9999')
    assert len(state.records) == 2


def test_a_real_job_id_wins_over_the_save_gap():
    events = [{'event_id': 'e1', 'created_at': '2026-10-01 09:00:00',
               'digest_job_id': 'j7'},
              {'event_id': 'e2', 'created_at': '2026-10-01 09:12:00',
               'digest_job_id': 'j7'}]
    b = shadow.build_batches(events, [])
    assert b['event:e1'] == b['event:e2'] == 'job:j7'


def test_a_newsletter_pair_from_one_job_with_a_long_pause_stays_two():
    rows = [{'event_id': 'e1', 'user_id': U, 'title': 'Book fair',
             'start_time': '2026-10-24', 'source_email_id': 'news',
             'created_at': '2026-10-01 09:00:00', 'digest_job_id': 'j7'},
            {'event_id': 'e2', 'user_id': U,
             'title': 'Book fair volunteer shift', 'start_time': '2026-10-24',
             'source_email_id': 'news', 'created_at': '2026-10-01 09:12:00',
             'digest_job_id': 'j7'}]
    state = shadow.build_as_of(U, rows, [], '9999')
    assert len(state.records) == 2
