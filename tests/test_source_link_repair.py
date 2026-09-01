"""A "See email" button must open the email the row's facts came from.

Anchored on lcfreeman's delivered letter of 2026-09-01 (Resend HTML, the
letter Gmail actually showed her): 30 buttons, 16 distinct messages, and
one Wildwood after-school-enrichment email serving three unrelated rows —
"Return library books on library day", "Wildwood ASE: Junior Mystery
Adventures first class", and "Maddie's Squishy Dumpling Birthday Party".
Only the middle one belongs to it. PR #278 stopped new rows getting a
guessed id; these came from the store, where the wrong id minted before
that fix is copied forward every morning and never re-checked.
"""

import sqlite3
import uuid

import pytest

import source_link_repair as slr


# ---------------------------------------------------------------- fixtures

WILDWOOD = 'msg_wildwood_ase'
PARTY = 'msg_maddie_party'
LIBRARY = 'msg_library_day'

REAL_SUBJECTS = {
    WILDWOOD: 'Wildwood ASE: Junior Mystery Adventures begins Thursday',
    PARTY: "Maddie's Squishy Dumpling Birthday Party",
    LIBRARY: 'Library day is Thursday - please return books',
}


def _mailbox(subjects=None):
    """(real_subject_for, find_by_subject) over a fake mailbox."""
    subjects = REAL_SUBJECTS if subjects is None else subjects

    def real_subject_for(gid):
        if gid in subjects:
            return (subjects[gid], True)
        return (None, False)

    def find_by_subject(subject):
        return [gid for gid, real in subjects.items()
                if slr.subjects_agree(subject, real)]

    return real_subject_for, find_by_subject


def _row(kind, row_id, label, gid, claimed):
    return {'kind': kind, 'id': row_id, 'label': label,
            'source_email_id': gid, 'source_subject': claimed}


# ------------------------------------------------------- the anchor itself

def test_lcfreeman_three_rows_on_one_enrichment_email():
    """The delivered letter, reduced to its decisions."""
    rows = [
        _row('action', 'r-library', 'Return library books on library day',
             WILDWOOD, 'Library day is Thursday - please return books'),
        _row('event', 'r-class', 'Wildwood ASE: Junior Mystery Adventures',
             WILDWOOD, 'Wildwood ASE: Junior Mystery Adventures begins '
                       'Thursday'),
        _row('event', 'r-party', "Maddie's Squishy Dumpling Birthday Party",
             WILDWOOD, "Maddie's Squishy Dumpling Birthday Party"),
    ]
    actions, stats = slr.plan_repairs(rows, *_mailbox())
    by_row = {a['row_id']: a for a in actions}

    # The row that really is the enrichment email keeps its link.
    assert by_row['r-class']['verdict'] == slr.VERDICT_KEEP

    # The other two are re-pointed at their own mail — not merely
    # unlinked. That is the whole ask: the link opens the email with
    # the information.
    assert by_row['r-library']['verdict'] == slr.VERDICT_RELINK
    assert by_row['r-library']['to_id'] == LIBRARY
    assert by_row['r-party']['verdict'] == slr.VERDICT_RELINK
    assert by_row['r-party']['to_id'] == PARTY

    assert stats['relink'] == 2 and stats['keep'] == 1


# ------------------------------------------------------------ the outcomes

def test_a_correct_link_is_left_alone():
    rows = [_row('event', 'r1', 'party', PARTY, REAL_SUBJECTS[PARTY])]
    actions, stats = slr.plan_repairs(rows, *_mailbox())
    assert actions[0]['verdict'] == slr.VERDICT_KEEP
    assert stats['relink'] == stats['unlink'] == 0


def test_no_matching_mail_unlinks_and_keeps_the_subject():
    """Degrade to a subject search, never to a wrong message."""
    rows = [_row('event', 'r1', 'Swim tryouts', WILDWOOD,
                 'Swim tryouts moved to Friday')]
    actions, _ = slr.plan_repairs(rows, *_mailbox())
    assert actions[0]['verdict'] == slr.VERDICT_UNLINK
    assert actions[0]['to_id'] == ''
    # The subject is what _v2_source_url falls back to; the repair must
    # never be the reason a button disappears.
    assert actions[0]['claimed'] == 'Swim tryouts moved to Friday'


