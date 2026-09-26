"""B1 phase 1 — render manifest + conservation (RENDER_MANIFEST_ENABLED).

The instrument: each operational row the digest renderer emits gets a
stable-key HTML comment (<!--dn-mf:KEY-->) prepended to its exact row
string, and the (key, kind, attrs) tuple recorded in a per-render ledger.
Conservation is pure set algebra over the FINAL base_html:

    R - F = dropped_after_emit  (emitted, then removed by a legitimate
                                 later pass: autofix dup-delete, trims,
                                 contract subtraction) — expected, ok.
    F - R = untraced_rows       (html rows nobody recorded) — the defect.

No substring matching against row text; no counting of other markers.

Flag default OFF = zero markers, byte-identical HTML, zero table writes.

Pre-flip fix (post-ba17f81): two additional invariants pinned here.
  Defect A - CONSENT. RENDER_MANIFEST_ENABLED alone is not sufficient at
    either emit site (or the build/persist paths) - the account's email
    must also be in measurement_consent.CONSENTED_ACCOUNTS, the same hard
    boundary smart_scanner's scan_dispositions ledger uses. A
    non-consented account gets zero markers and zero render_manifests
    rows, flag or no flag.
  Defect B - MARKER-SAFE COUNTING. The per-row marker must never change a
    customer-visible count: the subject's "+N more" and
    _contract_surviving_op_row_count must agree with the flag OFF for a
    real doubled-row fixture.
"""
import datetime
import os
import re
import shutil
import sys
import tempfile

import pytest
import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import render_manifest as rm
from digest_sender import DigestSender
from measurement_consent import CONSENTED_ACCOUNTS

FLAG = 'RENDER_MANIFEST_ENABLED'
_MARKER_STRIP_RE = re.compile(r'<!--dn-mf:[A-Za-z0-9_\-]+-->')
CONSENTED_EMAIL = 'alixgrosbard@gmail.com'
assert CONSENTED_EMAIL in CONSENTED_ACCOUNTS
NOT_CONSENTED_EMAIL = 'parent@example.com'
assert NOT_CONSENTED_EMAIL not in CONSENTED_ACCOUNTS

NY = pytz.timezone('America/New_York')
ANCHOR = NY.localize(datetime.datetime(2026, 6, 12, 8, 0))   # Friday 8 AM
GS_PILE_DAY = '2026-06-14'


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv(FLAG, '1')


# ---------------------------------------------------------------------------
# gate function
# ---------------------------------------------------------------------------

def test_flag_default_off(flag_off):
    assert rm.manifest_enabled() is False


def test_flag_truthy_values(monkeypatch):
    for val in ('1', 'true', 'yes', 'on'):
        monkeypatch.setenv(FLAG, val)
        assert rm.manifest_enabled() is True
    for val in ('0', 'false', 'off', ''):
        monkeypatch.setenv(FLAG, val)
        assert rm.manifest_enabled() is False


# ---------------------------------------------------------------------------
# pure set algebra
# ---------------------------------------------------------------------------

def _ledger(*keys):
    return [(k, 'event', {'title': f'Item {k}'}) for k in keys]


def _html_with(*keys, filler='<div>row body — here</div>'):
    return ''.join(rm.marker(k) + filler for k in keys)


def test_all_rows_survive_conserved():
    m = rm.build_manifest(_ledger('a', 'b', 'c'), _html_with('a', 'b', 'c'))
    assert m['conservation_ok'] is True
    assert m['dropped_after_emit'] == []
    assert m['untraced_rows'] == []
    assert m['manifest_row_count'] == 3
    assert m['html_row_count'] == 3
    assert [r['key'] for r in m['rows']] == ['a', 'b', 'c']
    assert m['rows'][0]['title'] == 'Item a'


def test_row_deleted_post_emit_counts_dropped_and_stays_conserved():
    """A later pass (autofix dup-delete, byte trim) removing a whole row —
    marker and all — is the EXPECTED class: it lands in dropped_after_emit
    and conservation stays ok."""
    m = rm.build_manifest(_ledger('a', 'b', 'c'), _html_with('a', 'c'))
    assert m['dropped_after_emit'] == ['b']
    assert m['untraced_rows'] == []
    assert m['conservation_ok'] is True
    assert m['manifest_row_count'] == 2


