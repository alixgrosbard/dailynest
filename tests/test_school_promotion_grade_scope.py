"""Same-school sibling tie-breaker at the PER-ITEM call site
(claude_parser.ClaudeParser._enforce_school_promotion), flag
PROFILE_SIGNAL_GRADE_SCOPE_ENABLED (default OFF — the same flag already
live for the durable profile-signal resolver's step 4).

THE CLASS (live wrong-attribution, heather.n.soffer, verified 2026-08-01):
Luca (Kindergarten) and Charles (2nd grade) are both registered at ECFS.
A "Kindergarten 2026 Transition Schedule" email correctly narrows to "one
of this household's ECFS kids" via the school match, but school alone
can't say which sibling -- so `_enforce_school_promotion`'s existing
multi-kid tie left `child='Unknown'` on every extracted event, even
though the item's own title names the grade.

`attribution_rules.resolve_profile_signal_kid` already breaks this exact
tie for the DURABLE sender->kid binding (step 4, grade_scope, shipped
2026-07-30). This file pins the SAME detector wired into a SECOND call
site: a per-item decision made during a single parse, using the item's
own title/description/subject rather than a stored binding.

Founder attribution law pinned throughout: blank beats a guessed label.
The resolver ABSTAINS on any ambiguity -- no grade token, several
distinct grade tokens, gap-1 sibling grades (staleness guard), a range/
span token (school-footer boilerplate), rising-grade language, a token
matching no candidate. Fill-only: an item already attributed to a
specific kid is never touched by this pass (it never reaches the
matches>1 branch at all).
"""
import os
import shutil
import sys
import tempfile
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

GRADE_FLAG = "PROFILE_SIGNAL_GRADE_SCOPE_ENABLED"

ECFS = "Ethical Culture Fieldston School"

KIDS = [
    {"name": "Luca", "school": ECFS, "grade": 0},      # Kindergarten
    {"name": "Charles", "school": ECFS, "grade": 2},    # 2nd grade
]


@pytest.fixture(autouse=True)
def _flag_off_by_default(monkeypatch):
    monkeypatch.delenv(GRADE_FLAG, raising=False)


@pytest.fixture
def grade_on(monkeypatch):
    monkeypatch.setenv(GRADE_FLAG, "1")


def make_parser(known_children):
    from claude_parser import ClaudeParser
    return ClaudeParser(user_name="Heather", known_children=known_children)


def kinder_item(**overrides):
    item = {
        "title": "Kindergarten Transition Schedule",
        "child": "Unknown",
        "description": "Transition schedule for kindergarten families.",
        "source_sender": "Roshin S <roshins@ecfs.org>",
        "source_subject": "",
        "source_subject_full": "Kindergarten 2026 Transition Schedule",
    }
    item.update(overrides)
    return item


# ======================= isolated validator tests ==========================

def test_grade_scope_off_leaves_unknown_unchanged():
    """OFF = byte-identical to before this change existed: the tie is left
    exactly as _enforce_school_promotion already left it."""
    p = make_parser(KIDS)
    out = p._enforce_school_promotion([kinder_item()])
    assert out[0]['child'] == 'Unknown'
    assert '_routing_source' not in out[0]


def test_grade_scope_on_resolves_kindergarten_to_luca(grade_on):
    """The anchor: a Kindergarten-titled item resolves to Luca, not
    Charles (2nd grade), and stamps the new provenance source."""
    p = make_parser(KIDS)
    out = p._enforce_school_promotion([kinder_item()])
    assert out[0]['child'] == 'Luca'
    assert out[0]['_routing_source'] == 'school_promotion_grade_scope'


def test_grade_scope_on_resolves_2nd_grade_to_charles(grade_on):
    """The reverse anchor: a 2nd-grade-titled item resolves to Charles."""
    p = make_parser(KIDS)
    item = kinder_item(
        title="2nd Grade Family Curriculum Night",
        source_subject_full="2nd Grade Family Curriculum Night",
        description="Curriculum night for 2nd grade families.",
    )
    out = p._enforce_school_promotion([item])
    assert out[0]['child'] == 'Charles'
    assert out[0]['_routing_source'] == 'school_promotion_grade_scope'


