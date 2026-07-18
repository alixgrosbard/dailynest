"""Network-free tests for the September simulation harness (sim_september.py).

Every Gmail fetch and AI call is injected as a seam, so nothing here touches a
real inbox or the Anthropic API. The load-bearing safety property — a sim run
leaves the real Database file byte-identical — is asserted by hashing the real
DB before and after.
"""

import hashlib
import os
import tempfile

import pytest

import sim_september
from database import Database


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def real_db(tmp_path):
    """A 'real' DB seeded with one user, two kids, a watched sender. This is
    the file the sim must never mutate."""
    db = Database(db_path=str(tmp_path / 'real.db'))
    uid = db.create_user(email='parent@example.com', google_id='g-1',
                         display_name='Sam Parent')
    db.set_user_priorities(uid, priorities=['medical'],
                           watch_keywords=['piano'], skip_topics=['galas'])
    db.add_child(uid, name='Jack', school='Dalton School', grade=3)
    db.add_child(uid, name='Lucie', school='Dalton School', grade=0)
    db.add_watched_sender(uid, 'newsletter@dalton.org', label='Dalton')
    return db, uid


def _hash(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


# A tiny fake Gmail metadata + full-email store keyed by id.
_META = [
    {'id': 'm1', 'sender': 'newsletter@dalton.org',
     'subject': 'Picture Day Sept 12', 'snippet': 'Picture day', 'date': ''},
    {'id': 'm2', 'sender': 'promo@toysrus.com',
     'subject': '50% off sitewide', 'snippet': 'sale', 'date': ''},
]
_FULL = {
    'm1': {'id': 'm1', 'sender': 'newsletter@dalton.org',
           'subject': 'Picture Day Sept 12',
           'body': 'Picture day is September 12 for all grades.'},
    'm2': {'id': 'm2', 'sender': 'promo@toysrus.com',
           'subject': '50% off sitewide', 'body': 'Big sale this week.'},
}


def _fake_fetch_metadata(query, cap):
    return list(_META)[:cap]


def _fake_fetch_full(scanner, ids):
    return [_FULL[i] for i in ids if i in _FULL]


def _fake_classify(scanner, meta):
    # Capture only Dalton (school) mail; drop the toy-store promo. Return
    # (auto_ids, ai_ids, verdicts) — verdicts carry a tier label per id.
    auto, verdicts = [], {}
    for m in meta:
        if 'dalton.org' in (m.get('sender') or ''):
            auto.append(m['id'])
            verdicts[m['id']] = ('captured', 'school_token', None,
                                 m.get('sender'), m.get('subject'))
        else:
            verdicts[m['id']] = ('dropped', 'marketing_sender', None,
                                 m.get('sender'), m.get('subject'))
    return auto, [], verdicts


def _fake_parse(parser, chunk):
    # One event per Dalton email that mentions "Picture Day".
    events = []
    for i, em in enumerate(chunk, 1):
        if 'picture day' in (em.get('subject') or '').lower():
            events.append({
                'title': 'Picture Day', 'date': '2025-09-12',
                'child': 'Family', 'source_email_num': i,
                'source_subject': em.get('subject')})
    return {'events': events, 'action_items': []}


def _fake_grade_batch(entries, model):
    # Grade: every entry OK, and if any entry mentions "Picture Day", emit an
    # ideal event so the aggregate has a should-have item.
    emails = []
    for i, e in enumerate(entries, 1):
        findings = [{'class': 'OK', 'detail': 'correctly handled'}]
        ideal_events = []
        if 'picture day' in (e.get('subject') or '').lower():
            ideal_events = [{'title': 'Picture Day', 'date': '2025-09-12',
                             'kid': 'Family'}]
        emails.append({'email_index': i, 'ideal_events': ideal_events,
                       'ideal_tasks': [], 'findings': findings})
    return {'emails': emails}


# ---------------------------------------------------------------------------
# Window query construction
# ---------------------------------------------------------------------------
def test_build_window_query_has_after_and_before():
    q = sim_september.build_window_query(
        '2025-08-15', '2025-10-01', lambda ts: f'after:{ts} (-category:social)')
    assert 'after:' in q
    assert 'before:' in q
    # after epoch < before epoch, and both present as integers
    after = int(q.split('after:')[1].split(' ')[0])
    before = int(q.split('before:')[1].split(' ')[0])
    assert after < before


def test_build_window_query_rejects_inverted_window():
    with pytest.raises(ValueError):
        sim_september.build_window_query(
            '2025-10-01', '2025-08-15', lambda ts: f'after:{ts}')


def test_build_window_query_rejects_equal_window():
    with pytest.raises(ValueError):
        sim_september.build_window_query(
            '2025-09-01', '2025-09-01', lambda ts: f'after:{ts}')


# ---------------------------------------------------------------------------
# Shadow-DB isolation — the load-bearing safety property
# ---------------------------------------------------------------------------
def test_real_db_byte_identical_after_run(real_db, tmp_path):
    db, uid = real_db
    real_path = str(db.db_path)
    before = _hash(real_path)

    result = sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db,
        fetch_metadata=_fake_fetch_metadata,
        fetch_full=_fake_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse,
        grade_batch=_fake_grade_batch,
        shadow_dir=str(tmp_path / 'shadow'),
    )
    after = _hash(real_path)
    assert before == after, 'sim mutated the real DB file'
    # The run also self-reports the guarantee (principal gate 2026-07-19:
    # the live-run contract is the STATE-table digest; the whole-file hash
    # only holds on a quiet test DB like this one).
    assert result['safety']['state_untouched'] is True
    assert result['safety']['state_diff'] == {}
    assert result['safety']['file_hash_matched'] is True
    assert result['safety']['deliberate_write_classes'] == [
        'claude_calls', 'user_tokens']


