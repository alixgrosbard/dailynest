"""RERENDER_COUNT_RESTORE_ENABLED — the body-true survivor state must survive
a DISCARDED tier-4 / tier-5 re-render.

THE DEFECT, in one sentence: `_v2_compact_rerender_if_needed` and
`_v2_hard_fit_rerender_if_needed` call `_generate_html_v2` RECURSIVELY, that
call resets BOTH `self._v2_rendered_op_rows` and the parallel
`self._v2_rendered_op_items`, and on the keep-the-original branch they return
the OUTER html — so the survivor scan at the tail of `_generate_html_v2`
matches the DISCARDED inner (compact) render's row strings against the outer
html and `_v2_rendered_op_row_count` collapses toward zero while
`_v2_rendered_count_available` stays True.

TWO LEDGERS, ONE FLAG, AND THEY ARE NOT EQUALLY BROKEN — say so plainly.
The ROW ledger ships a wrong value today (the collapse above). The ITEM
ledger is provenance-stale on the same branch but, measured across both
tiers with and without the real byte budget at 40 and 120 events, holds
IDENTICAL contents: every `_v2_compact_mode` / `_v2_hard_fit_mode` gate in
`digest_sender` changes row BYTES and none changes row SELECTION. It is
restored under the same flag because the two are one survivor state (a
half-restore leaves the count describing one render and
`_v2_subject_lead`'s survivor screen describing another) and because that
equality is a property of today's compact mode, not an invariant. The item
tests therefore use a SENTINEL rather than pretending to observe a
divergence that does not currently occur — see
`_render_forcing_keep_original`.

That pair (available True, count 0) is precisely what
`_maybe_send_quiet_start` reads to decide a first-ever digest is empty. So a
first digest carrying real rows can be replaced by the "nothing needs you yet"
email — and `QUIET_START_EMAIL` is a default-ON kill switch, so this is not a
dark path. First digests are also among the LARGEST a household ever gets (the
initial scan writes 30 days of backfill), which correlates "over budget" with
"first ever" rather than making them independent.

Nothing here stubs the re-render. `_render_forcing_keep_original` drives the
REAL recursion and only pads the inner render's bytes, which steers the size
comparison onto the `csize >= size` / `hsize >= size` branch — the branch that
throws the inner render away. Same technique as
`tests/test_manifest_rerender_parity.py:_force_keep_original`.

Byte-identity is NOT claimed for the flag ON. OFF is byte-identical and
decision-identical (pinned below). ON deliberately moves the SUBJECT's
"+N more" and the quiet-start decision on the keep-the-original branch; the
html body is the outer render's either way and does not move. The item
restore moves nothing measurable today and is a guarantee, not a repair.
"""
import datetime
import os
import sys

import pytest
import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import email_service
from database import Database
from digest_sender import DigestSender

FLAG = 'RERENDER_COUNT_RESTORE_ENABLED'

NY = pytz.timezone('America/New_York')
ANCHOR = NY.localize(datetime.datetime(2026, 6, 12, 8, 0))   # Friday 8 AM


# ---------------------------------------------------------------------------
# fixture
# ---------------------------------------------------------------------------

def _events():
    """Rows that carry a description, because that is what tier-4 compact mode
    DROPS (`_v2_render_event_row`'s why-subtitle is suppressed when
    `_v2_compact_mode` is set). A description-free row renders identically in
    both modes and would hide the defect."""
    return [
        {'title': 'Soccer Practice Cleats Reminder', 'date': '2026-06-14',
         'child': 'Jack', 'event_id': 'ev1', 'id': 'ev1', 'gmail_id': 'gm-ev1',
         'description': 'Coach asks that every player bring shin guards and a '
                        'labelled water bottle to the lower field.'},
        {'title': 'Piano Recital at the Community Hall', 'date': '2026-06-15',
         'child': 'Jack', 'event_id': 'ev2', 'id': 'ev2', 'gmail_id': 'gm-ev2',
         'description': 'Doors open thirty minutes early and seating is not '
                        'reserved, so arrive with time to spare.'},
        {'title': 'Class Trip to the Botanical Garden', 'date': '2026-06-16',
         'child': 'Lucie', 'event_id': 'ev3', 'id': 'ev3', 'gmail_id': 'gm-ev3',
         'description': 'Students need a bagged lunch, sunscreen and a light '
                        'jacket for the greenhouse tour.'},
        {'title': 'Swim Team Time Trials', 'date': '2026-06-17',
         'child': 'Lucie', 'event_id': 'ev4', 'id': 'ev4', 'gmail_id': 'gm-ev4',
         'description': 'Swimmers report to the pool deck an hour before the '
                        'first heat with caps and goggles.'},
    ]


