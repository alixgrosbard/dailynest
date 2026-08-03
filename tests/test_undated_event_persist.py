"""UNDATED_EVENT_PERSIST — "shown once, then gone."

THE DEFECT. When a guard cannot trust an event's date it strips the date and
marks the event `_date_stripped`. Four producers, one shared shape:

  (a) date_provenance.strip_guessed_dates                (DATE_PROVENANCE_ENABLED)
  (b) date_provenance.demote_implausible_session_dates   (SESSION_START_WEEKEND_ABSTAIN)
  (c) claude_parser._strip_fabricated_transport_dates    (ungated, fleet-wide)
  (d) claude_parser's wrong-session guard                (CAMP_SESSION_SAFE_DATE)

The digest RENDERS such an event, once, in the "Date to confirm" block
(digest_sender._v2_render_undated_block). Then main.py's persist loop SKIPPED
it, because the date is empty. No pending_events row was ever created, so the
event had no event_id, could not appear in the Hidden footer, could not be
un-hidden, and could never re-enter a later digest — the source email is
already in processed_emails and is never re-parsed. A parent who did not open
that one digest never saw the item again.

THE FIX IS A PORT, NOT A NEW MECHANISM. forward_in.py:575-586 already ships
exactly this, with a comment written for this bug. The forward/SMS path got
the storage half; the digest path never did.

The four acceptance cases from the spec are the four sections below:
  Day 0    — renders under "Date to confirm" AND a pending_events row exists
             with start_time=''.
  Day 3    — WITHOUT re-parsing the source email (processed_emails dedup means
             it never would be), get_week_ahead_events returns it and it still
             renders.
  Day 31   — not silently deleted; tombstoned into the recoverable Hidden
             footer instead.
  Flag OFF — byte-identical output, zero new rows.
Plus the discriminator case: a BARE dateless event with no `_date_stripped`
marker must still be skipped, or the fix would open a far larger population.
"""
import os
import re
import sys
import textwrap
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import main as main_module
from database import Database, undated_event_persist_enabled
from digest_sender import DigestSender

FLAG = 'UNDATED_EVENT_PERSIST'
REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'undated.db'))


@pytest.fixture
def user(db):
    uid = db.create_user('parent@example.com', 'Parent')
    return uid


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv(FLAG, '1')


def _add_stripped(db, user_id, title, *, date_stripped=True, child='Jack'):
    """Persist one guard-stripped row the way main.py's persist loop now does:
    start_time='' plus the date_stripped discriminator."""
    return db.add_pending_event(
        event_id=str(uuid.uuid4()), title=title, start_time='',
        child_name=child, user_id=user_id,
        source_email_id='gmail-abc', source_subject='Camp session info',
        source_sender='camp@example.org',
        date_stripped=date_stripped)


def _backdate(db, user_id, days):
    with db._connection() as conn:
        conn.execute(
            "UPDATE pending_events SET created_at = datetime('now', ?) "
            "WHERE user_id = ?", (f'-{days} days', user_id))
        conn.commit()


def _sender(db, user_id):
    return DigestSender(gmail_client=None, base_url='https://dailynest.io',
                        database=db, user_id=user_id)


def _row(db, event_id):
    with db._connection() as conn:
        conn.row_factory = __import__('sqlite3').Row
        cur = conn.execute(
            "SELECT * FROM pending_events WHERE event_id = ?", (event_id,))
        r = cur.fetchone()
        return dict(r) if r else None


# ============================================================
# The gate itself, executed from main.py's REAL source
# ============================================================
#
# The persist loop is inline in run_digest_for_user (a several-thousand-line
# function), so it cannot be called directly. Rather than re-typing the gate in
# the test and asserting against a copy of itself, these tests LIFT THE ACTUAL
# SOURCE LINES out of main.py and execute them. A refactor that quietly drops
# the `_date_stripped` discriminator, or reverts to the old
# `if not e_date or ...: continue`, fails here.

_GATE_RE = re.compile(
    r"^(\s*)e_date = \(event\.get\('date'\) or ''\)\.strip\(\)\n"
    r"(.*?)"
    r"^\s*start_time = '' if date_stripped else e_date\n",
    re.S | re.M)


