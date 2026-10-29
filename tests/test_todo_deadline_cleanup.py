"""One-time repair of saved to-do deadlines that carry the event's day.

Every positive case sits beside the nearest case that must stay unchanged.
"""
import datetime as dt
import sqlite3

import pytest

import todo_deadline_cleanup as t

SENT = dt.date(2026, 10, 12)


def _decide(task, cur, ev, body, sent=SENT):
    return t.decide(task, cur, ev, body, sent)


# ---- decide: corrections ---------------------------------------------------

def test_rsvp_by_date_beats_party_day():
    d = _decide("RSVP to Charlie's party", '2026-10-31', '2026-10-31',
                'Charlie is turning 8! Please RSVP by October 17 to Dana.')
    assert d['action'] == 'correct' and d['new'] == '2026-10-17'
    assert 'RSVP by October 17' in d['quote']


def test_before_is_the_day_before():
    d = _decide('RSVP to the party', '2026-11-08', '2026-11-08',
                'Please RSVP before Oct 14 so we can order cake.')
    assert d['action'] == 'correct' and d['new'] == '2026-10-13'


def test_by_is_the_day_itself_next_to_before():
    d = _decide('RSVP to the party', '2026-11-08', '2026-11-08',
                'Please RSVP by Oct 14 so we can order cake.')
    assert d['new'] == '2026-10-14'


def test_reply_by_weekday_and_date():
    d = _decide('Reply about the pumpkin party', '2026-10-24', '2026-10-24',
                'Reply by Wed Oct 21 if your child will attend.')
    assert d['action'] == 'correct' and d['new'] == '2026-10-21'


def test_weekday_that_disagrees_with_the_date_is_not_trusted():
    d = _decide('Reply about the pumpkin party', '2026-10-24', '2026-10-24',
                'Reply by Tue Oct 21 if your child will attend.')
    assert d['action'] == 'no_deadline_stated'


def test_sign_up_by():
    d = _decide('Sign up for conferences', '2026-11-03', '2026-11-03',
                'Sign up by Oct 22 for a conference slot.')
    assert d['action'] == 'correct' and d['new'] == '2026-10-22'


def test_relative_date_resolves_from_sent_day():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Please RSVP by Friday.', sent=dt.date(2026, 10, 12))
    assert d['action'] == 'correct' and d['new'] == '2026-10-16'


def test_no_later_than_and_until_and_deadline():
    for body in ('RSVP no later than October 17.', 'RSVP until Oct 17.',
                 'The RSVP deadline is October 17.', 'RSVP due Oct 17.'):
        d = _decide('RSVP to the party', '2026-10-31', '2026-10-31', body)
        assert d['action'] == 'correct' and d['new'] == '2026-10-17', body


def test_abbreviated_month_period_does_not_split_the_sentence():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Please RSVP by Oct. 17 to Dana.')
    assert d['new'] == '2026-10-17'


def test_hard_wrapped_sentence():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Please RSVP by\nOct 17 to Dana.')
    assert d['new'] == '2026-10-17'


# ---- decide: must NOT correct ----------------------------------------------

def test_date_only_inside_quoted_reply_is_not_used():
    body = ('Thanks, see you there!\n\nOn Mon, Oct 12, 2026 at 9:00 AM Dana '
            '<d@x.com>\nwrote:\n> Please RSVP by October 17\n')
    assert _decide("RSVP to Charlie's party", '2026-10-31', '2026-10-31',
                   body)['action'] == 'no_deadline_stated'
    body2 = 'Thanks!\n\n> Please RSVP by October 17\n'
    assert _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                   body2)['action'] == 'no_deadline_stated'
    body3 = ('Thanks!\n\n-----Original Message-----\nFrom: Dana\nSent: Mon\n'
             'Please RSVP by October 17')
    assert _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                   body3)['action'] == 'no_deadline_stated'
    body4 = ('Thanks!\n\nFrom: Dana\nSent: Monday, October 12\nSubject: Party\n'
             'Please RSVP by October 17')
    assert _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                   body4)['action'] == 'no_deadline_stated'


def test_event_date_alone_is_not_a_deadline():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Party is Oct 31 at 3pm. Hope you can come!')
    assert d['action'] == 'no_deadline_stated'


def test_two_different_rsvp_by_dates_are_ambiguous():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Please RSVP by Oct 17. Final RSVP by Oct 24.')
    assert d['action'] == 'ambiguous'


