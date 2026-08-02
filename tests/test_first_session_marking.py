"""FIRST-SESSION marking, generalised off the camp mechanism.

Founder requirement (September class audit, 2026-07-29): "always mark the
first class of each program". Parents plan a first day differently from week
six: new building, new teacher, forms, arrive early.

MEASURED FAILURE this fixes (founder's real Sept-2025 corpus, run 2026-07-29,
`first_session` class = 0%):

  * NYC Elite gymnastics, first session 2025-10-01 -> NO event at all
    (event_on_date=False, marked_as_first=False)  => EXTRACTED_NONE
  * New York Empire, first session 2025-09-23 -> an event, but nothing said
    it was the FIRST one (event_on_date=True, marked_as_first=False)
    => EXTRACTED_PARTIAL

Both corpus shapes are pinned below as fixtures and graded through the audit
harness's own scorer (september_class_audit.score_email_class), so these
tests fail the same way the corpus run did if the fix regresses.

The render half is pinned too: a marker nobody sees is not a fix (mistakes
ledger M1). test_render_* drives the CANONICAL digest render path
(_v2_bucket_items -> _v2_render_sorted_rows, and _generate_html_v2 for the
whole email) and asserts on the rendered BYTES.
"""
import datetime
import re
import uuid

import pytest
import pytz

import first_session as fs
import september_class_audit as sca
from claude_parser import mark_first_sessions
from digest_sender import DigestSender


NY = pytz.timezone("America/New_York")


@pytest.fixture(autouse=True)
def _flag_on(monkeypatch):
    """Every test in this file runs with the flag ON except the explicit
    flag-OFF test, which clears it itself."""
    monkeypatch.setenv("FIRST_SESSION_MARKING", "1")


# ---------------------------------------------------------------------------
# 1. Detection — across ballet / baseball / gymnastics / music phrasings
# ---------------------------------------------------------------------------

ANCHOR = datetime.date(2025, 9, 15)   # a Monday


@pytest.mark.parametrize("text,expected", [
    # ballet
    ("Our first ballet class is Wednesday, October 1.", "2025-10-01"),
    ("Fall ballet classes begin October 1 at the studio.", "2025-10-01"),
    # baseball
    ("The fall baseball season starts September 23.", "2025-09-23"),
    ("Baseball: our first game is Tuesday, September 23 at 5pm.", "2025-09-23"),
    ("Season opener is Saturday, September 27.", "2025-09-27"),
    # gymnastics
    ("Gymnastics classes begin Wednesday, October 1 at our new gym.",
     "2025-10-01"),
    ("Starting October 1, our gymnastics classes meet Wednesdays.",
     "2025-10-01"),
    # music
    ("Piano lessons resume September 8.", "2025-09-08"),
    ("Our first orchestra rehearsal will be held on 9/23.", "2025-09-23"),
    # generic / relative
    ("The first practice is Monday.", "2025-09-15"),
    ("Soccer practice kicks off Thursday, September 18.", "2025-09-18"),
])
def test_detects_first_session_across_activities(text, expected):
    hits = fs.find_first_sessions(text, anchor=ANCHOR)
    assert hits, f"no first-session signal in {text!r}"
    assert hits[0]["date"][:10] == expected


@pytest.mark.parametrize("text", [
    # A MID-season session must never be marked first (no over-marking).
    "This week's gymnastics class is Thursday, October 16.",
    "Practice on October 15 at 4pm as usual.",
    "Reminder: ballet class meets Wednesday, October 22.",
    "Week 4 of the season is September 30.",
    # Admin dates that merely sit near program words.
    "Registration for fall classes begins October 1.",
    "Sign-ups for the season open September 5.",
    "Tuition for fall classes is due October 1.",
    "The first payment is due October 1.",
    # "first ..." phrases that are not sessions at all.
    "First come, first served - doors open October 3.",
    "First grade picnic on October 3.",
    "Please return the first aid form by October 3.",
    # Open house is not a program start.
    "Open house for the fall program on October 4.",
    # A start announcement with NO date is never guessed into one.
    "Fall classes begin soon - watch this space!",
])
def test_does_not_over_mark(text):
    assert fs.find_first_sessions(text, anchor=ANCHOR) == []


def test_title_marks_first_session():
    assert fs.title_marks_first_session("First ballet class")
    assert fs.title_marks_first_session("First Day of Camp Ramapo")
    assert fs.title_marks_first_session("Season opener")
    assert not fs.title_marks_first_session("Ballet class")
    assert not fs.title_marks_first_session("First grade picnic")
    assert not fs.title_marks_first_session("")


