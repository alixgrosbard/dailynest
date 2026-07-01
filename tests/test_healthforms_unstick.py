"""HEALTHFORMS_UNSTICK — unstick the school health-forms wall-hold (2026-06-30).

A school health-forms email exploded into ~20 near-identical
"Log in to <portal> and complete/upload the <FORM> for <kid>" rows (each form x
kid, one due-date) that didn't consolidate, each rendered TWICE (a promoted event
+ its action twin). >= 6 same-source same-day rows trip the pre-send wall-hold
(digest_safety_gate.check_unfolded_source) and the digest is HELD.

PART C — main._collapse_duplicate_actions_into_events drops the action twin.
PART B — healthforms_unstick.subsume_healthforms drops the per-form EVENTS +
         ACTIONS a per-kid consolidated survivor subsumes, keyed strictly on
         (kid, due-date). Keep the survivor.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import healthforms_unstick as hfu
from healthforms_unstick import (
    enabled,
    subsume_healthforms,
    HEALTHFORMS_UNSTICK_ALLOWLIST,
)
from main import _collapse_duplicate_actions_into_events
from digest_safety_gate import check_unfolded_source, UNFOLDED_SOURCE_MIN

RACHEL = 'rachel.senio@gmail.com'
NEHA = 'nehaleelaruch@gmail.com'
FOUNDER = 'alixgrosbard@gmail.com'
STRANGER = 'someone.else@example.com'

SRC = 'magnus-msg-1'          # the single health-forms email everything came from
DUE = '2026-06-30'

MYLA_FORMS = ['Physical Exam', 'Immunization Record', 'Consent to Treat',
              'Medication Authorization', 'Concussion', 'Allergy Action Plan',
              'Emergency Contact', 'Health History', 'Dental', 'Vision Screening']
EMMIE_FORMS = ['Physical Exam', 'Immunization Record', 'Consent to Treat',
               'Medication Authorization', 'Concussion', 'Allergy Action Plan',
               'Emergency Contact', 'Health History']


def _form_event(kid, form):
    return {'title': f'Log in to Magnus Health and complete the {form} form for {kid}',
            'date': DUE, 'child': kid, 'gmail_id': SRC, 'source_email_id': SRC,
            '_promoted_from_todo': True}


def _form_action(kid, form):
    verb = 'upload' if 'Record' in form else 'complete'
    return {'task': f'Log in to Magnus Health and {verb} the {form} form for {kid}',
            'deadline': DUE, 'child': kid, 'gmail_id': SRC, 'source_email_id': SRC}


def _survivor(kid, forms):
    return {'title': f"Complete {kid}'s Magnus Health requirements: " + ', '.join(forms),
            'date': DUE, 'child': kid, 'gmail_id': SRC, 'source_email_id': SRC,
            '_folded_lines': [f'{f} form' for f in forms]}


def _rachel_parsed_data():
    # Rachel's REAL held shape (confirmed 2026-06-30): Emmie HAS a consolidated
    # survivor; Myla does NOT (10 per-form rows, no summary) -> Myla must be minted
    # (PART A) while Emmie is subsumed under her existing survivor (PART B).
    events, actions = [], []
    for kid, forms in (('Myla', MYLA_FORMS), ('Emmie', EMMIE_FORMS)):
        for f in forms:
            events.append(_form_event(kid, f))
            actions.append(_form_action(kid, f))
    events.append(_survivor('Emmie', EMMIE_FORMS))   # Emmie has one; Myla does not
    return {'events': events, 'action_items': actions,
            'coming_up': [], 'items_to_bring': []}


# ===========================================================================
# Gate
# ===========================================================================

def test_gate_allowlisted_inboxes_on(monkeypatch):
    monkeypatch.delenv('HEALTHFORMS_UNSTICK', raising=False)
    assert enabled(RACHEL) is True
    assert enabled(NEHA) is True
    assert enabled(FOUNDER) is True
    assert enabled(' RACHEL.SENIO@GMAIL.COM ') is True
    assert RACHEL in HEALTHFORMS_UNSTICK_ALLOWLIST


def test_gate_stranger_off_by_default(monkeypatch):
    monkeypatch.delenv('HEALTHFORMS_UNSTICK', raising=False)
    assert enabled(STRANGER) is False
    assert enabled(None) is False


def test_gate_env_ramps_fleet(monkeypatch):
    for val in ('1', 'true', 'yes', 'on', 'ON'):
        monkeypatch.setenv('HEALTHFORMS_UNSTICK', val)
        assert enabled(STRANGER) is True


def test_gate_env_off_value_overrides_allowlist(monkeypatch):
    # One-switch fleet rollback: an off-value disables it even for allowlisted
    # inboxes (matches TODO_SURFACE / CAMP_DETECTION).
    for val in ('0', 'false', 'no', 'off', 'OFF'):
        monkeypatch.setenv('HEALTHFORMS_UNSTICK', val)
        assert enabled(RACHEL) is False
        assert enabled(NEHA) is False
        assert enabled(FOUNDER) is False


def test_gate_fail_open_to_false():
    class _Boom:
        def get(self, *a, **k):
            raise RuntimeError('env blew up')
    saved = hfu.os.environ
    try:
        hfu.os.environ = _Boom()
        assert enabled(RACHEL) is False
    finally:
        hfu.os.environ = saved


# ===========================================================================
# End-to-end: rachel's real shape collapses to ONE row per kid (C + A + B)
# ===========================================================================

def test_rachel_cluster_collapses_to_one_row_per_kid():
    pd = _rachel_parsed_data()
    # sanity: the raw pile IS a wall (>= 6 same-source same-day rows)
    assert check_unfolded_source('', pd), "raw pile should trip the wall-hold"

    _collapse_duplicate_actions_into_events(pd)   # PART C — drop action twins
    subsume_healthforms(pd)                        # PART A mint (Myla) + PART B subsume

    # exactly one row per kid remains, nothing else
    assert len(pd['events']) == 2
    kids = sorted(e['child'] for e in pd['events'])
    assert kids == ['Emmie', 'Myla']              # two kids stay SEPARATE rows
    assert pd['action_items'] == []               # every action twin/subsumed gone

    by_kid = {e['child']: e for e in pd['events']}
    # Emmie subsumed under her pre-existing survivor
    assert 'requirements:' in by_kid['Emmie']['title']
    # Myla MINTED: "Complete Myla's Magnus Health forms (10), due 2026-06-30"
    assert by_kid['Myla']['title'] == \
        "Complete Myla's Magnus Health forms (10), due 2026-06-30"
    assert by_kid['Myla'].get('_healthforms_minted') is True
    assert len(by_kid['Myla']['_folded_lines']) == 10   # forms preserved as sublines

    # the wall-hold now clears: same-source same-day rendered count < the min
    assert not check_unfolded_source('', pd)
    src_rows = sum(1 for e in pd['events'] if e.get('gmail_id') == SRC)
    assert src_rows < UNFOLDED_SOURCE_MIN


# ===========================================================================
# PART A — mint a survivor for a kid that has none
# ===========================================================================

def test_part_a_mints_survivor_for_myla_no_preexisting():
    # Myla alone: 10 per-form rows, NO survivor -> mint ONE checklist + collapse.
    events = [_form_event('Myla', f) for f in MYLA_FORMS]
    actions = [_form_action('Myla', f) for f in MYLA_FORMS]
    pd = {'events': events, 'action_items': actions,
          'coming_up': [], 'items_to_bring': []}
    assert check_unfolded_source('', pd)          # raw pile is a wall
    _collapse_duplicate_actions_into_events(pd)
    subsume_healthforms(pd)
    assert len(pd['events']) == 1
    assert pd['events'][0]['title'] == \
        "Complete Myla's Magnus Health forms (10), due 2026-06-30"
    assert pd['events'][0]['child'] == 'Myla'
    assert pd['events'][0].get('_healthforms_minted') is True
    assert pd['action_items'] == []
    assert not check_unfolded_source('', pd)      # wall-hold cleared, no survivor needed


def test_part_a_no_mint_below_threshold():
    # Fewer than 3 health-forms rows -> not an explosion -> no mint, no drop.
    pd = {'events': [_form_event('Myla', 'Physical Exam'),
                     _form_event('Myla', 'Immunization Record')],
          'action_items': [], 'coming_up': [], 'items_to_bring': []}
    n = subsume_healthforms(pd)
    assert n == 0
    assert len(pd['events']) == 2
    assert not any(e.get('_healthforms_minted') for e in pd['events'])


def test_part_a_generic_portal_detection():
    # Portal detected generically from the "log in to X and ..." shape, NOT a
    # magnus literal. A different portal ("CampDoc") mints under its own name.
    forms = ['Physical', 'Immunization', 'Consent']
    events = [{'title': f'Log in to CampDoc and complete the {f} form for Theo',
               'date': DUE, 'child': 'Theo', 'gmail_id': 'cd1', 'source_email_id': 'cd1'}
              for f in forms]
    pd = {'events': events, 'action_items': [], 'coming_up': [], 'items_to_bring': []}
    subsume_healthforms(pd)
    assert len(pd['events']) == 1
    assert pd['events'][0]['title'] == \
        "Complete Theo's CampDoc forms (3), due 2026-06-30"


def test_two_kids_never_merge_into_one():
    pd = _rachel_parsed_data()
    _collapse_duplicate_actions_into_events(pd)
    subsume_healthforms(pd)
    # 2 rows, not 1 — Myla's forms and Emmie's forms are distinct survivors
    assert len({e['child'] for e in pd['events']}) == 2


# ===========================================================================
# Guards
# ===========================================================================

def test_different_due_date_not_collapsed():
    # A Myla form due 8/5 must NOT be swept into the 6/30 survivor group.
    pd = _rachel_parsed_data()
    late = _form_event('Myla', 'Sports Physical')
    late['date'] = '2026-08-05'
    pd['events'].append(late)
    _collapse_duplicate_actions_into_events(pd)
    subsume_healthforms(pd)
    aug = [e for e in pd['events'] if (e.get('date') or '')[:10] == '2026-08-05']
    assert len(aug) == 1                          # the 8/5 form survives
    assert 'Sports Physical' in aug[0]['title']


def test_normal_event_not_dropped():
    # A survivor for Myla on 6/30 must not sweep away a real, unrelated event
    # for Myla on 6/30 (soccer game) that isn't the health-forms shape.
    pd = {'events': [_survivor('Myla', MYLA_FORMS),
                     {'title': 'Soccer game vs. Ridgewood', 'date': DUE,
                      'child': 'Myla', 'gmail_id': 'other-msg'}],
          'action_items': [], 'coming_up': [], 'items_to_bring': []}
    n = subsume_healthforms(pd)
    assert n == 0
    assert any('Soccer game' in e['title'] for e in pd['events'])


def test_below_mint_threshold_no_survivor_no_drop():
    # A single form (1 event + 1 action = 2 rows) is below the >=3 mint threshold,
    # so nothing is minted and nothing is dropped.
    pd = {'events': [_form_event('Myla', 'Physical Exam')],
          'action_items': [_form_action('Myla', 'Physical Exam')],
          'coming_up': [], 'items_to_bring': []}
    n = subsume_healthforms(pd)
    assert n == 0
    assert len(pd['events']) == 1
    assert not any(e.get('_healthforms_minted') for e in pd['events'])


# ===========================================================================
# PART C — twin-collapse behavior in isolation
# ===========================================================================

def test_part_c_drops_action_with_event_twin():
    pd = {'events': [_form_event('Myla', 'Physical Exam')],
          'action_items': [_form_action('Myla', 'Physical Exam')],
          'items_to_bring': []}
    _collapse_duplicate_actions_into_events(pd)
    assert pd['action_items'] == []               # twin dropped
    assert len(pd['events']) == 1                 # event kept


def test_part_c_keeps_action_without_event_twin():
    pd = {'events': [],
          'action_items': [_form_action('Myla', 'Physical Exam')],
          'items_to_bring': []}
    _collapse_duplicate_actions_into_events(pd)
    assert len(pd['action_items']) == 1           # no twin -> survives


def test_part_c_todo_surface_lone_action_not_dropped():
    # Composition with TODO_SURFACE (founder): no event is minted for a dated
    # to-do, so there is no twin — the lone action must stay (not dropped).
    pd = {'events': [],
          'action_items': [{'task': 'Log in to Magnus Health and complete the '
                                    'Physical Exam form for Myla',
                            'deadline': DUE, 'child': 'Myla', 'gmail_id': SRC}],
          'items_to_bring': []}
    _collapse_duplicate_actions_into_events(pd)
    assert len(pd['action_items']) == 1


# ===========================================================================
# Gate-OFF -> byte-identical
# ===========================================================================

def test_gate_off_is_byte_identical(monkeypatch):
    # With the gate OFF (stranger, no env) the wiring in main.py never calls
    # either pass, so parsed_data is untouched. Mirror that: the module's own
    # functions are simply not invoked. Here we assert enabled() is the sole gate.
    monkeypatch.delenv('HEALTHFORMS_UNSTICK', raising=False)
    assert enabled(STRANGER) is False
    # And if a caller DID run the passes, the survivor-less single row is a no-op.
    pd = {'events': [_form_event('Myla', 'Physical Exam')],
          'action_items': [], 'coming_up': [], 'items_to_bring': []}
    before = [dict(e) for e in pd['events']]
    subsume_healthforms(pd)
    assert pd['events'] == before
