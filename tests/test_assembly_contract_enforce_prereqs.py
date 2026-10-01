"""FOUR-SET ASSEMBLY CONTRACT — enforce-graduation prerequisites.

The three things that had to land before ASSEMBLY_CONTRACT could graduate from
observe to enforce (2026-07-06 review):

  1. COUNT RECOMPUTE AFTER SUBTRACTION — dropping a row in enforce must not
     leave the subject carrying a stale "+ N more", leading with a dropped row,
     or a preheader naming a dropped row.
  2. ALERT THROTTLE — at most one contract-violation alert email per calendar
     day fleet-wide; later same-day violations are counted, not emailed, and
     batched into the next alert.
  3. HERO SURFACE WIRING — the inline-composed hero headline is captured, gated
     by the (d) grounding check, and swapped to a deterministic (never blank)
     fallback in enforce.

Companion to tests/test_assembly_contract_runtime.py (the base runtime check).
"""
import contextlib
import copy
import os
import uuid
from datetime import datetime

import pytz
import pytest
from tests.neutral_db import session as neutral_session

from digest_sender import DigestSender, _esc
from database import Database


@contextlib.contextmanager
def _env(value):
    prev = os.environ.get('ASSEMBLY_CONTRACT')
    if value is None:
        os.environ.pop('ASSEMBLY_CONTRACT', None)
    else:
        os.environ['ASSEMBLY_CONTRACT'] = value
    try:
        yield
    finally:
        if prev is None:
            os.environ.pop('ASSEMBLY_CONTRACT', None)
        else:
            os.environ['ASSEMBLY_CONTRACT'] = prev


def _sender(email='alixgrosbard@gmail.com', db=None, op_items=None,
            op_rows=None, ledger=None, lead_key=None, hero_html=None):
    s = DigestSender.__new__(DigestSender)
    s.db = db
    s.user_id = 'u1' if db else None
    s._cached_user_email = email
    s._recipient_first_name_override = 'Alix'
    s._v2_local_now_cache = pytz.timezone('America/New_York').localize(
        datetime(2026, 7, 6, 7, 0))
    s._v2_rendered_op_items = op_items or []
    s._v2_rendered_op_rows = op_rows or []
    s._v2_subject_lead_key = lead_key
    s._contract_hero_html = hero_html or ''
    if ledger is not None:
        s._assembly_ledger = ledger
    return s


# ============================================================ TASK 1: count
# recompute after subtraction

ROW_A = '<div>ROW_A</div>'
ROW_B = '<div>ROW_B</div>'
ROW_C = '<div>ROW_C</div>'


def _ledger_drop_b():
    return {'arrived': set(), 'authority_removed': {'kB'},
            'final_keyed': [('kA', ROW_A), ('kB', ROW_B), ('kC', ROW_C)],
            'surfaces': {}}


def test_subject_count_recomputed_after_subtraction():
    # 3 rendered rows -> subject "+ 2 more". Drop ROW_B (kB) -> 2 survive ->
    # the lead + 1 more, so the count must recompute to "+ 1 more".
    led = _ledger_drop_b()
    s = _sender(op_rows=[ROW_A, ROW_B, ROW_C], ledger=led, lead_key='kA')
    html_in = ROW_A + ROW_B + ROW_C
    with _env('enforce'):
        html, subj = s._assembly_contract_check(
            html_in, 'Today: Picture day + 2 more', '', {})
    assert ROW_B not in html               # dropped
    assert ROW_A in html and ROW_C in html
    assert subj == 'Today: Picture day + 1 more'   # recomputed, not stale +2


def test_subject_count_dropped_to_zero_removes_more():
    # Only 2 rendered rows -> "+ 1 more". Drop one -> 1 survives -> no "+ more".
    led = {'arrived': set(), 'authority_removed': {'kB'},
           'final_keyed': [('kA', ROW_A), ('kB', ROW_B)], 'surfaces': {}}
    s = _sender(op_rows=[ROW_A, ROW_B], ledger=led, lead_key='kA')
    with _env('enforce'):
        html, subj = s._assembly_contract_check(
            ROW_A + ROW_B, 'Today: Picture day + 1 more', '', {})
    assert subj == 'Today: Picture day'    # count removed entirely, not "+0"


def test_subject_lead_swap_when_lead_dropped():
    # The subject LEADS with kA and kA is the row that gets subtracted -> the
    # subject names a row the reader can't find -> swap to the fallback.
    led = {'arrived': set(), 'authority_removed': {'kA'},
           'final_keyed': [('kA', ROW_A), ('kB', ROW_B)], 'surfaces': {}}
    s = _sender(op_rows=[ROW_A, ROW_B], ledger=led, lead_key='kA')
    with _env('enforce'):
        html, subj = s._assembly_contract_check(
            ROW_A + ROW_B, 'Today: Picture day + 1 more', '', {})
    assert ROW_A not in html
    assert subj.startswith('DailyNest')    # deterministic fallback, count-free
    assert 'more' not in subj