def test_state_digest_catches_a_real_write(real_db, tmp_path):
    """The digest must actually detect a customer-state write (guards the
    guard): inserting one pending_events row between digests flips it."""
    db, uid = real_db
    real_path = str(db.db_path)
    d1 = sim_september._state_tables_digest(real_path)
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO pending_events (event_id, user_id, title, start_time)"
            " VALUES ('sim-guard-1', ?, 'Guard row', '2026-09-01 09:00')",
            (uid,))
        conn.commit()
    d2 = sim_september._state_tables_digest(real_path)
    assert d1 != d2
    assert d1.get('pending_events') != d2.get('pending_events')


def test_real_prefilter_runs_against_shadow_without_touching_state(real_db, tmp_path):
    """Principal gate 2026-07-19: the earlier isolation test injects every
    seam, so it never exercises the scanner's real write paths. This one runs
    the REAL _keyword_pre_filter (offline, deterministic) wired to the shadow
    DB — its learned-sender reads and any capture bookkeeping must land in
    the shadow, leaving the real DB's state digest unchanged."""
    db, uid = real_db
    real_path = str(db.db_path)
    d1 = sim_september._state_tables_digest(real_path)

    shadow_db, shadow_uid = sim_september._seed_shadow_db(
        db, uid, str(tmp_path / 'shadow2' / 'shadow.db'))
    from unittest.mock import MagicMock, patch
    import smart_scanner as sm
    ctx = {'school_compressed_forms': [], 'trust_floor_forms': [],
           'safe_kid_name_pattern': None, 'common_kid_name_pattern': None,
           'school_strings_raw': [], 'activities': []}
    with patch('smart_scanner.anthropic') as m, \
            patch.object(sm.SmartScanner, '_load_user_context',
                         return_value=ctx):
        m.Anthropic.return_value = MagicMock()
        s = sm.SmartScanner.__new__(sm.SmartScanner)
        s.client = MagicMock()
        s.user_id = shadow_uid
        s.db = shadow_db
        emails = [
            {'id': 'sim-e1', 'sender': 'PS 9 <office@ps9.org>',
             'subject': 'Phase-in schedule for Room 202',
             'snippet': 'Dear families, the schedule for your child.',
             'labelIds': []},
            {'id': 'sim-e2', 'sender': 'Deals <promo@bigretail.com>',
             'subject': '25% off sitewide this weekend',
             'snippet': 'Shop the sale.', 'labelIds': []},
        ]
        auto, needs = s._keyword_pre_filter(emails)
    # The pre-filter really ran (produced verdicts) ...
    assert getattr(s, '_capture_verdicts', None) is not None
    # ... and the REAL DB's customer state is untouched.
    d2 = sim_september._state_tables_digest(real_path)
    assert d1 == d2, 'real pre-filter run leaked writes into the real DB'


def test_shadow_db_is_a_separate_file(real_db, tmp_path):
    db, uid = real_db
    result = sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db,
        fetch_metadata=_fake_fetch_metadata,
        fetch_full=_fake_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse,
        grade_batch=_fake_grade_batch,
        shadow_dir=str(tmp_path / 'shadow'),
    )
    assert result['safety']['shadow_db_path'] != str(db.db_path)
    assert 'shadow' in result['safety']['shadow_db_path']


