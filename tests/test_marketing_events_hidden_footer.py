"""MARKETING_EVENTS_IN_HIDDEN_FOOTER — marketing_sender hides become
recoverable on the EVENT path only.

Measured 2026-08-02: 226 events across 26 users were hidden
hidden_reason='marketing_sender' in 60 days, and ALL of them were excluded from
the Hidden footer (database.get_hidden_items_for_user_since), so the ~12% that
are real (rain-make-up deadlines on paid camp registrations, a birthday party,
camp week starts) had no customer-visible recovery path at all. On the event
path that is a silent loss.

The fix is a SCOPE change to one existing predicate, not a new rule: drop the
exclusion for EVENTS, keep it for ACTIONS. Nothing enters the digest BODY in
either flag state — the footer is a count plus a Review link.

Covers:
1. flag OFF = today's behavior for events AND actions
2. flag ON  = marketing_sender EVENTS surface, marketing_sender ACTIONS do not
3. every other hidden_reason behaves identically in both states
4. dismissed / unhidden rows stay excluded with the flag ON
5. hidden_at DESC ordering is unaffected
6. the footer block's count and the /digest/hidden row cap are unaffected
7. the signed-unhide link works end-to-end on a footer marketing event
8. the flag is registered in web_server._KNOWN_FLAGS
"""
import importlib
import os
import sys
import tempfile
import uuid
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


@pytest.fixture
def db_path(monkeypatch):
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    # Every test states the flag explicitly; never inherit the ambient env.
    monkeypatch.delenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', raising=False)
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


@pytest.fixture
def db(db_path):
    from database import Database
    return Database(db_path)


UID = 'uid-mkt-footer'


def _mk_event(db, title, reason=None, uid=UID, **kw):
    eid = str(uuid.uuid4())
    db.add_pending_event(
        event_id=eid, title=title, start_time=kw.pop('start_time', '2026-08-27'),
        end_time=None, description='', all_day=True,
        child_name=kw.pop('child_name', 'Family'),
        source_email_id=eid, source_subject=kw.pop('source_subject', ''),
        source_sender=kw.pop('source_sender', ''),
        user_id=uid, memory_type='durable', activity_type='sports',
        priority=False,
    )
    if reason:
        assert db.mark_event_hidden(uid, eid, reason) is True
    return eid


def _mk_action(db, task, reason=None, uid=UID):
    aid = str(uuid.uuid4())
    db.add_action_item(
        item_id=aid, task=task, user_id=uid, deadline='2026-08-27',
        urgency='low', child_name='Family', source_email_id=aid,
        source_subject='', item_type='action', activity_type='sports',
        priority=False,
    )
    if reason:
        assert db.mark_action_hidden(uid, aid, reason) is True
    return aid


def _since():
    return (datetime.now() - timedelta(hours=25)).strftime('%Y-%m-%d %H:%M:%S')


def _titles(db):
    out = db.get_hidden_items_for_user_since(UID, _since())
    return {e['title'] for e in out['events']}, {a['task'] for a in out['actions']}


# ----- 1. flag OFF: today's behavior, both paths ------------------

def test_off_marketing_event_stays_out_of_footer(db):
    _mk_event(db, 'Junior Tennis Camp - Rain Make-up Window Ends',
              reason='marketing_sender')
    events, _ = _titles(db)
    assert events == set()


def test_off_marketing_action_stays_out_of_footer(db):
    _mk_action(db, 'Book your 25% off pickup order', reason='marketing_sender')
    _, actions = _titles(db)
    assert actions == set()


def test_off_neither_path_surfaces_marketing(db):
    _mk_event(db, 'AC/DC at MetLife', reason='marketing_sender')
    _mk_action(db, "Shop Dick's weekend sale", reason='marketing_sender')
    assert _titles(db) == (set(), set())


# ----- 2. flag ON: events yes, actions no ------------------------

def test_on_marketing_event_appears_in_footer(db, monkeypatch):
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', '1')
    _mk_event(db, 'Junior Tennis Camp - Rain Make-up Window Ends',
              reason='marketing_sender')
    events, _ = _titles(db)
    assert events == {'Junior Tennis Camp - Rain Make-up Window Ends'}


def test_on_marketing_event_keeps_its_reason_for_the_phrase(db, monkeypatch):
    """The footer's reason phrase ('a promo from X') reads hidden_reason, so it
    has to survive the trip out of the query."""
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', '1')
    _mk_event(db, "Emma's 5th Birthday Pool Party", reason='marketing_sender')
    out = db.get_hidden_items_for_user_since(UID, _since())
    assert out['events'][0]['hidden_reason'] == 'marketing_sender'


