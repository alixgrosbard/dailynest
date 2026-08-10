"""Offline tests for the delivered side of the real-digest grader.

No Resend, no Gmail, no Anthropic, no prod DB. The Resend fetch is injected;
the DB is a real sqlite Database on a temp file so the raw SQL in
resend_grader is genuinely exercised (a FakeDB would let a column typo pass).

All fixtures are SYNTHETIC: no real subjects, no real addresses, no real kids.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import resend_grader as rg


USER = 'user-1'


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def db(temp_db):
    return temp_db


def add_digest(db, sent_at, content='<p>Body</p>', resend_id='re_1',
               subject='Your day', user_id=USER):
    with db._connection() as conn:
        cur = conn.execute(
            "INSERT INTO digest_history (user_id, sent_at, email_count, "
            "items_extracted, digest_content, resend_message_id, subject) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, sent_at, 3, 2, content, resend_id, subject))
        return cur.lastrowid


def add_hidden_event(db, title, start_time, hidden_at, kid='Robin',
                     reason='family_noise', user_id=USER, eid=None):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO pending_events (event_id, user_id, title, "
            "start_time, child_name, hidden_at, hidden_reason) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (eid or f'ev-{title}-{hidden_at}', user_id, title, start_time,
             kid, hidden_at, reason))


def add_hidden_action(db, task, deadline, hidden_at, kid='Robin',
                      reason='judge_relevance', user_id=USER, iid=None):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO action_items (item_id, user_id, task, deadline, "
            "child_name, hidden_at, hidden_reason) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (iid or f'ac-{task}-{hidden_at}', user_id, task, deadline, kid,
             hidden_at, reason))


def html_with_footer(lead):
    """A digest shaped like the real one: the footer is a single <p> with an
    inline <a>, and the apostrophe arrives HTML-escaped exactly as _esc emits
    it."""
    return (
        '<html><head><style>p{color:red}</style></head><body>'
        '<div><h2>Today</h2></div>'
        '<div><p>Swim practice</p><p>4:00 pm at the pool</p></div>'
        f'<div style="margin:28px 0 8px 0;"><p style="font-size:13px;">'
        f'{lead} <a href="https://example.test/h">Take a look &rarr;</a>'
        f'</p></div>'
        '</body></html>')


# ---------------------------------------------------------------------------
# (1) window query
# ---------------------------------------------------------------------------

def test_digest_rows_respect_the_window_and_the_user(db):
    add_digest(db, '2026-08-02 23:10:00', resend_id='before')
    a = add_digest(db, '2026-08-03 11:00:00', resend_id='in-a')
    b = add_digest(db, '2026-08-05 11:00:00', resend_id='in-b')
    add_digest(db, '2026-08-06 11:00:00', resend_id='after')
    add_digest(db, '2026-08-04 11:00:00', resend_id='other-user',
               user_id='user-2')

    rows = rg._digest_rows_in_window(db, USER, '2026-08-03', '2026-08-06')

    assert [r['id'] for r in rows] == [a, b]
    assert [r['resend_message_id'] for r in rows] == ['in-a', 'in-b']
    assert rows[0]['subject'] == 'Your day'


def test_the_two_day_lag_is_what_admits_the_trailing_digests(db):
    """The whole point of the widened digest window: mail on the last day of a
    [08-03, 08-06) source window is digested 08-06 or 08-07. A matched window
    would miss both."""
    add_digest(db, '2026-08-05 11:00:00', resend_id='in-window')
    add_digest(db, '2026-08-06 11:00:00', resend_id='next-morning')
    add_digest(db, '2026-08-07 11:00:00', resend_id='caught-up')
    add_digest(db, '2026-08-08 11:00:00', resend_id='too-late')

    matched = rg._digest_rows_in_window(db, USER, '2026-08-03', '2026-08-06')
    assert [r['resend_message_id'] for r in matched] == ['in-window']

    widened = rg._digest_rows_in_window(
        db, USER, '2026-08-03', rg._shift_days('2026-08-06',
                                               rg.DIGEST_LAG_DAYS))
    assert [r['resend_message_id'] for r in widened] == [
        'in-window', 'next-morning', 'caught-up']


def test_build_delivered_corpus_applies_the_lag_itself(db):
    add_digest(db, '2026-08-07 11:00:00', resend_id='trailing')
    out = rg.build_delivered_corpus(
        db, USER, '2026-08-03', '2026-08-06',
        fetch_resend_fn=lambda mid: '<p>Trailing</p>')
    assert out['digests_examined'] == 1
    assert out['window']['digest_end_exclusive'] == '2026-08-08'
    assert out['window']['end_exclusive'] == '2026-08-06'


# ---------------------------------------------------------------------------
# (2) fetch + fallback + missing
# ---------------------------------------------------------------------------

def test_resend_fetch_success_is_the_delivered_source():
    html, source = rg._fetch_delivered_html(
        're_abc', '<p>stored</p>', fetch_resend_fn=lambda mid: '<p>live</p>')
    assert (html, source) == ('<p>live</p>', 'resend')


def test_resend_retries_once_before_giving_up():
    calls = []

    def flaky(mid):
        calls.append(mid)
        return None if len(calls) == 1 else '<p>live</p>'

    html, source = rg._fetch_delivered_html('re_abc', '<p>stored</p>',
                                            fetch_resend_fn=flaky)
    assert (html, source) == ('<p>live</p>', 'resend')
    assert len(calls) == 2


def test_resend_failure_falls_back_to_stored_content():
    calls = []

    def dead(mid):
        calls.append(mid)
        return None

    html, source = rg._fetch_delivered_html('re_abc', '<p>stored</p>',
                                            fetch_resend_fn=dead)
    assert (html, source) == ('<p>stored</p>', 'stored_fallback')
    assert len(calls) == rg.RESEND_FETCH_ATTEMPTS


class _Resp:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


def test_default_fetch_hits_the_right_url_with_a_bearer_header(monkeypatch):
    import requests
    seen = {}

    def fake_get(url, headers=None, timeout=None):
        seen.update(url=url, headers=headers, timeout=timeout)
        return _Resp(200, {'html': '<p>delivered</p>'})

    monkeypatch.setenv('RESEND_API_KEY', 'test-key')
    monkeypatch.setattr(requests, 'get', fake_get)

    assert rg._default_resend_fetch('re_abc') == '<p>delivered</p>'
    assert seen['url'] == 'https://api.resend.com/emails/re_abc'
    assert seen['headers'] == {'Authorization': 'Bearer test-key'}
    assert seen['timeout'] == rg.RESEND_FETCH_TIMEOUT_S


def test_default_fetch_returns_none_on_non_200_and_on_a_raise(monkeypatch):
    import requests
    monkeypatch.setenv('RESEND_API_KEY', 'test-key')

    monkeypatch.setattr(requests, 'get',
                        lambda *a, **k: _Resp(404, {'name': 'not_found'}))
    assert rg._default_resend_fetch('re_abc') is None

    def boom(*a, **k):
        raise RuntimeError('connection reset')

    monkeypatch.setattr(requests, 'get', boom)
    assert rg._default_resend_fetch('re_abc') is None


def test_default_fetch_without_an_api_key_does_not_call_out(monkeypatch):
    import requests
    calls = []
    monkeypatch.delenv('RESEND_API_KEY', raising=False)
    monkeypatch.setattr(requests, 'get',
                        lambda *a, **k: calls.append(a) or _Resp())
    assert rg._default_resend_fetch('re_abc') is None
    assert calls == []


def test_a_raising_fetch_is_a_failure_not_a_crash():
    def boom(mid):
        raise RuntimeError('network')

    html, source = rg._fetch_delivered_html('re_abc', '<p>stored</p>',
                                            fetch_resend_fn=boom)
    assert (html, source) == ('<p>stored</p>', 'stored_fallback')


def test_no_message_id_goes_straight_to_stored_without_calling_resend():
    calls = []
    html, source = rg._fetch_delivered_html(
        None, '<p>stored</p>', fetch_resend_fn=lambda mid: calls.append(mid))
    assert (html, source) == ('<p>stored</p>', 'stored_fallback')
    assert calls == []


def test_both_empty_is_missing_not_silently_dropped():
    html, source = rg._fetch_delivered_html(
        're_abc', '   ', fetch_resend_fn=lambda mid: None)
    assert (html, source) == ('', 'missing')


def test_missing_digest_marks_the_whole_corpus_degraded_and_names_it(db):
    ok_id = add_digest(db, '2026-08-03 11:00:00', content='<p>Fine</p>',
                       resend_id='re_ok')
    bad_id = add_digest(db, '2026-08-04 11:00:00', content='',
                        resend_id=None)

    out = rg.build_delivered_corpus(db, USER, '2026-08-03', '2026-08-05',
                                    fetch_resend_fn=lambda mid: None)

    assert out['degraded'] is True
    assert [d['digest_history_id'] for d in out['degraded_digests']] == [bad_id]
    sources = {b['digest_history_id']: b['source'] for b in out['blocks']}
    assert sources == {ok_id: 'stored_fallback', bad_id: 'missing'}
    assert out['digests_examined'] == 2
    assert out['digests_resend_ok'] == 0
    assert out['digests_fallback_used'] == 1


def test_clean_corpus_is_not_degraded(db):
    add_digest(db, '2026-08-03 11:00:00')
    out = rg.build_delivered_corpus(db, USER, '2026-08-03', '2026-08-05',
                                    fetch_resend_fn=lambda mid: '<p>x</p>')
    assert out['degraded'] is False
    assert out['degraded_digests'] == []
    assert out['digests_resend_ok'] == 1


# ---------------------------------------------------------------------------
# (3) html -> text + footer parsing
# ---------------------------------------------------------------------------

def test_script_and_style_are_dropped_and_blocks_become_lines():
    html = ('<html><head><style>p{color:red}</style>'
            '<script>var x = 1;</script></head><body>'
            '<div><p>Swim practice</p><p>4:00 pm<br>at the pool</p></div>'
            '<ul><li>Bring goggles</li><li>Bring a towel</li></ul>'
            '</body></html>')
    text, footer = rg._html_to_text(html)
    assert text.split('\n') == ['Swim practice', '4:00 pm', 'at the pool',
                                'Bring goggles', 'Bring a towel']
    assert 'color:red' not in text
    assert 'var x' not in text
    assert footer is None


def test_footer_count_form_survives_verbatim_and_parses():
    html = html_with_footer(
        "Left out: 3 items we didn&#x27;t think belonged.")
    text, footer = rg._html_to_text(html)
    assert footer == 3
    assert "Left out: 3 items we didn't think belonged." in text
    # one logical line, the inline link included
    line = [l for l in text.split('\n') if l.startswith('Left out:')][0]
    assert line == ("Left out: 3 items we didn't think belonged. "
                    "Take a look →")


def test_footer_singular_count_form_parses():
    html = html_with_footer(
        "Left out: 1 item we didn&#x27;t think belonged.")
    text, footer = rg._html_to_text(html)
    assert footer == 1


def test_footer_single_named_form_has_no_number_and_counts_as_one():
    """digest_sender only reaches the named phrasing inside an `if n == 1`
    branch, so the absence of a number means exactly one hidden item, not an
    unknown count."""
    html = html_with_footer("Left out: a promo from the swim club.")
    text, footer = rg._html_to_text(html)
    assert footer == 1
    assert 'Left out: a promo from the swim club.' in text


def test_footer_legacy_we_hid_form_parses():
    html = html_with_footer(
        "We hid 2 items we didn&#x27;t think belonged in your digest.")
    text, footer = rg._html_to_text(html)
    assert footer == 2
    assert ("We hid 2 items we didn't think belonged in your digest."
            in text)


def test_no_footer_is_none_not_zero():
    """None means 'nothing was hidden and no footer rendered'. Zero would be a
    claim the footer made, and it never makes one."""
    text, footer = rg._html_to_text('<p>Swim practice</p>')
    assert footer is None


def test_empty_html_is_empty_text():
    assert rg._html_to_text('') == ('', None)
    assert rg._html_to_text(None) == ('', None)


# ---------------------------------------------------------------------------
# (4) hidden items
# ---------------------------------------------------------------------------

def test_hidden_items_span_both_tables_with_full_shape(db):
    add_hidden_event(db, 'Gala dinner', '2026-08-10 19:00',
                     '2026-08-04 11:00:00', kid='Family',
                     reason='family_noise')
    add_hidden_action(db, 'Buy raffle tickets', '2026-08-09',
                      '2026-08-04 11:05:00', kid='Robin',
                      reason='judge_relevance')

    out = rg._hidden_items_in_window(db, USER, '2026-08-03', '2026-08-05')

    assert out == [
        {'kind': 'event', 'title_or_task': 'Gala dinner',
         'date_or_deadline': '2026-08-10 19:00', 'kid': 'Family',
         'hidden_reason': 'family_noise',
         'hidden_at': '2026-08-04 11:00:00'},
        {'kind': 'action', 'title_or_task': 'Buy raffle tickets',
         'date_or_deadline': '2026-08-09', 'kid': 'Robin',
         'hidden_reason': 'judge_relevance',
         'hidden_at': '2026-08-04 11:05:00'},
    ]


def test_hidden_items_use_the_same_two_day_trailing_window(db):
    add_hidden_event(db, 'Too early', '2026-08-10', '2026-08-02 11:00:00')
    add_hidden_event(db, 'In window', '2026-08-10', '2026-08-04 11:00:00')
    add_hidden_action(db, 'Next morning', '2026-08-10', '2026-08-06 11:00:00')
    add_hidden_action(db, 'Caught up', '2026-08-10', '2026-08-07 11:00:00')
    add_hidden_event(db, 'Too late', '2026-08-10', '2026-08-08 11:00:00')

    out = rg._hidden_items_in_window(db, USER, '2026-08-03', '2026-08-06')
    assert [h['title_or_task'] for h in out] == [
        'In window', 'Next morning', 'Caught up']


def test_visible_rows_are_not_hidden_items(db):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO pending_events (event_id, user_id, title, "
            "start_time, child_name) VALUES ('ev-vis', ?, 'Swim', "
            "'2026-08-04 16:00', 'Robin')", (USER,))
    add_hidden_event(db, 'Gala', '2026-08-10', '2026-08-04 11:00:00')

    out = rg._hidden_items_in_window(db, USER, '2026-08-03', '2026-08-06')
    assert [h['title_or_task'] for h in out] == ['Gala']


def test_a_dismissed_hide_is_not_in_the_tray(db):
    """She dismissed it, so it is not sitting there waiting to be recovered.
    Production's own footer query excludes it; crediting it as DEMOTED_TO_TRAY
    would pay half a mark for something she can no longer get back."""
    add_hidden_event(db, 'Still there', '2026-08-10', '2026-08-04 11:00:00')
    add_hidden_event(db, 'Dismissed', '2026-08-10', '2026-08-04 11:00:00',
                     eid='ev-dismissed')
    add_hidden_action(db, 'Dismissed task', '2026-08-10',
                      '2026-08-04 11:00:00', iid='ac-dismissed')
    with db._connection() as conn:
        conn.execute("UPDATE pending_events SET dismissed_at = ? "
                     "WHERE event_id = 'ev-dismissed'",
                     ('2026-08-05 09:00:00',))
        conn.execute("UPDATE action_items SET dismissed_at = ? "
                     "WHERE item_id = 'ac-dismissed'",
                     ('2026-08-05 09:00:00',))

    out = rg._hidden_items_in_window(db, USER, '2026-08-03', '2026-08-06')
    assert [h['title_or_task'] for h in out] == ['Still there']


def test_a_marketing_sender_hidden_action_is_a_silent_drop_not_a_tray_item(db):
    """It never reaches the footer or the review page in production, so for the
    parent it is unrecoverable. Handing it to the grader as a HIDDEN ITEM would
    let a real miss score DEMOTED_TO_TRAY at half credit."""
    add_hidden_action(db, 'Buy discount tickets', '2026-08-09',
                      '2026-08-04 11:00:00', reason='marketing_sender')
    add_hidden_action(db, 'Real task', '2026-08-09', '2026-08-04 11:05:00',
                      reason='judge_relevance')

    out = rg._hidden_items_in_window(db, USER, '2026-08-03', '2026-08-06')
    assert [h['title_or_task'] for h in out] == ['Real task']


def test_a_marketing_hidden_event_follows_the_flag_production_follows(
        db, monkeypatch):
    """MARKETING_EVENTS_IN_HIDDEN_FOOTER decides recoverability for EVENTS in
    the real footer query, so it decides tray membership here. The flag branch
    is not re-derived: database._hidden_footer_marketing_sql is imported."""
    add_hidden_event(db, 'Camp promo deadline', '2026-08-10',
                     '2026-08-04 11:00:00', reason='marketing_sender')

    monkeypatch.delenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', raising=False)
    assert rg._hidden_items_in_window(db, USER, '2026-08-03', '2026-08-06') == []

    monkeypatch.setenv('MARKETING_EVENTS_IN_HIDDEN_FOOTER', '1')
    out = rg._hidden_items_in_window(db, USER, '2026-08-03', '2026-08-06')
    assert [h['title_or_task'] for h in out] == ['Camp promo deadline']


def test_the_tray_query_matches_productions_own_recoverable_set(db):
    """The instrument and the product must agree on what she can get back. The
    comparison is against database.get_hidden_items_for_user_since, the
    function that feeds the real footer count and the review page."""
    add_hidden_event(db, 'Recoverable event', '2026-08-10',
                     '2026-08-04 11:00:00')
    add_hidden_event(db, 'Marketing event', '2026-08-10',
                     '2026-08-04 11:01:00', reason='marketing_sender',
                     eid='ev-mkt')
    add_hidden_action(db, 'Recoverable task', '2026-08-09',
                      '2026-08-04 11:02:00')
    add_hidden_action(db, 'Marketing task', '2026-08-09',
                      '2026-08-04 11:03:00', reason='marketing_sender',
                      iid='ac-mkt')
    add_hidden_action(db, 'Dismissed task', '2026-08-09',
                      '2026-08-04 11:04:00', iid='ac-dis')
    with db._connection() as conn:
        conn.execute("UPDATE action_items SET dismissed_at = ? "
                     "WHERE item_id = 'ac-dis'", ('2026-08-05 09:00:00',))

    prod = db.get_hidden_items_for_user_since(USER, '2026-08-03')
    prod_titles = sorted([e['title'] for e in prod['events']]
                         + [a['task'] for a in prod['actions']])
    ours = sorted(h['title_or_task'] for h in
                  rg._hidden_items_in_window(db, USER, '2026-08-03',
                                             '2026-08-06'))
    assert ours == prod_titles


def test_hidden_items_are_scoped_to_the_user(db):
    add_hidden_event(db, 'Mine', '2026-08-10', '2026-08-04 11:00:00')
    add_hidden_event(db, 'Theirs', '2026-08-10', '2026-08-04 11:00:00',
                     user_id='user-2', eid='ev-theirs')
    out = rg._hidden_items_in_window(db, USER, '2026-08-03', '2026-08-06')
    assert [h['title_or_task'] for h in out] == ['Mine']


# ---------------------------------------------------------------------------
# (5) conservation + truncation
# ---------------------------------------------------------------------------

def test_conservation_holds_when_footer_matches_the_db(db):
    add_digest(db, '2026-08-04 11:00:00', resend_id='re_1')
    add_hidden_event(db, 'Gala', '2026-08-10', '2026-08-04 11:00:00')
    add_hidden_action(db, 'Raffle', '2026-08-09', '2026-08-04 11:02:00')

    out = rg.build_delivered_corpus(
        db, USER, '2026-08-03', '2026-08-06',
        fetch_resend_fn=lambda mid: html_with_footer(
            "Left out: 2 items we didn&#x27;t think belonged."))

    assert out['blocks'][0]['footer_count'] == 2
    assert len(out['hidden_items']) == 2
    assert out['conservation_issues'] == []


def test_conservation_mismatch_is_reported_not_reconciled(db):
    """The footer says 3, the tables show 1. Neither number is quietly
    preferred: the discrepancy is the finding."""
    did = add_digest(db, '2026-08-04 11:00:00', resend_id='re_1')
    add_hidden_event(db, 'Gala', '2026-08-10', '2026-08-04 11:00:00')

    out = rg.build_delivered_corpus(
        db, USER, '2026-08-03', '2026-08-06',
        fetch_resend_fn=lambda mid: html_with_footer(
            "Left out: 3 items we didn&#x27;t think belonged."))

    assert len(out['conservation_issues']) == 1
    issue = out['conservation_issues'][0]
    assert issue['digest_history_id'] == did
    assert issue['footer_says'] == 3
    assert issue['db_shows'] == 1
    assert out['blocks'][0]['footer_count'] == 3
    assert len(out['hidden_items']) == 1


def test_a_hide_written_the_day_after_the_send_is_a_conservation_issue(db):
    """A later scan re-run hiding an item after the digest went out. Real
    signal, and exactly the kind of thing a same-day tolerance would swallow."""
    add_digest(db, '2026-08-04 11:00:00', resend_id='re_1')
    add_hidden_event(db, 'Gala', '2026-08-10', '2026-08-05 11:00:00')

    out = rg.build_delivered_corpus(
        db, USER, '2026-08-03', '2026-08-06',
        fetch_resend_fn=lambda mid: html_with_footer(
            "Left out: 1 item we didn&#x27;t think belonged."))

    assert [i['db_shows'] for i in out['conservation_issues']] == [0]
    # the row is still in hidden_items, it is only the DAY that disagrees
    assert len(out['hidden_items']) == 1


def test_a_digest_with_no_footer_is_not_conservation_checked(db):
    add_digest(db, '2026-08-04 11:00:00', resend_id='re_1')
    add_hidden_event(db, 'Gala', '2026-08-10', '2026-08-04 11:00:00')

    out = rg.build_delivered_corpus(
        db, USER, '2026-08-03', '2026-08-06',
        fetch_resend_fn=lambda mid: '<p>Swim practice</p>')

    assert out['blocks'][0]['footer_count'] is None
    assert out['conservation_issues'] == []


def test_max_digests_truncates_oldest_first_and_says_so(db):
    for day in ('03', '04', '05'):
        add_digest(db, f'2026-08-{day} 11:00:00', resend_id=f're_{day}')

    out = rg.build_delivered_corpus(
        db, USER, '2026-08-03', '2026-08-06', max_digests=2,
        fetch_resend_fn=lambda mid: '<p>x</p>')

    assert out['truncated'] is True
    assert out['digests_available'] == 3
    assert out['digests_examined'] == 2
    assert [b['sent_at'] for b in out['blocks']] == ['2026-08-03 11:00:00',
                                                     '2026-08-04 11:00:00']
    notes = [i['detail'] for i in out['conservation_issues']]
    assert any('TRUNCATED' in n and 'floor, not a measurement' in n
               for n in notes)


def test_no_truncation_flag_when_under_the_cap(db):
    add_digest(db, '2026-08-03 11:00:00')
    out = rg.build_delivered_corpus(
        db, USER, '2026-08-03', '2026-08-06', max_digests=5,
        fetch_resend_fn=lambda mid: '<p>x</p>')
    assert out['truncated'] is False
    assert out['conservation_issues'] == []


def test_empty_window_returns_an_empty_corpus_not_an_error(db):
    out = rg.build_delivered_corpus(
        db, USER, '2026-08-03', '2026-08-06',
        fetch_resend_fn=lambda mid: '<p>x</p>')
    assert out['blocks'] == []
    assert out['hidden_items'] == []
    assert out['degraded'] is False
    assert out['digests_examined'] == 0


# ---------------------------------------------------------------------------
# read-only
# ---------------------------------------------------------------------------

def test_build_delivered_corpus_writes_nothing(db):
    add_digest(db, '2026-08-04 11:00:00', resend_id='re_1')
    add_hidden_event(db, 'Gala', '2026-08-10', '2026-08-04 11:00:00')

    def snapshot():
        with db._connection() as conn:
            return {
                t: conn.execute(f'SELECT count(*) FROM {t}').fetchone()[0]
                for t in ('digest_history', 'pending_events', 'action_items')
            }

    before = snapshot()
    rg.build_delivered_corpus(
        db, USER, '2026-08-03', '2026-08-06',
        fetch_resend_fn=lambda mid: html_with_footer(
            "Left out: 1 item we didn&#x27;t think belonged."))
    assert snapshot() == before


# ===========================================================================
# DEMAND SIDE — the real inbox, fetched read-only
#
# Every Gmail seam is injected, so nothing here touches OAuth, the Gmail API
# or Anthropic. The DB is a real sqlite Database on a temp file (the shadow-DB
# seeding runs real SQL against it), and the load-bearing safety property —
# a demand build leaves real customer state untouched — is asserted with
# sim_september's own _state_tables_digest, the same instrument the sim's
# safety contract uses.
# ===========================================================================

import sim_september as sim  # noqa: E402


@pytest.fixture
def demand_db(temp_db):
    """A real DB with a real user row: _seed_shadow_db reads the user,
    priorities, children and watched senders, so a bare user_id string is not
    enough here."""
    uid = temp_db.create_user(email='parent@example.test', google_id='g-1',
                              display_name='Sam Parent')
    temp_db.set_user_priorities(uid, priorities=['medical'],
                                watch_keywords=['swim'], skip_topics=['galas'])
    temp_db.add_child(uid, name='Robin', school='Maple School', grade=3)
    return temp_db, uid


# A tiny fake inbox. m2 is the one the fake scanner drops.
_D_META = [
    {'id': 'm2', 'sender': 'promo@toystore.test',
     'subject': '50% off sitewide', 'snippet': 'sale', 'date': ''},
    {'id': 'm1', 'sender': 'office@maple.test',
     'subject': 'Picture Day Sept 12', 'snippet': 'picture day', 'date': ''},
]
_D_FULL = {
    'm1': {'id': 'm1', 'sender': 'office@maple.test',
           'subject': 'Picture Day Sept 12',
           'body': 'Picture day is September 12 for all grades.'},
    'm2': {'id': 'm2', 'sender': 'promo@toystore.test',
           'subject': '50% off sitewide', 'body': 'Big sale this week.'},
}


def _d_fetch_metadata(query, cap):
    return list(_D_META)[:cap]


def _d_fetch_full(scanner, ids):
    # Deliberately returns in the order asked, which is NOT id order, so the
    # sort inside build_demand_corpus is genuinely exercised.
    return [_D_FULL[i] for i in ids if i in _D_FULL]


def _d_classify(scanner, meta):
    """Capture the school mail, drop the promo. Same (auto, ai, verdicts)
    shape the scanner's own pre-filter + classify pair returns."""
    auto, verdicts = [], {}
    for m in meta:
        if 'maple.test' in (m.get('sender') or ''):
            auto.append(m['id'])
            verdicts[m['id']] = ('captured', 'school_token', None,
                                 m.get('sender'), m.get('subject'))
        else:
            verdicts[m['id']] = ('dropped', 'marketing_sender', None,
                                 m.get('sender'), m.get('subject'))
    return auto, [], verdicts


