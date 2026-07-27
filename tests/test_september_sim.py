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


def test_cap_clamped_to_hard_ceiling(real_db, tmp_path):
    """An absurd request is clamped to the HARD CEILING (not the default): a
    deliberate diagnostic run may exceed the default, but never the ceiling."""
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
    assert (result['counts']['max_emails_cap']
            == sim_september.MAX_EMAILS_HARD_CEILING)


def test_explicit_max_above_default_is_honored(real_db, tmp_path):
    """A caller may deliberately raise the cap ABOVE the default (200) up to the
    hard ceiling — the min() no longer silently clamps it back to 200."""
    db, uid = real_db
    raised = sim_september.MAX_EMAILS_PER_RUN + 300  # 500, above default
    result = sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db,
        fetch_metadata=_fake_fetch_metadata,
        fetch_full=_fake_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse,
        grade_batch=_fake_grade_batch,
        max_emails=raised,
        shadow_dir=str(tmp_path / 'shadow'),
    )
    assert result['counts']['max_emails_cap'] == raised


def test_max_below_default_still_honored(real_db, tmp_path):
    """A caller value below the default is still honored (not raised to 200)."""
    db, uid = real_db
    result = sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db,
        fetch_metadata=_fake_fetch_metadata,
        fetch_full=_fake_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse,
        grade_batch=_fake_grade_batch,
        max_emails=50,
        shadow_dir=str(tmp_path / 'shadow'),
    )
    assert result['counts']['max_emails_cap'] == 50


def test_max_floored_at_one(real_db, tmp_path):
    """A zero/None max means 'use the default'; a negative value floors at 1."""
    db, uid = real_db
    result = sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db,
        fetch_metadata=_fake_fetch_metadata,
        fetch_full=_fake_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse,
        grade_batch=_fake_grade_batch,
        max_emails=-5,
        shadow_dir=str(tmp_path / 'shadow'),
    )
    assert result['counts']['max_emails_cap'] == 1


# ---------------------------------------------------------------------------
# Truncation loudness — a truncated window must never read as a clean inbox
# ---------------------------------------------------------------------------
def _run_with_meta(db, uid, tmp_path, meta_rows, max_emails):
    def _fetch_meta(q, cap):
        return list(meta_rows)[:cap]

    def _fetch_full(scanner, ids):
        return [{'id': i, 'sender': 'newsletter@dalton.org',
                 'subject': 'Note', 'body': 'hello'} for i in ids]

    return sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db,
        fetch_metadata=_fetch_meta,
        fetch_full=_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse,
        grade_batch=_fake_grade_batch,
        max_emails=max_emails,
        shadow_dir=str(tmp_path / f'shadow_{max_emails}_{len(meta_rows)}'),
    )


def test_truncation_flag_set_when_fetch_hits_cap(real_db, tmp_path):
    """When the fetch returns as many rows as the cap allows, the window is
    truncated: flags loud at TOP level AND in the summary, and window_selection
    is recorded. The recall/precision numbers are NOT blanked."""
    db, uid = real_db
    meta_rows = [
        {'id': f'x{i}', 'sender': 'newsletter@dalton.org',
         'subject': f'Note {i}', 'snippet': '', 'date': ''}
        for i in range(10)
    ]
    result = _run_with_meta(db, uid, tmp_path, meta_rows, max_emails=5)

    assert result['window_truncated'] is True
    assert result['window_examined'] == 5
    assert result['window_total_available'] == 'unknown'
    assert result['window_selection'] == 'oldest_first'
    # Loud in the summary too.
    assert result['summary']['window_truncated'] is True
    assert result['summary']['window_examined'] == 5
    assert result['summary']['window_total_available'] == 'unknown'
    assert result['summary']['window_selection'] == 'oldest_first'
    # Numbers are still emitted for what was examined (grading OK here) — the
    # truncation case, unlike a grader failure, does NOT blank them.
    assert result['summary']['grading_status'] == 'ok'
    assert 'hit_rate_v2' in result['summary']


def test_truncation_flag_absent_when_under_cap(real_db, tmp_path):
    """When the fetch comes back UNDER the cap, the window is complete: flag is
    False, window_total_available is the real count, no over-claim of unknown."""
    db, uid = real_db
    meta_rows = [
        {'id': f'x{i}', 'sender': 'newsletter@dalton.org',
         'subject': f'Note {i}', 'snippet': '', 'date': ''}
        for i in range(3)
    ]
    result = _run_with_meta(db, uid, tmp_path, meta_rows, max_emails=200)

    assert result['window_truncated'] is False
    assert result['window_total_available'] == 3
    assert result['summary']['window_truncated'] is False
    # When not truncated the summary carries only the boolean, no phantom
    # examined/available keys implying a partial view.
    assert 'window_examined' not in result['summary']


def test_truncated_run_keeps_valid_numbers_with_flag(real_db, tmp_path):
    """The core loudness contract: on a truncated run the numbers stay present
    (valid for what was examined) but ALWAYS travel with window_truncated=True,
    so no reader can quote a truncated recall as an inbox-level figure."""
    db, uid = real_db
    meta_rows = [
        {'id': f'x{i}', 'sender': 'newsletter@dalton.org',
         'subject': f'Picture Day {i}', 'snippet': '', 'date': ''}
        for i in range(20)
    ]
    result = _run_with_meta(db, uid, tmp_path, meta_rows, max_emails=4)

    assert result['window_truncated'] is True
    s = result['summary']
    # A quotable number is present AND the flag is right next to it.
    assert s['grading_status'] == 'ok'
    assert s['window_truncated'] is True


