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


# ------------------------------------------------------ the content gate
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


# ------------------------------------------ the first live morning's drops
#
# 2026-09-02, pre-build sweep: 40 letters, 421 checkable links, 102
# dropped. Most were right. These were not, and each names a class the
# rule had to learn: the school's own mail never names the school; the
# writer's imperative verb is framing, not evidence; a possessive is the
# same word; one missing word on a short title is paraphrase.

def _sup(title, subject, body, sender=''):
    return slr.link_support({'title': title},
                            {'subject': subject, 'body': body,
                             'sender': sender})[0]


def test_the_kid_pill_is_attribution_not_evidence():
    # Third live morning (2026-09-04): a class-wide reminder never names
    # the kid; the writer put the name in. Counting it as a missing word
    # dropped the right link twice.
    row = {'title': 'Send Reid with name tag, backpack, and extra clothes',
           'child': 'Reid'}
    em = {'subject': 'First Day of School Reminders',
          'body': 'Please send your child with a name tag and a backpack.'}
    assert slr.link_support(row, em)[0] == 'supported'
    assert slr.link_support({'title': row['title']}, em)[0] == 'unsupported'
    troop = {'title': 'Register Isabelle for Girl Scouts troop 32605',
             'child': 'Isabelle'}
    assert slr.link_support(troop, {
        'subject': 'Fwd: GS planning meeting recap',
        'body': 'Troop 32605 meets Thursdays; registration is open.'})[0] == 'supported'
    # The kid's name cannot carry a row the email does not support.
    assert slr.link_support(
        {'title': "Confirm Simon's NYC Schools Account (NYCSA) is active",
         'child': 'Simon'},
        {'subject': 'Welcome to Pre-K-Group B',
         'body': 'We are so excited to welcome Simon to Group B!'}
    )[0] == 'unsupported'


def test_framing_words_are_not_evidence():
    # "Speak with Eddie's physician about the NYS meningococcal
    # requirement" was dropped from "Meningococcal Vaccine is due":
    # speak / about / the kid were the missing words.
    assert slr.link_support(
        {'title': "Speak with Eddie's physician about the NYS "
                  "meningococcal requirement", 'child': 'Eddie'},
        {'subject': 'Meningococcal Vaccine is due',
         'body': 'New York State requires the meningococcal vaccine for '
                 '7th grade. Please have your doctor complete the form.'}
    )[0] == 'supported'
    assert 'when' in slr._STOPWORDS and 'about' in slr._STOPWORDS
    assert 'speak' in slr._IMPERATIVE and 'enroll' in slr._IMPERATIVE


def test_the_senders_own_name_is_evidence():
    # Second live morning (2026-09-03): Jodi's Gym's "Classes Start Next
    # Week" never says "Jodi" in its body, and the link was dropped.
    assert _sup("Register for Jodi's Gym Fall 2026-2027 classes",
                "Classes Start Next Week - Don't Miss Out!",
                'Fall session begins Monday. See you at the gym!') == 'unsupported'
    assert _sup("Register for Jodi's Gym Fall 2026-2027 classes",
                "Classes Start Next Week - Don't Miss Out!",
                'Fall session begins Monday. See you at the gym!',
                sender="Jodi's Gym <hello@jodisgym.com>") == 'supported'
    assert _sup('Jumping Jax: Wednesday mornings at Brownstone',
                'Schedule for the fall', 'Here is our fall schedule.',
                sender='Jumping Jax <info@jumpingjax.com>') == 'supported'


def test_the_sender_does_not_rescue_a_strangers_row():
    # Lauren's party row pinned to the enrichment newsletter: the org
    # is not in the title, so its From header proves nothing.
    assert _sup("Maddie's Squishy Dumpling Birthday Party",
                'Fall Enrichment Classes',
                'Enrichment registration opens Monday.',
                sender='Wildwood Afterschool Enrichment <ase@wildwood.org>'
                ) == 'unsupported'


def test_a_same_org_email_about_something_else_is_still_caught():
    assert _sup("Register Cameron for O'Leary's Gymnastics fall 2026-2027 classes",
                'Holiday hours', 'The gym is closed Monday for Labor Day.',
                sender="O'Leary's Gymnastics <hi@olearysgym.com>"
                ) == 'unsupported'