def test_injected_stray_marker_is_untraced_and_breaks_conservation():
    """An html row nobody recorded is the ONLY real defect class."""
    m = rm.build_manifest(_ledger('a'), _html_with('a', 'zz'))
    assert m['untraced_rows'] == ['zz']
    assert m['conservation_ok'] is False
    # No ledger entry for zz -> no manifest row invented for it.
    assert [r['key'] for r in m['rows']] == ['a']


def test_text_rewrite_between_markers_does_not_affect_conservation():
    """The dash chokepoint (and any other text-level rewrite) mutates row
    TEXT, not marker keys — conservation must be identical before/after."""
    html = _html_with('a', 'b', filler='<div>Pickup — 3 pm — gym</div>')
    rewritten = html.replace('—', ' - ')
    assert '—' not in rewritten and html != rewritten
    m1 = rm.build_manifest(_ledger('a', 'b'), html)
    m2 = rm.build_manifest(_ledger('a', 'b'), rewritten)
    for field in ('dropped_after_emit', 'untraced_rows', 'conservation_ok',
                  'manifest_row_count', 'html_row_count'):
        assert m1[field] == m2[field]


def test_duplicated_row_counts_occurrences_not_keys():
    m = rm.build_manifest(_ledger('a'), _html_with('a', 'a'))
    assert m['html_row_count'] == 2
    assert m['manifest_row_count'] == 1
    assert m['conservation_ok'] is True


def test_no_substring_matching_marker_like_text_is_inert():
    """Only the exact comment form parses; 'dn-mf' prose or a dn-row comment
    can never register as a manifest key."""
    html = '<div>see dn-mf:a in docs</div><!--dn-row--><!--dn-mf:b-->x'
    assert rm.parse_marker_keys(html) == ['b']


# ---------------------------------------------------------------------------
# real DigestSender renders
# ---------------------------------------------------------------------------

def _sender(db=None, user_id=None):
    s = DigestSender(None, 'https://dailynest.io', db, user_id=user_id)
    s._v2_local_now_cache = ANCHOR
    return s


def _sender_with_db(tmp, email=CONSENTED_EMAIL):
    """Default email is CONSENTED (defect A): every existing test in this
    file exercises the marker MECHANICS, not the consent boundary, so the
    fixture defaults to an account the consent gate lets through. Consent
    itself is pinned separately below (test_non_consented_account_*)."""
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user(email, 'g-1', 'Test Parent')
    db.update_user(uid, timezone='America/New_York')
    return _sender(db, uid), db, uid


def _regular_events():
    return [
        {'title': 'Soccer Practice Cleats Reminder', 'date': '2026-06-14',
         'child': 'Jack', 'event_id': 'ev1', 'id': 'ev1'},
        {'title': 'Piano Recital at the Community Hall', 'date': '2026-06-15',
         'child': 'Jack', 'event_id': 'ev2', 'id': 'ev2'},
    ]


def _gs_pile(n=17, gmail_id='gs-src-1'):
    """Schoolwide Family rows from one bulk sender — the shape the General
    School partition claims (mirrors tests/test_gs_block_source_fold.py)."""
    subj = 'Maple Street Summer Wrap-Up: Schedule & Activities'
    sender = 'Maple Street School <office@maplestreet.org>'
    titles = [
        'All School Assembly in the auditorium',
        'School-wide Field Day on the lower field',
        'PTA Coffee morning for all families',
        'Town hall with the principal',
        'All School closing assembly',
        'School-wide book fair opens',
        'PTA bake sale for all families',
        'School-wide spirit day, wear blue',
        'All School picnic on the green',
        'School-wide talent show',
        'PTA used uniform sale',
        'All School sing-along',
        'School-wide art showcase',
        'PTA welcome table for new families',
        'All School yearbook signing',
        'Town hall on the new schedule',
        'All School Shabbat celebration',
    ]
    return [
        {'title': titles[i % len(titles)], 'date': GS_PILE_DAY,
         'child': 'Family', 'gmail_id': gmail_id,
         'event_id': f'gse{i}', 'id': f'gse{i}',
         'source_subject_full': subj, 'source_subject': subj,
         'source_sender': sender}
        for i in range(n)
    ]