def test_multi_run_aggregate_surfaces_truncation(real_db, tmp_path):
    """If any run in the median band was truncated, the aggregate says so at the
    top and per-run, so a partly-truncated band is never read as inbox-level."""
    meta_rows = [
        {'id': f'x{i}', 'sender': 'newsletter@dalton.org',
         'subject': f'Note {i}', 'snippet': '', 'date': ''}
        for i in range(10)
    ]

    def _fetch_meta(q, cap):
        return list(meta_rows)[:cap]

    def _fetch_full(scanner, ids):
        return [{'id': i, 'sender': 'newsletter@dalton.org',
                 'subject': 'Note', 'body': 'hello'} for i in ids]

    db, uid = real_db
    agg = sim_september.run_september_sim_multi(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01', runs=2,
        real_db=db,
        fetch_metadata=_fetch_meta,
        fetch_full=_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse,
        grade_batch=_fake_grade_batch,
        max_emails=5,
        shadow_dir=str(tmp_path / 'shadow_multi'),
    )
    assert agg['window_truncated'] is True
    assert agg['truncated_runs'] == 2
    assert all(row['window_truncated'] for row in agg['per_run'])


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


# ---------------------------------------------------------------------------
# Scoring math (Amendment C4a) — pure _aggregate, no network, no DB
# ---------------------------------------------------------------------------
def _ge(ideal_events=None, ideal_tasks=None, findings=None, subject='s',
        id='g'):
    """Build a synthetic graded-email dict for _aggregate."""
    return {
        'id': id, 'subject': subject,
        'ideal_events': ideal_events or [],
        'ideal_tasks': ideal_tasks or [],
        'findings': findings or [],
    }


def _ev(title='E', date='2025-09-12', kid='Family'):
    return {'title': title, 'date': date, 'kid': kid}


def _f(cls, detail='d'):
    return {'class': cls, 'detail': detail}


def test_correctly_empty_excluded_from_hit_rate():
    """Defect 1: a correctly-empty email (OK finding, zero ideal items) must
    NOT inflate the headline hit rate. One real email graded MISSED_EVENT +
    three correctly-empty emails => recall 0/1 = 0.0, and the true negatives
    are reported separately, not folded into the ratio."""
    graded = [
        _ge(ideal_events=[_ev()], findings=[_f('MISSED_EVENT')], id='real'),
        _ge(findings=[_f('OK', 'correctly empty')], id='e1'),
        _ge(findings=[_f('OK', 'correctly empty')], id='e2'),
        _ge(findings=[_f('OK', 'correctly empty')], id='e3'),
    ]
    s = sim_september._aggregate(graded, [])
    assert s['should_have_ideal_items'] == 1
    assert s['item_hits'] == 0
    assert s['hit_rate_v2'] == 0.0
    assert s['true_negatives'] == 3
    # The deprecated legacy metric shows the inflation bug it was replaced for:
    # correct=3 (all the empty OKs) over denom=4 => 0.75, a misleading number.
    assert s['hit_rate'] == 0.75


def test_real_hit_counts_toward_recall():
    """A genuine item hit (ideal item present, OK finding) counts as a hit.
    Two DISTINCT items (distinct titles → distinct window keys) so this tests
    aggregation, not thread dedup."""
    graded = [
        _ge(ideal_events=[_ev(title='Hit Event')], findings=[_f('OK')], id='hit'),
        _ge(ideal_events=[_ev(title='Miss Event')],
            findings=[_f('MISSED_EVENT')], id='miss'),
    ]
    s = sim_september._aggregate(graded, [])
    assert s['should_have_ideal_items'] == 2
    assert s['item_hits'] == 1
    assert s['hit_rate_v2'] == 0.5
    assert s['true_negatives'] == 0


def test_extra_item_charges_precision_not_recall():
    """Defect 2: EXTRA_ITEM (hallucination) must charge a precision-style
    metric, and must NOT affect recall/should_have. One clean hit + one
    EXTRA_ITEM => recall 1.0 (unaffected), precision 1/2 = 0.5."""
    graded = [
        _ge(ideal_events=[_ev()], findings=[_f('OK')], id='hit'),
        _ge(findings=[_f('EXTRA_ITEM', 'hallucinated a fake event')],
            id='extra'),
    ]
    s = sim_september._aggregate(graded, [])
    assert s['should_have_ideal_items'] == 1
    assert s['item_hits'] == 1
    assert s['hit_rate_v2'] == 1.0        # recall unaffected by the extra
    assert s['extra_items'] == 1
    assert s['surfaced_items'] == 2       # 1 real hit + 1 extra
    assert s['precision'] == 0.5


def test_extra_item_is_not_a_true_negative():
    """An email whose only finding is EXTRA_ITEM has no ideal items, but it is
    NOT correctly-empty (the assistant surfaced noise), so it must not be
    counted as a true negative."""
    graded = [_ge(findings=[_f('EXTRA_ITEM')], id='x')]
    s = sim_september._aggregate(graded, [])
    assert s['true_negatives'] == 0
    assert s['extra_items'] == 1


def test_wrong_date_docks_both_metrics():
    """WRONG_DATE is a recall miss (not an item_hit) AND a precision error (a
    wrong item shown to a parent). Founder decision 2026-07-19: a wrong-dated
    item charges BOTH metrics. Single wrong-dated item => recall 0/1 = 0.0 and
    precision 0/1 = 0.0."""
    graded = [
        _ge(ideal_events=[_ev()], findings=[_f('WRONG_DATE')], id='wd'),
    ]
    s = sim_september._aggregate(graded, [])
    assert s['item_hits'] == 0
    assert s['hit_rate_v2'] == 0.0
    assert s['misses'] == 1
    assert s['wrong_date_count'] == 1
    # surfaced = item_hits(0) + wrong_date(1) + wrong_kid(0) + extra(0) = 1;
    # numerator is item_hits(0), so precision is 0.0 — the item WAS shown, but
    # with the wrong date, which is a shown-wrong item, not a clean hit.
    assert s['surfaced_items'] == 1
    assert s['precision'] == 0.0


