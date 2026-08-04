"""UNKNOWN_LABEL_BLANK_ENABLED — Aug 1 punch list, Fix 3 (allisonrothbart).

item_id 6280410e-f45d-45aa-b6c7-580ce1c8be06, task 'Register child for
Saturday Camp - All About Horses at The Green School (non-refundable, $270
+ $25 gratuity)', child_name stored as the literal string 'Unknown'. Inside
_v2_resolve_pill's Unknown/blank-attribution branch (only reachable when
BLANK_ATTRIBUTION_ENABLED is on), a stored 'Unknown' fell through the SAME
'no program in title' fallback a genuinely blank value uses and rendered a
misleading 'Family' pill for a single-kid paid enrollment.

SCOPE WIDENED 2026-08-03 — September simulator audit. INCIDENT RECORD:

WHAT WAS MEASURED. Four September-simulator runs over REAL customer accounts
(founder Jul-2026, founder Sep-2025, meg.murphy07 Jul-2026,
francesmfontaine Jul-2026): 19 ideal items, 10 caught = 53% recall; 33 items
surfaced, 10 correct = 30% precision. Failure classes: WRONG_KID 12,
EXTRA_ITEM 11, WRONG_DATE 0, MISSED_EVENT 1, MISSED_TASK 0. Three of the
WRONG_KID rows were graded verbatim as "CATCH-ALL LABEL: kid='Unknown' used
instead of blank" / "kid='Family' - should be blank" / "'Unknown' is not a
valid child attribution; should be blank."

WHAT WAS CONFIRMED IN PROD (read-only, prod /health = 522afc7, digest_sender
byte-identical to that SHA). Running the REAL _v2_resolve_pill with the REAL
prod flag values over 1,302 live catch-all rows: 188 of 240 live 'Unknown'
pending_events and 469 of 469 live 'Unknown' action_items resolve to the pill
'Family'. Ground truth in shipped mail: five real digests sent 2026-08-03,
read out of digest_history.digest_content, contain 116 rows and 35 visible
'Family' pills. Zero NULL/empty child_name rows exist in either table
all-time (0 of 4,850 events, 0 of 4,965 actions) — blank is a render-time
decision only. The two guards that are already ON do NOT cover this class:
FAMILY_CATCH_ALL_DEMOTION keys on raw.lower()=='family' and never sees
'Unknown'; UNKNOWN_PILLLESS_ENFORCED's org-forced rescue fired 8 times in 14
days against 1,593 'family:no-org-residual'.

WHY THIS FIX AND NOT ANOTHER. Stated up front so it is never re-measured:
flipping this moves 0.0 points of the 53% / 30% / WRONG_KID=12.
sim_september.py grades ev.get('child') / a.get('child') — the raw PARSER
field — and never calls _v2_resolve_pill. This fixes the shipped email only.
Two neighbouring changes were deliberately NOT made in this window:
reordering _v2_extract_org_name (arms PILL_EVIDENCE_BAR on ~2,468 inferred
pills per 14 days, which commit 8e8da80 on this branch exists to RETIRE), and
flipping ADULT_GUESS_UNLABEL. The real WRONG_KID/EXTRA_ITEM lever is the
family_noise kid-name immunity at family_filters.py:1413-1415 — that one can
drop a real obligation, so it needs its own default-OFF flag and a shadow day.

THE WIDENING, AND THE TRAP IT DEFUSES. The predicate was
`raw.lower() == 'unknown'`. Verified on the live function BEFORE this change:
with the flag ON, child='' and child=None both still returned the 'Family'
pill. So the correct parser fix (emit "" instead of the marker 'Unknown', per
the September grader's own rubric) would have SILENTLY DISARMED this flag and
restored the Family pill on exactly the rows it was flipped to fix. The two
fixes were mutually destructive in that order. The predicate now covers
empty/None as well: same non-answer, same abstention, whichever marker the
parser writes.

THE PART THAT WAS MISSING (independent review, 2026-08-03). The widening
above was UNREACHABLE on every real pipeline path: three assembly sites each
carried their own `or 'Family'` guess that ran BEFORE _v2_resolve_pill, so the
resolver never saw a blank at all. All three now route through
DigestSender._v2_blank_child_value, which is gated by this same flag — see
TestBlankSurvivesTheAssemblyPath for why gated rather than deleted outright,
and for the differential that forced that call.

Also in the same change: web_server._KNOWN_FLAGS declared this flag's parent
as BLANK_ATTRIBUTION_ENABLED. The code chain was always real (the early
return at `if not _blank_attribution_enabled()` precedes every read of this
flag) but the registry said None, so /admin/flags reported no chained_to.

RESOLUTION MATRIX (inside the BLANK_ATTRIBUTION branch):
  - 'Unknown'  + flag ON  -> pill-less (blank)
  - ''/None    + flag ON  -> pill-less (blank)   [WIDENED 2026-08-03]
  - 'Unknown'  + flag OFF -> 'Family' (byte-identical to today)
  - ''/None    + flag OFF -> 'Family' (byte-identical to today)
  - 'Family' / 'both'     -> 'Family' UNCHANGED always (genuine, never touched)
  - a named kid           -> that kid UNCHANGED always (this flag never
                              removes a kid pill, and never removes a ROW)
"""
import shutil
import tempfile
from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest

from database import Database
from digest_sender import DigestSender

NO_ORG_SENDER = "Some Mom <friend@gmail.com>"

# Assembly-path tests go through _v2_bucket_items, which applies real DATE
# windows (a coming_up event ~36 days out is dropped as beyond the horizon).
# A hardcoded date here is a time bomb that starts failing for a reason that
# has nothing to do with this flag, so keep it relative to the run date.
_SOON = (date.today() + timedelta(days=5)).isoformat()