def test_preheader_dropped_when_it_names_a_subtracted_row():
    # The "Also:" preheader names the dropped row's tokens -> drop it so the
    # inbox preview never previews a row that no longer renders.
    item = {'event_id': 'kB', 'title': 'Mermaid Party'}
    led = {'arrived': set(), 'authority_removed': {'kB'},
           'final_keyed': [('kA', ROW_A), ('kB', ROW_B)],
           'surfaces': {'preheader': 'also mermaid party at 3pm'}}
    s = _sender(op_items=[('event', item)], op_rows=[ROW_A, ROW_B],
                ledger=led, lead_key='kA')
    pre = 'also mermaid party at 3pm'
    html_in = ROW_A + ROW_B + f'<div>{_esc(pre)}</div>'
    with _env('enforce'):
        html, subj = s._assembly_contract_check(html_in, 'Your day', '', {})
    assert ROW_B not in html
    assert 'mermaid party' not in html     # preheader that named it is gone


def test_preheader_kept_when_it_names_no_dropped_row():
    # Preheader talks about a SURVIVING row -> left intact.
    item = {'event_id': 'kB', 'title': 'Mermaid Party'}
    led = {'arrived': set(), 'authority_removed': {'kB'},
           'final_keyed': [('kA', ROW_A), ('kB', ROW_B)],
           'surfaces': {'preheader': 'also picture day at noon'}}
    s = _sender(op_items=[('event', item)], op_rows=[ROW_A, ROW_B],
                ledger=led, lead_key='kA')
    pre = 'also picture day at noon'
    html_in = ROW_A + ROW_B + f'<div>{_esc(pre)}</div>'
    with _env('enforce'):
        html, subj = s._assembly_contract_check(html_in, 'Your day', '', {})
    assert 'picture day at noon' in html   # unrelated preheader untouched


def test_observe_never_recomputes_count():
    # Observe logs the (f) violation but must not touch the subject count.
    led = _ledger_drop_b()
    s = _sender(op_rows=[ROW_A, ROW_B, ROW_C], ledger=led, lead_key='kA')
    with _env('observe'):
        html, subj = s._assembly_contract_check(
            ROW_A + ROW_B + ROW_C, 'Today: Picture day + 2 more', '', {})
    assert html == ROW_A + ROW_B + ROW_C
    assert subj == 'Today: Picture day + 2 more'


# ============================================================ TASK 2: alert
# throttle (fleet-wide, one email per calendar day)

@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'ac.db'))


@pytest.fixture
def capture_alerts(monkeypatch):
    sent = []
    import notifications
    monkeypatch.setattr(notifications, 'send_alert_email',
                        lambda subject, body, recipient=None: sent.append(
                            (subject, body)))
    return sent


def _violation():
    return [('f', '1 authority-removed row rendered: ["kA"]')]


def test_first_alert_sends_second_same_day_throttled(db, capture_alerts):
    s = _sender(db=db)
    s._contract_alert('a@x.com', 'enforce', _violation())
    s._contract_alert('b@x.com', 'enforce', _violation())
    # Exactly ONE email despite two violations the same calendar day.
    assert len(capture_alerts) == 1
    # The throttled occurrence is recorded (nothing lost, only email volume).
    assert db.count_contract_alerts_suppressed_since_last() == 1
    assert db.contract_alert_sent_today() is True


def test_suppressed_count_batches_into_next_alert(db, capture_alerts):
    s = _sender(db=db)
    s._contract_alert('a@x.com', 'enforce', _violation())      # sends
    s._contract_alert('b@x.com', 'enforce', _violation())      # suppressed
    s._contract_alert('c@x.com', 'enforce', _violation())      # suppressed
    assert len(capture_alerts) == 1
    # Simulate the calendar rolling over: backdate today's SENT marker so the
    # daily throttle opens again but the two suppressed markers still postdate
    # it (so they batch into the next alert).
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE held_digests SET created_at = datetime('now','-1 day') "
            "WHERE status = 'contract_alert'")
    assert db.contract_alert_sent_today() is False
    s._contract_alert('d@x.com', 'enforce', _violation())      # next day: sends
    assert len(capture_alerts) == 2
    body = capture_alerts[1][1]
    assert '+2 earlier' in body        # the two suppressed ones are reported


