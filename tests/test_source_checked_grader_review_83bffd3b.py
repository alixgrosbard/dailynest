import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from source_checked_grader import compare, request_for, _sanitize_text, _same_topic_words, _identity_conflict  # noqa: E402
from test_source_checked_grader import bundle, response  # noqa: E402


@pytest.mark.parametrize("text", [
    "Use 8.5/11 paper",
    "Field trip 10.9/10.10 rain date",
    "Fri.10/9 picture day",
    "Oct.9/Oct.10",
    "Gr.3/4",
    "Rm.4/5",
    "Mr.Smith/Ms.Lee",
    "Room 4.B#2",
    "v2.0/v3.0",
])
def test_bare_host_filter_preserves_dotted_numbers_and_abbreviations(text):
    assert _sanitize_text(text) == text


@pytest.mark.parametrize("text", [
    "mr.example/private",
    "st.school/pair/SECRET",
])
def test_honorific_like_hosts_still_remove_link_paths(text):
    assert _sanitize_text(text) == ""


def test_paired_human_honorifics_are_not_treated_as_a_host():
    assert _sanitize_text("Mr.Smith/Ms.Lee") == "Mr.Smith/Ms.Lee"
    assert _sanitize_text("Mr.Smith/Ms.Lee/privateSECRET") == ""
    assert _sanitize_text("https://school.example/Mr.Smith/Ms.Lee") == ""


def test_bare_host_filter_still_removes_real_domain_paths_and_fragments():
    assert _sanitize_text("Use school.example/pair/secret tomorrow") == "Use tomorrow"
    assert _sanitize_text("See school.example/path#secret after lunch") == "See after lunch"


@pytest.mark.parametrize("text", [
    "школа.рф/pair/SECRET",
    "xn--80ak6aa92e.xn--p1ai/pair/SECRET",
    "schule.münchen/x?SECRET",
    "lms.k12/SECRET",
])
def test_unicode_punycode_and_k12_host_paths_are_removed(text):
    assert _sanitize_text(text) == ""


def test_full_request_removes_unicode_and_punycode_urls_from_sources_facts_and_letter():
    b = bundle()
    source_text = "Meet after school. Details: школа.рф/pair/SECRET; xn--80ak6aa92e.xn--p1ai/pair/SECRET; lms.k12/SECRET."
    b["sources"][0]["text"] = source_text
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": source_text}]
    b["delivered_html"] = f"<p>{source_text}</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    request = request_for(b)
    encoded_request = str(request)
    assert "Meet after school" in encoded_request
    assert "школа.рф" not in encoded_request
    assert "xn--80ak6aa92e" not in encoded_request
    assert "lms.k12" not in encoded_request
    assert "SECRET" not in encoded_request


@pytest.mark.parametrize("markup, expected", [
    ("<p><b>RSVP!</b>jane@x.example by Friday</p>", "RSVP! by Friday"),
    ("<p><b>Done!</b>jane@x.example</p>", "Done!"),
    ("<p><b>Call</b>jane@x.example</p>", "Call"),
])
def test_email_after_inline_html_keeps_preceding_words(markup, expected):
    b = bundle()
    b["delivered_html"] = markup
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(markup.encode()).hexdigest()
    actual = request_for(b)["letter_visible_text"]
    assert actual == expected
    assert "jane@x.example" not in actual


def test_plain_email_after_punctuation_keeps_prefix_and_removes_address():
    assert _sanitize_text("RSVP!jane@x.example by Friday") == "RSVP! by Friday"
    assert _sanitize_text("Done!jane@x.example") == "Done!"


def test_email_prefixes_survive_in_full_model_request_and_source_quotes():
    b = bundle()
    b["sources"][0]["text"] = "RSVP!jane@x.example by Friday"
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": "RSVP!jane@x.example by Friday"}]
    b["delivered_html"] = "<p><b>RSVP!</b>jane@x.example by Friday</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    request = request_for(b)
    assert request["sources"][0]["text"] == "RSVP! by Friday"
    assert request["expected_facts"][0]["source_quote"] == "RSVP! by Friday"
    assert request["letter_visible_text"] == "RSVP! by Friday"
    assert "jane@x.example" not in str(request)