@pytest.fixture
def sender():
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/unknown_blank_test.db")
    uid = db.create_user("unknownblank@example.com", "g-unknownblank", "U User")
    s = DigestSender(gmail_client=MagicMock(), base_url="http://localhost:5000",
                     database=db, user_id=uid)
    yield s
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    # The four flags under test, plus every OTHER flag that can reach into
    # _v2_resolve_pill and move a pill. Left ambient, these make the suite
    # read the developer's shell instead of the behaviour being pinned.
    for f in ("PROGRAM_PREFIX_ENABLED", "BLANK_ATTRIBUTION_ENABLED",
              "UNKNOWN_PILLLESS_ENFORCED", "UNKNOWN_LABEL_BLANK_ENABLED",
              "PILL_EVIDENCE_BAR", "ENROLLMENT_PILL_ENABLED",
              "ADULT_GUESS_UNLABEL", "JUDGE_RELEVANCE_RAILS_ENABLED"):
        monkeypatch.delenv(f, raising=False)
    # Kill-switch semantics (default ON): pin it ON explicitly rather than
    # inheriting it, so a future default flip cannot silently change what
    # these assertions mean.
    monkeypatch.setenv("FAMILY_CATCH_ALL_DEMOTION", "1")


@pytest.fixture
def blank_attribution_on(monkeypatch):
    # Prerequisite chain for the Unknown/blank branch to even run.
    monkeypatch.setenv("PROGRAM_PREFIX_ENABLED", "1")
    monkeypatch.setenv("BLANK_ATTRIBUTION_ENABLED", "1")


@pytest.fixture
def unknown_blank_on(monkeypatch, blank_attribution_on):
    monkeypatch.setenv("UNKNOWN_LABEL_BLANK_ENABLED", "1")


# ------------------------------ flag reader --------------------------------

class TestFlagReader:
    def test_defaults_off(self):
        from digest_sender import _unknown_label_blank_enabled
        assert _unknown_label_blank_enabled() is False

    def test_on_when_set(self, monkeypatch):
        from digest_sender import _unknown_label_blank_enabled
        monkeypatch.setenv("UNKNOWN_LABEL_BLANK_ENABLED", "1")
        assert _unknown_label_blank_enabled() is True


# --------------------------- the reported bug -------------------------------

class TestUnknownRendersBlankWhenFlagOn:
    def test_unknown_action_item_no_org_no_title_hook(self, sender, unknown_blank_on):
        item = {"child_name": "Unknown", "source_sender": NO_ORG_SENDER}
        pill, task = sender._v2_resolve_pill(
            item, "Register child for Saturday Camp - All About Horses "
                  "at The Green School (non-refundable, $270 + $25 gratuity)")
        assert pill is None

    def test_unknown_with_org_but_org_not_in_title(self, sender, unknown_blank_on):
        item = {"child": "Unknown", "source_sender": "Green School <office@greenschool.org>"}
        pill, task = sender._v2_resolve_pill(item, "Register for Saturday Camp")
        assert pill is None


class TestUnknownFallsBackToFamilyWhenFlagOff:
    def test_unknown_renders_family_by_default(self, sender, blank_attribution_on):
        # Prereqs on, new flag OFF -> byte-identical to prior behavior.
        item = {"child_name": "Unknown", "source_sender": NO_ORG_SENDER}
        pill, task = sender._v2_resolve_pill(
            item, "Register child for Saturday Camp - All About Horses")
        assert pill == "Family"

    def test_unknown_renders_family_all_flags_off(self, sender):
        item = {"child_name": "Unknown", "source_sender": NO_ORG_SENDER}
        pill, task = sender._v2_resolve_pill(
            item, "Register child for Saturday Camp - All About Horses")
        # BLANK_ATTRIBUTION_ENABLED itself is off here -> early-return path,
        # which returns the raw value verbatim (unrelated pre-existing
        # behavior, out of scope for this fix).
        assert pill == "Unknown"


# ------------------- genuine Family/blank never regressed -------------------

class TestGenuineFamilyUnaffected:
    def test_parser_asserted_family_stays_family(self, sender, unknown_blank_on):
        item = {"child": "Family", "source_sender": NO_ORG_SENDER}
        pill, task = sender._v2_resolve_pill(item, "All-school field day")
        assert pill == "Family"

    def test_parser_asserted_both_stays_family(self, sender, unknown_blank_on):
        item = {"child": "both", "source_sender": NO_ORG_SENDER}
        pill, task = sender._v2_resolve_pill(item, "Family picnic")
        assert pill == "Family"

    def test_named_kid_pill_unaffected(self, sender, unknown_blank_on):
        item = {"child": "Chloe", "source_sender": NO_ORG_SENDER}
        pill, task = sender._v2_resolve_pill(item, "Chloe's registration")
        assert pill == "Chloe"


# ------------------- THE WIDENING: blank is the same non-answer -------------
# Pre-change this whole class asserted the OPPOSITE (blank -> 'Family' even
# with the flag on). That was the trap: the parser fix that emits "" instead
# of 'Unknown' would have disarmed the flag on exactly the rows it was
# flipped to fix. See the module docstring.

class TestBlankIsTheSameNonAnswerAsUnknown:
    @pytest.mark.parametrize("child_value", ["", "   ", None])
    def test_empty_child_renders_pill_less_when_on(
            self, sender, unknown_blank_on, child_value):
        item = {"child": child_value, "source_sender": NO_ORG_SENDER}
        pill, title = sender._v2_resolve_pill(item, "Some task with no signal")
        assert pill is None

    @pytest.mark.parametrize("child_value", ["", "   ", None])
    def test_empty_child_name_key_renders_pill_less_when_on(
            self, sender, unknown_blank_on, child_value):
        # action_items carry the kid in child_name, not child.
        item = {"child_name": child_value, "source_sender": NO_ORG_SENDER}
        pill, title = sender._v2_resolve_pill(item, "Some task with no signal")
        assert pill is None

    @pytest.mark.parametrize("child_value", ["", "   ", None, "Unknown", "unknown"])
    def test_same_input_still_family_when_flag_off(
            self, sender, blank_attribution_on, child_value):
        # The whole widening is inert while the flag is off.
        item = {"child": child_value, "source_sender": NO_ORG_SENDER}
        pill, title = sender._v2_resolve_pill(item, "Some task with no signal")
        assert pill == "Family"

    def test_widened_predicate_resolver_only(
            self, sender, unknown_blank_on):
        """UNIT SCOPE, stated honestly: this hands a dict STRAIGHT to
        _v2_resolve_pill and walks no assembly code. It pins only the
        resolver's own contract — the marker the parser writes today
        ('Unknown') and the marker the grader rubric asks it to write
        tomorrow ('') resolve identically.

        It does NOT prove the pipeline delivers a blank to this function;
        that is TestBlankSurvivesTheAssemblyPath below, which exists because
        it did not until 2026-08-03."""
        marker = sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": NO_ORG_SENDER}, "Task")[0]
        blank = sender._v2_resolve_pill(
            {"child": "", "source_sender": NO_ORG_SENDER}, "Task")[0]
        assert marker is None and blank is None
        assert marker == blank


