"""B1 phase 2a — instrumentation fidelity for the render manifest.

Four things are pinned here, and each one replaces an assertion that did not
actually prove what it claimed.

1. THE DIFFERENTIAL BYTE TEST. Render the same fixture twice through the REAL
   _generate_html_v2 — RENDER_MANIFEST_ENABLED off, then on — and assert
   strip_markers(html_on) == html_off BYTE FOR BYTE, plus subject and
   preheader identical as STRINGS. A byte-identical claim has been made here
   before and been wrong (336 diffs in a claimed no-op), so the claim gets a
   test that would catch that.

2. THE STALE-LEDGER SWAP (caveat 1). _v2_compact_rerender_if_needed and
   _v2_hard_fit_rerender_if_needed call _generate_html_v2 RECURSIVELY, and
   that call resets self._manifest_rows. On the keep-the-original branch they
   return the OUTER html — so without a save/restore the ledger is the
   DISCARDED INNER render's while the html is the outer's, and
   build_manifest's by_key join attaches the inner item's title/date/kid to
   the outer render's surviving key. Silent wrong-attribute corruption
   reported as conservation_ok=1.

   Two defences, both tested: the save/restore (correctness), and the
   per-render nonce (loudness). The nonce variant deliberately DISABLES the
   restore and asserts conservation_ok == 0 — the loudness net is proven, not
   assumed. A third assertion shows that with bare ordinal keys (the
   pre-2026-08-07 format) the exact same mismatch is SILENT, which is the
   whole argument for the nonce.

3. COVERAGE (caveat 2). op_row_count == manifest_row_count on a fixture
   carrying all three operational row producers — a regular row, a
   General-School line, and a schedule change. Schedule-change rows shipped
   unmarked for the whole of phase 1; this assertion is what catches the
   NEXT unmarked producer without anyone remembering to look.

4. dropped_after_emit is NOT a drop count (caveat 4) — the docstring says so
   now, and a test pins the property that made the old wording misleading.
"""
import datetime
import json
import os
import re
import sys

import pytest
import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import render_manifest as rm
from digest_sender import DigestSender
from measurement_consent import CONSENTED_ACCOUNTS

FLAG = 'RENDER_MANIFEST_ENABLED'
CONSENTED_EMAIL = 'alixgrosbard@gmail.com'
assert CONSENTED_EMAIL in CONSENTED_ACCOUNTS

NY = pytz.timezone('America/New_York')
ANCHOR = NY.localize(datetime.datetime(2026, 6, 12, 8, 0))   # Friday 8 AM
GS_PILE_DAY = '2026-06-14'


def _sender(db=None, user_id=None):
    s = DigestSender(None, 'https://dailynest.io', db, user_id=user_id)
    s._v2_local_now_cache = ANCHOR
    return s


def _sender_with_db(tmp, email=CONSENTED_EMAIL):
    from database import Database
    db = Database(db_path=os.path.join(str(tmp), 't.db'))
    uid = db.create_user(email, 'g-1', 'Test Parent')
    db.update_user(uid, timezone='America/New_York')
    return _sender(db, uid), db, uid


def _events():
    return [
        {'title': 'Soccer Practice Cleats Reminder', 'date': '2026-06-14',
         'child': 'Jack', 'event_id': 'ev1', 'id': 'ev1',
         'gmail_id': 'gm-ev1'},
        {'title': 'Piano Recital at the Community Hall', 'date': '2026-06-15',
         'child': 'Jack', 'event_id': 'ev2', 'id': 'ev2',
         'gmail_id': 'gm-ev2'},
    ]


def _gs_pile(n=17, gmail_id='gs-src-1'):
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


def _schedule_changes():
    """Near-term (within 2 days of ANCHOR) so the block's own gate keeps
    them — a far-future change drops OUT of the red-flag box by design."""
    return [
        {'change': 'Early dismissal at noon', 'date': '2026-06-12',
         'child': 'Jack', 'event_id': 'sc1', 'gmail_id': 'gm-sc1'},
        {'change': 'Bus route 4 is cancelled', 'date': '2026-06-13',
         'child': 'Lucie', 'event_id': 'sc2', 'gmail_id': 'gm-sc2'},
    ]