@pytest.mark.parametrize("markup", [
    "<p><b>per</b>mission form: email jane@x.example</p>",
    "<p>jane<span>@x.example</span></p>",
    "<p>jane@<span>x.example</span></p>",
])
def test_email_projection_keeps_neighboring_words_and_removes_address(markup):
    b = bundle()
    b["delivered_html"] = markup
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(markup.encode()).hexdigest()
    projected = request_for(b)
    assert "jane@x.example" not in str(projected)
    if "<b>per</b>" in markup:
        assert "permission form: email" in projected["letter_visible_text"]
        assert "per mission" not in projected["letter_visible_text"]
    else:
        assert projected["letter_visible_text"] == ""


def test_full_request_preserves_dotted_dates_and_fraction_text():
    b = bundle()
    source_text = "Use 8.5/11 paper. Field trip 10.9/10.10 is the rain date."
    b["sources"][0]["text"] = source_text
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": source_text}]
    b["delivered_html"] = f"<p>{source_text}</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    request = request_for(b)
    assert request["sources"][0]["text"] == source_text
    assert request["expected_facts"][0]["source_quote"] == source_text
    assert request["letter_visible_text"] == source_text


def _source_letter_case(source_quote, letter_quote):
    b = bundle()
    b["kids"] = ["Maya", "Noah", "Leo"]
    b["sources"][0]["text"] = source_quote
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": source_quote}]
    b["delivered_html"] = f"<p>{letter_quote}</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1",
               "source_quote": source_quote, "letter_quote": letter_quote,
               "reason": "The date differs for this event."}
    return b, finding


@pytest.mark.parametrize("source, letter", [
    ("Signed permission slip for zoo trip by Oct 9", "Signed permission slip for museum trip by Oct 12"),
    ("Return permission slip for aquarium by Oct 9", "Return permission slip for planetarium by Oct 12"),
    ("Signup deadline for book fair Oct 9", "Signup deadline for bake sale Oct 12"),
    ("Lunch tickets for Pizza Day Oct 9", "Lunch tickets for Taco Day Oct 12"),
])
def test_source_relation_rejects_generic_overlap_across_distinct_events(source, letter):
    b, finding = _source_letter_case(source, letter)
    report = compare(b, response(b, [finding]))
    assert not report["evidence_validated_model_findings"]


def test_source_relation_accepts_same_topic_wrong_date():
    source = "Zoo field trip permission slip due Oct 9"
    letter = "Zoo field trip permission slip due Oct 12"
    b, finding = _source_letter_case(source, letter)
    report = compare(b, response(b, [finding]))
    assert len(report["evidence_validated_model_findings"]) == 1


QUALIFIER_CONFLICTS = [
    ("Field trip", "Field trip payment due"),
    ("Zoo field trip", "Zoo field trip permission slip due"),
    ("Picture day", "Picture day makeup day"),
    ("Picture day", "Picture day order forms due"),
    ("Spelling bee", "Spelling bee practice"),
    ("Book fair", "Book fair pickup"),
    ("Science fair", "Science fair judging and awards"),
    ("Robotics club", "Robotics club orientation and waitlist"),
    ("Robotics club", "Robotics club fundraiser"),
    ("Gala", "Gala auction and cleanup"),
    ("Festival", "Festival auction and cleanup"),
    ("Talent show", "Talent show auditions"),
    ("Swim meet", "Swim meet warmup"),
    ("Bake sale", "Bake sale drop-off"),
    ("Field day", "Field day backup date"),
    ("Soccer practice", "Soccer practice called off"),
    ("Soccer game", "Soccer game moved"),
    ("Soccer tryouts", "Soccer tryouts callbacks"),
    ("Conference", "Conference booking opens"),
    ("Conference", "Conference schedule released"),
    ("Early dismissal", "Early dismissal pickup changes"),
    ("Book fair", "Book fair last day"),
]


@pytest.mark.parametrize("base, qualified", QUALIFIER_CONFLICTS)
def test_source_relation_rejects_unapproved_extra_activity_words(base, qualified):
    b, finding = _source_letter_case(f"{base} October 9", f"{qualified} October 12")
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


@pytest.mark.parametrize("base, qualified", QUALIFIER_CONFLICTS)
def test_duplicate_relation_rejects_unapproved_extra_activity_words(base, qualified):
    b, finding = _duplicate_case(f"{base} October 9", f"{qualified} October 9")
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