# ------- THE PIPELINE CONTRACT: a blank must SURVIVE assembly -------------
# BLOCKER 1, verified by review 2026-08-03. The widened predicate above was
# UNREACHABLE on the real paths: three assembly sites coerced a blank child
# into the literal 'Family' BEFORE _v2_resolve_pill ran, so the resolver
# never saw a blank and the forward-compatibility claim was false as built.
#   digest_sender.py  _v2_render_needs_you_block   'child': child_name or 'Family'
#   digest_sender.py  _v2_bucket_items (actions)   aa['child'] = ... or 'Family'
#   digest_sender.py  _v2_bucket_items (coming_up) ev['child'] = ... or 'Family'
# All three now route through DigestSender._v2_blank_child_value, which drops
# the guess when UNKNOWN_LABEL_BLANK_ENABLED is on and reproduces each site's
# VERBATIM legacy expression when it is off.
#
# WHY GATED, NOT DELETED OUTRIGHT (the review recommended a plain delete; the
# differential said otherwise). Measured HEAD vs tree on the real functions
# with the flag OFF, an unconditional delete moved 336 of 79,936 cases: a
# coerced 'Family' returns early from the resolver as 'family:genuine', while
# a real blank falls into the BLANK_ATTRIBUTION abstention branch, which is
# ALREADY ON in prod. It is byte-identical only because prod currently holds
# zero blank child_name rows — and the rows that break that are exactly the
# ones the anticipated parser fix creates. Gated, the rollback holds across
# the input space instead of across a row count. The same differential now
# reports 0 diffs in 79,936 cases.