def test_wrong_dated_item_charges_recall_and_precision_together():
    """Pin the intended double-charge explicitly: one clean hit plus one
    wrong-dated item => recall 1/2 = 0.5 (the true item behind the wrong date
    was missed) AND precision 1/2 = 0.5 (of two items shown, one was wrong).
    The same WRONG_DATE finding dents both numbers at once."""
    graded = [
        _ge(ideal_events=[_ev(title='Right')], findings=[_f('OK')], id='hit'),
        _ge(ideal_events=[_ev(title='Misdated')],
            findings=[_f('WRONG_DATE')], id='wd'),
    ]
    s = sim_september._aggregate(graded, [])
    assert s['item_hits'] == 1
    assert s['should_have_ideal_items'] == 2
    assert s['hit_rate_v2'] == 0.5     # recall docked by the wrong date
    assert s['surfaced_items'] == 2    # both items were shown
    assert s['precision'] == 0.5       # precision docked by the SAME finding


def test_empty_window_reports_none_not_zero():
    """No graded emails at all => both headline rates are None (undefined),
    not a misleading 0.0 or 1.0."""
    s = sim_september._aggregate([], [])
    assert s['hit_rate_v2'] is None
    assert s['precision'] is None
    assert s['should_have_ideal_items'] == 0
    assert s['true_negatives'] == 0


def test_all_correctly_empty_window_recall_none():
    """A window that is ALL true negatives has no should-have items, so recall
    is undefined (None) — it must NOT read as 1.0 just because nothing was
    missed. The true-negative count carries the 'we correctly stayed quiet'
    signal instead."""
    graded = [
        _ge(findings=[_f('OK', 'correctly empty')], id='e1'),
        _ge(findings=[_f('OK', 'correctly empty')], id='e2'),
    ]
    s = sim_september._aggregate(graded, [])
    assert s['hit_rate_v2'] is None
    assert s['true_negatives'] == 2
    assert s['item_hits'] == 0
    assert s['should_have_ideal_items'] == 0


def test_multi_finding_email_not_true_negative_if_any_non_ok():
    """An email with a mix of OK and a MISSED_TASK is not correctly-empty even
    though one finding is OK. (Guards the structural _is_correctly_empty check
    against counting partial hits as true negatives.)"""
    graded = [
        _ge(ideal_tasks=[{'task': 'RSVP', 'deadline': '2025-09-10',
                          'kid': 'Jack'}],
            findings=[_f('OK'), _f('MISSED_TASK')], id='mixed'),
    ]
    s = sim_september._aggregate(graded, [])
    assert s['true_negatives'] == 0
    # One OK on an email that had ideal items counts as a real hit.
    assert s['item_hits'] == 1
    assert s['misses'] == 1


# ---------------------------------------------------------------------------
# Amendment A2 — ask-the-parent tray scored as a partial miss
# ---------------------------------------------------------------------------
def test_trayed_item_is_half_credit():
    """A DEMOTED_TO_TRAY item earns TRAY_HIT_WEIGHT (0.5) in the recall
    numerator: better than a miss, worse than a shipped item. One trayed item,
    one owed item => hit_rate_v2 = 0.5 / 1 = 0.5."""
    graded = [
        _ge(ideal_events=[_ev()], findings=[_f('DEMOTED_TO_TRAY')], id='tray'),
    ]
    s = sim_september._aggregate(graded, [])
    assert s['trayed_items'] == 1
    assert s['should_have_ideal_items'] == 1   # full weight in the denom
    assert s['item_hits'] == 0                  # not a full hit
    assert s['hit_rate_v2'] == sim_september.TRAY_HIT_WEIGHT
    assert s['hit_rate_v2'] == 0.5


def test_tray_beats_miss_ties_between_hit_and_miss():
    """One clean hit, one trayed, one missed => numerator = 1 + 0.5 + 0 = 1.5
    over 3 owed = 0.5. Confirms tray sits strictly between hit (1.0) and
    miss (0.0)."""
    graded = [
        _ge(ideal_events=[_ev(title='Shipped')], findings=[_f('OK')], id='h'),
        _ge(ideal_events=[_ev(title='Trayed')],
            findings=[_f('DEMOTED_TO_TRAY')], id='t'),
        _ge(ideal_events=[_ev(title='Missed')],
            findings=[_f('MISSED_EVENT')], id='m'),
    ]
    s = sim_september._aggregate(graded, [])
    assert s['should_have_ideal_items'] == 3
    assert s['item_hits'] == 1
    assert s['trayed_items'] == 1
    assert s['hit_rate_v2'] == 0.5   # (1 + 0.5) / 3


def test_tray_never_charges_precision():
    """A trayed item was NOT shown wrong on the main digest, so it must not
    dock precision. One clean hit + one trayed item => precision 1/1 = 1.0
    (surfaced = item_hits only; the trayed item is not in the precision denom)."""
    graded = [
        _ge(ideal_events=[_ev(title='Shipped')], findings=[_f('OK')], id='h'),
        _ge(ideal_events=[_ev(title='Trayed')],
            findings=[_f('DEMOTED_TO_TRAY')], id='t'),
    ]
    s = sim_september._aggregate(graded, [])
    assert s['surfaced_items'] == 1   # only the clean hit was "shown"
    assert s['precision'] == 1.0
    # ... and recall reflects the partial credit.
    assert s['hit_rate_v2'] == 0.75   # (1 + 0.5) / 2


