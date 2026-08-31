"""An unsure kid renders BLANK on EVERY render path, Digest 2.0 included.

Founder, repeatedly, most recently 2026-08-31: "if the model isn't sure about
which kid it is leave it BLANK. not family. BLANK. as long as it names the
school or organization in the event title, its fine to leave the kid
attribution out."

WHAT WAS ALREADY TRUE. `UNKNOWN_LABEL_BLANK_ENABLED` answers this inside
`digest_sender._v2_resolve_pill`, and `tests/test_unknown_label_blank.py` pins
it exhaustively. That flag is what makes an unsure row pill-less instead of
'Family'.

WHAT WAS NOT TRUE, and is what this file exists for. `_v2_resolve_pill` is the
chokepoint that DECIDES a label, but it is not the only caller of the method
that PRINTS one. Two live render blocks build their own attribution and hand it
straight to `_v2_kid_pill`:

    _v2_render_flagged_block          kid = it.get('child') or 'Family'
    _v2_render_schedule_changes_block kid = sc.get('child') or 'Family'

and `_v2_kid_pill` then coerced '' / 'unknown' / 'both' into a 'Family' pill
unconditionally, on every flag setting there has ever been. So the founder's
rule held for ordinary rows and quietly did not hold for those two blocks.

WHY DIGEST 2.0 MAKES THIS SHARPER, not milder. Digest 2.0 rows are shaped by
`oneshot_digest._normalize_parsed`, which clamps the writer's `child` to a
registered name, 'Family' or 'Unknown' — so "the model was unsure" arrives as
the literal 'Unknown'. And the 2.0 row dict carries `source_subject` but no
`source_sender`, so `_v2_resolve_pill` can extract no org, the
UNKNOWN_PILLLESS org-forced rescue cannot fire, and an unsure 2.0 row lands in
the no-org residual — the one bucket whose answer IS this flag. Most live
families are on 2.0, so the residual is not a corner.

THE RULE, stated once, in the direction the founder stated it:
  - '' / None / 'Unknown'   -> NO PILL, flag ON. The ROW ALWAYS SURVIVES.
  - 'Family' / 'both'       -> 'Family', always. A parser- or writer-ASSERTED
                               whole-household claim is an answer, not a
                               shrug, and this change never touches it.
  - a registered kid's name -> that name, always.
  - flag OFF                -> byte-identical to the render before this change.
"""
import shutil
import tempfile
from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest

from database import Database
from digest_sender import DigestSender

_SOON = (date.today() + timedelta(days=1)).isoformat()


@pytest.fixture
def sender():
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/unsure_blank_test.db")
    uid = db.create_user("unsureblank@example.com", "g-unsureblank", "U User")
    db.add_child(uid, "Ellie", school="Walnut Acres", grade="1st")
    db.add_child(uid, "Ruby", school="Little Acres", grade="Pre-K")
    s = DigestSender(gmail_client=MagicMock(), base_url="http://localhost:5000",
                     database=db, user_id=uid)
    yield s
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    for f in ("PROGRAM_PREFIX_ENABLED", "BLANK_ATTRIBUTION_ENABLED",
              "UNKNOWN_PILLLESS_ENFORCED", "UNKNOWN_LABEL_BLANK_ENABLED",
              "PILL_EVIDENCE_BAR", "ENROLLMENT_PILL_ENABLED",
              "ADULT_GUESS_UNLABEL", "JUDGE_RELEVANCE_RAILS_ENABLED"):
        monkeypatch.delenv(f, raising=False)
    monkeypatch.setenv("FAMILY_CATCH_ALL_DEMOTION", "1")


@pytest.fixture
def prod_matrix(monkeypatch):
    """The flag matrix dailynest.io is actually running, so these assertions
    describe the live product and not a hypothetical one."""
    for f in ("PROGRAM_PREFIX_ENABLED", "BLANK_ATTRIBUTION_ENABLED",
              "UNKNOWN_PILLLESS_ENFORCED", "PILL_EVIDENCE_BAR",
              "ENROLLMENT_PILL_ENABLED", "FAMILY_CATCH_ALL_DEMOTION"):
        monkeypatch.setenv(f, "1")
    monkeypatch.delenv("ADULT_GUESS_UNLABEL", raising=False)