def _actions():
    return [
        {'task': 'Return the field trip permission slip',
         'deadline': '2026-06-15', 'child': 'Lucie', 'item_id': 'a1',
         'id': 'a1', 'gmail_id': 'gm-a1',
         'description': 'The office needs the signed slip before the bus '
                        'manifest is finalised on Monday morning.'},
        {'task': 'Pay the summer swim club balance', 'deadline': '2026-06-16',
         'child': 'Jack', 'item_id': 'a2', 'id': 'a2', 'gmail_id': 'gm-a2',
         'description': 'The remaining balance is due before the first '
                        'session or the spot is released.'},
    ]


def _schedule_changes():
    """Near-term so the schedule-change block's own gate keeps them."""
    return [
        {'change': 'Early dismissal at noon', 'date': '2026-06-12',
         'child': 'Jack', 'event_id': 'sc1', 'gmail_id': 'gm-sc1'},
        {'change': 'Bus route 4 is cancelled', 'date': '2026-06-13',
         'child': 'Lucie', 'event_id': 'sc2', 'gmail_id': 'gm-sc2'},
    ]


def _parsed(with_schedule_changes=True):
    return {'summary': '', 'events': _events(), 'action_items': _actions(),
            'schedule_changes': (_schedule_changes()
                                 if with_schedule_changes else []),
            'items_to_bring': [], 'coming_up': []}


_SEQ = [0]


def _sender(tmp_path, email=None):
    _SEQ[0] += 1
    n = _SEQ[0]
    db = Database(db_path=os.path.join(str(tmp_path), f'rc{n}.db'))
    uid = db.create_user(email or f'parent{n}@example.com', f'g-{n}',
                         'Test Parent')
    db.update_user(uid, timezone='America/New_York')
    s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    s._v2_local_now_cache = ANCHOR
    # Tiers 1-3 are not what this is about, and a budget of 1 would otherwise
    # make them trim the OUTER html too. Neutered so the only thing moving is
    # the tier-4 / tier-5 recursion.
    s._v2_enforce_final_byte_budget = lambda html, *a, **kw: html
    return s, db, uid


# ---------------------------------------------------------------------------
# the driver: the REAL recursion, steered onto keep-the-original
# ---------------------------------------------------------------------------

ITEM_SENTINEL = ('event', {'title': 'SENTINEL - inner render only',
                           'event_id': 'inner-sentinel'})


def _render_forcing_keep_original(s, parsed, tier='compact', email_count=4,
                                  send=None, mark_inner_items=False):
    """Run a full `_generate_html_v2` (or `generate_and_send`) in which the
    named re-render tier really fires, really recurses, and really lands on
    the keep-the-original branch.

    The wrapper distinguishes the OUTER call from the recursive INNER one by
    depth, so only the inner render's bytes are padded. The inner render is
    otherwise completely real: it resets `_v2_rendered_op_rows` /
    `_v2_rendered_op_items` and refills them with its own, which is the whole
    mechanism under test.

    `mark_inner_items` appends ITEM_SENTINEL to the inner render's item
    ledger. It exists because, measured, today's compact and hard-fit modes
    change row BYTES and never row SELECTION, so the two renders' ITEM
    ledgers hold identical contents and a plain equality assertion could not
    tell a restore from a no-op. The sentinel stands in for the first future
    compact-mode change that drops or caps a ROW — exactly what the item
    restore is a guarantee against.
    """
    if tier == 'compact':
        s.FINAL_BYTE_BUDGET = 1        # tier 4 always fires
    else:
        s.HARD_FIT_CEILING = 1         # tier 5 always fires
    real = s._generate_html_v2
    state = {'depth': 0, 'inner_rows': None, 'inner_items': None}

    def _wrapped(parsed_data, email_count, *a, **kw):
        state['depth'] += 1
        try:
            out = real(parsed_data, email_count, *a, **kw)
        finally:
            state['depth'] -= 1
        if state['depth'] >= 1:        # we are the recursive inner render
            if mark_inner_items:
                (s._v2_rendered_op_items or []).append(ITEM_SENTINEL)
            state['inner_rows'] = list(
                getattr(s, '_v2_rendered_op_rows', None) or [])
            state['inner_items'] = list(
                getattr(s, '_v2_rendered_op_items', None) or [])
            return (out or '') + '<!--pad-->' * 8000
        return out

    s._generate_html_v2 = _wrapped
    if send is None:
        state['html'] = _wrapped(parsed, email_count)
    else:
        state['sent'] = s.generate_and_send(send, parsed, email_count)
    return state


