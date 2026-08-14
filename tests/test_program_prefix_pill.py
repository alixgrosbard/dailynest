"""CHANGE 1 (PROGRAM_PREFIX_ENABLED) + CHANGE 2 (BLANK_ATTRIBUTION_ENABLED).

CHANGE 1: one helper (_v2_prefix_program) prefixes the sender's org/program
name onto event AND action titles ("order duffel bag" ->
"Camp Wildwood: order duffel bag") so a parent with kids across programs can
tell rows apart. Subsumes the legacy camp + promo prefix helpers; when the flag
is OFF it reproduces them at the event-row site and is a true no-op elsewhere.

CHANGE 2: one resolver (_v2_resolve_pill) returns kid | 'Family' | None. An
Unknown/blank attribution goes pill-less ONLY when the program name is already
in the title (so the org carries the 'who'); otherwise it falls back to the
Family pill so a row is never an orphan. Gated behind CHANGE 1; dark by default.
"""

import shutil
import tempfile
from unittest.mock import MagicMock

import pytest

from database import Database
from digest_sender import DigestSender

CAMP_SENDER = "Camp Wildwood <camp@campwildwood.org>"
BULK_SENDER = "noreply@campwildwood.org"
PROMO_TITLE = "Classes for 9 Months & Up This Summer! \U0001F60E"
PROMO_SENDER = "Elite Gymnastics <hello@elitegymnasticsny.com>"


@pytest.fixture
def sender():
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/progpfx_test.db")
    uid = db.create_user("progpfx@example.com", "g-progpfx", "Prog User")
    s = DigestSender(gmail_client=MagicMock(), base_url="http://localhost:5000",
                     database=db, user_id=uid)
    yield s
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("PROGRAM_PREFIX_ENABLED", "1")


@pytest.fixture
def both_on(monkeypatch):
    monkeypatch.setenv("PROGRAM_PREFIX_ENABLED", "1")
    monkeypatch.setenv("BLANK_ATTRIBUTION_ENABLED", "1")


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    monkeypatch.delenv("PROGRAM_PREFIX_ENABLED", raising=False)
    monkeypatch.delenv("BLANK_ATTRIBUTION_ENABLED", raising=False)


# --------------------------------------------------------------------------
# CHANGE 1 — _v2_prefix_program helper
# --------------------------------------------------------------------------
class TestPrefixProgramHelper:
    def test_action_gets_program_prefix(self, sender, on):
        item = {"task": "order duffel bag", "source_sender": CAMP_SENDER}
        out = sender._v2_prefix_program("order duffel bag", "order duffel bag",
                                        item, kid="Unknown",
                                        off_passthrough=True)
        assert out == "Camp Wildwood: order duffel bag"

    def test_no_double_prefix_when_org_in_title(self, sender, on):
        item = {"source_sender": CAMP_SENDER}
        out = sender._v2_prefix_program("Camp Wildwood Picnic",
                                        "Camp Wildwood Picnic", item,
                                        off_passthrough=True)
        assert out == "Camp Wildwood Picnic"

    def test_does_not_prefix_org_a_onto_a_title_that_names_org_b(self, sender, on):
        # Becky 2026-08-14: Temple Sholom bulletin listed North Mianus's
        # first day. Prefixing the sender made Oliver's school look like
        # Temple Sholom.
        item = {"source_sender": "Temple Sholom <connect@templesholom.org>"}
        title = "First Day of School, North Mianus School (1st Grade)"
        out = sender._v2_prefix_program(title, title, item,
                                        off_passthrough=True)
        assert out == title
        assert not out.startswith("Temple Sholom:")

    def test_generic_first_day_still_gets_sender_prefix(self, sender, on):
        item = {"source_sender": "Temple Sholom <connect@templesholom.org>"}
        title = "First Day of School"
        out = sender._v2_prefix_program(title, title, item,
                                        off_passthrough=True)
        assert out == "Temple Sholom: First Day of School"

    def test_bulk_sender_no_prefix(self, sender, on):
        item = {"source_sender": BULK_SENDER}
        out = sender._v2_prefix_program("order duffel bag", "order duffel bag",
                                        item, off_passthrough=True)
        assert out == "order duffel bag"

    def test_bare_address_no_prefix(self, sender, on):
        item = {"source_sender": "camp@campwildwood.org"}
        out = sender._v2_prefix_program("order duffel bag", "order duffel bag",
                                        item, off_passthrough=True)
        assert out == "order duffel bag"

    def test_flag_off_action_passthrough_unchanged(self, sender):
        # Flag OFF + off_passthrough (action/subject site) = byte-identical.
        item = {"source_sender": CAMP_SENDER}
        out = sender._v2_prefix_program("order duffel bag", "order duffel bag",
                                        item, off_passthrough=True)
        assert out == "order duffel bag"

    def test_flag_off_event_site_reproduces_legacy_promo(self, sender):
        # Flag OFF + event site = legacy promo/camp prefix still applies.
        clean = DigestSender._v2_sanitize_title(PROMO_TITLE)
        item = {"source_sender": PROMO_SENDER}
        out = sender._v2_prefix_program(clean, PROMO_TITLE, item,
                                        kid="Family", off_passthrough=False)
        assert out == "Elite Gymnastics: Classes for 9 Months & Up This Summer"