def _parsed(events, schedule_changes=None):
    return {'summary': '', 'events': events, 'action_items': [],
            'schedule_changes': list(schedule_changes or []),
            'items_to_bring': [], 'coming_up': []}


def _preheader(sender):
    return ((getattr(sender, '_assembly_ledger', None) or {})
            .get('surfaces', {}).get('preheader'))


# ---------------------------------------------------------------------------
# 1. THE differential byte test
# ---------------------------------------------------------------------------

def test_flag_off_vs_on_is_byte_identical_html_subject_and_preheader(
        monkeypatch, tmp_path):
    """The only honest form of the byte-identical claim: same fixture, same
    real renderer, markers stripped from the ON render, compared as bytes.
    Subject and preheader compared as STRINGS, not as counts — the test this
    replaces asserted counts while its docstring claimed text."""
    parsed = _parsed(_events() + _gs_pile(17), _schedule_changes())

    monkeypatch.delenv(FLAG, raising=False)
    s_off, db, uid = _sender_with_db(tmp_path)
    html_off = s_off._generate_html_v2(parsed, email_count=4)
    subject_off = s_off._generate_subject(parsed)
    preheader_off = _preheader(s_off)
    assert 'dn-mf' not in html_off
    assert s_off._manifest_rows == []

    monkeypatch.setenv(FLAG, '1')
    s_on = _sender(db, uid)
    html_on = s_on._generate_html_v2(parsed, email_count=4)
    subject_on = s_on._generate_subject(parsed)
    preheader_on = _preheader(s_on)
    assert rm.parse_marker_keys(html_on), 'ON must actually stamp markers'

    stripped = rm.strip_markers(html_on)
    assert stripped == html_off, (
        'flag ON changed customer-visible bytes beyond the markers: '
        f'{len(stripped)} vs {len(html_off)} chars')
    assert subject_on == subject_off
    assert preheader_on == preheader_off
    # And the preheader is a real string on this fixture, so the equality
    # above is not two Nones agreeing.
    assert isinstance(preheader_off, str) and preheader_off


def test_flag_off_writes_no_manifest_columns(monkeypatch, tmp_path):
    """OFF also means the two NEW columns stay untouched — no row at all."""
    monkeypatch.delenv(FLAG, raising=False)
    import sqlite3
    s, db, uid = _sender_with_db(tmp_path)
    s._generate_html_v2(_parsed(_events()), email_count=2)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        assert conn.execute(
            'SELECT count(*) c FROM render_manifests').fetchone()['c'] == 0


# ---------------------------------------------------------------------------
# 2. the stale-ledger swap, both defences
# ---------------------------------------------------------------------------