def _normal_count(s, parsed, email_count=4):
    s._generate_html_v2(parsed, email_count)
    return s._v2_rendered_op_row_count


# ---------------------------------------------------------------------------
# 1. the defect, pinned with the flag OFF
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('tier', ['compact', 'hard_fit'])
def test_flag_off_the_count_collapses_on_keep_the_original(
        monkeypatch, tmp_path, tier):
    """DOCUMENTS THE DEFECT. With the flag OFF the survivor scan runs the
    discarded inner render's rows against the outer html, so the count
    collapses. If someone repairs this WITHOUT the flag, this test fails
    loudly instead of the change going in silently."""
    monkeypatch.setenv(FLAG, '0')
    parsed = _parsed()

    s_ref, _, _ = _sender(tmp_path)
    normal = _normal_count(s_ref, parsed)
    assert normal >= 4, 'fixture must render several operational rows'

    s, _, _ = _sender(tmp_path)
    state = _render_forcing_keep_original(s, parsed, tier=tier)

    assert state['inner_rows'], 'the recursive inner render really ran'
    assert s._v2_rendered_count_available is True, (
        'the collapse is dangerous precisely because it still reports the '
        'count as available')
    assert s._v2_rendered_op_row_count < normal, (
        f'{tier}: expected the stale-ledger collapse, got '
        f'{s._v2_rendered_op_row_count} vs a normal render of {normal}')


def test_flag_off_the_count_collapses_to_zero_with_no_schedule_changes(
        monkeypatch, tmp_path):
    """The exact (available=True, count=0) pair `_maybe_send_quiet_start`
    treats as 'this digest is empty'. Schedule-change rows happen to render
    identically in compact mode, which is the only reason the collapse is
    partial rather than total on the fixture above."""
    monkeypatch.setenv(FLAG, '0')
    parsed = _parsed(with_schedule_changes=False)

    s_ref, _, _ = _sender(tmp_path)
    assert _normal_count(s_ref, parsed) >= 4

    s, _, _ = _sender(tmp_path)
    _render_forcing_keep_original(s, parsed, tier='compact')
    assert s._v2_rendered_count_available is True
    assert s._v2_rendered_op_row_count == 0


# ---------------------------------------------------------------------------
# 2. the fix, with the flag ON
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('tier', ['compact', 'hard_fit'])
@pytest.mark.parametrize('with_sc', [True, False])
def test_flag_on_the_count_survives_the_discarded_rerender(
        monkeypatch, tmp_path, tier, with_sc):
    """ON, the keep-the-original branch restores the OUTER ledger, so the
    count equals the count the same fixture produces with no re-render at
    all — which is the number the reader's eyes would agree with."""
    monkeypatch.setenv(FLAG, '1')
    parsed = _parsed(with_schedule_changes=with_sc)

    s_ref, _, _ = _sender(tmp_path)
    normal = _normal_count(s_ref, parsed)
    assert normal >= 4

    s, _, _ = _sender(tmp_path)
    state = _render_forcing_keep_original(s, parsed, tier=tier)

    assert state['inner_rows'], 'the recursion must still be real'
    assert s._v2_rendered_count_available is True
    assert s._v2_rendered_op_row_count == normal, (
        f'{tier}: outer ledger was not restored '
        f'({s._v2_rendered_op_row_count} vs {normal})')