def test_store_cleanup_reads_the_sender_when_given_one():
    rows = [{'kind': 'action', 'id': 1, 'user_id': 7,
             'label': "Register for Jodi's Gym Fall 2026-2027 classes",
             'source_email_id': 'g1'}]
    # A real body, not a stub: this test is about the SENDER arm, and a
    # body too thin to disagree with is excused before that arm is
    # reached (body_is_a_stub).
    body = ('Our fall session begins next week and we are excited to see '
            'everyone back in the gym. Please arrive ten minutes early '
            'for the first class.')
    two = lambda gid: ("Classes Start Next Week", body)
    three = lambda gid: ("Classes Start Next Week", body,
                         "Jodi's Gym <hello@jodisgym.com>")
    a2, s2 = slr.plan_content_repairs(rows, two)
    a3, s3 = slr.plan_content_repairs(rows, three)
    assert s2['unsupported'] == 1 and len(a2) == 1
    assert s3['supported'] == 1 and a3 == []


def test_the_schools_own_mail_never_names_the_school():
    assert _sup('East Side Elementary: Yom Kippur — schools closed',
                'Accepted: Yom Kippur - Schools Closed @ Mon Sep 21',
                'Yom Kippur - Schools Closed. Accepted.') == 'supported'


def test_a_prefix_with_no_substance_behind_it_gets_no_opinion():
    assert _sup('East Side Elementary: first day of school',
                'Accepted: First Day of School (NYC Public Schools)',
                'First Day of School. Accepted.') == 'insufficient'


def test_but_a_distinctive_program_prefix_still_counts():
    """"GYFL Flag Football: first practice" against a special-ed teacher's
    introduction. GYFL IS the evidence and it is absent."""
    assert _sup('GYFL Flag Football: first practice',
                'Re: Introduction Letter: Mrs. Hobson',
                'Hello, I am Mrs Hobson, your special education teacher.'
                ) == 'unsupported'


def test_the_writers_imperative_verb_is_not_evidence():
    assert _sup("Add funds to Jasper's MySchoolBucks lunch account",
                'MySchoolBucks Low Balance Notification - 1st Notice',
                "Jasper's meal account balance is low. Add money today."
                ) == 'supported'


def test_a_possessive_is_the_same_word():
    assert _sup("Check on Luna's three unscored past-due assignments",
                "LUNA ROSALIE KNIGHTSTON's Grading Notification",
                'Luna has 3 assignments past due, not yet scored.'
                ) == 'supported'


def test_one_missing_word_on_a_short_title_is_paraphrase():
    assert _sup('JV tennis: practice cancelled', 'NO JVV practice this week',
                'There is no JV practice this week.') == 'supported'


def test_a_different_email_is_still_caught():
    assert _sup('HaRo Referral Meeting at Grassland Middle School',
                'Social Studies', 'Social studies homework is due Friday.'
                ) == 'unsupported'
    assert _sup('Walnut Grove Elementary: 2nd grade spelling test',
                'Health Screening Permission Reminder 2026-2027',
                'Please return the health screening permission slip.'
                ) == 'unsupported'


def test_generic_school_words_alone_are_not_evidence():
    verdict, _ = slr.link_support(
        {'title': 'First day of school registration form due'}, ENRICHMENT)
    assert verdict == 'insufficient'


def test_the_gate_drops_the_party_link_and_its_wrong_subject():
    """Her complaint, end to end: the row loses the wrong link, and the
    subject stamped from that same wrong email goes with it (night of
    2026-09-01: a kept subject became a search for the WRONG email)."""
    row = {'title': "Maddie's Squishy Dumpling Birthday Party",
           'gmail_id': WILDWOOD, 'source_subject': ENRICHMENT['subject']}
    parsed = {'events': [row], 'action_items': []}
    out = slr.enforce_link_support(parsed, [ENRICHMENT], act=True)
    assert out['dropped'] == 1
    assert row['gmail_id'] == ''
    assert row['source_subject'] == ''


def test_the_gate_leaves_a_supported_link_alone():
    row = {'title': 'Wildwood ASE: Junior Mystery Adventures first class',
           'gmail_id': WILDWOOD}
    slr.enforce_link_support({'events': [row], 'action_items': []},
                             [ENRICHMENT], act=True)
    assert row['gmail_id'] == WILDWOOD


def test_shadow_mode_changes_nothing():
    """SOURCE_LINK_CONTENT_GATE=0 turns the gate back into a log line."""
    row = {'title': "Maddie's Squishy Dumpling Birthday Party",
           'gmail_id': WILDWOOD}
    out = slr.enforce_link_support({'events': [row], 'action_items': []},
                                   [ENRICHMENT], act=False)
    assert out['unsupported'] == 1 and out['dropped'] == 0
    assert row['gmail_id'] == WILDWOOD