def _force_keep_original(sender, pad_bytes):
    """Wrap _generate_html_v2 so the RECURSIVE call inside the re-render
    tiers returns a LARGER html than the outer render.

    The recursion itself is completely real — it resets self._manifest_rows,
    mints a new nonce and repopulates the ledger with the inner render's
    keys, which is the whole mechanism under test. The padding only steers
    the size comparison onto the `csize >= size` branch (keep the original),
    which is the branch that discards the inner render and returns the outer
    html. Returns a dict that captures the UN-RESTORED inner ledger, so a
    test can assert what the pre-fix code would have persisted."""
    real = sender._generate_html_v2
    captured = {}

    def _padded(parsed_data, email_count, *a, **kw):
        inner = real(parsed_data, email_count, *a, **kw)
        captured['inner_ledger'] = list(sender._manifest_rows)
        captured['inner_render_id'] = sender._manifest_render_id
        return (inner or '') + ('<!--pad-->' * (pad_bytes // 10))

    sender._generate_html_v2 = _padded
    return captured


def _outer_render(monkeypatch, tmp_path):
    monkeypatch.setenv(FLAG, '1')
    s, db, uid = _sender_with_db(tmp_path)
    parsed = _parsed(_events() + _gs_pile(17), _schedule_changes())
    html = s._generate_html_v2(parsed, email_count=4)
    return s, db, uid, parsed, html


def test_compact_rerender_keep_original_restores_the_outer_ledger(
        monkeypatch, tmp_path):
    """Caveat 1, tier 4. The keep-the-original branch must return the OUTER
    html AND the OUTER ledger — never the discarded inner render's."""
    s, db, uid, parsed, html_outer = _outer_render(monkeypatch, tmp_path)
    outer_ledger = list(s._manifest_rows)
    outer_render_id = s._manifest_render_id
    assert outer_ledger, 'fixture must emit rows'

    captured = _force_keep_original(s, len(html_outer) + 20000)
    s.FINAL_BYTE_BUDGET = 1          # force tier 4 to fire
    out = s._v2_compact_rerender_if_needed(html_outer, parsed, 4)

    assert out == html_outer, 'must be the keep-the-original branch'
    assert captured.get('inner_ledger'), 'the inner render really ran'
    assert captured['inner_render_id'] != outer_render_id, (
        'each render must mint its own nonce')
    assert s._manifest_rows == outer_ledger, (
        'the outer ledger was not restored — the manifest would describe '
        'the outer render with the inner render items')
    assert s._manifest_render_id == outer_render_id

    m = rm.build_manifest(s._manifest_rows, out)
    assert m['untraced_rows'] == []
    assert m['conservation_ok'] is True
    assert m['manifest_row_count'] >= 2


def test_hard_fit_rerender_keep_original_restores_the_outer_ledger(
        monkeypatch, tmp_path):
    """Caveat 1, tier 5 — same shape, same defence."""
    s, db, uid, parsed, html_outer = _outer_render(monkeypatch, tmp_path)
    outer_ledger = list(s._manifest_rows)
    outer_render_id = s._manifest_render_id

    _force_keep_original(s, len(html_outer) + 20000)
    s.HARD_FIT_CEILING = 1           # force tier 5 to fire
    out = s._v2_hard_fit_rerender_if_needed(html_outer, parsed, 4)

    assert out == html_outer
    assert s._manifest_rows == outer_ledger
    assert s._manifest_render_id == outer_render_id
    assert rm.build_manifest(s._manifest_rows, out)['conservation_ok'] is True


def test_rows_json_attributes_match_the_delivered_html_at_each_key(
        monkeypatch, tmp_path):
    """The corruption this fixes is not a bad COUNT, it is a bad JOIN: the
    inner item's title attached to the outer render's key. So assert the
    attributes, not just conservation — every manifest row's recorded title
    must be the text the delivered html actually carries at that key."""
    s, db, uid, parsed, html_outer = _outer_render(monkeypatch, tmp_path)
    captured = _force_keep_original(s, len(html_outer) + 20000)
    s.FINAL_BYTE_BUDGET = 1
    out = s._v2_compact_rerender_if_needed(html_outer, parsed, 4)

    m = rm.build_manifest(s._manifest_rows, out)
    checked = 0
    for row in m['rows']:
        marker = rm.marker(row['key'])
        idx = out.find(marker)
        assert idx >= 0, f"manifest key {row['key']} is not in the html"
        window = out[idx:idx + 3000]
        text = row.get('title') or row.get('task') or row.get('change') or ''
        if not text:
            continue
        # The renderer html-escapes '&' and softens dashes; compare on the
        # significant word tokens rather than the raw string.
        tokens = [t for t in re.findall(r'[A-Za-z]{4,}', text)][:4]
        assert tokens, f'no comparable tokens in {text!r}'
        for tok in tokens:
            assert tok in window, (
                f"row {row['key']} records {text!r} but the delivered html at "
                f"that key does not contain {tok!r} — the ledger and the "
                f"html came from different renders")
        checked += 1
    assert checked >= 2, 'fixture must actually check some rows'

    # And the inner ledger, which is what the pre-fix code left behind,
    # is genuinely DIFFERENT — otherwise this test proves nothing.
    assert captured['inner_ledger'] != s._manifest_rows


def test_disabling_the_restore_is_LOUD_not_silent(monkeypatch, tmp_path):
    """The loudness net, proven rather than assumed.

    Variant with the restore deliberately disabled: build the manifest from
    the UN-RESTORED inner ledger against the OUTER html, exactly what the
    pre-fix code persisted. With the per-render nonce the two key spaces are
    disjoint, so every html key is untraced -> conservation_ok == 0."""
    s, db, uid, parsed, html_outer = _outer_render(monkeypatch, tmp_path)
    captured = _force_keep_original(s, len(html_outer) + 20000)
    s.FINAL_BYTE_BUDGET = 1
    out = s._v2_compact_rerender_if_needed(html_outer, parsed, 4)

    unrestored = captured['inner_ledger']
    assert unrestored, 'the inner render must have produced a ledger'
    bad = rm.build_manifest(unrestored, out)
    assert bad['conservation_ok'] is False, (
        'with the restore off the mismatch must be LOUD')
    assert bad['untraced_rows'], 'every outer key should be untraced'
    assert bad['manifest_row_count'] == 0, (
        'zero key overlap means zero rows are described — nothing is '
        'silently mis-attributed')


def test_without_the_nonce_the_same_mismatch_would_be_SILENT(
        monkeypatch, tmp_path):
    """Why the nonce exists, stated as a test. Re-key both ledgers and the
    html to bare ordinals (the pre-2026-08-07 format) and the identical
    ledger/html mismatch reports conservation_ok = 1 with WRONG attributes
    attached to every row."""
    s, db, uid, parsed, html_outer = _outer_render(monkeypatch, tmp_path)
    captured = _force_keep_original(s, len(html_outer) + 20000)
    s.FINAL_BYTE_BUDGET = 1
    out = s._v2_compact_rerender_if_needed(html_outer, parsed, 4)

    outer_ledger = list(s._manifest_rows)
    inner_ledger = captured['inner_ledger']
    assert outer_ledger and inner_ledger

    def _reordinal(ledger):
        return [(f'r{i:04d}', kind, attrs)
                for i, (_k, kind, attrs) in enumerate(ledger, 1)]

    # The html, re-keyed to bare ordinals the same way.
    ordinal_html = out
    for i, (k, _kind, _attrs) in enumerate(outer_ledger, 1):
        ordinal_html = ordinal_html.replace(rm.marker(k),
                                            rm.marker(f'r{i:04d}'))

    legacy = rm.build_manifest(_reordinal(inner_ledger), ordinal_html)
    # THE POINT: the ledger and the html come from two different renders and
    # the instrument cannot tell. No untraced rows, conservation green, every
    # row described from the WRONG ledger.
    assert legacy['conservation_ok'] is True, (
        'this is the pre-nonce behaviour being documented, not endorsed')
    assert legacy['untraced_rows'] == []
    assert legacy['manifest_row_count'] > 0

    def _text(attrs):
        return attrs.get('title') or attrs.get('change') or attrs.get('task')

    inner_by_ord = {k: a for k, _kind, a in _reordinal(inner_ledger)}
    for row in legacy['rows']:
        assert _text(row) == _text(inner_by_ord[row['key']]), (
            'the legacy manifest describes the row from the INNER ledger')

    # Whether the wrong ledger happens to carry the SAME text is luck (on
    # this fixture both renders emit the same items in the same order).
    # Detection must not depend on luck, so the mechanism is pinned
    # separately over the pure module: identical ordinals, different items,
    # reported clean.
    html_ord = rm.marker('r0001') + '<div>row one</div>'
    lucky = rm.build_manifest([('r0001', 'event', {'title': 'WRONG ITEM'})],
                              html_ord)
    assert lucky['conservation_ok'] is True
    assert lucky['rows'][0]['title'] == 'WRONG ITEM'
    # With per-render nonces the same swap has zero key overlap.
    nonced = rm.build_manifest([('aaaaaa_0001', 'event', {'title': 'WRONG'})],
                               rm.marker('bbbbbb_0001') + '<div>row one</div>')
    assert nonced['conservation_ok'] is False
    assert nonced['rows'] == []


# ---------------------------------------------------------------------------
# 3. coverage — all three operational row producers are marked
# ---------------------------------------------------------------------------

def test_schedule_change_rows_are_marked(monkeypatch, tmp_path):
    """The third producer. Until 2026-08-07 closures and early dismissals
    shipped with no marker at all, so a grader would score every one of them
    as a miss that never had a chance."""
    monkeypatch.setenv(FLAG, '1')
    s, db, uid = _sender_with_db(tmp_path)
    html = s._generate_html_v2(
        _parsed(_events(), _schedule_changes()), email_count=4)
    assert 'Schedule change' in html, 'fixture must render the SC block'
    kinds = [kind for _k, kind, _a in s._manifest_rows]
    assert 'schedule_change' in kinds
    sc_rows = [a for _k, kind, a in s._manifest_rows
               if kind == 'schedule_change']
    # item_attrs must carry the SC block's own title field, which is
    # `change`, not `title` — otherwise the row lands in rows_json with no
    # text at all.
    assert any('dismissal' in (a.get('change') or '').lower()
               for a in sc_rows)
    m = rm.build_manifest(s._manifest_rows, html)
    assert m['conservation_ok'] is True
    assert any(r['kind'] == 'schedule_change' for r in m['rows'])


def test_op_row_count_equals_manifest_row_count_all_three_producers(
        monkeypatch, tmp_path):
    """Caveat 2's standing assertion, on a fixture carrying a schedule
    change, a General-School pile and ordinary rows. A mismatch here means
    an operational row producer exists that nobody marked."""
    monkeypatch.setenv(FLAG, '1')
    s, db, uid = _sender_with_db(tmp_path)
    parsed = _parsed(_events() + _gs_pile(17), _schedule_changes())
    html = s._generate_html_v2(parsed, email_count=4)
    assert 'General School' in html
    assert 'Schedule change' in html

    m = rm.build_manifest(s._manifest_rows, html)
    assert s._v2_rendered_count_available is True
    assert s._v2_rendered_op_row_count == m['manifest_row_count'], (
        f"op_row_count={s._v2_rendered_op_row_count} != "
        f"manifest_row_count={m['manifest_row_count']} — an operational row "
        f"producer is emitting rows nobody marks")


def test_op_row_count_persists_on_the_manifest_row(monkeypatch, tmp_path):
    import email_service
    import sqlite3
    monkeypatch.setenv(FLAG, '1')
    monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '0')
    s, db, uid = _sender_with_db(tmp_path)
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kw: {'id': 'msg-1'})
    ok = s.generate_and_send(
        ['parent@example.com'],
        _parsed(_events() + _gs_pile(17), _schedule_changes()),
        email_count=4)
    assert ok is True
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        row = dict(conn.execute(
            'SELECT * FROM render_manifests ORDER BY id DESC '
            'LIMIT 1').fetchone())
    assert row['op_row_count'] is not None
    assert row['op_row_count'] == row['manifest_row_count']


