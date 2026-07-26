"""A "Family" label that is really "we couldn't tell" must render blank.

Founder, 2026-07-26: "we made a decision to leave the label blank if we
weren't sure - I STILL don't see that happening despite many reminders."

She was right, and the reason is worth writing down. The blank-attribution
rule DID ship and IS live: all six chained flags read on and effective in
prod, and an item whose child is "Unknown" renders with no pill. But it fires
on "Unknown" only, and the items she keeps seeing are stored "Family".

The parser prompt says Family is a positive signal and never a catch-all,
and the model mostly obeys (34 Unknown vs 29 Family in the week to
2026-07-26). When it slips, it slips INTO Family, which the render layer
reads as a claim and prints. "Elite Chess & Sabre Fencing Summer Camp - Last
Day" tagged Family asserts that every child goes to fencing camp.

So the rule was built against the wrong symptom. This is the missing half.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import claude_parser as cp  # noqa: E402
from attribution_rules import family_label_is_really_unsure as unsure  # noqa: E402


class TestFounderAnchors:
    """The exact rows from her digests, stored child_name='Family'."""

    def test_fencing_camp_last_day(self):
        assert unsure('Elite Chess & Sabre Fencing Summer Camp - Last Day',
                      '', 3) is True

    def test_camp_nurse_medication(self):
        assert unsure("Check in with Camp Nurse with child's medication on "
                      'first morning of camp', '', 3) is True

    def test_last_day_of_camp(self):
        assert unsure('Camper returns home / Last day of camp session',
                      '', 3) is True


class TestGenuineFamilyContentIsLeftAlone:
    """A real whole-household signal keeps its Family pill. Demoting these
    would trade one wrong label for another."""

    def test_school_closure(self):
        assert unsure('School closed for Labor Day', '', 3) is False

    def test_family_picnic(self):
        assert unsure('Family Picnic at the park', '', 3) is False

    def test_all_school_assembly(self):
        assert unsure('All School Assembly', '', 3) is False

    def test_parent_teacher_conferences(self):
        assert unsure('Parent-Teacher Conferences', '', 3) is False

    def test_fundraiser(self):
        assert unsure('Spring Gala fundraiser', '', 3) is False

    def test_visiting_day_at_camp_is_for_everyone(self):
        # "camp" appears, but visiting day is explicitly a household event.
        assert unsure('Camp Visiting Day', '', 3) is False

    def test_family_swim_night(self):
        assert unsure('Family swim night', '', 3) is False


class TestSingleChildHouseholds:
    """With one child, "Family" cannot be ambiguous -- there is only one
    child it could possibly mean."""

    def test_one_child_never_demoted(self):
        assert unsure('Elite Chess Camp - Last Day', '', 1) is False

    def test_zero_children_never_demoted(self):
        assert unsure('Elite Chess Camp - Last Day', '', 0) is False

    def test_unknown_count_still_evaluates(self):
        assert unsure('Elite Chess Camp - Last Day', '', None) is True


class TestFailOpen:
    def test_empty_inputs(self):
        assert unsure('', '', 3) is False
        assert unsure(None, None, 3) is False

    def test_bad_count_does_not_raise(self):
        assert unsure('Swim lesson', '', 'three') is False


class TestFlag:
    def test_defaults_on(self, monkeypatch):
        monkeypatch.delenv('FAMILY_CATCH_ALL_DEMOTION', raising=False)
        assert cp._family_catch_all_demotion_enabled() is True

    def test_kill_switch(self, monkeypatch):
        for off in ('0', 'false', 'no', 'off', 'OFF'):
            monkeypatch.setenv('FAMILY_CATCH_ALL_DEMOTION', off)
            assert cp._family_catch_all_demotion_enabled() is False


class TestWiredIntoTheParser:
    """Demote to Unknown, never to a name, and never the other way."""

    def _src(self):
        here = os.path.dirname(os.path.abspath(__file__))
        return open(os.path.join(here, '..', 'claude_parser.py')).read()

    def test_only_family_labels_are_touched(self):
        assert "(it.get(fld) or '').strip().lower() != 'family'" in self._src()

    def test_demotes_to_unknown_so_the_live_rule_renders_blank(self):
        assert "it[fld] = 'Unknown'" in self._src()

    def test_leaves_an_audit_trail(self):
        assert "'family_catch_all_demoted'" in self._src()

    def test_is_fail_open(self):
        assert 'family catch-all demotion failed' in self._src()


class TestRenderSideCoversExistingRows:
    """The parser fix only touches NEW extractions. Every item already in the
    database still carries its 'Family' label, so without a render-side pass
    she would keep seeing the same rows for weeks. Same test, applied to what
    is about to be rendered."""

    def _src(self):
        here = os.path.dirname(os.path.abspath(__file__))
        return open(os.path.join(here, '..', 'digest_sender.py')).read()

    def test_resolver_demotes_family_before_the_unknown_branch(self):
        src = self._src()
        assert "if raw.lower() == 'family' and _family_catch_all_render_enabled()" in src
        assert "raw = 'Unknown'" in src

    def test_both_halves_share_one_env_var(self):
        # One flip must disable parser and render together.
        assert "os.environ.get('FAMILY_CATCH_ALL_DEMOTION')" in self._src()

    def test_render_side_is_fail_open(self):
        assert 'family catch-all] skipped (non-fatal)' in self._src()

    def test_chained_behind_blank_attribution(self):
        # Demoting to Unknown only helps if the Unknown branch is live, so the
        # demotion sits AFTER the blank-attribution early return.
        src = self._src()
        i_guard = src.index("if not _blank_attribution_enabled():\n            return (raw or 'Family', title)")
        i_demote = src.index("if raw.lower() == 'family' and _family_catch_all_render_enabled()")
        assert i_guard < i_demote


class TestDemotionSurvivesTheUnknownBranch:
    """The bug behind the founder's "I STILL don't see it" (2026-07-26).

    Demoting Family -> Unknown was correct and did fire. But the Unknown
    branch then has three fallbacks that return a 'Family' pill rather than
    leave a row "orphaned" with no label, so the demotion was silently undone
    and the render was byte-identical. A fix in the right place, one layer
    above where the label is actually chosen.

    For a catch-all demotion that reasoning is inverted: the entire premise is
    that we do NOT know whose it is. Blank is the decision."""

    def _src(self):
        here = os.path.dirname(os.path.abspath(__file__))
        return open(os.path.join(here, '..', 'digest_sender.py')).read()

    def test_demotion_sets_a_marker(self):
        assert '_catch_all_demoted = True' in self._src()

    def test_org_missing_after_forced_prefix_goes_blank_not_family(self):
        assert "'pill-less:catch-all-no-org'" in self._src()

    def test_no_org_residual_goes_blank_not_family(self):
        assert "'pill-less:catch-all-residual'" in self._src()

    def test_final_fallback_goes_blank_not_family(self):
        assert "'pill-less:catch-all-final'" in self._src()

    def test_every_family_return_in_the_unknown_branch_is_guarded(self):
        # Each 'Family' fallback below the Unknown branch must be preceded by
        # a catch-all check, or the demotion can be undone again.
        src = self._src()
        start = src.index('# Unknown / blank attribution.')
        end = src.index('def _v2_demote_inferred_pillless', start)
        branch = src[start:end]
        n_family_returns = branch.count("return ('Family', title)")
        n_guards = branch.count('if _catch_all_demoted:')
        assert n_guards >= n_family_returns, (
            f'{n_family_returns} Family fallbacks but only {n_guards} guards')

    def test_genuine_family_still_returns_a_family_pill(self):
        # The branch ABOVE Unknown handles parser-asserted family/both and is
        # untouched, so real whole-household content keeps its pill.
        assert "self._v2_log_pill_decision(item, 'Family', 'family:genuine')" \
            in self._src()