class TestBlankSurvivesTheAssemblyPath:
    """Each test names the exact function it walks. Where a test cannot reach
    the true top of the pipeline offline it says so rather than implying it."""

    def test_bucket_items_does_not_guess_family_for_a_blank_action(
            self, sender, unknown_blank_on):
        """WALKS: _v2_bucket_items, the action-normalization branch — the
        live path for every freshly-parsed action item on every digest."""
        parsed = {"action_items": [{"task": "Pay the deposit",
                                    "child_name": "",
                                    "deadline": _SOON,
                                    "source_email_id": "e1"}],
                  "events": [], "schedule_changes": [], "items_to_bring": []}
        _sc, actions, _tw, _cu = sender._v2_bucket_items(parsed)
        row = [a for a in actions if "deposit" in (a.get("task") or "")]
        assert row, "the obligation must still be in the digest"
        assert (row[0].get("child") or "") == "", (
            "assembly must not guess 'Family' onto a blank attribution")

    def test_bucket_items_keeps_the_legacy_guess_when_flag_off(self, sender):
        """The rollback half, at the assembly site itself. OFF must reproduce
        the exact prior value, or the differential is not a differential."""
        parsed = {"action_items": [{"task": "Pay the deposit",
                                    "child_name": "",
                                    "deadline": _SOON,
                                    "source_email_id": "e1b"}],
                  "events": [], "schedule_changes": [], "items_to_bring": []}
        _sc, actions, _tw, _cu = sender._v2_bucket_items(parsed)
        row = [a for a in actions if "deposit" in (a.get("task") or "")]
        assert row and row[0]["child"] == "Family"

    def test_bucket_items_does_not_guess_family_for_a_blank_coming_up_event(
            self, sender, unknown_blank_on):
        """WALKS: _v2_bucket_items, the coming_up normalization — the live
        path for every DB-loaded pending_events row main.py hands the
        renderer."""
        parsed = {"action_items": [], "events": [], "schedule_changes": [],
                  "items_to_bring": [],
                  "coming_up": [{"title": "Kindergarten orientation",
                                 "child_name": None,
                                 "start_time": _SOON,
                                 "source_email_id": "e2"}]}
        _sc, _a, this_week, coming_up = sender._v2_bucket_items(parsed)
        rows = [e for e in (list(this_week) + list(coming_up))
                if "orientation" in (e.get("title") or "")]
        assert rows, "the event must still be in the digest"
        assert (rows[0].get("child") or "") == ""

    def test_coming_up_keeps_the_legacy_guess_when_flag_off(self, sender):
        parsed = {"action_items": [], "events": [], "schedule_changes": [],
                  "items_to_bring": [],
                  "coming_up": [{"title": "Kindergarten orientation",
                                 "child_name": None,
                                 "start_time": _SOON,
                                 "source_email_id": "e2b"}]}
        _sc, _a, this_week, coming_up = sender._v2_bucket_items(parsed)
        rows = [e for e in (list(this_week) + list(coming_up))
                if "orientation" in (e.get("title") or "")]
        assert rows and rows[0]["child"] == "Family"

    @pytest.mark.parametrize("off_expr,child_name,expected", [
        # Each site's VERBATIM legacy expression, pinned. The two sites that
        # did not .strip() let a whitespace-only value through as the pill;
        # reproducing that exactly is what "OFF is byte-identical" means.
        ("legacy-no-strip", "   ", "   "),
        ("legacy-no-strip", "", "Family"),
        ("legacy-no-strip", None, "Family"),
    ])
    def test_helper_returns_the_callers_legacy_value_when_off(
            self, sender, off_expr, child_name, expected):
        from digest_sender import DigestSender as DS
        assert DS._v2_blank_child_value(
            child_name, child_name or "Family") == expected

    @pytest.mark.parametrize("child_name", ["   ", "", None])
    def test_helper_harmonizes_blanks_when_on(
            self, sender, unknown_blank_on, child_name):
        from digest_sender import DigestSender as DS
        assert DS._v2_blank_child_value(child_name, "Family") == ""

    @pytest.mark.parametrize("flag_on", [False, True])
    def test_helper_never_touches_a_real_name(self, sender, monkeypatch, flag_on):
        from digest_sender import DigestSender as DS
        if flag_on:
            monkeypatch.setenv("UNKNOWN_LABEL_BLANK_ENABLED", "1")
        assert DS._v2_blank_child_value("Julian", "Julian") == "Julian"

    def test_bucket_items_still_mirrors_a_real_kid_name(self, sender):
        """The mirror child_name -> child is the part of that site that was
        never a guess (jpkafenbaum SchoolDoc, 2026-06-12). Deleting the
        'Family' tail must not have taken the mirror with it."""
        parsed = {"action_items": [{"task": "Send white t-shirt",
                                    "child_name": "Julian",
                                    "deadline": _SOON,
                                    "source_email_id": "e3"}],
                  "events": [], "schedule_changes": [], "items_to_bring": []}
        _sc, actions, _tw, _cu = sender._v2_bucket_items(parsed)
        row = [a for a in actions if "t-shirt" in (a.get("task") or "")]
        assert row and row[0]["child"] == "Julian"

    def test_blank_action_from_bucketing_renders_pill_less_when_on(
            self, sender, unknown_blank_on):
        """THE END-TO-END CLAIM, as far as it can be driven offline:
        parsed_data -> _v2_bucket_items -> _v2_render_action_row (which calls
        _v2_resolve_pill internally). No dict is injected into the resolver.
        Pre-change this rendered a 'Family' pill with the flag ON."""
        parsed = {"action_items": [{"task": "Pay the deposit by Friday",
                                    "child_name": "",
                                    "deadline": _SOON,
                                    "source_email_id": "e4",
                                    "source_sender": NO_ORG_SENDER}],
                  "events": [], "schedule_changes": [], "items_to_bring": []}
        _sc, actions, _tw, _cu = sender._v2_bucket_items(parsed)
        row = [a for a in actions if "deposit" in (a.get("task") or "")][0]
        html = sender._v2_render_action_row(row)
        assert "Pay the deposit by Friday" in html   # obligation kept
        assert ">Family<" not in html                # guess gone

    def test_blank_action_from_bucketing_still_family_when_flag_off(
            self, sender, blank_attribution_on):
        """The rollback half of the same path. With the flag OFF the deleted
        coercion changes nothing a parent sees: the resolver's own fallback
        still produces the Family pill."""
        parsed = {"action_items": [{"task": "Pay the deposit by Friday",
                                    "child_name": "",
                                    "deadline": _SOON,
                                    "source_email_id": "e5",
                                    "source_sender": NO_ORG_SENDER}],
                  "events": [], "schedule_changes": [], "items_to_bring": []}
        _sc, actions, _tw, _cu = sender._v2_bucket_items(parsed)
        row = [a for a in actions if "deposit" in (a.get("task") or "")][0]
        html = sender._v2_render_action_row(row)
        assert ">Family<" in html

    def test_needs_you_block_does_not_guess_family(
            self, sender, unknown_blank_on):
        """WALKS: _v2_render_needs_you_block, reading a REAL action_items row
        with a NULL child_name out of the DB via get_open_decisions.

        CAVEAT, so this is not over-read: module constant NEEDS_YOU_ENABLED is
        False, so this block renders for nobody in prod today. The coercion
        was deleted here anyway because the guess is the same guess and this
        flips back on with one constant."""
        sender.db.add_action_item(
            "ny_blank", "RSVP for the class party", sender.user_id,
            deadline=None, child_name=None, source_email_id="e6")
        html = sender._v2_render_needs_you_block()
        assert "RSVP for the class party" in html
        assert ">Family<" not in html

    # -------- class-coverage follow-up, 2026-08-03: sites D, E, F, G, H -----
    # The review found the widened predicate was still unreachable on FIVE
    # more live paths: the two today-safety RE-INJECTION branches inside
    # _v2_bucket_items itself (D event / E action, a raw-SQL re-query distinct
    # from the standalone _v2_today_safety_net method below), the standalone
    # _v2_today_safety_net's own two sides (F event / G action), and the
    # completeness floor inside _generate_html_v2 (H). Each test below WALKS
    # the exact function named in its docstring; every one has an OFF sibling
    # proving the caller's verbatim legacy expression survives unchanged.

    def test_bucket_items_today_safety_event_reinjection_does_not_guess_family(
            self, sender, unknown_blank_on):
        """WALKS: _v2_bucket_items — site D, the raw-SQL TODAY-SAFETY EVENT
        RE-INJECTION branch. A pending_events row dated today that parsed_data
        never mentions at all, so this re-query is the only thing that puts
        it in the digest."""
        today_str = sender._v2_now_local().strftime('%Y-%m-%d')
        sender.db.add_pending_event(
            "cf-evt-d", "Pajama Day", today_str, child_name="",
            source_email_id="e-cfd", user_id=sender.user_id)
        parsed = {"action_items": [], "events": [], "schedule_changes": [],
                  "items_to_bring": []}
        _sc, _actions, this_week, coming_up = sender._v2_bucket_items(parsed)
        rows = [e for e in (list(this_week) + list(coming_up))
                if "Pajama Day" in (e.get("title") or "")]
        assert rows, "the event must still be in the digest"
        assert (rows[0].get("child") or "") == ""

    def test_bucket_items_today_safety_event_reinjection_keeps_legacy_guess_when_off(
            self, sender):
        today_str = sender._v2_now_local().strftime('%Y-%m-%d')
        sender.db.add_pending_event(
            "cf-evt-d-off", "Pajama Day Off", today_str, child_name="",
            source_email_id="e-cfd-off", user_id=sender.user_id)
        parsed = {"action_items": [], "events": [], "schedule_changes": [],
                  "items_to_bring": []}
        _sc, _actions, this_week, coming_up = sender._v2_bucket_items(parsed)
        rows = [e for e in (list(this_week) + list(coming_up))
                if "Pajama Day Off" in (e.get("title") or "")]
        assert rows and rows[0]["child"] == "Family"

    def test_bucket_items_today_safety_action_reinjection_does_not_guess_family(
            self, sender, unknown_blank_on):
        """WALKS: _v2_bucket_items — site E, the raw-SQL TODAY-SAFETY ACTION
        RE-INJECTION branch. An action_items row dated today that parsed_data
        never mentions at all, so this re-query is the only thing that puts
        it in the digest."""
        today_str = sender._v2_now_local().strftime('%Y-%m-%d')
        sender.db.add_action_item(
            "cf-act-e", "Sign field trip form", sender.user_id,
            deadline=today_str, child_name="", source_email_id="e-cfe")
        parsed = {"action_items": [], "events": [], "schedule_changes": [],
                  "items_to_bring": []}
        _sc, actions, _tw, _cu = sender._v2_bucket_items(parsed)
        rows = [a for a in actions if "field trip" in (a.get("task") or "")]
        assert rows, "the obligation must still be in the digest"
        assert (rows[0].get("child") or "") == ""

    def test_bucket_items_today_safety_action_reinjection_keeps_legacy_guess_when_off(
            self, sender):
        today_str = sender._v2_now_local().strftime('%Y-%m-%d')
        sender.db.add_action_item(
            "cf-act-e-off", "Sign field trip form off", sender.user_id,
            deadline=today_str, child_name="", source_email_id="e-cfe-off")
        parsed = {"action_items": [], "events": [], "schedule_changes": [],
                  "items_to_bring": []}
        _sc, actions, _tw, _cu = sender._v2_bucket_items(parsed)
        rows = [a for a in actions if "field trip form off" in (a.get("task") or "")]
        assert rows and rows[0]["child"] == "Family"

    def test_today_safety_net_event_side_does_not_guess_family(
            self, unknown_blank_on):
        """WALKS: _v2_today_safety_net directly — site F, the event side.
        Mirrors test_today_safety_net.py's FakeDB idiom (no real DB needed
        for this standalone method) with an empty rendered_lists so nothing
        is already 'seen', forcing the force-add branch."""
        from digest_sender import DigestSender

        class _FakeDB:
            def get_week_ahead_events(self, uid):
                return [{'event_id': 'x', 'title': 'Show and Tell',
                         'child_name': '', 'start_time': '2026-06-04'}]

            def get_open_action_items(self, uid):
                return []

            def get_user_children(self, uid):
                return []

        s = DigestSender.__new__(DigestSender)
        s.db = _FakeDB()
        s.user_id = 'u1'
        te, _ta, n = s._v2_today_safety_net(
            '2026-06-04', [], [], ([], [], [], [], [], [], []))
        assert n == 1
        assert te[0]['title'] == 'Show and Tell'
        assert te[0]['child'] == ''

    def test_today_safety_net_event_side_keeps_legacy_guess_when_off(self):
        from digest_sender import DigestSender

        class _FakeDB:
            def get_week_ahead_events(self, uid):
                return [{'event_id': 'x', 'title': 'Show and Tell',
                         'child_name': '', 'start_time': '2026-06-04'}]

            def get_open_action_items(self, uid):
                return []

            def get_user_children(self, uid):
                return []

        s = DigestSender.__new__(DigestSender)
        s.db = _FakeDB()
        s.user_id = 'u1'
        te, _ta, n = s._v2_today_safety_net(
            '2026-06-04', [], [], ([], [], [], [], [], [], []))
        assert n == 1
        assert te[0]['child'] == 'Family'

    def test_today_safety_net_action_side_does_not_guess_family(
            self, unknown_blank_on):
        """WALKS: _v2_today_safety_net directly — site G, the action side."""
        from digest_sender import DigestSender

        class _FakeDB:
            def get_week_ahead_events(self, uid):
                return []

            def get_open_action_items(self, uid):
                return [{'item_id': 'a1', 'task': 'Return library book',
                         'child_name': '', 'deadline': '2026-06-04', 'done': 0}]

            def get_user_children(self, uid):
                return []

        s = DigestSender.__new__(DigestSender)
        s.db = _FakeDB()
        s.user_id = 'u1'
        _te, ta, n = s._v2_today_safety_net(
            '2026-06-04', [], [], ([], [], [], [], [], [], []))
        assert n == 1
        assert ta[0]['task'] == 'Return library book'
        assert ta[0]['child'] == ''

    def test_today_safety_net_action_side_keeps_legacy_guess_when_off(self):
        from digest_sender import DigestSender

        class _FakeDB:
            def get_week_ahead_events(self, uid):
                return []

            def get_open_action_items(self, uid):
                return [{'item_id': 'a1', 'task': 'Return library book',
                         'child_name': '', 'deadline': '2026-06-04', 'done': 0}]

            def get_user_children(self, uid):
                return []

        s = DigestSender.__new__(DigestSender)
        s.db = _FakeDB()
        s.user_id = 'u1'
        _te, ta, n = s._v2_today_safety_net(
            '2026-06-04', [], [], ([], [], [], [], [], [], []))
        assert n == 1
        assert ta[0]['child'] == 'Family'

    def test_completeness_floor_does_not_guess_family_for_a_blank_schedule_change(
            self, sender, unknown_blank_on):
        """WALKS: _generate_html_v2 — site H, the COMPLETENESS FLOOR. A stored
        memory_type='schedule_change' row mirrored into parsed_data['coming_up']
        is never rendered by the normal coming_up loop (it renders in its own
        block), so the floor is the only thing that puts it on screen —
        test_kid_name_stopwords.py's 'SITE 5' pattern, reused here for the
        blank-attribution class."""
        from datetime import date as _date, timedelta as _td
        day = (_date.today() + _td(days=3)).isoformat()
        parsed = {"summary": "", "events": [], "action_items": [],
                  "items_to_bring": [], "schedule_changes": [],
                  "coming_up": [{"title": "Early Dismissal", "child_name": "",
                                 "start_time": day,
                                 "memory_type": "schedule_change",
                                 "source_email_id": "cf-h",
                                 "source_sender": NO_ORG_SENDER,
                                 "event_id": "cf-evt-h"}]}
        html = sender._generate_html_v2(parsed, email_count=1)
        assert "Early Dismissal" in html
        assert ">Family<" not in html

    def test_completeness_floor_keeps_legacy_guess_when_off(
            self, sender, blank_attribution_on):
        from datetime import date as _date, timedelta as _td
        day = (_date.today() + _td(days=3)).isoformat()
        parsed = {"summary": "", "events": [], "action_items": [],
                  "items_to_bring": [], "schedule_changes": [],
                  "coming_up": [{"title": "Early Dismissal Off", "child_name": "",
                                 "start_time": day,
                                 "memory_type": "schedule_change",
                                 "source_email_id": "cf-h-off",
                                 "source_sender": NO_ORG_SENDER,
                                 "event_id": "cf-evt-h-off"}]}
        html = sender._generate_html_v2(parsed, email_count=1)
        assert "Early Dismissal Off" in html
        assert ">Family<" in html