# --------------------------------------------------------------------------
# CHANGE 1 — row + subject integration
# --------------------------------------------------------------------------
class TestPrefixProgramRender:
    def test_action_row_carries_program_prefix_when_on(self, sender, on):
        html = sender._v2_render_action_row({
            "task": "order duffel bag",
            "child": "Unknown",
            "deadline": "2026-07-06",
            "source_sender": CAMP_SENDER,
        })
        assert "Camp Wildwood: order duffel bag" in html

    def test_action_row_no_prefix_when_off(self, sender):
        html = sender._v2_render_action_row({
            "task": "order duffel bag",
            "child": "Jack",
            "deadline": "2026-07-06",
            "source_sender": CAMP_SENDER,
        })
        assert "Camp Wildwood:" not in html
        assert "order duffel bag" in html

    def test_event_row_off_keeps_legacy_promo_prefix(self, sender):
        # Existing production behavior (flag OFF default) is preserved.
        html = sender._v2_render_event_row({
            "title": PROMO_TITLE,
            "child": "Family",
            "date": "2026-07-06",
            "source_sender": PROMO_SENDER,
        })
        assert "Elite Gymnastics: Classes for 9 Months &amp; Up This Summer" in html


# --------------------------------------------------------------------------
# CHANGE 2 — _v2_resolve_pill resolver
# --------------------------------------------------------------------------
class TestResolvePill:
    # _v2_resolve_pill now returns (pill, title). These legacy assertions check
    # the pill only ([0]); the returned title is exercised in TestUnknownPillless.
    def test_confident_kid(self, sender, both_on):
        assert sender._v2_resolve_pill(
            {"child": "Jack", "source_sender": CAMP_SENDER},
            "Camp Wildwood: order duffel bag")[0] == "Jack"

    def test_genuine_family(self, sender, both_on):
        assert sender._v2_resolve_pill(
            {"child": "Family", "source_sender": CAMP_SENDER},
            "Camp Wildwood: picnic")[0] == "Family"

    def test_unknown_with_program_in_title_is_pill_less(self, sender, both_on):
        assert sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": CAMP_SENDER},
            "Camp Wildwood: order duffel bag")[0] is None

    def test_unknown_without_program_falls_back_to_family(self, sender, both_on):
        # No derivable org from a bulk sender -> never an orphan (2b OFF).
        assert sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": BULK_SENDER},
            "order duffel bag")[0] == "Family"

    def test_unknown_org_not_in_title_falls_back_to_family(self, sender, both_on):
        # Org derivable but absent from the title -> Family, not pill-less
        # (2b OFF — this is the byte-identical CHANGE-2 fallback).
        assert sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": CAMP_SENDER},
            "order duffel bag")[0] == "Family"

    def test_flag_off_returns_child_or_family(self, sender):
        # Byte-identical to the prior `child or 'Family'`.
        assert sender._v2_resolve_pill(
            {"child": "Jack"}, "anything")[0] == "Jack"
        assert sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": CAMP_SENDER},
            "Camp Wildwood: x")[0] == "Unknown"
        assert sender._v2_resolve_pill({}, "x")[0] == "Family"

    def test_flag_off_returns_title_unchanged(self, sender):
        # The tuple's title is the caller's title, untouched, when flags are
        # off. The OFF path returns `child or 'Family'` verbatim — 'Unknown'
        # stays 'Unknown' (it only becomes pill-less/Family under CHANGE 2).
        assert sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": CAMP_SENDER},
            "order duffel bag") == ("Unknown", "order duffel bag")
        assert sender._v2_resolve_pill(
            {}, "order duffel bag") == ("Family", "order duffel bag")

    def test_blank_attribution_off_when_program_prefix_off(self, sender,
                                                           monkeypatch):
        # CHANGE 2 is gated behind CHANGE 1: setting only BLANK does nothing.
        monkeypatch.setenv("BLANK_ATTRIBUTION_ENABLED", "1")
        assert sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": CAMP_SENDER},
            "Camp Wildwood: x")[0] == "Unknown"

    # CASE 3 (2026-07-08): action_items rows carry the kid in child_name, not
    # child. Reading only `child` treated a registered kid as Unknown, dropping
    # the pill and letting the org promote into the title/attribution slot
    # (heather.n.soffer's 'New York Empire Baseball' item, real kid 'Charles').
    def test_child_name_fallback_when_child_absent(self, sender, both_on):
        assert sender._v2_resolve_pill(
            {"child_name": "Charles", "source_sender": CAMP_SENDER},
            "Complete pre-camp forms")[0] == "Charles"

    def test_child_name_fallback_flag_off(self, sender):
        # Flag OFF path also honors child_name (byte-identical `child or
        # child_name or Family`).
        assert sender._v2_resolve_pill(
            {"child_name": "Charles"}, "anything")[0] == "Charles"

    def test_child_wins_over_child_name(self, sender, both_on):
        # When both are present, `child` (the render-normalized field) wins.
        assert sender._v2_resolve_pill(
            {"child": "Luca", "child_name": "Charles"}, "x")[0] == "Luca"