def _parsed(events):
    return {'summary': '', 'events': events, 'action_items': [],
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}


def test_flag_on_render_records_ledger_and_conserves(flag_on, tmp_path):
    s, db, uid = _sender_with_db(str(tmp_path))
    html = s._generate_html_v2(_parsed(_regular_events()), email_count=2)
    ledger = list(s._manifest_rows)
    assert len(ledger) >= 2, 'both emitted rows must be in the ledger'
    keys_in_html = rm.parse_marker_keys(html)
    assert keys_in_html, 'flag ON must stamp markers into the html'
    m = rm.build_manifest(ledger, html)
    assert m['untraced_rows'] == []
    assert m['conservation_ok'] is True
    assert m['manifest_row_count'] >= 2
    # ledger keys unique within the render
    keys = [k for k, _, _ in ledger]
    assert len(keys) == len(set(keys))


def test_general_school_lines_present_in_final_set(flag_on, tmp_path):
    """The second emit site: a General School pile's member lines must each
    carry a marker and land in F (the pile's source banner does not)."""
    s, db, uid = _sender_with_db(str(tmp_path))
    html = s._generate_html_v2(_parsed(_gs_pile(17)), email_count=3)
    assert 'General School' in html, 'fixture must exercise the GS block'
    ledger = list(s._manifest_rows)
    m = rm.build_manifest(ledger, html)
    assert m['untraced_rows'] == []
    assert m['conservation_ok'] is True
    # The v2 dedup legitimately collapses the near-identical schoolwide
    # titles before the GS block renders (5 survivors of 17 on this
    # fixture); every SURVIVING GS line must be marked and traced in F.
    assert m['manifest_row_count'] >= 5, (
        f"expected the surviving GS member lines traced in F, got "
        f"{m['manifest_row_count']}")
    # And the GS lines really are the second emit site: their ledger attrs
    # carry the pile's gmail_id.
    gs_rows = [r for r in m['rows'] if r.get('gmail_id') == 'gs-src-1']
    assert len(gs_rows) >= 5


def test_flag_off_zero_markers_and_byte_identical(flag_off, tmp_path,
                                                  monkeypatch):
    """OFF = zero markers AND the bytes differ from an ON render ONLY by
    the markers (strip the ON render's markers -> identical bytes). That is
    the strongest offline proof the OFF path is untouched."""
    events = _regular_events() + _gs_pile(17)
    s_off, db, uid = _sender_with_db(str(tmp_path))
    html_off = s_off._generate_html_v2(_parsed(events), email_count=3)
    assert 'dn-mf' not in html_off
    assert s_off._manifest_rows == []

    monkeypatch.setenv(FLAG, '1')
    s_on = _sender(db, uid)
    html_on = s_on._generate_html_v2(_parsed(events), email_count=3)
    assert rm.parse_marker_keys(html_on)
    assert _MARKER_STRIP_RE.sub('', html_on) == html_off


# ---------------------------------------------------------------------------
# defect A: consent boundary (pre-flip fix, post-ba17f81)
# ---------------------------------------------------------------------------

def test_non_consented_account_flag_on_writes_zero_markers(flag_on, tmp_path):
    """A non-consented account must get zero markers regardless of the
    flag - mirrors test_scan_dispositions.test_non_consented_account_
    writes_nothing's boundary."""
    s, db, uid = _sender_with_db(str(tmp_path), email=NOT_CONSENTED_EMAIL)
    html = s._generate_html_v2(_parsed(_regular_events()), email_count=2)
    assert 'dn-mf' not in html
    assert s._manifest_rows == []
    assert s._manifest_write_allowed() is False