def test_soccer_game_and_no_soccer_game_are_not_a_duplicate():
    b, finding = _duplicate_case("Soccer game October 9", "No soccer game October 9")
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


def test_safe_place_and_club_extras_still_allow_source_relations():
    assert _same_topic_words("Bronx Zoo field trip October 9", "Zoo field trip October 12")
    assert _same_topic_words("Science museum event October 9", "Science museum event at the library October 12")
    assert _same_topic_words("Robotics workshop October 9", "Robotics club workshop October 12")


def test_short_initialisms_are_distinct_topics_for_wrong_date_linking():
    b, finding = _source_letter_case("AI science workshop on Oct 9", "PE science workshop on Oct 12")
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


def test_short_function_words_do_not_count_as_distinctive_topics():
    assert _same_topic_words("science museum on October 9", "science museum October 12")
    assert not _same_topic_words("form on at Friday", "trip on at Sunday")


def _duplicate_case(first, second, first_quote=None, second_quote=None):
    b = bundle()
    b["kids"] = ["Maya", "Noah", "Leo"]
    b["delivered_html"] = f"<p>{first}</p><p>{second}</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    first_quote = first_quote or first
    second_quote = second_quote or second
    finding = {"category": "duplicate", "letter_quotes": [first_quote, second_quote],
               "reason": "The event appears twice."}
    req = request_for(b)
    finding["row_ids"] = [row["row_id"] for row in req["letter_outline"][:2]]
    return b, finding


@pytest.mark.parametrize("first, second", [
    ("Signed permission slip for zoo trip Friday", "Signed permission slip for museum trip Friday"),
    ("Return permission slip for aquarium Friday", "Return permission slip for planetarium Friday"),
    ("Signup deadline for book fair Friday", "Signup deadline for bake sale Friday"),
    ("Lunch tickets for Pizza Day Friday", "Lunch tickets for Taco Day Friday"),
])
def test_duplicate_relation_rejects_generic_overlap_across_distinct_events(first, second):
    b, finding = _duplicate_case(first, second)
    report = compare(b, response(b, [finding]))
    assert not report["evidence_validated_model_findings"]


def test_duplicate_rejects_different_dates_for_same_topic():
    first = "Maya robotics fundraiser October 9"
    second = "Maya robotics fundraiser October 23"
    b, finding = _duplicate_case(first, second)
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


@pytest.mark.parametrize("source, letter", [
    ("Picture day retakes October 9", "Picture day October 23"),
    ("Book fair preview October 9", "Book fair October 23"),
    ("Parent teacher conference October 9", "Parent teacher conference sign-up deadline October 23"),
    ("Soccer practice October 9", "Soccer practice canceled October 23"),
    ("Halloween parade October 9", "Halloween parade rain date October 23"),
    ("Bake sale October 9", "Bake sale donations due October 23"),
    ("Flu shot clinic October 9", "Flu shot clinic consent form due October 23"),
    ("Band concert October 9", "Band concert tickets on sale October 23"),
    ("Soccer tryouts October 9", "Soccer tryouts results posted October 23"),
    ("Science fair October 9", "Science fair volunteer meeting October 23"),
    ("Art show October 9", "Art show setup October 23"),
    ("Fun run October 9", "Fun run pledge envelopes due October 23"),
])
def test_source_relation_rejects_typed_event_mismatch(source, letter):
    b, finding = _source_letter_case(source, letter)
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


@pytest.mark.parametrize("first, second", [
    ("Picture day retakes October 9", "Picture day October 9"),
    ("Book fair preview October 9", "Book fair October 9"),
    ("Parent teacher conference October 9", "Parent teacher conference sign-up deadline October 9"),
    ("Soccer practice October 9", "Soccer practice canceled October 9"),
    ("Halloween parade October 9", "Halloween parade rain date October 9"),
    ("Bake sale October 9", "Bake sale donations due October 9"),
    ("Flu shot clinic October 9", "Flu shot clinic consent form due October 9"),
    ("Band concert October 9", "Band concert tickets on sale October 9"),
    ("Soccer tryouts October 9", "Soccer tryouts results posted October 9"),
    ("Science fair October 9", "Science fair volunteer meeting October 9"),
    ("Art show October 9", "Art show setup October 9"),
    ("Fun run October 9", "Fun run pledge envelopes due October 9"),
])
def test_duplicate_rejects_typed_event_mismatch(first, second):
    b, finding = _duplicate_case(first, second)
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