def test_mint_title_shapes():
    assert fs.mint_title(activity="ballet", noun="class") == "First ballet class"
    assert fs.mint_title(activity="soccer") == "First day of soccer"
    assert (fs.mint_title(org="New York Empire", noun="practice")
            == "New York Empire: First practice")
    assert fs.mint_title(org="New York Empire") == "New York Empire: First day"
    assert fs.mint_title(noun="class") == "First class"
    assert fs.mint_title() == ""


def test_org_label_refuses_generic_and_bare_senders():
    assert fs.org_label("NYC Elite Gymnastics <info@nycelite.com>") == \
        "NYC Elite Gymnastics"
    assert fs.org_label("no-reply@nycelite.com") == ""
    assert fs.org_label("noreply <noreply@nycelite.com>") == ""
    assert fs.org_label("") == ""


# ---------------------------------------------------------------------------
# 2. The two REAL corpus cases, graded by the audit harness's own scorer
# ---------------------------------------------------------------------------

# CORPUS CASE A — NYC Elite gymnastics, first session 2025-10-01. The corpus
# run produced NO event at all for this date.
ELITE_SENDER = "NYC Elite Gymnastics <info@nycelitegymnastics.com>"
ELITE_EMAIL = {
    "id": "gmail-elite-1",
    "subject": "Fall gymnastics classes begin next week",
    "sender": ELITE_SENDER,
    "date": "Mon, 22 Sep 2025 09:00:00 -0400",
    "body": (
        "Hi families,\n\n"
        "We can't wait to see everyone back in the gym. Fall gymnastics "
        "classes begin Wednesday, October 1.\n\n"
        "Please arrive 10 minutes early on the first day so we can check "
        "everyone in. Hair up, no jewelry.\n\n"
        "NYC Elite Gymnastics"
    ),
}

# CORPUS CASE B — New York Empire, first session 2025-09-23. The corpus run
# DID produce an event on the date, but nothing marked it as the first one.
EMPIRE_SENDER = "New York Empire <team@nyempire.com>"
EMPIRE_EMAIL = {
    "id": "gmail-empire-1",
    "subject": "Fall season information",
    "sender": EMPIRE_SENDER,
    "date": "Wed, 17 Sep 2025 18:00:00 -0400",
    "body": (
        "Fall season information for all players.\n\n"
        "The fall season starts Tuesday, September 23 at 5:00pm at the "
        "field house.\n\n"
        "Bring water and cleats.\n"
    ),
}


def _score(email, results, first_session_date):
    """Grade this email through the September audit harness's own scorer."""
    gid = email["id"]
    extracted = {
        "events": [e for e in results.get("events", [])
                   if (e.get("gmail_id") or e.get("source_email_id")) == gid],
        "action_items": [], "schedule_changes": [], "items_to_bring": [],
        "kid_profile_signals": [],
    }
    return sca.score_email_class(
        "first_session", {"first_session_date": first_session_date},
        extracted, True)


def test_corpus_case_a_gymnastics_no_event_gets_minted():
    """NYC Elite 2025-10-01 — was EXTRACTED_NONE (no event at all)."""
    results = {"events": [], "action_items": []}
    before = _score(ELITE_EMAIL, results, "2025-10-01")
    assert before["verdict"] == "EXTRACTED_NONE"

    added = mark_first_sessions(results, [ELITE_EMAIL])

    assert len(added) == 1
    ev = added[0]
    assert ev["date"][:10] == "2025-10-01"
    assert ev["title"] == "First gymnastics class"
    assert ev["memory_type"] == "milestone"

    after = _score(ELITE_EMAIL, results, "2025-10-01")
    assert after["verdict"] == "EXTRACTED_FULL"
    assert after["detail"]["event_on_date"] is True
    assert after["detail"]["marked_as_first"] is True