def build_demand(db, uid, tmp, **kw):
    kw.setdefault('fetch_metadata', _d_fetch_metadata)
    kw.setdefault('fetch_full', _d_fetch_full)
    kw.setdefault('classify_fn', _d_classify)
    kw.setdefault('shadow_dir', str(tmp))
    return rg.build_demand_corpus(uid, '2025-09-01', '2025-10-01',
                                  real_db=db, **kw)


# ---------------------------------------------------------------------------
# (6) demand corpus: seams, ordering, counts
# ---------------------------------------------------------------------------

def test_demand_corpus_runs_fully_offline_and_returns_the_bodies(
        demand_db, tmp_path):
    db, uid = demand_db
    out = build_demand(db, uid, tmp_path)

    assert [e['id'] for e in out['source_emails']] == ['m1', 'm2']
    assert out['source_emails'][0]['body'].startswith('Picture day')
    assert out['window'] == {'start': '2025-09-01',
                             'end_exclusive': '2025-10-01',
                             'grader_lag_days': rg.DIGEST_LAG_DAYS}


def test_demand_corpus_fetches_every_email_not_only_the_captured_ones(
        demand_db, tmp_path):
    """The whole reason this basis is not circular. The fake scanner drops the
    promo, and the promo body is STILL in source_emails, so Stage 2 can grade
    a wrongly-dropped school email as a miss."""
    db, uid = demand_db
    asked = {}

    def spy_fetch_full(scanner, ids):
        asked['ids'] = list(ids)
        return _d_fetch_full(scanner, ids)

    out = build_demand(db, uid, tmp_path, fetch_full=spy_fetch_full)

    assert sorted(asked['ids']) == ['m1', 'm2']
    assert [e['id'] for e in out['source_emails']] == ['m1', 'm2']
    assert out['counts']['captured'] == 1
    assert out['counts']['dropped'] == 1
    assert out['counts']['classification'] == 'ok'