class TestResolvePillRender:
    def test_event_row_pill_less_when_unknown_and_program_in_title(
            self, sender, both_on):
        html = sender._v2_render_event_row({
            "title": "order duffel bag",
            "child": "Unknown",
            "date": "2026-07-06",
            "source_sender": CAMP_SENDER,
        })
        # CHANGE 1 prefixed the org -> CHANGE 2 drops the pill (no orphan,
        # no kid pill span).
        assert "Camp Wildwood: order duffel bag" in html
        assert "border-radius:100px" not in html

    def test_event_row_family_pill_when_unknown_no_org(self, sender, both_on):
        html = sender._v2_render_event_row({
            "title": "order duffel bag",
            "child": "Unknown",
            "date": "2026-07-06",
            "source_sender": BULK_SENDER,
        })
        assert "border-radius:100px" in html  # Family pill rendered
        assert ">Family<" in html

    # CASE 3 render integration — the Empire Baseball shape: a real kid stored
    # only in child_name. The pill must be the kid, and the org must NOT be
    # promoted into the title (org-prefix only fires for Family/Unknown).
    EMPIRE_SENDER = "New York Empire Baseball <empire@newyorkempirebaseball.ccsend.com>"

    def test_action_row_child_name_renders_kid_pill_not_pill_less(self, sender, both_on):
        # The prod defect: with both flags ON, the org was in the title, so the
        # pill resolver (reading only `child`, which was blank) went pill-less
        # and the org stood in for the 'who'. With child_name honored, the row
        # gets the KID pill — the org in the title is fine (CHANGE 1), what's
        # not fine is the kid being dropped.
        html = sender._v2_render_action_row({
            "task": "Complete mandatory pre-camp forms and pay any balance due",
            "child_name": "Charles",
            "deadline": "2026-08-01",
            "source_sender": self.EMPIRE_SENDER,
        })
        assert ">Charles<" in html           # kid pill rendered, not pill-less
        assert "border-radius:100px" in html  # a pill span exists

    def test_event_row_child_name_renders_kid_pill(self, sender, both_on):
        html = sender._v2_render_event_row({
            "title": "Fall Travel Baseball Season Begins",
            "child_name": "Eddie",
            "date": "2026-08-01",
            "source_sender": self.EMPIRE_SENDER,
        })
        assert ">Eddie<" in html