def test_corpus_case_b_empire_existing_event_gets_marked():
    """New York Empire 2025-09-23 — was EXTRACTED_PARTIAL (event, no mark)."""
    results = {
        "events": [{
            "title": "Fall season information",
            "date": "2025-09-23 17:00",
            "child": "Family",
            "gmail_id": EMPIRE_EMAIL["id"],
            "source_sender": EMPIRE_SENDER,
            "memory_type": "durable",
            "activity_type": "sports",
        }],
        "action_items": [],
    }
    before = _score(EMPIRE_EMAIL, results, "2025-09-23")
    assert before["verdict"] == "EXTRACTED_PARTIAL"
    assert before["detail"]["marked_as_first"] is False

    minted = mark_first_sessions(results, [EMPIRE_EMAIL])

    # Marked in place, not duplicated.
    assert minted == []
    assert len(results["events"]) == 1
    ev = results["events"][0]
    assert ev["memory_type"] == "milestone"
    assert "First" in ev["title"]
    assert ev["_first_session"] == "marked"
    assert ev["_first_session_original_title"] == "Fall season information"

    after = _score(EMPIRE_EMAIL, results, "2025-09-23")
    assert after["verdict"] == "EXTRACTED_FULL"
    assert after["detail"]["marked_as_first"] is True


def test_mid_season_email_marks_nothing():
    """A routine mid-season reminder must not gain a first-session marker."""
    email = {
        "id": "gmail-mid-1",
        "subject": "Class reminder",
        "sender": ELITE_SENDER,
        "date": "Mon, 13 Oct 2025 09:00:00 -0400",
        "body": ("Reminder: this week's gymnastics class is Thursday, "
                 "October 16 at 4pm."),
    }
    results = {"events": [{
        "title": "Gymnastics class",
        "date": "2025-10-16 16:00",
        "child": "Family",
        "gmail_id": email["id"],
        "source_sender": ELITE_SENDER,
        "memory_type": "durable",
    }], "action_items": []}

    assert mark_first_sessions(results, [email]) == []
    ev = results["events"][0]
    assert ev["title"] == "Gymnastics class"
    assert ev["memory_type"] == "durable"
    assert "_first_session" not in ev


def test_marked_event_keeps_the_sources_own_wording_as_subtitle():
    results = {
        "events": [{
            "title": "Fall season information",
            "date": "2025-09-23 17:00",
            "child": "Family",
            "gmail_id": EMPIRE_EMAIL["id"],
            "source_sender": EMPIRE_SENDER,
            "memory_type": "durable",
        }],
        "action_items": [],
    }
    mark_first_sessions(results, [EMPIRE_EMAIL])
    assert results["events"][0]["description"] == "Fall season information"


def test_abstains_when_two_same_day_events_come_from_one_email():
    """We cannot tell WHICH Oct 1 event is the first session, and retitling
    the wrong one would erase a real happening. Neither mark nor mint."""
    results = {"events": [
        {"title": "Parent orientation", "date": "2025-10-01 18:00",
         "child": "Family", "gmail_id": ELITE_EMAIL["id"],
         "memory_type": "durable"},
        {"title": "Facility tour", "date": "2025-10-01 19:00",
         "child": "Family", "gmail_id": ELITE_EMAIL["id"],
         "memory_type": "durable"},
    ], "action_items": []}

    assert mark_first_sessions(results, [ELITE_EMAIL]) == []
    assert len(results["events"]) == 2
    assert [e["title"] for e in results["events"]] == [
        "Parent orientation", "Facility tour"]
    assert all(e["memory_type"] == "durable" for e in results["events"])


def test_no_kid_guess_when_email_events_disagree():
    email = dict(ELITE_EMAIL, id="gmail-elite-2")
    results = {"events": [
        {"title": "A", "date": "2025-09-24", "child": "Jack",
         "gmail_id": email["id"]},
        {"title": "B", "date": "2025-09-25", "child": "Lucie",
         "gmail_id": email["id"]},
    ], "action_items": []}
    added = mark_first_sessions(results, [email])
    assert len(added) == 1
    assert added[0]["child"] == "Unknown"


def test_single_kid_on_the_email_is_inherited():
    email = dict(ELITE_EMAIL, id="gmail-elite-3")
    results = {"events": [
        {"title": "A", "date": "2025-09-24", "child": "Jack",
         "gmail_id": email["id"], "activity_type": "sports"},
    ], "action_items": []}
    added = mark_first_sessions(results, [email])
    assert len(added) == 1
    assert added[0]["child"] == "Jack"
    assert added[0]["activity_type"] == "sports"