def test_demand_corpus_query_is_bounded_at_both_ends(demand_db, tmp_path):
    db, uid = demand_db
    seen = {}

    def spy_metadata(query, cap):
        seen.update(query=query, cap=cap)
        return _d_fetch_metadata(query, cap)

    build_demand(db, uid, tmp_path, fetch_metadata=spy_metadata)

    assert 'after:' in seen['query']
    assert 'before:' in seen['query']
    after = int(seen['query'].split('after:')[1].split(' ')[0])
    before = int(seen['query'].split('before:')[1].split(' ')[0])
    assert after < before


def test_source_emails_are_sorted_by_id_whatever_the_fetch_returns(
        demand_db, tmp_path):
    db, uid = demand_db

    def shuffled(scanner, ids):
        return list(reversed(_d_fetch_full(scanner, ids)))

    out = build_demand(db, uid, tmp_path, fetch_full=shuffled)
    assert [e['id'] for e in out['source_emails']] == ['m1', 'm2']


# ---------------------------------------------------------------------------
# (7) demand corpus: truncation + the cap
# ---------------------------------------------------------------------------

def test_truncation_is_reported_not_silent(demand_db, tmp_path):
    db, uid = demand_db
    out = build_demand(db, uid, tmp_path, max_emails=1)

    assert out['window_truncated'] is True
    assert out['window_examined'] == 1
    assert out['window_total_available'] == 'unknown'
    assert out['window_selection'] == 'oldest_first'
    assert out['counts']['considered'] == 1
    assert [e['id'] for e in out['source_emails']] == ['m2']


