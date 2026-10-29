"""One-time repair of saved to-do deadlines that carry the event's day.

Every positive case sits beside the nearest case that must stay unchanged.
"""
import datetime as dt
import sqlite3

import pytest

import todo_deadline_cleanup as t

SENT = dt.date(2026, 10, 12)


def _decide(task, cur, ev, body, sent=SENT, title='Halloween party',
            kids=('Charlie Smith',)):
    return t.decide(task, cur, ev, body, sent, event_title=title, kid_names=kids)


# ---- decide: corrections ---------------------------------------------------

def test_rsvp_by_date_beats_party_day():
    d = _decide("RSVP to Charlie's party", '2026-10-31', '2026-10-31',
                'Charlie is turning 8! Please RSVP for the party by October 17 to Dana.')
    assert d['action'] == 'correct' and d['new'] == '2026-10-17'
    assert 'by October 17' in d['quote']


def test_before_is_the_day_before():
    d = _decide('RSVP to the party', '2026-11-08', '2026-11-08',
                'Please RSVP for the party before Oct 14 so we can order cake.')
    assert d['action'] == 'correct' and d['new'] == '2026-10-13'


def test_by_is_the_day_itself_next_to_before():
    d = _decide('RSVP to the party', '2026-11-08', '2026-11-08',
                'Please RSVP for the party by Oct 14 so we can order cake.')
    assert d['new'] == '2026-10-14'


def test_reply_by_weekday_and_date():
    d = _decide('Reply about the pumpkin party', '2026-10-24', '2026-10-24',
                'Reply by Wed Oct 21 if your child will attend the pumpkin party.')
    assert d['action'] == 'correct' and d['new'] == '2026-10-21'


def test_weekday_that_disagrees_with_the_date_is_not_trusted():
    d = _decide('Reply about the pumpkin party', '2026-10-24', '2026-10-24',
                'Reply by Tue Oct 21 if your child will attend the pumpkin party.')
    assert d['action'] == 'no_deadline_stated'


def test_sign_up_by():
    d = _decide('Sign up for conferences', '2026-11-03', '2026-11-03',
                'Sign up by Oct 22 for a conference slot.')
    assert d['action'] == 'correct' and d['new'] == '2026-10-22'


def test_relative_date_resolves_from_sent_day():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Please RSVP for the party by Friday.', sent=dt.date(2026, 10, 12))
    assert d['action'] == 'correct' and d['new'] == '2026-10-16'


def test_no_later_than_and_until_and_deadline():
    for body in ('RSVP for the party no later than October 17.',
                 'RSVP for the party until Oct 17.',
                 'The party RSVP deadline is October 17.',
                 'Party RSVP due Oct 17.'):
        d = _decide('RSVP to the party', '2026-10-31', '2026-10-31', body)
        assert d['action'] == 'correct' and d['new'] == '2026-10-17', body


def test_abbreviated_month_period_does_not_split_the_sentence():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Please RSVP for the party by Oct. 17 to Dana.')
    assert d['new'] == '2026-10-17'


def test_hard_wrapped_sentence():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Please RSVP for the party by\nOct 17 to Dana.')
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
                'Please RSVP for the party by Oct 17. Final party RSVP by Oct 24.')
    assert d['action'] == 'ambiguous'


def test_deadline_after_the_event_is_skipped():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Please RSVP for the party by Nov 3.')
    assert d['action'] == 'skip'


def test_deadline_before_email_was_sent_is_skipped():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Please RSVP for the party by Oct 3.')
    assert d['action'] == 'skip'


def test_already_right():
    d = _decide('RSVP to the party', '2026-10-17 23:59', '2026-10-31',
                'Please RSVP for the party by Oct 17.')
    assert d['action'] == 'already_right'


def test_book_fair_orders_due_is_not_counted():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Book fair orders due Oct 30. Thanks!')
    assert d['action'] == 'no_deadline_stated'
    # and the book-fair sentence cannot make a real RSVP ambiguous
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Book fair orders due Oct 30. Please RSVP for the party by Oct 17.')
    assert d['action'] == 'correct' and d['new'] == '2026-10-17'


def test_a_different_kind_of_ask_does_not_redate_the_todo():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Register for the book fair by Oct 20.')
    assert d['action'] == 'no_deadline_stated'


def test_helpers():
    assert t.is_gmail_id('18f3a9c2b1d4e5f6')
    for bad in ('fwd-123', 'sms-1', 'upload-9', '', None):
        assert not t.is_gmail_id(bad)
    ok = dt.datetime
    assert t.quiet_window_ok(ok(2026, 10, 30, 3, 0))
    assert not t.quiet_window_ok(ok(2026, 10, 30, 1, 59))
    assert not t.quiet_window_ok(ok(2026, 10, 30, 7, 0))
    assert not t.quiet_window_ok(ok(2026, 10, 30, 11, 5))


# ---- decide: the proof must belong to THIS obligation (Astra, finding 2) ---

def test_a_sentence_about_another_event_does_not_date_this_todo():
    body = ('Museum trip Oct 31; please RSVP. '
            'Please RSVP to the school picnic by Oct 17.')
    d = _decide('RSVP to the museum trip', '2026-10-31', '2026-10-31', body,
                title='Museum trip')
    assert d['action'] == 'ambiguous'
    assert d['reason'] == 'sentence_does_not_name_this_event'
    # the nearby case that must still work: the sentence names the museum trip
    body2 = ('Museum trip Oct 31. Please RSVP for the museum trip by Oct 20. '
             'Please RSVP to the school picnic by Oct 17.')
    d = _decide('RSVP to the museum trip', '2026-10-31', '2026-10-31', body2,
                title='Museum trip')
    assert d['action'] == 'correct' and d['new'] == '2026-10-20'
    d = _decide('RSVP to the school picnic', '2026-10-31', '2026-10-31', body2,
                title='School picnic')
    assert d['action'] == 'correct' and d['new'] == '2026-10-17'


def test_a_bare_ask_that_names_no_event_is_not_proof():
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Please RSVP by Oct 17.')
    assert d['action'] == 'ambiguous'


def test_a_question_or_proposal_is_not_a_deadline():
    for body in ('Could we RSVP by Oct 17 for the party instead?',
                 'Can we RSVP for the party by Oct 17?',
                 'How about we RSVP for the party by Oct 17.',
                 'Would it be ok to RSVP for the party by Oct 17.',
                 'Did you RSVP for the party by Oct 17?',
                 'Maybe RSVP for the party by Oct 17.'):
        d = _decide('RSVP to the party', '2026-10-31', '2026-10-31', body)
        assert d['action'] == 'ambiguous' and d['reason'] == 'not_a_statement', body
    d = _decide('RSVP to the party', '2026-10-31', '2026-10-31',
                'Please RSVP for the party by Oct 17.')
    assert d['action'] == 'correct'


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

    def _connection(self):
        import contextlib

        @contextlib.contextmanager
        def cm():
            c = sqlite3.connect(self.path)
            try:
                yield c
                c.commit()
            finally:
                c.close()
        return cm()

    def get_user_children(self, user_id):
        return [{'name': 'Charlie Smith'}]

    def get_week_ahead_events(self, user_id, as_of=None, horizon_days=None):
        """The real query's window and hidden / dismissed filters (the
        roster filter and dedupe are covered against the real Database)."""
        end = (dt.date.fromisoformat(as_of) +
               dt.timedelta(days=(horizon_days or 60) + 1)).isoformat()
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        try:
            rows = c.execute(
                "SELECT * FROM pending_events WHERE user_id = ? AND start_time >= ? "
                "AND start_time < ? AND dismissed_at IS NULL AND hidden_at IS NULL "
                "ORDER BY start_time", (user_id, as_of, end)).fetchall()
            return [dict(r) for r in rows]
        finally:
            c.close()


GOOD = '18f3a9c2b1d4e5f6'