def test_deadline_after_the_event_is_skipped():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Please RSVP by Nov 3.')
    assert d['action'] == 'skip'


def test_deadline_before_email_was_sent_is_skipped():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Please RSVP by Oct 3.')
    assert d['action'] == 'skip'


def test_already_right():
    d = _decide('RSVP to the party', '2026-10-17 23:59', '2026-10-31',
                'Please RSVP by Oct 17.')
    assert d['action'] == 'already_right'


def test_book_fair_orders_due_is_not_counted():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Book fair orders due Oct 30. Thanks!')
    assert d['action'] == 'no_deadline_stated'
    # and the book-fair sentence cannot make a real RSVP ambiguous
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Book fair orders due Oct 30. Please RSVP by Oct 17.')
    assert d['action'] == 'correct' and d['new'] == '2026-10-17'


def test_a_different_kind_of_ask_does_not_redate_the_todo():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Register for the book fair by Oct 20.')
    assert d['action'] == 'no_deadline_stated'


def test_helpers():
    assert t.with_clock('2026-10-31 23:59', '2026-10-17') == '2026-10-17 23:59'
    assert t.with_clock('2026-10-31', '2026-10-17') == '2026-10-17'
    assert t.is_gmail_id('18f3a9c2b1d4e5f6')
    for bad in ('fwd-123', 'sms-1', 'upload-9', '', None):
        assert not t.is_gmail_id(bad)
    ok = dt.datetime
    assert t.quiet_window_ok(ok(2026, 10, 30, 3, 0))
    assert not t.quiet_window_ok(ok(2026, 10, 30, 1, 59))
    assert not t.quiet_window_ok(ok(2026, 10, 30, 7, 0))
    assert not t.quiet_window_ok(ok(2026, 10, 30, 11, 5))


# ---- candidates + runner ---------------------------------------------------

class FakeStore:
    def __init__(self):
        self.d = {}

    def get_json(self, k, default=None):
        import json
        return json.loads(self.d[k]) if k in self.d else default

    def set_json(self, k, v):
        import json
        self.d[k] = json.dumps(v, sort_keys=True)


class FakeDB:
    def __init__(self, path):
        self.path = path
        self.writes = []

    def _connection(self):
        import contextlib

        @contextlib.contextmanager
        def cm():
            c = sqlite3.connect(self.path)
            try:
                yield c
            finally:
                c.close()
        return cm()

    def get_user_children(self, user_id):
        return [{'name': 'Charlie Smith'}]

    def update_item_attribution_and_date(self, user_id, kind, item_id, new_date=None):
        assert kind == 'action'
        with self._connection() as c:
            c.execute('UPDATE action_items SET deadline=? WHERE item_id=? AND user_id=?',
                      (new_date, item_id, user_id))
            c.commit()
        self.writes.append((item_id, new_date))
        return True