# ---------------------------------------------------------------------------
# 2b. 2026-08 fleet audit fixes — real July mail scored `first_session` at
#     11% (7/66). The two corpus cases above are prose ("the season starts
#     X"); these nine are the CONFIRMATION/REGISTRATION-ANNOUNCEMENT style
#     that made up the rest of the misses: "Registration open", "Sign up
#     for", "Reserved for", "Enrollment approved", welcome/confirmation
#     emails for a new enrollment, and program-name-as-subject with the
#     date in the body. Subjects are the REAL failing subject lines from
#     the audit; bodies are synthetic (no DB/API access from this
#     worktree) but built in the same register: confirmation/registration
#     language plus a clearly stated start date, matching what the
#     audit's own AI demand-pass independently read out of the real mail.
#
#     NOT covered here on purpose: "ForeTees - Tennis/Golf Event
#     Registration Notification" (2026-08-11). A bare "scheduled
#     for"/"confirmed for" cue with no program noun and no admin-resolved
#     marker would also match one-off, non-recurring notices ("Your
#     parent-teacher conference is scheduled for August 11") that are not
#     a first session of anything. Left abstaining — wrong info is worse
#     than missing info.
# ---------------------------------------------------------------------------

def _mint(email):
    results = {"events": [], "action_items": []}
    added = mark_first_sessions(results, [email])
    assert len(added) == 1, f"expected exactly one mint, got {added}"
    return added[0]


def test_registration_open_admin_resolved_clause_syla_lacrosse():
    """'SYLA - Registration open for fall lacrosse clinics - early bird
    registration' -- season starts 2026-09-13. The admin clause
    ('registration is open') and the program clause ('clinics ...
    beginning') are comma-joined into ONE sentence, exactly the shape a
    plain all-or-nothing veto would have blocked."""
    email = {
        "id": "gmail-syla-1",
        "subject": ("SYLA - Registration open for fall lacrosse clinics - "
                    "early bird registration"),
        "sender": "SYLA Lacrosse <info@syla.org>",
        "date": "Mon, 03 Aug 2026 09:00:00 -0400",
        "body": ("Early bird pricing ends August 15. Registration is open "
                 "for our Fall Lacrosse Clinics, beginning Sunday, "
                 "September 13, 2026."),
    }
    ev = _mint(email)
    assert ev["date"][:10] == "2026-09-13"
    assert "First" in ev["title"]


def test_camp_noun_southampton_soccer_camp():
    """'Southampton Soccer Camp 2026 - Preseason Camp coming up!' -- starts
    2026-08-17. 'camp'/'camps' were missing from the PROGRAM noun set."""
    email = {
        "id": "gmail-southampton-1",
        "subject": "Southampton Soccer Camp 2026 - Preseason Camp coming up!",
        "sender": "Southampton Soccer Camp <info@southamptonsoccer.com>",
        "date": "Mon, 03 Aug 2026 09:00:00 -0400",
        "body": ("Get ready for another great summer! Our Preseason Camp "
                 "begins Monday, August 17, 2026, at the Southampton "
                 "fields."),
    }
    ev = _mint(email)
    assert ev["date"][:10] == "2026-08-17"
    assert ev["title"] == "First day of soccer"


def test_sign_up_admin_resolved_august_camps():
    """'Sign up for one of our August Camps!' -- starts 2026-08-17. Exercises
    both the camp noun AND the admin-resolved sign-up exception together."""
    email = {
        "id": "gmail-augustcamps-1",
        "subject": "Sign up for one of our August Camps!",
        "sender": "Camp Wildwood <info@campwildwood.com>",
        "date": "Mon, 03 Aug 2026 09:00:00 -0400",
        "body": ("Sign-up is now open for our August Camps, which begin "
                 "Monday, August 17, 2026."),
    }
    ev = _mint(email)
    assert ev["date"][:10] == "2026-08-17"
    assert "First" in ev["title"]


def test_welcome_confirmation_rocket_club_math():
    """'Welcome to Rocket Club Math!' -- starts 2026-09-06. Enrollment
    confirmation language ('enrollment is confirmed') chained with the
    real class noun in one comma-joined sentence."""
    email = {
        "id": "gmail-rocket-1",
        "subject": "Welcome to Rocket Club Math!",
        "sender": "Rocket Club Math <hello@rocketclubmath.com>",
        "date": "Mon, 24 Aug 2026 09:00:00 -0400",
        "body": ("Welcome to Rocket Club Math! Your enrollment is "
                 "confirmed, and classes begin Sunday, September 6, "
                 "2026."),
    }
    ev = _mint(email)
    assert ev["date"][:10] == "2026-09-06"
    assert "First" in ev["title"]