# ---------------- OFF is byte-identical (the rollback contract) -------------

class TestOffIsByteIdentical:
    """Every input this flag can see, resolved with the flag OFF, against the
    values the pre-change code produced. If any of these move, the one-switch
    rollback is not a rollback.

    WHAT THIS TABLE IS, stated plainly (QA review 2026-08-03): a TRIPWIRE,
    not the proof. The values below are HAND-TRANSCRIBED from the pre-change
    behaviour, so on their own they prove only that someone typed them
    consistently. The authoritative OFF-proof is the DIFFERENTIAL RUN: the
    HEAD module and the tree module imported side by side and driven across
    the same input matrix (and across the three now-deleted coercion sites),
    0 differences over the 6,172 live rows the builder replayed and 0 across
    the re-run at review time. If this table and the differential ever
    disagree, believe the differential and fix the table."""

    PRE_CHANGE = {
        # (child value) -> pill produced with BLANK_ATTRIBUTION on, flag off
        "Unknown": "Family",
        "unknown": "Family",
        "": "Family",
        None: "Family",
        "Family": "Family",
        "both": "Family",
        "Chloe": "Chloe",
    }

    @pytest.mark.parametrize("child_value", list(PRE_CHANGE))
    def test_pill_matches_pre_change_value(
            self, sender, blank_attribution_on, child_value):
        item = {"child": child_value, "source_sender": NO_ORG_SENDER}
        pill, title = sender._v2_resolve_pill(item, "Some task")
        assert pill == self.PRE_CHANGE[child_value]

    @pytest.mark.parametrize("child_value", list(PRE_CHANGE))
    def test_title_never_rewritten_when_off(
            self, sender, blank_attribution_on, child_value):
        item = {"child": child_value, "source_sender": NO_ORG_SENDER}
        pill, title = sender._v2_resolve_pill(item, "Some task")
        assert title == "Some task"

    def test_rendered_row_still_shows_family_pill_when_off(
            self, sender, blank_attribution_on):
        html = sender._v2_render_action_row({
            "task": "order duffel bag", "child": "Unknown",
            "deadline": "2026-07-06", "source_sender": NO_ORG_SENDER,
        })
        assert ">Family<" in html