def test_two_messages_with_one_subject_is_never_guessed_between():
    subjects = dict(REAL_SUBJECTS)
    subjects['msg_dup'] = REAL_SUBJECTS[PARTY]      # a forward of the same
    rows = [_row('event', 'r1', 'party', WILDWOOD, REAL_SUBJECTS[PARTY])]
    actions, _ = slr.plan_repairs(rows, *_mailbox(subjects))
    assert actions[0]['verdict'] == slr.VERDICT_UNLINK
    assert '2 messages' in actions[0]['why']


def test_a_row_with_no_stored_subject_is_reported_not_cleared():
    """Nothing can prove or disprove it, and clearing it would leave the
    row with neither id nor subject — no button at all."""
    rows = [_row('event', 'r1', 'something', WILDWOOD, '')]
    actions, stats = slr.plan_repairs(rows, *_mailbox())
    assert actions[0]['verdict'] == slr.VERDICT_UNPROVABLE
    assert actions[0]['to_id'] == WILDWOOD
    assert stats['unprovable'] == 1


def test_a_deleted_message_is_repaired_not_left_broken():
    """An id that no longer reads is a broken button too."""
    rows = [_row('event', 'r1', 'party', 'msg_gone_forever',
                 REAL_SUBJECTS[PARTY])]
    actions, _ = slr.plan_repairs(rows, *_mailbox())
    assert actions[0]['verdict'] == slr.VERDICT_RELINK
    assert actions[0]['to_id'] == PARTY


def test_a_trimmed_subject_that_resolves_back_keeps_its_link():
    """A stored subject is often the model's shortened rendering. That
    must not cost a working button its link."""
    subjects = {PARTY: "Fwd: Maddie's Squishy Dumpling Birthday Party!"}
    rows = [_row('event', 'r1', 'party', PARTY,
                 "Maddie's Squishy Dumpling Birthday Party")]
    actions, _ = slr.plan_repairs(rows, *_mailbox(subjects))
    assert actions[0]['verdict'] == slr.VERDICT_KEEP


# --------------------------------------------------------------- the bounds

def test_search_budget_is_reported_never_silently_unlinked():
    rows = [_row('event', f'r{i}', 'x', WILDWOOD, f'unmatched subject {i}')
            for i in range(4)]
    actions, stats = slr.plan_repairs(rows, *_mailbox(), max_searches=2)
    verdicts = [a['verdict'] for a in actions]
    assert verdicts.count(slr.VERDICT_UNLINK) == 2
    # The rows we never got to are NOT unlinked on a question we did
    # not ask.
    assert verdicts.count(slr.VERDICT_UNPROVABLE) == 2
    assert stats['searches'] == 2


def test_max_ids_caps_the_mailbox_reads():
    rows = [_row('event', f'r{i}', 'x', f'msg_{i}', 'whatever')
            for i in range(10)]
    _, stats = slr.plan_repairs(rows, *_mailbox(), max_ids=3)
    assert stats['ids_read'] <= 3
    assert stats['out_of_scope'] == 7


def test_one_message_is_read_once_however_many_rows_cite_it():
    reads = []

    def real_subject_for(gid):
        reads.append(gid)
        return (REAL_SUBJECTS.get(gid), gid in REAL_SUBJECTS)

    _, find = _mailbox()
    rows = [_row('event', f'r{i}', 'x', WILDWOOD, REAL_SUBJECTS[WILDWOOD])
            for i in range(5)]
    slr.plan_repairs(rows, real_subject_for, find)
    assert reads == [WILDWOOD]


# ---------------------------------------------------------------- the write

def test_dry_run_writes_nothing():
    class Boom:
        def set_row_source_email_id(self, *a, **k):
            raise AssertionError('a dry run must not write')

    actions = [{'verdict': slr.VERDICT_RELINK, 'kind': 'event',
                'row_id': 'r1', 'to_id': PARTY}]
    assert slr.apply_repairs(Boom(), 'u1', actions, execute=False) == {
        'relink': 0, 'unlink': 0, 'failed': 0}