@pytest.fixture
def flag_on(monkeypatch, prod_matrix):
    monkeypatch.setenv("UNKNOWN_LABEL_BLANK_ENABLED", "1")


# ---------------------------------------------------------------------------
# The printer itself. One chokepoint, so a render block added next month is
# covered without anyone remembering this rule.
# ---------------------------------------------------------------------------

class TestThePrinterNeverInventsFamily:

    @pytest.mark.parametrize("value", ["", "   ", None, "Unknown", "unknown",
                                       "UNKNOWN", " Unknown "])
    def test_non_answer_prints_nothing(self, sender, flag_on, value):
        assert sender._v2_kid_pill(value) == ""

    @pytest.mark.parametrize("value", ["", "   ", None, "Unknown", "unknown"])
    def test_flag_off_is_todays_family_pill(self, sender, prod_matrix, value):
        out = sender._v2_kid_pill(value)
        assert ">Family<" in out

    @pytest.mark.parametrize("value", ["Family", "family", "both", "Both"])
    def test_asserted_whole_household_still_says_family(
            self, sender, flag_on, value):
        """'Family' and 'both' are claims, not shrugs. The founder's rule is
        about not-knowing; it never asked us to stop labelling a real
        whole-household row. ('family' lower-case renders lower-case — that is
        pre-existing casing behaviour, not this change's business.)"""
        out = sender._v2_kid_pill(value)
        assert out != ""
        assert ">family<" in out.lower()

    @pytest.mark.parametrize("value", ["Ellie", "Ruby"])
    def test_real_kid_is_never_touched(self, sender, flag_on, value):
        assert f">{value}<" in sender._v2_kid_pill(value)

    def test_multi_kid_pills_unchanged(self, sender, flag_on):
        out = sender._v2_kid_pill("Ellie,Ruby")
        assert ">Ellie<" in out and ">Ruby<" in out

    def test_all_members_unknown_prints_nothing(self, sender, flag_on):
        """'Unknown,unknown' is the same non-answer twice. Before this change
        the comma path filtered both members out and then fell through to a
        'Family' pill anyway."""
        assert sender._v2_kid_pill("Unknown,unknown") == ""

    def test_one_real_kid_beside_an_unknown_keeps_the_kid(self, sender, flag_on):
        out = sender._v2_kid_pill("Ellie,Unknown")
        assert ">Ellie<" in out
        assert ">Family<" not in out


# ---------------------------------------------------------------------------
# The two live blocks that never asked the resolver.
# ---------------------------------------------------------------------------

class TestScheduleChangesBlock:

    def _rows(self, child):
        return [{"change": "Early dismissal at Walnut Acres, 12:30pm",
                 "date": _SOON, "child": child}]

    def test_unsure_change_renders_no_pill_and_keeps_the_row(
            self, sender, flag_on):
        for child in ("Unknown", "", None):
            html = sender._v2_render_schedule_changes_block(self._rows(child))
            assert "Early dismissal at Walnut Acres" in html, child
            assert ">Family<" not in html, child

    def test_flag_off_is_todays_family_pill(self, sender, prod_matrix):
        html = sender._v2_render_schedule_changes_block(self._rows("Unknown"))
        assert ">Family<" in html
        assert "Early dismissal at Walnut Acres" in html

    def test_named_kid_change_is_untouched(self, sender, flag_on):
        html = sender._v2_render_schedule_changes_block(self._rows("Ellie"))
        assert ">Ellie<" in html

    def test_asserted_family_change_still_says_family(self, sender, flag_on):
        html = sender._v2_render_schedule_changes_block(self._rows("Family"))
        assert ">Family<" in html


