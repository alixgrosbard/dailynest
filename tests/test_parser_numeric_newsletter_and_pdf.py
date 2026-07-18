"""September audit Wave-2 parser fixes:

FIX 3 (finding #9)  — _looks_like_newsletter counts numeric M/D + M/D/YY(YY)
                      master-schedule dates, not just month-name dates, so a
                      numeric 'Important Dates 2026-27' routes to the chunked
                      exhaustive pass. Guarded against price/fraction false hits.
FIX 4 (finding #11) — scanned/image-only PDF (pdf_no_text) that yields nothing
                      gets a deterministic dateless pointer action item.
FIX 5 (finding #12) — a body carrying a PDF/DOCX/XLSX attachment-text marker gets
                      the 30k no-middle-cut high cap, so a long attached schedule
                      keeps its middle instead of being truncated.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import (
    ClaudeParser, synthesize_pdf_pointer_items,
    _has_attachment_text, _PDF_MARKER,
)

# _looks_like_newsletter is a staticmethod on ClaudeParser.
_looks_like_newsletter = ClaudeParser._looks_like_newsletter


# --------------------------------------------------------------------------
# FIX 3 — numeric-date newsletter routing
# --------------------------------------------------------------------------

def _news(body):
    return {'id': 'n', 'subject': 'Important Dates 2026-27',
            'sender': 'office@ps334.org', 'body': body}


def test_numeric_master_schedule_detected_as_newsletter():
    body = (
        "Important Dates for the 2026-27 school year. Please save these: "
        "9/12 Back-to-School Night, 10/3 Picture Day, 10/17 Half Day, "
        "11/7 Parent Conferences, 12/19 Winter Break begins, 1/6 Classes resume. "
    ) + ("Additional details about the school year follow below. " * 40)
    assert len(body) >= 2000
    assert _looks_like_newsletter(_news(body)) is True


def test_month_name_schedule_still_detected():
    body = (
        "Sept 12 Back-to-School Night, Oct 3 Picture Day, Oct 17 Half Day, "
        "Nov 7 Conferences, Dec 19 Winter Break. "
    ) + ("filler about school life. " * 90)
    assert _looks_like_newsletter(_news(body)) is True


def test_prices_and_fractions_do_not_trigger_newsletter():
    # A store-flyer-ish body full of prices/fractions but NO real dates.
    body = (
        "Spiralizer $9/12 count, socks $3/12 pack, crayons 1/2 off, "
        "pencils $5/24 box, markers $8/10 set, glue $2/6 pack, "
        "notebooks $4/16 count, folders 3/4 price. "
    ) + ("Great deals on school supplies all week long. " * 60)
    # $-prefixed and digit.dot-prefixed forms must not count; bare fractions
    # like '1/2' have month 1 day 2 but are preceded by a space (allowed) —
    # so they'd count. Guard is specifically for price/fraction TAILS ($9/12,
    # 3.9/12). Keep the count under threshold: only bare 1/2 and 3/4 qualify.
    assert _looks_like_newsletter(_news(body)) is False


def test_short_numeric_body_not_newsletter():
    body = "9/12 Back-to-School Night. 10/3 Picture Day."  # under 2000 chars
    assert _looks_like_newsletter(_news(body)) is False


# --------------------------------------------------------------------------
# FIX 5 — attachment-text high cap
# --------------------------------------------------------------------------

def test_has_attachment_text_markers():
    assert _has_attachment_text('body ' + _PDF_MARKER + ' more')
    assert _has_attachment_text('x --- DOCX ATTACHMENT --- y')
    assert _has_attachment_text('x --- XLSX ATTACHMENT --- y')
    assert not _has_attachment_text('a plain school newsletter body')
    assert not _has_attachment_text('')


def test_attachment_body_keeps_middle_no_truncation():
    p = ClaudeParser(model='claude-sonnet-4-6')
    middle = " UNIQUEMIDDLETOKEN9912 "
    # Build a body between the 12k body cap and the 30k camp cap, with a
    # PDF marker so it qualifies for the high cap. Middle token sits at the
    # center — under the 12k cap it would be truncated away.
    filler = "September calendar row with details and dates. "
    n = 280  # ~13k each side, whole body under the 30k camp cap
    body = (_PDF_MARKER + "\n" + filler * n + middle + filler * n)
    assert p.max_body_length < len(body) <= p.max_camp_body_length
    email = {'id': 'a1', 'subject': 'Fall Calendar (attached)',
             'sender': 'office@school.org', 'body': body,
             'date': '2026-09-01'}
    out = p._format_emails_for_prompt([email])
    assert 'UNIQUEMIDDLETOKEN9912' in out
    assert 'middle truncated' not in out


def test_plain_long_body_still_middle_truncated():
    p = ClaudeParser(model='claude-sonnet-4-6')
    middle = " UNIQUEMIDDLETOKEN9912 "
    filler = "A regular newsletter paragraph without any attachment. "
    n = 350
    body = filler * n + middle + filler * n  # no attachment marker
    assert len(body) > p.max_body_length
    email = {'id': 'a2', 'subject': 'Weekly Update',
             'sender': 'office@school.org', 'body': body, 'date': '2026-09-01'}
    out = p._format_emails_for_prompt([email])
    assert 'middle truncated' in out
    assert 'UNIQUEMIDDLETOKEN9912' not in out


# --------------------------------------------------------------------------
# FIX 4 — scanned-PDF pointer fallback
# --------------------------------------------------------------------------

def test_pointer_emitted_for_image_only_pdf_with_zero_items():
    all_results = {'events': [], 'action_items': [], 'schedule_changes': [],
                   'items_to_bring': []}
    emails = [{
        'id': 'p1', 'sender': 'Brownstone School <office@brownstone.org>',
        'subject': 'See attached September calendar',
        'pdf_no_text': True,
        'pdf_no_text_filenames': ['Sept_Calendar.pdf'],
    }]
    added = synthesize_pdf_pointer_items(all_results, emails)
    assert len(added) == 1
    item = added[0]
    assert item['task'] == 'Open the attached Sept_Calendar.pdf from Brownstone School'
    assert item['deadline'] is None
    assert item['parent_actionable'] == 1
    assert item['gmail_id'] == 'p1'
    assert item in all_results['action_items']


def test_no_pointer_when_email_already_produced_items():
    all_results = {
        'events': [{'title': 'Picture Day', 'date': '2026-09-12', 'gmail_id': 'p2'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    emails = [{
        'id': 'p2', 'sender': 'office@school.org', 'subject': 'x',
        'pdf_no_text': True, 'pdf_no_text_filenames': ['cal.pdf'],
    }]
    added = synthesize_pdf_pointer_items(all_results, emails)
    assert added == []


def test_no_pointer_when_pdf_has_text():
    all_results = {'events': [], 'action_items': [], 'schedule_changes': [],
                   'items_to_bring': []}
    emails = [{'id': 'p3', 'sender': 'office@school.org', 'subject': 'x',
               'pdf_no_text': False}]
    added = synthesize_pdf_pointer_items(all_results, emails)
    assert added == []


def test_pointer_falls_back_to_generic_filename_and_domain():
    all_results = {'events': [], 'action_items': [], 'schedule_changes': [],
                   'items_to_bring': []}
    emails = [{'id': 'p4', 'sender': 'office@ps199.org',
               'subject': 'calendar', 'pdf_no_text': True}]  # no filenames key
    added = synthesize_pdf_pointer_items(all_results, emails)
    assert len(added) == 1
    assert added[0]['task'] == 'Open the attached attachment.pdf from ps199.org'


def test_pointer_idempotent_single_per_email():
    all_results = {'events': [], 'action_items': [], 'schedule_changes': [],
                   'items_to_bring': []}
    emails = [{'id': 'p5', 'sender': 'office@school.org', 'subject': 'x',
               'pdf_no_text': True, 'pdf_no_text_filenames': ['a.pdf', 'b.pdf']}]
    added = synthesize_pdf_pointer_items(all_results, emails)
    assert len(added) == 1  # one pointer even with two empty PDFs
