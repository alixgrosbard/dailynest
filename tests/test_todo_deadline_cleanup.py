"""One-time repair of saved to-do deadlines that carry the event's day.

Every positive case sits beside the nearest case that must stay unchanged.
"""
import datetime as dt
import sqlite3

import pytest

import todo_deadline_cleanup as t

SENT = dt.date(2026, 10, 12)


def _decide(task, cur, ev, body, sent=SENT, title='Halloween party'):
    return t.decide(task, cur, ev, body, sent, event_title=title)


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
    assert undo == [{'user_id': 'u1', 'item_id': 'a1',
                     'old': '2026-10-31 23:59', 'new': '2026-10-17'}]
    assert _apply(db, store)['rows'][0]['result'] == 'already_applied'
    dry = t.undo_run(db, store, 'r1', execute=False)
    assert dry['rows'][0]['result'] == 'would_restore'
    assert _deadline(world, 'a1') == '2026-10-17'
    out = t.undo_run(db, store, 'r1', execute=True, in_flight=lambda d: (0, ''),
                     now_fn=lambda: NOW, log=lambda *_: None)
    assert out['restored'] == 1 and _deadline(world, 'a1') == '2026-10-31 23:59'
    assert t.undo_run(db, store, 'nope', execute=True)['error']


def test_a_parent_edit_after_the_scan_is_never_overwritten(world):
    db, store, _ = _scan(world)
    _sql(world, "UPDATE action_items SET deadline='2026-10-20' WHERE item_id='a1'")
    out = _apply(db, store)
    assert out['rows'][0]['result'] == 'changed_since_read'
    assert _deadline(world, 'a1') == '2026-10-20'
    assert store.get_json('todo_deadline_cleanup:undo:r1') == []   # nothing to undo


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
    out = t.undo_run(db, store, 'r2', execute=True, in_flight=lambda d: (0, ''),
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
        out = t.undo_run(db, store, 'r1', execute=True, log=lambda *_: None, **kw)
        assert out['stopped'] == why and out['restored'] == 0
    assert t.undo_run(db, store, 'r1', execute=True)['error'] == 'gate_missing'
    assert _deadline(world, 'a1') == '2026-10-17'


def test_stale_value_check_blocks_the_write(world):
    db = FakeDB(world)
    store = FakeStore()
    row = {'item_id': 'a1', 'old_deadline': '2026-10-30', 'new_deadline': '2026-10-17'}
    assert t._apply(db, store, 'r3', 'u1', row) == 'changed_since_read'
    assert _deadline(world, 'a1') == '2026-10-31 23:59'
    assert store.get_json('todo_deadline_cleanup:undo:r3') == []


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
