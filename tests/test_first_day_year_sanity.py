"""First-day year-plausibility guard (FIRST_DAY_YEAR_SANITY_ENABLED).

BUG (P1, manual QA 2026-08-13/14): synthesized "First day of X" events
carried the WRONG YEAR — real prod rows: "First day of dance" 2027-06-10,
"First day of tennis" 2027-05-26, "First day of science" 2027-06-08,
"Carroll ISD: First day" 2027-05-19 — all 9-10 months out, minted from
August-2026 emails. ("First day of golf" 2026-08-31, 17 days out, was
correct — the control.)

ROOT CAUSE, pinned in the characterization tests below:
`date_reader._build_date` resolves a BARE month/day against the email's
date with a [anchor-31d, anchor+334d] window — a month/day more than 31
days in the past rolls to anchor.year+1, landing up to ~11 months forward.
`first_session.find_first_sessions` consumes that blindly, so an August
email whose text says "classes begin June 10" (a stale/recap reference)
mints a first-day event dated NEXT June.

THE FIX (date_sanity.apply_first_day_year_guard, wired in claude_parser
step 6e.5): a first-day/first-session/classes-begin titled EVENT dated more
than ~9 months (FIRST_DAY_MAX_FORWARD_DAYS=274) past its source email's
date is re-anchored to the year-earlier twin when that twin lands in the
forward window (a model explicit-year slip), and NULLED otherwise (the
roll's own signature — ambiguous, never guessed). The item ALWAYS survives.
Events whose own text names the stamped year explicitly are exempt. Flag
default OFF, read at call time, OFF byte-identical (pinned below).
"""
import copy
import datetime

import pytest

import date_reader
import date_sanity
import first_session as fs
from date_sanity import (
    FIRST_DAY_MAX_FORWARD_DAYS,
    apply_first_day_year_guard,
    is_first_day_title,
    reanchor_first_day_date,
)

AUG_ANCHOR = datetime.date(2026, 8, 10)


@pytest.fixture(autouse=True)
def _flag_on(monkeypatch):
    """Every test runs with the guard ON except the explicit OFF tests,
    which clear it themselves."""
    monkeypatch.setenv("FIRST_DAY_YEAR_SANITY_ENABLED", "1")


# ---------------------------------------------------------------------------
# 1. Characterization — the bug, reproduced at the producer (unfixed there
#    on purpose: the year roll is correct for school-calendar references,
#    so the guard lives downstream at the sanity layer).
# ---------------------------------------------------------------------------

def test_bare_monthday_in_recent_past_rolls_to_next_year():
    # "June 10" seen in an August-2026 email: 2026-06-10 is 61 days past,
    # outside _build_date's 31-day back-window, so it rolls to 2027.
    assert date_reader.to_iso("June 10", anchor=AUG_ANCHOR) == "2027-06-10"


def test_first_session_producer_mints_ten_months_out():
    hits = fs.find_first_sessions(
        "Dance classes begin June 10 at our new studio.", anchor=AUG_ANCHOR)
    assert len(hits) == 1
    assert hits[0]["date"] == "2027-06-10"  # the prod "First day of dance" row
    got = datetime.date(2027, 6, 10)
    assert (got - AUG_ANCHOR).days > FIRST_DAY_MAX_FORWARD_DAYS


def test_forward_date_still_resolves_same_year():
    # The control: a genuinely-announced fall start stays in 2026.
    assert date_reader.to_iso("September 8", anchor=AUG_ANCHOR) == "2026-09-08"
    hits = fs.find_first_sessions(
        "Fall ballet classes begin September 8.", anchor=AUG_ANCHOR)
    assert len(hits) == 1
    assert hits[0]["date"] == "2026-09-08"


# ---------------------------------------------------------------------------
# 2. reanchor_first_day_date — the decision rule
# ---------------------------------------------------------------------------

def test_within_window_is_left_alone():
    # "First day of golf" 2026-08-31 (17 days out) — the correct prod row.
    assert reanchor_first_day_date("2026-08-31", datetime.date(2026, 8, 14)) is None