def test_execute_relinks_and_unlinks_a_real_row():
    from database import Database
    import tempfile
    import os as _os
    _os.environ['DATABASE_PATH'] = tempfile.mktemp(suffix='.db')
    db = Database()
    uid = str(uuid.uuid4())
    ev, ac = str(uuid.uuid4()), str(uuid.uuid4())
    with db._connection() as c:
        c.execute('INSERT INTO users (id, email, google_id) VALUES (?,?,?)',
                  (uid, f'{uid}@example.com', 'g-' + uid))
        c.execute("INSERT INTO pending_events (event_id, user_id, title, "
                  "start_time, source_email_id, source_subject) "
                  "VALUES (?,?,?,?,?,?)",
                  (ev, uid, 'party', '2026-09-11 16:00:00', WILDWOOD,
                   REAL_SUBJECTS[PARTY]))
        c.execute("INSERT INTO action_items (item_id, user_id, task, "
                  "source_email_id, source_subject) VALUES (?,?,?,?,?)",
                  (ac, uid, 'swim', WILDWOOD, 'Swim tryouts moved'))

    actions = [
        {'verdict': slr.VERDICT_RELINK, 'kind': 'event', 'row_id': ev,
         'to_id': PARTY},
        {'verdict': slr.VERDICT_UNLINK, 'kind': 'action', 'row_id': ac,
         'to_id': ''},
    ]
    applied = slr.apply_repairs(db, uid, actions, execute=True)
    assert applied == {'relink': 1, 'unlink': 1, 'failed': 0}

    with db._connection() as c:
        c.row_factory = sqlite3.Row
        e = c.execute('SELECT source_email_id, source_subject FROM '
                      'pending_events WHERE event_id = ?', (ev,)).fetchone()
        a = c.execute('SELECT source_email_id, source_subject FROM '
                      'action_items WHERE item_id = ?', (ac,)).fetchone()
    assert e['source_email_id'] == PARTY
    assert a['source_email_id'] is None
    # The subject survives an unlink — it is what the button searches on.
    assert a['source_subject'] == 'Swim tryouts moved'


def test_a_repair_cannot_reach_another_customers_row():
    from database import Database
    import tempfile
    import os as _os
    _os.environ['DATABASE_PATH'] = tempfile.mktemp(suffix='.db')
    db = Database()
    mine, theirs = str(uuid.uuid4()), str(uuid.uuid4())
    ev = str(uuid.uuid4())
    with db._connection() as c:
        for u in (mine, theirs):
            c.execute('INSERT INTO users (id, email, google_id) '
                      'VALUES (?,?,?)', (u, f'{u}@example.com', 'g-' + u))
        c.execute("INSERT INTO pending_events (event_id, user_id, title, "
                  "start_time, source_email_id) VALUES (?,?,?,?,?)",
                  (ev, theirs, 'not yours', '2026-09-11 16:00:00',
                   WILDWOOD))
    assert db.set_row_source_email_id('event', ev, PARTY,
                                      user_id=mine) is False
    with db._connection() as c:
        got = c.execute('SELECT source_email_id FROM pending_events '
                        'WHERE event_id = ?', (ev,)).fetchone()[0]
    assert got == WILDWOOD


@pytest.mark.parametrize('kind', ['', 'user', 'digest', None, 'events'])
def test_an_unknown_row_kind_is_refused(kind):
    from database import Database
    import tempfile
    import os as _os
    _os.environ['DATABASE_PATH'] = tempfile.mktemp(suffix='.db')
    assert Database().set_row_source_email_id(kind, 'r1', PARTY) is False