def test_kill_switch(monkeypatch):
    monkeypatch.delenv('SOURCE_LINK_CONTENT_GATE', raising=False)
    assert slr.content_gate_enabled() is True
    monkeypatch.setenv('SOURCE_LINK_CONTENT_GATE', '0')
    assert slr.content_gate_enabled() is False


def test_a_row_whose_email_is_not_in_the_window_is_never_judged():
    """The honest limit at send time: no text to check against, so no
    opinion. The store cleanup below is what reaches those."""
    row = {'title': 'Something specific and distinctive',
           'gmail_id': 'msg_from_last_month'}
    out = slr.enforce_link_support({'events': [row], 'action_items': []},
                                   [ENRICHMENT], act=True)
    assert out['email_not_in_window'] == 1
    assert row['gmail_id'] == 'msg_from_last_month'


def test_the_gate_is_wired_into_both_send_paths_and_fails_open():
    import pathlib
    import oneshot_digest
    src = pathlib.Path('oneshot_digest.py').read_text()
    assert src.count('_gate_source_links(parsed, emails)') == 2
    parsed = {'events': [{'title': 'Keep this row'}], 'action_items': []}
    original = slr.enforce_link_support
    try:
        slr.enforce_link_support = lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError('gate unavailable'))
        assert oneshot_digest._gate_source_links(parsed, []) is parsed
        assert parsed['events'][0]['title'] == 'Keep this row'
    finally:
        slr.enforce_link_support = original
    # The subject-conflict guard is gone: it could not catch the case.
    assert '_resolve_source_link_conflicts' not in src
    assert 'resolve_render_conflicts' not in pathlib.Path(
        'source_link_repair.py').read_text()


# ---------------------------------------------------------- the quote arm
#
# The strongest proof: a phrase copied verbatim from the source email is
# in that email and nowhere else. A phrase the model invented is in no
# email and proves nothing -- the failure mode we want.

def test_a_verbatim_quote_finds_exactly_the_invitation():
    party = {'gmail_id': PARTY, 'subject': REAL_SUBJECTS[PARTY],
             'body': ("You're invited! Maddie is turning 7 and we're "
                      "having a Squishy Dumpling party at Dumpling Time, "
                      "Friday September 11, 4-6 PM. No gifts please.")}
    hits = slr.find_by_quote('Squishy Dumpling party at Dumpling Time',
                             [ENRICHMENT, NEWSLETTER, party])
    assert [h['gmail_id'] for h in hits] == [PARTY]


def test_a_made_up_quote_matches_nothing():
    assert slr.find_by_quote('this phrase was never written anywhere',
                             [ENRICHMENT, NEWSLETTER]) == []


def test_a_two_word_quote_is_too_short_to_prove_anything():
    assert slr.find_by_quote('Junior Mystery', [ENRICHMENT]) == []


# --------------------------------------------- the same email, more than once

_NOTE_BODY = ('Hillcrest Weekly Bulletin. The Fall Festival is Saturday, '
              'October 24 at 10:00 AM on the back field. The PTO.')
_SENDER = 'PTO <pto@hillcrest.example>'
_T1 = 'Mon, 12 Oct 2026 08:00:00 -0400'
_T2 = 'Mon, 12 Oct 2026 15:30:00 -0400'


def _note(gid, sent, body=_NOTE_BODY, mailbox='family-a', subject='Weekly Bulletin',
          sender=_SENDER):
    return {'gmail_id': gid, 'subject': subject, 'body': body, 'sender': sender,
            'received_at': sent, 'source_mailbox_user_id': mailbox}


def _forward_body(words='FYI, in case you missed it.', from_line=None,
                  subject='Weekly Bulletin', after='', original=_NOTE_BODY):
    from_line = from_line or 'PTO <pto@hillcrest.example>'
    return ('%s\n\n---------- Forwarded message ---------\n'
            'From: %s\nDate: Mon, Oct 12, 2026 at 8:00 AM\n'
            'Subject: %s\nTo: Family <family@example.com>\n\n%s\n%s'
            % (words, from_line, subject, original, after))


def test_the_first_of_an_identical_resend_is_the_original_in_either_order():
    first = _note('m-1', _T1)
    again = _note('m-2', _T2)
    assert slr.original_among_copies([first, again]) is first
    assert slr.original_among_copies([again, first]) is first