def test_tray_rate_math():
    """tray_rate = window-unique trayed / window-unique owed. Two trayed of
    eight owed = 0.25. Distinct titles so every item is its own window key."""
    graded = (
        [_ge(ideal_events=[_ev(title=f'Tray {i}')],
             findings=[_f('DEMOTED_TO_TRAY')], id=f'tr{i}') for i in range(2)]
        + [_ge(ideal_events=[_ev(title=f'Ok {i}')], findings=[_f('OK')],
               id=f'ok{i}') for i in range(6)]
    )
    s = sim_september._aggregate(graded, [])
    assert s['should_have_ideal_items'] == 8
    assert s['window_trayed'] == 2
    assert s['tray_rate'] == 0.25


def test_tray_rate_ceiling_flag_below():
    """tray_rate at or under the ceiling => tray_rate_exceeded False. Ceiling
    is 0.15; put 1 trayed of 10 owed = 0.1. Distinct titles per item."""
    graded = (
        [_ge(ideal_events=[_ev(title='Tray')],
             findings=[_f('DEMOTED_TO_TRAY')], id='tr')]
        + [_ge(ideal_events=[_ev(title=f'Ok {i}')], findings=[_f('OK')],
               id=f'ok{i}') for i in range(9)]
    )
    s = sim_september._aggregate(graded, [])
    assert s['tray_rate'] == 0.1
    assert s['tray_rate_ceiling'] == sim_september.TRAY_RATE_CEILING
    assert s['tray_rate_exceeded'] is False


def test_tray_rate_ceiling_flag_above():
    """tray_rate above the ceiling => tray_rate_exceeded True. 3 trayed of 10
    owed = 0.3 > 0.15. Distinct titles per item."""
    graded = (
        [_ge(ideal_events=[_ev(title=f'Tray {i}')],
             findings=[_f('DEMOTED_TO_TRAY')], id=f'tr{i}') for i in range(3)]
        + [_ge(ideal_events=[_ev(title=f'Ok {i}')], findings=[_f('OK')],
               id=f'ok{i}') for i in range(7)]
    )
    s = sim_september._aggregate(graded, [])
    assert s['tray_rate'] == 0.3
    assert s['tray_rate_exceeded'] is True


def test_tray_class_registered_and_empty_window_safe():
    """DEMOTED_TO_TRAY is a first-class discrepancy class, and an empty window
    reports tray fields without dividing by zero."""
    assert 'DEMOTED_TO_TRAY' in sim_september.DISCREPANCY_CLASSES
    s = sim_september._aggregate([], [])
    assert s['trayed_items'] == 0
    assert s['tray_rate'] is None
    assert s['tray_rate_exceeded'] is False
    assert 'DEMOTED_TO_TRAY' in s['by_class']


# ---------------------------------------------------------------------------
# Attribution rubric: blank-kid-is-correct rule (founder rule 2026-07-27)
# ---------------------------------------------------------------------------
def test_grader_prompt_states_abstention_is_correct():
    """The grader prompt must tell the model that a blank/empty kid is a
    legitimate, correct answer when the source names no child — not a
    WRONG_KID failure."""
    p = sim_september._GRADE_SYSTEM
    assert 'NO kid attribution' in p
    assert 'blank' in p.lower()
    # It must explicitly say abstaining is not the error.
    assert 'abstaining' in p.lower()
    assert 'do NOT mark such an item WRONG_KID' in p


def test_grader_prompt_redefines_wrong_kid_as_guessing():
    """WRONG_KID must be redefined around naming a SPECIFIC child that neither
    the source nor the roster supports, covering both school-wide-tagged-to-one
    and child-never-named cases."""
    p = sim_september._GRADE_SYSTEM
    assert 'named a SPECIFIC child that neither the source' in p
    assert 'applies to MULTIPLE roster children or the whole' in p
    assert 'the email never indicates AND the roster does not' in p
    # The crux the founder wants: guessing is the error, abstaining is not.
    assert 'Guessing a child is the error; abstaining (leaving the kid blank) is NOT.' in p


def test_grader_prompt_documents_unplaceable_detail_convention():
    """An item with no kid AND no org in its title is a TITLE defect, noted in
    the detail with an 'UNPLACEABLE:' prefix, NOT graded WRONG_KID and NOT a
    new class."""
    p = sim_september._GRADE_SYSTEM
    assert 'UNPLACEABLE:' in p
    assert 'TITLE/context defect, not a wrong-kid one' in p
    assert 'do NOT invent a new class for it' in p


def test_grader_prompt_allows_empty_string_kid():
    """The ideal-item schema must document that `kid` may be an empty string
    meaning the source names no child, and instruct against inventing one."""
    p = sim_september._GRADE_SYSTEM
    assert 'the `kid` field may be an empty string' in p
    assert 'do NOT invent a child to fill it' in p
    assert "when the source names no child" in p


def test_grader_prompt_has_near_miss_example_pair():
    """The founder's example pair must be present so the model calibrates the
    OK-vs-WRONG_KID boundary the same way the product rule does."""
    p = sim_september._GRADE_SYSTEM
    assert 'Ethical Culture Health Form due' in p
    assert 'one of three enrolled children' in p


def test_discrepancy_class_list_unchanged():
    """The rubric correction must NOT touch the class list, scoring math, or
    aggregate logic — only the prompt text. Freeze the exact class tuple."""
    assert sim_september.DISCREPANCY_CLASSES == (
        'OK', 'MISSED_EVENT', 'WRONG_DATE', 'WRONG_KID',
        'MISSED_TASK', 'EXTRA_ITEM', 'DEMOTED_TO_TRAY',
    )