# ------------------- REAL SEPTEMBER SPECIMENS (measured) --------------------

class TestSeptemberSpecimens:
    """The graded rows from the four September-simulator runs. Two of them this
    flag FIXES; two of them it deliberately does NOT, and pinning that keeps
    anyone from reading a green suite as "WRONG_KID is handled"."""

    def test_catch_all_unknown_row_goes_blank(self, sender, unknown_blank_on):
        # Grader, verbatim: "CATCH-ALL LABEL: kid='Unknown' used instead of
        # blank" / "'Unknown' is not a valid child attribution; should be
        # blank." This is the 469-of-469 live action_items bucket.
        item = {"child_name": "Unknown", "source_sender": NO_ORG_SENDER}
        pill, _ = sender._v2_resolve_pill(
            item, "Register child for Saturday Camp - All About Horses")
        assert pill is None

    def test_catch_all_family_row_goes_blank_via_demotion(
            self, sender, unknown_blank_on, monkeypatch):
        """Grader, verbatim: "CATCH-ALL LABEL: kid='Family' - should be
        blank." A stored 'Family' on plainly one-child content is demoted to
        Unknown by FAMILY_CATCH_ALL_DEMOTION and must then land pill-less,
        not loop back to a Family pill.

        NO CREDIT CLAIMED: this specimen is already handled by the
        pre-existing demotion, with this flag OFF. Pinned here so the two
        mechanisms are not confused, and so a future edit to the Unknown
        branch cannot re-Family it."""
        sender.db.add_child(sender.user_id, "Carlin", grade="7")
        sender.db.add_child(sender.user_id, "Florie", grade="4")
        item = {"child": "Family", "source_sender": NO_ORG_SENDER}
        pill, _ = sender._v2_resolve_pill(item, "Ballet class tuition due")
        assert pill is None
        monkeypatch.delenv("UNKNOWN_LABEL_BLANK_ENABLED", raising=False)
        pill_off, _ = sender._v2_resolve_pill(
            dict(item), "Ballet class tuition due")
        assert pill_off is None

    def test_adult_chess_row_keeps_its_guessed_kid_pill(
            self, sender, unknown_blank_on):
        """Grader, verbatim: "Assistant attributed the Atlantic Open [adult
        chess tournament] to Carlin with no basis in email or roster."

        THIS FLAG DOES NOT FIX THIS ROW and must not pretend to. The row
        carries a NAMED kid, so it returns before the Unknown/blank branch.
        The real fix is the family_noise kid-name immunity at
        family_filters.py:1413-1415 (22 of these rows are visible ONLY
        because a kid name was guessed onto them, which forfeits the
        family_noise exemption before the founder's own 'continentalchess'
        entry can apply). Built separately as FAMILY_NOISE_INFERRED_ELIGIBLE,
        default OFF, shadow-logged first — it CAN drop a real obligation."""
        item = {"child": "Carlin", "_attribution_evidence": "inferred",
                "source_sender": "Continental Chess <info@continentalchess.com>"}
        pill, _ = sender._v2_resolve_pill(item, "Atlantic Open")
        assert pill == "Carlin"

    def test_college_bfa_row_keeps_its_guessed_kid_pill(
            self, sender, unknown_blank_on):
        """Grader, verbatim: "Attributed to Florie (4th grade) - a college BFA
        application is not relevant to a 4th grader." Same class as the chess
        row: a named-kid pill, untouched here by construction."""
        item = {"child": "Florie", "_attribution_evidence": "inferred",
                "source_sender": "Ailey Extension <info@alvinailey.org>"}
        pill, _ = sender._v2_resolve_pill(
            item, "Ailey/Fordham BFA application deadline")
        assert pill == "Florie"


