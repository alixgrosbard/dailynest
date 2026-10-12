"""Fictional ordinary school email text must keep useful words and dates."""
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "source_checked_grader"))

from source_checked_grader import CATEGORIES, compare, request_for  # noqa: E402


# These are new, deliberately ordinary examples. They are not Claude's review
# examples copied as a corpus and contain no real people or customer data.
SCHOOL_EMAILS = [
    ("phone_after_email", "Contact maya.teacher@example.edu, then call 212-555-0148 after 3 p.m.", "then call 212-555-0148 after 3 p.m."),
    ("signup_url_newline_thanks", "Use https://signup.example.test/form?token=DEMO\nThanks for signing up.", "Thanks for signing up."),
    ("anchor_break_next_text", '<p><a href="https://signup.example.test">Sign up</a><br>Thanks for signing up.</p>', "Sign up Thanks for signing up."),
    ("zoom", "Join the Zoom meeting at 3 p.m. on October 9.", "Join the Zoom meeting at 3 p.m. on October 9."),
    ("paperlesspost", "A Paperless Post invitation will arrive Tuesday.", "A Paperless Post invitation will arrive Tuesday."),
    ("unsubscribe", '<p>Click <a href="https://school.example/unsubscribe?token=DEMO">unsubscribe</a> to stop emails.</p>', "Click unsubscribe to stop emails."),
    ("social_handle", "Follow @SchoolLibrary for book fair updates.", "Follow @SchoolLibrary for book fair updates."),
    ("lunch_at_noon", "Lunch@noon is the signup deadline for volunteers.", "Lunch@noon is the signup deadline for volunteers."),
    ("hotel_pastel", "Book the hotel by October 9. Pastel supplies are optional.", "Book the hotel by October 9. Pastel supplies are optional."),
    ("fee_equals_five", "The art fee=$5 per student.", "The art fee=$5 per student."),
    ("due_equals_oct9", "Due=Oct9 for the library form.", "Due=Oct9 for the library form."),
    ("questions_email", "Questions? Email maya.teacher@example.edu for details.", "Questions? Email for details."),
    ("nested_div", "<div><div>Field day begins October 9.</div><div>Bring water.</div></div>", "Field day begins October 9. Bring water."),
    ("heading_h4", "<h4>Family reading night</h4><p>Starts October 9 at 6 p.m.</p>", "Family reading night Starts October 9 at 6 p.m."),
    ("heading_h5", "<h5>Permission slips</h5><p>Due Friday October 9.</p>", "Permission slips Due Friday October 9."),
    ("heading_h6", "<h6>Library visit</h6><p>Bring your card Tuesday.</p>", "Library visit Bring your card Tuesday."),
    ("table_headers", "<table><tr><th>Event</th><th>Date</th></tr><tr><td>Book fair</td><td>October 9</td></tr></table>", "Event Date Book fair October 9"),
    ("definition_list", "<dl><dt>Snack day</dt><dd>Send fruit on October 9.</dd></dl>", "Snack day Send fruit on October 9."),
    ("ad_25_percent", "The newsletter is 25%ad-free this week.", "The newsletter is 25%ad-free this week."),
    ("dollar_fee", "The class trip fee is $5 due Friday.", "The class trip fee is $5 due Friday."),
    ("colon_date", "Date: Friday. Please arrive at 8 a.m.", "Date: Friday. Please arrive at 8 a.m."),
    ("colon_time", "Time: 3 p.m. Bring a jacket.", "Time: 3 p.m. Bring a jacket."),
    ("reminder_colon", "Reminder: Bring the blue folder Monday.", "Reminder: Bring the blue folder Monday."),
    ("grade_slashes", "Grades K/5 and 3/4 meet October 9.", "Grades K/5 and 3/4 meet October 9."),
    ("inline_bold", "<p>Bring a <b>blue</b> folder by October 9.</p>", "Bring a blue folder by October 9."),
    ("linked_phone", '<p>Call <a href="tel:2125550148">212-555-0148</a> after email.</p>', "Call 212-555-0148 after email."),
    ("linked_date", '<p>See <a href="https://school.example/date">the calendar</a> for October 9.</p>', "See the calendar for October 9."),
    ("school_portal", "Open the school portal for tomorrow’s lunch menu.", "Open the school portal for tomorrow’s lunch menu."),
    ("parent_night", "Parent night is October 12 at 6:30 p.m.", "Parent night is October 12 at 6:30 p.m."),
    ("field_trip", "Field trip forms are due October 9.", "Field trip forms are due October 9."),
    ("library_return", "Return library books Friday October 9.", "Return library books Friday October 9."),
    ("art_room", "The art room opens at 2:15 p.m. Tuesday.", "The art room opens at 2:15 p.m. Tuesday."),
    ("office_phone", "Office: 212-555-0188. Call after 3 p.m.", "Office: 212-555-0188. Call after 3 p.m."),
    ("mailto_link", '<p>Questions? <a href="mailto:teacher@example.edu">Email the teacher</a> by Friday.</p>', "Questions? Email the teacher by Friday."),
    ("paperless_invite", '<p>Open <a href="https://paperlesspost.example/invite?key=DEMO">the Paperless Post invite</a> for October 9.</p>', "Open the Paperless Post invite for October 9."),
    ("unsubscribe_url", "Unsubscribe at https://school.example/unsubscribe?token=DEMO. Thank you.", "Thank you."),
    ("social_link", '<p>See the <a href="https://social.example/school">school social page</a> for lunch details.</p>', "See the school social page for lunch details."),
    ("hotel_link", "Hotel details: https://travel.example/hotel. Pastel workshop begins at noon.", "Pastel workshop begins at noon."),
    ("ad_and_deadline", "Advertisement: Save 25% at the book fair; forms still due October 9.", "Advertisement: Save 25% at the book fair; forms still due October 9."),
    ("thanks_after_link", "Register here: https://signup.example.test/club. Thanks, Ms. Lee.", "Thanks, Ms. Lee."),
]

