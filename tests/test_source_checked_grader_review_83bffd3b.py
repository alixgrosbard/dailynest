import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from source_checked_grader import compare, request_for, _sanitize_text, _same_topic_words  # noqa: E402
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


def test_short_initialisms_are_distinct_topics_for_duplicate_linking():
    b, finding = _duplicate_case("AI science workshop Friday", "PE science workshop Friday")
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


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