def test_roll_signature_is_nulled():
    # 2027-06-10 from an Aug-2026 anchor: year-earlier twin 2026-06-10 is
    # PAST — ambiguous (recap vs next-year announcement) — so null.
    assert reanchor_first_day_date("2027-06-10", AUG_ANCHOR) == (None, "nulled")


def test_model_year_slip_is_reanchored():
    # 2027-09-08 from an Aug-2026 anchor: year-earlier twin 2026-09-08 is
    # 29 days FORWARD — the only plausible reading — re-anchor.
    assert reanchor_first_day_date("2027-09-08", AUG_ANCHOR) == (
        "2026-09-08", "reanchored")


def test_reanchor_preserves_time_suffix():
    assert reanchor_first_day_date("2027-09-08 09:00", AUG_ANCHOR) == (
        "2026-09-08 09:00", "reanchored")


def test_missing_or_unparseable_date_is_left_alone():
    assert reanchor_first_day_date(None, AUG_ANCHOR) is None
    assert reanchor_first_day_date("", AUG_ANCHOR) is None
    assert reanchor_first_day_date("sometime in June", AUG_ANCHOR) is None


def test_feb29_with_no_twin_is_nulled():
    # 2028-02-29 from a 2027 anchor: 2027-02-29 doesn't exist -> nulled.
    assert reanchor_first_day_date(
        "2028-02-29", datetime.date(2027, 4, 1)) == (None, "nulled")


# ---------------------------------------------------------------------------
# 3. is_first_day_title — scope of the guard
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("title", [
    "First day of dance",
    "First day of tennis",
    "Carroll ISD: First day",
    "First Day of Camp Vega",
    "First ballet class",
    "NYC Elite: First session",
    "Dance classes begin",
    "Season opener",
    "Opening day",
])
def test_first_day_titles_match(title):
    assert is_first_day_title(title) is True


@pytest.mark.parametrize("title", [
    "First grade orientation",
    "First aid training",
    "First-come first-served pizza night",
    "Soccer practice",
    "Book fair",
    "School calendar: last day of school",
    "",
    None,
])
def test_non_first_day_titles_do_not_match(title):
    assert is_first_day_title(title) is False


# ---------------------------------------------------------------------------
# 4. apply_first_day_year_guard — end to end on event dicts
# ---------------------------------------------------------------------------

def _dance_event(**over):
    ev = {
        "title": "First day of dance",
        "date": "2027-06-10",
        "child": "Lucie",
        "gmail_id": "g-dance",
        "source_email_id": "g-dance",
        "description": "Dance classes begin June 10 at our new studio",
    }
    ev.update(over)
    return ev


def test_guard_nulls_the_prod_shape_and_keeps_the_item():
    events = [_dance_event()]
    touched = apply_first_day_year_guard(
        events, anchors={"g-dance": AUG_ANCHOR})
    assert len(events) == 1                      # never dropped
    assert events[0]["date"] is None             # date nulled, not guessed
    assert events[0]["_first_day_year_sanity"] == "nulled"
    assert touched == [events[0]]


def test_guard_reanchors_a_model_year_slip():
    events = [_dance_event(date="2027-09-08",
                           description="classes begin September 8")]
    apply_first_day_year_guard(events, anchors={"g-dance": AUG_ANCHOR})
    assert events[0]["date"] == "2026-09-08"
    assert events[0]["_first_day_year_sanity"] == "reanchored"


def test_guard_reanchors_start_time_with_its_own_suffix():
    events = [_dance_event(date="2027-09-08",
                           start_time="2027-09-08 09:00",
                           description="classes begin September 8")]
    apply_first_day_year_guard(events, anchors={"g-dance": AUG_ANCHOR})
    assert events[0]["date"] == "2026-09-08"
    assert events[0]["start_time"] == "2026-09-08 09:00"


def test_explicit_year_in_text_is_exempt():
    # A real early announcement names the year — never touch it.
    events = [_dance_event(
        description="First day of dance is June 10, 2027 — save the date")]
    touched = apply_first_day_year_guard(
        events, anchors={"g-dance": AUG_ANCHOR})
    assert touched == []
    assert events[0]["date"] == "2027-06-10"