def _lift_persist_gate():
    src = (REPO / 'main.py').read_text()
    m = _GATE_RE.search(src)
    assert m, ("main.py's event persist gate no longer has the "
               "forward_in.py:575-586 shape — the port was reverted or moved")
    return textwrap.dedent(m.group(0))


def _run_gate(event, today_str):
    """Execute the real gate over one event dict. Returns the persisted
    start_time, or the sentinel SKIPPED when the gate `continue`s."""
    body = _lift_persist_gate()
    # `continue` needs a loop; a one-iteration loop makes it a skip.
    prog = "for _ in (1,):\n" + textwrap.indent(body, '    ')
    ns = {
        'event': event,
        'today_str_persist': today_str,
        '_undated_event_persist_enabled': main_module._undated_event_persist_enabled,
    }
    exec(compile(prog, '<persist-gate>', 'exec'), ns)
    return ns.get('start_time', 'SKIPPED')


TODAY = '2026-08-03'


def test_gate_keeps_a_stripped_event_when_flag_on(flag_on):
    kept = _run_gate({'title': 'Camp session', 'date': '', '_date_stripped': True},
                     TODAY)
    assert kept == '', "a stripped event must persist with start_time=''"


def test_gate_skips_a_stripped_event_when_flag_off(flag_off):
    assert _run_gate(
        {'title': 'Camp session', 'date': '', '_date_stripped': True},
        TODAY) == 'SKIPPED'


def test_gate_skips_a_bare_dateless_event_even_when_flag_on(flag_on):
    """THE DISCRIMINATOR. An event that simply never had a date is NOT this
    class. Relaxing the gate for a bare empty date would open a far larger
    population than the one the guards create."""
    assert _run_gate({'title': 'Some notice', 'date': ''}, TODAY) == 'SKIPPED'
    assert _run_gate({'title': 'Some notice'}, TODAY) == 'SKIPPED'


def test_gate_still_skips_a_past_dated_event(flag_on):
    assert _run_gate({'title': 'Old thing', 'date': '2026-07-01'},
                     TODAY) == 'SKIPPED'


def test_gate_still_keeps_a_normal_future_event(flag_on):
    assert _run_gate({'title': 'Field day', 'date': '2026-09-10'},
                     TODAY) == '2026-09-10'


def test_forward_in_shape_is_the_source_this_was_ported_from():
    """The port's origin. If this comment/shape ever disappears, the claim that
    this fix is a PORT rather than an invention stops being checkable."""
    src = (REPO / 'forward_in.py').read_text()
    assert 'date_stripped = bool(event.get(\'_date_stripped\'))' in src
    assert "if not ed and not date_stripped:" in src
    assert "start_time = '' if date_stripped else ed" in src
    # ...and the forward path now also stamps the discriminator, so a
    # forwarded/texted item with an untrusted date gets the same 30-day carry.
    assert 'date_stripped=(date_stripped' in src


def test_hidden_events_loop_carries_the_same_gate():
    """main.py:2379-2381 has an identical gate. Leaving it un-ported would keep
    guard-stripped events out of the Hidden footer — the one surface that makes
    a wrong hide recoverable."""
    src = (REPO / 'main.py').read_text()
    assert "date_stripped = (bool(h_event.get('_date_stripped'))" in src
    assert src.count("if not e_date and not date_stripped:") == 2


# ============================================================
# Day 0 — the row exists
# ============================================================

def test_day0_row_is_created_with_empty_start_time(db, user, flag_on):
    eid = _add_stripped(db, user, 'Camp Southampton session')
    row = _row(db, eid)
    assert row is not None, 'no pending_events row — this is the whole defect'
    assert row['start_time'] == ''
    assert row['date_stripped'] == 1


def test_day0_renders_in_date_to_confirm(db, user, flag_on):
    sender = _sender(db, user)
    html = sender._v2_render_undated_block({
        'events': [{'title': 'Camp Southampton session', 'date': '',
                    '_date_stripped': True, 'child': 'Jack'}]})
    assert 'Date to confirm' in html
    assert 'Camp Southampton session' in html


# ============================================================
# Day 3 — it comes back WITHOUT re-parsing the source email
# ============================================================

def test_day3_week_ahead_returns_the_undated_row(db, user, flag_on):
    _add_stripped(db, user, 'Camp Southampton session')
    _backdate(db, user, 3)
    titles = [e['title'] for e in db.get_week_ahead_events(user)]
    assert 'Camp Southampton session' in titles