@pytest.fixture
def world(tmp_path):
    path = str(tmp_path / 'w.db')
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE action_items (item_id TEXT PRIMARY KEY, user_id TEXT, task TEXT,
      deadline TEXT, source_email_id TEXT, done INTEGER DEFAULT 0,
      dismissed_at TEXT, hidden_at TEXT, created_at TEXT);
    CREATE TABLE pending_events (event_id TEXT PRIMARY KEY, user_id TEXT, title TEXT,
      start_time TEXT, dismissed_at TEXT, hidden_at TEXT, source_email_id TEXT,
      created_at TEXT);
    CREATE TABLE app_state (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT);
    """)
    ev = [('e1', 'u1', "Charlie's Halloween Party", '2026-10-31 15:00', None, None,
           None, '2026-10-01 08:00:00')]
    c.executemany('INSERT INTO pending_events VALUES (?,?,?,?,?,?,?,?)', ev)
    items = [
        ('a1', 'u1', "RSVP to Charlie's Halloween party", '2026-10-31 23:59', GOOD, 0, None, None, '2026-10-02 08:00:00'),
        ('a2', 'u1', 'RSVP to Halloween party', '2026-10-31', 'fwd-abc', 0, None, None, None),      # non-gmail
        ('a3', 'u1', 'Pay lunch fees', '2026-10-31', '18f3a9c2b1d4e5f7', 0, None, None, None),     # no ask word
        ('a4', 'u1', 'RSVP to Halloween party', '2026-10-31', '18f3a9c2b1d4e5f8', 1, None, None, None),  # done
        ('a5', 'u1', 'RSVP to science fair', '2026-10-31', '18f3a9c2b1d4e5f9', 0, None, None, None),  # no event match
        ('a6', 'u1', 'RSVP to Halloween party', '2026-10-31', '18f3a9c2b1d4e5fa', 0, '2026-10-01', None, None),  # dismissed
    ]
    c.executemany('INSERT INTO action_items VALUES (?,?,?,?,?,?,?,?,?)', items)
    c.commit()
    c.close()
    return path


TODAY = dt.date(2026, 10, 14)
NOW = dt.datetime(2026, 10, 30, 3, 0)
BODY = 'Please RSVP for the Halloween party by October 17.'
PAYLOAD = {'body': BODY, 'internal_date': '2026-10-12T14:00:00Z'}


def _fetcher(payload=None, seen=None):
    def fetch(db_, uid, email, gid):
        if seen is not None:
            seen.append((uid, gid))
        return dict(payload or PAYLOAD), 200
    return fetch


def _scan(world, *, users=None, fetch=None, now=NOW, in_flight=lambda db: (0, ''),
          store=None, db=None, run_id='r1', today=TODAY, **kw):
    db = db or FakeDB(world)
    store = store or FakeStore()
    state = t.run_cleanup(
        db, users or [{'id': 'u1', 'email': 'f@example.com',
                       'timezone': 'America/New_York'}],
        run_id=run_id, store=store, fetch_email=fetch or _fetcher(),
        in_flight=in_flight, now_fn=lambda: now,
        today_fn=lambda tz=None: today, log=lambda *_: None, **kw)
    return db, store, state


def _apply(db, store, run_id='r1', now=NOW, today=TODAY, in_flight=lambda db: (0, '')):
    return t.apply_report(db, store, run_id, in_flight=in_flight,
                          now_fn=lambda: now, today_fn=lambda tz=None: today,
                          log=lambda *_: None)


def _deadline(world, item):
    c = sqlite3.connect(world)
    try:
        return c.execute('SELECT deadline FROM action_items WHERE item_id=?', (item,)).fetchone()[0]
    finally:
        c.close()


def _sql(world, sql, *args):
    c = sqlite3.connect(world)
    try:
        c.execute(sql, args)
        c.commit()
    finally:
        c.close()


def test_candidates_only_the_right_rows(world):
    conn = sqlite3.connect(world)
    cands, counts = t.find_candidates(conn, 'u1', TODAY, ['Charlie Smith'])
    assert [c['item_id'] for c in cands] == ['a1']
    assert cands[0]['event_id'] == 'e1' and cands[0]['event_date'] == '2026-10-31'
    assert counts['non_gmail_source'] == 1 and counts['no_matching_event'] == 1
    cands, _ = t.find_candidates(conn, 'u1', dt.date(2027, 3, 1), [])
    assert cands == []


def test_kid_name_alone_does_not_match_event(world):
    conn = sqlite3.connect(world)
    conn.execute("UPDATE action_items SET task='RSVP for Charlie' WHERE item_id='a1'")
    conn.commit()
    cands, _ = t.find_candidates(conn, 'u1', TODAY, ['Charlie Smith'])
    assert cands == []


def test_event_pairing_needs_two_shared_words_or_one_plus_the_same_email(world):
    conn = sqlite3.connect(world)
    conn.execute("UPDATE action_items SET task='RSVP to the party' WHERE item_id='a1'")
    conn.commit()
    # one shared word ("party"), different/no source email -> not paired
    cands, counts = t.find_candidates(conn, 'u1', TODAY, ['Charlie Smith'])
    assert cands == [] and counts['no_matching_event'] == 2
    # the nearby case that must still pair: one shared word + the same email
    conn.execute("UPDATE pending_events SET source_email_id=? WHERE event_id='e1'", (GOOD,))
    conn.commit()
    cands, _ = t.find_candidates(conn, 'u1', TODAY, ['Charlie Smith'])
    assert [c['item_id'] for c in cands] == ['a1']


def test_two_matching_events_the_same_day_are_ambiguous_and_never_read(world):
    _sql(world, "INSERT INTO pending_events VALUES ('e2','u1','Halloween Party at school',"
                "'2026-10-31 10:00',NULL,NULL,NULL,'2026-10-02 08:00:00')")
    seen = []
    _, _, state = _scan(world, fetch=_fetcher(seen=seen))
    assert seen == []
    assert state['rows'][0]['decision'] == 'ambiguous'
    assert state['rows'][0]['reason'] == 'several_matching_events'


def test_dry_run_reports_and_writes_nothing(world):
    db, store, state = _scan(world)
    assert state['status'] == 'done' and state['families_checked'] == 1
    row = state['rows'][0]
    assert row['decision'] == 'correct'
    assert row['new_deadline'] == '2026-10-17'     # date only, no old clock carried over
    assert _deadline(world, 'a1') == '2026-10-31 23:59'
    assert store.get_json('todo_deadline_cleanup:undo:r1') is None
    assert store.get_json('todo_deadline_cleanup:run:r1')['rows'][0]['quote']


def test_report_has_a_deletion_time_and_quotes_blank_after_it(world):
    _, store, state = _scan(world)
    assert state['expires_at'] == '2026-11-13T03:00:00Z'
    live = t.report_for_view(store, 'r1', NOW + dt.timedelta(days=13))
    assert live['rows'][0]['quote'] and not live.get('expired')
    gone = t.report_for_view(store, 'r1', NOW + dt.timedelta(days=15))
    assert gone['expired'] is True and gone['rows'][0]['quote'] == ''
    # blanked in storage too, and an expired report cannot be applied
    assert store.get_json('todo_deadline_cleanup:run:r1')['rows'][0]['quote'] == ''
    out = _apply(FakeDB(world), store, now=NOW + dt.timedelta(days=15))
    assert out == {'error': 'report_expired'}
    assert _deadline(world, 'a1') == '2026-10-31 23:59'


# ---- finding 1: a past deadline must never hide an unfinished to-do ---------

def test_a_proven_deadline_that_already_passed_is_listed_not_written(world):
    body = 'Please RSVP for the Halloween party by October 13.'
    db, store, state = _scan(world, fetch=_fetcher({**PAYLOAD, 'body': body}))
    row = state['rows'][0]
    assert row['decision'] == 'correct_but_past'
    assert row['new_deadline'] is None and row['proposed_deadline'] == '2026-10-13'
    assert _apply(db, store)['rows'] == []
    assert _deadline(world, 'a1') == '2026-10-31 23:59'


def test_apply_rechecks_that_the_day_is_still_ahead(world):
    db, store, state = _scan(world)          # Oct 17 is ahead on Oct 14
    out = _apply(db, store, today=dt.date(2026, 10, 20))   # but not by apply day
    assert out['rows'][0]['result'] == 'now_past' and out['applied'] == 0
    assert _deadline(world, 'a1') == '2026-10-31 23:59'


def test_the_corrected_todo_stays_in_the_real_open_task_list(tmp_path):
    """Against the real Database and its real open-task query."""
    from database import Database
    db = Database(str(tmp_path / 'real.db'))
    with db._connection() as c:
        c.execute("INSERT INTO pending_events (event_id,user_id,title,start_time) "
                  "VALUES ('e1','u1',\"Charlie's Halloween Party\",'2026-10-31 15:00')")
        c.execute("INSERT INTO action_items (item_id,user_id,task,deadline,source_email_id) "
                  "VALUES ('a1','u1',\"RSVP to Charlie's Halloween party\",'2026-10-31',?)",
                  (GOOD,))
    store = FakeStore()
    day = dt.date(2026, 10, 14)
    assert 'a1' in {r['item_id'] for r in db.get_open_action_items('u1', as_of='2026-10-14')}
    users = [{'id': 'u1', 'email': 'f@example.com', 'timezone': 'America/New_York'}]
    state = t.run_cleanup(db, users, run_id='r1', store=store,
                          fetch_email=_fetcher(), in_flight=lambda d: (0, ''),
                          now_fn=lambda: NOW, today_fn=lambda tz=None: day,
                          log=lambda *_: None)
    assert state['rows'][0]['decision'] == 'correct'
    out = t.apply_report(db, store, 'r1', in_flight=lambda d: (0, ''),
                         now_fn=lambda: NOW, today_fn=lambda tz=None: day,
                         log=lambda *_: None)
    assert out['applied'] == 1
    for as_of in ('2026-10-14', '2026-10-16', '2026-10-17'):
        listed = {r['item_id']: r for r in db.get_open_action_items('u1', as_of=as_of)}
        assert 'a1' in listed, as_of
    assert listed['a1']['deadline'] == '2026-10-17'
    # a to-do whose proven day is already past is the case that would vanish:
    # it is not written, so it stays listed
    with db._connection() as c:
        c.execute("UPDATE action_items SET deadline='2026-10-31' WHERE item_id='a1'")
    state = t.run_cleanup(db, users, run_id='r2', store=store,
                          fetch_email=_fetcher({**PAYLOAD, 'body':
                              'Please RSVP for the Halloween party by October 13.'}),
                          in_flight=lambda d: (0, ''), now_fn=lambda: NOW,
                          today_fn=lambda tz=None: day, log=lambda *_: None)
    assert state['rows'][0]['decision'] == 'correct_but_past'
    t.apply_report(db, store, 'r2', in_flight=lambda d: (0, ''), now_fn=lambda: NOW,
                   today_fn=lambda tz=None: day, log=lambda *_: None)
    assert 'a1' in {r['item_id'] for r in db.get_open_action_items('u1', as_of='2026-10-14')}


# ---- finding 3: no family ever sees another family's email -----------------

def test_two_families_sharing_a_message_id_each_read_their_own_mailbox(world):
    _sql(world, "INSERT INTO pending_events VALUES ('e9','u2',\"Charlie's Halloween Party\","
                "'2026-10-31 15:00',NULL,NULL,NULL,NULL)")
    _sql(world, "INSERT INTO action_items VALUES ('b1','u2',\"RSVP to Charlie's Halloween party\","
                f"'2026-10-31','{GOOD}',0,NULL,NULL,NULL)")
    seen = []

    def fetch(db_, uid, email, gid):
        seen.append((uid, gid))
        day = 'October 17' if uid == 'u1' else 'October 20'
        return {'user_id': uid, 'gmail_id': gid,
                'body': f'Please RSVP for the Halloween party by {day}.',
                'internal_date': '2026-10-12T14:00:00Z'}, 200

    users = [{'id': 'u1', 'email': 'a@x.com', 'timezone': 'America/New_York'},
             {'id': 'u2', 'email': 'b@x.com', 'timezone': 'America/New_York'}]
    _, _, state = _scan(world, users=users, fetch=fetch)
    assert seen == [('u1', GOOD), ('u2', GOOD)]          # two reads, never shared
    by = {r['user_id']: r['new_deadline'] for r in state['rows']}
    assert by == {'u1': '2026-10-17', 'u2': '2026-10-20'}


def test_an_email_that_is_not_this_familys_is_refused(world):
    def fetch(db_, uid, email, gid):
        return {'user_id': 'someone-else', 'gmail_id': gid, 'body': BODY,
                'internal_date': '2026-10-12T14:00:00Z'}, 200
    _, _, state = _scan(world, fetch=fetch)
    assert state['rows'][0]['decision'] == 'skip'
    assert state['rows'][0]['reason'] == 'email_ownership_mismatch'
    assert state['status'] == 'incomplete'


# ---- finding 4: partial sources, newer rows, the family's own clock ---------

def test_a_truncated_email_is_incomplete_not_correct(world):
    _, _, state = _scan(world, fetch=_fetcher({**PAYLOAD, 'body_truncated': True}))
    assert state['rows'][0]['decision'] == 'incomplete_source'
    assert state['rows'][0]['new_deadline'] is None


def test_an_email_with_attachments_is_incomplete_not_correct(world):
    att = [{'filename': 'flyer.pdf', 'mimetype': 'application/pdf', 'size': 9}]
    _, _, state = _scan(world, fetch=_fetcher({**PAYLOAD, 'attachments': att}))
    assert state['rows'][0]['decision'] == 'incomplete_source'
    # and the nearby case: no attachments, not truncated -> correct
    _, _, state = _scan(world, fetch=_fetcher({**PAYLOAD, 'attachments': [],
                                               'body_truncated': False}))
    assert state['rows'][0]['decision'] == 'correct'


def test_the_familys_own_message_is_not_evidence(world):
    _, _, state = _scan(world, fetch=_fetcher({**PAYLOAD, 'from': 'Me <F@Example.com>'}))
    assert state['rows'][0]['reason'] == 'own_message'


def test_a_newer_saved_row_with_a_different_date_needs_review(world):
    _sql(world, "INSERT INTO pending_events VALUES ('e5','u1','Halloween Party moved',"
                "'2026-11-07 15:00',NULL,NULL,NULL,'2026-10-10 09:00:00')")
    _, _, state = _scan(world)
    row = state['rows'][0]
    assert row['decision'] == 'needs_review' and row['new_deadline'] is None
    assert row['conflicts'][0]['date'] == '2026-11-07'
    # nearby: an OLDER row with another date does not block
    _sql(world, "UPDATE pending_events SET created_at='2026-09-01 09:00:00' WHERE event_id='e5'")
    _, _, state = _scan(world, run_id='r2')
    assert state['rows'][0]['decision'] == 'correct'


def test_relative_dates_use_the_familys_own_timezone(world):
    # Mon Oct 12 23:30 Pacific == Tue Oct 13 06:30 UTC == Tue 02:30 Eastern.
    payload = {'body': 'Please RSVP for the Halloween party by tomorrow.',
               'internal_date': '2026-10-13T06:30:00Z'}
    users = [{'id': 'u1', 'email': 'f@x.com', 'timezone': 'America/Los_Angeles'}]
    _, _, state = _scan(world, users=users, fetch=_fetcher(payload),
                         today=dt.date(2026, 10, 12))
    assert state['rows'][0]['new_deadline'] == '2026-10-13'
    assert state['rows'][0]['tz'] == 'America/Los_Angeles'
    users = [{'id': 'u1', 'email': 'f@x.com', 'timezone': 'America/New_York'}]
    _, _, state = _scan(world, users=users, fetch=_fetcher(payload), run_id='r2',
                         today=dt.date(2026, 10, 12))
    assert state['rows'][0]['new_deadline'] == '2026-10-14'
    # a missing / bad zone falls back to Eastern, never crashes
    assert t.family_tz({'timezone': 'Not/AZone'})[0] == 'America/New_York'
    assert t.family_tz({})[0] == 'America/New_York'


# ---- finding 5: apply / undo are compare-and-set ----------------------------

def test_apply_writes_the_reviewed_report_and_undo_restores(world):
    db, store, state = _scan(world)
    assert _deadline(world, 'a1') == '2026-10-31 23:59'      # scan wrote nothing
    out = _apply(db, store)
    assert out['applied'] == 1 and _deadline(world, 'a1') == '2026-10-17'
    undo = store.get_json('todo_deadline_cleanup:undo:r1')
    assert len(undo) == 1
    assert {k: undo[0][k] for k in ('user_id', 'item_id', 'old', 'new', 'state')} == {
        'user_id': 'u1', 'item_id': 'a1', 'old': '2026-10-31 23:59',
        'new': '2026-10-17', 'state': 'applied'}
    assert undo[0]['identity']['task'] == "RSVP to Charlie's Halloween party"
    assert _apply(db, store)['rows'][0]['result'] == 'already_applied'
    dry = t.undo_run(db, store, 'r1', execute=False)
    assert dry['rows'][0]['result'] == 'would_restore'
    assert _deadline(world, 'a1') == '2026-10-17'
    out = t.undo_run(db, store, 'r1', force_undo_unverified=True, execute=True, in_flight=lambda d: (0, ''),
                     now_fn=lambda: NOW, log=lambda *_: None)
    assert out['restored'] == 1 and _deadline(world, 'a1') == '2026-10-31 23:59'
    assert t.undo_run(db, store, 'nope', execute=True)['error']


def test_a_parent_edit_after_the_scan_is_never_overwritten(world):
    db, store, _ = _scan(world)
    _sql(world, "UPDATE action_items SET deadline='2026-10-20' WHERE item_id='a1'")
    out = _apply(db, store)
    assert out['rows'][0]['result'] == 'changed_since_scan'
    assert _deadline(world, 'a1') == '2026-10-20'
    assert not store.get_json('todo_deadline_cleanup:undo:r1')   # nothing to undo


def test_a_finished_dismissed_or_hidden_todo_is_not_written(world):
    for col, val in (('done', 1), ('dismissed_at', '2026-10-13'),
                     ('hidden_at', '2026-10-13')):
        _sql(world, "UPDATE action_items SET done=0, dismissed_at=NULL, hidden_at=NULL "
                    "WHERE item_id='a1'")
        db, store, _ = _scan(world, run_id=f'r-{col}')
        _sql(world, f"UPDATE action_items SET {col}=? WHERE item_id='a1'", val)
        out = _apply(db, store, run_id=f'r-{col}')
        assert out['applied'] == 0, col
        assert _deadline(world, 'a1') == '2026-10-31 23:59'


def test_the_edit_cannot_slip_between_the_check_and_the_write(world):
    """The compare-and-set is ONE statement: a parent edit landing just before
    it wins, and the same edit landing just before an undo wins too."""
    db, store, _ = _scan(world)
    real = db._connection

    def racy():
        _sql(world, "UPDATE action_items SET deadline='2026-10-22' WHERE item_id='a1'")
        return real()
    db._connection = racy
    assert _apply(db, store)['applied'] == 0
    db._connection = real
    assert _deadline(world, 'a1') == '2026-10-22'
    # undo side
    _sql(world, "UPDATE action_items SET deadline='2026-10-31 23:59' WHERE item_id='a1'")
    db, store, _ = _scan(world, run_id='r2')
    assert _apply(db, store, run_id='r2')['applied'] == 1
    db._connection = lambda: (_sql(world, "UPDATE action_items SET deadline='2026-10-25' "
                                          "WHERE item_id='a1'") or real())
    out = t.undo_run(db, store, 'r2', force_undo_unverified=True, execute=True, in_flight=lambda d: (0, ''),
                     now_fn=lambda: NOW, log=lambda *_: None)
    assert out['restored'] == 0 and out['rows'][0]['result'] == 'skipped_changed_since'
    db._connection = real
    assert _deadline(world, 'a1') == '2026-10-25'


def test_apply_needs_a_complete_reviewed_report(world):
    db = FakeDB(world)
    assert _apply(db, FakeStore())['error'] == 'no such run'
    db_, store, state = _scan(world, fetch=lambda *a: ({'error': 'not_found'}, 404))
    assert state['status'] == 'incomplete'
    assert _apply(db_, store)['error'] == 'report_not_complete:incomplete'


def test_apply_and_undo_respect_the_quiet_window_and_letters_in_flight(world):
    db, store, _ = _scan(world)
    out = _apply(db, store, now=dt.datetime(2026, 10, 30, 11, 5))
    assert out['stopped'] == 'outside_quiet_window' and out['applied'] == 0
    out = _apply(db, store, in_flight=lambda d: (1, ''))
    assert out['stopped'] == 'paused_for_letters'
    out = _apply(db, store, in_flight=lambda d: (None, 'boom'))
    assert out['stopped'] == 'paused_for_letters'
    assert _deadline(world, 'a1') == '2026-10-31 23:59'
    assert _apply(db, store)['applied'] == 1
    for kw, why in (({'now_fn': lambda: dt.datetime(2026, 10, 30, 11, 5),
                      'in_flight': lambda d: (0, '')}, 'outside_quiet_window'),
                    ({'now_fn': lambda: NOW, 'in_flight': lambda d: (2, '')},
                     'paused_for_letters')):
        out = t.undo_run(db, store, 'r1', force_undo_unverified=True, execute=True, log=lambda *_: None, **kw)
        assert out['stopped'] == why and out['restored'] == 0
    assert t.undo_run(db, store, 'r1', execute=True)['error'] == 'gate_missing'
    assert _deadline(world, 'a1') == '2026-10-17'


def test_stale_value_check_blocks_the_write(world):
    db = FakeDB(world)
    store = FakeStore()
    row = {'item_id': 'a1', 'old_deadline': '2026-10-30', 'new_deadline': '2026-10-17',
           'identity': {'task': "RSVP to Charlie's Halloween party",
                        'source_email_id': GOOD}}
    assert t._apply(db, store, 'r3', 'u1', row) == 'changed_since_scan'
    assert _deadline(world, 'a1') == '2026-10-31 23:59'
    assert not store.get_json('todo_deadline_cleanup:undo:r3')


# ---- finding 6: an incomplete audit never reads as done ---------------------

def test_a_failed_candidate_read_makes_the_run_incomplete(world):
    class Broken(FakeDB):
        def get_user_children(self, uid):
            if uid == 'u2':
                raise RuntimeError('db down')
            return super().get_user_children(uid)
    users = [{'id': 'u1', 'email': 'a@x.com', 'timezone': 'America/New_York'},
             {'id': 'u2', 'email': 'b@x.com', 'timezone': 'America/New_York'}]
    _, _, state = _scan(world, users=users, db=Broken(world))
    assert state['status'] == 'incomplete'
    assert state['families_checked'] == 1 and state['families_failed'] == 1
    assert state['failed_families'] == [
        {'user_id': 'u2', 'user_email': 'b@x.com',
         'reasons': ['candidates_failed:RuntimeError']}]


def test_an_unreadable_email_makes_the_run_incomplete(world):
    _, _, state = _scan(world, fetch=lambda *a: ({'error': 'not_found'}, 404))
    assert state['status'] == 'incomplete' and state['families_failed'] == 1
    assert state['failed_families'][0]['reasons'] == ['email_unreadable:not_found']
    assert state['rows'][0]['decision'] == 'skip'


def test_a_fetch_that_raises_is_a_failure_not_a_crash(world):
    def fetch(*a):
        raise TimeoutError('slow')
    _, _, state = _scan(world, fetch=fetch)
    assert state['status'] == 'incomplete'
    assert state['failed_families'][0]['reasons'] == ['email_unreadable:fetch_raised:TimeoutError']


def test_a_clean_run_is_done_with_every_family_checked(world):
    _, _, state = _scan(world)
    assert state['status'] == 'done' and state['failed_families'] == []
    assert state['families_checked'] == 1 and state['families_failed'] == 0


# ---- gates before a read ------------------------------------------------------

def test_stops_for_letters_in_flight_before_any_read(world):
    seen = []
    _, _, state = _scan(world, in_flight=lambda db: (1, ''), fetch=_fetcher(seen=seen))
    assert state['status'] == 'paused_for_letters' and seen == []
    _, _, state = _scan(world, in_flight=lambda db: (None, 'boom'), fetch=_fetcher(seen=seen))
    assert state['status'] == 'paused_for_letters' and seen == []


def test_stops_outside_quiet_window_before_any_read(world):
    seen = []
    _, _, state = _scan(world, now=dt.datetime(2026, 10, 30, 11, 5), fetch=_fetcher(seen=seen))
    assert state['status'] == 'outside_quiet_window' and seen == []


def test_read_cap(world):
    seen = []
    _, _, state = _scan(world, max_reads=0, fetch=_fetcher(seen=seen))
    assert state['status'] == 'read_cap_reached' and seen == []


def test_logs_never_carry_email_text(world):
    lines = []
    t.run_cleanup(FakeDB(world), [{'id': 'u1', 'email': 'f@example.com'}], run_id='r5',
                  store=FakeStore(),
                  fetch_email=_fetcher({**PAYLOAD, 'body': BODY + ' SECRETWORDS'}),
                  in_flight=lambda d: (0, ''), now_fn=lambda: NOW,
                  today_fn=lambda tz=None: TODAY,
                  log=lambda *a: lines.append(' '.join(map(str, a))))
    assert lines and not any('SECRETWORDS' in ln or 'RSVP' in ln for ln in lines)


# ---- PR 707 review round 2: four blockers -----------------------------------

def _real_world(tmp_path, event_day='2026-10-31'):
    from database import Database
    db = Database(str(tmp_path / 'real.db'))
    with db._connection() as c:
        c.execute("INSERT INTO pending_events (event_id,user_id,title,start_time) "
                  "VALUES ('e1','u1',\"Charlie's Halloween Party\",?)",
                  (event_day + ' 15:00',))
        c.execute("INSERT INTO action_items (item_id,user_id,task,deadline,source_email_id) "
                  "VALUES ('a1','u1',\"RSVP to Charlie's Halloween party\",?,?)",
                  (event_day, GOOD))
    return db


USERS = [{'id': 'u1', 'email': 'f@example.com', 'timezone': 'America/New_York'}]


def _real_scan(db, store, body, today, run_id='r1', now=NOW):
    return t.run_cleanup(db, USERS, run_id=run_id, store=store,
                         fetch_email=_fetcher({**PAYLOAD, 'body': body}),
                         in_flight=lambda d: (0, ''), now_fn=lambda: now,
                         today_fn=lambda tz=None: today, log=lambda *_: None)


def _real_apply(db, store, today, run_id='r1'):
    return t.apply_report(db, store, run_id, in_flight=lambda d: (0, ''),
                          now_fn=lambda: NOW, today_fn=lambda tz=None: today,
                          log=lambda *_: None)


def _listed(db, as_of):
    return 'a1' in {r['item_id'] for r in db.get_open_action_items('u1', as_of=as_of)}


# -- blocker 1: the repair never makes an unfinished obligation disappear

def test_the_helper_agrees_with_the_real_open_items_query_every_day(tmp_path):
    """The rule is derived from the real query, so walk the real query across
    a month of days for several deadlines and compare."""
    db = _real_world(tmp_path)
    base = dt.date(2026, 10, 20)
    for deadline in (dt.date(2026, 10, 25), dt.date(2026, 10, 29)):
        with db._connection() as c:
            c.execute("UPDATE action_items SET deadline=? WHERE item_id='a1'",
                      (deadline.isoformat(),))
        for n in range(-3, 14):
            as_of = base + dt.timedelta(days=n)
            assert t.kept_by_open_items_query(deadline, as_of) == \
                _listed(db, as_of.isoformat()), (deadline, as_of)


def test_a_corrected_deadline_is_only_written_if_the_query_keeps_it_listed(tmp_path):
    """Astra's repro: an Oct 29 deadline for an Oct 31 party. On Oct 28 it is
    listed Oct 28 and Oct 29 (the next letters), so it is proposed; on the
    deadline day itself the next letter would already drop it: held."""
    db = _real_world(tmp_path)
    store = FakeStore()
    body = 'Please RSVP for the Halloween party by October 29.'
    state = _real_scan(db, store, body, dt.date(2026, 10, 28))
    row = state['rows'][0]
    assert row['decision'] == 'correct' and row['new_deadline'] == '2026-10-29'
    assert row['listed_through'] == '2026-10-29' and row['listing_shortened_days'] == 2
    assert _real_apply(db, store, dt.date(2026, 10, 28))['applied'] == 1
    for as_of in ('2026-10-28', '2026-10-29'):
        assert _listed(db, as_of), as_of          # kept through its deadline
    # existing, documented rule: a past-deadline to-do is not listed
    assert not _listed(db, '2026-10-30')
    # on the deadline day itself, nothing is proposed or written
    with db._connection() as c:
        c.execute("UPDATE action_items SET deadline='2026-10-31' WHERE item_id='a1'")
    state = _real_scan(db, store, body, dt.date(2026, 10, 29), run_id='r2')
    row = state['rows'][0]
    assert row['decision'] == 'correct_but_past' and row['new_deadline'] is None
    assert row['proposed_deadline'] == '2026-10-29'
    assert _real_apply(db, store, dt.date(2026, 10, 29), run_id='r2')['rows'] == []
    assert _listed(db, '2026-10-29') and _listed(db, '2026-10-31')


def test_apply_day_rechecks_the_same_rule(tmp_path):
    db = _real_world(tmp_path)
    store = FakeStore()
    _real_scan(db, store, 'Please RSVP for the Halloween party by October 29.',
               dt.date(2026, 10, 27))
    out = _real_apply(db, store, dt.date(2026, 10, 29))   # scan was fine, apply day is not
    assert out['rows'][0]['result'] == 'now_past' and out['applied'] == 0
    with db._connection() as c:
        assert c.execute("SELECT deadline FROM action_items WHERE item_id='a1'"
                         ).fetchone()[0] == '2026-10-31'


def test_the_repair_never_blanks_a_deadline(world):
    db = FakeDB(world)
    store = FakeStore()
    ident = {'task': "RSVP to Charlie's Halloween party", 'source_email_id': GOOD}
    for new in ('', None, 'soon'):
        row = {'item_id': 'a1', 'old_deadline': '2026-10-31 23:59',
               'new_deadline': new, 'identity': ident}
        assert t._apply(db, store, 'rb', 'u1', row) == 'blank_deadline_refused'
        assert not t._cas_deadline(db, 'u1', 'a1', '2026-10-31 23:59', new, ident)
    assert _deadline(world, 'a1') == '2026-10-31 23:59'
    _, _, state = _scan(world)
    for r in state['rows']:
        assert r['decision'] != 'correct' or t._to_date(r['new_deadline'])


# -- blocker 2: the clause must be about THIS to-do's event, and affirmative

def test_another_events_date_does_not_date_the_museum_trip():
    for body in ('Please RSVP to the museum fundraiser by Nov 3.',
                 'Please RSVP to the museum trip and the museum fundraiser by Nov 3.'):
        d = _decide('RSVP to the museum trip', '2026-11-20', '2026-11-20', body,
                    title='Museum trip')
        assert d['action'] == 'ambiguous', body
        assert d['reason'] in ('names_other_event',
                               'sentence_does_not_name_this_event'), body
    # nearby, still works: the clause names the trip and nothing else
    d = _decide('RSVP to the museum trip', '2026-11-20', '2026-11-20',
                'Please RSVP to the museum trip by Nov 3.', title='Museum trip')
    assert d['action'] == 'correct' and d['new'] == '2026-11-03'
    # the other event's own sentence still dates the other event
    d = _decide('RSVP to the museum fundraiser', '2026-11-20', '2026-11-20',
                'Please RSVP to the museum fundraiser by Nov 3.',
                title='Museum fundraiser')
    assert d['action'] == 'correct'


def test_one_shared_word_is_not_enough():
    d = _decide('RSVP to the museum trip', '2026-11-20', '2026-11-20',
                'Please RSVP for the museum by Nov 3.', title='Museum trip')
    assert d['action'] == 'ambiguous'
    assert d['reason'] == 'sentence_does_not_name_this_event'


def test_two_events_in_one_sentence_use_only_their_own_clause():
    body = 'Please RSVP to the museum trip by Nov 3, and the school picnic by Nov 5.'
    d = _decide('RSVP to the museum trip', '2026-11-20', '2026-11-20', body,
                title='Museum trip')
    assert d['action'] == 'correct' and d['new'] == '2026-11-03'
    # the picnic's clause carries no ask of its own: not proof, so not written
    d = _decide('RSVP to the school picnic', '2026-11-20', '2026-11-20', body,
                title='School picnic')
    assert d['action'] != 'correct'
    d = _decide('RSVP to the school picnic', '2026-11-20', '2026-11-20',
                'Please RSVP to the museum trip by Nov 3, and please RSVP to the '
                'school picnic by Nov 5.', title='School picnic')
    assert d['action'] == 'correct' and d['new'] == '2026-11-05'


def test_a_negated_or_optional_instruction_is_not_a_deadline():
    for body in ('You do not need to RSVP to the museum trip by Nov 3.',
                 "You don't have to RSVP to the museum trip by Nov 3.",
                 'No need to RSVP to the museum trip by Nov 3.',
                 'An RSVP to the museum trip by Nov 3 is not required.',
                 'RSVP to the museum trip by Nov 3 is optional.',
                 'You can no longer RSVP to the museum trip by Nov 3.'):
        d = _decide('RSVP to the museum trip', '2026-11-20', '2026-11-20', body,
                    title='Museum trip')
        assert d['action'] == 'ambiguous' and d['reason'] == 'negated_or_optional', body


def test_a_different_childs_instruction_is_not_this_childs():
    kids = ('Charlie Smith', 'Emma Smith')
    d = _decide("RSVP to Charlie's museum trip", '2026-11-20', '2026-11-20',
                'Emma must RSVP to the museum trip by Nov 3.', title='Museum trip',
                kids=kids)
    assert d['action'] == 'ambiguous' and d['reason'] == 'names_other_child'
    d = _decide("RSVP to Charlie's museum trip", '2026-11-20', '2026-11-20',
                'Charlie must RSVP to the museum trip by Nov 3.', title='Museum trip',
                kids=kids)
    assert d['action'] == 'correct'
    # another family's child (a possessive owner) is another event
    d = _decide("RSVP to Maya's party", '2026-11-20', '2026-11-20',
                "Please RSVP to Zoe's party by Nov 3.", title="Maya's party")
    assert d['action'] == 'ambiguous' and d['reason'] == 'names_other_event'
    d = _decide("RSVP to Maya's party", '2026-11-20', '2026-11-20',
                "Maya is turning 8! Please RSVP to the party by Nov 3.",
                title="Maya's party")
    assert d['action'] == 'correct'


# -- Astra round 3: a withdrawn instruction and the wrong occurrence

def _museum(body, task='RSVP to the museum trip', title='Museum trip', start='',
            ev='2026-11-20'):
    return t.decide(task, ev, ev, body, SENT, event_title=title,
                    kid_names=('Charlie Smith',), event_start=start)


def test_a_withdrawn_or_corrected_instruction_never_supplies_a_deadline():
    for body in ('Ignore the previous instruction to RSVP to the museum trip by November 3.',
                 'Please disregard the earlier message: RSVP to the museum trip by Nov 3.',
                 'Scratch that, RSVP to the museum trip by Nov 3 is not what we meant.',
                 'The deadline to RSVP to the museum trip by Nov 3 was incorrect.',
                 'Correction: RSVP to the museum trip by Nov 3.',
                 'RSVP to the museum trip by Nov 3 has been cancelled.',
                 'Please RSVP to the museum trip by Nov 3, instead of Nov 5.',
                 'The RSVP for the museum trip by Nov 3 has changed.'):
        d = _museum(body)
        assert d['action'] == 'ambiguous', body
        assert d['reason'] == 'withdrawn_or_superseded', (body, d)
    # nearby control: the same instruction, not withdrawn
    d = _museum('Please RSVP to the museum trip by November 3.')
    assert d['action'] == 'correct' and d['new'] == '2026-11-03'


def test_a_later_different_date_after_a_withdrawal_makes_the_email_conflicting():
    for body in (
            'Ignore the previous instruction to RSVP to the museum trip by Nov 3. '
            'Please RSVP to the museum trip by Nov 5.',
            'Please RSVP to the museum trip by Nov 3. '
            'Correction: please RSVP to the museum trip by Nov 5.'):
        d = _museum(body)
        assert d['action'] == 'ambiguous', body
        assert d['reason'] == 'conflicting_dates_in_source', (body, d)
        assert d['days'] == ['2026-11-03', '2026-11-05']
    # a withdrawal about some OTHER event does not poison this one
    d = _museum('Ignore the earlier note about the school picnic RSVP by Oct 20. '
                'Please RSVP to the museum trip by Nov 3.')
    assert d['action'] == 'correct' and d['new'] == '2026-11-03'


def test_a_different_occurrence_does_not_date_this_todo():
    afternoon = 'Please RSVP for the afternoon museum trip by Nov 4.'
    # the to-do's event is the morning one (by its title, or by its start time)
    for kw in ({'title': 'Museum trip (morning)'}, {'start': '2026-11-20 09:00'}):
        d = _museum(afternoon, **kw)
        assert d['action'] == 'ambiguous' and d['reason'] == 'other_occurrence', kw
    # a to-do that itself says "morning" does not take the afternoon clause either
    assert _museum(afternoon, task='RSVP to the morning museum trip')['action'] == 'ambiguous'
    # nearby controls: the matching occurrence is accepted
    d = _museum(afternoon, start='2026-11-20 14:00')
    assert d['action'] == 'correct' and d['new'] == '2026-11-04'
    d = _museum('Please RSVP for the morning museum trip by Nov 4.',
                title='Museum trip (morning)')
    assert d['action'] == 'correct'
    # a clock time, a session, a weekday and an explicit day bind the same way
    for body, kw in (
            ('Please RSVP for the 1:00 PM museum trip by Nov 4.', {'start': '2026-11-20 09:00'}),
            ('Please RSVP for the Group B museum trip by Nov 4.', {'title': 'Museum trip Group A'}),
            ('Please RSVP for the Saturday museum trip by Nov 4.', {}),   # Nov 20 is a Friday
            ('Please RSVP for the Nov 22 museum trip by Nov 4.', {})):
        d = _museum(body, **kw)
        assert d['action'] == 'ambiguous' and d['reason'] == 'other_occurrence', body
    for body, kw in (
            ('Please RSVP for the 9 AM museum trip by Nov 4.', {'start': '2026-11-20 09:00'}),
            ('Please RSVP for the Group B museum trip by Nov 4.', {'title': 'Museum trip Group B'}),
            ('Please RSVP for the Friday museum trip by Nov 4.', {}),
            ('Please RSVP for the Nov 20 museum trip by Nov 4.', {})):
        assert _museum(body, **kw)['action'] == 'correct', body


def test_the_deadlines_own_weekday_or_hour_is_not_an_occurrence():
    d = _museum('Please RSVP for the museum trip by Friday Nov 6 at 5pm.',
                start='2026-11-20 09:00')
    assert d['action'] == 'correct' and d['new'] == '2026-11-06'
    d = _museum('Please RSVP for the museum trip by Monday evening.', start='2026-11-20 09:00')
    assert d['action'] == 'correct'


def test_two_occurrences_in_the_email_and_no_way_to_tie_the_todo_to_one():
    both = ('The museum trip runs in two sessions, morning and afternoon. ')
    # the to-do names no occurrence, the email describes two: not provable
    d = _museum(both + 'Please RSVP for the afternoon museum trip by Nov 4.')
    assert d['action'] == 'ambiguous' and d['reason'] == 'unbound_occurrence'
    # a sibling qualifier on the clause alone cannot be tied either
    for body in ('Please RSVP for the second museum trip by Nov 4.',
                 'Please RSVP for the Group B museum trip by Nov 4.'):
        d = _museum(body)
        assert d['action'] == 'ambiguous' and d['reason'] == 'unbound_occurrence', body
    # nearby controls: the to-do names its occurrence, or the email has one
    d = _museum(both + 'Please RSVP for the morning museum trip by Nov 4.',
                task='RSVP to the morning museum trip')
    assert d['action'] == 'correct' and d['new'] == '2026-11-04'
    d = _museum('The museum trip leaves in the morning. '
                'Please RSVP for the museum trip by Nov 4.')
    assert d['action'] == 'correct'
    d = _museum('Please RSVP for the afternoon museum trip by Nov 4.')
    assert d['action'] == 'correct'


def test_a_time_range_is_one_occurrence_not_two():
    d = _museum('The museum trip is 9 AM - 3 PM. Please RSVP for the museum trip '
                'by Nov 4.', start='2026-11-20 09:00')
    assert d['action'] == 'correct' and d['new'] == '2026-11-04'
    d = _museum('The museum trip is 9 AM - 3 PM. Please RSVP for the 3 PM museum '
                'trip by Nov 4.')
    assert d['action'] == 'ambiguous' and d['reason'] == 'unbound_occurrence'


# -- blocker 3: interruptions never lose the undo record

class FaultyStore(FakeStore):
    """Raises on writes whose key contains `match`: the `nth` one (1-based),
    through the `upto`-th when given (a store that stays down for a while)."""

    def __init__(self, match=None, nth=1, upto=None):
        super().__init__()
        self.match, self.nth, self.hits = match, nth, 0
        self.upto = upto or nth

    def set_json(self, k, v):
        if self.match and self.match in k:
            self.hits += 1
            if self.nth <= self.hits <= self.upto:
                raise RuntimeError('boom')
        super().set_json(k, v)


ORIGINAL = '2026-10-31 23:59'


def _scan_into(world, store):
    _scan(world, store=store)
    return FakeDB(world)


def _undo_and_check(world, db, store):
    out = t.undo_run(db, store, 'r1', force_undo_unverified=True, execute=True, in_flight=lambda d: (0, ''),
                     now_fn=lambda: NOW, log=lambda *_: None)
    assert out['restored'] == 1 and _deadline(world, 'a1') == ORIGINAL, out
    # nothing else about the row changed
    c = sqlite3.connect(world)
    try:
        r = c.execute("SELECT task, source_email_id, done, dismissed_at, hidden_at "
                      "FROM action_items WHERE item_id='a1'").fetchone()
    finally:
        c.close()
    assert r == ("RSVP to Charlie's Halloween party", GOOD, 0, None, None)


def test_interrupted_before_the_row_write_leaves_the_row_alone_and_retries(world):
    store = FaultyStore(match='undo', nth=1)       # the journal cannot be written
    db = _scan_into(world, store)
    out = _apply(db, store)
    assert out['applied'] == 0 and out['stopped'].startswith('journal_failed')
    assert _deadline(world, 'a1') == ORIGINAL       # no journal, no write
    out = _apply(db, store)                         # retry works
    assert out['applied'] == 1 and _deadline(world, 'a1') == '2026-10-17'
    _undo_and_check(world, db, store)


def test_interrupted_after_the_row_write_before_the_journal_is_marked(world):
    store = FaultyStore(match='undo', nth=2)       # 1st = intent, 2nd = 'applied' mark
    db = _scan_into(world, store)
    out = _apply(db, store)
    assert out['applied'] == 1 and _deadline(world, 'a1') == '2026-10-17'
    j = store.get_json('todo_deadline_cleanup:undo:r1')
    assert len(j) == 1 and j[0]['state'] == 'intent' and j[0]['old'] == ORIGINAL
    again = _apply(db, store)                       # the report says applied
    assert again['rows'][0]['result'] == 'already_applied'
    _undo_and_check(world, db, store)


def test_interrupted_after_the_row_write_before_the_report_is_saved(world):
    """Astra's repro: the report save fails, retry used to delete the undo."""
    store = FaultyStore(match='run:', nth=99)
    db = _scan_into(world, store)
    store.hits, store.nth, store.upto = 0, 1, 2     # the store stays down for this apply
    out = _apply(db, store)
    assert out['stopped'].startswith('report_save_failed')
    assert _deadline(world, 'a1') == '2026-10-17'
    before = store.get_json('todo_deadline_cleanup:undo:r1')
    assert len(before) == 1 and before[0]['old'] == ORIGINAL
    again = _apply(db, store)                       # retry: row already holds it
    assert again['recovered'] == 1 and again['applied'] == 0
    after = store.get_json('todo_deadline_cleanup:undo:r1')
    assert len(after) == 1 and after[0]['old'] == ORIGINAL
    assert after[0]['state'] == 'applied'
    assert _apply(db, store)['rows'][0]['result'] == 'already_applied'
    _undo_and_check(world, db, store)