def test_back_to_school_open_house_marks_first_day_not_the_open_house():
    """'Back To School Open House!' -- starts 2026-09-14. The open house
    ITSELF must never be marked (existing safety, _OPENING_RE excludes
    'open house' on purpose) -- only the separate 'first day of school'
    sentence in the body should produce a hit."""
    email = {
        "id": "gmail-openhouse-1",
        "subject": "Back To School Open House!",
        "sender": "PS 101 <office@ps101.org>",
        "date": "Mon, 07 Sep 2026 09:00:00 -0400",
        "body": ("Please join us for our Back to School Open House this "
                 "Thursday. The first day of school for all students is "
                 "Monday, September 14, 2026."),
    }
    hits = fs.find_first_sessions(f"{email['subject']}\n{email['body']}")
    assert len(hits) == 1, hits  # not two -- the open house itself abstains
    assert hits[0]["date"][:10] == "2026-09-14"
    ev = _mint(email)
    assert ev["date"][:10] == "2026-09-14"


def test_camp_noun_oakwood_kinder_camp():
    """'A message from Oakwood School about Kinder Camp on Mon 8/3' --
    starts 2026-08-03."""
    email = {
        "id": "gmail-oakwood-1",
        "subject": "A message from Oakwood School about Kinder Camp on Mon 8/3",
        "sender": "Oakwood School <office@oakwoodschool.org>",
        "date": "Mon, 20 Jul 2026 09:00:00 -0400",
        "body": ("We're excited to welcome your child to Kinder Camp! "
                 "Kinder Camp begins Monday, August 3, 2026 at 9:00 am."),
    }
    ev = _mint(email)
    assert ev["date"][:10] == "2026-08-03"


def test_active_enrollment_approved_admin_resolved():
    """'Active Enrollment Approved' -- starts 2026-09-05. 'approved' is a
    different resolved-marker word than 'confirmed'/'open', proving the
    exception isn't overfit to one literal string."""
    email = {
        "id": "gmail-enroll-1",
        "subject": "Active Enrollment Approved",
        "sender": "Fall Robotics League <info@fallrobotics.org>",
        "date": "Mon, 24 Aug 2026 09:00:00 -0400",
        "body": ("Great news! Your child's enrollment for Fall Robotics "
                 "is approved, and classes begin Saturday, September 5, "
                 "2026."),
    }
    ev = _mint(email)
    assert ev["date"][:10] == "2026-09-05"


def test_reserved_for_name_learn_to_read_hebrew():
    """'Set of services Learn to Read Hebrew have been reserved for Devon'
    -- starts 2026-10-18. No generic program noun anywhere in the text --
    only the new 'reserved for <Name>' frame can find this one."""
    email = {
        "id": "gmail-hebrew-1",
        "subject": ("Set of services Learn to Read Hebrew have been "
                    "reserved for Devon"),
        "sender": "Torah Tots Hebrew Learning <info@torahtots.org>",
        "date": "Mon, 05 Oct 2026 09:00:00 -0400",
        "body": ("A set of services for Learn to Read Hebrew have been "
                 "reserved for Devon, beginning Sunday, October 18, "
                 "2026."),
    }
    ev = _mint(email)
    assert ev["date"][:10] == "2026-10-18"


def test_camp_noun_karl_anthony_towns_basketball_camp():
    """Real subject has emoji on both ends -- '(basketball camp emoji)KARL-
    ANTHONY TOWNS YOUTH BASKETBALL CAMP INFORMATION(emoji)' -- starts
    2026-08-02. Confirms the emoji-laden subject doesn't break sentence
    scoping or the camp noun match."""
    email = {
        "id": "gmail-kat-1",
        "subject": ("\U0001F3C0KARL-ANTHONY TOWNS YOUTH BASKETBALL CAMP "
                    "INFORMATION\U0001F3C0"),
        "sender": "KAT Youth Basketball Camp <info@katcamp.com>",
        "date": "Mon, 20 Jul 2026 09:00:00 -0400",
        "body": ("We can't wait to see your camper this summer! Camp "
                 "begins Sunday, August 2, 2026 at 9:00 am."),
    }
    ev = _mint(email)
    assert ev["date"][:10] == "2026-08-02"
    assert ev["title"] == "First day of basketball"


