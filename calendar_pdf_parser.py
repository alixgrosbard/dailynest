"""Calendar PDF parser — extracts events from a school/camp/activity
calendar PDF that the user uploads via /upload.

Two-step pipeline:
  1. pypdf extracts text from all pages, normalized.
  2. Claude (Sonnet) reads the text and returns a JSON list of events
     with date, title, optional location/notes.

The output schema mirrors `events` in claude_parser.py so we can write
extracted events directly to `pending_events` after the user confirms.

Designed for one-shot processing: input file is held in memory only
during the parse; nothing is persisted to disk. The user reviews
extracted events on the next screen and chooses which to keep.
"""

import io
import json
import re
import os
from datetime import datetime
from typing import List, Dict, Tuple

import anthropic
import llm_client


CALENDAR_PARSER_MODEL = 'claude-sonnet-4-6'

# Hard caps on how much text we send to Claude. School calendars are
# rarely more than 4-6 pages of substantive text; 30k chars is generous.
MAX_PDF_TEXT_CHARS = 30_000
# A 40-page image PDF will OOM a 2GB box. Twenty pages is more than any
# school-year calendar we actually need to read.
MAX_PDF_PAGES = 20
# If pypdf finds no text (a photographed flyer saved as PDF), OCR this
# many embedded images and stop. Each image is a vision call.
MAX_PDF_OCR_IMAGES = 3

# Hard cap on the number of events Claude can return. Most school years
# have 60-120 events (holidays, half-days, conferences, big dates).
MAX_EVENTS = 200


def extract_pdf_text(pdf_bytes: bytes) -> str:
    """Run pypdf over the bytes and return clean prose. Same whitespace
    cleanup pattern we use for email-attachment PDFs in gmail_client —
    pypdf produces per-word newlines that need flattening."""
    try:
        from pypdf import PdfReader
    except ImportError:
        raise RuntimeError("pypdf not installed — required for PDF parsing")

    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages = []
    for i, page in enumerate(reader.pages):
        if i >= MAX_PDF_PAGES:
            break
        try:
            t = page.extract_text() or ''
        except Exception:
            t = ''
        if t.strip():
            pages.append(t.strip())
    if not pages:
        return ''

    combined = '\n\n'.join(pages)
    # Normalize whitespace: preserve paragraph breaks (>=2 newlines),
    # collapse all other runs of whitespace to single space.
    SENTINEL = '\x1f'
    combined = combined.replace('\f', '\n\n')
    combined = re.sub(r'\n{2,}', SENTINEL, combined)
    combined = re.sub(r'\s+', ' ', combined)
    combined = combined.replace(SENTINEL, '\n\n')
    return combined.strip()[:MAX_PDF_TEXT_CHARS]


def extract_events_from_text(pdf_text: str, child_hint: str = None) -> Tuple[List[Dict], str]:
    """Send the cleaned PDF text to Claude and return (events, school_year).

    Returns:
      events: list of dicts with keys: title, date, end_date (optional),
              all_day, time, location (optional), description (optional)
      school_year: e.g. "2026-2027" — useful as a label for the user.

    Raises on API failure. Caller wraps with user-facing error.
    """
    if not pdf_text.strip():
        return ([], '')

    today_str = datetime.now().strftime('%A, %B %d, %Y')
    child_clause = (
        f"This calendar belongs to {child_hint}. Attribute every event to that kid.\n"
        if child_hint else
        "Attribute events to 'Family' since the user didn't pick a specific kid.\n"
    )

    prompt = f"""You are extracting calendar events from a school/camp/activity calendar PDF the user just uploaded.

TODAY'S DATE: {today_str}

{child_clause}

CALENDAR TEXT (extracted from the PDF):
---
{pdf_text}
---

Return a JSON object with this exact structure:
{{
  "school_year": "the academic year this calendar covers, e.g. '2026-2027' — leave empty string if not stated",
  "calendar_label": "a short label for what this calendar IS, e.g. 'Brownstone School 2026-2027 Academic Calendar' or 'Camp Highbrook Summer 2026 Schedule'",
  "events": [
    {{
      "title": "Specific event title — keep the calendar's actual phrasing. Examples: 'First Day of School', 'Parent-Teacher Conferences', 'No School - Memorial Day', 'Spring Concert', 'Field Day'",
      "date": "YYYY-MM-DD (use the FOUR-DIGIT YEAR from the calendar; if the calendar says 'Fall 2026' for August events, year is 2026; for spring/summer events in a 2026-2027 calendar, year is 2027)",
      "end_date": "YYYY-MM-DD if multi-day, otherwise null",
      "all_day": true/false,
      "time": "specific time like '9:00 AM' if stated, otherwise null",
      "location": "location if stated, otherwise null",
      "description": "1-sentence description if there's substantive context, otherwise null",
      "child": "{child_hint or 'Family'}"
    }}
  ]
}}

EXTRACTION RULES:

1. ONLY extract events with EXPLICIT DATES. Skip anything where the date is vague ("sometime in spring") or missing entirely.

2. RESOLVE THE YEAR CORRECTLY. Many school calendars list dates as "Aug 28" without a year. Use this logic:
   - If the calendar identifies a school year like "2026-2027", events from August through December use 2026; events from January through July use 2027.
   - If the calendar identifies "Summer 2026", all events use 2026.
   - If the year is genuinely ambiguous, infer based on the document's stated school year and the typical academic calendar.
   - NEVER invent a year. If you can't determine it, skip the event.

3. EXTRACT EVERY DATED EVENT. School calendars routinely have 50-150 events: first/last days of school, holidays, half-days, parent-teacher conferences, school closures, picture days, field days, performances, breaks, professional development days, religious holidays, three-day weekends.

4. Don't drop "minor" events. A "Half Day - 11:30 dismissal" is just as important as "Spring Break" because parents need to plan around it.

5. PRESERVE THE CALENDAR'S WORDING. If the calendar says "MLK Day - No School", use that title. Don't paraphrase to "Martin Luther King Jr. Day".

6. TIMES: most calendar entries are all-day. If a time is given (e.g. "Spring Concert 7:00 PM"), set all_day=false and put the time in the time field.

7. MULTI-DAY EVENTS: if a row spans multiple days (e.g. "Winter Break: Dec 22 - Jan 2"), set date to Dec 22 and end_date to Jan 2.

8. SKIP META CONTENT. Don't extract:
   - The calendar's title bar / header / footer text
   - Page numbers, version numbers, "Updated 4/15"
   - Marketing language about the school
   - Empty calendar grid cells
   - Boilerplate disclaimers

9. CAP AT {MAX_EVENTS} EVENTS. If the calendar has more than that, keep the chronologically earliest ones and skip the rest. (This shouldn't happen for typical school calendars — it's a safety bound.)

Return ONLY the JSON object. No other text."""

    # VENDOR FAILOVER (2026-08-30) — OFF = stock Anthropic.
    import llm_client
    client = llm_client.make_client(timeout=120.0)
    response = client.messages.create(
        model=CALENDAR_PARSER_MODEL,
        max_tokens=8000,
        messages=[{"role": "user", "content": prompt}],
    )
    try:
        from claude_usage import log as _log_claude
        _log_claude(response, caller='calendar_pdf', model=CALENDAR_PARSER_MODEL)
    except Exception:
        pass
    response_text = llm_client.response_text(response).strip()

    # Strip markdown code block if Claude wrapped the JSON
    if response_text.startswith('```'):
        lines = response_text.split('\n')
        end_idx = -1
        for i, line in enumerate(lines[1:], 1):
            if line.strip() == '```':
                end_idx = i
                break
        if end_idx > 0:
            response_text = '\n'.join(lines[1:end_idx])
        else:
            response_text = '\n'.join(lines[1:])

    try:
        result = json.loads(response_text)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"Calendar parser returned invalid JSON: {e}")

    events = result.get('events', []) or []
    school_year = result.get('school_year', '') or ''
    calendar_label = result.get('calendar_label', '') or ''

    # Server-side filter: drop entries with no date or unparseable date
    cleaned = []
    for ev in events[:MAX_EVENTS]:
        date_str = (ev.get('date') or '').strip()
        title = (ev.get('title') or '').strip()
        if not date_str or not title:
            continue
        try:
            datetime.strptime(date_str[:10], '%Y-%m-%d')
        except ValueError:
            continue
        # Default child to provided hint or 'Family'
        if not ev.get('child'):
            ev['child'] = child_hint or 'Family'
        cleaned.append(ev)

    return cleaned, calendar_label or school_year


