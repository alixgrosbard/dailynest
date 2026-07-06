"""FOUR-SET ASSEMBLY CONTRACT — runtime check (ASSEMBLY_CONTRACT).

Exercises the runtime _assembly_contract_check: off = byte-identical, observe
logs but never mutates, enforce safely SUBTRACTS a violating row / swaps a
violating surface, and everything fail-opens. (The characterization suite lives
in the other builder's tests/test_assembly_contract.py — this file is the
runtime-check counterpart, tests/test_assembly_contract_runtime.py.)
"""
import os
import contextlib
import uuid
from datetime import datetime

import pytz
import pytest

from digest_sender import DigestSender, _assembly_item_key, _assembly_contract_mode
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
            ledger=None):
    s = DigestSender.__new__(DigestSender)
    s.db = db
    s.user_id = 'u1' if db else None
    s._cached_user_email = email
    s._v2_local_now_cache = datetime.now(pytz.timezone('America/New_York'))
    s._v2_rendered_op_items = op_items or []
    if ledger is not None:
        s._assembly_ledger = ledger
    return s


# --------------------------------------------------------------- key synthesis

def test_key_prefers_durable_id():
    assert _assembly_item_key('action', {'_action_id': 'a1', 'task': 'x'}) == 'a1'
    assert _assembly_item_key('event', {'event_id': 'e9'}) == 'e9'


def test_key_stable_across_rebuilt_dict():
    # Mirrors the today-net re-injection rebuilding an action dict from stored
    # columns: same identity fields -> same synthesized key (no durable id).
    orig = {'task': 'Pack lunch for the trip', 'deadline': '2026-07-20T09:00',
            'source_email_id': 'src-77'}
    rebuilt = {'task': 'Pack lunch for the trip', 'deadline': '2026-07-20',
               'source_email_id': 'src-77', 'urgency': 'low', 'child': 'Family'}
    k1 = _assembly_item_key('action', orig)
    k2 = _assembly_item_key('action', rebuilt)
    assert k1 and k1 == k2
    # A different source email -> different key.
    other = dict(rebuilt, source_email_id='src-99')
    assert _assembly_item_key('action', other) != k1


def test_key_fail_open_on_garbage():
    assert _assembly_item_key('event', {}) != ''      # hashes empty fields, stable
    assert _assembly_item_key('event', None) == ''    # None item -> '' (never raises)


# ------------------------------------------------------------------- mode gate

def test_mode_off_by_default_for_everyone():
    # Env unset -> OFF for everyone incl. founder (byte-identical default).
    with _env(None):
        assert _assembly_contract_mode('someone@else.com') == 'off'
        assert _assembly_contract_mode('alixgrosbard@gmail.com') == 'off'


def test_mode_observe_is_founder_first():
    with _env('observe'):
        assert _assembly_contract_mode('alixgrosbard@gmail.com') == 'observe'
        assert _assembly_contract_mode('someone@else.com') == 'off'


def test_mode_enforce_is_fleet():
    with _env('enforce'):
        assert _assembly_contract_mode('someone@else.com') == 'enforce'
    with _env('off'):
        assert _assembly_contract_mode('alixgrosbard@gmail.com') == 'off'


# ----------------------------------------------------------------- off no-op

def test_off_is_byte_identical():
    led = {'arrived': set(), 'authority_removed': {'kA'},
           'final_keyed': [('kA', '<div>ROW_A</div>')], 'surfaces': {}}
    s = _sender(email='nobody@else.com', ledger=led)   # non-allowlisted -> off
    html_in = '<div>ROW_A</div><div>ROW_B</div>'
    with _env(None):
        html, subj = s._assembly_contract_check(html_in, 'Your day', '', {})
    assert html == html_in and subj == 'Your day'


# ---------------------------------------------------- (f) authority_removed

def _ledger_f():
    return {'arrived': set(), 'authority_removed': {'kA'},
            'final_keyed': [('kA', '<div>ROW_A</div>'),
                            ('kB', '<div>ROW_B</div>')],
            'surfaces': {}}