@pytest.mark.parametrize('tier', ['compact', 'hard_fit'])
def test_flag_on_restores_the_ledger_on_the_exception_path_too(
        monkeypatch, tmp_path, tier):
    """The re-render tiers are fail-open: an exception keeps the original
    html. The ledger has to come back on that path as well, or a crashed
    re-render leaves a half-populated inner ledger behind."""
    monkeypatch.setenv(FLAG, '1')
    parsed = _parsed()
    s, _, _ = _sender(tmp_path)
    html = s._generate_html_v2(parsed, 4)
    outer_rows = list(s._v2_rendered_op_rows)
    assert outer_rows

    outer_items = list(s._v2_rendered_op_items)
    assert outer_items

    def _boom(parsed_data, email_count, *a, **kw):
        s._v2_rendered_op_rows = ['<!--inner junk-->']
        s._v2_rendered_op_items = [ITEM_SENTINEL]
        raise RuntimeError('re-render blew up')

    s._generate_html_v2 = _boom
    if tier == 'compact':
        s.FINAL_BYTE_BUDGET = 1
        out = s._v2_compact_rerender_if_needed(html, parsed, 4)
    else:
        s.HARD_FIT_CEILING = 1
        out = s._v2_hard_fit_rerender_if_needed(html, parsed, 4)

    assert out == html, 'fail-open must keep the original html'
    assert s._v2_rendered_op_rows == outer_rows
    assert s._v2_rendered_op_items == outer_items
    assert ITEM_SENTINEL not in s._v2_rendered_op_items


# ---------------------------------------------------------------------------
# 2b. the ITEM ledger — the parallel survivor list, same branch, same flag
# ---------------------------------------------------------------------------

def test_todays_compact_mode_changes_row_bytes_not_row_selection(
        monkeypatch, tmp_path):
    """The measured fact the item-ledger tests below are built on, pinned so
    it cannot quietly stop being true.

    Every `_v2_compact_mode` / `_v2_hard_fit_mode` gate in digest_sender
    (why-subtitle, sub-line and bullet caps, the inline affordance cluster,
    the calendar / dismiss / deadline links) changes what a row LOOKS LIKE,
    never WHICH rows are emitted. So the discarded inner render's ITEM ledger
    holds the same contents as the outer's, while its ROW ledger does not.

    If this assertion ever fails, the item ledger has started shipping a
    wrong value on the keep-the-original branch and the flag's docstring
    needs rewriting — that is the point of testing it.
    """
    monkeypatch.setenv(FLAG, '0')
    parsed = _parsed()
    s, _, _ = _sender(tmp_path)
    state = _render_forcing_keep_original(s, parsed, tier='compact')

    s_ref, _, _ = _sender(tmp_path)
    s_ref._generate_html_v2(parsed, 4)

    def _keys(items):
        return [(k, (it or {}).get('event_id') or (it or {}).get('item_id')
                 or (it or {}).get('id')) for k, it in (items or [])]

    assert _keys(state['inner_items']) == _keys(s_ref._v2_rendered_op_items)
    # ... while the ROW ledger genuinely differs, which is the shipped bug.
    assert state['inner_rows'] != s_ref._v2_rendered_op_rows


@pytest.mark.parametrize('tier', ['compact', 'hard_fit'])
def test_flag_off_leaves_the_inner_renders_item_ledger_in_place(
        monkeypatch, tmp_path, tier):
    """DOCUMENTS THE DEFECT for the item ledger. OFF, whatever the discarded
    inner render left in `_v2_rendered_op_items` is what survives — proven
    with a sentinel, because today the two renders' contents coincide.

    Who reads it after the render: `_v2_subject_lead` ->
    `_v2_rendered_event_ids` (HIDE_AUTHORITY_ENABLED), the screen that skips
    a subject-lead candidate which never rendered. `_generate_subject` runs
    after `_generate_html` in `generate_and_send`, so that read is genuinely
    post-re-render. (`_v2_subject_voice_candidates` and
    `_v2_rendered_today_actions` also read this list, but both run INSIDE the
    render, before any re-render can happen.)
    """
    monkeypatch.setenv(FLAG, '0')
    s, _, _ = _sender(tmp_path)
    _render_forcing_keep_original(s, _parsed(), tier=tier,
                                  mark_inner_items=True)
    assert ITEM_SENTINEL in s._v2_rendered_op_items, (
        'OFF, the discarded render owns the survivor item list')


