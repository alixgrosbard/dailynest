"""NOISE_GUARD_EVENTS_EXEMPT — events leave the family-noise guard.

THE DEFECT. `apply_family_noise_guard` admits ONLY rows it could not attribute
to a kid (`family_filters._is_family_attributed`, the gate at the top of the
per-item loop). Everything downstream of that gate — the deterministic drop
cascade and the residue LLM, whose prompt names "Final session" as a DROP
exemplar — is reachable only by rows whose child we failed to resolve. So
failing to name the child is the sole ticket into a junk-drop cascade, and the
identical event with a resolved kid is unconditionally exempt.

Measured in prod, 60 days: 737 `family_noise` EVENT hides across 49 users,
every one still upcoming when it was hidden. Real casualties from one week:
"First day of scouts", "Girl Scout Wildflower Workshop", "First music class",
"Wreck it, Rex! at Hampton Library", "Summer Reading Challenge ends".

THE CHANGE. The admission list is hoisted out of main.py's inline literal into
`family_filters.NOISE_GUARD_LISTS` + `noise_guard_lists()`, which drops the
two event entries when NOISE_GUARD_EVENTS_EXEMPT is on. That converts an
untestable literal buried in a 2,500-line function into a testable fact.
To-dos are deliberately untouched (founder: "to-dos are less important than
events; we should filter to-dos tighter, but events need to be perfect").

WHAT EACH TEST PINS
  T3a  data       — the admission list itself, both flag states.
  T3b  behavioral — patch BOTH verdict functions to raise, drive the REAL
                    main.py block, prove no event row ever reaches them AND
                    that action rows still do (inertness, not a dead harness).
                    Survives a future signal family added inside the guard,
                    because anything new is downstream of admission.
  T3c  source     — the family-noise admission list has exactly one home.
  T3d  invariant  — blank every child_name, re-run, the hidden EVENT id set is
                    identical. This is the rule itself, and it is what catches
                    a coupling none of T3a-c anticipated.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import family_filters
from family_filters import NOISE_GUARD_LISTS, noise_guard_lists

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN_PY = os.path.join(REPO, 'main.py')

# The exact admission list as it shipped before this change. Frozen here as a
# literal so "OFF is byte-identical to today" is asserted against a constant,
# not against the thing under test.
TODAYS_LISTS = (
    ('events', 'event', True),
    ('coming_up', 'event', True),
    ('action_items', 'action', False),
    ('items_to_bring', 'action', False),
)

ON = ('1', 'true', 'yes', 'on', 'TRUE', 'On')
OFF_VALUES = ('', '0', 'false', 'no', 'off', 'maybe', 'yes please')


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Every test states the flag state it wants. Nothing inherits."""
    monkeypatch.delenv('NOISE_GUARD_EVENTS_EXEMPT', raising=False)
    monkeypatch.setenv('FAMILY_NOISE_FILTER', '1')
    monkeypatch.setenv('FAMILY_NOISE_LLM', '0')   # no network in the suite
    yield


# --------------------------------------------------------------------------- #
# T3a — DATA: the admission list, both states
# --------------------------------------------------------------------------- #

class TestT3aAdmissionListData:
    def test_off_is_byte_identical_to_todays_four_entries(self):
        assert noise_guard_lists() == TODAYS_LISTS
        assert NOISE_GUARD_LISTS == TODAYS_LISTS

    @pytest.mark.parametrize('raw', OFF_VALUES)
    def test_every_non_truthy_value_is_todays_behavior(self, monkeypatch, raw):
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', raw)
        assert noise_guard_lists() == TODAYS_LISTS

    @pytest.mark.parametrize('raw', ON)
    def test_on_admits_no_event_entry(self, monkeypatch, raw):
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', raw)
        assert not any(is_ev for _k, _kind, is_ev in noise_guard_lists())

    @pytest.mark.parametrize('raw', ON)
    def test_on_admits_exactly_the_two_action_lists(self, monkeypatch, raw):
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', raw)
        assert {k for k, _kind, _ev in noise_guard_lists()} == {
            'action_items', 'items_to_bring'}

    @pytest.mark.parametrize('raw', ON)
    def test_the_todo_side_is_untouched_in_both_states(self, monkeypatch, raw):
        """The asymmetry is the point: this change must not loosen to-dos."""
        off = [t for t in noise_guard_lists() if not t[2]]
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', raw)
        assert [t for t in noise_guard_lists() if not t[2]] == off

    def test_read_at_call_time_not_at_import(self, monkeypatch):
        """A Render flip must take effect on the next digest, no redeploy."""
        assert noise_guard_lists() == TODAYS_LISTS
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', '1')
        assert len(noise_guard_lists()) == 2
        monkeypatch.delenv('NOISE_GUARD_EVENTS_EXEMPT')
        assert noise_guard_lists() == TODAYS_LISTS

    def test_registered_in_admin_flags(self):
        """Five unregistered flags governing hide behavior were already found
        in one night. /admin/flags must be able to answer 'is this on?'."""
        import web_server
        row = [r for r in web_server._KNOWN_FLAGS
               if r[0] == 'NOISE_GUARD_EVENTS_EXEMPT']
        assert row, 'NOISE_GUARD_EVENTS_EXEMPT is missing from _KNOWN_FLAGS'
        assert row[0][1] == 'bool', 'default-OFF flag, not a kill switch'
        assert row[0][2] is None, 'not chained — see the registry comment'