def test_grader_prompt_org_in_title_test_is_concrete():
    """The prompt must give the grader a concrete org-in-title test so it
    calibrates placeability the same way the product rule does."""
    p = sim_september._GRADE_SYSTEM
    assert 'a program unambiguously tied to one' in p
    assert '"Ethical Culture Health Form due" passes and "Health form due" does' in p


# ---------------------------------------------------------------------------
# Roster-supported attribution inference (founder rule 2026-07-26/27):
# the engine SHOULD piece together clues across emails, so a child pinned down
# by the household roster (school exactly one child attends) is CORRECT
# inference, not a wild guess. The grader must be given the roster to see it.
# ---------------------------------------------------------------------------
def _grade_capture_client():
    """A fake Anthropic client that records the create() kwargs (so tests can
    read back the assembled prompt) and returns an empty grade."""
    captured = {}

    class _FakeResp:
        content = [type('C', (), {'text': '{"emails": []}'})()]

    class _FakeClient:
        class messages:
            @staticmethod
            def create(**kwargs):
                captured.update(kwargs)
                return _FakeResp()

    return _FakeClient(), captured


def test_render_roster_compact_one_line_per_child():
    """_render_roster emits one line per named child with school/grade, and
    skips children with no name; empty input yields the empty string."""
    out = sim_september._render_roster([
        {'name': 'Julian', 'school': 'Central Synagogue Nursery School',
         'grade': 'Kindergarten'},
        {'name': 'Mason', 'school': 'PS 267', 'grade': '2'},
        {'name': '', 'school': 'ignored'},
    ])
    lines = [ln for ln in out.split('\n') if ln.strip()]
    assert len(lines) == 2
    assert 'Julian' in out and 'Central Synagogue Nursery School' in out
    assert 'Mason' in out and 'PS 267' in out
    assert 'ignored' not in out
    assert sim_september._render_roster([]) == ''
    assert sim_september._render_roster(None) == ''


def test_roster_rendered_once_in_grade_prompt_not_per_email():
    """The roster must appear exactly ONCE in the assembled prompt (a header
    block), not repeated per graded email."""
    client, captured = _grade_capture_client()
    roster = "  - Julian, school: Central Synagogue Nursery School, grade: Kindergarten"
    entries = [
        {'subject': 's1', 'sender': 'x', 'body': 'b1', 'extracted': {}},
        {'subject': 's2', 'sender': 'y', 'body': 'b2', 'extracted': {}},
        {'subject': 's3', 'sender': 'z', 'body': 'b3', 'extracted': {}},
    ]
    sim_september._default_grade_batch(
        entries, model='m', client=client, roster=roster)
    prompt = captured['messages'][0]['content']
    # The roster line appears once even though there are three emails.
    assert prompt.count('Central Synagogue Nursery School') == 1
    assert 'HOUSEHOLD ROSTER' in prompt


def test_roster_block_omitted_when_no_roster():
    """With no roster the header block is omitted entirely (no dangling label)."""
    client, captured = _grade_capture_client()
    sim_september._default_grade_batch(
        [{'subject': 's', 'sender': 'x', 'body': 'b', 'extracted': {}}],
        model='m', client=client, roster='')
    prompt = captured['messages'][0]['content']
    assert 'HOUSEHOLD ROSTER' not in prompt


def test_grader_prompt_roster_support_clause_one_child_at_school():
    """The founder's rule: an attribution IS SUPPORTED when the roster makes the
    child unambiguous — a school/program EXACTLY ONE roster child attends, even
    with no child named — and must be graded OK, not WRONG_KID."""
    p = sim_september._GRADE_SYSTEM
    assert 'roster-supported inference is CORRECT, not a guess' in p
    assert 'EXACTLY ONE child in the roster attends' in p
    assert 'the household roster makes the child unambiguous' in p


def test_grader_prompt_multi_child_reverse_guard():
    """Reverse guard: if MORE THAN ONE roster child attends the same
    school/program, naming just one is STILL WRONG_KID."""
    p = sim_september._GRADE_SYSTEM
    assert 'if MORE THAN ONE roster child attends that same school/program' in p
    assert 'still WRONG_KID' in p


def test_grader_prompt_no_child_at_school_is_wrong_kid():
    """No-roster-child-at-that-school guard: naming any child when NO roster
    child attends the school/program is WRONG_KID."""
    p = sim_september._GRADE_SYSTEM
    assert 'naming any child at all when NO roster child attends' in p


def test_grader_prompt_still_says_abstaining_not_wrong_kid():
    """The roster amendment must NOT weaken the standing rule that abstaining
    (blank kid) is never WRONG_KID."""
    p = sim_september._GRADE_SYSTEM
    assert 'Guessing a child is the error; abstaining (leaving the kid blank) is NOT.' in p
    assert 'do NOT mark such an item WRONG_KID' in p


def test_grader_prompt_bans_catch_all_labels_as_wrong_kid():
    """The founder's rule restored after ba0635b: "Family"/"Household"/"All"/
    "Both"/"Unknown" and similar catch-all labels are NOT a valid child
    attribution. When we don't know the child the pill must be BLANK, not a
    catch-all; a catch-all used in place of blank is WRONG_KID with a
    "CATCH-ALL LABEL:" detail prefix."""
    p = sim_september._GRADE_SYSTEM
    # The catch-all labels must be named as invalid.
    assert 'CATCH-ALL LABELS ARE NOT A CHILD' in p
    for label in ('"Family"', '"Household"', '"All"', '"Both"', '"Unknown"'):
        assert label in p
    # It must route to WRONG_KID with the detail-prefix convention.
    assert 'A catch-all label used in place of blank is WRONG_KID' in p
    assert 'CATCH-ALL LABEL:' in p
    # The correct value when the child is unknown is BLANK, not a catch-all.
    assert 'the correct value is BLANK, never a catch-all label' in p