def test_non_consented_account_flag_on_persists_zero_rows(monkeypatch):
    """End-to-end: a non-consented account with the flag ON sends normally
    but writes zero render_manifests rows."""
    tmp = tempfile.mkdtemp()
    try:
        import email_service
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '0')
        s, db, uid = _sender_with_db(tmp, email=NOT_CONSENTED_EMAIL)
        sent = []
        monkeypatch.setattr(
            email_service, 'send_email',
            lambda **kw: sent.append(kw.get('html_body')) or {'id': 'msg-1'})
        ok = s.generate_and_send(['parent2@example.com'],
                                 _parsed(_regular_events()), email_count=2)
        assert ok is True and sent
        assert 'dn-mf' not in sent[0]
        assert _manifest_table_rows(db) == []
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_consented_account_flag_on_still_gets_markers(flag_on, tmp_path):
    """Regression guard: the consent fix must not accidentally kill the
    feature for the 3 accounts it exists for."""
    s, db, uid = _sender_with_db(str(tmp_path), email=CONSENTED_EMAIL)
    html = s._generate_html_v2(_parsed(_regular_events()), email_count=2)
    assert rm.parse_marker_keys(html)
    assert s._manifest_rows
    assert s._manifest_write_allowed() is True


def test_manifest_consented_reads_cached_email_not_a_fresh_db_hit(tmp_path):
    """_manifest_consented must use self._cached_user_email (populated once
    in __init__) rather than round-tripping the DB - the emit sites call it
    once per row."""
    s, db, uid = _sender_with_db(str(tmp_path), email=CONSENTED_EMAIL)
    assert s._cached_user_email == CONSENTED_EMAIL
    calls = {'n': 0}
    real_get_user = db.get_user

    def _counting_get_user(*a, **kw):
        calls['n'] += 1
        return real_get_user(*a, **kw)
    db.get_user = _counting_get_user
    assert s._manifest_consented() is True
    assert calls['n'] == 0, '_manifest_consented must not hit the DB again'


# ---------------------------------------------------------------------------
# defect B: marker-safe dedup/counting (pre-flip fix, post-ba17f81)
# ---------------------------------------------------------------------------

def test_distinct_surviving_row_count_ignores_markers():
    """The shared choke point: two byte-identical rows, each carrying its
    OWN unique marker, must still count as ONE surviving row - matching
    exactly what the flag-OFF (unmarked) comparison would produce."""
    row = '<tr><td>Piano Recital at the Community Hall</td></tr>'
    unmarked_rows = [row, row]
    html_off = row + row
    n_off = DigestSender._distinct_surviving_row_count(unmarked_rows, html_off)

    marked_rows = [rm.marker('r0001') + row, rm.marker('r0002') + row]
    html_on = ''.join(marked_rows)
    n_on = DigestSender._distinct_surviving_row_count(marked_rows, html_on)

    assert n_off == n_on == 1


def test_contract_surviving_op_row_count_marker_parity(flag_on, tmp_path):
    """A real doubled row string, recorded twice (mirrors the documented
    exploratory-branch double-record case) with markers ON vs a plain
    double-record with markers OFF, must produce the SAME surviving count."""
    s_off, db, uid = _sender_with_db(str(tmp_path))
    row = '<tr><td>Piano Recital at the Community Hall</td></tr>'
    s_off._v2_rendered_op_rows = [row, row]
    n_off = s_off._contract_surviving_op_row_count(row + row)

    s_on = _sender(db, uid)
    marked = [rm.marker('r0001') + row, rm.marker('r0002') + row]
    s_on._v2_rendered_op_rows = marked
    n_on = s_on._contract_surviving_op_row_count(''.join(marked))

    assert n_off == n_on == 1


def test_subject_more_count_and_surviving_count_identical_flag_on_vs_off(
        monkeypatch, tmp_path):
    """Full-pipeline doubled-row fixture (task item (c)): the subject's
    "+N more" text and the body-true surviving-row count must match
    between RENDER_MANIFEST_ENABLED on and off for the exact same items."""
    events = _regular_events() + [
        {'title': 'Piano Recital at the Community Hall', 'date': '2026-06-15',
         'child': 'Jack', 'event_id': 'ev2-dup', 'id': 'ev2-dup'},
    ]

    monkeypatch.delenv(FLAG, raising=False)
    s_off, db, uid = _sender_with_db(str(tmp_path))
    html_off = s_off._generate_html_v2(_parsed(events), email_count=3)
    count_off = s_off._v2_rendered_op_row_count
    avail_off = s_off._v2_rendered_count_available
    surviving_off = s_off._contract_surviving_op_row_count(html_off)

    monkeypatch.setenv(FLAG, '1')
    s_on = _sender(db, uid)
    html_on = s_on._generate_html_v2(_parsed(events), email_count=3)
    count_on = s_on._v2_rendered_op_row_count
    avail_on = s_on._v2_rendered_count_available
    surviving_on = s_on._contract_surviving_op_row_count(html_on)

    assert avail_off and avail_on
    assert count_off == count_on, (
        f"flag OFF derived {count_off} rendered op rows, "
        f"flag ON derived {count_on} - the marker broke count parity")
    assert surviving_off == surviving_on