def test_interrupted_after_the_report_is_saved_then_undo(world):
    store = FakeStore()
    db = _scan_into(world, store)
    assert _apply(db, store)['applied'] == 1
    assert _apply(db, store)['applied'] == 0
    _undo_and_check(world, db, store)
    # a second undo is a no-op, never a second write
    out = t.undo_run(db, store, 'r1', force_undo_unverified=True, execute=True, in_flight=lambda d: (0, ''),
                     now_fn=lambda: NOW, log=lambda *_: None)
    assert out['restored'] == 0 and out['rows'][0]['result'] == 'already_restored'


def test_a_retry_never_claims_a_row_it_did_not_write(world):
    """The row holds the new value but no journal entry says we put it there
    (a parent typed the same day): not ours, not recorded, not undone."""
    store = FakeStore()
    db = _scan_into(world, store)
    _sql(world, "UPDATE action_items SET deadline='2026-10-17' WHERE item_id='a1'")
    out = _apply(db, store)
    assert out['applied'] == 0 and out['recovered'] == 0
    assert out['rows'][0]['result'] == 'changed_since_scan'
    assert not store.get_json('todo_deadline_cleanup:undo:r1')


def _edit_before_nth_connection(db, world, sql, nth):
    """Run `sql` just before the db hands out its nth connection."""
    real = db._connection
    calls = {'n': 0}

    def racy():
        calls['n'] += 1
        if calls['n'] == nth:
            _sql(world, sql)
        return real()
    db._connection = racy
    return real