def test_on_marketing_action_still_excluded(db, monkeypatch):
    """The founder's asymmetry: to-dos stay filtered tighter than events."""
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', '1')
    _mk_action(db, 'Book your 25% off pickup order', reason='marketing_sender')
    _, actions = _titles(db)
    assert actions == set()


def test_on_mixed_batch_splits_by_kind(db, monkeypatch):
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', '1')
    _mk_event(db, 'Rain Makeup Window End', reason='marketing_sender')
    _mk_action(db, 'Uber Eats promo', reason='marketing_sender')
    events, actions = _titles(db)
    assert events == {'Rain Makeup Window End'}
    assert actions == set()


@pytest.mark.parametrize('raw', ['1', 'true', 'TRUE', 'yes', 'on', 'On'])
def test_flag_truthy_spellings(db, monkeypatch, raw):
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', raw)
    _mk_event(db, 'Rain Makeup Window End', reason='marketing_sender')
    events, _ = _titles(db)
    assert events == {'Rain Makeup Window End'}


@pytest.mark.parametrize('raw', ['', '0', 'false', 'no', 'off', 'maybe'])
def test_flag_offish_spellings_keep_the_exclusion(db, monkeypatch, raw):
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', raw)
    _mk_event(db, 'Rain Makeup Window End', reason='marketing_sender')
    events, _ = _titles(db)
    assert events == set()


# ----- 3. no other hidden_reason changes -------------------------

_OTHER_REASONS = ['grade_mismatch', 'family_noise', 'judge_relevance',
                  'marketing_content', 'legal_boilerplate', 'out_of_season',
                  'editor:duplicate', 'user_undo']


@pytest.mark.parametrize('reason', _OTHER_REASONS)
@pytest.mark.parametrize('flag', ['0', '1'])
def test_other_reasons_identical_in_both_states(db, monkeypatch, reason, flag):
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', flag)
    _mk_event(db, f'Event {reason}', reason=reason)
    _mk_action(db, f'Action {reason}', reason=reason)
    events, actions = _titles(db)
    assert events == {f'Event {reason}'}
    assert actions == {f'Action {reason}'}


def test_visible_rows_never_enter_the_footer_with_flag_on(db, monkeypatch):
    """A row that was never hidden is digest-body content and must stay out of
    the hidden list regardless of the flag."""
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', '1')
    _mk_event(db, 'Back to School Night')
    assert _titles(db) == (set(), set())


# ----- 4. dismissed / unhidden still excluded --------------------

def test_on_dismissed_marketing_event_stays_out(db, monkeypatch):
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', '1')
    eid = _mk_event(db, 'Bonobo at Brooklyn Steel', reason='marketing_sender')
    db.dismiss_event(UID, eid)
    events, _ = _titles(db)
    assert events == set()


def test_on_unhidden_marketing_event_leaves_the_footer(db, monkeypatch):
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', '1')
    eid = _mk_event(db, 'Rain Makeup Window End', reason='marketing_sender')
    assert _titles(db)[0] == {'Rain Makeup Window End'}
    assert db.unhide_event(UID, eid) is True
    assert _titles(db)[0] == set()


def test_on_since_window_still_applies(db, monkeypatch):
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', '1')
    _mk_event(db, 'Rain Makeup Window End', reason='marketing_sender')
    future = (datetime.now() + timedelta(days=2)).strftime('%Y-%m-%d %H:%M:%S')
    assert db.get_hidden_items_for_user_since(UID, future)['events'] == []


def test_on_other_users_rows_not_leaked(db, monkeypatch):
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', '1')
    _mk_event(db, 'Someone Else Camp', reason='marketing_sender',
              uid='uid-other')
    assert _titles(db) == (set(), set())


# ----- 5. ordering -----------------------------------------------

def test_on_ordering_is_still_hidden_at_desc(db, monkeypatch):
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', '1')
    first = _mk_event(db, 'Oldest hide', reason='family_noise')
    mid = _mk_event(db, 'Marketing hide', reason='marketing_sender')
    last = _mk_event(db, 'Newest hide', reason='family_noise')
    # Stamp explicit, ordered hidden_at values so the assertion is not a
    # same-second coin flip.
    stamps = {first: '2026-08-01 08:00:00',
              mid: '2026-08-01 09:00:00',
              last: '2026-08-01 10:00:00'}
    with db._connection() as conn:
        for eid, ts in stamps.items():
            conn.execute('UPDATE pending_events SET hidden_at=? WHERE event_id=?',
                         (ts, eid))
        conn.commit()
    out = db.get_hidden_items_for_user_since(UID, '2026-07-01 00:00:00')
    assert [e['title'] for e in out['events']] == [
        'Newest hide', 'Marketing hide', 'Oldest hide']