# --------------- must-not-regress: no obligation is ever lost ---------------

class TestNoObligationLost:
    """The cardinal rule. This flag removes a PILL, never a ROW. Losing a real
    obligation is far worse than showing an extra one."""

    def test_row_still_renders_with_its_task_text(self, sender, unknown_blank_on):
        html = sender._v2_render_action_row({
            "task": "Register child for Saturday Camp - All About Horses",
            "child": "Unknown", "deadline": "2026-07-06",
            "source_sender": NO_ORG_SENDER,
        })
        assert "Register child for Saturday Camp" in html
        assert ">Family<" not in html

    def test_blank_child_row_still_renders_with_its_task_text(
            self, sender, unknown_blank_on):
        html = sender._v2_render_action_row({
            "task": "Pay the deposit by Friday", "child": "",
            "deadline": "2026-07-06", "source_sender": NO_ORG_SENDER,
        })
        assert "Pay the deposit by Friday" in html
        assert ">Family<" not in html

    def test_event_row_survives_pill_less(self, sender, unknown_blank_on):
        html = sender._v2_render_event_row({
            "title": "Kindergarten orientation", "child": "Unknown",
            "date": "2026-09-08", "source_sender": NO_ORG_SENDER,
        })
        assert "Kindergarten orientation" in html

    def test_title_is_not_rewritten_by_this_flag(self, sender, unknown_blank_on):
        # UNKNOWN_PILLLESS_ENFORCED is off here, so nothing forces an org into
        # the title. The flag's only effect is the pill.
        item = {"child": "Unknown", "source_sender": NO_ORG_SENDER}
        pill, title = sender._v2_resolve_pill(item, "Some task")
        assert pill is None and title == "Some task"

    @pytest.mark.parametrize("child_value", ["Unknown", "", None])
    def test_item_dict_is_not_mutated(self, sender, unknown_blank_on, child_value):
        item = {"child": child_value, "source_sender": NO_ORG_SENDER}
        before = dict(item)
        sender._v2_resolve_pill(item, "Some task")
        assert item == before

    def test_named_kid_is_never_widened_or_dropped(self, sender, unknown_blank_on):
        # Founder policy: never widen a specific kid name to Family/Unknown.
        for name in ("Chloe", "Carlin", "Florie", "Jack"):
            pill, _ = sender._v2_resolve_pill(
                {"child": name, "source_sender": NO_ORG_SENDER}, f"{name}'s thing")
            assert pill == name


# --------------------- THE LIVE PRODUCTION FLAG MATRIX ----------------------
# BLOCKER 3, QA review 2026-08-03. Every other class here runs with
# UNKNOWN_PILLLESS_ENFORCED and PILL_EVIDENCE_BAR DELETED from the env by the
# autouse fixture — but both are ON in prod, so the suite was pinning a flag
# matrix no customer is on. This class pins the matrix that actually ships:
#
#   PROGRAM_PREFIX_ENABLED      ON
#   BLANK_ATTRIBUTION_ENABLED   ON
#   UNKNOWN_PILLLESS_ENFORCED   ON
#   PILL_EVIDENCE_BAR           ON
#   ENROLLMENT_PILL_ENABLED     ON
#   FAMILY_CATCH_ALL_DEMOTION   ON  (default-ON kill switch)
#   ADULT_GUESS_UNLABEL         OFF (its OFF is what keeps PILL_EVIDENCE_BAR
#                                    un-retired — see
#                                    digest_sender._pill_evidence_bar_retired)
#
# UNKNOWN_LABEL_BLANK_ENABLED is the only thing toggled inside the class, so
# each pair below is exactly what the founder's flip would and would not move.

@pytest.fixture
def prod_flag_matrix(monkeypatch):
    for f in ("PROGRAM_PREFIX_ENABLED", "BLANK_ATTRIBUTION_ENABLED",
              "UNKNOWN_PILLLESS_ENFORCED", "PILL_EVIDENCE_BAR",
              "ENROLLMENT_PILL_ENABLED", "FAMILY_CATCH_ALL_DEMOTION"):
        monkeypatch.setenv(f, "1")
    monkeypatch.delenv("ADULT_GUESS_UNLABEL", raising=False)