@pytest.fixture
def world(tmp_path):
    path = str(tmp_path / 'w.db')
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE action_items (item_id TEXT PRIMARY KEY, user_id TEXT, task TEXT,
      deadline TEXT, source_email_id TEXT, done INTEGER DEFAULT 0,
      dismissed_at TEXT, hidden_at TEXT);
    CREATE TABLE pending_events (event_id TEXT PRIMARY KEY, user_id TEXT, title TEXT,
      start_time TEXT, dismissed_at TEXT, hidden_at TEXT);
    """)
    ev = [('e1', 'u1', "Charlie's Halloween Party", '2026-10-31 15:00')]
    c.executemany('INSERT INTO pending_events(event_id,user_id,title,start_time) VALUES (?,?,?,?)', ev)
    items = [
        ('a1', 'u1', "RSVP to Charlie's Halloween party", '2026-10-31 23:59', '18f3a9c2b1d4e5f6', 0, None, None),
        ('a2', 'u1', 'RSVP to Halloween party', '2026-10-31', 'fwd-abc', 0, None, None),      # non-gmail
        ('a3', 'u1', 'Pay lunch fees', '2026-10-31', '18f3a9c2b1d4e5f7', 0, None, None),     # no ask word
        ('a4', 'u1', 'RSVP to Halloween party', '2026-10-31', '18f3a9c2b1d4e5f8', 1, None, None),  # done
        ('a5', 'u1', 'RSVP to science fair', '2026-10-31', '18f3a9c2b1d4e5f9', 0, None, None),  # no event match
        ('a6', 'u1', 'RSVP to Halloween party', '2026-10-31', '18f3a9c2b1d4e5fa', 0, '2026-10-01', None),  # dismissed
    ]
    c.executemany('INSERT INTO action_items VALUES (?,?,?,?,?,?,?,?)', items)
    c.commit()
    c.close()
    return path


TODAY = dt.date(2026, 10, 14)


def test_candidates_only_the_right_rows(world):
    conn = sqlite3.connect(world)
    cands, counts = t.find_candidates(conn, 'u1', TODAY, ['Charlie Smith'])
    assert [c['item_id'] for c in cands] == ['a1']
    assert cands[0]['event_id'] == 'e1' and cands[0]['event_date'] == '2026-10-31'
    assert counts['non_gmail_source'] == 1 and counts['no_matching_event'] == 1
    # outside the 90-day window
    cands, _ = t.find_candidates(conn, 'u1', dt.date(2027, 3, 1), [])
    assert cands == []


def test_kid_name_alone_does_not_match_event(world):
    conn = sqlite3.connect(world)
    conn.execute("UPDATE action_items SET task='RSVP for Charlie' WHERE item_id='a1'")
    conn.commit()
    cands, _ = t.find_candidates(conn, 'u1', TODAY, ['Charlie Smith'])
    assert cands == []


def _runner(world, *, execute, body='Please RSVP by October 17.', now=None,
            in_flight=lambda db: (0, ''), store=None, **kw):
    db = FakeDB(world)
    store = store or FakeStore()
    fetched = []

    def fetch(db_, uid, email, gid):
        fetched.append(gid)
        return {'body': body, 'internal_date': '2026-10-12T14:00:00Z'}, 200

    state = t.run_cleanup(
        db, [{'id': 'u1', 'email': 'f@example.com'}], run_id='r1', execute=execute,
        store=store, fetch_email=fetch, in_flight=in_flight,
        now_fn=lambda: now or dt.datetime(2026, 10, 30, 3, 0),
        today_fn=lambda: TODAY, log=lambda *_: None, **kw)
    return db, store, state, fetched


def _deadline(world, item):
    c = sqlite3.connect(world)
    try:
        return c.execute('SELECT deadline FROM action_items WHERE item_id=?', (item,)).fetchone()[0]
    finally:
        c.close()


def test_dry_run_reports_and_writes_nothing(world):
    db, store, state, fetched = _runner(world, execute=False)
    assert state['status'] == 'done' and fetched == ['18f3a9c2b1d4e5f6']
    row = state['rows'][0]
    assert row['decision'] == 'correct' and row['new_deadline'] == '2026-10-17 23:59'
    assert db.writes == [] and _deadline(world, 'a1') == '2026-10-31 23:59'
    assert store.get_json('todo_deadline_cleanup:undo:r1') is None
    assert store.get_json('todo_deadline_cleanup:run:r1')['rows'][0]['quote']


def test_execute_writes_logs_undo_first_then_undo_restores(world):
    db, store, state, _ = _runner(world, execute=True)
    assert _deadline(world, 'a1') == '2026-10-17 23:59'
    assert state['rows'][0]['applied'] is True
    undo = store.get_json('todo_deadline_cleanup:undo:r1')
    assert undo == [{'user_id': 'u1', 'item_id': 'a1',
                     'old': '2026-10-31 23:59', 'new': '2026-10-17 23:59'}]
    dry = t.undo_run(db, store, 'r1', execute=False)
    assert dry['rows'][0]['result'] == 'would_restore'
    assert _deadline(world, 'a1') == '2026-10-17 23:59'
    out = t.undo_run(db, store, 'r1', execute=True)
    assert out['restored'] == 1 and _deadline(world, 'a1') == '2026-10-31 23:59'
    assert t.undo_run(db, store, 'nope', execute=True)['error']


def test_write_skipped_when_deadline_changed_after_read(world):
    class Racy(FakeDB):
        def get_user_children(self, uid):
            return []

    db = Racy(world)
    store = FakeStore()

    def fetch(db_, uid, email, gid):
        c = sqlite3.connect(world)
        c.execute("UPDATE action_items SET deadline='2026-10-20' WHERE item_id='a1'")
        c.commit()
        c.close()
        return {'body': 'Please RSVP by October 17.',
                'internal_date': '2026-10-12T14:00:00Z'}, 200

    state = t.run_cleanup(db, [{'id': 'u1', 'email': 'f@example.com'}], run_id='r2',
                          execute=True, store=store, fetch_email=fetch,
                          in_flight=lambda d: (0, ''),
                          now_fn=lambda: dt.datetime(2026, 10, 30, 3, 0),
                          today_fn=lambda: dt.date(2026, 10, 14), log=lambda *_: None)
    # the candidate no longer matches the event day, so nothing is even attempted
    assert db.writes == [] and _deadline(world, 'a1') == '2026-10-20'


def test_stale_value_check_blocks_the_write(world):
    db = FakeDB(world)
    store = FakeStore()
    row = {'item_id': 'a1', 'old_deadline': '2026-10-30', 'new_deadline': '2026-10-17'}
    assert t._apply(db, store, 'r3', 'u1', row) == 'changed_since_read'
    assert db.writes == [] and store.get_json('todo_deadline_cleanup:undo:r3') is None


def test_stops_for_letters_in_flight_before_any_read(world):
    _, _, state, fetched = _runner(world, execute=True, in_flight=lambda db: (1, ''))
    assert state['status'] == 'paused_for_letters' and fetched == []
    _, _, state, fetched = _runner(world, execute=True, in_flight=lambda db: (None, 'boom'))
    assert state['status'] == 'paused_for_letters' and fetched == []


def test_stops_outside_quiet_window_before_any_read(world):
    _, _, state, fetched = _runner(world, execute=True, now=dt.datetime(2026, 10, 30, 11, 5))
    assert state['status'] == 'outside_quiet_window' and fetched == []
    assert _deadline(world, 'a1') == '2026-10-31 23:59'


def test_read_cap(world):
    _, _, state, fetched = _runner(world, execute=False, max_reads=0)
    assert state['status'] == 'read_cap_reached' and fetched == []


def test_unreadable_email_is_skipped_not_fatal(world):
    db = FakeDB(world)

    def fetch(*a):
        return {'error': 'not_found'}, 404

    state = t.run_cleanup(db, [{'id': 'u1', 'email': 'f@example.com'}], run_id='r4',
                          execute=True, store=FakeStore(), fetch_email=fetch,
                          in_flight=lambda d: (0, ''),
                          now_fn=lambda: dt.datetime(2026, 10, 30, 3, 0),
                          today_fn=lambda: TODAY, log=lambda *_: None)
    assert state['status'] == 'done' and state['rows'][0]['decision'] == 'skip'
    assert db.writes == []


def test_logs_never_carry_email_text(world):
    lines = []
    db = FakeDB(world)
    t.run_cleanup(db, [{'id': 'u1', 'email': 'f@example.com'}], run_id='r5',
                  execute=True, store=FakeStore(),
                  fetch_email=lambda *a: ({'body': 'Please RSVP by October 17 SECRETWORDS',
                                           'internal_date': '2026-10-12T14:00:00Z'}, 200),
                  in_flight=lambda d: (0, ''),
                  now_fn=lambda: dt.datetime(2026, 10, 30, 3, 0),
                  today_fn=lambda: TODAY, log=lambda *a: lines.append(' '.join(map(str, a))))
    assert lines and not any('SECRETWORDS' in ln or 'RSVP by' in ln for ln in lines)


# ---- the route ---------------------------------------------------------------

def test_route_is_admin_gated_and_validates(monkeypatch, tmp_path):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'r.db'))
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    import web_server
    c = web_server.app.test_client()
    assert c.get('/admin/todo-deadline-cleanup?key=x&user=all').status_code == 404
    monkeypatch.setenv('ADMIN_KEY', 'k')
    assert c.get('/admin/todo-deadline-cleanup?key=bad&user=all').status_code == 404
    assert c.get('/admin/todo-deadline-cleanup?key=k').status_code == 400
    assert c.get('/admin/todo-deadline-cleanup?key=k&user=nobody@example.com').status_code == 404
    assert c.get('/admin/todo-deadline-cleanup?key=k&status=../x').status_code == 400
    assert c.get('/admin/todo-deadline-cleanup?key=k&status=nope-123456').status_code == 404
    assert c.get('/admin/todo-deadline-cleanup?key=k&undo=nope-123456&execute=1').status_code == 404
