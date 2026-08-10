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