def test_both_backends_expose_the_same_setter():
    """Measurement-parity rule: SQLite and the dark Postgres twin must
    not drift on which rows are repairable.

    Grepped, not imported: psycopg2 is not installed in CI, which is why
    every other parity test in this repo reads the source text.
    """
    import pathlib
    import database
    sqlite_src = pathlib.Path('database.py').read_text()
    pg_src = pathlib.Path('database_pg.py').read_text()
    for src in (sqlite_src, pg_src):
        assert 'def set_row_source_email_id' in src
    # The kind->table map is IMPORTED by the Postgres twin, not
    # re-listed, so a new row kind cannot reach one backend only.
    pg_method = pg_src.split('def set_row_source_email_id', 1)[1][:1200]
    assert '_SOURCE_LINK_TABLES' in pg_method
    assert 'from database import Database' in pg_method
    assert set(database.Database._SOURCE_LINK_TABLES) == {'event', 'action'}


# ------------------------------------------------------------- the comparer

@pytest.mark.parametrize('claimed,real,expected', [
    ('Picture Day Thursday', 'Picture Day Thursday', True),
    ('picture   day  thursday', 'Picture Day Thursday', True),
    ('Picture Day', 'Fwd: Picture Day Thursday', True),
    ('Picture Day Thursday', 'Picture Day', True),
    ('Picture Day', 'Field Day', False),
    ('', 'Picture Day', False),
    ('Picture Day', '', False),
    ('Picture Day', None, False),
])
def test_subjects_agree(claimed, real, expected):
    assert slr.subjects_agree(claimed, real) is expected


# ----------------------------------------------- the endpoint's Gmail seam
#
# plan_repairs is pure and well covered above. The bug that ships is the
# one in the glue: #291's freeze bug lived in the one gate its suite never
# walked end to end. These drive _run_source_link_repair against a fake
# Gmail service, so the query we send and the second read we do on every
# candidate are pinned.

class _FakeGmail:
    """Minimal stand-in for the googleapiclient Gmail service."""

    def __init__(self, subjects, search_returns):
        self.subjects = subjects
        self.search_returns = search_returns
        self.queries = []
        self.gets = []

    # service.users().messages().get(...).execute()
    def users(self):
        return self

    def messages(self):
        return self

    def get(self, userId, id, format, metadataHeaders):
        self.gets.append(id)
        if id not in self.subjects:
            raise RuntimeError('not found')
        return _Exec({'payload': {'headers': [
            {'name': 'Subject', 'value': self.subjects[id]}]}})

    def list(self, userId, q, maxResults):
        self.queries.append(q)
        ids = self.search_returns.get(q, [])
        return _Exec({'messages': [{'id': i} for i in ids]})


class _Exec:
    def __init__(self, payload):
        self._payload = payload

    def execute(self):
        return self._payload


def test_endpoint_helper_relinks_through_a_real_gmail_shape(monkeypatch):
    import web_server
    subjects = {WILDWOOD: REAL_SUBJECTS[WILDWOOD],
                PARTY: REAL_SUBJECTS[PARTY]}
    query = 'subject:("%s")' % REAL_SUBJECTS[PARTY]
    fake = _FakeGmail(subjects, {query: [PARTY]})

    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid: 'creds')
    import googleapiclient.discovery as _disc
    monkeypatch.setattr(_disc, 'build', lambda *a, **k: fake)

    rows = [_row('event', 'r-party', 'party', WILDWOOD,
                 REAL_SUBJECTS[PARTY])]

    class _NoWrite:
        def set_row_source_email_id(self, *a, **k):
            raise AssertionError('dry run must not write')

    out = web_server._run_source_link_repair(
        slr, _NoWrite(), 'u1', rows, max_ids=60, max_searches=40,
        execute=False)

    assert out['executed'] is False
    assert out['would_change'] == 1
    assert out['detail'][0]['verdict'] == slr.VERDICT_RELINK
    assert out['detail'][0]['to_id'] == PARTY
    # Every search candidate is re-read and its real subject compared —
    # Gmail's subject: operator is a word match, not an equality test.
    assert PARTY in fake.gets