def test_day3_carryover_still_renders(db, user, flag_on):
    _add_stripped(db, user, 'Camp Southampton session')
    _backdate(db, user, 3)
    carry = [e for e in db.get_week_ahead_events(user)
             if not (e.get('start_time') or '').strip()]
    assert carry, 'nothing to carry over'
    sender = _sender(db, user)
    html = sender._v2_render_undated_block({'events': [],
                                            '_undated_carryover': carry})
    assert 'Date to confirm' in html
    assert 'Camp Southampton session' in html


def test_carryover_is_deduped_against_a_fresh_strip(db, user, flag_on):
    """If the same item is both freshly stripped this run and carried over, it
    renders once, not twice."""
    _add_stripped(db, user, 'Camp Southampton session')
    _backdate(db, user, 3)
    carry = [e for e in db.get_week_ahead_events(user)
             if not (e.get('start_time') or '').strip()]
    sender = _sender(db, user)
    html = sender._v2_render_undated_block({
        'events': [{'title': 'Camp Southampton session', 'date': '',
                    '_date_stripped': True}],
        '_undated_carryover': carry})
    assert html.count('Camp Southampton session') == 1


def test_carryover_row_has_a_dismiss_affordance(db, user, flag_on):
    """A carried-over row can resurface for up to 30 days. Without a way to
    act on it, that's a persistent nag with no off switch."""
    _add_stripped(db, user, 'Camp Southampton session')
    carry = db.get_week_ahead_events(user)
    sender = _sender(db, user)
    html = sender._v2_render_undated_block({'events': [], '_undated_carryover': carry})
    assert '/dismiss?' in html, 'carryover row renders with no dismiss affordance'


def test_carryover_survives_the_21_to_30_day_range(db, user, flag_on):
    """The carry window matches cleanup's 30-day tombstone cutoff exactly --
    no dead zone between day 21 (the old, too-short window) and day 30."""
    _add_stripped(db, user, 'Camp Southampton session')
    _backdate(db, user, 25)
    titles = [e['title'] for e in db.get_week_ahead_events(user)]
    assert 'Camp Southampton session' in titles


def test_carryover_stops_after_the_30_day_window(db, user, flag_on):
    _add_stripped(db, user, 'Camp Southampton session')
    _backdate(db, user, 31)
    assert db.get_week_ahead_events(user) == []


def test_a_demoted_dateless_row_is_never_resurfaced(db, user, flag_on):
    """demote_event_dateless() ALSO writes start_time='', and those rows are
    deliberately out of the week-ahead set. date_stripped=1 is the predicate
    that keeps the two populations apart — without it this fix would drag every
    critic-demoted row back into the digest."""
    eid = db.add_pending_event(
        event_id=str(uuid.uuid4()), title='Demoted thing',
        start_time='2026-09-01', user_id=user)
    db.demote_event_dateless(user, eid)
    assert _row(db, eid)['start_time'] == ''
    assert [e['title'] for e in db.get_week_ahead_events(user)] == []


def test_dismissed_and_hidden_undated_rows_do_not_resurface(db, user, flag_on):
    e1 = _add_stripped(db, user, 'Dismissed one')
    e2 = _add_stripped(db, user, 'Hidden one')
    db.dismiss_event(user, e1)
    db.mark_event_hidden(user, e2, 'grade_mismatch')
    _backdate(db, user, 2)
    assert db.get_week_ahead_events(user) == []


# ============================================================
# Day 31 — not silently deleted
# ============================================================

def test_day31_is_tombstoned_not_deleted(db, user, flag_on):
    eid = _add_stripped(db, user, 'Camp Southampton session')
    _backdate(db, user, 31)
    db.cleanup_old_records(days=30, user_id=user)
    row = _row(db, eid)
    assert row is not None, (
        'row hard-deleted at day 31 — the same silent-loss shape one layer '
        'down, and the 9-day dead zone this guard exists to close')
    assert row['hidden_at'] is not None
    assert row['hidden_reason'] == 'undated_unconfirmed'