def test_seed_copies_children_and_senders(real_db, tmp_path):
    db, uid = real_db
    shadow_path = str(tmp_path / 's.db')
    shadow_db, shadow_uid = sim_september._seed_shadow_db(db, uid, shadow_path)
    kids = {c['name'] for c in shadow_db.get_user_children(shadow_uid)}
    assert kids == {'Jack', 'Lucie'}
    senders = {w['sender_pattern']
               for w in shadow_db.get_user_watched_senders(shadow_uid)}
    assert 'newsletter@dalton.org' in senders
    prefs = shadow_db.get_user_priorities(shadow_uid)
    assert 'medical' in prefs['priorities']
    assert 'piano' in prefs['watch_keywords']
    # New shadow user id, distinct from the real one.
    assert shadow_uid != uid


# ---------------------------------------------------------------------------
# Grading JSON shape + aggregate
# ---------------------------------------------------------------------------
def test_result_shape_and_aggregate(real_db, tmp_path):
    db, uid = real_db
    result = sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db,
        fetch_metadata=_fake_fetch_metadata,
        fetch_full=_fake_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse,
        grade_batch=_fake_grade_batch,
        shadow_dir=str(tmp_path / 'shadow'),
    )
    # Top-level keys.
    for k in ('user_id', 'window', 'counts', 'summary',
              'scanner_verdicts', 'graded_emails', 'safety'):
        assert k in result
    # Every discrepancy class is present in the by_class rollup.
    for cls in sim_september.DISCREPANCY_CLASSES:
        assert cls in result['summary']['by_class']
    # We fed one "Picture Day" ideal event and graded everything OK, so at
    # least one OK finding and one ideal item.
    assert result['summary']['by_class']['OK'] >= 1
    assert result['summary']['should_have_ideal_items'] >= 1
    # Each graded email carries the required fields.
    for ge in result['graded_emails']:
        for k in ('id', 'subject', 'extracted', 'ideal_events',
                  'ideal_tasks', 'findings'):
            assert k in ge


def test_wrong_date_flagged_prominently(real_db, tmp_path):
    db, uid = real_db

    def _grade_wrong_date(entries, model):
        emails = []
        for i, e in enumerate(entries, 1):
            emails.append({
                'email_index': i,
                'ideal_events': [{'title': 'Picture Day',
                                  'date': '2025-09-12', 'kid': 'Family'}],
                'ideal_tasks': [],
                'findings': [{'class': 'WRONG_DATE',
                              'detail': 'extracted Sept 21 but should be Sept 12'}],
            })
        return {'emails': emails}

    result = sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db,
        fetch_metadata=_fake_fetch_metadata,
        fetch_full=_fake_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse,
        grade_batch=_grade_wrong_date,
        shadow_dir=str(tmp_path / 'shadow'),
    )
    assert result['summary']['wrong_date_count'] >= 1
    assert len(result['summary']['wrong_date_emails']) >= 1
    assert result['summary']['wrong_date_emails'][0]['subject']


# ---------------------------------------------------------------------------
# Cap enforcement
# ---------------------------------------------------------------------------
def test_cap_limits_graded_emails(real_db, tmp_path):
    db, uid = real_db
    # 5 metadata rows, cap to 1 — only 1 should be considered.
    many_meta = [
        {'id': f'x{i}', 'sender': 'newsletter@dalton.org',
         'subject': f'Note {i}', 'snippet': '', 'date': ''}
        for i in range(5)
    ]

    def _fetch_meta(q, cap):
        return many_meta[:cap]

    def _fetch_full(scanner, ids):
        return [{'id': i, 'sender': 'newsletter@dalton.org',
                 'subject': 'Note', 'body': 'hello'} for i in ids]

    result = sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db,
        fetch_metadata=_fetch_meta,
        fetch_full=_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse,
        grade_batch=_fake_grade_batch,
        max_emails=1,
        shadow_dir=str(tmp_path / 'shadow'),
    )
    assert result['counts']['considered'] == 1
    assert result['counts']['max_emails_cap'] == 1


def test_cap_clamped_to_hard_max(real_db, tmp_path):
    db, uid = real_db
    result = sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db,
        fetch_metadata=_fake_fetch_metadata,
        fetch_full=_fake_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse,
        grade_batch=_fake_grade_batch,
        max_emails=99999,  # absurd request
        shadow_dir=str(tmp_path / 'shadow'),
    )
    assert result['counts']['max_emails_cap'] <= sim_september.MAX_EMAILS_PER_RUN


def test_unknown_user_raises(real_db, tmp_path):
    db, _uid = real_db
    with pytest.raises(ValueError):
        sim_september.run_september_sim(
            user_id='nope', start_date='2025-08-15', end_date='2025-10-01',
            real_db=db,
            fetch_metadata=_fake_fetch_metadata,
            fetch_full=_fake_fetch_full,
            classify_fn=_fake_classify,
            parse_fn=_fake_parse,
            grade_batch=_fake_grade_batch,
            shadow_dir=str(tmp_path / 'shadow'),
        )