def test_grader_prompt_catch_all_ban_does_not_weaken_roster_inference():
    """The catch-all ban and the roster-supported-inference clause are
    compatible: roster inference names a REAL child (OK); the catch-all rule
    bans a FAKE one. Both clauses must be present verbatim."""
    p = sim_september._GRADE_SYSTEM
    # Roster-supported inference (ba0635b) still present verbatim.
    assert 'roster-supported inference is CORRECT, not a guess' in p
    assert 'EXACTLY ONE child in the roster attends' in p
    # And the prompt explicitly reconciles the two (REAL child OK, FAKE banned).
    assert 'names a REAL roster child and is OK; the catch-all rule bans a FAKE one.' in p


def test_grader_prompt_abstention_clause_unchanged():
    """The catch-all restoration must not disturb abstention-is-correct."""
    p = sim_september._GRADE_SYSTEM
    assert 'abstaining' in p.lower()
    assert 'Guessing a child is the error; abstaining (leaving the kid blank) is NOT.' in p
    assert 'do NOT mark such an item WRONG_KID' in p


def test_grader_prompt_extra_item_covers_adult_congregation_content():
    """EXTRA_ITEM must explicitly cover adult-only / congregation-wide
    affiliation-org programming with no child hook (the BRCA webinar + adult
    author talk from the synagogue newsletter). No new class is added."""
    p = sim_september._GRADE_SYSTEM
    assert 'adult-only or congregation-wide programming from an affiliation org' in p
    # Affiliation orgs named.
    for org in ('synagogue', 'church', 'JCC', 'museum'):
        assert org in p
    assert 'no child-specific hook' in p
    # It stays out of the digest under ANY pill, including blank.
    assert "does not belong in a kids' digest under ANY pill" in p


def test_discrepancy_classes_unchanged_after_catch_all_restore():
    """No new discrepancy class was introduced (rule moratorium)."""
    assert sim_september.DISCREPANCY_CLASSES == (
        'OK', 'MISSED_EVENT', 'WRONG_DATE', 'WRONG_KID',
        'MISSED_TASK', 'EXTRA_ITEM', 'DEMOTED_TO_TRAY',
    )


def test_unplaceable_finding_counts_while_grading_ok_on_attribution():
    """An UNPLACEABLE-prefixed finding increments summary.unplaceable_items and
    lists the offending title, while the finding still grades OK — so the
    attribution dimension is untouched (item_hits/OK count includes it) and only
    the separate title-placeability count moves."""
    graded = [{
        'id': 'e1',
        'subject': 'Health form',
        'ideal_events': [],
        'ideal_tasks': [{'task': 'Health form due', 'deadline': '2025-09-10',
                         'kid': ''}],
        'findings': [{'class': 'OK',
                      'detail': "UNPLACEABLE: 'Health form due' has no kid and "
                                "no org in the title"}],
    }]
    s = sim_september._aggregate(graded, [])
    assert s['unplaceable_items'] == 1
    assert len(s['unplaceable_titles']) == 1
    assert s['unplaceable_titles'][0]['id'] == 'e1'
    assert s['unplaceable_titles'][0]['detail'].startswith('UNPLACEABLE:')
    # Attribution graded OK: the finding is still an OK, so the class rollup and
    # item-hit count include it. No new class, math untouched.
    assert s['by_class']['OK'] == 1
    assert s['by_class']['WRONG_KID'] == 0
    assert s['item_hits'] == 1


def test_unplaceable_zero_when_blank_kid_items_carry_org():
    """When every blank-kid item's title names the org, nothing is UNPLACEABLE.
    Plain OK findings (no UNPLACEABLE: prefix) must not be counted."""
    graded = [{
        'id': 'e1',
        'subject': 'Health form',
        'ideal_events': [],
        'ideal_tasks': [{'task': 'Ethical Culture Health Form due',
                         'deadline': '2025-09-10', 'kid': ''}],
        'findings': [{'class': 'OK',
                      'detail': "correct, org in title lets parent place it"}],
    }]
    s = sim_september._aggregate(graded, [])
    assert s['unplaceable_items'] == 0
    assert s['unplaceable_titles'] == []
    assert s['by_class']['OK'] == 1


# ---------------------------------------------------------------------------
# Window-level unique-item accounting (thread-level double-count fix)
# ---------------------------------------------------------------------------
def test_reply_quote_not_double_counted():
    """The exact production artifact: an announcement extracted correctly from
    the ORIGINAL email, then quoted in a 'Re:' reply where the grader marks it
    MISSED (it's not re-extracted from the quote). Window recall must count the
    item ONCE, as a HIT — not one hit + one miss. Per-email recall shows the
    inflation the window view corrects."""
    item = {'title': 'P&T Announcements', 'date': '2025-09-15', 'kid': 'Family'}
    graded = [
        _ge(ideal_events=[dict(item)], findings=[_f('OK')],
            subject='1S - P&T Announcements', id='orig'),
        _ge(ideal_events=[dict(item)], findings=[_f('MISSED_EVENT')],
            subject='Re: 1S - P&T Announcements', id='reply'),
    ]
    s = sim_september._aggregate(graded, [])
    # Window view: one unique owed item, caught → 1/1 = 1.0.
    assert s['should_have_ideal_items'] == 1
    assert s['window_hits'] == 1
    assert s['hit_rate_v2'] == 1.0
    # Per-email view still over-counts (2 owed, 1 hit) — that's why it's not
    # the headline, but it's kept for locating the failing email.
    assert s['should_have_per_email'] == 2
    assert s['hit_rate_v2_per_email'] == 0.5