@pytest.mark.parametrize("source, letter", [
    ("3rd grade science fair October 9", "4th grade science fair October 12"),
    ("Grades 3 and 4 science fair October 9", "Grade 3 science fair October 12"),
    ("3rd-grade science fair October 9", "4th-grade science fair October 12"),
    ("Grades 3-4 science fair October 9", "Grade 3 science fair October 12"),
])
def test_source_relation_rejects_conflicting_ordinal_and_group_labels(source, letter):
    b, finding = _source_letter_case(source, letter)
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


@pytest.mark.parametrize("first, second", [
    ("3rd grade science fair October 9", "4th grade science fair October 9"),
    ("Grades 3 and 4 science fair October 9", "Grade 3 science fair October 9"),
    ("3rd-grade science fair October 9", "4th-grade science fair October 9"),
    ("Grades 3-4 science fair October 9", "Grade 3 science fair October 9"),
])
def test_duplicate_rejects_conflicting_ordinal_and_group_labels(first, second):
    b, finding = _duplicate_case(first, second)
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


def test_matching_typed_markers_and_grade_sets_remain_compatible():
    assert not _identity_conflict("Blue robotics workshops retakes", "Blue robotics workshop retake")
    assert not _identity_conflict("Grades 3 and 4 science fair", "Grades 4 and 3 science fair")
    assert not _identity_conflict("Grade 3 science fair", "3rd grade science fair")
    assert not _identity_conflict("3rd and 4th grade science fair", "Grades 3 and 4 science fair")
    assert not _identity_conflict("Grade 3-4 science fair", "Grades 3 and 4 science fair")
    assert not _identity_conflict("3rd-5th grade science fair", "Grades 3 to 5 science fair")
    assert _identity_conflict("3rd-5th grade science fair", "Grades 3 and 5 science fair")
    assert not _identity_conflict("Grade 3 and Grade 4 science fair", "Grades 3 and 4 science fair")
    assert not _identity_conflict("Grade 3 science fair", "Grade 3 science fair Room 4")
    assert _identity_conflict("Class 3 science fair", "Classes 3 and 4 science fair")
    assert _identity_conflict("Grades 3-30 science fair", "Grades 3-40 science fair")
    assert not _identity_conflict("Science fair October 9 Grade 3", "Science fair October 12 Grade 3")


@pytest.mark.parametrize("marked, plain", [
    ("Soccer practice canceled", "Soccer practice"),
    ("Soccer practice cancelling", "Soccer practice"),
    ("Soccer practice cancellation", "Soccer practice"),
    ("Soccer practice canceling", "Soccer practice"),
    ("Soccer practice postponement", "Soccer practice"),
    ("Soccer practice rescheduling", "Soccer practice"),
])
def test_status_marker_inflections_block_a_relation(marked, plain):
    assert _identity_conflict(marked, plain)


def test_preview_context_cannot_hide_a_conflicting_event_marker():
    b, finding = _source_letter_case("Picture day retakes October 9", "Picture day October 23")
    b["delivered_html"] = (
        '<div style="display:none;overflow:hidden;line-height:1;max-height:0px;max-width:0;'
        'opacity:0.0;font-size:1px">Picture day retakes October 23</div><p>School update</p>'
    )
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    finding["letter_quote"] = "Picture day October 23"
    report = compare(b, response(b, [finding]))
    assert not report["evidence_validated_model_findings"]


@pytest.mark.parametrize("source, row, quote", [
    ("Picture day October 9", "Picture day October 23 retakes", "Picture day October 23"),
    ("Grade 3 science fair October 9", "4th grade science fair October 12", "Science fair October 12"),
    ("Grades 3 and 4 science fair October 9", "Grade 3 science fair October 12", "Science fair October 12"),
])
def test_short_source_link_quote_cannot_hide_identity_conflict_in_its_row(source, row, quote):
    b, finding = _source_letter_case(source, quote)
    b["delivered_html"] = f"<p>{row}</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    finding["letter_quote"] = quote
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