def test_a_cas_lost_to_a_parent_edit_drops_only_its_unapplied_intent(world):
    store = FakeStore()
    db = _scan_into(world, store)
    # connection 1 = the pre-check read, 2 = the write: the edit slips between
    real = _edit_before_nth_connection(
        db, world, "UPDATE action_items SET deadline='2026-10-22' WHERE item_id='a1'", 2)
    out = _apply(db, store)
    db._connection = real
    assert out['applied'] == 0 and out['rows'][0]['result'] == 'changed_since_scan'
    assert _deadline(world, 'a1') == '2026-10-22'
    assert not (store.get_json('todo_deadline_cleanup:undo:r1') or [])


def test_a_parent_typing_the_same_date_between_check_and_write_is_not_ours(world):
    """Astra: the new value being present is not proof this repair wrote it.
    A parent sets exactly the proposed day between the pre-check and the
    write: this repair changes no row, claims nothing, and undo leaves the
    parent's value alone."""
    store = FakeStore()
    db = _scan_into(world, store)
    real = _edit_before_nth_connection(
        db, world, "UPDATE action_items SET deadline='2026-10-17' WHERE item_id='a1'", 2)
    out = _apply(db, store)
    db._connection = real
    assert out['applied'] == 0 and out['recovered'] == 0
    assert out['rows'][0]['result'] == 'changed_since_scan'
    assert _deadline(world, 'a1') == '2026-10-17'
    assert not (store.get_json('todo_deadline_cleanup:undo:r1') or [])
    assert _owner_records(world) == []
    # a retry still does not claim it
    again = _apply(db, store)
    assert again['recovered'] == 0 and again['rows'][0]['result'] == 'changed_since_scan'
    # and an undo (even with a journal entry that says otherwise) leaves it
    store.set_json('todo_deadline_cleanup:undo:r1', [
        {'user_id': 'u1', 'item_id': 'a1', 'old': ORIGINAL, 'new': '2026-10-17',
         'identity': _identity(), 'state': 'applied', 'token': 'forged'}])
    for execute in (False, True):
        out = t.undo_run(db, store, 'r1', force_undo_unverified=True, execute=execute, in_flight=lambda d: (0, ''),
                         now_fn=lambda: NOW, log=lambda *_: None)
        assert out['restored'] == 0
        assert out['rows'][0]['result'] == 'skipped_not_written_by_this_run'
        assert _deadline(world, 'a1') == '2026-10-17'