def test_a_tie_on_the_receipt_instant_goes_to_the_smaller_id_in_either_order():
    a = _note('m-1', _T1)
    b = _note('m-2', _T1)
    assert slr.original_among_copies([a, b]) is a
    assert slr.original_among_copies([b, a]) is a


def test_hits_with_no_mailbox_stamp_have_no_original():
    one = _note('m-1', _T1, mailbox='')
    other = _note('m-2', _T2, mailbox='')
    assert slr.original_among_copies([one, other]) is None
    one.pop('source_mailbox_user_id')
    other.pop('source_mailbox_user_id')
    assert slr.original_among_copies([one, other]) is None


def test_different_mailbox_ids_without_a_stamp_have_no_original():
    one = _note('m-1', _T1, mailbox='')
    other = _note('m-2', _T2, mailbox='')
    one['mailbox_user_id'] = 'family-a'
    other['mailbox_user_id'] = 'family-b'
    assert slr.original_among_copies([one, other]) is None


def test_a_conflicting_mailbox_id_on_one_hit_has_no_original():
    one = _note('m-1', _T1)
    other = _note('m-2', _T2)
    other['mailbox_user_id'] = 'family-b'
    assert slr.original_among_copies([one, other]) is None
    other.pop('mailbox_user_id')
    other['user_id'] = 'family-b'
    assert slr.original_among_copies([one, other]) is None


def test_a_matching_extra_owner_key_is_fine():
    one = _note('m-1', _T1)
    other = _note('m-2', _T2)
    other['mailbox_user_id'] = 'family-a'
    assert slr.original_among_copies([one, other]) is one


def test_copies_from_two_stamped_mailboxes_have_no_original():
    one = _note('m-1', _T1)
    other = _note('m-2', _T2, mailbox='family-b')
    assert slr.original_among_copies([one, other]) is None


def test_a_hit_with_no_message_id_has_no_original():
    one = _note('m-1', _T1)
    other = _note('', _T2)
    assert slr.original_among_copies([one, other]) is None


def test_two_hits_sharing_a_message_id_have_no_original():
    one = _note('m-1', _T1)
    other = _note('m-1', _T2)
    assert slr.original_among_copies([one, other]) is None


def test_a_hit_with_no_readable_receipt_time_has_no_original():
    one = _note('m-1', _T1)
    other = _note('m-2', '')
    assert slr.original_among_copies([one, other]) is None


def test_a_tiny_body_is_not_enough_to_call_a_copy():
    one = _note('m-1', _T1, body='See you Saturday.')
    other = _note('m-2', _T2, body='See you Saturday.')
    assert slr.original_among_copies([one, other]) is None


def test_fewer_than_two_hits_have_no_original():
    assert slr.original_among_copies([]) is None
    assert slr.original_among_copies([_note('m-1', _T1)]) is None


def test_the_same_body_under_a_different_subject_has_no_original():
    one = _note('m-1', _T1)
    other = _note('m-2', _T2, subject='Something else entirely')
    assert slr.original_among_copies([one, other]) is None


def test_a_verified_forward_with_a_harmless_note_is_a_copy():
    original = _note('m-1', _T1)
    forward = _note('m-2', 'Tue, 13 Oct 2026 18:00:00 -0400',
                    body=_forward_body(), sender='Friend <friend@example.com>',
                    subject='Fwd: Weekly Bulletin')
    assert slr.original_among_copies([forward, original]) is original
    assert slr.original_among_copies([original, forward]) is original


def test_a_forward_whose_own_words_say_the_time_changed_has_no_original():
    original = _note('m-1', _T1)
    forward = _note('m-2', _T2, body=_forward_body(
        words='FYI the time has changed to 11:00 AM'))
    assert slr.original_among_copies([original, forward]) is None


def test_a_forward_with_a_change_word_but_no_digit_has_no_original():
    original = _note('m-1', _T1)
    forward = _note('m-2', _T2, body=_forward_body(words='It was rescheduled.'))
    assert slr.original_among_copies([original, forward]) is None


def test_a_forward_with_a_long_note_has_no_original():
    original = _note('m-1', _T1)
    forward = _note('m-2', _T2, body=_forward_body(words='Hello there. ' * 20))
    assert slr.original_among_copies([original, forward]) is None