def test_no_truncation_flag_when_the_window_fits(demand_db, tmp_path):
    db, uid = demand_db
    out = build_demand(db, uid, tmp_path, max_emails=50)

    assert out['window_truncated'] is False
    assert out['window_total_available'] == 2
    assert out['counts']['in_window'] == 2


def test_max_emails_uses_the_sims_own_default_and_hard_ceiling(
        demand_db, tmp_path):
    db, uid = demand_db
    caps = []

    def spy_metadata(query, cap):
        caps.append(cap)
        return _d_fetch_metadata(query, cap)

    for asked in (None, 0, 10 ** 6):
        build_demand(db, uid, tmp_path, max_emails=asked,
                     fetch_metadata=spy_metadata)

    assert caps == [sim.MAX_EMAILS_PER_RUN, sim.MAX_EMAILS_PER_RUN,
                    sim.MAX_EMAILS_HARD_CEILING]


# ---------------------------------------------------------------------------
# (8) demand corpus: classification is counts-only, never a gate
# ---------------------------------------------------------------------------

def test_a_failing_classifier_leaves_the_counts_unavailable_not_faked(
        demand_db, tmp_path):
    db, uid = demand_db

    def boom(scanner, meta):
        raise RuntimeError('classifier down')

    out = build_demand(db, uid, tmp_path, classify_fn=boom)

    assert out['counts']['captured'] is None
    assert out['counts']['dropped'] is None
    assert 'unavailable' in out['counts']['classification']
    assert 'classifier down' in out['counts']['classification']
    # the corpus itself is unaffected: the bodies are what Stage 2 grades
    assert [e['id'] for e in out['source_emails']] == ['m1', 'm2']