def _owner_records(world):
    c = sqlite3.connect(world)
    try:
        return c.execute("SELECT key, value FROM app_state WHERE key LIKE "
                         "'todo_deadline_cleanup:own:%'").fetchall()
    finally:
        c.close()


def _identity():
    return {'task': "RSVP to Charlie's Halloween party", 'source_email_id': GOOD}


def test_the_write_and_its_ownership_record_commit_together(world):
    store = FakeStore()
    db = _scan_into(world, store)
    assert _apply(db, store)['applied'] == 1
    recs = _owner_records(world)
    assert len(recs) == 1 and recs[0][0] == 'todo_deadline_cleanup:own:r1:u1:a1'
    import json
    rec = json.loads(recs[0][1])
    j = store.get_json('todo_deadline_cleanup:undo:r1')
    assert rec['token'] == j[0]['token'] and rec['old'] == ORIGINAL
    assert rec['new'] == '2026-10-17'


def test_if_the_ownership_record_cannot_be_written_the_deadline_is_not_either(world):
    store = FakeStore()
    db = _scan_into(world, store)
    _sql(world, "ALTER TABLE app_state RENAME TO app_state_gone")
    out = _apply(db, store)
    assert out['applied'] == 0 and out['stopped'].startswith('journal_failed')
    assert _deadline(world, 'a1') == ORIGINAL          # the UPDATE rolled back too
    _sql(world, "ALTER TABLE app_state_gone RENAME TO app_state")
    out = _apply(db, store)                             # the retry reuses the intent
    assert out['applied'] == 1 and _deadline(world, 'a1') == '2026-10-17'
    assert len(store.get_json('todo_deadline_cleanup:undo:r1')) == 1
    _undo_and_check(world, db, store)