# ---------------------------------------------------------------------------
# 2c. Precision regression guards for the 2026-08 widening — the resolved-
#     admin-cue exception and the wider noun set must not leak on cases
#     that were correctly vetoed before.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    # Real veto convention preserved: no resolved marker before the
    # program noun -> still reads as a registration date.
    "Registration for fall classes begins October 1.",
    "Enrollment for the after-school program begins October 1.",
    # A resolved admin cue mixed with an UNRESOLVED one in the same lead
    # must still veto -- one clean clause doesn't excuse another.
    "Tuition is due, but registration is open for camp beginning October 1.",
    # 'reserved for' generic/administrative usage, not a person's name --
    # the Title-Case requirement on the captured word is doing real work.
    "Your spot on the waitlist is reserved for 48 hours.",
    "This discount is reserved for early registrants until August 1.",
    # Open house stays excluded even with the wider noun/verb set.
    "Open house for the fall program on October 4.",
    # review-phasein CONFIRMED FALSE POSITIVE (direct repro, pre-fix these
    # minted the registration-open date as the program's first session):
    # a BEGINS-FIRST cue ("beginning September 1") whose verb precedes the
    # program noun, combined with a resolved admin cue ("registration is
    # open"), let the date that precedes the noun -- REGISTRATION's own
    # date -- bind to the program instead. September 1 is when
    # registration opens, not when Fall Clinics / swim classes start.
    "Registration is open beginning September 1 for Fall Clinics.",
    "Registration is open beginning September 1 for our swim classes.",
])
def test_widened_patterns_do_not_leak_on_admin_dates(text):
    assert fs.find_first_sessions(text, anchor=ANCHOR) == []


def test_begins_first_resolved_lift_still_anchors_correctly_on_the_noun():
    """Companion positive case to the false-positive fix above: when the
    date genuinely follows the program noun instead of preceding it, the
    begins-first + resolved-cue combination still fires correctly. Proves
    the fix is a directional correction, not a new blanket veto on
    begins-first + resolved cues."""
    hits = fs.find_first_sessions(
        "Registration is open for our Fall Lacrosse Clinics, beginning "
        "September 13.", anchor=ANCHOR)
    assert hits and hits[0]["date"][:10] == "2025-09-13"


def test_begins_first_with_no_admin_cue_still_anchors_on_the_verb():
    """The ordinary begins-first case with no admin cue at all must keep
    anchoring on the verb (not the noun) -- this is the shape of an
    existing passing case (test_detects_first_session_across_activities)
    re-asserted directly against the reviewer's discriminator so a future
    change to ref_start can't silently regress it."""
    hits = fs.find_first_sessions(
        "Starting October 1, our gymnastics classes meet Wednesdays.",
        anchor=ANCHOR)
    assert hits and hits[0]["date"][:10] == "2025-10-01"


def test_camp_widening_does_not_reach_generic_camp_mentions_without_a_date():
    # No date at all -- never guessed, regardless of noun/verb coverage.
    assert fs.find_first_sessions(
        "Camp begins soon -- more details to follow!", anchor=ANCHOR) == []


# ---------------------------------------------------------------------------
# 3. Camp is PINNED — the mechanism this generalises must not change
# ---------------------------------------------------------------------------

def test_camp_first_day_event_is_left_byte_identical():
    """A camp email whose camp path already minted 'First Day of Camp' is
    skipped whole: same title, same memory_type, no extra event."""
    camp_email = {
        "id": "gmail-camp-1",
        "subject": "Camp Ramapo summer information",
        "sender": "Ramapo Country Day Camp <office@ramapocamp.com>",
        "date": "Mon, 01 Jun 2026 09:00:00 -0400",
        "body": ("First Day of Camp: Monday, June 29\n"
                 "Last Day of Camp: Friday, August 7\n"
                 "Camp sessions begin June 29."),
    }
    camp_event = {
        "title": "First Day of Camp",
        "date": "2026-06-29",
        "child": "Jack",
        "gmail_id": camp_email["id"],
        "source_sender": camp_email["sender"],
        "activity_type": "camp",
        "memory_type": "durable",
        "_recovered_from": "camp_guide",
    }
    results = {"events": [dict(camp_event)], "action_items": []}
    snapshot = dict(results["events"][0])

    assert mark_first_sessions(results, [camp_email]) == []
    assert len(results["events"]) == 1
    assert results["events"][0] == snapshot