LINK_CASES_WITH_DEMO_SENTINELS = {
    "signup_url_newline_thanks", "unsubscribe", "paperless_invite", "unsubscribe_url",
}


def _bundle(index, source_text, expected):
    html = f"<html><body><p>{expected}</p></body></html>"
    return {
        "letter_id": f"ordinary-{index:02d}", "family_id": f"family-{index:02d}", "split": "dev",
        "subject": "School reminder", "sent_at": "2026-10-10T08:00:00-04:00", "timezone": "America/New_York",
        "delivered_html": html,
        "delivery_provenance": {"provider": "Resend", "resend_id": f"re_synthetic_{index:02d}", "html_sha256": hashlib.sha256(html.encode()).hexdigest()},
        "sources": [{"id": f"source-{index:02d}", "text": source_text, "available_before_send": True, "complete": True, "received_at": "2026-10-10T07:00:00-04:00", "provenance": {"synthetic": True}}],
        "expected_facts": [{"id": f"fact-{index:02d}", "source_id": f"source-{index:02d}", "source_quote": expected}],
        "coverage": {"complete": True, "candidate_universe_known": True, "missing": [], "category_coverage": {category: True for category in CATEGORIES}},
        "kids": [{"name": "Maya Reed"}, {"name": "Noah Park"}, {"name": "Leo Diaz"}],
        "label_state": {"reviewer": "fictional fixture author", "version": "7", "frozen_at": "2026-10-08T12:00:00Z", "frozen": True},
        "handchecked_findings": [],
    }


@pytest.mark.parametrize("name,source_text,expected", SCHOOL_EMAILS, ids=[case[0] for case in SCHOOL_EMAILS])
def test_ordinary_school_source_words_and_dates_survive_full_request_and_clean_compare(name, source_text, expected):
    index = next(i for i, case in enumerate(SCHOOL_EMAILS, start=1) if case[0] == name)
    bundle = _bundle(index, source_text, expected)
    request = request_for(bundle)

    assert len(SCHOOL_EMAILS) == 40
    assert request["sources"][0]["text"].find(expected) >= 0, (name, request["sources"][0]["text"])
    assert request["expected_facts"][0]["source_quote"] == expected
    assert request["registered_child_names_available"] is True
    assert not any(k in str(request) for k in ("Maya Reed", "Noah Park", "Leo Diaz"))
    if name in LINK_CASES_WITH_DEMO_SENTINELS:
        assert "DEMO" in source_text
        assert "DEMO" not in json.dumps(request)

    response = {"model": "controlled-fixture-response", "model_version": "not-an-ai-evaluation",
                "bundle_sha256": request["bundle_sha256"], "prompt_sha256": request["prompt_sha256"],
                "assessed_categories": sorted(CATEGORIES), "findings": []}
    report = compare(bundle, response)
    assert report["status"] == "model_clean", (name, report["status"], report.get("validation_errors"))
    assert report["cleanliness_claim_allowed"] is True


def test_all_challenge_fixtures_use_a_valid_fictional_child_registry():
    from generate_synthetic_bundles import synthetic_bundles

    for bundle in synthetic_bundles():
        request = request_for(bundle)
        assert request["registered_child_names_available"] is True, bundle["letter_id"]
        assert not any(name in str(request) for name in ("Maya Nguyen", "Noah Patel", "Leo Brooks"))