def test_reply_quote_normalization_tolerates_punctuation_and_prefix():
    """Thread dedup keys through the codebase's title normalization, so
    'P&T Announcements' and 'P & T  Announcements!' (whitespace/punct drift in
    a quoted copy) collapse to the same window item."""
    graded = [
        _ge(ideal_events=[{'title': 'P&T Announcements', 'date': '2025-09-15',
                           'kid': 'Family'}], findings=[_f('OK')], id='a'),
        _ge(ideal_events=[{'title': 'P & T  Announcements!',
                           'date': '2025-09-15', 'kid': 'Family'}],
            findings=[_f('MISSED_EVENT')], id='b'),
    ]
    s = sim_september._aggregate(graded, [])
    assert s['should_have_ideal_items'] == 1
    assert s['hit_rate_v2'] == 1.0


def test_item_missed_everywhere_charges_once():
    """An item that appears in an original AND a reply quote but is extracted
    NOWHERE counts once, as a single miss → window recall 0/1 = 0.0 (not 0/2,
    which would understate the denominator, nor a free pass)."""
    item = {'title': 'Fall Conference Signup', 'date': '2025-09-20',
            'kid': 'Jack'}
    graded = [
        _ge(ideal_events=[dict(item)], findings=[_f('MISSED_EVENT')],
            id='orig'),
        _ge(ideal_events=[dict(item)], findings=[_f('MISSED_EVENT')],
            id='reply'),
    ]
    s = sim_september._aggregate(graded, [])
    assert s['should_have_ideal_items'] == 1
    assert s['window_hits'] == 0
    assert s['hit_rate_v2'] == 0.0


def test_window_trayed_somewhere_shipped_nowhere_takes_half():
    """Tray interaction: a window-unique item that was trayed in one email and
    shipped in NO email takes TRAY_HIT_WEIGHT (0.5), not a full hit — the best
    outcome across the window is 'tray'."""
    item = {'title': 'Book Fair Volunteer', 'date': '2025-09-25', 'kid': 'Lucie'}
    graded = [
        _ge(ideal_events=[dict(item)], findings=[_f('DEMOTED_TO_TRAY')],
            id='trayed'),
        _ge(ideal_events=[dict(item)], findings=[_f('MISSED_EVENT')],
            id='missed_copy'),
    ]
    s = sim_september._aggregate(graded, [])
    assert s['should_have_ideal_items'] == 1
    assert s['window_trayed'] == 1
    assert s['window_hits'] == 0
    assert s['hit_rate_v2'] == 0.5


def test_window_shipped_anywhere_beats_trayed_copy():
    """Tray interaction, the other way: the SAME item shipped (OK) in one email
    and trayed in another takes the FULL hit — best outcome 'hit' outranks
    'tray'. So a parent who got the item on the main digest isn't penalized
    because a duplicate copy went to the tray."""
    item = {'title': 'Picture Retake Day', 'date': '2025-10-02', 'kid': 'Jack'}
    graded = [
        _ge(ideal_events=[dict(item)], findings=[_f('DEMOTED_TO_TRAY')],
            id='trayed'),
        _ge(ideal_events=[dict(item)], findings=[_f('OK')], id='shipped'),
    ]
    s = sim_september._aggregate(graded, [])
    assert s['should_have_ideal_items'] == 1
    assert s['window_hits'] == 1
    assert s['window_trayed'] == 0
    assert s['hit_rate_v2'] == 1.0
    # And a shipped item is not charged to the tray rate.
    assert s['tray_rate'] == 0.0


# ---------------------------------------------------------------------------
# Scoreboard stability — grader temp=0, batch-order sort, N-run median+band
# ---------------------------------------------------------------------------
def test_grader_defaults_to_temperature_zero():
    """The grader is the measurement instrument, so _default_grade_batch pins
    temperature=0 by default. Capture the messages.create kwargs with a fake
    client — no network."""
    captured = {}

    class _FakeResp:
        content = [type('C', (), {'text': '{"emails": []}'})()]

    class _FakeMessages:
        def create(self, **kwargs):
            captured.update(kwargs)
            return _FakeResp()

    class _FakeClient:
        messages = _FakeMessages()

    sim_september._default_grade_batch(
        [{'subject': 's', 'sender': 'x', 'body': 'b', 'extracted': {}}],
        model='m', client=_FakeClient())
    assert captured.get('temperature') == 0.0
    assert captured.get('temperature') == sim_september.DEFAULT_GRADER_TEMPERATURE


def test_grader_temperature_override_passes_through():
    """An explicit temperature kwarg overrides the default (so config can set
    a non-zero grader temp if ever wanted)."""
    captured = {}

    class _FakeResp:
        content = [type('C', (), {'text': '{"emails": []}'})()]

    class _FakeClient:
        class messages:
            @staticmethod
            def create(**kwargs):
                captured.update(kwargs)
                return _FakeResp()

    sim_september._default_grade_batch(
        [{'subject': 's', 'sender': 'x', 'body': 'b', 'extracted': {}}],
        model='m', client=_FakeClient(), temperature=0.7)
    assert captured.get('temperature') == 0.7