# ---------------------------------------------------------------------------
# (9) demand corpus: read-only against real state
# ---------------------------------------------------------------------------

def test_build_demand_corpus_writes_nothing_to_the_real_db(demand_db,
                                                           tmp_path):
    """Same property the delivered side asserts, applied to the side that runs
    a real SmartScanner: every write it makes must land in the shadow file.
    Checked with sim_september's own per-table state digest, which is the
    instrument the sim's safety contract is written against."""
    db, uid = demand_db
    path = str(db.db_path)

    def snapshot():
        with db._connection() as conn:
            return {
                t: conn.execute(f'SELECT count(*) FROM {t}').fetchone()[0]
                for t in ('digest_history', 'pending_events', 'action_items',
                          'processed_emails', 'learned_senders', 'children')
            }

    before_tables = snapshot()
    before_digest = sim._state_tables_digest(path)
    assert before_digest, 'state digest must be readable for this to mean anything'

    out = build_demand(db, uid, tmp_path)

    assert snapshot() == before_tables
    assert sim._state_tables_digest(path) == before_digest
    assert out['safety']['real_db_path'] == path
    assert out['safety']['shadow_db_path'] != path
    assert out['safety']['shadow_db_path'].startswith(str(tmp_path))


def test_the_shadow_db_carries_a_copy_of_the_roster_not_a_reference(
        demand_db, tmp_path):
    """The shadow DB is seeded from the real one, so the scanner sees the real
    household context while writing nowhere near it."""
    from database import Database

    db, uid = demand_db
    out = build_demand(db, uid, tmp_path)

    shadow = Database(db_path=out['safety']['shadow_db_path'])
    with shadow._connection() as conn:
        names = [r[0] for r in
                 conn.execute('SELECT name FROM children').fetchall()]
    assert names == ['Robin']


# ===========================================================================
# THE SCREEN — cheap triage in front of the full grade, and the audit that
# keeps it honest.
#
# Every model call is injected. The load-bearing property under test is not
# "the screen is accurate" (only a real model can be that); it is that a screen
# which FAILS, or which is INDEPENDENT of the production scanner, behaves the
# way the instrument needs it to.
# ===========================================================================

import inspect  # noqa: E402


def _em(eid, sender, subject, body='', snippet=None):
    e = {'id': eid, 'sender': sender, 'subject': subject, 'body': body}
    if snippet is not None:
        e['snippet'] = snippet
    return e


_S_SCHOOL = _em('s1', 'office@maple.test', 'Picture Day Sept 12',
                'Picture day is September 12.')
_S_PROMO = _em('s2', 'promo@toystore.test', '50% off sitewide',
               'Big sale this week.')
_S_SCHOOL_2 = _em('s3', 'coach@swimclub.test', 'Meet schedule',
                  'Heats start at 9.')


def _fake_screen(plausible_ids):
    """A screen that says yes to exactly these ids."""
    def screen(entries, model):
        return {e['id']: (e['id'] in plausible_ids) for e in entries}
    return screen


# ---------------------------------------------------------------------------
# (10) the screen splits the pile
# ---------------------------------------------------------------------------