# ---------------------------------------------------------------------------
# full generate_and_send flow: persist wiring + log_digest linkage
# ---------------------------------------------------------------------------

def _manifest_table_rows(db):
    import sqlite3
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(
            'SELECT * FROM render_manifests ORDER BY id').fetchall()]


def _run_send(monkeypatch, tmp, flag_value):
    import email_service
    if flag_value is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, flag_value)
    monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '0')
    s, db, uid = _sender_with_db(tmp)
    sent = []

    def _fake_send(to=None, subject=None, html_body=None, text_body=None,
                   extra_headers=None, idempotency_key=None, **kw):
        sent.append((to, html_body))
        return {'id': f'msg-{len(sent)}'}

    monkeypatch.setattr(email_service, 'send_email', _fake_send)
    ok = s.generate_and_send(['parent@example.com'],
                             _parsed(_regular_events()), email_count=2)
    return ok, s, db, uid, sent


def test_send_flag_on_persists_sent_manifest_linked_to_history(monkeypatch):
    tmp = tempfile.mkdtemp()
    try:
        ok, s, db, uid, sent = _run_send(monkeypatch, tmp, '1')
        assert ok is True and len(sent) == 1
        rows = _manifest_table_rows(db)
        assert len(rows) == 1
        row = rows[0]
        assert row['status'] == 'sent'
        assert row['user_id'] == uid
        assert row['manifest_row_count'] >= 2
        assert row['untraced_rows'] == 0
        assert row['conservation_ok'] == 1
        assert row['local_date'] == ANCHOR.strftime('%Y-%m-%d')
        # linked to the digest_history row log_digest now returns
        hist = db.get_user_digest_history(uid, 1)
        assert hist and row['digest_history_id'] == hist[0]['id']
        # state snapshot captured (tz at minimum for this fixture)
        import json
        state = json.loads(row['state_json'])
        assert state.get('timezone') == 'America/New_York'
        assert state.get('household_member_ids') == [uid]
        # the sent html carries the (invisible) markers
        assert 'dn-mf' in sent[0][1]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_send_flag_off_zero_table_writes_zero_markers(monkeypatch):
    tmp = tempfile.mkdtemp()
    try:
        ok, s, db, uid, sent = _run_send(monkeypatch, tmp, None)
        assert ok is True and len(sent) == 1
        assert _manifest_table_rows(db) == []
        assert 'dn-mf' not in sent[0][1]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_manifest_persist_failure_never_affects_send(monkeypatch):
    tmp = tempfile.mkdtemp()
    try:
        import email_service
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '0')
        s, db, uid = _sender_with_db(tmp)
        db.insert_render_manifest = lambda **kw: (_ for _ in ()).throw(
            RuntimeError('manifest table on fire'))
        sent = []
        monkeypatch.setattr(
            email_service, 'send_email',
            lambda **kw: sent.append(1) or {'id': 'msg-1'})
        ok = s.generate_and_send(['parent@example.com'],
                                 _parsed(_regular_events()), email_count=2)
        assert ok is True and sent, 'a manifest failure must never block a send'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# log_digest return value (additive)
# ---------------------------------------------------------------------------

def test_log_digest_returns_new_row_id(tmp_path):
    from database import Database
    db = Database(db_path=os.path.join(str(tmp_path), 'ld.db'))
    uid = db.create_user('parent@example.com', 'g-1', 'Test Parent')
    rid = db.log_digest(3, 5, '<html>x</html>', user_id=uid)
    assert isinstance(rid, int) and rid > 0
    hist = db.get_user_digest_history(uid, 1)
    assert hist[0]['id'] == rid