def test_endpoint_helper_refuses_a_candidate_whose_subject_does_not_agree():
    """The search hit is not the proof; the second read is."""
    import web_server
    subjects = {WILDWOOD: REAL_SUBJECTS[WILDWOOD],
                'msg_decoy': 'Newsletter mentioning the library in passing'}
    claimed = 'Library day is Thursday - please return books'
    query = 'subject:("%s")' % claimed
    fake = _FakeGmail(subjects, {query: ['msg_decoy']})

    import googleapiclient.discovery as _disc
    real_build = _disc.build
    real_creds = web_server.get_user_credentials
    web_server.get_user_credentials = lambda uid: 'creds'
    _disc.build = lambda *a, **k: fake
    try:
        out = web_server._run_source_link_repair(
            slr, object(), 'u1',
            [_row('action', 'r1', 'library', WILDWOOD, claimed)],
            max_ids=60, max_searches=40, execute=False)
    finally:
        _disc.build = real_build
        web_server.get_user_credentials = real_creds

    # The decoy shares a word, not the subject, so it is refused and the
    # row degrades to a subject search rather than gaining a new wrong id.
    assert out['detail'][0]['verdict'] == slr.VERDICT_UNLINK


def test_endpoint_helper_says_so_when_there_are_no_credentials():
    import web_server
    real_creds = web_server.get_user_credentials
    web_server.get_user_credentials = lambda uid: None
    try:
        out = web_server._run_source_link_repair(
            slr, object(), 'u1', [], max_ids=1, max_searches=1,
            execute=False)
    finally:
        web_server.get_user_credentials = real_creds
    assert 'no Gmail credentials' in out['error']


# ------------------------------------------------- the render-time guard
#
# The repair drawer cleans what is stored. This keeps TOMORROW'S letter
# honest while that cleanup is pending, using only rows already in hand:
# writer rule 9 makes source_subject the email's verbatim subject line,
# so rows genuinely from one newsletter share it and wrongly-collapsed
# rows do not.

def _parsed(*rows):
    return {'events': [r for r in rows if r.get('_k') != 'a'],
            'action_items': [r for r in rows if r.get('_k') == 'a']}


def _r(gid, subject, title='row', kind='e'):
    return {'_k': kind, 'title': title, 'gmail_id': gid,
            'source_subject': subject}


def test_lcfreeman_conflict_is_resolved_in_the_letter_itself():
    """Her three rows, one id, three different subjects. The enrichment
    email is in today's window, so the class row keeps the link and the
    other two fall back to a search for their own subject."""
    p = _parsed(
        _r(WILDWOOD, 'Library day is Thursday - please return books',
           'Return library books', kind='a'),
        _r(WILDWOOD, REAL_SUBJECTS[WILDWOOD], 'Junior Mystery Adventures'),
        _r(WILDWOOD, REAL_SUBJECTS[PARTY], "Maddie's party"),
    )
    emails = [{'gmail_id': WILDWOOD, 'subject': REAL_SUBJECTS[WILDWOOD]}]
    slr.resolve_render_conflicts(p, emails)

    rows = p['events'] + p['action_items']
    by_title = {r['title']: r for r in rows}
    assert by_title['Junior Mystery Adventures']['gmail_id'] == WILDWOOD
    assert by_title['Return library books']['gmail_id'] == ''
    assert by_title["Maddie's party"]['gmail_id'] == ''
    # Every row keeps its subject, so every row keeps a button.
    assert all(r['source_subject'] for r in rows)


def test_a_newsletter_fanning_into_several_rows_keeps_every_link():
    """The common case. The guard must not cost it anything."""
    subj = 'Girl Scouts council news for September'
    p = _parsed(_r('msg_gs', subj, 'craft event'),
                _r('msg_gs', subj, 'rewards due Oct 26'),
                _r('msg_gs', subj, 'Media Squad cohort'),
                _r('msg_gs', subj, 'retail shop open', kind='a'))
    slr.resolve_render_conflicts(p, [{'gmail_id': 'msg_gs',
                                      'subject': subj}])
    rows = p['events'] + p['action_items']
    assert all(r['gmail_id'] == 'msg_gs' for r in rows)