# ---------------------------------------------------------------------------
# state_json gains school; rows carry fold-aware provenance
# ---------------------------------------------------------------------------

def test_state_snapshot_carries_school_per_kid(monkeypatch, tmp_path):
    monkeypatch.setenv(FLAG, '1')
    s, db, uid = _sender_with_db(tmp_path)
    db.add_child(uid, 'Jack', school='Ethical Culture', class_identifier='1A')
    snap = s._manifest_state_snapshot()
    assert len(snap['kids']) == 1
    kid = snap['kids'][0]
    assert set(kid) == {'name', 'grade', 'school'}
    assert kid['name'] == 'Jack'
    # add_child may canonicalize the school name; what matters is that the
    # field is CARRIED, because the census roster reads it from here.
    assert 'Ethical Culture' in (kid['school'] or '')


def test_item_attrs_carries_the_full_fold_provenance_set():
    """event_consolidation.select_survivor keeps only the SURVIVOR's source
    id, so without _source_email_ids a demand item behind a fold has no
    traceable provenance at all."""
    attrs = rm.item_attrs({
        'title': 'Camp Walden week 2',
        'source_email_id': 'gm-base',
        '_source_email_ids': ['gm-base', 'gm-folded-1', 'gm-folded-2'],
    })
    assert attrs['source_email_ids'] == ['gm-base', 'gm-folded-1',
                                         'gm-folded-2']
    # single-source rows still get the list, built from the scalar fields,
    # so a reader never has to check two shapes
    assert rm.item_attrs({'title': 'x', 'gmail_id': 'g1'})[
        'source_email_ids'] == ['g1']
    assert 'source_email_ids' not in rm.item_attrs({'title': 'x'})