class TestFlaggedBlock:

    def _rows(self, child):
        return [{"title": "Walnut Acres picture day", "date": _SOON,
                 "child": child, "_routing_source": "school"}]

    def test_unsure_flagged_row_renders_no_pill_and_survives(
            self, sender, flag_on):
        for child in ("Unknown", "", None):
            html = sender._v2_render_flagged_block(self._rows(child))
            assert "Walnut Acres picture day" in html, child
            assert ">Family<" not in html, child

    def test_flag_off_is_todays_family_pill(self, sender, prod_matrix):
        html = sender._v2_render_flagged_block(self._rows("Unknown"))
        assert ">Family<" in html
        assert "Walnut Acres picture day" in html

    def test_named_kid_flagged_row_is_untouched(self, sender, flag_on):
        html = sender._v2_render_flagged_block(self._rows("Ruby"))
        assert ">Ruby<" in html


# ---------------------------------------------------------------------------
# Digest 2.0, through the real 2.0 shaping and the real 2.0 renderer.
# ---------------------------------------------------------------------------

class TestDigestTwoPointZero:

    def test_writer_unsure_arrives_as_the_literal_unknown(self, sender):
        """The 2.0 clamp is what turns "the model hedged" into a value the
        render layer can abstain on. Pinned because the whole 2.0 half of this
        rule rests on it."""
        from oneshot_digest import _normalize_child, _normalize_child_one_brain
        kids = [{"name": "Ellie"}, {"name": "Ruby"}]
        for fn in (_normalize_child, _normalize_child_one_brain):
            # The grandmother case: school mail says Eloise, the roster says
            # Ellie. No roster match, so 2.0 must not pick a sibling.
            assert fn("Eloise", kids) == "Unknown"
            assert fn("", kids) == "Unknown"
            assert fn(None, kids) == "Unknown"
            assert fn("Ellie", kids) == "Ellie"
            assert fn("Family", kids) == "Family"

    def test_two_point_zero_row_has_no_sender_so_it_lands_in_the_residual(
            self, sender, prod_matrix, monkeypatch):
        """Why 2.0 needs this flag rather than being covered by the org-forced
        rescue: `_normalize_parsed` emits no `source_sender`, so no org can be
        extracted and UNKNOWN_PILLLESS cannot rescue the row."""
        row = {"child": "Unknown", "source_subject": "Walnut Acres news"}
        monkeypatch.delenv("UNKNOWN_LABEL_BLANK_ENABLED", raising=False)
        off, _ = sender._v2_resolve_pill(dict(row), "Walnut Acres: picture day")
        monkeypatch.setenv("UNKNOWN_LABEL_BLANK_ENABLED", "1")
        on, _ = sender._v2_resolve_pill(dict(row), "Walnut Acres: picture day")
        assert off == "Family"
        assert on is None

    def test_event_row_end_to_end_keeps_the_school_and_drops_the_pill(
            self, sender, flag_on):
        row = {"title": "Walnut Acres Elementary: picture day",
               "date": _SOON, "child": "Unknown",
               "source_subject": "Picture day is Tuesday"}
        html = sender._v2_render_event_row(dict(row))
        assert "Walnut Acres Elementary" in html
        assert ">Family<" not in html

    def test_action_row_end_to_end_keeps_the_school_and_drops_the_pill(
            self, sender, flag_on):
        row = {"task": "Return the Walnut Acres media release form",
               "deadline": _SOON, "child": "Unknown",
               "source_subject": "Forms due Friday"}
        html = sender._v2_render_action_row(dict(row))
        assert "Walnut Acres media release form" in html
        assert ">Family<" not in html

    def test_no_row_is_ever_lost_to_this_rule(self, sender, flag_on):
        """The one thing that would make this a regression instead of a fix.
        Same rows, flag on and off: identical row COUNT, only the pill moves."""
        rows = [{"title": "Walnut Acres: picture day", "date": _SOON,
                 "child": c, "source_subject": "s"}
                for c in ("Unknown", "", None, "Family", "Ellie", "Ruby")]
        import os
        rendered_on = [sender._v2_render_event_row(dict(r)) for r in rows]
        os.environ.pop("UNKNOWN_LABEL_BLANK_ENABLED", None)
        rendered_off = [sender._v2_render_event_row(dict(r)) for r in rows]
        os.environ["UNKNOWN_LABEL_BLANK_ENABLED"] = "1"
        assert len([h for h in rendered_on if h.strip()]) == \
            len([h for h in rendered_off if h.strip()])
        for h in rendered_on:
            assert "picture day" in h