@pytest.mark.parametrize('tier', ['compact', 'hard_fit'])
def test_flag_on_restores_the_outer_renders_item_ledger(
        monkeypatch, tmp_path, tier):
    """ON, the keep-the-original branch puts the OUTER item ledger back, so
    the subject-lead survivor screen describes the render that shipped."""
    monkeypatch.setenv(FLAG, '1')
    parsed = _parsed()

    s_ref, _, _ = _sender(tmp_path)
    s_ref._generate_html_v2(parsed, 4)
    outer_ids = s_ref._v2_rendered_event_ids()
    assert outer_ids, 'fixture must render event rows'

    s, _, _ = _sender(tmp_path)
    state = _render_forcing_keep_original(s, parsed, tier=tier,
                                          mark_inner_items=True)

    assert ITEM_SENTINEL in state['inner_items'], 'the sentinel really landed'
    assert ITEM_SENTINEL not in s._v2_rendered_op_items, (
        f'{tier}: the inner render still owns the survivor item list')
    assert s._v2_rendered_event_ids() == outer_ids


def test_both_ledgers_restore_together_never_one_of_the_two(monkeypatch,
                                                            tmp_path):
    """One flag, one survivor state. A half-restore (rows back, items not)
    would leave the count describing one render and the subject-lead screen
    describing another, which is a worse shape than either pure state."""
    monkeypatch.setenv(FLAG, '1')
    parsed = _parsed()

    # Same db AND user id for both renders: row strings carry per-user signed
    # affordance links, so a row-for-row comparison across two users would
    # differ for reasons that have nothing to do with this flag.
    s_ref, db, uid = _sender(tmp_path)
    s_ref._generate_html_v2(parsed, 4)
    outer_rows, outer_count = (list(s_ref._v2_rendered_op_rows),
                               s_ref._v2_rendered_op_row_count)

    s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    s._v2_local_now_cache = ANCHOR
    s._v2_enforce_final_byte_budget = lambda html, *a, **kw: html
    _render_forcing_keep_original(s, parsed, tier='compact',
                                  mark_inner_items=True)

    assert s._v2_rendered_op_rows == outer_rows
    assert s._v2_rendered_op_row_count == outer_count
    assert ITEM_SENTINEL not in s._v2_rendered_op_items


# ---------------------------------------------------------------------------
# 3. THE ONE THAT MATTERS — the customer-visible decision
# ---------------------------------------------------------------------------

def _quiet_start_probe(monkeypatch):
    """Capture which of the two emails a send actually produced."""
    seen = {'quiet': 0, 'digest': 0}
    monkeypatch.setattr(email_service, 'send_quiet_start_email',
                        lambda **kw: seen.__setitem__('quiet',
                                                      seen['quiet'] + 1))
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kw: (seen.__setitem__('digest',
                                                       seen['digest'] + 1)
                                      or {'id': 'msg-1'}))
    return seen


def _first_digest_send(monkeypatch, tmp_path):
    holder = f'holder{_SEQ[0] + 1}@example.com'
    s, db, uid = _sender(tmp_path, email=holder)
    assert s._is_first_ever_digest() is True, 'fixture must be a first digest'
    seen = _quiet_start_probe(monkeypatch)
    state = _render_forcing_keep_original(
        s, _parsed(with_schedule_changes=False), tier='compact',
        send=[holder])
    return s, seen, state


def test_quiet_start_HIJACKS_a_real_first_digest_with_the_flag_off(
        monkeypatch, tmp_path):
    """The customer-visible harm, reproduced end-to-end through the canonical
    send path. A first-ever digest carrying six real operational rows is
    SWALLOWED because the collapsed count told `_maybe_send_quiet_start`
    the body was empty. Since 2026-09-06 the takeover mails nothing, so
    the OFF path now loses her a real first letter outright -- which is
    why this flag is ON in prod and must stay there."""
    monkeypatch.setenv(FLAG, '0')
    monkeypatch.setenv('QUIET_START_EMAIL', '1')       # its prod state
    monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '0')
    s, seen, state = _first_digest_send(monkeypatch, tmp_path)

    assert state['sent'] is True
    assert s._v2_rendered_op_row_count == 0
    assert s._quiet_start_took_over is True, (
        'this is the defect: the takeover swallowed a digest that had rows '
        'in it')
    assert seen['quiet'] == 0 and seen['digest'] == 0, 'nothing mailed'