@pytest.fixture
def all_on(monkeypatch):
    # CHANGE 2b requires all three flags: PROGRAM_PREFIX (1) + BLANK (2) +
    # UNKNOWN_PILLLESS_ENFORCED (2b).
    monkeypatch.setenv("PROGRAM_PREFIX_ENABLED", "1")
    monkeypatch.setenv("BLANK_ATTRIBUTION_ENABLED", "1")
    monkeypatch.setenv("UNKNOWN_PILLLESS_ENFORCED", "1")


@pytest.fixture(autouse=True)
def _clear_pillless_flag(monkeypatch):
    monkeypatch.delenv("UNKNOWN_PILLLESS_ENFORCED", raising=False)


# --------------------------------------------------------------------------
# CHANGE 2b — UNKNOWN_PILLLESS_ENFORCED: finish the blank-attribution rule.
# 'Family' stops being the dumping ground. A pill is a claim: a defensible kid
# name, or nothing. Unknown + no-program-in-title now FORCES the org into the
# title + goes pill-less, instead of falling back to a Family pill.
# --------------------------------------------------------------------------
class TestUnknownPillless:
    def test_unknown_org_in_title_stays_pill_less(self, sender, all_on):
        # Unchanged from CHANGE 2: org already in the title -> pill-less, title
        # untouched.
        pill, title = sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": CAMP_SENDER},
            "Camp Wildwood: order duffel bag")
        assert pill is None
        assert title == "Camp Wildwood: order duffel bag"

    def test_unknown_org_not_in_title_forces_prefix_and_pill_less(
            self, sender, all_on):
        # THE FIX: org derivable, absent from the title. Force the org in + go
        # pill-less (was: Family fallback).
        pill, title = sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": CAMP_SENDER},
            "order duffel bag")
        assert pill is None
        assert title == "Camp Wildwood: order duffel bag"

    def test_double_prefix_guard_title_untouched(self, sender, all_on):
        # The org distinctive token ('Wildwood') is already present -> the
        # prefix machinery declines to double-prefix; still pill-less, title
        # unchanged.
        pill, title = sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": CAMP_SENDER},
            "Wildwood picnic Saturday")
        assert pill is None
        assert title == "Wildwood picnic Saturday"

    def test_parser_asserted_family_still_gets_family_pill(self, sender, all_on):
        for kid in ("Family", "both"):
            pill, title = sender._v2_resolve_pill(
                {"child": kid, "source_sender": CAMP_SENDER},
                "Camp Wildwood: all-camp picnic")
            assert pill == "Family"
            assert title == "Camp Wildwood: all-camp picnic"

    def test_no_org_extractable_keeps_family_residual(self, sender, all_on):
        # Bulk/bare sender yields no org -> a row with no kid AND no org is a
        # true orphan; keep the Family fallback for this narrow residual bucket.
        pill, title = sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": BULK_SENDER},
            "order duffel bag")
        assert pill == "Family"
        assert title == "order duffel bag"

    def test_flag_2b_off_is_family_fallback(self, sender, both_on):
        # 2b OFF (only CHANGE 1 + 2): Unknown + org-not-in-title falls back to
        # Family, byte-identical to the prior CHANGE-2 render — NOT pill-less.
        pill, title = sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": CAMP_SENDER},
            "order duffel bag")
        assert pill == "Family"
        assert title == "order duffel bag"

    def test_blank_off_everything_byte_identical(self, sender, monkeypatch):
        # BLANK off (2b env set, but CHANGE 2 off) -> legacy `child or Family`,
        # title untouched. 2b is dead behind CHANGE 2 which is dead behind
        # CHANGE 1.
        monkeypatch.setenv("UNKNOWN_PILLLESS_ENFORCED", "1")
        # neither PROGRAM_PREFIX nor BLANK set -> legacy `child or Family`,
        # 'Unknown' verbatim, title untouched.
        assert sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": CAMP_SENDER},
            "order duffel bag") == ("Unknown", "order duffel bag")

    def test_force_param_forces_2b_without_env(self, sender, both_on):
        # &force_unknown_pillless=1 sets sender._force_unknown_pillless, which
        # forces 2b ON for one render WITHOUT the env var. (both_on = CHANGE 1 +
        # CHANGE 2 on, UNKNOWN_PILLLESS_ENFORCED env unset.)
        sender._force_unknown_pillless = True
        pill, title = sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": CAMP_SENDER},
            "order duffel bag")
        assert pill is None
        assert title == "Camp Wildwood: order duffel bag"

    def test_force_param_still_dead_when_blank_off(self, sender):
        # The force param cannot resurrect 2b when its prerequisite (BLANK/
        # CHANGE 1) is off — fail-safe. No flags set -> legacy OFF path, which
        # returns `child or Family` verbatim ('Unknown'), title untouched.
        sender._force_unknown_pillless = True
        assert sender._v2_resolve_pill(
            {"child": "Unknown", "source_sender": CAMP_SENDER},
            "order duffel bag") == ("Unknown", "order duffel bag")

    def test_event_row_forces_org_and_drops_pill(self, sender, all_on):
        # Render integration: the forced title lands in the row HTML and no pill
        # span is rendered.
        html = sender._v2_render_event_row({
            "title": "order duffel bag",
            "child": "Unknown",
            "date": "2026-07-06",
            "source_sender": CAMP_SENDER,
        })
        assert "Camp Wildwood: order duffel bag" in html
        assert "border-radius:100px" not in html  # no pill span

    def test_action_row_forces_org_and_drops_pill(self, sender, all_on):
        html = sender._v2_render_action_row({
            "task": "order duffel bag",
            "child": "Unknown",
            "deadline": "2026-07-06",
            "source_sender": CAMP_SENDER,
        })
        assert "Camp Wildwood: order duffel bag" in html
        assert "border-radius:100px" not in html

    def test_no_org_residual_still_shows_family_pill_in_render(
            self, sender, all_on):
        html = sender._v2_render_event_row({
            "title": "order duffel bag",
            "child": "Unknown",
            "date": "2026-07-06",
            "source_sender": BULK_SENDER,
        })
        assert "border-radius:100px" in html
        assert ">Family<" in html


def test_generic_orgtype_words_in_title_do_not_suppress_prefix(monkeypatch):
    """2026-06-28 Ramapo: 'Ramapo Country Day Camp' never prefixed because the
    no-double-prefix guard counted the generic words 'Camp'/'Day' as the org
    already being present. Only the distinctive token 'Ramapo' should count."""
    monkeypatch.setenv('PROGRAM_PREFIX_ENABLED', '1')
    from digest_sender import DigestSender
    ds = DigestSender.__new__(DigestSender)
    item = {'source_sender': 'Ramapo Country Day Camp <office@ramapocamp.com>'}
    for title in ('Water Day (Week 3)', 'Camp Closed (July 4th observed)',
                  'Send child to camp on the first day with a Ziploc bag'):
        out = ds._v2_prefix_program(title, title, item, off_passthrough=False)
        assert out == f'Ramapo Country Day Camp: {title}', title
    # but a title that DOES carry the distinctive token is not double-prefixed
    t2 = 'Set up the Ramapo Communication Portal app'
    assert ds._v2_prefix_program(t2, t2, item, off_passthrough=False) == t2