def test_a_forward_whose_header_names_another_sender_has_no_original():
    original = _note('m-1', _T1)
    forward = _note('m-2', _T2, body=_forward_body(
        from_line='Someone Else <other@elsewhere.example>'))
    assert slr.original_among_copies([original, forward]) is None


def test_a_forward_whose_header_names_another_subject_has_no_original():
    original = _note('m-1', _T1)
    forward = _note('m-2', _T2, body=_forward_body(subject='Library News'))
    assert slr.original_among_copies([original, forward]) is None


def test_a_forward_with_a_line_added_after_the_text_has_no_original():
    original = _note('m-1', _T1)
    forward = _note('m-2', _T2, body=_forward_body(after='Also bring chairs.'))
    assert slr.original_among_copies([original, forward]) is None


def test_a_reply_quoting_the_whole_old_bulletin_has_no_original():
    original = _note('m-1', _T1)
    reply = _note('m-2', _T2,
                  body='Correction: the festival is at noon. ' + _NOTE_BODY)
    assert slr.original_among_copies([original, reply]) is None


def test_two_different_emails_sharing_a_phrase_have_no_original():
    one = _note('m-1', _T1)
    other = _note('m-2', 'Tue, 13 Oct 2026 08:00:00 -0400',
                  body='A different newsletter. The Fall Festival is Saturday, '
                       'October 24 at 10:00 AM on the back field. Library news.')
    assert slr.original_among_copies([one, other]) is None


# ------------------------------------------ the switch, through the real call

_FEST_QUOTE = 'Fall Festival is Saturday, October 24 at 10:00 AM'


def _festival_row():
    return {'title': 'Fall Festival', 'date': '2026-10-24',
            'source_email_num': 1, 'source_quote': _FEST_QUOTE,
            'gmail_id': ''}


def test_a_copy_costs_the_row_its_link_while_the_switch_is_off(monkeypatch):
    import oneshot_digest as od
    monkeypatch.delenv('SAME_EVENT_REPAIR_ENABLED', raising=False)
    assert od.same_event_repair_enabled() is False
    parsed = {'events': [_festival_row()], 'action_items': []}
    od.attach_source_from_emails(
        parsed, [_note('m-1', _T1), _note('m-2', _T2)],
        require_subject_proof=True)
    assert parsed['events'][0]['gmail_id'] == ''


def test_a_copy_keeps_the_row_on_the_first_email_when_the_switch_is_on(monkeypatch):
    import oneshot_digest as od
    monkeypatch.setenv('SAME_EVENT_REPAIR_ENABLED', '1')
    assert od.same_event_repair_enabled() is True
    first = _note('m-1', _T1)
    again = _note('m-2', _T2)
    parsed = {'events': [_festival_row()], 'action_items': []}
    od.attach_source_from_emails(parsed, [again, first],
                                 require_subject_proof=True)
    assert parsed['events'][0]['gmail_id'] == 'm-1'


def test_the_switch_reads_only_the_listed_values(monkeypatch):
    import oneshot_digest as od
    for raw, want in (('1', True), ('TRUE', True), (' yes ', True),
                      ('on', True), ('0', False), ('', False),
                      ('off', False), ('2', False)):
        monkeypatch.setenv('SAME_EVENT_REPAIR_ENABLED', raw)
        assert od.same_event_repair_enabled() is want, raw


def test_the_writer_is_asked_for_the_quote_in_both_prompts():
    import pathlib
    for path in ('oneshot_digest.py', 'oneshot_prompt_variants.py'):
        src = pathlib.Path(path).read_text()
        assert src.count('"source_quote"') >= 2, path      # events + actions
        assert 'copied EXACTLY' in src, path


def test_the_quote_is_tried_before_the_email_number():
    import oneshot_digest as od
    party = {'gmail_id': PARTY, 'sender': 'parent@example.com',
             'subject': REAL_SUBJECTS[PARTY],
             'body': 'Squishy Dumpling party at Dumpling Time on Friday.'}
    parsed = {'events': [{
        'title': 'Birthday party', 'date': '2026-09-11',
        'source_email_num': 1, 'source_subject': ENRICHMENT['subject'],
        'source_quote': 'Squishy Dumpling party at Dumpling Time',
        'gmail_id': '',
    }], 'action_items': []}
    od.attach_source_from_emails(
        parsed, [ENRICHMENT, party], require_subject_proof=True)
    assert parsed['events'][0]['gmail_id'] == PARTY