def test_a_committed_write_is_recovered_only_by_its_own_record(world):
    """Report save fails after the write committed: the record makes the retry
    'recovered'. Take the record away and the same state is not ours."""
    store = FaultyStore(match='run:', nth=99)
    db = _scan_into(world, store)
    store.hits, store.nth, store.upto = 0, 1, 2
    out = _apply(db, store)
    assert out['stopped'].startswith('report_save_failed')
    assert len(_owner_records(world)) == 1
    _sql(world, "DELETE FROM app_state")                # no proof it was ours
    again = _apply(db, store)
    assert again['recovered'] == 0
    assert again['rows'][0]['result'] == 'changed_since_scan'
    out = t.undo_run(db, store, 'r1', force_undo_unverified=True, execute=True, in_flight=lambda d: (0, ''),
                     now_fn=lambda: NOW, log=lambda *_: None)
    assert out['restored'] == 0
    assert out['rows'][0]['result'] == 'skipped_not_written_by_this_run'
    assert _deadline(world, 'a1') == '2026-10-17'


def test_undo_consumes_the_ownership_record_in_the_same_transaction(world):
    store = FakeStore()
    db = _scan_into(world, store)
    assert _apply(db, store)['applied'] == 1
    _undo_and_check(world, db, store)
    assert _owner_records(world) == []
    # the parent then types the same day again: a second undo cannot touch it
    _sql(world, "UPDATE action_items SET deadline='2026-10-17' WHERE item_id='a1'")
    out = t.undo_run(db, store, 'r1', force_undo_unverified=True, execute=True, in_flight=lambda d: (0, ''),
                     now_fn=lambda: NOW, log=lambda *_: None)
    assert out['restored'] == 0 and _deadline(world, 'a1') == '2026-10-17'