class TestUnderLiveProdFlagMatrix:

    def test_matrix_is_what_we_think_it_is(self, prod_flag_matrix):
        """Guard the guard: if a chain changes so one of these no longer
        resolves ON, every assertion below silently starts testing something
        else. Assert the EFFECTIVE state, not the env strings."""
        import digest_sender as ds
        from judge_consumer import adult_guess_unlabel_enabled
        assert ds._program_prefix_enabled() is True
        assert ds._blank_attribution_enabled() is True
        assert ds._unknown_pillless_enforced() is True
        assert ds._pill_evidence_bar_enabled() is True
        assert ds._enrollment_pill_enabled() is True
        assert ds._family_catch_all_render_enabled() is True
        assert bool(adult_guess_unlabel_enabled()) is False
        assert ds._pill_evidence_bar_retired() is False

    @pytest.mark.parametrize("child_value", ["Unknown", "unknown", "", None])
    def test_prod_matrix_flag_off_keeps_todays_family_pill(
            self, sender, prod_flag_matrix, monkeypatch, child_value):
        monkeypatch.delenv("UNKNOWN_LABEL_BLANK_ENABLED", raising=False)
        pill, _ = sender._v2_resolve_pill(
            {"child": child_value, "source_sender": NO_ORG_SENDER}, "Some task")
        assert pill == "Family"

    @pytest.mark.parametrize("child_value", ["Unknown", "unknown", "", None])
    def test_prod_matrix_flag_on_goes_pill_less(
            self, sender, prod_flag_matrix, monkeypatch, child_value):
        monkeypatch.setenv("UNKNOWN_LABEL_BLANK_ENABLED", "1")
        pill, _ = sender._v2_resolve_pill(
            {"child": child_value, "source_sender": NO_ORG_SENDER}, "Some task")
        assert pill is None

    @pytest.mark.parametrize("child_value", ["Unknown", ""])
    def test_prod_matrix_org_sender_is_pill_less_either_way(
            self, sender, prod_flag_matrix, monkeypatch, child_value):
        """With UNKNOWN_PILLLESS_ENFORCED on (prod), an org-bearing sender
        already goes pill-less via the org-forced-title path. This flag's
        blast radius is the NO-ORG residual, not this bucket. Pinned so
        nobody credits the flip for rows it never touched."""
        item = {"child": child_value,
                "source_sender": "Green School <office@greenschool.org>"}
        monkeypatch.delenv("UNKNOWN_LABEL_BLANK_ENABLED", raising=False)
        off, _ = sender._v2_resolve_pill(dict(item), "Register for Saturday Camp")
        monkeypatch.setenv("UNKNOWN_LABEL_BLANK_ENABLED", "1")
        on, _ = sender._v2_resolve_pill(dict(item), "Register for Saturday Camp")
        assert off is None and on is None

    def test_prod_matrix_named_kid_survives_the_evidence_bar_question(
            self, sender, prod_flag_matrix, monkeypatch):
        """PILL_EVIDENCE_BAR is ON in prod, so an 'inferred' named pill is
        already demoted there — independent of this flag. Asserted as a pair
        so the two mechanisms stay distinguishable."""
        item = {"child": "Carlin", "_attribution_evidence": "named_in_source",
                "source_sender": NO_ORG_SENDER}
        monkeypatch.setenv("UNKNOWN_LABEL_BLANK_ENABLED", "1")
        pill, _ = sender._v2_resolve_pill(dict(item), "Atlantic Open")
        assert pill == "Carlin"

    def test_prod_matrix_genuine_family_never_moves(
            self, sender, prod_flag_matrix, monkeypatch):
        monkeypatch.setenv("UNKNOWN_LABEL_BLANK_ENABLED", "1")
        for v in ("Family", "both"):
            pill, _ = sender._v2_resolve_pill(
                {"child": v, "source_sender": NO_ORG_SENDER},
                "All-school field day")
            assert pill == "Family"

    def test_prod_matrix_blank_survives_bucketing_end_to_end(
            self, sender, prod_flag_matrix, monkeypatch):
        """The whole change, under the flags customers are actually on:
        assembly stops guessing and the flip reaches the row.

        Bucketing is re-run per flag state on purpose — the guess now lives
        behind the same switch as the pill, so a single bucketing pass would
        test one half against the other's assembly."""
        def _row():
            parsed = {"action_items": [{"task": "Pay the deposit by Friday",
                                        "child_name": "",
                                        "deadline": _SOON,
                                        "source_email_id": "e7",
                                        "source_sender": NO_ORG_SENDER}],
                      "events": [], "schedule_changes": [],
                      "items_to_bring": []}
            _sc, actions, _tw, _cu = sender._v2_bucket_items(parsed)
            return [a for a in actions if "deposit" in (a.get("task") or "")][0]

        monkeypatch.delenv("UNKNOWN_LABEL_BLANK_ENABLED", raising=False)
        html_off = sender._v2_render_action_row(dict(_row()))
        monkeypatch.setenv("UNKNOWN_LABEL_BLANK_ENABLED", "1")
        row = _row()
        html_on = sender._v2_render_action_row(dict(row))

        assert ">Family<" in html_off
        assert ">Family<" not in html_on
        assert "Pay the deposit by Friday" in html_off
        assert "Pay the deposit by Friday" in html_on


# ------------------------- the fail direction -------------------------------

class TestFailDirection:
    def test_flag_is_inert_without_its_parent(self, sender, monkeypatch):
        """Registry chain made honest 2026-08-03: this flag is positionally
        nested behind BLANK_ATTRIBUTION_ENABLED (early return), so setting it
        alone changes nothing. /admin/flags now says so too."""
        monkeypatch.setenv("UNKNOWN_LABEL_BLANK_ENABLED", "1")
        item = {"child": "Unknown", "source_sender": NO_ORG_SENDER}
        pill, _ = sender._v2_resolve_pill(item, "Some task")
        assert pill == "Unknown"  # pre-branch early return, verbatim raw

    def test_registry_declares_the_real_parent(self):
        import web_server
        row = [f for f in web_server._KNOWN_FLAGS
               if f[0] == 'UNKNOWN_LABEL_BLANK_ENABLED']
        assert row, "flag must stay registered in _KNOWN_FLAGS"
        assert row[0][1] == 'bool'
        assert row[0][2] == 'BLANK_ATTRIBUTION_ENABLED'

    @pytest.mark.parametrize("val", ["0", "false", "no", "off", "", "maybe"])
    def test_non_truthy_values_do_not_arm_it(self, monkeypatch, val):
        from digest_sender import _unknown_label_blank_enabled
        monkeypatch.setenv("UNKNOWN_LABEL_BLANK_ENABLED", val)
        assert _unknown_label_blank_enabled() is False