def test_select_survivor_records_every_members_source_email():
    from event_consolidation import select_survivor
    group = [
        {'title': 'Field Day', 'date': '2026-06-14', 'child': 'Jack',
         'description': 'the longer richer description wins the base slot',
         'source_email_id': 'gm-a', 'id': 'e-a'},
        {'title': 'Field Day', 'date': '2026-06-14', 'child': 'Jack',
         'source_email_id': 'gm-b', 'id': 'e-b'},
    ]
    survivor = select_survivor(group)
    assert set(survivor['_source_email_ids']) == {'gm-a', 'gm-b'}
    # base is not mutated (survivor is a copy)
    assert '_source_email_ids' not in group[0]


# ---------------------------------------------------------------------------
# tray_json — a DB fact, deliberately OUTSIDE conservation
# ---------------------------------------------------------------------------

def test_tray_json_persists_and_never_enters_conservation(monkeypatch,
                                                          tmp_path):
    """The hidden-items footer renders ONE collapsed summary line, so the
    individual items are nowhere in the html and per-item markers would
    yield exactly zero rows. tray_json carries them; R, F,
    manifest_row_count and op_row_count must be untouched by it."""
    import email_service
    import sqlite3
    monkeypatch.setenv(FLAG, '1')
    monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '0')
    s, db, uid = _sender_with_db(tmp_path)

    hidden = {
        'events': [{'event_id': 'h1', 'title': 'Gala fundraiser dinner',
                    'date': '2026-06-20', 'child': 'Family',
                    'hidden_reason': 'family_noise',
                    'source_email_id': 'gm-hidden-1'}],
        'actions': [{'item_id': 'h2', 'task': 'Buy raffle tickets',
                     'deadline': '2026-06-18',
                     'hidden_reason': 'family_noise'}],
    }
    db.get_hidden_items_for_user_since = lambda *a, **kw: dict(
        events=list(hidden['events']), actions=list(hidden['actions']))
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kw: {'id': 'msg-1'})
    ok = s.generate_and_send(['parent@example.com'],
                             _parsed(_events()), email_count=2)
    assert ok is True

    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        row = dict(conn.execute(
            'SELECT * FROM render_manifests ORDER BY id DESC '
            'LIMIT 1').fetchone())
    tray = json.loads(row['tray_json'])
    assert {t['title'] for t in tray} == {'Gala fundraiser dinner',
                                          'Buy raffle tickets'}
    assert {t['kind'] for t in tray} == {'event', 'action'}
    assert all(t['hidden_reason'] == 'family_noise' for t in tray)

    # the load-bearing half: the tray is OUTSIDE the ledger
    rows = json.loads(row['rows_json'])
    assert not any((r.get('title') or '') == 'Gala fundraiser dinner'
                   for r in rows)
    assert row['manifest_row_count'] == len(rows)
    assert row['op_row_count'] == row['manifest_row_count']
    assert row['untraced_rows'] == 0 and row['conservation_ok'] == 1