def test_grader_explicit_none_omits_temperature_kwarg():
    """The config.claude.sim_temperature: null escape hatch: passing
    temperature=None explicitly must OMIT the temperature kwarg from the API
    call entirely (so the model default, temp=1.0, applies) — NOT collapse back
    to the 0.0 default. The _UNSET sentinel is what makes omitted vs
    explicit-None distinguishable."""
    captured = {}
    sentinel_present = {'temperature': 'NOT_SEEN'}

    class _FakeResp:
        content = [type('C', (), {'text': '{"emails": []}'})()]

    class _FakeClient:
        class messages:
            @staticmethod
            def create(**kwargs):
                captured.update(kwargs)
                sentinel_present['temperature'] = (
                    'temperature' in kwargs)
                return _FakeResp()

    sim_september._default_grade_batch(
        [{'subject': 's', 'sender': 'x', 'body': 'b', 'extracted': {}}],
        model='m', client=_FakeClient(), temperature=None)
    # The kwarg must be ABSENT, not present-with-a-value.
    assert sentinel_present['temperature'] is False
    assert 'temperature' not in captured


def test_median_helper():
    assert sim_september._median([]) is None
    assert sim_september._median([0.5]) == 0.5
    assert sim_september._median([0.2, 0.8, 0.5]) == 0.5      # odd count
    assert sim_september._median([0.2, 0.4, 0.6, 0.8]) == 0.5  # even -> avg mid
    # None values are ignored.
    assert sim_september._median([None, 0.4, 0.6]) == 0.5


def _fake_run(hit, prec, tray, should_have=10, captured=20):
    """A minimal single-run result shaped like run_september_sim's return, with
    just the summary fields aggregate_multi_run reads."""
    return {
        'counts': {'captured': captured},
        'summary': {
            'hit_rate_v2': hit, 'precision': prec, 'tray_rate': tray,
            'should_have_ideal_items': should_have,
        },
    }


def test_aggregate_multi_run_median_and_band():
    """The governance shape: median + min-max band + per-run values over N
    synthetic runs. Uses the two-run-variance numbers from the audit
    (precision 0.667 vs 0.5) plus a third to make an odd median."""
    runs = [
        _fake_run(1.0, 0.667, 0.0, should_have=8, captured=26),
        _fake_run(0.9, 0.5, 0.1, should_have=14, captured=30),
        _fake_run(0.95, 0.6, 0.05, should_have=10, captured=28),
    ]
    agg = sim_september.aggregate_multi_run(runs)
    assert agg['runs'] == 3
    # hit_rate_v2: values [1.0, 0.9, 0.95] -> median 0.95, band 0.9..1.0
    hr = agg['metrics']['hit_rate_v2']
    assert hr['median'] == 0.95
    assert hr['min'] == 0.9
    assert hr['max'] == 1.0
    assert hr['values'] == [1.0, 0.9, 0.95]
    # precision: [0.667, 0.5, 0.6] -> median 0.6, band 0.5..0.667
    pr = agg['metrics']['precision']
    assert pr['median'] == 0.6
    assert pr['min'] == 0.5
    assert pr['max'] == 0.667
    # per-run detail is preserved for drill-down.
    assert len(agg['per_run']) == 3
    assert agg['per_run'][0]['captured'] == 26
    assert agg['per_run'][1]['should_have_ideal_items'] == 14


def test_aggregate_multi_run_two_run_demonstration():
    """The exact 2-run variance from the audit (captured 26 vs 30, precision
    0.667 vs 0.5): the median-with-band makes the spread explicit instead of
    publishing one fragile point. This is the governance-number contract."""
    runs = [
        _fake_run(1.0, 0.667, 0.0, should_have=8, captured=26),
        _fake_run(0.9, 0.5, 0.0, should_have=14, captured=30),
    ]
    agg = sim_september.aggregate_multi_run(runs)
    pr = agg['metrics']['precision']
    # Even count -> median is the average of the two.
    assert pr['median'] == round((0.667 + 0.5) / 2, 4)
    assert pr['min'] == 0.5
    assert pr['max'] == 0.667
    # The band width is the honest uncertainty a single run would have hidden.
    assert round(pr['max'] - pr['min'], 4) == 0.167


def test_aggregate_multi_run_ignores_none_metric():
    """A run with a None metric (empty window) is excluded from that metric's
    median/band but still appears in per_run."""
    runs = [
        _fake_run(0.8, 0.9, 0.0),
        {'counts': {'captured': 0},
         'summary': {'hit_rate_v2': None, 'precision': None,
                     'tray_rate': None, 'should_have_ideal_items': 0}},
    ]
    agg = sim_september.aggregate_multi_run(runs)
    assert agg['metrics']['hit_rate_v2']['median'] == 0.8   # only the real run
    assert agg['metrics']['hit_rate_v2']['values'] == [0.8, None]
    assert len(agg['per_run']) == 2


def test_run_multi_clamps_runs_and_aggregates(real_db, tmp_path):
    """run_september_sim_multi runs the full sim N times (via injected seams,
    offline) and aggregates. Clamps runs to MULTI_RUN_MAX."""
    agg = sim_september.run_september_sim_multi(
        user_id=real_db[1], start_date='2025-08-15', end_date='2025-10-01',
        runs=99,  # absurd -> clamped
        real_db=real_db[0],
        fetch_metadata=_fake_fetch_metadata,
        fetch_full=_fake_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse,
        grade_batch=_fake_grade_batch,
        shadow_dir=str(tmp_path / 'shadow'),
    )
    assert agg['runs'] == sim_september.MULTI_RUN_MAX
    assert 'metrics' in agg and 'hit_rate_v2' in agg['metrics']
    assert len(agg['per_run']) == sim_september.MULTI_RUN_MAX
    # Deterministic fake grader => identical runs => zero band.
    hr = agg['metrics']['hit_rate_v2']
    assert hr['min'] == hr['max'] == hr['median']