def test_camp_first_last_day_extractor_unchanged():
    """The camp title-mint helper this pass generalises still behaves the
    same (guard against an accidental shared-regex edit)."""
    from claude_parser import _extract_camp_first_last_day
    out = _extract_camp_first_last_day(
        "First Day of Camp: Monday, June 29\n"
        "Last Day of Camp: Friday, August 7\n", year=2026)
    assert {(o["title"], o["date"]) for o in out} == {
        ("First Day of Camp", "2026-06-29"),
        ("Last Day of Camp", "2026-08-07"),
    }


# ---------------------------------------------------------------------------
# 4. The flag
# ---------------------------------------------------------------------------

def test_flag_off_is_a_no_op(monkeypatch):
    monkeypatch.delenv("FIRST_SESSION_MARKING", raising=False)
    results = {"events": [], "action_items": []}
    assert mark_first_sessions(results, [ELITE_EMAIL]) == []
    assert results["events"] == []


def test_pass_is_fail_open_on_garbage_input():
    # Never raises into the pipeline.
    assert mark_first_sessions({"events": []}, [{"id": None}]) == []
    assert mark_first_sessions({}, None) == []


# ---------------------------------------------------------------------------
# 5. RENDER — the parent must SEE it (mistakes ledger M1)
# ---------------------------------------------------------------------------

RENDER_TODAY = "2025-10-01"


def _sender_obj(db=None, uid=None):
    s = DigestSender(None, "https://dailynest.io", db, user_id=uid)
    s._v2_local_now_cache = NY.localize(
        datetime.datetime(2025, 10, 1, 7, 0))
    return s


def _row_titles(html):
    out = []
    for m in re.findall(r'letter-spacing:-0\.1px;">(.*?)</div>', html):
        out.append(re.sub(r"<[^>]+>", "", m))
    return out


@pytest.fixture
def render_db(temp_db):
    uid = temp_db.create_user(f"fs-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Alix")
    temp_db.update_user(uid, timezone="America/New_York")
    return temp_db, uid


def test_render_shows_the_first_session_in_the_row(render_db):
    """CANONICAL render path: the minted event's marker reaches the bytes."""
    db, uid = render_db
    results = {"events": [], "action_items": []}
    mark_first_sessions(results, [ELITE_EMAIL])
    assert results["events"], "nothing minted - see corpus case A"

    s = _sender_obj(db, uid)
    _sc, actions, this_week, _cu = s._v2_bucket_items(results)
    today_events = [e for e in this_week
                    if (e.get("date") or "")[:10] == RENDER_TODAY]
    assert today_events, "minted first session did not survive bucketing"
    s._v2_active_section_label = "today"
    html = s._v2_render_sorted_rows([], today_events)
    s._v2_active_section_label = None

    assert "First gymnastics class" in html
    assert any("First" in t for t in _row_titles(html)), _row_titles(html)
    assert "—" not in html and "&mdash;" not in html


def test_render_full_digest_contains_the_marker(render_db):
    """Whole-email build (_generate_html_v2), not just one row."""
    db, uid = render_db
    results = {"events": [], "action_items": [], "schedule_changes": [],
               "items_to_bring": []}
    mark_first_sessions(results, [ELITE_EMAIL])

    s = _sender_obj(db, uid)
    html = s._generate_html_v2(results, email_count=1)
    assert "First gymnastics class" in html, html[:2000]


def test_render_marked_event_shows_first_not_the_old_title(render_db):
    """Corpus case B through the render path: the row reads as a FIRST."""
    db, uid = render_db
    results = {
        "events": [{
            "title": "Fall season information",
            "date": "2025-10-01 17:00",
            "child": "Family",
            "event_id": "ev-empire",
            "gmail_id": EMPIRE_EMAIL["id"],
            "source_sender": EMPIRE_SENDER,
            "memory_type": "durable",
            "activity_type": "sports",
        }],
        "action_items": [],
    }
    email = dict(EMPIRE_EMAIL,
                 body="The fall season starts Wednesday, October 1 at 5:00pm.")
    mark_first_sessions(results, [email])

    s = _sender_obj(db, uid)
    _sc, _actions, this_week, _cu = s._v2_bucket_items(results)
    today = [e for e in this_week if (e.get("date") or "")[:10] == RENDER_TODAY]
    s._v2_active_section_label = "today"
    html = s._v2_render_sorted_rows([], today)
    s._v2_active_section_label = None

    titles = _row_titles(html)
    assert any("First" in t for t in titles), titles
    assert not any(t.strip() == "Fall season information" for t in titles), titles
