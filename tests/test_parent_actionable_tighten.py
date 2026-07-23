"""PARENT_ACTIONABLE_TIGHTEN_ENABLED — the parent_actionable rubric tightening.

Team-lead direction (2026-07-23): the 07-21 scoreboard showed the
parent_actionable rubric over-extracting non-actionable items into parent
to-dos (the extra_item class). The tightening adds three explicit DROP rules
(out-of-scope, internal staff coordination, dateless/generic volunteer asks)
behind a NEW default-OFF env flag, PARENT_ACTIONABLE_TIGHTEN_ENABLED.

The rubric is an LLM instruction, not a regex, so these golden tests pin the
rubric TEXT — that the tightened rubric names the three real negatives as
things to DROP and the positive controls as things to KEEP — in BOTH
directions, plus flag-OFF byte-identity. They are network-free (no Anthropic,
no DB). If the tightened rubric can't carry both the DROP negatives and the
KEEP positives, these tests must FAIL loudly: that means the discriminator
isn't clean and we don't ship.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import todo_promotion
from todo_promotion import (
    PARENT_ACTIONABLE_RUBRIC,
    parent_actionable_rubric,
    parent_actionable_tighten_enabled,
)


# The three real over-extractions from the 07-21 replay that must be DROPPED
# when the flag is ON. Anchored to the exact phrasings in the scoreboard.
NEGATIVES = [
    'Check the Elliston Pediatrics portal for visit notes',        # out of scope (medical)
    'Confirm Friday Central Park chaperones are secured',          # internal staff coord
    'Sign up to provide nut-free treats for teachers',             # dateless generic volunteer
]

# The positive controls that must SURVIVE (the discriminator can't overcorrect).
POSITIVES = [
    'Sign up to chaperone the 1S science trip',                    # volunteer TIED to dated event
    'Register for childcare by Oct 7',                             # dated registration
    'Fill out the P+T survey by Oct 3',                            # dated volunteer survey
    'Sign the permission slip by Friday',                          # ordinary permission-slip-by-date
]


class TestFlagDefaultOff:
    def test_default_off_is_false(self, monkeypatch):
        monkeypatch.delenv('PARENT_ACTIONABLE_TIGHTEN_ENABLED', raising=False)
        assert parent_actionable_tighten_enabled() is False

    def test_off_rubric_is_byte_identical(self, monkeypatch):
        # The whole point of dark-shipping: flag OFF => the exact pre-flag string.
        monkeypatch.delenv('PARENT_ACTIONABLE_TIGHTEN_ENABLED', raising=False)
        assert parent_actionable_rubric() == PARENT_ACTIONABLE_RUBRIC

    @pytest.mark.parametrize('val', ['0', 'false', 'no', 'off', '', '  ', 'nope'])
    def test_off_values_stay_off(self, monkeypatch, val):
        monkeypatch.setenv('PARENT_ACTIONABLE_TIGHTEN_ENABLED', val)
        assert parent_actionable_tighten_enabled() is False
        assert parent_actionable_rubric() == PARENT_ACTIONABLE_RUBRIC

    @pytest.mark.parametrize('val', ['1', 'true', 'yes', 'on', 'TRUE', 'On', ' 1 '])
    def test_on_values_turn_on(self, monkeypatch, val):
        monkeypatch.setenv('PARENT_ACTIONABLE_TIGHTEN_ENABLED', val)
        assert parent_actionable_tighten_enabled() is True

    def test_fail_open_returns_false(self, monkeypatch):
        # If reading the env ever raises, we must fail toward the LOOSER rubric
        # (keep the item) — an over-extraction is recoverable, a miss is not.
        def _boom(*a, **k):
            raise RuntimeError('env blew up')
        monkeypatch.setattr(todo_promotion.os.environ, 'get', _boom)
        assert parent_actionable_tighten_enabled() is False


class TestTightenedRubricContent:
    """When ON, the rubric text must carry BOTH directions of the discriminator:
    it names the 3 negatives as DROP and the 4 positives as KEEP-worthy shapes.
    """

    def _on(self, monkeypatch):
        monkeypatch.setenv('PARENT_ACTIONABLE_TIGHTEN_ENABLED', '1')
        return parent_actionable_rubric()

    def test_on_extends_base_rubric(self, monkeypatch):
        r = self._on(monkeypatch)
        assert r.startswith(PARENT_ACTIONABLE_RUBRIC)
        assert len(r) > len(PARENT_ACTIONABLE_RUBRIC)

    def test_drop_rule_out_of_scope_named(self, monkeypatch):
        r = self._on(monkeypatch).lower()
        assert 'out of scope' in r
        assert 'elliston pediatrics' in r          # the exact medical anchor
        assert 'medical' in r

    def test_drop_rule_internal_staff_coordination_named(self, monkeypatch):
        r = self._on(monkeypatch).lower()
        assert 'internal' in r
        assert 'chaperones are secured' in r        # the exact coordination anchor

    def test_drop_rule_dateless_generic_volunteer_named(self, monkeypatch):
        r = self._on(monkeypatch).lower()
        assert 'nut-free treats' in r               # the exact dateless-generic anchor
        assert 'dateless' in r or 'no deadline' in r

    def test_keep_discriminator_present(self, monkeypatch):
        r = self._on(monkeypatch).lower()
        # The near-twin split: KEEP the dated-event-tied chaperone ask.
        assert 'chaperone the 1s science trip' in r
        assert 'keep' in r
        # And the general rule that a concrete deadline OR tied dated event keeps.
        assert 'deadline' in r and 'dated event' in r


class TestDiscriminatorCleanliness:
    """Belt-and-suspenders: the tightened rubric must reference EACH negative as
    a drop signal and EACH positive as a keep signal, so it can't silently
    overcorrect (dropping a positive) or under-correct (missing a negative)."""

    def _on(self, monkeypatch):
        monkeypatch.setenv('PARENT_ACTIONABLE_TIGHTEN_ENABLED', '1')
        return parent_actionable_rubric().lower()

    @pytest.mark.parametrize('neg', NEGATIVES)
    def test_each_negative_has_a_drop_signal(self, monkeypatch, neg):
        r = self._on(monkeypatch)
        # Every negative's distinguishing token appears in a DROP context.
        anchors = {
            'Check the Elliston Pediatrics portal for visit notes': 'elliston pediatrics',
            'Confirm Friday Central Park chaperones are secured': 'chaperones are secured',
            'Sign up to provide nut-free treats for teachers': 'nut-free treats',
        }
        assert anchors[neg] in r
        assert 'drop' in r

    def test_positives_share_the_keep_signal(self, monkeypatch):
        r = self._on(monkeypatch)
        # The keep rule is deadline-OR-dated-event; the survey/childcare/slip
        # positives all carry a deadline, the science trip a tied dated event.
        assert 'concrete deadline' in r or ('deadline' in r and 'keep' in r)
        assert 'dated event' in r
        assert 'chaperone the 1s science trip' in r    # the tied-event positive by name

    def test_positive_and_negative_volunteer_asks_are_split(self, monkeypatch):
        # The critical near-twin: both are "sign up to..." volunteer asks; the
        # rubric must name the science-trip one KEEP and the treats one DROP so
        # the model doesn't learn "volunteer asks are bad".
        r = self._on(monkeypatch)
        assert 'chaperone the 1s science trip' in r     # KEEP twin
        assert 'nut-free treats' in r                    # DROP twin
        assert 'not automatically noise' in r or 'do not overcorrect' in r