def test_non_first_day_far_future_event_is_untouched():
    # School-calendar dates genuinely live ~10 months out.
    events = [{"title": "Last day of school", "date": "2027-06-10",
               "gmail_id": "g-cal"}]
    touched = apply_first_day_year_guard(events, anchors={"g-cal": AUG_ANCHOR})
    assert touched == []
    assert events[0]["date"] == "2027-06-10"


def test_within_window_first_day_event_is_untouched():
    events = [{"title": "First day of golf", "date": "2026-08-31",
               "gmail_id": "g-golf"}]
    touched = apply_first_day_year_guard(
        events, anchors={"g-golf": datetime.date(2026, 8, 14)})
    assert touched == []
    assert events[0]["date"] == "2026-08-31"


def test_default_anchor_is_used_when_email_unmapped():
    events = [_dance_event(gmail_id="unmapped", source_email_id="unmapped")]
    apply_first_day_year_guard(events, anchors={},
                               default_anchor=AUG_ANCHOR)
    assert events[0]["date"] is None


def test_guard_never_raises_on_junk(monkeypatch):
    # Fail-open: junk rows are skipped, nothing dropped.
    events = ["not-a-dict", None, {"title": None}, {"title": "First day",
                                                    "date": 12345}]
    touched = apply_first_day_year_guard(events,
                                         default_anchor=AUG_ANCHOR)
    assert touched == []
    assert len(events) == 4


# ---------------------------------------------------------------------------
# 5. Flag OFF = byte-identical (the one-flip rollback pin)
# ---------------------------------------------------------------------------

def test_flag_off_is_byte_identical(monkeypatch):
    monkeypatch.delenv("FIRST_DAY_YEAR_SANITY_ENABLED", raising=False)
    events = [_dance_event(),
              _dance_event(date="2027-09-08"),
              {"title": "Last day of school", "date": "2027-06-10"}]
    before = copy.deepcopy(events)
    touched = apply_first_day_year_guard(
        events, anchors={"g-dance": AUG_ANCHOR},
        default_anchor=AUG_ANCHOR)
    assert touched == []
    assert events == before


def test_flag_garbage_value_stays_off(monkeypatch):
    monkeypatch.setenv("FIRST_DAY_YEAR_SANITY_ENABLED", "garbage")
    events = [_dance_event()]
    before = copy.deepcopy(events)
    assert apply_first_day_year_guard(
        events, anchors={"g-dance": AUG_ANCHOR}) == []
    assert events == before


def test_flag_read_at_call_time(monkeypatch):
    monkeypatch.delenv("FIRST_DAY_YEAR_SANITY_ENABLED", raising=False)
    assert date_sanity.first_day_year_sanity_enabled() is False
    monkeypatch.setenv("FIRST_DAY_YEAR_SANITY_ENABLED", "1")
    assert date_sanity.first_day_year_sanity_enabled() is True


# ---------------------------------------------------------------------------
# 6. Through the real producer: mark_first_sessions mints the bad row, the
#    guard repairs it — the full prod chain of tonight's QA finding.
# ---------------------------------------------------------------------------

def test_full_chain_mint_then_guard(monkeypatch):
    monkeypatch.setenv("FIRST_SESSION_MARKING", "1")
    from claude_parser import mark_first_sessions
    email = {
        "id": "g-dance",
        "subject": "Studio news",
        "body": "Dance classes begin June 10 at our new studio.",
        "date": "Mon, 10 Aug 2026 09:00:00 -0400",
        "sender": "Starz Dance <hello@starzdance.com>",
    }
    all_results = {"events": []}
    minted = mark_first_sessions(all_results, [email])
    assert len(minted) == 1
    # (mint_title's activity+noun form; the "First day of dance" prod rows
    # came from bodies whose sentence carried no session noun.)
    assert minted[0]["title"] == "First dance class"
    assert is_first_day_title(minted[0]["title"])
    assert minted[0]["date"] == "2027-06-10"     # the bug, as minted
    touched = apply_first_day_year_guard(
        all_results["events"], anchors={"g-dance": AUG_ANCHOR})
    assert len(touched) == 1
    assert all_results["events"][0]["date"] is None   # repaired: nulled
    assert len(all_results["events"]) == 1            # never dropped