def test_observe_f_violation_logs_but_unchanged():
    s = _sender(ledger=_ledger_f())
    html_in = '<div>ROW_A</div><div>ROW_B</div>'
    with _env('observe'):
        html, subj = s._assembly_contract_check(html_in, 'Your day', '', {})
    assert html == html_in            # observe never mutates output
    assert subj == 'Your day'


def test_enforce_f_subtracts_the_row():
    s = _sender(ledger=_ledger_f())
    html_in = '<div>ROW_A</div><div>ROW_B</div>'
    with _env('enforce'):
        html, subj = s._assembly_contract_check(html_in, 'Your day', '', {})
    assert '<div>ROW_A</div>' not in html     # authority-removed row subtracted
    assert '<div>ROW_B</div>' in html         # the clean row still renders


# ---------------------------------------------------- (b) hidden row leaked

@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'ac.db'))


def test_enforce_b_subtracts_hidden_row(db):
    uid = db.create_user('u@x.com', 'g1')
    eid = str(uuid.uuid4())
    db.add_pending_event(event_id=eid, title='Hidden Promo', start_time='2026-07-20',
                         child_name='Family', user_id=uid)
    db.mark_event_hidden(uid, eid, 'judge_relevance')
    led = {'arrived': set(), 'authority_removed': set(),
           'final_keyed': [(eid, f'<div data-id="{eid}">Hidden Promo</div>'),
                           ('clean', '<div>Field Day</div>')],
           'surfaces': {}}
    s = _sender(db=db, ledger=led)
    s.user_id = uid
    html_in = f'<div data-id="{eid}">Hidden Promo</div><div>Field Day</div>'
    with _env('enforce'):
        html, subj = s._assembly_contract_check(html_in, 'Your day', '', {})
    assert 'Hidden Promo' not in html
    assert 'Field Day' in html


# --------------------------------------------------------- (d) surface swap

def test_enforce_d_swaps_ungrounded_subject():
    # op_items corpus does NOT contain "Mermaid Entertainment"; the subject does.
    op_items = [('event', {'title': 'Field Day at School'})]
    led = {'arrived': set(), 'authority_removed': set(),
           'final_keyed': [], 'surfaces': {}}
    s = _sender(op_items=op_items, ledger=led)
    with _env('enforce'):
        html, subj = s._assembly_contract_check(
            '<div>Field Day at School</div>', 'Book Mermaid Entertainment', '', {})
    assert 'Mermaid Entertainment' not in subj    # swapped to fallback
    assert subj.startswith('DailyNest')


def test_observe_d_grounded_subject_no_violation():
    op_items = [('event', {'title': 'Mermaid Entertainment show'})]
    led = {'arrived': set(), 'authority_removed': set(),
           'final_keyed': [], 'surfaces': {}}
    s = _sender(op_items=op_items, ledger=led)
    with _env('observe'):
        html, subj = s._assembly_contract_check(
            '<div>x</div>', 'Book Mermaid Entertainment', '', {})
    assert subj == 'Book Mermaid Entertainment'   # grounded -> untouched


# ------------------------------------------------------------------ fail-open

def test_fail_open_missing_ledger():
    s = _sender()
    # no _assembly_ledger attribute at all
    with _env('enforce'):
        html, subj = s._assembly_contract_check('<div>x</div>', 'Subj', '', {})
    assert html == '<div>x</div>' and subj == 'Subj'


def test_fail_open_malformed_ledger():
    # final_keyed is a non-iterable -> the run raises internally -> unchanged.
    led = {'arrived': set(), 'authority_removed': set(),
           'final_keyed': 12345, 'surfaces': {}}
    s = _sender(ledger=led)
    with _env('enforce'):
        html, subj = s._assembly_contract_check('<div>x</div>', 'Subj', '', {})
    assert html == '<div>x</div>' and subj == 'Subj'