def test_tray_json_is_null_when_nothing_was_hidden(monkeypatch, tmp_path):
    import email_service
    import sqlite3
    monkeypatch.setenv(FLAG, '1')
    monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '0')
    s, db, uid = _sender_with_db(tmp_path)
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kw: {'id': 'msg-1'})
    s.generate_and_send(['parent@example.com'], _parsed(_events()),
                        email_count=2)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        row = dict(conn.execute(
            'SELECT * FROM render_manifests ORDER BY id DESC '
            'LIMIT 1').fetchone())
    assert row['tray_json'] is None


# ---------------------------------------------------------------------------
# 4. dropped_after_emit is not a drop count
# ---------------------------------------------------------------------------

def test_dropped_after_emit_is_dominated_by_exploratory_re_emission(
        monkeypatch, tmp_path):
    """Caveat 4, pinned as a property rather than a warning in a comment:
    on a real render, keys are minted far in excess of the rows that ship,
    because _v2_render_sorted_rows is called ~22 times per render with
    several call sites re-rendering the same bucket. Any reader treating
    R - F as 'rows we dropped' is reading branch exploration."""
    monkeypatch.setenv(FLAG, '1')
    s, db, uid = _sender_with_db(tmp_path)
    html = s._generate_html_v2(
        _parsed(_events() + _gs_pile(17), _schedule_changes()), email_count=4)
    m = rm.build_manifest(s._manifest_rows, html)
    assert m['conservation_ok'] is True
    assert len(m['dropped_after_emit']) > m['manifest_row_count'], (
        'if this ever stops holding, re-read the docstring at the top of '
        'render_manifest.py before concluding drops went down')


def test_docstring_warns_that_dropped_after_emit_is_not_a_drop_count():
    """The comment invited the misreading; the fix has to be in the file the
    next reader opens."""
    doc = rm.__doc__ or ''
    assert 'NOT A COUNT OF DROPPED ROWS' in doc