def test_quiet_start_does_NOT_hijack_that_same_digest_with_the_flag_on(
        monkeypatch, tmp_path):
    """Same fixture, same forced keep-the-original branch, flag ON. The real
    digest ships and the quiet-start email is never sent."""
    monkeypatch.setenv(FLAG, '1')
    monkeypatch.setenv('QUIET_START_EMAIL', '1')
    monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '0')
    s, seen, state = _first_digest_send(monkeypatch, tmp_path)

    assert state['sent'] is True
    assert s._v2_rendered_op_row_count >= 4
    assert seen['quiet'] == 0, (
        'the digest carried rows, so the quiet-start email must not fire')
    assert seen['digest'] >= 1


# ---------------------------------------------------------------------------
# 4. OFF is unchanged — the only byte claim made here
# ---------------------------------------------------------------------------

def test_flag_makes_no_difference_when_no_rerender_fires(monkeypatch,
                                                         tmp_path):
    """The overwhelming majority of renders never enter tier 4 or tier 5.
    On that path OFF and ON must produce the same html and the same count,
    which is what makes the flag a safe one-flip.

    Same db and user id for both renders so the signed affordance links are
    identical and the comparison is a real byte comparison."""
    parsed = _parsed()
    s_off, db, uid = _sender(tmp_path)
    monkeypatch.setenv(FLAG, '0')
    html_off = s_off._generate_html_v2(parsed, 4)

    monkeypatch.setenv(FLAG, '1')
    s_on = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    s_on._v2_local_now_cache = ANCHOR
    s_on._v2_enforce_final_byte_budget = lambda html, *a, **kw: html
    html_on = s_on._generate_html_v2(parsed, 4)

    assert html_on == html_off
    assert (s_on._v2_rendered_op_row_count
            == s_off._v2_rendered_op_row_count > 0)


def test_flag_off_leaves_the_html_of_the_keep_original_branch_untouched(
        monkeypatch, tmp_path):
    """ON moves the COUNT, never the body. The html returned by the
    keep-the-original branch is the outer render's in both states."""
    parsed = _parsed()

    monkeypatch.setenv(FLAG, '0')
    s_off, db, uid = _sender(tmp_path)
    off = _render_forcing_keep_original(s_off, parsed, tier='compact')

    monkeypatch.setenv(FLAG, '1')
    s_on = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    s_on._v2_local_now_cache = ANCHOR
    s_on._v2_enforce_final_byte_budget = lambda html, *a, **kw: html
    on = _render_forcing_keep_original(s_on, parsed, tier='compact')

    assert on['html'] == off['html']
    assert s_on._v2_rendered_op_row_count > s_off._v2_rendered_op_row_count


# ---------------------------------------------------------------------------
# 5. the flag is registered, so /admin/flags can report it
# ---------------------------------------------------------------------------

def test_flag_is_registered_in_known_flags():
    import web_server
    names = {n for n, _kind, _chain in web_server._KNOWN_FLAGS}
    assert FLAG in names
    chain = {n: c for n, _k, c in web_server._KNOWN_FLAGS}[FLAG]
    assert chain is None, (
        'must not be chained to RENDER_MANIFEST_ENABLED — that is a '
        'measurement gate scoped to three consented accounts, this is a '
        'fleet-wide render path and has to roll back on its own')
    kind = {n: k for n, k, _c in web_server._KNOWN_FLAGS}[FLAG]
    assert kind == 'killsw', (
        'registered as a kill switch since 2026-08-31 — /admin/flags would '
        'otherwise report OFF for a repair that is now the default')


def test_default_is_on(monkeypatch):
    """Flipped 2026-08-31. The docstring always said the OFF path ships a
    wrong value; leaving it opt-in is how three letters shipped disagreeing
    counts on 2026-08-30, and it is what sends the truth snapshot to None on
    a keep-the-original branch."""
    import digest_sender as ds
    monkeypatch.delenv(FLAG, raising=False)
    assert ds._rerender_count_restore_enabled() is True
    for off in ('0', 'false', 'no', 'off'):
        monkeypatch.setenv(FLAG, off)
        assert ds._rerender_count_restore_enabled() is False