def test_the_screen_splits_plausible_from_implausible():
    plausible, screened_out, failures = rg.screen_source_emails(
        [_S_SCHOOL, _S_PROMO, _S_SCHOOL_2],
        grade_screen_fn=_fake_screen({'s1', 's3'}), model='m')

    assert [e['id'] for e in plausible] == ['s1', 's3']
    assert [e['id'] for e in screened_out] == ['s2']
    assert failures == []
    # the ORIGINAL dicts come back, not reduced entries: Stage 2b grades bodies
    assert plausible[0]['body'].startswith('Picture day')


def test_the_screen_passes_metadata_and_a_snippet_never_the_full_body():
    seen = {}

    def spy(entries, model):
        seen['entries'] = entries
        seen['model'] = model
        return {e['id']: True for e in entries}

    long_body = 'x' * (rg.SCREEN_SNIPPET_CHARS + 500)
    rg.screen_source_emails([_em('s9', 'a@b.test', 'Subj', long_body)],
                            grade_screen_fn=spy, model='screen-model')

    entry = seen['entries'][0]
    assert set(entry) == {'id', 'subject', 'sender', 'snippet_or_short_body'}
    assert len(entry['snippet_or_short_body']) == rg.SCREEN_SNIPPET_CHARS
    assert seen['model'] == 'screen-model'


def test_a_snippet_is_preferred_over_the_body_when_present():
    seen = {}

    def spy(entries, model):
        seen['entries'] = entries
        return {e['id']: True for e in entries}

    rg.screen_source_emails(
        [_em('s9', 'a@b.test', 'Subj', 'FULL BODY', snippet='SNIP')],
        grade_screen_fn=spy, model='m')
    assert seen['entries'][0]['snippet_or_short_body'] == 'SNIP'


def test_the_screen_batches_at_the_module_constant():
    sizes = []

    def spy(entries, model):
        sizes.append(len(entries))
        return {e['id']: True for e in entries}

    emails = [_em(f's{i:03d}', 'a@b.test', 'Subj') for i in range(120)]
    plausible, screened_out, failures = rg.screen_source_emails(
        emails, grade_screen_fn=spy, model='m')

    assert sizes == [rg.SCREEN_BATCH_SIZE, rg.SCREEN_BATCH_SIZE, 20]
    assert len(plausible) == 120
    assert screened_out == []


def test_an_empty_corpus_makes_no_screen_call():
    calls = []

    def spy(entries, model):
        calls.append(entries)
        return {}

    assert rg.screen_source_emails([], grade_screen_fn=spy) == ([], [], [])
    assert calls == []


def test_a_verdict_the_screen_never_returned_is_an_inclusion():
    """The inclusive direction, applied to a partial answer: a missing id is
    read closely rather than silently discarded."""
    def partial(entries, model):
        return {entries[0]['id']: False}

    plausible, screened_out, failures = rg.screen_source_emails(
        [_S_PROMO, _S_SCHOOL], grade_screen_fn=partial, model='m')

    assert [e['id'] for e in plausible] == ['s1']
    assert [e['id'] for e in screened_out] == ['s2']
    assert failures == []


# ---------------------------------------------------------------------------
# (11) the screen fails toward inclusion
# ---------------------------------------------------------------------------

def test_a_screen_that_fails_once_is_retried_on_the_same_model():
    calls = []

    def flaky(entries, model):
        calls.append(model)
        if len(calls) == 1:
            raise RuntimeError('rate limited')
        return {e['id']: (e['id'] != 's2') for e in entries}

    plausible, screened_out, failures = rg.screen_source_emails(
        [_S_SCHOOL, _S_PROMO], grade_screen_fn=flaky, model='grader-model')

    assert calls == ['grader-model', 'grader-model']  # same family, no cross
    assert [e['id'] for e in plausible] == ['s1']
    assert [e['id'] for e in screened_out] == ['s2']
    assert failures == []


def test_a_screen_that_fails_twice_keeps_the_emails_and_says_so():
    """Fail toward inclusion. The expensive direction is the honest one: a
    silently dropped batch would shrink the corpus and quietly improve every
    number computed over it."""
    calls = []

    def dead(entries, model):
        calls.append(model)
        raise RuntimeError('screen down')

    plausible, screened_out, failures = rg.screen_source_emails(
        [_S_SCHOOL, _S_PROMO], grade_screen_fn=dead, model='m')

    assert len(calls) == rg.SCREEN_ATTEMPTS
    assert [e['id'] for e in plausible] == ['s1', 's2']
    assert screened_out == []
    assert len(failures) == 1
    assert failures[0]['ids'] == ['s1', 's2']
    assert failures[0]['batch'] == 0
    assert 'screen down' in failures[0]['error']


def test_one_dead_batch_does_not_take_the_other_batches_with_it():
    def half_dead(entries, model):
        if any(e['id'].startswith('b') for e in entries):
            raise RuntimeError('batch two down')
        return {e['id']: False for e in entries}

    first = [_em(f'a{i:03d}', 'x@y.test', 'S') for i in range(rg.SCREEN_BATCH_SIZE)]
    second = [_em('b001', 'x@y.test', 'S')]
    plausible, screened_out, failures = rg.screen_source_emails(
        first + second, grade_screen_fn=half_dead, model='m')

    assert [e['id'] for e in plausible] == ['b001']
    assert len(screened_out) == rg.SCREEN_BATCH_SIZE
    assert [f['batch'] for f in failures] == [1]


# ---------------------------------------------------------------------------
# (12) _screen_batch itself, against a fake Anthropic client
# ---------------------------------------------------------------------------

class _FakeMsg:
    def __init__(self, text):
        self.content = [type('C', (), {'text': text})()]
        self.usage = None


class _FakeClient:
    def __init__(self, text):
        self._text = text
        self.kwargs = None

    class _Messages:
        def __init__(self, outer):
            self.outer = outer

        def create(self, **kwargs):
            self.outer.kwargs = kwargs
            return _FakeMsg(self.outer._text)

    @property
    def messages(self):
        return self._Messages(self)


def test_screen_batch_parses_the_verdicts_and_keys_them_by_id():
    client = _FakeClient(
        '{"emails": [{"email_index": 1, "plausible": true, "why": "school"},'
        ' {"email_index": 2, "plausible": false, "why": "retail"}]}')
    entries = [
        {'id': 's1', 'subject': 'Picture Day', 'sender': 'office@maple.test',
         'snippet_or_short_body': 'picture day'},
        {'id': 's2', 'subject': '50% off', 'sender': 'promo@toystore.test',
         'snippet_or_short_body': 'sale'},
    ]
    assert rg._screen_batch(entries, 'claude-opus-4-7', client=client) == {
        's1': True, 's2': False}


def test_screen_batch_omits_temperature_on_opus_and_sends_it_otherwise():
    body = '{"emails": [{"email_index": 1, "plausible": true}]}'
    entries = [{'id': 's1', 'subject': 'S', 'sender': 'a@b.test',
                'snippet_or_short_body': 'x'}]

    opus = _FakeClient(body)
    rg._screen_batch(entries, 'claude-opus-4-7', client=opus)
    assert 'temperature' not in opus.kwargs

    sonnet = _FakeClient(body)
    rg._screen_batch(entries, 'claude-sonnet-4-6', client=sonnet)
    assert sonnet.kwargs['temperature'] == sim.DEFAULT_GRADER_TEMPERATURE


