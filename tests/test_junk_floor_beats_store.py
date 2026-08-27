"""JUNK_FLOOR_BEATS_STORE — junk that reaches the store stops being immortal.

Proven on Ashley Deitch's held 7am letter, 2026-08-27
(docs/handoffs/shadow_7am_2026-08-27). Her PlacePartner / ParkTenders
row shipped on 8/26, so it entered the store as an open item. The next
morning conserve re-added it stamped `_conserved` — its only gate,
`_conserve_is_catalog_noise`, drops photos/donations/optional and has
never heard of the adult needles — and `adult_only_findings` then
SKIPPED it because `_is_store_floor` was true. The same adult row led
her entire Today section two mornings running, the day AFTER the floor
built for it shipped.

The cycle: survive one letter -> be stored -> be re-added -> be immune.
Being in the store is what protects it.

Two halves, one flag:
  (a) conserve does not re-add a row a junk floor would hide on sight
  (b) a NEEDLE-matched junk floor may act on a stored row

Scoped to needle matches on the row's own text, never a model verdict —
the same line `apply_check_actions` already draws for its twin guard.
The store floor still protects a parent's real saved to-dos, which is
what it was built for.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od


KIDS = [{'name': 'Cody'}, {'name': 'Oliver'}, {'name': 'Teddy'}]

# Verbatim from her held letter.
PARKS = {
    'title': 'PlacePartner Opportunity: Island Vibes at W 97th-116th St',
    'date': '2026-08-27', 'time': '9 am', 'child': 'Family',
    'description': ('Volunteer stewardship opportunity with field staff '
                    'and ParkTenders, 9:00-11:00 am.'),
    'source_subject': 'PlacePartner Opportunity: Island Vibes',
}
REAL_TODO = {'task': "Submit Oliver's health form", 'deadline': '2026-09-07',
             'child': 'Oliver', '_conserved': True}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv('ONESHOT_ADULT_ONLY_FLOOR', '1')
    monkeypatch.delenv('JUNK_FLOOR_BEATS_STORE', raising=False)


def _stored(row, key='_conserved'):
    out = dict(row)
    out[key] = True
    return out


def test_flag_default_off():
    assert od.junk_floor_beats_store_enabled() is False


def test_the_anchor_case_off_the_row_is_immune(monkeypatch):
    """Today's behaviour, pinned: the floor cannot touch it."""
    found = od.adult_only_findings(
        {'events': [_stored(PARKS)], 'action_items': []}, KIDS)
    assert found == []


def test_the_anchor_case_on_the_row_is_finally_caught(monkeypatch):
    monkeypatch.setenv('JUNK_FLOOR_BEATS_STORE', '1')
    found = od.adult_only_findings(
        {'events': [_stored(PARKS)], 'action_items': []}, KIDS)
    assert len(found) == 1
    assert found[0]['cls'] == 'adult_only'
    assert found[0]['action'] == 'hide'          # recoverable, not a delete
    assert 'placepartner' in found[0]['reason']


@pytest.mark.parametrize('marker', ['_conserved', '_from_store'])
def test_both_store_markers_are_covered(monkeypatch, marker):
    monkeypatch.setenv('JUNK_FLOOR_BEATS_STORE', '1')
    found = od.adult_only_findings(
        {'events': [_stored(PARKS, marker)], 'action_items': []}, KIDS)
    assert len(found) == 1


def test_a_fresh_row_is_caught_either_way(monkeypatch):
    """The flag must not be load-bearing for the case that already worked."""
    for value in (None, '1'):
        if value:
            monkeypatch.setenv('JUNK_FLOOR_BEATS_STORE', value)
        found = od.adult_only_findings(
            {'events': [dict(PARKS)], 'action_items': []}, KIDS)
        assert len(found) == 1


def test_a_real_conserved_todo_is_never_touched(monkeypatch):
    """The whole point of the store floor. It still holds — this is what
    separates 'untouchable by a guess' from 'untouchable'."""
    monkeypatch.setenv('JUNK_FLOOR_BEATS_STORE', '1')
    found = od.adult_only_findings(
        {'events': [], 'action_items': [REAL_TODO]}, KIDS)
    assert found == []


def test_a_stored_row_naming_a_registered_kid_still_survives(monkeypatch):
    """"Interview a nanny for Oliver's afternoons" is about Oliver. The
    roster-name guard outranks the needle, stored or not."""
    monkeypatch.setenv('JUNK_FLOOR_BEATS_STORE', '1')
    row = _stored({'task': "Interview a nanny for Oliver's afternoons",
                   'deadline': '2026-09-01', 'child': 'Oliver',
                   'description': ''})
    found = od.adult_only_findings(
        {'events': [], 'action_items': [row]}, KIDS)
    assert found == []


# ---- half (a): junk never re-enters the store ----

def test_conserve_gate_off_lets_junk_back_in():
    assert od.junk_floor_blocks_conserve(
        PARKS['title'] + ' ' + PARKS['description']) is None


def test_conserve_gate_on_blocks_the_parks_row(monkeypatch):
    monkeypatch.setenv('JUNK_FLOOR_BEATS_STORE', '1')
    assert od.junk_floor_blocks_conserve(
        PARKS['title'] + ' ' + PARKS['description']) == 'placepartner'


def test_conserve_gate_never_blocks_a_real_todo(monkeypatch):
    monkeypatch.setenv('JUNK_FLOOR_BEATS_STORE', '1')
    assert od.junk_floor_blocks_conserve(
        "Submit Oliver's health form") is None


def test_conserve_gate_fails_open_on_a_broken_predicate(monkeypatch):
    """A blown needle test must never block a parent's real saved to-do."""
    monkeypatch.setenv('JUNK_FLOOR_BEATS_STORE', '1')
    monkeypatch.setattr(od, '_adult_only_hit',
                        lambda blob: (_ for _ in ()).throw(RuntimeError('x')))
    assert od.junk_floor_blocks_conserve('anything at all') is None
