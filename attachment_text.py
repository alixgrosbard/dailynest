"""One definition of the extracted-attachment block inside an email body.

`gmail_client._get_email_details` reads an attached PDF / .ics / .docx / .xlsx
/ image and APPENDS the extracted text to the END of the email body behind a
marker line. Three readers then care where that block starts:

  * the 1.0 parser's body cap (`claude_parser._compact_and_cap_body`), which
    gives an attachment the 30k no-middle-cut treatment,
  * the 2.0 writer's body trim (`oneshot_digest.trim_body`),
  * the quoted-reply strip that BOTH run before either of those caps.

That last one is why this module exists. The strip cuts everything below the
first reply-attribution marker, and the attachment block sits at the very
bottom of the body — so a school replying on a thread ("Re: 26-27 calendar")
had its attached Year at a Glance deleted before any cap could protect it, and
a reply marker sitting inside the extracted PDF text itself cut the dates that
followed. Splitting the block off first, running the strip on the prose alone,
and putting the block back is the fix, and it has to be the same split in every
reader or they drift.

Markers are defined here and imported by the writer as well, so a marker can
never be changed in one place and missed in another.
"""

PDF_MARKER = '--- PDF ATTACHMENT TEXT ---'
ICS_MARKER = '--- CALENDAR ATTACHMENT (.ics) ---'
DOCX_MARKER = '--- DOCX ATTACHMENT ---'
XLSX_MARKER = '--- XLSX ATTACHMENT ---'
IMAGE_MARKER = '--- IMAGE ATTACHMENT (OCR) ---'

# Order is irrelevant to the split (it takes the earliest match) but this is
# the order gmail_client appends them in.
MARKERS = (PDF_MARKER, ICS_MARKER, DOCX_MARKER, XLSX_MARKER, IMAGE_MARKER)


def marker_index(body) -> int:
    """Character offset of the FIRST attachment marker, or -1 when there is
    none. Earliest wins: an email with both a PDF and an .ics has one block
    from the first marker to the end of the body."""
    if not body:
        return -1
    best = -1
    for m in MARKERS:
        p = body.find(m)
        if p != -1 and (best < 0 or p < best):
            best = p
    return best


def has_attachment_text(body) -> bool:
    """True when gmail_client already extracted an attachment into this body."""
    return marker_index(body) >= 0


def split_attachment(body):
    """`(prose, attachment)` — the email's own words, and the extracted
    attachment block INCLUDING its marker line. `attachment` is '' when there
    is no marker, in which case `prose` is the whole body unchanged."""
    text = body or ''
    idx = marker_index(text)
    if idx < 0:
        return text, ''
    return text[:idx], text[idx:]


def protecting_attachment(body, transform):
    """Apply `transform` to the email prose only and hand the attachment block
    back untouched.

    Used to wrap the quoted-reply strip. A body that is entirely quoted reply
    collapses to just the attachment block, which is the right answer: the
    dates in the attached calendar are real whoever was replying to whom.

    Fail-open: any error returns `transform(body)`, the historical behaviour.
    """
    try:
        prose, attachment = split_attachment(body)
        if not attachment:
            return transform(body)
        kept = transform(prose) or ''
        if not kept.strip():
            return attachment
        return kept.rstrip() + '\n\n' + attachment
    except Exception:
        return transform(body)