def test_grade_scope_never_touches_a_specific_existing_kid(grade_on):
    """Fill-only: an item already attributed to a real kid never reaches
    the tie branch at all (the function's own early-continue guard), so
    grade scope can't override it even with a contradicting grade word
    in the title."""
    p = make_parser(KIDS)
    item = kinder_item(child="Charles",
                        title="Kindergarten Transition Schedule")
    out = p._enforce_school_promotion([item])
    assert out[0]['child'] == 'Charles'  # untouched
    assert '_routing_source' not in out[0]


# ============================ abstain shapes ================================
# Every abstain the profile-signal call site already proves must ALSO
# abstain here -- confirmed independently, not assumed by symmetry.

def test_abstain_no_grade_token(grade_on):
    """No grade token anywhere in the item's text -> stays tied."""
    p = make_parser(KIDS)
    item = kinder_item(
        title="ECFS Family Newsletter",
        source_subject_full="ECFS Family Newsletter",
        description="General school news for ECFS families.",
    )
    out = p._enforce_school_promotion([item])
    assert out[0]['child'] == 'Unknown'
    assert '_routing_source' not in out[0]


def test_abstain_range_span_footer(grade_on):
    """A 'Pre-K through 12' masthead is a school-wide span, not a child
    -- the range/span rejection must fire at THIS call site too. No
    other (non-range) grade token appears anywhere in the item's text,
    so this must abstain, not resolve off the boilerplate alone."""
    p = make_parser(KIDS)
    item = kinder_item(
        title="ECFS Weekly Family Newsletter",
        source_subject_full="ECFS Weekly Family Newsletter",
        description=("ECFS is a Pre-K through 12 independent school. "
                      "Read on for this week's community news."),
    )
    out = p._enforce_school_promotion([item])
    assert out[0]['child'] == 'Unknown'
    assert '_routing_source' not in out[0]


def test_abstain_gap_1_siblings_staleness_guard(grade_on):
    """Kindergarten + 1st grade siblings (gap of 1) can never be safely
    grade-scoped -- an off-by-one-year data error could flip the answer.
    Structurally never resolves, confirmed at this call site."""
    p = make_parser([
        {"name": "Luca", "school": ECFS, "grade": 0},
        {"name": "Charles", "school": ECFS, "grade": 1},
    ])
    item = kinder_item()
    out = p._enforce_school_promotion([item])
    assert out[0]['child'] == 'Unknown'
    assert '_routing_source' not in out[0]


def test_abstain_multiple_distinct_grade_tokens(grade_on):
    """A whole-school newsletter naming several grades is ambiguous, not
    resolved to whichever grade happens to be first."""
    p = make_parser(KIDS)
    item = kinder_item(
        title="ECFS Newsletter",
        description=("Kindergarten Transition Schedule and 2nd Grade "
                      "Curriculum Night both posted this week."),
    )
    out = p._enforce_school_promotion([item])
    assert out[0]['child'] == 'Unknown'
    assert '_routing_source' not in out[0]


def test_abstain_unregistered_grade_cannot_be_verified(grade_on):
    """A candidate with no stored grade can't have uniqueness verified,
    so the tie stays even with a clean single grade token."""
    p = make_parser([
        {"name": "Luca", "school": ECFS, "grade": None},
        {"name": "Charles", "school": ECFS, "grade": 2},
    ])
    item = kinder_item()
    out = p._enforce_school_promotion([item])
    assert out[0]['child'] == 'Unknown'
    assert '_routing_source' not in out[0]