def test_alert_fail_open_without_db(capture_alerts):
    # No db -> no throttle bookkeeping, but the alert still fires (fail-open).
    s = _sender(db=None)
    s._contract_alert('a@x.com', 'observe', _violation())
    assert len(capture_alerts) == 1


# ============================================================ TASK 3: hero
# surface wiring — capture, veto, swap

def test_hero_captured_during_render(tmp_path):
    db = Database(db_path=str(tmp_path / 'hero.db'))
    uid = db.create_user('parent@example.com', 'g-hero', 'Test Parent')
    s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                     database=db, user_id=uid)
    today = s._v2_now_local().strftime('%Y-%m-%d')
    parsed = {
        'events': [{'title': 'Picture Day', 'date': today, 'child': 'Jack'}],
        'action_items': [], 'schedule_changes': [], 'coming_up': [],
        'summary': 'One thing today.',
    }
    html = s._generate_html_v2(copy.deepcopy(parsed), email_count=1)
    # The inline-composed hero headline is stashed both as raw text (for the
    # (d) grounding check) and as its exact html (for a clean enforce swap).
    assert '<h1 class="dn-headline"' in (s._contract_hero_html or '')
    assert (s._assembly_ledger['surfaces'].get('hero') or '').strip()


def test_hero_ungrounded_swapped_to_fallback_in_enforce():
    # Hero names a proper noun grounded in NO rendered item -> (d) violation ->
    # swap to the deterministic greeting hero (never blank, never ungrounded).
    hero_html = ('<h1 class="dn-headline" style="color:#E8726A;">'
                 'Mermaid Entertainment today.</h1>')
    led = {'arrived': set(), 'authority_removed': set(),
           'final_keyed': [], 'surfaces': {'hero': 'Mermaid Entertainment today'}}
    s = _sender(op_items=[('event', {'title': 'Field Day at School'})],
                ledger=led, hero_html=hero_html)
    html_in = hero_html + '<div>Field Day at School</div>'
    with _env('enforce'):
        html, subj = s._assembly_contract_check(html_in, 'Your day', '', {})
    assert 'Mermaid Entertainment' not in html      # ungrounded hero removed
    assert '<h1 class="dn-headline"' in html        # a hero still renders
    assert 'Good ' in html                           # deterministic greeting


def test_hero_grounded_no_violation_and_unchanged():
    hero_html = ('<h1 class="dn-headline">Field Day today.</h1>')
    led = {'arrived': set(), 'authority_removed': set(),
           'final_keyed': [], 'surfaces': {'hero': 'Field Day today'}}
    s = _sender(op_items=[('event', {'title': 'Field Day at School'})],
                ledger=led, hero_html=hero_html)
    html_in = hero_html + '<div>Field Day at School</div>'
    with _env('enforce'):
        html, subj = s._assembly_contract_check(html_in, 'Your day', '', {})
    assert html == html_in                           # grounded -> untouched


def test_hero_observe_flags_but_unchanged():
    hero_html = ('<h1 class="dn-headline">Mermaid Entertainment today.</h1>')
    led = {'arrived': set(), 'authority_removed': set(),
           'final_keyed': [], 'surfaces': {'hero': 'Mermaid Entertainment today'}}
    s = _sender(op_items=[('event', {'title': 'Field Day'})],
                ledger=led, hero_html=hero_html)
    html_in = hero_html + '<div>Field Day</div>'
    with _env('observe'):
        html, subj = s._assembly_contract_check(html_in, 'Your day', '', {})
    assert html == html_in                           # observe never mutates


def test_hero_fallback_is_grounded_and_nonblank():
    s = _sender()
    fb = s._contract_fallback_hero_html()
    assert fb and '<h1 class="dn-headline"' in fb
    assert 'Good ' in fb                             # greeting, never blank


# ============================================================ off = no-op even
# with the new surfaces present

def test_off_byte_identical_with_hero_and_lead_surfaces():
    hero_html = ('<h1 class="dn-headline">Mermaid Entertainment today.</h1>')
    led = {'arrived': set(), 'authority_removed': {'kA'},
           'final_keyed': [('kA', ROW_A)],
           'surfaces': {'hero': 'Mermaid Entertainment today',
                        'preheader': 'also mermaid party'}}
    s = _sender(email='nobody@else.com', op_items=[('event', {'title': 'Field'})],
                op_rows=[ROW_A], ledger=led, lead_key='kA', hero_html=hero_html)
    html_in = hero_html + ROW_A
    with _env(None):
        html, subj = s._assembly_contract_check(
            html_in, 'Today: Picture day + 1 more', '', {})
    assert html == html_in
    assert subj == 'Today: Picture day + 1 more'