def test_a_trimmed_subject_in_the_same_group_is_not_a_conflict():
    """Same email, slightly different renderings, still one source."""
    p = _parsed(_r('msg_gs', 'Girl Scouts council news for September'),
                _r('msg_gs', 'Girl Scouts council news'))
    slr.resolve_render_conflicts(p, [])
    # Two distinct strings, so the group IS examined; neither can be
    # proven without the window, so both drop to their own search
    # rather than one silently winning.
    assert [r['gmail_id'] for r in p['events']] == ['', '']
    assert all(r['source_subject'] for r in p['events'])


def test_when_the_email_is_not_in_todays_window_nobody_is_guessed():
    p = _parsed(_r(WILDWOOD, 'Subject A'), _r(WILDWOOD, 'Subject B'))
    slr.resolve_render_conflicts(p, [])
    assert [r['gmail_id'] for r in p['events']] == ['', '']


def test_a_row_with_no_subject_keeps_its_link_rather_than_losing_the_button():
    """The window proves this id is the enrichment mail, so the party
    row is contradicted and drops even though it is the only claim in
    its group. The subject-less row has nothing to search on, so it
    keeps the link — a maybe-wrong button beats no button."""
    p = _parsed(_r(WILDWOOD, REAL_SUBJECTS[PARTY], 'party'),
                _r(WILDWOOD, '', 'no subject on this one'))
    slr.resolve_render_conflicts(
        p, [{'gmail_id': WILDWOOD, 'subject': REAL_SUBJECTS[WILDWOOD]}])
    by_title = {r['title']: r for r in p['events']}
    assert by_title['party']['gmail_id'] == ''
    assert by_title['no subject on this one']['gmail_id'] == WILDWOOD


def test_one_row_alone_on_an_id_it_contradicts_still_drops():
    """No second claim to compare against — the window is the proof."""
    p = _parsed(_r(WILDWOOD, REAL_SUBJECTS[PARTY], 'party'))
    slr.resolve_render_conflicts(
        p, [{'gmail_id': WILDWOOD, 'subject': REAL_SUBJECTS[WILDWOOD]}])
    assert p['events'][0]['gmail_id'] == ''
    assert p['events'][0]['source_subject'] == REAL_SUBJECTS[PARTY]


def test_one_row_alone_on_an_id_it_agrees_with_is_untouched():
    p = _parsed(_r(WILDWOOD, REAL_SUBJECTS[WILDWOOD], 'class'))
    slr.resolve_render_conflicts(
        p, [{'gmail_id': WILDWOOD, 'subject': REAL_SUBJECTS[WILDWOOD]}])
    assert p['events'][0]['gmail_id'] == WILDWOOD


def test_rows_with_no_link_at_all_are_untouched():
    p = _parsed(_r('', 'Subject A'), _r('', 'Subject B'))
    slr.resolve_render_conflicts(p, [])
    assert [r['gmail_id'] for r in p['events']] == ['', '']


def test_the_guard_is_wired_into_both_send_paths_and_fails_open():
    """A guard nobody calls is the bug this whole thread is about."""
    import pathlib
    src = pathlib.Path('oneshot_digest.py').read_text()
    # Both the fleet path and the one-brain path.
    assert src.count('_resolve_source_link_conflicts(parsed, emails)') == 2
    wrapper = src.split('def _resolve_source_link_conflicts', 1)[1][:900]
    # It may only ever remove a link it cannot justify, so an exception
    # must leave today's behaviour rather than cost a family a letter.
    assert 'fail-open' in wrapper
    assert 'return parsed' in wrapper


# ------------------------------------------------- the content check (shadow)
#
# 1.0 stamped gmail_id off the loop variable, so a link was a fact. 2.0
# asks the model which EMAIL a row came from, so it became an opinion —
# and when the model is wrong, source_subject is stamped from that same
# wrong email, leaving the stored pair self-consistent. lcfreeman's
# 2026-09-01 audit: 352 rows agreed with their stored subject while her
# delivered letter still had a party opening an enrichment newsletter.
# Only the row's own WORDS can catch that.