def test_single_kid_match_untouched_by_grade_scope(grade_on):
    """The existing single-kid-match path is unaffected by this change
    (flag on or off) -- only the >1-match branch is new territory."""
    p = make_parser([
        {"name": "Jack", "school": "Brownstone School"},
        {"name": "Lucie", "school": "Brearley School"},
    ])
    items = [{'title': 'Brownstone Art Show', 'child': 'Family'}]
    out = p._enforce_school_promotion(items)
    assert out[0]['child'] == 'Jack'
    assert out[0]['_routing_source'] == 'school_promotion'


def test_existing_multi_kid_no_grade_token_case_still_abstains(grade_on):
    """The pre-existing regression anchor (test_parser_validators.py's
    'field day' case, no grade token) abstains the same way with the
    flag on as it always has with the flag off."""
    p = make_parser([
        {'name': 'Jack', 'school': 'Brownstone School'},
        {'name': 'Lucie', 'school': 'Brownstone School'},
    ])
    items = [{'title': 'Brownstone School field day', 'child': 'Family'}]
    out = p._enforce_school_promotion(items)
    assert out[0]['child'] == 'Family'  # ambiguous, left alone


# ==================== production entry point (parse_emails) ================

@pytest.fixture
def db():
    d = tempfile.mkdtemp()
    from database import Database
    database = Database(db_path=d + "/school_promotion_grade_scope.db")
    yield database
    shutil.rmtree(d, ignore_errors=True)


def _founder_household(db, kids=(("Luca", ECFS, 0), ("Charles", ECFS, 2))):
    uid = db.create_user("spgs@example.com", "g-spgs", "Heather")
    for name, school, grade in kids:
        db.add_child(uid, name, school=school, grade=grade)
    return uid


KINDER_EMAIL = {
    "id": "g-kinder-1",
    "threadId": "t-kinder",
    "sender": "Roshin S <roshins@ecfs.org>",
    "subject": "Kindergarten 2026 Transition Schedule",
    "body": ("Dear Kindergarten Families, attached please find the "
              "Kindergarten Transition Schedule for the 2026-2027 "
              "school year."),
    "date": "Mon, 1 Sep 2025 08:00:00 -0400",
}


def _parser_with_fake_event(db, uid, children, monkeypatch, title):
    from claude_parser import ClaudeParser
    p = ClaudeParser(user_name="Heather", known_children=children,
                      user_id=uid, db=db)
    event_date = date.fromisoformat("2026-09-08")
    p.as_of_date = (event_date - timedelta(days=1)).isoformat()

    def fake_parse_batch(batch):
        return {
            "events": [{
                "title": title,
                "date": "2026-09-08",
                "child": "Unknown",
                "description": "Transition schedule event.",
            }],
            "action_items": [], "schedule_changes": [],
            "items_to_bring": [], "entities": [], "class_life": [],
            "media_links": [], "notable_announcements": [],
            "kid_profile_signals": [],
        }

    monkeypatch.setattr(p, "_parse_batch", fake_parse_batch)
    return p


def test_entry_point_grade_scope_off_pins_unknown(db, monkeypatch):
    """Production entry point, flag OFF: byte-identical to today -- the
    event stays Unknown."""
    uid = _founder_household(db)
    children = db.get_user_children(uid)
    p = _parser_with_fake_event(db, uid, children, monkeypatch,
                                 "Kindergarten Transition Schedule")
    result = p.parse_emails([dict(KINDER_EMAIL)])
    assert result["events"][0]["child"] == "Unknown"


def test_entry_point_grade_scope_on_resolves_luca(db, monkeypatch, grade_on):
    """Production entry point, flag ON: resolves to Luca with the new
    provenance source, matching the live heather.n.soffer shape."""
    uid = _founder_household(db)
    children = db.get_user_children(uid)
    p = _parser_with_fake_event(db, uid, children, monkeypatch,
                                 "Kindergarten Transition Schedule")
    result = p.parse_emails([dict(KINDER_EMAIL)])
    assert result["events"][0]["child"] == "Luca"
    assert result["events"][0]["_routing_source"] == "school_promotion_grade_scope"