def test_screen_batch_handles_code_fences_and_a_missing_row():
    client = _FakeClient(
        '```json\n{"emails": [{"email_index": 2, "plausible": false}]}\n```')
    entries = [{'id': 's1', 'subject': 'S', 'sender': 'a@b.test',
                'snippet_or_short_body': 'x'},
               {'id': 's2', 'subject': 'S', 'sender': 'a@b.test',
                'snippet_or_short_body': 'x'}]
    # s1 has no row at all -> included; s2 answered false -> screened out
    assert rg._screen_batch(entries, 'claude-opus-4-7', client=client) == {
        's1': True, 's2': False}


def test_screen_batch_treats_a_row_with_no_verdict_as_an_inclusion():
    client = _FakeClient('{"emails": [{"email_index": 1, "why": "unsure"}]}')
    entries = [{'id': 's1', 'subject': 'S', 'sender': 'a@b.test',
                'snippet_or_short_body': 'x'}]
    assert rg._screen_batch(entries, 'claude-opus-4-7',
                            client=client) == {'s1': True}


def test_a_null_plausible_resolves_to_inclusion_not_exclusion():
    """The documented rule is that an unparseable verdict includes. bool()
    broke it: null, 0 and "" are all falsey, so they excluded a real email
    silently. Only an explicit no excludes."""
    client = _FakeClient(
        '{"emails": [{"email_index": 1, "plausible": null},'
        ' {"email_index": 2, "plausible": ""},'
        ' {"email_index": 3, "plausible": false}]}')
    entries = [{'id': f's{i}', 'subject': 'S', 'sender': 'a@b.test',
                'snippet_or_short_body': 'x'} for i in (1, 2, 3)]
    assert rg._screen_batch(entries, 'claude-opus-4-7', client=client) == {
        's1': True, 's2': True, 's3': False}


def test_only_an_explicit_no_excludes():
    for value in (None, '', 0, 'maybe', 'true', True, 'unsure', {}):
        assert rg._screen_verdict_included(value) is True, value
    for value in (False, 'false', 'FALSE', 'no', '0'):
        assert rg._screen_verdict_included(value) is False, value


def test_a_null_verdict_from_the_screen_seam_also_includes():
    """Same rule one layer up: screen_source_emails re-reads the verdict map,
    and a seam that answers null must not silently screen the email out."""
    emails = [{'id': 's1', 'subject': 'Picture Day', 'sender': 'a@b.test',
               'body': 'x'},
              {'id': 's2', 'subject': '50% off', 'sender': 'p@shop.test',
               'body': 'x'}]
    plausible, screened_out, failures = rg.screen_source_emails(
        emails, grade_screen_fn=lambda entries, model: {'s1': None,
                                                        's2': False})
    assert [e['id'] for e in plausible] == ['s1']
    assert [e['id'] for e in screened_out] == ['s2']
    assert failures == []


def test_screen_batch_raises_on_unparseable_json_so_the_caller_can_retry():
    client = _FakeClient('sorry, I cannot do that')
    entries = [{'id': 's1', 'subject': 'S', 'sender': 'a@b.test',
                'snippet_or_short_body': 'x'}]
    with pytest.raises(Exception):
        rg._screen_batch(entries, 'claude-opus-4-7', client=client)


def test_screen_batch_on_no_entries_makes_no_call():
    client = _FakeClient('{"emails": []}')
    assert rg._screen_batch([], 'claude-opus-4-7', client=client) == {}
    assert client.kwargs is None


# ---------------------------------------------------------------------------
# (13) INDEPENDENCE from the production scanner
# ---------------------------------------------------------------------------

def _code_only(fn):
    """A function's executable source with docstrings and comments removed, so
    the independence assertion below tests the CODE and not the prose that
    explains why the code is independent."""
    import ast
    import textwrap

    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    for node in ast.walk(tree):
        body = getattr(node, 'body', None)
        if not isinstance(body, list) or not body:
            continue
        first = body[0]
        if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)):
            node.body = body[1:] or [ast.Pass()]
    return ast.unparse(tree)


def test_the_screen_borrows_nothing_from_smart_scanner():
    """The reason the whole grader exists: a screen built out of the
    production scanner's judgment would throw away exactly the mail the
    scanner throws away, then report that nothing was thrown away."""
    src = '\n'.join(_code_only(fn) for fn in (
        rg._screen_batch, rg.screen_source_emails, rg.audit_screen_leakage))
    src += rg._SCREEN_SYSTEM
    assert 'smart_scanner' not in src
    assert 'SmartScanner' not in src
    assert '_keyword_pre_filter' not in src
    assert '_classify_emails' not in src