ENRICHMENT = {
    'gmail_id': WILDWOOD,
    'subject': 'Wildwood ASE: Junior Mystery Adventures',
    'body': ('Wildwood After School Enrichment is pleased to offer Junior '
             'Mystery Adventures on Thursdays 3:00-4:00 PM through '
             'November 19 (no class November 5). Register through '
             'CommunityPass.'),
}

NEWSLETTER = {
    'gmail_id': 'msg_news',
    'subject': 'School & Community News: Week of August 13, 2026',
    'body': ('Register for Morning Mandarin at Beach Elementary. Piedmont '
             'Makers: Destination Imagination fall team-based creative '
             'challenge. 2026 Fall Ball baseball and softball registration '
             'now open. Novas Hoops Girls Basketball Fall League grades '
             '3-8. Thrifting Fun at the DBFL Bag Sale. 2026 Chalk Art '
             'Festival.'),
}


def test_the_birthday_party_is_caught():
    """Her complaint, in one assertion."""
    verdict, detail = slr.link_support(
        {'title': "Maddie's Squishy Dumpling Birthday Party"}, ENRICHMENT)
    assert verdict == 'unsupported'
    missing = [t for t in detail['distinctive'] if t not in detail['found']]
    assert 'squishy' in missing and 'dumpling' in missing


def test_the_row_that_really_is_that_email_is_supported():
    verdict, _ = slr.link_support(
        {'title': 'Wildwood ASE: Junior Mystery Adventures first class'},
        ENRICHMENT)
    assert verdict == 'supported'


@pytest.mark.parametrize('title', [
    'Register for Morning Mandarin at Beach Elementary',
    'Register for Piedmont Makers: Destination Imagination',
    'Register for 2026 Fall Ball (baseball/softball)',
    'Register for Novas Hoops Girls Basketball Fall League (grades 3-8)',
    'Thrifting Fun at the DBFL Bag Sale',
    '2026 Chalk Art Festival',
])
def test_one_newsletter_fanning_into_many_rows_is_never_dropped(title):
    """The 17-row case from her real account. A false drop here costs a
    working link, which is the one thing this must not do."""
    verdict, _ = slr.link_support({'title': title}, NEWSLETTER)
    assert verdict == 'supported'


def test_a_row_with_nothing_distinctive_gets_no_opinion():
    """"Return library books on library day" leaves two words after the
    boilerplate filter. Below the floor the check declines to judge —
    a safe miss, never a wrong drop."""
    verdict, _ = slr.link_support(
        {'title': 'Return library books on library day'}, ENRICHMENT)
    assert verdict == 'insufficient'


def test_generic_school_words_alone_are_not_evidence():
    verdict, _ = slr.link_support(
        {'title': 'First day of school registration form due'}, ENRICHMENT)
    assert verdict == 'insufficient'


def test_the_audit_changes_nothing():
    """Report-only is the whole point: the last two fixes on this bug
    acted on an assumption that turned out to be false."""
    rows = [{'title': "Maddie's Squishy Dumpling Birthday Party",
             'gmail_id': WILDWOOD}]
    parsed = {'events': rows, 'action_items': []}
    before = [dict(r) for r in rows]
    out = slr.audit_link_support(parsed, [ENRICHMENT])
    assert out['unsupported'] == 1
    assert rows == before          # not one field touched


def test_a_row_whose_email_is_not_in_the_window_is_never_judged():
    """The honest limit: no text to check against, so no opinion."""
    parsed = {'events': [{'title': 'Something specific and distinctive',
                          'gmail_id': 'msg_from_last_month'}],
              'action_items': []}
    out = slr.audit_link_support(parsed, [ENRICHMENT])
    assert out['email_not_in_window'] == 1
    assert out['unsupported'] == 0


def test_the_shadow_is_wired_in_and_cannot_break_a_letter():
    import pathlib
    src = pathlib.Path('oneshot_digest.py').read_text()
    assert '_audit_source_link_support(parsed, emails)' in src
    wrapper = src.split('def _audit_source_link_support', 1)[1][:1400]
    assert 'REPORT ONLY' in wrapper
    assert 'shadow skipped' in wrapper