def test_the_tombstone_reaches_the_recoverable_hidden_footer(db, user, flag_on):
    _add_stripped(db, user, 'Camp Southampton session')
    _backdate(db, user, 31)
    db.cleanup_old_records(days=30, user_id=user)
    hidden = db.get_hidden_items_for_user_since(user, '2000-01-01')
    assert [e['title'] for e in hidden['events']] == ['Camp Southampton session']


def test_a_tombstoned_row_is_eventually_purged(db, user):
    """The guard delays the delete behind a tombstone; it does not leak rows
    forever. Once the HIDE itself has aged out, normal retention applies."""
    eid = _add_stripped(db, user, 'Camp Southampton session')
    with db._connection() as conn:
        conn.execute(
            "UPDATE pending_events SET created_at = datetime('now','-90 days'), "
            "hidden_at = datetime('now','-60 days'), "
            "hidden_reason = 'undated_unconfirmed' WHERE event_id = ?", (eid,))
        conn.commit()
    db.cleanup_old_records(days=30, user_id=user)
    assert _row(db, eid) is None


def test_a_plain_dateless_row_is_still_purged_on_the_old_rule(db, user):
    """Only date_stripped rows get the tombstone. Everything else keeps the
    pre-existing dateless cleanup behavior exactly."""
    eid = _add_stripped(db, user, 'Orphan', date_stripped=False)
    _backdate(db, user, 31)
    db.cleanup_old_records(days=30, user_id=user)
    assert _row(db, eid) is None


def test_fleet_cleanup_branch_matches_the_per_user_branch(db, user, flag_on):
    eid = _add_stripped(db, user, 'Camp Southampton session')
    _backdate(db, user, 31)
    db.cleanup_old_records(days=30)          # no user_id -> fleet branch
    row = _row(db, eid)
    assert row is not None
    assert row['hidden_reason'] == 'undated_unconfirmed'


# ============================================================
# Flag OFF — byte-identical, zero new rows
# ============================================================

def test_flag_off_week_ahead_ignores_undated_rows(db, user, flag_off):
    """Even if rows exist from a period when the flag was ON, turning it off
    reverts the read side completely."""
    _add_stripped(db, user, 'Camp Southampton session')
    _backdate(db, user, 3)
    assert db.get_week_ahead_events(user) == []


def test_flag_off_render_is_byte_identical(db, user, flag_off):
    sender = _sender(db, user)
    parsed = {'events': [{'title': 'Fresh strip', 'date': '',
                          '_date_stripped': True}],
              '_undated_carryover': []}
    off_html = sender._v2_render_undated_block(parsed)
    baseline = sender._v2_render_undated_block({'events': parsed['events']})
    assert off_html == baseline


def test_flag_off_rolled_back_rows_are_still_not_destroyed(db, user, flag_off):
    """The cleanup guard is deliberately NOT flag-gated: rolling the flag back
    must not turn every row it created into a silent deletion."""
    eid = _add_stripped(db, user, 'Camp Southampton session')
    _backdate(db, user, 31)
    db.cleanup_old_records(days=30, user_id=user)
    assert _row(db, eid) is not None


def test_flag_default_is_off(flag_off):
    assert undated_event_persist_enabled() is False
    assert main_module._undated_event_persist_enabled() is False


@pytest.mark.parametrize('val', ['1', 'true', 'YES', 'on'])
def test_flag_truthy_values(monkeypatch, val):
    monkeypatch.setenv(FLAG, val)
    assert undated_event_persist_enabled() is True


@pytest.mark.parametrize('val', ['', '0', 'false', 'off', 'garbage'])
def test_flag_falsy_values(monkeypatch, val):
    monkeypatch.setenv(FLAG, val)
    assert undated_event_persist_enabled() is False


def test_flag_is_registered_in_admin_flags():
    """Six unregistered hide-governing flags were found in one night. Do not add
    a seventh — /admin/flags must be able to report this one's live state."""
    src = (REPO / 'web_server.py').read_text()
    assert "('UNDATED_EVENT_PERSIST', 'bool', None)," in src


# ============================================================
# Half C — the counter
# ============================================================