# -- blocker 4: the reviewed evidence must still be the row that was reviewed

def test_task_text_or_source_changed_after_the_scan_blocks_apply(world):
    for sql in ("UPDATE action_items SET task='RSVP to the pool party' WHERE item_id='a1'",
                "UPDATE action_items SET source_email_id='18f3a9c2b1d4e5ff' WHERE item_id='a1'",
                "UPDATE action_items SET task='RSVP to the pool party', "
                "source_email_id='18f3a9c2b1d4e5ff' WHERE item_id='a1'"):
        _sql(world, "UPDATE action_items SET task=\"RSVP to Charlie's Halloween party\", "
                    f"source_email_id='{GOOD}', deadline='{ORIGINAL}' WHERE item_id='a1'")
        db, store, _ = _scan(world, run_id='rs')
        _sql(world, sql)
        out = _apply(db, store, run_id='rs')
        assert out['applied'] == 0, sql
        assert out['rows'][0]['result'] == 'changed_since_scan', sql
        assert out['rows'][0]['changed'] in ('task', 'source_email_id'), sql
        assert _deadline(world, 'a1') == ORIGINAL


def test_a_changed_row_also_blocks_undo(world):
    store = FakeStore()
    db = _scan_into(world, store)
    assert _apply(db, store)['applied'] == 1
    _sql(world, "UPDATE action_items SET task='Something else entirely' WHERE item_id='a1'")
    out = t.undo_run(db, store, 'r1', force_undo_unverified=True, execute=True, in_flight=lambda d: (0, ''),
                     now_fn=lambda: NOW, log=lambda *_: None)
    assert out['restored'] == 0 and out['rows'][0]['result'] == 'skipped_changed_since'
    assert _deadline(world, 'a1') == '2026-10-17'
    dry = t.undo_run(db, store, 'r1', execute=False)
    assert dry['rows'][0]['result'] == 'skipped_changed_since'


def test_the_report_says_later_emails_were_not_checked(world):
    _, _, state = _scan(world)
    assert state['later_emails_checked'] is False
    assert any('Later emails' in s or 'later emails' in s for s in state['limits'])
    assert 'NOT checked' in state['summary']
    for r in state['rows']:
        assert r['later_updates_checked'] is False
    assert state['rows'][0]['identity']['task'] == "RSVP to Charlie's Halloween party"
    # an early stop still carries the plain sentence
    _, _, stopped = _scan(world, in_flight=lambda d: (1, ''))
    assert 'NOT checked' in stopped['summary']


def test_a_newer_saved_row_from_another_email_is_possibly_superseded(world):
    # dismissed, so it is not a candidate itself; newer than the to-do
    _sql(world, "INSERT INTO action_items VALUES ('b9','u1',\"RSVP to Charlie's Halloween party\","
                "'2026-10-31','18f3a9c2b1d4e600',0,'2026-10-12',NULL,'2026-10-10 09:00:00')")
    _, _, state = _scan(world)
    row = state['rows'][0]
    assert row['decision'] == 'needs_review' and row['reason'] == 'possibly_superseded'
    assert row['new_deadline'] is None and row['proposed_deadline'] == '2026-10-17'
    assert row['possibly_superseded'][0]['id'] == 'b9'
    # nearby that must not block: the same source email, or an older row
    _sql(world, f"UPDATE action_items SET source_email_id='{GOOD}' WHERE item_id='b9'")
    _, _, state = _scan(world, run_id='r2')
    assert state['rows'][0]['decision'] == 'correct'
    _sql(world, "UPDATE action_items SET source_email_id='18f3a9c2b1d4e600', "
                "created_at='2026-09-01 09:00:00' WHERE item_id='b9'")
    _, _, state = _scan(world, run_id='r3')
    assert state['rows'][0]['decision'] == 'correct'



# ---- the event keeps showing after the to-do leaves the list ---------------

def test_a_correction_row_says_its_event_row_exists_and_stays_listed(world):
    _, _, state = _scan(world)
    row = state['rows'][0]
    assert row['decision'] == 'correct' and row['event_id'] == 'e1'
    es = row['event_survives']
    assert es['survives'] is True and es['exists'] is True
    assert es['listed_through'] == '2026-10-31'
    assert any('NOT kept on the to-do list' in s for s in state['limits'])


def test_no_surviving_event_row_holds_the_correction_unwritten(world):
    """The event vanishes between the candidate query and the check: the
    to-do would leave the list after its deadline and nothing would show."""
    def fetch(db_, uid, email, gid):
        _sql(world, "UPDATE pending_events SET hidden_at='2026-10-13' WHERE event_id='e1'")
        return dict(PAYLOAD), 200
    db, store, state = _scan(world, fetch=fetch)
    row = state['rows'][0]
    assert row['decision'] == 'needs_review' and row['reason'] == 'no_event_row_survives'
    assert row['new_deadline'] is None and row['proposed_deadline'] == '2026-10-17'
    assert row['event_survives']['survives'] is False
    assert row['event_survives']['why'] == 'event_dismissed_or_hidden'
    out = _apply(db, store)
    assert out['applied'] == 0 and out['rows'] == []
    assert _deadline(world, 'a1') == ORIGINAL


def test_apply_rechecks_that_the_event_row_is_still_there(world):
    db, store, state = _scan(world)
    assert state['rows'][0]['decision'] == 'correct'
    for sql, why in (("DELETE FROM pending_events WHERE event_id='e1'", 'gone'),
                     ("UPDATE pending_events SET dismissed_at='2026-10-13' WHERE event_id='e1'",
                      'dismissed'),
                     ("UPDATE pending_events SET start_time='2026-10-16 15:00' WHERE event_id='e1'",
                      'moved before the new deadline')):
        _sql(world, "INSERT OR REPLACE INTO pending_events VALUES ('e1','u1',"
                    "\"Charlie's Halloween Party\",'2026-10-31 15:00',NULL,NULL,NULL,"
                    "'2026-10-01 08:00:00')")
        _sql(world, sql)
        out = _apply(db, store)
        assert out['applied'] == 0, why
        assert out['rows'][0]['result'] == 'no_event_row_survives', why
        assert _deadline(world, 'a1') == ORIGINAL


def test_event_survival_helper(world):
    db = FakeDB(world)
    day = dt.date(2026, 10, 17)
    ok = t.event_survival(db, 'u1', 'e1', day)
    assert ok['survives'] and ok['listed_through'] == '2026-10-31'
    assert t.event_survival(db, 'u1', 'nope', day)['why'] == 'event_row_missing'
    assert t.event_survival(db, 'u2', 'e1', day)['why'] == 'event_row_missing'
    assert t.event_survival(db, 'u1', 'e1', dt.date(2026, 11, 2))['why'] == \
        'event_before_new_deadline'


def test_the_scan_binds_the_event_start_time_to_the_clause(world):
    """Through the runner: the stored party starts 3 PM, the email dates the
    morning party."""
    body = 'Please RSVP for the Halloween party in the morning by October 17.'
    _, _, state = _scan(world, fetch=_fetcher({**PAYLOAD, 'body': body}))
    row = state['rows'][0]
    assert row['decision'] == 'ambiguous' and row['reason'] == 'other_occurrence'


# ---- ownership against the real Database (app_state in the same database) ---