# ------------------------------------------------- the store cleanup (once)

def test_content_repair_unlinks_the_party_row_in_the_store():
    """Rows minted before the gate: fetch the linked email's text and ask
    the same question."""
    def body_for(gid):
        if gid == WILDWOOD:
            return (ENRICHMENT['subject'], ENRICHMENT['body'])
        return None

    rows = [_row('event', 'r-party', "Maddie's Squishy Dumpling Birthday "
                 "Party", WILDWOOD, REAL_SUBJECTS[WILDWOOD]),
            _row('event', 'r-class', 'Wildwood ASE: Junior Mystery '
                 'Adventures first class', WILDWOOD,
                 REAL_SUBJECTS[WILDWOOD])]
    actions, stats = slr.plan_content_repairs(rows, body_for)
    assert stats['unsupported'] == 1 and stats['supported'] == 1
    assert [a['row_id'] for a in actions] == ['r-party']
    assert actions[0]['verdict'] == slr.VERDICT_UNLINK
    assert actions[0]['to_id'] == ''
    # Writable by the same apply path as the subject repair.
    assert actions[0]['verdict'] in slr.ACTING_VERDICTS


def test_content_repair_never_touches_an_unreadable_or_uncertain_row():
    rows = [_row('event', 'r1', 'Return library books on library day',
                 WILDWOOD, ''),
            _row('event', 'r2', 'Distinctive enough to judge alright',
                 'msg_gone', '')]
    actions, stats = slr.plan_content_repairs(
        rows, lambda g: (ENRICHMENT['subject'], ENRICHMENT['body'])
        if g == WILDWOOD else None)
    assert actions == []
    assert stats['insufficient'] == 1 and stats['unreadable'] == 1


# --- an email we cannot read is not an email that disagrees -------------
# Found in the first fleet cleanup report (2026-09-05): two rows that
# plainly belong to their email were queued to be cleared, because the
# email's substance lives in a file the light reader does not open.
# Scoped to the STORE cleanup, whose bodies come from that light reader.
# link_support itself is untouched -- at send time the bodies are the
# full ones the writer read and there is no stub class to protect.

def test_a_link_and_attachment_stub_cannot_prove_a_link_wrong():
    rows = [{'kind': 'event', 'id': 1, 'source_email_id': 'g1',
             'source_subject': 'Kindergarten 2026 Transition Schedule',
             'label': 'Kindergarten Transition Day (8:30am-11:30am, No Lunch)'}]

    def body_for(gid):
        return ('Kindergarten 2026 Transition Schedule',
                'The schedule is attached. https://example.org/sched.pdf',
                'Lower School <head@school.org>')

    actions, stats = slr.plan_content_repairs(rows, body_for)
    assert actions == []
    assert stats['thin_evidence'] == 1
    assert stats['unsupported'] == 0


def test_a_real_email_that_disagrees_is_still_cleared():
    rows = [{'kind': 'event', 'id': 2, 'source_email_id': 'g2',
             'source_subject': 'Wildwood Afterschool Enrichment',
             'label': "Maddie's Squishy Dumpling Birthday Party"}]

    def body_for(gid):
        return ('Wildwood Afterschool Enrichment Newsletter',
                'Welcome back to another year of afterschool enrichment '
                'at Wildwood. Registration for the fall session opens on '
                'Monday and closes at the end of the month. Classes meet '
                'in the gym on Tuesdays and in the art room on Thursdays.',
                'Wildwood ASE <ase@wildwood.org>')

    actions, stats = slr.plan_content_repairs(rows, body_for)
    assert len(actions) == 1
    assert actions[0]['verdict'] == slr.VERDICT_CONTENT_UNLINK
    assert stats.get('thin_evidence', 0) == 0


def test_a_short_human_email_can_still_prove_a_link_wrong():
    # 25 real words is the floor, and a genuinely short human note that
    # clears it must still count as evidence.
    rows = [{'kind': 'event', 'id': 3, 'source_email_id': 'g3',
             'source_subject': 'Practice tonight',
             'label': 'Emerald Bay Halloween All-Scout Weekend'}]

    def body_for(gid):
        return ('Practice tonight',
                'Reminder that practice is cancelled tonight because of '
                'the weather. We will make it up on Thursday at the usual '
                'time, same field, bring your own water bottle please.',
                'Coach <coach@team.org>')

    actions, _ = slr.plan_content_repairs(rows, body_for)
    assert len(actions) == 1