def test_counter_writes_one_quality_event_per_stripped_item(db, user):
    parsed = {
        'events': [
            {'title': 'Camp session', '_date_stripped': True,
             '_date_stripped_by': 'date_provenance.strip_guessed_dates'},
            {'title': 'Field day', 'date': '2026-09-10'},
        ],
        '_hidden_events': [
            {'title': 'Bus pickup', '_date_stripped': True,
             '_date_stripped_by': 'claude_parser._strip_fabricated_transport_dates'},
        ],
    }
    main_module._log_date_stripped_events(db, user, 'parent@example.com', parsed)
    with db._connection() as conn:
        rows = conn.execute(
            "SELECT kind, detail FROM digest_quality_events "
            "WHERE user_id = ? ORDER BY detail", (user,)).fetchall()
    assert [r[0] for r in rows] == ['date_stripped', 'date_stripped']
    details = ' '.join(r[1] for r in rows)
    assert 'strip_guessed_dates' in details
    assert '_strip_fabricated_transport_dates' in details
    assert 'events' in details and '_hidden_events' in details


def test_counter_runs_regardless_of_the_flag(db, user, flag_off):
    """The counter must be readable BEFORE the flag is flipped — sizing the
    class is the reason it exists. There was no counter for this at all, which
    is why the class ran fleet-wide unmeasured."""
    main_module._log_date_stripped_events(
        db, user, 'parent@example.com',
        {'events': [{'title': 'X', '_date_stripped': True}]})
    with db._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM digest_quality_events "
            "WHERE kind = 'date_stripped'").fetchone()[0]
    assert n == 1


def test_counter_never_raises_into_the_pipeline(db, user):
    class Boom:
        def log_quality_event(self, **kw):
            raise RuntimeError('db down')
    main_module._log_date_stripped_events(
        Boom(), user, 'parent@example.com',
        {'events': [{'title': 'X', '_date_stripped': True}]})


def test_counter_is_silent_when_nothing_was_stripped(db, user):
    main_module._log_date_stripped_events(
        db, user, 'parent@example.com',
        {'events': [{'title': 'Field day', 'date': '2026-09-10'}]})
    with db._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM digest_quality_events").fetchone()[0]
    assert n == 0


# ============================================================
# Producer breadcrumbs — all four converge on one shape
# ============================================================

def test_date_provenance_strip_stamps_its_producer():
    import date_provenance as dp
    parsed = {'events': [{
        'title': 'Field day', 'date': '2026-09-10',
        'source_email_id': 'g1'}]}
    emails = [{'id': 'g1', 'subject': 'Newsletter',
               'body': 'No date anywhere in here.',
               'date': 'Mon, 3 Aug 2026 10:00:00 -0400'}]
    assert dp.strip_guessed_dates(parsed, emails) == 1
    ev = parsed['events'][0]
    assert ev['_date_stripped'] is True
    assert ev['_date_stripped_by'] == 'date_provenance.strip_guessed_dates'
    assert ev['date'] == ''


def test_claude_parser_helper_stamps_its_producer():
    from claude_parser import _mark_event_date_to_confirm
    e = {'title': 'Bus pickup', 'date': '2026-08-10', 'end_date': '2026-08-11'}
    _mark_event_date_to_confirm(e, by='claude_parser.camp_session_safe_date')
    assert e['date'] == ''
    assert e['all_day'] is True
    assert e['_date_stripped'] is True
    assert e['_date_stripped_by'] == 'claude_parser.camp_session_safe_date'
    assert 'end_date' not in e


def test_claude_parser_helper_keeps_its_default_arity():
    """Existing callers pass one argument; the producer name is optional."""
    from claude_parser import _mark_event_date_to_confirm
    e = {'title': 'X', 'date': '2026-08-10'}
    _mark_event_date_to_confirm(e)
    assert e['_date_stripped'] is True


# ============================================================
# The docstrings that authorised the flag being on
# ============================================================

def test_date_provenance_docstrings_no_longer_claim_full_recoverability():
    """date_provenance.py:116-118 said a stripped event "no longer vanishes".
    That was materially false — it was a ONE-DIGEST guarantee, and it is what
    justified DATE_PROVENANCE_ENABLED being turned on fleet-wide."""
    src = (REPO / 'date_provenance.py').read_text()
    assert 'a date-stripped\n    event no longer vanishes' not in src
    assert 'UNDATED_EVENT_PERSIST' in src
    assert 'forward_in.py:575-586' in src
    assert 'main.py:2318-2320' in src