def test_ownership_record_lives_in_the_same_database_as_the_deadline(tmp_path):
    from database import Database
    db = Database(str(tmp_path / 'own.db'))
    with db._connection() as c:
        c.execute("INSERT INTO pending_events (event_id,user_id,title,start_time) "
                  "VALUES ('e1','u1',\"Charlie's Halloween Party\",'2026-10-31 15:00')")
        c.execute("INSERT INTO action_items (item_id,user_id,task,deadline,source_email_id) "
                  "VALUES ('a1','u1',\"RSVP to Charlie's Halloween party\",'2026-10-31 23:59',?)",
                  (GOOD,))
    store = FakeStore()
    users = [{'id': 'u1', 'email': 'f@example.com', 'timezone': 'America/New_York'}]
    kw = dict(in_flight=lambda d: (0, ''), now_fn=lambda: NOW, log=lambda *_: None)
    t.run_cleanup(db, users, run_id='r1', store=store, fetch_email=_fetcher(),
                  today_fn=lambda tz=None: TODAY, **kw)
    out = t.apply_report(db, store, 'r1', today_fn=lambda tz=None: TODAY, **kw)
    assert out['applied'] == 1
    key = 'todo_deadline_cleanup:own:r1:u1:a1'
    assert db.get_app_state(key) is not None
    undo = t.undo_run(db, store, 'r1', force_undo_unverified=True, execute=True, **{k: v for k, v in kw.items() if k != 'log'})
    assert undo['restored'] == 1
    assert db.get_app_state(key) is None
    with db._connection() as c:
        assert c.execute("SELECT deadline FROM action_items WHERE item_id='a1'").fetchone()[0] \
            == '2026-10-31 23:59'


# ---- Astra, 7:19am Oct 29: four more holes ---------------------------------

AST_MUSEUM = dict(task='RSVP to the museum trip', cur='2026-11-07', ev='2026-11-07')


def _ast_museum(body, **kw):
    return t.decide(AST_MUSEUM['task'], AST_MUSEUM['cur'], AST_MUSEUM['ev'], body, SENT,
                    event_title='Museum trip', kid_names=('Charlie Smith',), **kw)


def test_a_withdrawal_in_the_next_sentence_holds_the_email():
    for tail in ('Disregard that instruction.', 'That deadline was wrong.',
                 'Never mind.', 'You do not need to do that.',
                 'Ignore the above.', 'Please ignore.',
                 'Bring a lunch. Wear sneakers. Disregard that instruction.'):
        d = _ast_museum('Please RSVP to the museum trip by Nov 3. ' + tail)
        assert d['action'] == 'ambiguous', tail
        assert d['reason'] == 'withdrawn_or_superseded', tail


def test_next_sentences_that_do_not_take_it_back_still_correct():
    for tail in ('', 'Bring a lunch. Wear sneakers.',
                 'The bake sale was cancelled.',          # another event
                 'The picnic was postponed, ignore the picnic reminder.'):
        d = _ast_museum('Please RSVP to the museum trip by Nov 3. ' + tail)
        assert d['action'] == 'correct' and d['new'] == '2026-11-03', tail


def test_a_withdrawal_beyond_the_window_is_not_read():
    body = ('Please RSVP to the museum trip by Nov 3. One. Two. Three. '
            'Disregard that instruction.')
    assert _ast_museum(body)['action'] == 'correct'


def test_the_year_of_the_occurrence_must_match():
    d = _ast_museum('Please RSVP to the museum trip on November 7, 2027 by '
                'November 3, 2026.')
    assert d['action'] == 'ambiguous' and d['reason'] == 'other_occurrence'
    for body in ('Please RSVP to the museum trip on November 7, 2026 by '
                 'November 3, 2026.',
                 'Please RSVP to the museum trip on November 7 by November 3.'):
        d = _ast_museum(body)
        assert d['action'] == 'correct' and d['new'] == '2026-11-03', body


def _ast_real_party_world(tmp_path, party_child):
    from database import Database
    db = Database(str(tmp_path / 'real.db'))
    uid = db.create_user('f@example.com', 'g-party', 'Pat')
    db.add_child(uid, 'Charlie Smith')
    db.add_pending_event('e1', "Charlie's Halloween Party", '2026-10-31 15:00',
                         child_name=party_child, user_id=uid)
    db.add_action_item('a1', "RSVP to Charlie's Halloween party", uid,
                       deadline='2026-10-31 23:59', source_email_id=GOOD)
    return db, uid


def _ast_real_scan(db, uid):
    store = FakeStore()
    t.run_cleanup(db, [{'id': uid, 'email': 'f@example.com',
                        'timezone': 'America/New_York'}],
                  run_id='r1', store=store, fetch_email=_fetcher(),
                  in_flight=lambda d: (0, ''), now_fn=lambda: NOW,
                  today_fn=lambda tz=None: TODAY, log=lambda *_: None)
    return store, store.get_json(t.REPORT_KEY.format(run_id='r1'))['rows'][0]


def _ast_letter_block(db, uid, as_of):
    import oneshot_digest as od
    return od.build_remember_block(db, uid, 'f@example.com', as_of, as_of=as_of)


def test_a_party_labelled_for_a_child_outside_the_roster_is_held(tmp_path):
    db, uid = _ast_real_party_world(tmp_path, 'Zoe Other')
    store, row = _ast_real_scan(db, uid)
    assert row['decision'] == 'needs_review'
    assert row['reason'] == 'event_not_selected_next_letter'
    assert row['proposed_deadline'] == '2026-10-17'
    assert row['event_survives']['survives'] is False
    # the real letter really would drop the party after the deadline
    assert 'Halloween Party' not in _ast_letter_block(db, uid, '2026-10-18')
    out = t.apply_report(db, store, 'r1', in_flight=lambda d: (0, ''),
                         now_fn=lambda: NOW, today_fn=lambda tz=None: TODAY,
                         log=lambda *_: None)
    assert out['applied'] == 0
    with db._connection() as c:
        assert c.execute("SELECT deadline FROM action_items WHERE item_id='a1'"
                         ).fetchone()[0] == '2026-10-31 23:59'
        # and nothing was relabelled or unhidden to make it pass
        assert c.execute("SELECT child_name FROM pending_events WHERE event_id='e1'"
                         ).fetchone()[0] == 'Zoe Other'


def test_the_matching_child_control_is_corrected_and_the_party_stays(tmp_path):
    db, uid = _ast_real_party_world(tmp_path, 'Charlie Smith')
    store, row = _ast_real_scan(db, uid)
    assert row['decision'] == 'correct' and row['new_deadline'] == '2026-10-17'
    assert row['event_survives']['survives'] is True
    assert 'Halloween Party' in _ast_letter_block(db, uid, '2026-10-18')


def test_a_party_hidden_after_the_scan_blocks_apply_through_the_real_query(tmp_path):
    db, uid = _ast_real_party_world(tmp_path, 'Charlie Smith')
    store, row = _ast_real_scan(db, uid)
    assert row['decision'] == 'correct'
    with db._connection() as c:
        c.execute("UPDATE pending_events SET hidden_at='2026-10-13' WHERE event_id='e1'")
    out = t.apply_report(db, store, 'r1', in_flight=lambda d: (0, ''),
                         now_fn=lambda: NOW, today_fn=lambda tz=None: TODAY,
                         log=lambda *_: None)
    assert out['applied'] == 0
    assert out['rows'][0]['result'] == 'no_event_row_survives'


def test_event_survival_selection_failures_fail_closed(world):
    class NoSelect(FakeDB):
        def get_week_ahead_events(self, *a, **k):
            raise RuntimeError('boom')
    es = t.event_survival(NoSelect(world), 'u1', 'e1', dt.date(2026, 10, 17))
    assert es['survives'] is False and es['exists'] is True
    assert es['why'].startswith('selection_unreadable')
    assert t.survival_reason(es).startswith('selection_unreadable')
    assert t.survival_reason({'why': 'event_row_missing'}) == 'no_event_row_survives'
    # the event on the deadline day itself has nothing left to carry
    assert t.event_survival(NoSelect(world), 'u1', 'e1',
                            dt.date(2026, 10, 31))['survives'] is True


def test_undo_refuses_without_the_override_and_a_dry_run_says_so(world):
    db, store, _ = _scan(world)
    _apply(db, store)
    assert _deadline(world, 'a1') == '2026-10-17'
    dry = t.undo_run(db, store, 'r1', execute=False)
    assert dry['rows'][0]['result'] == 'would_restore'
    assert dry['rows'][0]['requires_force_undo_unverified'] is True
    assert 'CANNOT TELL WHO WROTE' in dry['limit']
    out = t.undo_run(db, store, 'r1', execute=True, in_flight=lambda d: (0, ''),
                     now_fn=lambda: NOW, log=lambda *_: None)
    assert out['restored'] == 0 and out['skipped'] == 1
    assert out['rows'][0]['result'] == 'refused_undo_unverified'
    assert _deadline(world, 'a1') == '2026-10-17'


def test_documented_limit_a_later_edit_back_to_the_repair_value_is_not_seen(world):
    """Astra's sequence. Without the override the undo does nothing; with it,
    a person has accepted that undo cannot see the parent's two later edits."""
    db, store, _ = _scan(world)
    _apply(db, store)
    _sql(world, "UPDATE action_items SET deadline='2026-10-22' WHERE item_id='a1'")
    out = t.undo_run(db, store, 'r1', execute=True, in_flight=lambda d: (0, ''),
                     now_fn=lambda: NOW, log=lambda *_: None)
    assert out['restored'] == 0 and _deadline(world, 'a1') == '2026-10-22'
    _sql(world, "UPDATE action_items SET deadline='2026-10-17' WHERE item_id='a1'")
    out = t.undo_run(db, store, 'r1', execute=True, in_flight=lambda d: (0, ''),
                     now_fn=lambda: NOW, log=lambda *_: None)
    assert out['restored'] == 0 and _deadline(world, 'a1') == '2026-10-17'
    assert out['rows'][0]['result'] == 'refused_undo_unverified'
    assert any('force_undo_unverified' in s for s in t.LIMITS)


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
    # applying needs a specific reviewed run, never a fresh scan
    assert c.get('/admin/todo-deadline-cleanup?key=k&user=all&execute=1').status_code == 400
    assert c.get('/admin/todo-deadline-cleanup?key=k&run=nope-123456').status_code == 400
    assert c.get('/admin/todo-deadline-cleanup?key=k&execute=1&run=nope-123456').status_code == 400