# ----- 6. footer block: count only, no body row ------------------

def test_footer_block_counts_the_marketing_event_and_stays_collapsed():
    """The digest BODY gains a number, not a row. The title must not appear."""
    from digest_sender import DigestSender
    s = DigestSender.__new__(DigestSender)
    s.user_id = UID
    s.base_url = 'https://dailynest.io'
    s.db = None
    hidden = {
        'events': [
            {'event_id': 'ev1', 'title': 'Rain Make-up Window Ends',
             'child': 'Family', 'hidden_reason': 'marketing_sender'},
            {'event_id': 'ev2', 'title': 'Back to School Night',
             'child': 'Family', 'hidden_reason': 'family_noise'},
        ],
        'actions': [],
    }
    html = s._v2_render_hidden_items_block(hidden)
    assert 'We hid 2 items' in html
    assert 'Rain Make-up Window Ends' not in html
    assert '/digest/unhide/' not in html


# ----- 7. signed-unhide end-to-end on a footer marketing event ----

@pytest.fixture
def client(db_path, monkeypatch):
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', '1')
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def test_signed_unhide_round_trip_on_a_marketing_event(db, client):
    from digest_sender import signed_unhide_url, verify_unhide_token
    eid = _mk_event(db, 'Half-Day Camp Rain Makeup Window End',
                    reason='marketing_sender')

    # It is in the footer surface, which is the only reason a URL exists.
    assert _titles(db)[0] == {'Half-Day Camp Rain Makeup Window End'}

    url = signed_unhide_url('https://dailynest.io', UID, 'event', eid)
    token = url.rsplit('t=', 1)[1]
    assert verify_unhide_token(UID, 'event', eid, token) is True

    resp = client.get(f'/digest/unhide/event/{eid}?u={UID}&t={token}')
    assert resp.status_code == 200
    assert db.is_event_hidden(eid) is False
    # Recovered: it left the hidden list and is visible state again.
    assert _titles(db)[0] == set()

    # Idempotent — a second tap is still a 200, not a 404.
    assert client.get(
        f'/digest/unhide/event/{eid}?u={UID}&t={token}').status_code == 200


def test_unhide_rejects_a_tampered_token_on_a_marketing_event(db, client):
    eid = _mk_event(db, 'Rain Makeup Window End', reason='marketing_sender')
    resp = client.get(f'/digest/unhide/event/{eid}?u={UID}&t=deadbeef')
    assert resp.status_code == 404
    assert db.is_event_hidden(eid) is True


def test_hidden_review_page_lists_the_marketing_event(db, client):
    from digest_sender import signed_hidden_review_url
    _mk_event(db, 'Tiny Tots rain make-up deadline', reason='marketing_sender')
    url = signed_hidden_review_url('https://dailynest.io', UID)
    resp = client.get(url.replace('https://dailynest.io', ''))
    assert resp.status_code == 200
    assert b'Tiny Tots rain make-up deadline' in resp.data


# ----- 8. registry -----------------------------------------------

def test_flag_is_registered_in_known_flags():
    import web_server
    names = {n for n, _kind, _chain in web_server._KNOWN_FLAGS}
    assert 'MARKETING_EVENTS_IN_HIDDEN_FOOTER' in names


def test_flag_registered_as_default_off_bool():
    import web_server
    row = [r for r in web_server._KNOWN_FLAGS
           if r[0] == 'MARKETING_EVENTS_IN_HIDDEN_FOOTER'][0]
    assert row[1] == 'bool'   # not a kill switch — unset must mean OFF
    assert row[2] is None     # not chained


# ----- fail-open --------------------------------------------------

def test_fragment_helper_fails_open_to_the_exclusion(monkeypatch):
    """If the flag read raises, we keep today's behavior rather than widening
    the footer by accident."""
    import database
    monkeypatch.setattr(
        database, '_marketing_events_in_hidden_footer_enabled',
        lambda: (_ for _ in ()).throw(RuntimeError('boom')))
    frag = database._hidden_footer_marketing_sql('event')
    assert "!= 'marketing_sender'" in frag


def test_fragment_helper_never_widens_actions(monkeypatch):
    import database
    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', '1')
    assert "!= 'marketing_sender'" in database._hidden_footer_marketing_sql('action')
    assert database._hidden_footer_marketing_sql('event') == ''