def test_subject_quote_cannot_hide_identity_conflict_for_change_not_first():
    source = "Parent teacher conference October 9"
    b, finding = _source_letter_case(source, "Parent teacher conference October 12")
    b["delivered_html"] = "<p>General classroom update for families today</p>"
    b["subject"] = "Parent teacher conference sign-up deadline October 12"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    finding["category"] = "change_not_first"
    finding["letter_quote"] = "Parent teacher conference October 12"
    report = compare(b, response(b, [finding]))
    assert not report["evidence_validated_model_findings"]


def test_short_initialisms_are_distinct_topics_for_duplicate_linking():
    b, finding = _duplicate_case("AI science workshop Friday", "PE science workshop Friday")
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


def test_source_links_allow_plural_vs_and_extra_context_without_topic_conflict():
    pairs = [
        ("The project schedule is October 9", "The projects schedule is October 12"),
        ("Bronx Zoo field trip on October 9", "Zoo field trip on October 12"),
        ("Science museum event versus library event October 9", "Science museum event against library event October 12"),
    ]
    for source, letter in pairs:
        b, finding = _source_letter_case(source, letter)
        assert len(compare(b, response(b, [finding]))["evidence_validated_model_findings"]) == 1


def test_numbered_grade_conflict_blocks_wrong_date_relation():
    b, finding = _source_letter_case("Grade 3 science fair October 9", "Grade 4 science fair October 12")
    report = compare(b, response(b, [finding]))
    assert not report["evidence_validated_model_findings"]
    assert any("numbered event labels" in error for error in report["per_category"]["wrong_date"]["validation_errors"])


def test_same_grade_with_extra_room_label_allows_wrong_date_relation():
    b, finding = _source_letter_case("Grade 3 science fair October 9", "Grade 3 science fair in Room 4 October 12")
    assert len(compare(b, response(b, [finding]))["evidence_validated_model_findings"]) == 1


def test_wrong_date_with_conflicting_grade_is_rejected_even_with_binding():
    b, finding = _source_letter_case("Grade 3 science fair October 9", "Grade 4 science fair October 12")
    b["reviewer_bindings"] = [{"category": "wrong_date", "fact_id": "f1", "letter_quote": finding["letter_quote"], "reason": "Frozen relation."}]
    report = compare(b, response(b, [finding]))
    assert not report["evidence_validated_model_findings"]
    assert any("numbered event labels" in error for error in report["per_category"]["wrong_date"]["validation_errors"])


@pytest.mark.parametrize("text", ["9th don't we'll", "9th don’t we’ll", "9th science museum"])
def test_ordinals_and_contraction_fragments_do_not_become_topic_tokens(text):
    from source_checked_grader import _tokens
    topics = _tokens(text)
    if "science" in text:
        assert topics == {"science", "museum"}
    else:
        assert not topics


def test_unregistered_place_names_are_not_removed_as_people():
    assert _same_topic_words("Bronx Zoo field trip on October 9", "Zoo field trip on October 12", {"maya", "noah"})
    assert not _same_topic_words("Noah Carter piano recital Friday", "Owen Smith soccer practice Friday", {"maya", "leo"})


def test_possessive_event_nouns_and_plural_forms_remain_distinctive():
    assert _same_topic_words("museum’s animal outing October 9", "museum's animal outings October 12", {"maya", "noah"})
    assert not _same_topic_words("museum’s animal outing October 9", "zoo’s animal outings October 12", {"maya", "noah"})


def test_duplicate_allows_same_topic_and_same_date():
    first = "Maya robotics fundraiser October 9"
    b, finding = _duplicate_case(first, first)
    assert len(compare(b, response(b, [finding]))["evidence_validated_model_findings"]) == 1


def test_duplicate_reads_dates_from_full_rows_even_if_quotes_hide_them():
    first = "Maya robotics fundraiser October 9"
    second = "Maya robotics fundraiser October 23"
    quote = "Maya robotics fundraiser"
    b, finding = _duplicate_case(first, second, quote, quote)
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


@pytest.mark.parametrize("first, second", [
    ("Maya science fair October 9 rain date October 10", "Maya science fair October 9 rain date October 11"),
    ("Maya robotics fundraiser 10/9", "Maya robotics fundraiser 10/23"),
    ("Maya robotics fundraiser Friday", "Maya robotics fundraiser Thursday"),
    ("Maya robotics fundraiser Grade 3", "Maya robotics fundraiser Grade 4"),
])
def test_duplicate_rejects_any_conflicting_event_date_or_number(first, second):
    b, finding = _duplicate_case(first, second)
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]