def test_importing_resend_grader_does_not_import_smart_scanner():
    """Module-level imports only — build_demand_corpus's SmartScanner import is
    function-local, so nothing is pulled in just by importing this module."""
    import subprocess
    out = subprocess.run(
        [sys.executable, '-c',
         'import sys; sys.path.insert(0, %r); import resend_grader; '
         'print("smart_scanner" in sys.modules)'
         % os.path.join(os.path.dirname(__file__), '..')],
        capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == 'False'


def test_a_screen_run_never_calls_smart_scanner():
    import smart_scanner

    calls = []
    original = smart_scanner.SmartScanner.__init__

    def tripwire(self, *a, **k):
        calls.append('constructed')
        return original(self, *a, **k)

    smart_scanner.SmartScanner.__init__ = tripwire
    try:
        rg.screen_source_emails([_S_SCHOOL, _S_PROMO],
                                grade_screen_fn=_fake_screen({'s1'}),
                                model='m')
        rg.audit_screen_leakage(
            [_S_PROMO], grade_batch=lambda entries, model: {'emails': []},
            model='m')
    finally:
        smart_scanner.SmartScanner.__init__ = original
    assert calls == []


# ---------------------------------------------------------------------------
# (14) the leakage audit
# ---------------------------------------------------------------------------

def _grader(ids_with_items):
    """A full grader that says these ids contain one real event each."""
    def grade_batch(entries, model):
        rows = []
        for i, e in enumerate(entries, 1):
            if e['id'] in ids_with_items:
                rows.append({'email_index': i,
                             'ideal_events': [{'title': 'Picture Day',
                                               'date': '2025-09-12',
                                               'kid': ''}],
                             'ideal_tasks': [],
                             'findings': []})
            else:
                rows.append({'email_index': i, 'ideal_events': [],
                             'ideal_tasks': [],
                             'findings': [{'class': 'OK',
                                           'detail': 'correctly empty'}]})
        return {'emails': rows}
    return grade_batch


def test_no_screened_out_emails_is_the_empty_capture_audit_shape():
    out = rg.audit_screen_leakage([], grade_batch=_grader(set()))
    assert out['ran'] is False
    assert out['reason'] == 'no screened-out emails'
    assert out['audit_kind'] == 'screen_leakage'


def test_no_grader_is_unmeasured_never_a_clean_result():
    out = rg.audit_screen_leakage([_S_PROMO])
    assert out['ran'] is False
    assert 'unmeasured' in out['reason']
    assert 'sampled_with_real_items' not in out


def test_a_screened_out_email_with_a_real_item_counts_as_leakage():
    screened = [_S_PROMO, _S_SCHOOL]
    out = rg.audit_screen_leakage(screened, grade_batch=_grader({'s1'}),
                                  model='m')

    assert out['ran'] is True
    assert out['audit_kind'] == 'screen_leakage'
    assert out['dropped_total'] == 2
    assert out['sampled'] == 2
    assert out['sampled_with_real_items'] == 1
    assert out['miss_rate_in_sample'] == 0.5
    assert out['estimated_dropped_emails_with_items'] == 1
    assert out['examples'] == [{'id': 's1', 'subject': 'Picture Day Sept 12',
                                'sender': 'office@maple.test',
                                'lost_items': 1}]


def test_a_clean_screen_reports_zero_leakage():
    out = rg.audit_screen_leakage([_S_PROMO], grade_batch=_grader(set()),
                                  model='m')
    assert out['ran'] is True
    assert out['sampled_with_real_items'] == 0
    assert out['miss_rate_in_sample'] == 0.0
    assert out['estimated_dropped_emails_with_items'] == 0
    assert out['examples'] == []


def test_the_audit_returns_the_capture_audit_key_shape():
    """Drop-in for the existing capture_audit rendering: every key the sim's
    dict carries is present, so weekly_number's report needs no change."""
    out = rg.audit_screen_leakage([_S_PROMO, _S_SCHOOL],
                                  grade_batch=_grader({'s1'}), model='m')
    for key in ('ran', 'dropped_total', 'sampled', 'sampled_with_real_items',
                'miss_rate_in_sample', 'estimated_dropped_emails_with_items',
                'examples'):
        assert key in out, key


def test_the_sample_is_deterministic_and_uses_the_sims_own_stride():
    screened = [_em(f's{i:03d}', 'a@b.test', f'Subject {i}') for i in range(100)]
    seen = []

    def spy(entries, model):
        seen.append([e['id'] for e in entries])
        return {'emails': [{'email_index': i, 'ideal_events': [],
                            'ideal_tasks': [], 'findings': []}
                           for i in range(1, len(entries) + 1)]}

    first = rg.audit_screen_leakage(screened, grade_batch=spy,
                                    sample_size=10, model='m')
    graded_first = [i for batch in seen for i in batch]
    seen.clear()
    second = rg.audit_screen_leakage(list(reversed(screened)), grade_batch=spy,
                                     sample_size=10, model='m')
    graded_second = [i for batch in seen for i in batch]

    expected = [e['id'] for e in
                sim._stride_sample(sorted(screened,
                                          key=lambda em: em['id']), 10)]
    assert graded_first == expected
    # order of the input does not move the sample: it is sorted by id first
    assert graded_second == graded_first
    assert first['sampled'] == second['sampled'] == 10
    assert first['dropped_total'] == 100


def test_the_sample_is_capped_at_the_sims_capture_audit_default():
    screened = [_em(f's{i:03d}', 'a@b.test', 'S') for i in range(200)]
    graded = []

    def spy(entries, model):
        graded.extend(e['id'] for e in entries)
        return {'emails': []}

    out = rg.audit_screen_leakage(screened, grade_batch=spy, model='m')
    assert len(graded) == sim.CAPTURE_AUDIT_SAMPLE
    assert out['sampled'] == sim.CAPTURE_AUDIT_SAMPLE
    assert out['dropped_total'] == 200


def test_the_audit_can_fetch_full_bodies_for_the_sample():
    """screened_out may carry metadata only; the seam takes ids and returns
    bodies. Note the (ids) signature, not the sim's (scanner, ids)."""
    asked = {}

    def fetch_full(ids):
        asked['ids'] = list(ids)
        return [_em(i, 'a@b.test', 'S', body=f'body for {i}') for i in ids]

    bodies = []

    def spy(entries, model):
        bodies.extend(e['body'] for e in entries)
        return {'emails': []}

    rg.audit_screen_leakage([_em('s2', 'a@b.test', 'S'),
                             _em('s1', 'a@b.test', 'S')],
                            fetch_full=fetch_full, grade_batch=spy, model='m')

    assert asked['ids'] == ['s1', 's2']
    assert bodies == ['body for s1', 'body for s2']


def test_a_grade_batch_that_fails_twice_is_reported_not_counted_as_clean():
    """The denominator is what was GRADED. A run where the grader died must not
    look like a run that found nothing."""
    screened = [_em(f's{i:03d}', 'a@b.test', 'S') for i in range(20)]
    calls = []

    def half_dead(entries, model):
        calls.append(entries[0]['id'])
        if entries[0]['id'] == 's000':
            raise RuntimeError('grader down')
        return {'emails': [{'email_index': i, 'ideal_events': [
            {'title': 'X', 'date': '', 'kid': ''}], 'ideal_tasks': [],
            'findings': []} for i in range(1, len(entries) + 1)]}

    out = rg.audit_screen_leakage(screened, grade_batch=half_dead,
                                  sample_size=20, model='m')

    assert out['batches_failed'] == 1
    assert out['sampled_selected'] == 20
    assert out['sampled'] == 10           # the batch that died is not counted
    assert out['sampled_with_real_items'] == 10
    assert out['miss_rate_in_sample'] == 1.0
    # retried once on the same model before being written off
    assert calls[:2] == ['s000', 's000']


def test_a_grade_batch_that_fails_once_is_retried():
    calls = []

    def flaky(entries, model):
        calls.append(model)
        if len(calls) == 1:
            raise RuntimeError('timeout')
        return {'emails': [{'email_index': 1, 'ideal_events': [],
                            'ideal_tasks': [], 'findings': []}]}

    out = rg.audit_screen_leakage([_S_PROMO], grade_batch=flaky,
                                  model='grader-model')
    assert calls == ['grader-model', 'grader-model']
    assert out['batches_failed'] == 0
    assert out['sampled'] == 1


# ---------------------------------------------------------------------------
# (15) screen + audit together, on a demand corpus
# ---------------------------------------------------------------------------

def test_screen_then_audit_over_a_real_demand_corpus(demand_db, tmp_path):
    """End to end on the offline demand corpus: the screen narrows it, the
    audit reads what the screen refused to read, and the two numbers stay
    separately labelled."""
    db, uid = demand_db
    corpus = build_demand(db, uid, tmp_path)

    plausible, screened_out, failures = rg.screen_source_emails(
        corpus['source_emails'], grade_screen_fn=_fake_screen({'m1'}),
        model='m')

    assert [e['id'] for e in plausible] == ['m1']
    assert [e['id'] for e in screened_out] == ['m2']
    assert failures == []

    audit = rg.audit_screen_leakage(screened_out, grade_batch=_grader(set()),
                                    model='m')
    assert audit['audit_kind'] == 'screen_leakage'
    assert audit['sampled_with_real_items'] == 0
    # the scanner's own drop count is a DIFFERENT failure mode and stays apart
    assert corpus['counts']['dropped'] == 1
