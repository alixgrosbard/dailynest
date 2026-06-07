"""Camp guides delivered as a .docx/.pdf ATTACHMENT must reach the reliable
camp-guide extractor (2026-06-07).

Root cause of Allison's broken camp digest (First Day of Camp wrongly on Aug 21,
4 of 7 dates missing): `recover_camp_guide_events` only treats content after the
`--- LINKED CAMP CONTENT` marker as a guide. Allison's camp guide arrived as a
Word doc, which gmail_client appends under `--- DOCX ATTACHMENT ---`, so it was
skipped and fell back to the camp-unaware sampling parser. This routes
attachment-derived camp content into the same extractor — gated by _looks_like_camp
so a non-camp attachment (a permission form) is never swept in.
"""
from claude_parser import _camp_guide_content_any


DOCX_CAMP = (
    "Hi once again! Things to know about camp.\n\n"
    "--- DOCX ATTACHMENT ---\n\n"
    "Important Dates:\n"
    "New Camper Orientation - Saturday, June 20 (9:00am-9:45am)\n"
    "Bus Dry Run - Saturday, June 27 (10:15-12:45)\n"
    "First Day of Camp - Monday, June 29\n"
    "Last Day of Camp - Friday, August 21\n"
)


def test_camp_docx_attachment_is_treated_as_guide_content():
    out = _camp_guide_content_any(
        DOCX_CAMP, sender="Barbara Marder <marderbarbara@gmail.com>",
        subject="Things to Know About Camp")
    assert 'First Day of Camp' in out
    assert 'August 21' in out and 'June 29' in out


def test_non_camp_docx_is_not_swept_in():
    body = ("Please sign the attached form.\n\n--- DOCX ATTACHMENT ---\n\n"
            "Field Trip Permission Slip. Return by Friday.\n")
    out = _camp_guide_content_any(
        body, sender="office@someschool.org", subject="Permission slip")
    assert out == ''          # no camp signal -> never treated as a guide


def test_linked_camp_content_still_works():
    body = ("Newsletter.\n\n--- LINKED CAMP CONTENT (camp guide) ---\n\n"
            "Color War - July 10. Visiting Day - July 18.\n")
    out = _camp_guide_content_any(body, sender="info@ramapocamp.com",
                                  subject="Summer info")
    assert 'Color War' in out


def test_empty_body_is_empty():
    assert _camp_guide_content_any('', sender='x', subject='y') == ''