def extract_pdf_via_ocr(pdf_bytes: bytes, ocr=None) -> str:
    """Read embedded images out of an image-only PDF and OCR them.

    Mock flyers and photographed calendars often have zero extractable
    text. Walking page.images one at a time (and dropping each image
    after OCR) keeps the extra RAM to one picture, not the whole file
    rasterized.
    """
    try:
        from pypdf import PdfReader
    except ImportError:
        return ''
    if ocr is None:
        import functools
        from sms_media import ocr_image
        ocr = functools.partial(ocr_image, caller='calendar_pdf_ocr')
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
    except Exception:
        return ''
    texts = []
    seen = 0
    try:
        pages = list(reader.pages)[:MAX_PDF_PAGES]
    except Exception:
        return ''
    for page in pages:
        if seen >= MAX_PDF_OCR_IMAGES:
            break
        try:
            images = list(getattr(page, 'images', None) or [])
        except Exception:
            images = []
        for img in images:
            if seen >= MAX_PDF_OCR_IMAGES:
                break
            data = getattr(img, 'data', None)
            if not data:
                continue
            name = (getattr(img, 'name', '') or '').lower()
            ctype = 'image/png' if name.endswith('.png') else 'image/jpeg'
            try:
                t = ocr(data, ctype)
            except Exception:  # noqa: BLE001
                t = None
            if t:
                texts.append(t)
            seen += 1
    return '\n\n'.join(texts).strip()[:MAX_PDF_TEXT_CHARS]


def parse_calendar_pdf(pdf_bytes: bytes, child_hint: str = None,
                       ocr=None) -> Dict:
    """Top-level entry — accepts raw PDF bytes, returns:
      { events: [...], calendar_label: '...', error: None or string }

    Calling code shows the events on the review screen, lets the user
    select which to keep, and writes the chosen ones to pending_events.
    """
    try:
        text = extract_pdf_text(pdf_bytes)
    except Exception as e:
        return {'events': [], 'calendar_label': '', 'error': f"Couldn't read this PDF: {e}"}
    if not text:
        try:
            text = extract_pdf_via_ocr(pdf_bytes, ocr=ocr)
        except Exception as e:  # noqa: BLE001
            return {'events': [], 'calendar_label': '',
                    'error': f"Couldn't read this PDF: {e}"}
    if not text:
        return {'events': [], 'calendar_label': '',
                'error': ("I couldn't read any text in that PDF. If it's a "
                          "photo of a flyer, upload the photo itself. "
                          "Otherwise try a text-based PDF.")}
    try:
        events, label = extract_events_from_text(text, child_hint=child_hint)
    except Exception as e:
        return {'events': [], 'calendar_label': '', 'error': f"AI extraction failed: {e}"}
    return {'events': events, 'calendar_label': label, 'error': None}
